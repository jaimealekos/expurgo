"""Órdenes de consola `analizar`, `purgar` y `fotos` sobre el servicio de Expurgo."""

from __future__ import annotations

import argparse
import signal
import sys
import threading
from contextlib import contextmanager
from typing import Iterator

from expurgo import cache, config, recuperacion, servicio

UNITS = ("B", "KB", "MB", "GB", "TB")
STEP = 1024
SKIPPED_DISPLAY_LIMIT = 20
EXIT_ERROR = 1
EXIT_BLOCKED = 2
EXIT_CANCELLED = 130


def format_bytes(n: int) -> str:
    """Formatea un tamaño en bytes con unidades de base 1024 y coma decimal."""
    if n < STEP:
        return f"{n} B"
    value = float(n)
    unit_index = 0
    while value >= STEP and unit_index < len(UNITS) - 1:
        value /= STEP
        unit_index += 1
    number = f"{value:.2f}".replace(".", ",")
    return f"{number} {UNITS[unit_index]}"


def _configure_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")


def _progress(phase: str, done: int, total: int) -> None:
    print(f"\r{phase}: {done}/{total}", end="", file=sys.stderr, flush=True)


def _print_summary(plan: dict) -> None:
    print(
        f"Se conserva {format_bytes(plan['keep_bytes'])} · "
        f"Se purga {format_bytes(plan['purge_bytes'])} · "
        f"Fichas huérfanas {plan['orphan_mcdb']}"
    )


def _shown_row_bytes(row: dict) -> int:
    conserved = bool(row.get("keep")) and row.get("status") not in (
        "missing",
        "error",
    )
    if conserved:
        return int(row["bytes"])
    return int(row["freed_bytes"])


def _print_view(view: dict) -> None:
    inventory = view["inventory"]
    print(f"Carpeta: {view['state']['cache_dir']}")
    print(f"Fichas: {inventory['mcdb']} · Ficheros: {inventory['files']}")
    for row in view["plan"]["rows"]:
        mark = "[x]" if row["keep"] else "[ ]"
        print(
            f"{mark} {row['label']}\t{row['group']}\t"
            f"{format_bytes(_shown_row_bytes(row))}\t{row['media_count']}\t"
            f"{row['status']}"
        )
    _print_summary(view["plan"])
    _print_blockers(view["plan"])


def _print_blockers(plan_data: dict) -> None:
    for blocker in plan_data["blockers"]:
        print(f"No se puede purgar: {blocker}", file=sys.stderr)


def _analyze(svc: servicio.Expurgo, cancel: threading.Event) -> dict:
    """Analiza la caché con progreso y avisos en stderr."""
    view = svc.analyze(progress=_progress, cancel=cancel)
    print(file=sys.stderr)
    for warning in view["warnings"]:
        print(warning, file=sys.stderr)
    return view


def _run_analyze(svc: servicio.Expurgo, cancel: threading.Event) -> int:
    view = _analyze(svc, cancel)
    _print_view(view)
    return 0


def _run_purge(
    svc: servicio.Expurgo,
    execute: bool,
    cancel: threading.Event,
) -> int:
    view = _analyze(svc, cancel)
    simulated = svc.simulate()
    print(f"Carpeta: {view['state']['cache_dir']}")
    _print_summary(simulated)
    print(
        f"Ficheros a borrar: {simulated['delete_files_count']} · "
        f"Fichas a borrar: {simulated['delete_mcdb_count']}"
    )
    _print_blockers(simulated)
    if not execute:
        print(
            "Simulación: no se ha borrado nada. "
            "Repite con --ejecutar para purgar."
        )
        return 0
    if simulated["blockers"]:
        return EXIT_BLOCKED
    result = svc.purge(
        simulated["fingerprint"], progress=_progress, cancel=cancel
    )
    print(file=sys.stderr)
    print(
        f"Borrados: {result['deleted_files']} ficheros · "
        f"{result['deleted_mcdb']} fichas · "
        f"{format_bytes(result['deleted_bytes'])}"
    )
    skipped = result["skipped"]
    if skipped:
        print(f"Omitidos: {len(skipped)}")
        for path, reason in skipped[:SKIPPED_DISPLAY_LIMIT]:
            print(f"  {path}: {reason}")
    if result["warning"]:
        print(result["warning"], file=sys.stderr)
    if result["cancelled"]:
        print("Cancelado: la purga ha quedado a medias.", file=sys.stderr)
        return EXIT_CANCELLED
    return 0


