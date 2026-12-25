"""Apple Silicon and macOS hardware, memory pressure, and QoS helpers.

Uses only Python stdlib and ctypes with safe fallbacks on non-macOS platforms so
companion code stays zero-dependency and loopback-only.
"""

from __future__ import annotations

import ctypes
import os
import platform
import sys
import time
from functools import lru_cache

_QOS_CLASS_BACKGROUND = 0x09
_BLAS_THREAD_VARS = (
    "VECLIB_MAXIMUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "OMP_NUM_THREADS",
    "MKL_NUM_THREADS",
)

_pressure_cache: tuple[float, int] | None = None


def is_apple_silicon() -> bool:
    """Return True when running natively on an arm64 Mac (M1/M2/M3/M4)."""
    return sys.platform == "darwin" and platform.machine() == "arm64"


def _sysctl_int(name: bytes) -> int | None:
    if sys.platform != "darwin":
        return None
    try:
        libc = ctypes.CDLL(None)
        val = ctypes.c_int(0)
        size = ctypes.c_size_t(ctypes.sizeof(val))
        rc = libc.sysctlbyname(name, ctypes.byref(val), ctypes.byref(size), None, 0)
        return int(val.value) if rc == 0 else None
    except (OSError, AttributeError, ValueError, TypeError):
        return None


@lru_cache(maxsize=1)
def perf_core_count() -> int:
    """Physical performance core count (4 on base M1), clamped to >= 1."""
    if is_apple_silicon():
        cores = _sysctl_int(b"hw.perflevel0.physicalcpu")
        if cores is not None and cores > 0:
            return cores
    return max(1, min(4, os.cpu_count() or 4))


def clear_pressure_cache() -> None:
    """Reset the cached macOS memory pressure reading."""
    global _pressure_cache
    _pressure_cache = None


def memory_pressure(max_age: float = 2.0) -> int:
    """Return macOS VM pressure level (1=normal, 2=warn, 4=critical), cached briefly."""
    global _pressure_cache
    now = time.monotonic()
    if max_age > 0 and _pressure_cache is not None:
        ts, level = _pressure_cache
        if (now - ts) < max_age:
            return level
    level = _sysctl_int(b"kern.memorystatus_vm_pressure_level")
    if level is None or level <= 0:
        level = 1
    _pressure_cache = (now, level)
    return level


def set_background_qos() -> bool:
    """Schedule the calling thread on Apple Silicon Efficiency cores with background I/O."""
    if sys.platform != "darwin":
        return False
    try:
        libc = ctypes.CDLL(None)
        return int(libc.pthread_set_qos_class_self_np(_QOS_CLASS_BACKGROUND, 0)) == 0
    except (OSError, AttributeError, ValueError, TypeError):
        return False


def cap_blas_threads(threads: int | None = None) -> int:
    """Cap Accelerate/OpenBLAS/OMP thread pools to P-cores unless overridden by the user."""
    n = max(1, threads if threads is not None else perf_core_count())
    if threads is not None or is_apple_silicon():
        for var in _BLAS_THREAD_VARS:
            os.environ.setdefault(var, str(n))
    return n


__all__ = [
    "cap_blas_threads",
    "clear_pressure_cache",
    "is_apple_silicon",
    "memory_pressure",
    "perf_core_count",
    "set_background_qos",
]
