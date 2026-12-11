"""Build the reviewed SQLCipher wheel without Conan or dynamically linked OpenSSL."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
from urllib.request import urlopen

from wheel_inventory import digest

SOURCES_FILE = Path(__file__).with_name("native-sources.json")
SOURCES = json.loads(SOURCES_FILE.read_text(encoding="utf-8"))


def command(args, cwd, env=None):
    subprocess.run([str(value) for value in args], cwd=cwd, env=env, check=True)


def unpack(name, working, cache):
    source = SOURCES[name]
    archive = working / (name + ".tar.gz")
    if cache is not None:
        shutil.copyfile(cache / archive.name, archive)
    else:
        with urlopen(source["url"], timeout=120) as response, archive.open("xb") as stream:
            shutil.copyfileobj(response, stream)
    if digest(archive) != source["sha256"]:
        raise ValueError(f"Unapproved {name} source archive SHA-256.")
    with tarfile.open(archive, "r:gz") as tar:
        tar.extractall(working, filter="data")
    return working / source["directory"]


def verify_amalgamation(directory):
    for name, approved in SOURCES["amalgamation"].items():
        if digest(directory / name) != approved:
            raise ValueError(f"Unapproved SQLCipher amalgamation {name}.")


def prepare(output, cache):
    with tempfile.TemporaryDirectory(prefix="jmhz-native-") as temporary:
        sources = unpack("sqlcipher", Path(temporary), cache)
        command(["sh", "./configure", "--disable-shared", "--with-tempstore=always"], sources)
        command(["make", "-j4", "sqlite3.c", "sqlite3.h"], sources)
        verify_amalgamation(sources)
        output.mkdir()
        for name in SOURCES["amalgamation"]:
            shutil.copyfile(sources / name, output / name)


def build(amalgamation, output, cache):
    verify_amalgamation(amalgamation)
    with tempfile.TemporaryDirectory(prefix="jmhz-native-") as temporary:
        working = Path(temporary)
        binding = unpack("sqlcipher3", working, cache)
        ssl = unpack("openssl", working, cache)
        options = ["no-shared", "no-tests", "no-apps", "no-module", "no-legacy"]
        if os.name == "nt":
            command(["perl", "Configure", "VC-WIN64A", "no-asm", *options], ssl)
            command(["nmake", "/NOLOGO", "build_libs"], ssl)
        else:
            command(["perl", "Configure", "linux-x86_64", "-fPIC", *options], ssl)
            command(["make", "-j4", "build_libs"], ssl)
        for name in ("sqlite3.c", "sqlite3.h"):
            shutil.copyfile(amalgamation / name, binding / "vendor" / name)
        shutil.copyfile(Path(__file__).with_name("sqlcipher_setup.py"), binding / "setup.py")
        for name in ("pyproject.toml", "setup.cfg"):
            (binding / name).unlink()
        (binding / "pyproject.toml").write_text('[build-system]\nrequires = ["setuptools==84.2.1"]\nbuild-backend = "setuptools.build_meta"\n', encoding="utf-8")
        shutil.copyfile(ssl / "LICENSE.txt", binding / "LICENSE.OpenSSL.txt")
        shutil.copyfile(amalgamation / "LICENSE.md", binding / "LICENSE.SQLCipher.txt")
        shutil.copyfile(amalgamation / "SQLITE_LICENSE.md", binding / "LICENSE.SQLite.txt")
        env = dict(os.environ, JMHZ_OPENSSL_SOURCE=str(ssl), JMHZ_BINDING_VERSION=SOURCES["sqlcipher3"]["version"])
        command([sys.executable, "-m", "pip", "wheel", "--no-index", "--no-build-isolation", "--no-deps",
                 "--wheel-dir", output, "."], binding, env)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=lambda p: Path(p).resolve())
    parser.add_argument("--amalgamation", type=Path, help="Build from this prepared amalgamation. Omit to prepare it.")
    parser.add_argument("--source-cache", type=Path, help="Read the exact pinned archives from an offline directory.")
    args = parser.parse_args()
    if args.amalgamation is None:
        prepare(args.output, args.source_cache)
    else:
        build(args.amalgamation, args.output, args.source_cache)
