"""Karton Motion Studio: local media only."""
import ctypes
import os
from pathlib import Path

# Conda may ship an old private MSVC runtime ahead of the installed Windows one.
# Load the system runtime explicitly; never replace DLLs or modify global PATH.
_runtime = None
if os.name == "nt":
    _system_runtime = Path(os.environ.get("WINDIR", "C:/Windows")) / "System32/msvcp140.dll"
    if _system_runtime.is_file():
        _runtime = ctypes.WinDLL(str(_system_runtime))

__version__ = "0.1.0"
