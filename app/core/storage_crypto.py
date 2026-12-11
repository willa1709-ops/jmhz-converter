"""Local DPAPI protection and versioned, authenticated portable envelopes."""
from dataclasses import dataclass, field
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

KEY_SIZE = 32
MAX_PORTABLE = 128 * 1024 * 1024
RECOVERY_MAGIC = b"JMHZKEY\x01"
BACKUP_MAGIC = b"JMHZBAK\x01"
DPAPI_MAGIC = b"JMHZDPAPI\x01"


class StorageError(ValueError):
    """Safe diagnostics for callers that handle private artifacts."""


@dataclass(frozen=True)
class StorageKeys:
    secret: bytes = field(repr=False)

    def __post_init__(self):
        if not isinstance(self.secret, bytes) or len(self.secret) != KEY_SIZE:
            raise StorageError("Neplatný klíč chráněného úložiště.")

    def derive(self, purpose):
        return HKDF(algorithm=hashes.SHA256(), length=KEY_SIZE, salt=None,
                    info=b"JMHZ storage v1/" + purpose).derive(self.secret)


def _password_key(passphrase, salt):
    if not isinstance(passphrase, str) or not 16 <= len(passphrase) <= 256:
        raise StorageError("Použijte obnovovací heslo o délce 16 až 256 znaků.")
    return StorageKeys(Scrypt(salt=salt, length=KEY_SIZE, n=2**17, r=8, p=1)
                       .derive(passphrase.encode("utf-8")))


def create_portable(passphrase, magic):
    salt, nonce = os.urandom(16), os.urandom(12)
    return magic + salt + nonce, _password_key(passphrase, salt)


def seal_portable(header, keys, content):
    if len(content) > MAX_PORTABLE:
        raise StorageError("Překročen limit šifrovaného souboru.")
    return header + AESGCM(keys.derive(b"portable envelope")).encrypt(header[-12:], content, header)


def open_portable(content, passphrase, magic, limit=MAX_PORTABLE):
    length = len(magic) + 28
    if not content.startswith(magic) or not length + 16 <= len(content) <= length + limit + 16:
        raise StorageError("Nepodporovaný nebo nadlimitní šifrovaný soubor.")
    header = content[:length]
    keys = _password_key(passphrase, header[len(magic):len(magic) + 16])
    try:
        return AESGCM(keys.derive(b"portable envelope")).decrypt(header[-12:], content[length:], header), keys
    except InvalidTag:
        raise StorageError("Heslo nebo integrita šifrovaného souboru nesouhlasí.") from None


def _dpapi(content, protect):
    if os.name != "nt":
        raise StorageError("Klíč místního úložiště vyžaduje Windows DPAPI.")
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]

    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    operation = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    operation.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.POINTER(Blob),
                          ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    operation.restype = wintypes.BOOL
    source_memory = (ctypes.c_ubyte * len(content)).from_buffer_copy(content)
    label = b"JMHZ Converter encrypted workspace v1"
    entropy_memory = (ctypes.c_ubyte * len(label)).from_buffer_copy(label)
    source, entropy, result = Blob(len(content), source_memory), Blob(len(label), entropy_memory), Blob()
    try:
        # CRYPTPROTECT_UI_FORBIDDEN only. Omitting LOCAL_MACHINE binds to the account.
        if not operation(ctypes.byref(source), None, ctypes.byref(entropy), None, None, 1, ctypes.byref(result)):
            raise StorageError("Místní klíč DPAPI je pro tento účet nedostupný. Použijte obnovovací soubor.")
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.memset(source_memory, 0, len(content))
        if result.data:
            ctypes.memset(result.data, 0, result.size)
            kernel.LocalFree(result.data)


def dpapi_seal(key):
    return DPAPI_MAGIC + _dpapi(key, protect=True)


def dpapi_open(blob):
    if not blob.startswith(DPAPI_MAGIC) or not len(DPAPI_MAGIC) < len(blob) <= 16384:
        raise StorageError("Místní obálka DPAPI je poškozená.")
    return _dpapi(blob[len(DPAPI_MAGIC):], protect=False)
