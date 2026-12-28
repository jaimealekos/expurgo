"""Lectura de los medios de un proyecto de Premiere y su índice en disco."""

import gzip
import hashlib
import html
import json
import os
import re
import zlib

from expurgo.cache import norm

MEDIA_TAG_RE = re.compile(r"<ActualMediaFilePath>([^<]+)</ActualMediaFilePath>")
INDEX_VERSION = 2

_GZIP_MAGIC = b"\x1f\x8b"
_ROOT_OPEN_RE = re.compile(r"<PremiereData(?:\s|>|/)")
_ROOT_CLOSE = "</PremiereData>"


class ProjectReadError(Exception):
    """No se puede leer el fichero de proyecto."""


def read_project_media(prproj_path: str) -> frozenset[str]:
    """Devuelve las rutas de medios normalizadas que usa el proyecto."""
    try:
        with open(prproj_path, "rb") as raw:
            is_gzip = raw.read(2) == _GZIP_MAGIC
        opener = gzip.open if is_gzip else open
        with opener(prproj_path, "rt", encoding="utf-8", errors="replace") as handle:
            media: set[str] = set()
            found_root = False
            found_close = False
            for line in handle:
                if not found_root and _ROOT_OPEN_RE.search(line):
                    found_root = True
                if not found_close and _ROOT_CLOSE in line:
                    found_close = True
                for match in MEDIA_TAG_RE.finditer(line):
                    value = html.unescape(match.group(1))
                    if value.isdigit():
                        continue
                    media.add(norm(value))
        if not found_root or not found_close:
            raise ProjectReadError(
                f"No se puede leer el proyecto {prproj_path}: "
                "falta <PremiereData> o su cierre"
            )
        return frozenset(media)
    except (OSError, EOFError, gzip.BadGzipFile, zlib.error) as exc:
        raise ProjectReadError(f"No se puede leer el proyecto {prproj_path}: {exc}") from exc


class ProjectIndex:
    """Índice persistente de medios por proyecto, invalidado por tamaño y fecha."""

    def __init__(self, index_dir: str) -> None:
        self._index_dir = index_dir
        os.makedirs(index_dir, exist_ok=True)

    def _entry_path(self, prproj_path: str) -> str:
        digest = hashlib.sha1(norm(prproj_path).encode("utf-8")).hexdigest()
        return os.path.join(self._index_dir, f"{digest}.json")

    def _load_entry(self, entry_path: str) -> tuple[int, float, list[str]] | None:
        try:
            with open(entry_path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (FileNotFoundError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        if data.get("version") != INDEX_VERSION:
            return None
        size, mtime, media = data.get("size"), data.get("mtime"), data.get("media")
        if not isinstance(size, int) or isinstance(size, bool):
            return None
        if not isinstance(mtime, (int, float)) or isinstance(mtime, bool):
            return None
        if not isinstance(media, list) or not all(isinstance(item, str) for item in media):
            return None
        return size, float(mtime), media

    def _save_entry(
        self,
        entry_path: str,
        prproj_path: str,
        size: int,
        mtime: float,
        media: frozenset[str],
    ) -> None:
        payload = {
            "version": INDEX_VERSION,
            "path": prproj_path,
            "size": size,
            "mtime": mtime,
            "media": sorted(media),
        }
        temp_path = f"{entry_path}.tmp"
        try:
            with open(temp_path, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False)
            os.replace(temp_path, entry_path)
        except Exception:
            try:
                os.remove(temp_path)
            except OSError:
                pass
            raise

    def media(self, prproj_path: str) -> frozenset[str]:
        entry_path = self._entry_path(prproj_path)
        try:
            stat = os.stat(prproj_path)
        except OSError:
            stat = None
        if stat is not None:
            entry = self._load_entry(entry_path)
            if entry is not None and entry[0] == stat.st_size and entry[1] == stat.st_mtime:
                return frozenset(entry[2])
        media = read_project_media(prproj_path)
        if stat is not None:
            self._save_entry(entry_path, prproj_path, stat.st_size, stat.st_mtime, media)
        return media

    def forget(self, prproj_path: str) -> None:
        try:
            os.remove(self._entry_path(prproj_path))
        except FileNotFoundError:
            pass
