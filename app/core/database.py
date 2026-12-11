"""Short SQLite transactions that release the file on every exit path."""
from contextlib import contextmanager
import os
import sqlite3

from app.core.private_files import local_path, open_private


@contextmanager
def database(path, key=None):
    if key is not None:
        from sqlcipher3 import Row
        from app.core.cipher_database import cipher_connection
        path = local_path(path)
    if os.name == "posix" and str(path) != ":memory:":
        # SQLite's default create mode may grant group/world read under umask 022.
        try:
            with open_private(path):
                pass
        except FileExistsError:
            pass
    if key is not None:
        with cipher_connection(path, key) as connection:
            connection.row_factory = Row
            with connection:
                yield connection
        return
    connection = sqlite3.connect(str(path))
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA temp_store=MEMORY")
        with connection:
            yield connection
    finally:
        # Connection.__exit__ only commits/rolls back; Windows also needs close().
        connection.close()
