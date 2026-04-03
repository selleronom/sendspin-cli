"""NixOS compatibility helpers for native library loading.

On NixOS, shared libraries are not in standard paths (/usr/lib), so
ctypes/cffi dlopen() calls fail. This module finds required native
libraries in the nix store and pre-loads them with RTLD_GLOBAL so that
downstream libraries (sounddevice/portaudio) can resolve their dependencies.
"""

from __future__ import annotations

import ctypes
import logging
import os
import subprocess
import sys

LOGGER = logging.getLogger(__name__)

# Libraries that must be loadable for audio playback, in dependency order.
_REQUIRED_LIBS = [
    ("alsa-lib", "libasound.so.2"),
    ("portaudio", "libportaudio.so.2"),
]


def is_nixos() -> bool:
    """Return True if running on NixOS."""
    return sys.platform == "linux" and os.path.exists("/etc/NIXOS")


def ensure_audio_libs() -> None:
    """Pre-load native audio libraries on NixOS.

    Must be called before importing ``sounddevice``.  On non-NixOS systems
    this is a no-op.  On NixOS it locates portaudio and its ALSA dependency
    in the nix store and loads them globally so that subsequent dlopen()
    calls by cffi/sounddevice succeed.
    """
    if not is_nixos():
        return

    # Quick check: if portaudio is already loadable, nothing to do.
    try:
        ctypes.cdll.LoadLibrary("libportaudio.so.2")
        return
    except OSError:
        pass

    LOGGER.debug("NixOS detected, searching nix store for audio libraries")

    for pkg, soname in _REQUIRED_LIBS:
        lib_path = _find_nix_lib(pkg, soname)
        if lib_path is None:
            LOGGER.debug("Could not locate %s (%s) in nix store", soname, pkg)
            continue
        try:
            ctypes.CDLL(lib_path, mode=ctypes.RTLD_GLOBAL)
            LOGGER.debug("Pre-loaded %s from %s", soname, lib_path)
        except OSError as exc:
            LOGGER.debug("Failed to pre-load %s: %s", lib_path, exc)


def _find_nix_lib(pkg: str, soname: str) -> str | None:
    """Locate a shared library in the nix store.

    First checks the system profile, then falls back to ``nix eval`` to
    resolve the package output path.
    """
    # Fast path: check the system profile symlink farm.
    system_lib = f"/run/current-system/sw/lib/{soname}"
    if os.path.exists(system_lib):
        return system_lib

    # Fall back to resolving via nix eval (cached/instant when in store).
    try:
        result = subprocess.run(
            ["nix", "eval", "--raw", f"nixpkgs#{pkg}.outPath"],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None

    if result.returncode != 0:
        return None

    candidate = os.path.join(result.stdout.strip(), "lib", soname)
    if os.path.exists(candidate):
        return candidate

    return None
