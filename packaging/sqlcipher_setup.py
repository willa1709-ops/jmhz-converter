"""Link the upstream binding and amalgamation against the pinned static provider."""
import os
from pathlib import Path

from setuptools import Extension, setup

ssl = Path(os.environ["JMHZ_OPENSSL_SOURCE"])
windows = os.name == "nt"
macros = {
    "MODULE_NAME": '"sqlcipher3.dbapi2"',
    "SQLITE_HAS_CODEC": "1",
    "SQLCIPHER_CRYPTO_OPENSSL": "1",
    "SQLITE_EXTRA_INIT": "sqlcipher_extra_init",
    "SQLITE_EXTRA_INIT_MUTEXED": "sqlcipher_extra_init",
    "SQLITE_EXTRA_SHUTDOWN": "sqlcipher_extra_shutdown",
    "SQLITE_OMIT_LOAD_EXTENSION": "1",
    "SQLCIPHER_OMIT_DEFAULT_LOGGING": "1",
    "SQLITE_TEMP_STORE": "3",
    "SQLITE_THREADSAFE": "1",
    "HAVE_STDINT_H": "1",
}
module = Extension(
    "sqlcipher3._sqlite3",
    sources=[str(path) for path in sorted(Path("src").glob("*.c"))] + ["vendor/sqlite3.c"],
    include_dirs=["vendor", str(ssl / "include")],
    define_macros=list(macros.items()),
    extra_objects=[str(ssl / ("libcrypto.lib" if windows else "libcrypto.a"))],
    libraries=["advapi32", "bcrypt", "crypt32", "gdi32", "user32", "ws2_32"] if windows else ["m", "dl", "pthread"],
    extra_link_args=[] if windows else ["-Wl,--exclude-libs,ALL"],
)
setup(name="sqlcipher3", version=os.environ["JMHZ_BINDING_VERSION"], packages=["sqlcipher3"],
      license_files=["LICENSE*"], ext_modules=[module])
