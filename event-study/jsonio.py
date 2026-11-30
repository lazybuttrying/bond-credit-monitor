"""Atomic file writes for the Chapter 5 outputs.

A reader (another chapter, or the next nightly run) must never see a half-written
file, and a crash mid-write must not damage the append-only series. The text is
written to a temporary file in the same directory and renamed over the target,
which is atomic on one filesystem.
"""
import os


def write_atomic(path, text):
    tmp = f"{path}.tmp.{os.getpid()}"
    try:
        with open(tmp, "w") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
