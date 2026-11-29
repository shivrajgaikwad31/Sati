"""pytest bootstrap: fall back to a project-local temp dir when the system one is unusable.

On the failing Windows run every test that calls tempfile.TemporaryDirectory()
died with NotADirectoryError (WinError 267). If the probe below fails, point
tempfile at ``.test_tmp`` next to this file so the suite can still run.
"""
import tempfile
from pathlib import Path


def _system_tempdir_works():
    try:
        with tempfile.TemporaryDirectory():
            return True
    except OSError:
        return False


if not _system_tempdir_works():
    _fallback = Path(__file__).resolve().parent / ".test_tmp"
    _fallback.mkdir(exist_ok=True)
    tempfile.tempdir = str(_fallback)