def _run_photos_list(svc: servicio.Expurgo) -> int:
    overview = svc.photos.overview()
    print(f"Carpeta de archivo: {overview['archive_dir']}")
    photos = overview["photos"]
    if not photos:
        print("No hay fotos.")
    for photo in photos:
        mark = "*" if photo["is_reference"] else " "
        detail = f"{mark} {photo['title']}\t{photo['kind']}\t"
        detail += f"{format_bytes(photo['bytes'])}\t{photo['files']} ficheros"
        if photo["error"]:
            detail += f"\t{photo['error']}"
        print(detail)
    undo_error = overview["undo_error"]
    if undo_error:
        print(undo_error, file=sys.stderr)
    return 0


def _run_photos_create(
    svc: servicio.Expurgo, args: argparse.Namespace, cancel: threading.Event
) -> int:
    _analyze(svc, cancel)
    result = svc.photos.create(
        args.name, args.limpia, args.nota, progress=_progress, cancel=cancel
    )
    print(file=sys.stderr)
    photo = result["photo"]
    print(f"Título: {photo['title']}")
    print(f"Ficheros: {photo['files']}")
    print(f"Tamaño: {format_bytes(photo['bytes'])}")
    print(f"Carpeta: {photo['folder']}")
    return 0


def _print_groups(heading: str, groups: list[dict]) -> None:
    print(heading)
    for group in groups:
        print(
            f"  {group['label']}\t{group['files']} ficheros\t"
            f"{format_bytes(group['bytes'])}"
        )


def _run_photos_restore(
    svc: servicio.Expurgo, args: argparse.Namespace, cancel: threading.Event
) -> int:
    _analyze(svc, cancel)
    mode = (
        recuperacion.MODE_KEEP if args.conservar else recuperacion.MODE_EXACT
    )
    diff = svc.photos.compare(
        args.title, mode, progress=_progress, cancel=cancel
    )
    print(file=sys.stderr)
    if diff["same"]:
        print("La caché ya coincide con la foto.")
        return 0
    print(
        f"Se quita: {diff['remove']} ficheros · "
        f"{format_bytes(diff['remove_bytes'])}"
    )
    _print_groups("Grupos a quitar:", diff["remove_groups"])
    print(
        f"Se copia: {diff['add'] + diff['replace']} ficheros · "
        f"{format_bytes(diff['copy_bytes'])}"
    )
    _print_groups("Grupos a copiar:", diff["copy_groups"])
    if not args.ejecutar:
        print(
            "Comparación: no se ha cambiado nada. "
            "Repite con --ejecutar para recuperar."
        )
        return 0
    restored = svc.photos.restore(
        diff["fingerprint"], progress=_progress, cancel=cancel
    )
    print(file=sys.stderr)
    result = restored["result"]
    print(
        f"Quitados: {result['removed']} · "
        f"Copiados: {result['added']} · "
        f"Reemplazados: {result['replaced']} · "
        f"{format_bytes(result['copied_bytes'])}"
    )
    print("Puedes deshacerlo desde la ventana de Expurgo.")
    return 0


def _add_cache_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--cache", metavar="RUTA", help="Carpeta de caché a usar."
    )


