"""Órdenes de consola `analizar` y `purgar` sobre el servicio de Expurgo."""

from __future__ import annotations

import argparse
import sys
import threading

from expurgo import cache, config, servicio

UNITS = ("B", "KB", "MB", "GB", "TB")
STEP = 1024
SKIPPED_DISPLAY_LIMIT = 20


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


def _print_view(view: dict) -> None:
    inventory = view["inventory"]
    print(f"Carpeta: {view['state']['cache_dir']}")
    print(f"Fichas: {inventory['mcdb']} · Ficheros: {inventory['files']}")
    for row in view["plan"]["rows"]:
        mark = "[x]" if row["keep"] else "[ ]"
        print(
            f"{mark} {row['label']}\t{row['group']}\t"
            f"{format_bytes(row['bytes'])}\t{row['media_count']}\t"
            f"{row['status']}"
        )
    _print_summary(view["plan"])


def _run_analyze(svc: servicio.Expurgo, cancel: threading.Event) -> int:
    view = svc.analyze(progress=_progress, cancel=cancel)
    print(file=sys.stderr)
    _print_view(view)
    return 0


def _run_purge(
    svc: servicio.Expurgo,
    execute: bool,
    cancel: threading.Event,
) -> int:
    view = svc.analyze(progress=_progress, cancel=cancel)
    print(file=sys.stderr)
    simulated = svc.simulate()
    print(f"Carpeta: {view['state']['cache_dir']}")
    _print_summary(simulated)
    print(
        f"Ficheros a borrar: {simulated['delete_files_count']} · "
        f"Fichas a borrar: {simulated['delete_mcdb_count']}"
    )
    if not execute:
        print(
            "Simulación: no se ha borrado nada. "
            "Repite con --ejecutar para purgar."
        )
        return 0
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
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="expurgo",
        description="Gestiona la caché de medios de Premiere Pro.",
    )
    subparsers = parser.add_subparsers(dest="command")
    analyze_parser = subparsers.add_parser(
        "analizar", help="Analiza la caché y muestra el plan."
    )
    analyze_parser.add_argument(
        "--cache", metavar="RUTA", help="Carpeta de caché a usar."
    )
    purge_parser = subparsers.add_parser(
        "purgar", help="Simula o ejecuta la purga."
    )
    purge_parser.add_argument(
        "--cache", metavar="RUTA", help="Carpeta de caché a usar."
    )
    purge_parser.add_argument(
        "--ejecutar",
        action="store_true",
        help="Borra de verdad lo marcado para purgar.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    _configure_streams()
    parser = _build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 2
    cancel = threading.Event()
    try:
        svc = servicio.Expurgo()
        if args.cache:
            svc.set_cache_dir(args.cache)
        if args.command == "analizar":
            return _run_analyze(svc, cancel)
        return _run_purge(svc, args.ejecutar, cancel)
    except servicio.PurgeBlocked as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except (
        servicio.ServiceError,
        cache.CacheFolderError,
        config.ConfigError,
    ) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        cancel.set()
        print("Cancelado.", file=sys.stderr)
        return 130
