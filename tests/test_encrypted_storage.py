"""Exercise the protected data path with generated records and ephemeral keys."""
import hashlib
import errno
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from app.core.backups import create_backup, restore_backup, digest
from app.core.organizations import OrganizationWorkspace
from app.core.receipts import import_receipt, receipt_detail, save_original
from app.core.remediation import cases
from test_monthly_packet import workspace_case
from test_receipts import response

pytest.importorskip("sqlcipher3")
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from app.core import encrypted_workspace as secure
from app.core.storage_crypto import StorageError

RECOVERY = "synthetic recovery phrase for tests"
PASSWORD = "synthetic backup phrase for tests"
PERSON = b"SYNTHETIC-PRIVATE-RECEIPT-419"


@pytest.fixture
def protection():
    if os.name == "nt":
        return secure.dpapi_seal, secure.dpapi_open
    # In-memory account surrogate for Linux tests. Windows CI uses real DPAPI.
    aead = AESGCM(AESGCM.generate_key(256))

    def protect(secret):
        nonce = os.urandom(12)
        return nonce + aead.encrypt(nonce, secret, None)

    def unprotect(blob):
        return aead.decrypt(blob[:12], blob[12:], None)

    return protect, unprotect


def activate(root, tmp, protection):
    tmp.mkdir()
    recovery = tmp / "recovery.jmhzkey"
    secure.initialize_workspace(root, tmp / "exports", recovery, RECOVERY, protect=protection[0])
    return secure.open_workspace(root, tmp / "exports", unprotect=protection[1]), recovery


def test_migration_encrypted_db_and_journal_and_explicit_xml_exports(tmp_path, protection):
    legacy, org, _, _, imported, draft = workspace_case(tmp_path / "source")
    from app.core.submission_plans import history, record_plan
    record_plan(legacy, org.id, imported.id, draft, 0)
    content = response(status="ERROR", body=("OK", "OK", "ERROR")).replace(b"errMsg=\"\"", b'errMsg="' + PERSON + b'"')
    receipt = import_receipt(legacy, org.id, imported.id, draft, content, True)
    expected_receipt = receipt_detail(legacy, org.id, imported.id, receipt)
    legacy_db = legacy.organization_directory(org.id) / "workspace.sqlite3"
    source_hash = digest(legacy_db)
    vault, recovery = activate(legacy.root, tmp_path / "keys", protection)
    assert legacy_db.read_bytes().startswith(b"SQLite format 3")
    assert digest(legacy_db) == source_hash
    assert (vault.root / secure.LOCAL_KEY).read_bytes() != vault.storage_keys.secret
    assert vault.storage_keys.secret not in recovery.read_bytes()
    assert history(vault, org.id, imported.period)[0]["mode"] == "R"
    assert receipt_detail(vault, org.id, imported.id, receipt) == expected_receipt
    assert cases(vault, org.id, imported.period)
    assert vault.get_import(org.id, imported.id).source == imported.source

    vault_db = vault.organization_directory(org.id) / "workspace.sqlite3"
    with sqlite3.connect(vault_db) as plain:
        with pytest.raises(sqlite3.DatabaseError):
            plain.execute("SELECT * FROM owner").fetchall()
    plain.close()
    with vault._data(org.id) as conn:
        stamp = "SYNTHETIC-PRIVATE-WAL-419"
        assert conn.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        conn.execute("UPDATE processing_receipts SET created_at=? WHERE id=?", (stamp, receipt))
        conn.commit()
        wal = vault_db.with_name(vault_db.name + "-wal")
        assert wal.is_file() and wal.stat().st_size > 32
        assert stamp.encode("ascii") not in wal.read_bytes()
    assert PERSON not in vault_db.read_bytes()
    assert all(not p.read_bytes().startswith(b"SQLite format 3") for p in (vault_db, vault.registry))
    with pytest.raises(ValueError):
        OrganizationWorkspace(legacy.root)
    with pytest.raises(ValueError):
        legacy.get_import(org.id, imported.id)
    with pytest.raises(ValueError):
        vault.write_draft(org.id, imported.id, draft)
    with pytest.raises(ValueError):
        save_original(vault, org.id, imported.id, receipt, tmp_path / "unprotected.xml")
    exported = vault.write_draft(org.id, imported.id, draft, export=True)
    original = save_original(vault, org.id, imported.id, receipt)
    assert vault.root not in exported.parents
    assert exported.read_bytes() == vault.draft_bytes(org.id, imported.id, draft)
    assert original.read_bytes() == content
    assert not list(vault.root.rglob("*.xml"))


