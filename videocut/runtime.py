"""Locate portable runtime assets without depending on the current directory."""

import os
from pathlib import Path
import sys


def configure_console():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, OSError, ValueError):
            pass


def application_root():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def prepare_runtime():
    configure_console()
    binary_dir = application_root() / "bin"
    if binary_dir.is_dir():
        entries = os.environ.get("PATH", "").split(os.pathsep)
        if str(binary_dir) not in entries:
            os.environ["PATH"] = os.pathsep.join([str(binary_dir), *entries])
