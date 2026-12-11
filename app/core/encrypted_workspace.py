"""Publish a verified encrypted generation and retain the original legacy database set."""
from contextlib import contextmanager, ExitStack
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4

from app.core.cipher_database import cipher_connection, export_database, verify_integrity
from app.core.organizations import OrganizationWorkspace
from app.core.private_files import local_path, open_private, write_private
from app.core.storage_crypto import (KEY_SIZE, RECOVERY_MAGIC, StorageError, StorageKeys,
                                     create_portable, dpapi_open, dpapi_seal, open_portable, seal_portable)

GENERATION = "encrypted-v1"
LOCAL_KEY = "local-key.dpapi"
REGISTRY = "registry.sqlite3"
AUXILIARY_DATABASES = ("config.sqlite3", "definitions.sqlite3")


@contextmanager
def _initialization_lock(root):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = local_path(root / ".storage.lock")
    try:
        with open_private(path) as handle:
            handle.write(b"0")
    except FileExistsError:
        pass
    with path.open("r+b") as handle:
        try:
            if os.name == "nt":
                from msvcrt import locking, LK_NBLCK
                locking(handle.fileno(), LK_NBLCK, 1)
            else:
                from fcntl import flock, LOCK_EX, LOCK_NB
                flock(handle.fileno(), LOCK_EX | LOCK_NB)
        except OSError:
            raise StorageError("Úložiště právě inicializuje jiný proces.") from None
        yield


def _read_bounded(path, limit):
    with path.open("rb") as stream:
        value = stream.read(limit + 1)
    if not value or len(value) > limit:
        raise StorageError("Nepodporovaný nebo nadlimitní soubor.")
    return value


def _generation(root):
    return local_path(root / GENERATION)


def _paths(root, handles, legacy_registry):
    if not legacy_registry.exists():
        if (root / "organizations").exists():
            raise StorageError("Chybí původní registr organizací.")
        return []
    guard = handles.enter_context(cipher_connection(legacy_registry, None))
    guard.execute("BEGIN IMMEDIATE")
    ids = {row[0] for row in guard.execute("SELECT id FROM organizations")}
    organization_root = local_path(root / "organizations")
    paths = [(legacy_registry, Path(REGISTRY), b"registry")]
    if organization_root.is_dir():
        if any(local_path(child / "workspace.sqlite3").is_file() and child.name not in ids
               for child in organization_root.iterdir() if child.is_dir()):
            raise StorageError("Původní prostor obsahuje organizační databázi mimo registr.")
    for identifier in sorted(ids):
        if str(UUID(identifier)) != identifier:
            raise StorageError("Neplatná identita v původním registru.")
        path = local_path(organization_root / identifier / "workspace.sqlite3")
        if not path.exists():
            continue  # An organization can be registered before it has any data.
        guard = handles.enter_context(cipher_connection(path, None))
        guard.execute("BEGIN IMMEDIATE")
        from app.core.backups import _verify_snapshot
        _verify_snapshot(guard, identifier)
        paths.append((path, path.relative_to(root), b"organization/" + identifier.encode("ascii")))
    return paths


def initialize_workspace(root, export_root, recovery_path, passphrase, *, protect=dpapi_seal, legacy_configuration=None):
    root, recovery_path = local_path(root), local_path(recovery_path)
    if recovery_path.is_relative_to(root):
        raise StorageError("Obnovovací soubor uložte mimo datový prostor.")
    active = _generation(root)
    with _initialization_lock(root), ExitStack() as handles:
        if active.exists():
            raise StorageError("Chráněný prostor již existuje.")
        planned = _paths(root, handles, local_path(root / REGISTRY))
        if legacy_configuration is not None:
            for name in AUXILIARY_DATABASES:
                old = local_path(legacy_configuration / name)
                if old.is_file():
                    guard = handles.enter_context(cipher_connection(old, None))
                    guard.execute("BEGIN IMMEDIATE")
                    planned.append((old, Path(name), b"auxiliary/" + name.encode("ascii")))
        key = StorageKeys(os.urandom(KEY_SIZE))
        header, recovery_keys = create_portable(passphrase, RECOVERY_MAGIC)
        with TemporaryDirectory(prefix=".encrypted-", dir=str(root)) as staging:
            stage = Path(staging) / GENERATION
            stage.mkdir(mode=0o700)
            for original, relative, purpose in planned:
                target = stage / relative
                target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                export_database(original, None, target, key.derive(purpose))
            OrganizationWorkspace(stage, storage_keys=key, export_root=export_root)
            write_private(stage / LOCAL_KEY, protect(key.secret), durable=True)
            # The operator must have a recoverable record before activation.
            write_private(recovery_path, seal_portable(header, recovery_keys, key.secret), durable=True)
            stage.rename(active)
    return OrganizationWorkspace(active, storage_keys=key, export_root=export_root)


def open_workspace(root, export_root=None, *, unprotect=dpapi_open):
    active = _generation(local_path(root))
    try:
        protected = _read_bounded(local_path(active / LOCAL_KEY), 16384)
        if not local_path(active / REGISTRY).is_file():
            raise StorageError("Chybí šifrovaný registr.")
        key = StorageKeys(unprotect(protected))
        return OrganizationWorkspace(active, storage_keys=key, export_root=export_root)
    except OSError:
        raise StorageError("Chybí soubor chráněného úložiště nebo je nepřístupný.") from None


def recover_workspace(root, export_root, recovery_path, passphrase, *, protect=dpapi_seal):
    root = local_path(root)
    active = _generation(root)
    secret, _ = open_portable(_read_bounded(local_path(recovery_path), 256), passphrase, RECOVERY_MAGIC, KEY_SIZE)
    key = StorageKeys(secret)
    with _initialization_lock(root):
        registry = local_path(active / REGISTRY)
        with cipher_connection(registry, key.derive(b"registry"), read_only=True) as db:
            verify_integrity(db, True)
        replacement = active / (".local-key-" + uuid4().hex)
        try:
            write_private(replacement, protect(secret), durable=True)
            replacement.replace(local_path(active / LOCAL_KEY))
        finally:
            replacement.unlink(missing_ok=True)
    return OrganizationWorkspace(active, storage_keys=key, export_root=export_root)