@pytest.mark.parametrize("failure_point", ["copy", "activate"])
def test_failed_migration_leaves_original_usable_and_retryable(tmp_path, protection, monkeypatch, failure_point):
    legacy, org, _, _, imported, draft = workspace_case(tmp_path / "source")
    raw = legacy.draft_bytes(org.id, imported.id, draft)
    original = {p: digest(p) for p in (legacy.registry, legacy.organization_directory(org.id) / "workspace.sqlite3")}
    recovery = tmp_path / "interrupted.jmhzkey"
    exporter = secure.export_database
    rename = Path.rename

    def fail_copy(source, source_key, destination, destination_key):
        if source.name == "workspace.sqlite3":
            raise OSError("synthetic migration stop")
        return exporter(source, source_key, destination, destination_key)

    def fail_activation(source, destination):
        if destination.name == secure.GENERATION:
            raise OSError("synthetic activation stop")
        return rename(source, destination)

    with monkeypatch.context() as patch:
        if failure_point == "copy":
            patch.setattr(secure, "export_database", fail_copy)
        else:
            patch.setattr(Path, "rename", fail_activation)
        with pytest.raises(OSError):
            secure.initialize_workspace(legacy.root, None, recovery, RECOVERY, protect=protection[0])
    assert not (legacy.root / secure.GENERATION).exists()
    assert not list(legacy.root.glob(".encrypted-*"))
    assert {p: digest(p) for p in original} == original
    assert OrganizationWorkspace(legacy.root).draft_bytes(org.id, imported.id, draft) == raw
    vault, _ = activate(legacy.root, tmp_path / "retry", protection)
    assert vault.draft_bytes(org.id, imported.id, draft) == raw


def test_recovery_on_second_workspace_and_encrypted_backup(tmp_path, protection):
    legacy, org, _, _, imported, draft = workspace_case(tmp_path / "source")
    vault, _ = activate(legacy.root, tmp_path / "keys", protection)
    backup = tmp_path / "backup.jmhzbak"
    with pytest.raises(ValueError):
        create_backup(vault, org.id, backup)
    raw = vault.draft_bytes(org.id, imported.id, draft)
    report = create_backup(vault, org.id, backup, passphrase=PASSWORD)
    content = backup.read_bytes()
    assert content.startswith(b"JMHZBAK")
    assert raw not in content and org.name.encode() not in content
    wrong = tmp_path / "damaged.jmhzbak"
    wrong.write_bytes(content[:-1] + bytes((content[-1] ^ 1,)))
    other, _ = activate(tmp_path / "new-station", tmp_path / "new-keys", protection)
    assert vault.storage_keys != other.storage_keys
    with pytest.raises(StorageError):
        restore_backup(other, wrong, hashlib.sha256(wrong.read_bytes()).hexdigest(), passphrase=PASSWORD)
    with pytest.raises(StorageError):
        restore_backup(other, backup, report["sha256"], passphrase="incorrect synthetic phrase")
    assert not other.organizations()
    restored = restore_backup(other, backup, report["sha256"], passphrase=PASSWORD)
    assert restored == org
    assert other.draft_bytes(org.id, imported.id, draft) == raw
    assert not list(other.root.glob(".restore-*"))
    with pytest.raises(ValueError):
        restore_backup(other, backup, report["sha256"], passphrase=PASSWORD)


def test_lost_dpapi_binding_can_be_restored_with_verified_recovery(tmp_path, protection):
    legacy, org, _, _, imported, draft = workspace_case(tmp_path / "source")
    expected = legacy.draft_bytes(org.id, imported.id, draft)
    vault, recovery = activate(legacy.root, tmp_path / "keys", protection)
    local = vault.root / secure.LOCAL_KEY
    local.unlink()
    with pytest.raises(StorageError):
        secure.open_workspace(legacy.root, unprotect=protection[1])
    with pytest.raises(StorageError):
        secure.recover_workspace(legacy.root, None, recovery, "incorrect synthetic phrase", protect=protection[0])
    assert not local.exists()
    _, wrong_key = activate(tmp_path / "unrelated", tmp_path / "unrelated-keys", protection)
    with pytest.raises(sqlite3.DatabaseError):
        secure.recover_workspace(legacy.root, None, wrong_key, RECOVERY, protect=protection[0])
    assert not local.exists()
    secure.recover_workspace(legacy.root, None, recovery, RECOVERY, protect=protection[0])
    recovered = secure.open_workspace(legacy.root, unprotect=protection[1])
    assert recovered.draft_bytes(org.id, imported.id, draft) == expected


