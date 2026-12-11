"""Exclusive creation of sensitive exports with owner-only POSIX permissions."""
import os
from pathlib import Path
import stat
import tempfile


def open_private(path):
    return open(path, "xb", opener=lambda name, flags: os.open(name, flags, 0o600))


def write_private(path, content, *, durable=False):
    stream = open_private(path)
    try:
        with stream:
            stream.write(content)
            if durable:
                stream.flush()
                os.fsync(stream.fileno())
    except OSError:
        path.unlink(missing_ok=True)
        raise


def local_path(path):
    """Reject links, Windows junctions and UNC paths before sensitive I/O."""
    path = Path(os.path.abspath(path))
    if os.name == "nt" and path.drive.startswith("\\\\"):
        raise ValueError("Chráněný datový prostor musí být na místním disku.")
    for candidate in (path, *path.parents):
        try:
            attributes = candidate.lstat()
        except FileNotFoundError:
            continue
        if (stat.S_ISLNK(attributes.st_mode)
                or getattr(attributes, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError("Odkazy a junctiony nejsou v chráněné cestě povolené.")
    return path


def export_private(root, name, content):
    """Create each intentional plaintext handoff in its own protected directory."""
    root = local_path(root)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = Path(tempfile.mkdtemp(prefix="JMHZ-", dir=str(root))) / name
    try:
        write_private(path, content)
    except Exception:
        path.parent.rmdir()
        raise
    return path
