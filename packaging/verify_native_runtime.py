"""Enforce reviewed native versions independently of Python advisory metadata."""
import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
SOURCES = json.loads((ROOT / "packaging/native-sources.json").read_text(encoding="utf-8"))


def verify(versions, platform, *, frozen=False):
    exact = {"sqlcipher3": SOURCES["sqlcipher3"]["version"], "sqlcipher_provider": "openssl",
             "sqlcipher_sqlite": "3.54.1", "qt": "6.12.1", "lxml": "6.2.1"}
    # These are the versions with backports shipped in the hash-pinned lxml wheel.
    exact.update({"libxml2": "2.11.9", "libxslt": "1.1.45"} if platform == "windows"
                 else {"libxml2": "2.14.6", "libxslt": "1.1.43"})
    for key, expected in exact.items():
        if versions.get(key) != expected:
            raise ValueError(f"Expected {key} {expected}, reported {versions.get(key)}.")
    for key, expected in {"sqlcipher": SOURCES["sqlcipher"]["version"],
                          "sqlcipher_crypto": "OpenSSL " + SOURCES["openssl"]["version"],
                          "cryptography_openssl": "OpenSSL 4.1.1"}.items():
        value = versions.get(key, "")
        if value != expected and not value.startswith(expected + " "):
            raise ValueError(f"Expected {key} {expected}, reported {value}.")
    if platform == "windows" and " ".join(versions["python_openssl"].split()[:2]) != "OpenSSL 3.5.10":
        raise ValueError(f"Unreviewed OpenSSL from the Windows Python runtime: {versions['python_openssl']}.")
    if frozen and not versions.get("sqlcipher_loaded_from_bundle"):
        raise ValueError("The executing SQLCipher binary was not loaded from the distribution.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platform", required=True, choices=["linux", "windows"])
    args = parser.parse_args()
    sys.path.insert(0, str(ROOT))
    from app.core.cipher_database import cipher_connection
    from app.platforms.native_versions import native_versions
    from app.ui.qt_compat import QtCore
    from lxml import etree
    with cipher_connection(":memory:", os.urandom(32)) as db:
        report = dict(native_versions(db), qt=QtCore.qVersion(), lxml=etree.LXML_VERSION)
        report["lxml"] = ".".join(map(str, report["lxml"][:3]))
    print(json.dumps(report, indent=2), flush=True)
    verify(report, args.platform)
