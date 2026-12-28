"""Cerrojo entre procesos: una sola instancia de Expurgo escribe a la vez."""

from __future__ import annotations

import ctypes
import hashlib
import os
from contextlib import contextmanager
from ctypes import wintypes
from typing import Iterator

from expurgo.cache import norm
from expurgo.errores import Busy

BUSY_MESSAGE = (
    "Otra ventana u orden de Expurgo está trabajando con la misma caché o las "
    "mismas fotos. Espera a que termine y repite."
)

_WAIT_OBJECT_0 = 0x0
# El proceso anterior murió sin soltarlo: el cerrojo pasa a ser nuestro.
_WAIT_ABANDONED = 0x80
_WAIT_TIMEOUT = 0x102
# El cerrojo existe, pero es de otro usuario o de un proceso elevado.
_ERROR_ACCESS_DENIED = 5


def _kernel32():
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.ReleaseMutex.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    return kernel32


def _mutex_name(path: str) -> str:
    # La misma carpeta puede llegar por una unión, una unidad de red o relativa.
    digest = hashlib.sha1(norm(os.path.realpath(path)).encode("utf-8")).hexdigest()
    return f"Global\\Expurgo-{digest}"


@contextmanager
def exclusive(*paths: str) -> Iterator[None]:
    """Reserva las carpetas indicadas o lanza `Busy` si otro las tiene.

    Las rutas vacías se ignoran. Es reentrante dentro del mismo hilo. Windows
    suelta el cerrojo si el proceso muere: no deja restos que limpiar.
    """
    kernel32 = _kernel32()
    held: list[int] = []
    try:
        for name in sorted({_mutex_name(path) for path in paths if path}):
            handle = kernel32.CreateMutexW(None, False, name)
            if not handle:
                error = ctypes.get_last_error()
                if error == _ERROR_ACCESS_DENIED:
                    raise Busy(BUSY_MESSAGE)
                raise ctypes.WinError(error)
            result = kernel32.WaitForSingleObject(handle, 0)
            if result not in (_WAIT_OBJECT_0, _WAIT_ABANDONED):
                error = ctypes.get_last_error()
                kernel32.CloseHandle(handle)
                if result == _WAIT_TIMEOUT:
                    raise Busy(BUSY_MESSAGE)
                raise ctypes.WinError(error)
            held.append(handle)
        yield
    finally:
        for handle in reversed(held):
            kernel32.ReleaseMutex(handle)
            kernel32.CloseHandle(handle)
