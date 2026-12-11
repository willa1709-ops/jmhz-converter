"""SQLCipher connection and verified database-to-database export."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import sqlite3

from app.core.private_files import open_private
from app.core.storage_crypto import KEY_SIZE, StorageError


def _raw_key(key):
    if not isinstance(key, bytes) or len(key) != KEY_SIZE:
        raise StorageError("Neplatný klíč databáze.")
    return "x'" + key.hex() + "'"


@contextmanager
def cipher_connection(path, key, *, read_only=False):
    import sqlcipher3
    path = Path(path)
    conn = None
    try:
        conn = sqlcipher3.connect(path.resolve().as_uri() + "?mode=ro" if read_only else str(path),
                                  uri=read_only, isolation_level=None if read_only else "")
        conn.execute("PRAGMA cipher_log_level = NONE")
        version = conn.execute("PRAGMA cipher_version").fetchone()
        if not version or not version[0].startswith("4."):
            raise StorageError("Požadovaný SQLCipher 4 není dostupný.")
        if key is not None:
            # SQLCipher requires a raw-key literal for PRAGMA key. It is generated
            # from fixed-length random bytes, with no SQL trace or dynamic input.
            conn.execute('PRAGMA key = "' + _raw_key(key) + '"')
        conn.execute("PRAGMA temp_store=MEMORY")
        conn.execute("PRAGMA trusted_schema=OFF")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
        yield conn
    except sqlcipher3.IntegrityError:
        raise sqlite3.IntegrityError("Databázová vazba nebo jedinečnost nesouhlasí.") from None
    except sqlcipher3.OperationalError:
        raise sqlite3.OperationalError("Operaci chráněné databáze nelze provést.") from None
    except sqlcipher3.Error:
        raise sqlite3.DatabaseError("Chráněnou databázi nelze otevřít nebo ověřit.") from None
    finally:
        if conn is not None:
            conn.close()


def verify_integrity(conn, encrypted):
    if encrypted and conn.execute("PRAGMA cipher_integrity_check").fetchone() is not None:
        raise StorageError("Ověření šifrovaných stránek selhalo.")
    if (conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
            or conn.execute("PRAGMA foreign_key_check").fetchone() is not None):
        raise StorageError("Databáze neprošla kontrolou integrity.")


def _fingerprint(conn):
    """Bind the comparison to all schema entries, rows and database version fields."""
    digest = hashlib.sha256()
    def add(target, data):
        for value in data:
            encoded = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=True).encode("ascii")
            target.update(bytes((isinstance(value, bytes),)))
            target.update(len(encoded).to_bytes(8, "big"))
            target.update(encoded)
    for name in ("application_id", "user_version"):
        add(digest, conn.execute("PRAGMA " + name).fetchone())
    schema = conn.execute("SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name").fetchall()
    for entry in schema:
        add(digest, entry)
    for kind, table, _, _ in schema:
        if kind == "table":
            quoted = '"' + table.replace('"', '""') + '"'
            add(digest, (table,))
            rows = []
            for row in conn.execute("SELECT * FROM " + quoted):
                row_hash = hashlib.sha256()
                add(row_hash, row)
                rows.append(row_hash.digest())
            digest.update(len(rows).to_bytes(8, "big"))
            for row_hash in sorted(rows):
                digest.update(row_hash)
    return digest.digest()


def export_database(source, source_key, destination, destination_key):
    """Write an encrypted copy and compare the logical content before publishing it."""
    with open_private(destination):
        pass
    with cipher_connection(source, source_key, read_only=True) as db:
        verify_integrity(db, source_key is not None)
        before = _fingerprint(db)
        db.execute("ATTACH DATABASE ? AS output KEY ?", (str(destination), _raw_key(destination_key)))
        db.execute("SELECT sqlcipher_export('output', 'main')").fetchone()
        for field in ("application_id", "user_version"):
            value = db.execute("PRAGMA " + field).fetchone()[0]
            db.execute("PRAGMA output." + field + "=" + str(value))
        db.execute("DETACH DATABASE output")
    with cipher_connection(destination, destination_key, read_only=True) as db:
        verify_integrity(db, True)
        if _fingerprint(db) != before:
            raise StorageError("Před a po převodu nesouhlasí obsah databáze.")
