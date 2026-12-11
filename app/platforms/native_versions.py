"""Read version identifiers from the libraries executing inside this process."""
import importlib.metadata
import sqlite3
import ssl
import sys
import zlib
from pathlib import Path
from xml.parsers import expat

from cryptography.hazmat.backends.openssl.backend import backend
from lxml import etree


def native_versions(conn):
    import sqlcipher3._sqlite3 as binding

    frozen_root = getattr(sys, "_MEIPASS", None)
    source_id = conn.execute("SELECT sqlite_source_id()").fetchone()[0]
    return {
        "sqlcipher3": importlib.metadata.version("sqlcipher3"),
        "sqlcipher": conn.execute("PRAGMA cipher_version").fetchone()[0],
        "sqlcipher_crypto": conn.execute("PRAGMA cipher_provider_version").fetchone()[0],
        "sqlcipher_provider": conn.execute("PRAGMA cipher_provider").fetchone()[0],
        "sqlcipher_sqlite": conn.execute("SELECT sqlite_version()").fetchone()[0],
        "sqlcipher_sqlite_source_id": source_id,
        "sqlcipher_loaded_from_bundle": bool(frozen_root and Path(binding.__file__).is_relative_to(frozen_root)),
        "cryptography_openssl": backend.openssl_version_text(),
        "python_openssl": ssl.OPENSSL_VERSION,
        "python_sqlite": sqlite3.sqlite_version,
        "python_expat": expat.EXPAT_VERSION,
        "python_zlib": zlib.ZLIB_RUNTIME_VERSION,
        "libxml2": ".".join(map(str, etree.LIBXML_VERSION)),
        "libxslt": ".".join(map(str, etree.LIBXSLT_VERSION)),
    }