def test_process_exit_during_migration_has_no_plaintext_stage_and_releases_lock(tmp_path, protection):
    legacy, org, _, _, imported, draft = workspace_case(tmp_path / "source")
    expected = legacy.draft_bytes(org.id, imported.id, draft)
    code = """
import os
import sys
from pathlib import Path
from secrets import token_urlsafe
from app.core import encrypted_workspace as secure
export = secure.export_database
def interrupt_after_copy(*args):
    export(*args)
    os._exit(73)
secure.export_database = interrupt_after_copy
secure.initialize_workspace(Path(sys.argv[1]), None, Path(sys.argv[2]), token_urlsafe(24))
"""
    recovery = tmp_path / "interrupted.jmhzkey"
    result = subprocess.run([sys.executable, "-c", code, str(legacy.root), str(recovery)],
                            cwd=Path(__file__).resolve().parents[1], timeout=30)
    assert result.returncode == 73
    assert not (legacy.root / secure.GENERATION).exists()
    assert not recovery.exists()
    interrupted, = legacy.root.glob(".encrypted-*")
    verified_copy = interrupted / secure.GENERATION / secure.REGISTRY
    assert verified_copy.stat().st_size > 0
    assert not verified_copy.read_bytes().startswith(b"SQLite format 3")
    assert OrganizationWorkspace(legacy.root).draft_bytes(org.id, imported.id, draft) == expected
    vault, _ = activate(legacy.root, tmp_path / "retry", protection)
    assert vault.draft_bytes(org.id, imported.id, draft) == expected


def test_migration_protects_auxiliary_database_blobs(tmp_path, protection):
    from app.definitions.library import DefinitionLibrary
    from app.mapping import Profile
    from app.storage import Store

    configuration = tmp_path / "old-config"
    configuration.mkdir()
    doc = tmp_path / "synthetic.txt"
    doc.write_bytes(PERSON)
    old_library = DefinitionLibrary(configuration / "definitions.sqlite3")
    record = old_library.import_document(doc, "https://example.invalid/synthetic", "1", "methodology")
    profile = Profile.default()
    Store(configuration / "config.sqlite3").save_profile(profile)
    vault = secure.initialize_workspace(tmp_path / "source", None, tmp_path / "aux.jmhzkey", RECOVERY,
                                       protect=protection[0], legacy_configuration=configuration)
    definitions = "definitions.sqlite3"
    assert DefinitionLibrary(vault.root / definitions, vault.auxiliary_key(definitions)).get(record) == old_library.get(record)
    assert PERSON not in (vault.root / definitions).read_bytes()
    config = "config.sqlite3"
    assert Store(vault.root / config, vault.auxiliary_key(config)).load_profile(profile.name) == profile


def test_window_exports_xml_only_after_confirmation(tmp_path, protection, monkeypatch):
    from app.ui.organizations_window import OrganizationsWindow
    from app.ui.qt_compat import QtWidgets, dispose_window, enum

    legacy, org, _, _, imported, draft = workspace_case(tmp_path / "source")
    vault, _ = activate(legacy.root, tmp_path / "keys", protection)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = OrganizationsWindow(workspace=vault)
    try:
        window.period.setText(imported.period.iso)
        window.select_organization(org.id)
        window.draft_id = draft
        message = QtWidgets.QMessageBox
        monkeypatch.setattr(message, "question", lambda *args: enum(message, "StandardButton", "No"))
        window.write_draft()
        assert not vault.export_root.exists()
        monkeypatch.setattr(message, "question", lambda *args: enum(message, "StandardButton", "Yes"))
        monkeypatch.setattr(window, "workflow_message", lambda *args: None)
        window.write_draft()
        copy, = vault.export_root.rglob("*.draft.xml")
        assert copy.read_bytes() == vault.draft_bytes(org.id, imported.id, draft)
    finally:
        dispose_window(window)


