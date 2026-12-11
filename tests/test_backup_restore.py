from pathlib import Path
import os
import shutil
import subprocess
import sys

import pytest

from app.core.backups import create_backup, restore_backup
from app.core.database import database
from app.core.organizations import OrganizationWorkspace
from app.core.submission_plans import record_plan, history
from test_monthly_packet import workspace_case, employer_case


def test_organization_snapshot_restores_data_totals_xml_and_lineage_without_mixing(tmp_path):
    source, org, other, data, imported, draft = workspace_case(tmp_path / "source")
    record_plan(source, org.id, imported.id, draft, 0)
    archive = tmp_path / "private.zip"
    report = create_backup(source, org.id, archive)
    assert report["encryption"] == "none"
    restored = OrganizationWorkspace(tmp_path / "restored")
    restored_org = restore_backup(restored, archive, report["sha256"])
    assert restored_org == org
    assert restored.get_import(org.id, imported.id).source == imported.source
    assert restored.draft_bytes(org.id, imported.id, draft) == source.draft_bytes(org.id, imported.id, draft)
    assert history(restored, org.id, imported.period)[0]["mode"] == "R"
    assert [o.id for o in restored.organizations()] == [org.id]
    with pytest.raises(ValueError):
        restored.get_import(other.id, imported.id)
    with pytest.raises(ValueError):
        restore_backup(restored, archive, report["sha256"])
    with pytest.raises(ValueError):
        create_backup(source, org.id, archive)


def test_changed_archive_or_wrong_hash_never_creates_an_organization(tmp_path):
    source, org, _, _, _, _ = workspace_case(tmp_path / "source")
    archive = tmp_path / "private.zip"
    pin = create_backup(source, org.id, archive)["sha256"]
    restored = OrganizationWorkspace(tmp_path / "restored")
    with pytest.raises(ValueError):
        restore_backup(restored, archive, "0" * 64)
    with archive.open("ab") as stream:
        stream.write(b"changed")
    with pytest.raises(ValueError):
        restore_backup(restored, archive, pin)
    assert not restored.organizations()


def test_restore_unpack_uses_the_same_private_bytes_as_the_hash(tmp_path, monkeypatch):
    from app.core import backups

    source, org, _, _, _, _ = workspace_case(tmp_path / "source")
    archive = tmp_path / "private.zip"
    pin = create_backup(source, org.id, archive)["sha256"]
    restored = OrganizationWorkspace(tmp_path / "restored")
    zip_file = backups.ZipFile

    def unpack(staged, *args, **kwargs):
        assert hasattr(staged, "read")
        # Share-mode rules on Windows may prevent replacement while the source
        # handle is open, but the verified stage must still back decompression.
        if os.name == "posix":
            changed = tmp_path / "changed.zip"
            changed.write_bytes(b"synthetic replacement")
            changed.replace(archive)
        return zip_file(staged, *args, **kwargs)

    monkeypatch.setattr(backups, "ZipFile", unpack)
    assert restore_backup(restored, archive, pin) == org
    assert not list(restored.root.glob(".restore-*"))


def test_backup_rejects_an_existing_draft_with_a_bad_application_hash(tmp_path):
    source, org, _, _, _, draft = workspace_case(tmp_path / "source")
    with source._data(org.id) as db:
        db.execute("UPDATE drafts SET xml=? WHERE id=?", (b"synthetic corruption", draft))
    archive = tmp_path / "private.zip"
    with pytest.raises(ValueError, match="poškozené pracovní XML"):
        create_backup(source, org.id, archive)
    assert not archive.exists()
    assert not list(source.organization_directory(org.id).glob(".backup-*"))


def exercise_sensitive_files(root):
    from app.core.receipts import import_receipt, save_original
    from test_receipts import response

    source, org, _, _, imported, draft = workspace_case(root / "source")
    raw = response()
    receipt = import_receipt(source, org.id, imported.id, draft, raw, True)
    original = root / "synthetic-receipt.xml"
    save_original(source, org.id, imported.id, receipt, original)
    assert original.read_bytes() == raw
    xml = source.write_draft(org.id, imported.id, draft)
    db_path = source.organization_directory(org.id) / "workspace.sqlite3"
    with database(db_path) as db:
        assert db.execute("PRAGMA temp_store").fetchone()[0] == 2
        db.execute("PRAGMA journal_mode=PERSIST")
        db.execute("UPDATE owner SET organization_id=?", (org.id,))
    journal = db_path.with_name("workspace.sqlite3-journal")
    assert journal.is_file()
    archive = root / "synthetic-backup.zip"
    pin = create_backup(source, org.id, archive)["sha256"]
    restored = OrganizationWorkspace(root / "restored")
    restore_backup(restored, archive, pin)
    assert restored.draft_bytes(org.id, imported.id, draft) == xml.read_bytes()
    assert not list(restored.root.glob(".restore-*"))
    assert not list(db_path.parent.glob(".backup-*"))
    return [original, xml, source.registry, db_path, journal, archive, restored.registry,
            restored.organization_directory(org.id) / "workspace.sqlite3"]


