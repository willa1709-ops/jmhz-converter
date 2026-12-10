"""Exclusive creation of sensitive exports with owner-only POSIX permissions."""
import os


def open_private(path):
    return open(path, "xb", opener=lambda name, flags: os.open(name, flags, 0o600))


def write_private(path, content):
    stream = open_private(path)
    try:
        with stream:
            stream.write(content)
    except OSError:
        path.unlink(missing_ok=True)
        raise