def _build_fotos_parser(
    subparsers: argparse._SubParsersAction,
) -> argparse.ArgumentParser:
    fotos_parser = subparsers.add_parser(
        "fotos", help="Crea, lista y recupera fotos de la caché."
    )
    fotos_sub = fotos_parser.add_subparsers(dest="fotos_command")
    list_parser = fotos_sub.add_parser(
        "listar", help="Lista las fotos guardadas."
    )
    _add_cache_argument(list_parser)
    create_parser = fotos_sub.add_parser(
        "crear", help="Guarda una foto del estado actual de la caché."
    )
    create_parser.add_argument("name", metavar="NOMBRE")
    create_parser.add_argument(
        "--limpia",
        action="store_true",
        help="Guarda solo lo marcado para conservar.",
    )
    create_parser.add_argument("--nota", metavar="TEXTO", default="")
    _add_cache_argument(create_parser)
    restore_parser = fotos_sub.add_parser(
        "recuperar", help="Compara o recupera la caché a partir de una foto."
    )
    restore_parser.add_argument("title", metavar="TITULO")
    restore_parser.add_argument(
        "--conservar",
        action="store_true",
        help="Mantiene la caché nueva de los proyectos marcados.",
    )
    restore_parser.add_argument(
        "--ejecutar",
        action="store_true",
        help="Recupera de verdad la foto.",
    )
    _add_cache_argument(restore_parser)
    return fotos_parser


def _build_parser() -> tuple[argparse.ArgumentParser, argparse.ArgumentParser]:
    parser = argparse.ArgumentParser(
        prog="expurgo",
        description="Gestiona la caché de medios de Premiere Pro.",
    )
    subparsers = parser.add_subparsers(dest="command")
    analyze_parser = subparsers.add_parser(
        "analizar", help="Analiza la caché y muestra el plan."
    )
    _add_cache_argument(analyze_parser)
    purge_parser = subparsers.add_parser(
        "purgar", help="Simula o ejecuta la purga."
    )
    _add_cache_argument(purge_parser)
    purge_parser.add_argument(
        "--ejecutar",
        action="store_true",
        help="Borra de verdad lo marcado para purgar.",
    )
    fotos_parser = _build_fotos_parser(subparsers)
    return parser, fotos_parser


def _run_fotos(
    svc: servicio.Expurgo,
    args: argparse.Namespace,
    parser: argparse.ArgumentParser,
    cancel: threading.Event,
) -> int:
    if not args.fotos_command:
        parser.print_help()
        return 2
    if args.fotos_command == "listar":
        return _run_photos_list(svc)
    if args.fotos_command == "crear":
        return _run_photos_create(svc, args, cancel)
    return _run_photos_restore(svc, args, cancel)


@contextmanager
def _cancel_on_interrupt(cancel: threading.Event) -> Iterator[None]:
    """El primer Ctrl+C pide parar en orden; el segundo corta en el acto."""
    previous = signal.getsignal(signal.SIGINT)

    def request_cancel(_signum, _frame) -> None:
        cancel.set()
        signal.signal(signal.SIGINT, signal.default_int_handler)
        print("\nCancelando…", file=sys.stderr)

    signal.signal(signal.SIGINT, request_cancel)
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, previous)


def _run_command(
    args: argparse.Namespace,
    fotos_parser: argparse.ArgumentParser,
    cancel: threading.Event,
) -> int:
    svc = servicio.Expurgo()
    if getattr(args, "cache", None):
        svc.set_cache_dir(args.cache)
    if args.command == "analizar":
        return _run_analyze(svc, cancel)
    if args.command == "fotos":
        return _run_fotos(svc, args, fotos_parser, cancel)
    return _run_purge(svc, args.ejecutar, cancel)


def main(argv: list[str] | None = None) -> int:
    _configure_streams()
    parser, fotos_parser = _build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 2
    cancel = threading.Event()
    try:
        with _cancel_on_interrupt(cancel):
            return _run_command(args, fotos_parser, cancel)
    except servicio.PurgeBlocked as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_BLOCKED
    except (
        servicio.ServiceError,
        cache.CacheFolderError,
        config.ConfigError,
        OSError,
    ) as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_ERROR
    except (cache.AnalysisCancelled, KeyboardInterrupt):
        print("Cancelado.", file=sys.stderr)
        return EXIT_CANCELLED