@pytest.mark.skipif(os.name != "posix", reason="POSIX modes")
def test_sensitive_files_are_private_at_creation_under_umask_022(tmp_path):
    previous = os.umask(0o022)
    try:
        paths = exercise_sensitive_files(tmp_path)
    finally:
        os.umask(previous)
    assert all(path.stat().st_mode & 0o777 == 0o600 for path in paths)


@pytest.mark.skipif(sys.platform != "win32" or sys.getwindowsversion().build < 22000,
                    reason="Modern Windows NTFS and PowerShell check")
def test_windows_acl_for_databases_journal_backup_and_exports(tmp_path):
    script = Path(__file__).resolve().parents[1] / "packaging" / "configure-data-acl.ps1"
    root = tmp_path / "Synthetic Žluťoučký data"
    run = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
           "-File", str(script), "-DataRoot", str(root)]
    subprocess.run(run, check=True, timeout=60)
    paths = exercise_sensitive_files(root)
    subprocess.run(run + ["-VerifyOnly"], check=True, timeout=60)
    subprocess.run(["icacls.exe", str(paths[0]), "/grant", "*S-1-5-32-545:(R)"],
                   check=True, timeout=30)
    assert subprocess.run(run + ["-VerifyOnly"], capture_output=True, timeout=60).returncode != 0
    subprocess.run(run, check=True, timeout=60)
    subprocess.run(run + ["-VerifyOnly"], check=True, timeout=60)


def test_backup_preserves_old_offline_definitions_and_relocates_only_storage_paths(tmp_path, monkeypatch):
    from app.core.packages import build_package, install_package
    from app.core.models import SourceRow, SourceTable
    from test_employee_xml import case, OFFICIAL
    data = case()
    workspace = OrganizationWorkspace(tmp_path / "source")
    org = workspace.register("Synthetic", "00000001", "0000000001")
    archive = tmp_path / "defs.zip"
    monthly, employer = employer_case(2026)
    pin = build_package(data[0], archive, "synthetic", "1", OFFICIAL, employee_profile=data[1], monthly_profile=monthly)["manifest_sha256"]
    package = install_package(archive, workspace.root / "definition-packages", pin)
    workspace.set_profile(package_directory=package.directory, approved_sha256=pin)
    imported = workspace.import_table(org.id, data[3].period, SourceTable(tuple(data[2]), (SourceRow(2, data[2]),)))
    backup = tmp_path / "backup.zip"
    report = create_backup(workspace, org.id, backup)
    restored = OrganizationWorkspace(tmp_path / "restored")
    original = Path.rename
    def fail_snapshot(path, target):
        if path.name == "workspace.sqlite3":
            raise OSError("synthetic disk failure")
        return original(path, target)
    monkeypatch.setattr(Path, "rename", fail_snapshot)
    with pytest.raises(OSError):
        restore_backup(restored, backup, report["sha256"])
    assert not restored.organizations()
    assert not list((restored.root / "definition-packages").rglob("manifest.json"))
    monkeypatch.setattr(Path, "rename", original)
    restore_backup(restored, backup, report["sha256"])
    shutil.rmtree(workspace.root)  # Recovery must not depend on the original absolute paths.
    copied = restored.get_import(org.id, imported.id)
    assert copied.definition["sha256"] == pin and copied.profile == imported.profile
    assert str(restored.root) in copied.definition["directory"]
    assert not restored.analyze(org.id, imported.id).payroll.issues
    employer_id = restored.import_employer_table(org.id, imported.id, employer, monthly)
    _, result = restored.prepare_monthly_draft(org.id, imported.id, employer_id, data[1], data[4], OFFICIAL)
    assert result.xsd_valid  # Uses the recovered, pinned XSD/profile set.


def test_failed_registry_write_rolls_back_files_and_organization(tmp_path, monkeypatch):
    source, org, _, _, imported, draft = workspace_case(tmp_path / 'source')
    archive = tmp_path / 'backup.zip'
    pin = create_backup(source, org.id, archive)['sha256']
    restored = OrganizationWorkspace(tmp_path / 'restored')
    original = Path.rename
    def fail_snapshot(path, target):
        if path.name == 'workspace.sqlite3':
            raise OSError('synthetic disk failure')
        return original(path, target)
    monkeypatch.setattr(Path, 'rename', fail_snapshot)
    with pytest.raises(OSError):
        restore_backup(restored, archive, pin)
    assert not restored.organizations()
    assert not (restored.root / 'organizations' / org.id).exists()
    assert not list(restored.root.glob('.restore-*'))
    monkeypatch.setattr(Path, 'rename', original)
    assert restore_backup(restored, archive, pin) == org