@pytest.mark.parametrize("phase", ["database", "recovery"])
def test_disk_full_does_not_publish_or_change_originals(tmp_path, protection, monkeypatch, capfd, phase):
    legacy, org, _, _, imported, draft = workspace_case(tmp_path / "source")
    expected = legacy.draft_bytes(org.id, imported.id, draft)
    files = (legacy.registry, legacy.organization_directory(org.id) / "workspace.sqlite3")
    originals = [digest(path) for path in files]
    recovery = tmp_path / "blocked.jmhzkey"
    export, write = secure.export_database, secure.write_private

    def disk_full_export(source, source_key, destination, destination_key):
        export(source, source_key, destination, destination_key)
        if source.name == "workspace.sqlite3" and phase == "database":
            raise OSError(errno.ENOSPC, "synthetic full data volume")

    def disk_full_recovery(path, *args, **kwargs):
        if path == recovery and phase == "recovery":
            raise OSError(errno.ENOSPC, "synthetic full recovery volume")
        return write(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(secure, "export_database", disk_full_export)
        patch.setattr(secure, "write_private", disk_full_recovery)
        with pytest.raises(OSError) as exc:
            secure.initialize_workspace(legacy.root, None, recovery, RECOVERY, protect=protection[0])
    assert exc.value.errno == errno.ENOSPC
    assert not (legacy.root / secure.GENERATION).exists()
    assert not recovery.exists()
    assert not list(legacy.root.glob(".encrypted-*"))
    assert [digest(path) for path in files] == originals
    assert capfd.readouterr() == ("", "")
    vault, wrapped = activate(legacy.root, tmp_path / "retry", protection)
    snapshot = digest(vault.registry), digest(wrapped)
    with pytest.raises(StorageError, match="již existuje"):
        secure.initialize_workspace(legacy.root, None, wrapped, RECOVERY, protect=protection[0])
    assert (digest(vault.registry), digest(wrapped)) == snapshot
    assert vault.draft_bytes(org.id, imported.id, draft) == expected


@pytest.mark.skipif(sys.platform != "linux", reason="Linux kernel file-size limit")
def test_kernel_refuses_database_writes_without_activating_migration(tmp_path, protection):
    legacy, org, _, _, imported, draft = workspace_case(tmp_path / "source")
    expected = legacy.draft_bytes(org.id, imported.id, draft)
    old_db = legacy.organization_directory(org.id) / "workspace.sqlite3"
    originals = digest(legacy.registry), digest(old_db)
    script = """
import resource, signal, sqlite3, sys
from pathlib import Path
from secrets import token_urlsafe
from app.core.encrypted_workspace import initialize_workspace

resource.setrlimit(resource.RLIMIT_FSIZE, (4096, 4096))
signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
try:
    initialize_workspace(Path(sys.argv[1]), None, Path(sys.argv[2]), token_urlsafe(24))
except sqlite3.DatabaseError:
    sys.exit(71)
"""
    result = subprocess.run([sys.executable, "-c", script, str(legacy.root), str(tmp_path / "failed.jmhzkey")],
                            cwd=Path(__file__).resolve().parents[1], capture_output=True, timeout=30)
    assert result.returncode == 71
    assert (result.stdout, result.stderr) == (b"", b"")
    assert (digest(legacy.registry), digest(old_db)) == originals
    assert not (legacy.root / secure.GENERATION).exists()
    assert not list(legacy.root.glob(".encrypted-*"))
    vault, _ = activate(legacy.root, tmp_path / "retry", protection)
    assert vault.draft_bytes(org.id, imported.id, draft) == expected


@pytest.mark.parametrize("damage", ["sqlite", "xml_hash"])
def test_corrupt_migration_input_preserves_original_with_safe_diagnostics(tmp_path, protection, capfd, damage):
    legacy, org, _, _, _, draft = workspace_case(tmp_path / "source")
    path = legacy.organization_directory(org.id) / "workspace.sqlite3"
    if damage == "sqlite":
        path.write_bytes(PERSON)
    else:
        with legacy._data(org.id) as db:
            db.execute("UPDATE drafts SET xml=? WHERE id=?", (PERSON, draft))
    original = digest(path), digest(legacy.registry)
    with pytest.raises((sqlite3.DatabaseError, ValueError)) as exc:
        secure.initialize_workspace(legacy.root, None, tmp_path / "failed.jmhzkey", RECOVERY, protect=protection[0])
    assert PERSON.decode() not in str(exc.value)
    assert capfd.readouterr() == ("", "")
    assert (digest(path), digest(legacy.registry)) == original
    assert not (legacy.root / secure.GENERATION).exists()
    assert not list(legacy.root.glob(".encrypted-*"))


def test_portable_restore_never_writes_plaintext_sqlite_member(tmp_path, protection, monkeypatch):
    import io
    import json
    from zipfile import ZipFile
    from app.core import backups
    from app.core.storage_crypto import BACKUP_MAGIC, create_portable, seal_portable

    legacy, org, _, _, _, _ = workspace_case(tmp_path / "source")
    raw = (legacy.organization_directory(org.id) / "workspace.sqlite3").read_bytes()
    dest, _ = activate(tmp_path / "destination", tmp_path / "protected", protection)
    header, keys = create_portable(PASSWORD, BACKUP_MAGIC)
    member = "database/workspace.sqlite3"
    with io.BytesIO() as data:
        with ZipFile(data, "w") as archive:
            archive.writestr("manifest.json", json.dumps({"format_version": 1, "encryption": "aes256gcm-sqlcipher",
                "files": {member: hashlib.sha256(raw).hexdigest(), "metadata.json": hashlib.sha256(b"{}").hexdigest()}}))
            archive.writestr(member, raw)
            archive.writestr("metadata.json", b"{}")
        encrypted = seal_portable(header, keys, data.getvalue())
    package = tmp_path / "synthetic.jmhzbak"
    package.write_bytes(encrypted)

    def no_file(path):
        pytest.fail("A plaintext SQLite member reached disk staging.")

    monkeypatch.setattr(backups, "open_private", no_file)
    with pytest.raises(ValueError, match="nešifrovanou databázi"):
        restore_backup(dest, package, digest(package), passphrase=PASSWORD)
    assert not dest.organizations()
    assert not list(dest.root.glob(".restore-*"))
