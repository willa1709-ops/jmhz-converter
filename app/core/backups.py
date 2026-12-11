"""Organization archives, encrypted portable envelopes for secured workspaces."""
from contextlib import contextmanager
from dataclasses import asdict
import hashlib
from io import BytesIO
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import tempfile
from uuid import UUID
from zipfile import ZipFile, ZIP_DEFLATED

from app.core.organizations import database, dumps, now
from app.core.packages import load_package, safe_relative
from app.core.payroll import strict_json
from app.core.private_files import open_private, write_private
from app.core.submission_plans import ensure_ledger

MAX_BYTES = 512 * 1024 * 1024
CHUNK_SIZE = 1024 * 1024
SQLITE_HEADER = b"SQLite format 3\x00"


def digest(path):
    result = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(CHUNK_SIZE), b""):
            result.update(chunk)
    return result.hexdigest()


def create_backup(workspace, organization_id, destination, *, passphrase=None):
    if workspace.encrypted != (passphrase is not None):
        raise ValueError("Chráněná záloha vyžaduje samostatné obnovovací heslo.")
    snapshot_key, header, keys, limit = None, None, None, MAX_BYTES
    if workspace.encrypted:
        from app.core.storage_crypto import BACKUP_MAGIC, MAX_PORTABLE, create_portable
        header, keys = create_portable(passphrase, BACKUP_MAGIC)
        snapshot_key = keys.derive(b"backup database")
        limit = MAX_PORTABLE
    org = workspace.organization(organization_id)
    destination = Path(destination)
    if destination.exists():
        raise ValueError("Existující záloha se nepřepisuje.")
    with tempfile.TemporaryDirectory(dir=str(workspace.organization_directory(org.id)), prefix=".backup-") as temporary:
        root = Path(temporary)
        snapshot = root / "workspace.sqlite3"
        with workspace.connect_registry() as db:
            ensure_ledger(db)
            # Keep newer registry plans from referencing drafts outside this SQLite snapshot.
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT definition FROM profiles WHERE scope=?", (organization_id,)).fetchone()
            if row is None:
                row = db.execute("SELECT definition FROM profiles WHERE scope='shared'").fetchone()
            current = strict_json(row[0]) if row else None
            with workspace._data(org.id) as source, database(snapshot, snapshot_key) as target:
                source.backup(target)
            plans = [dict(r) for r in db.execute("SELECT * FROM submission_plans WHERE organization_id=?", (org.id,))]
            claims = [dict(r) for r in db.execute("SELECT * FROM guid_claims WHERE organization_id=?", (org.id,))]
        with database(snapshot, snapshot_key) as db:
            _verify_snapshot(db, org.id, encrypted=workspace.encrypted)
            definitions = [strict_json(r[0]) for r in db.execute("SELECT definition FROM imports")]
        if current:
            definitions.append(current)
        files, packages = {"database/workspace.sqlite3": snapshot}, {}
        for definition in definitions:
            workspace._definition_profile(definition)
            if definition["kind"] != "pinned_package_manifest":
                continue
            key = (definition["directory"], definition["sha256"])
            if key in packages:
                continue
            checked = load_package(Path(key[0]), key[1])
            prefix = "definitions/" + checked.manifest["package_id"] + "/" + checked.manifest["version"]
            for relative in ["manifest.json"] + list(checked.manifest["files"]):
                archive_name = prefix + "/" + relative
                path = checked.directory / relative
                if archive_name in files and digest(files[archive_name]) != digest(path):
                    raise ValueError("Stejná verze definic má různý obsah.")
                files[archive_name] = path
            packages[key] = {"old_directory": key[0], "pin": key[1], "prefix": prefix}
        encryption = "aes256gcm-sqlcipher" if workspace.encrypted else "none"
        metadata = {"organization": asdict(org), "current_definition": current, "packages": list(packages.values()),
                    "submission_plans": plans, "guid_claims": claims, "encryption": encryption}
        meta = dumps(metadata).encode("utf-8")
        if len(meta) > 2 * 1024 * 1024 or len(files) > 3999 or sum(p.stat().st_size for p in files.values()) + len(meta) > limit:
            raise ValueError("Záloha překračuje podporovaný rozsah.")
        hashes = {name: digest(path) for name, path in files.items()}
        hashes["metadata.json"] = hashlib.sha256(meta).hexdigest()
        manifest = {"format_version": 1, "encryption": encryption, "files": hashes}
        if workspace.encrypted:
            from app.core.storage_crypto import seal_portable

            with BytesIO() as buffer:
                _write_zip(buffer, manifest, meta, files)
                write_private(destination, seal_portable(header, keys, buffer.getvalue()), durable=True)
        else:
            stream = open_private(destination)
            try:
                with stream:
                    _write_zip(stream, manifest, meta, files)
                if destination.stat().st_size > limit:
                    raise ValueError("Záloha překračuje limit velikosti.")
            except Exception:
                destination.unlink()
                raise
    return {"sha256": digest(destination), "encryption": encryption, "organization_id": org.id}


def _write_zip(stream, manifest, meta, files):
    with ZipFile(stream, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", dumps(manifest).encode("utf-8"))
        archive.writestr("metadata.json", meta)
        for name, path in files.items():
            archive.write(str(path), name)


def restore_backup(workspace, archive_path, approved_sha256, *, passphrase=None):
    if workspace.encrypted != (passphrase is not None):
        raise ValueError("Pro toto úložiště zvolte odpovídající formát zálohy a případné heslo.")
    created_packages = []
    try:
        return _restore_backup(workspace, archive_path, approved_sha256, created_packages, passphrase)
    except Exception:
        # Only remove directories installed by this attempt; existing definitions stay.
        for path in reversed(created_packages):
            shutil.rmtree(path)
        raise


def _verify_snapshot(db, organization_id, *, encrypted=False):
    if encrypted and db.execute("PRAGMA cipher_integrity_check").fetchone() is not None:
        raise ValueError("Integrita šifrovaných stránek nesouhlasí.")
    db.execute("PRAGMA trusted_schema=OFF")
    if (db.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or
            [r[0] for r in db.execute("SELECT organization_id FROM owner")] != [organization_id] or
            db.execute("SELECT 1 FROM imports WHERE organization_id<>? LIMIT 1", (organization_id,)).fetchone() or
            db.execute("PRAGMA foreign_key_check").fetchone()):
        raise ValueError("Nesouhlasí vlastník, vazby nebo integrita databáze.")
    if any(hashlib.sha256(row[0]).hexdigest() != row[1] for row in db.execute("SELECT xml,sha256 FROM drafts")):
        raise ValueError("Databáze obsahuje poškozené pracovní XML.")
    # Older organization snapshots may predate receipt support.
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='processing_receipts'").fetchone():
        if any(hashlib.sha256(row[0]).hexdigest() != row[1]
               for row in db.execute("SELECT content,sha256 FROM processing_receipts")):
            raise ValueError("Databáze obsahuje poškozený protokol.")


@contextmanager
def _verified_archive(path, temporary, approved_sha256):
    # Use the same private copy for verification and decompression, even if the
    # selected file is replaced or modified while the restore is running.
    result = hashlib.sha256()
    size = 0
    with path.open("rb") as source, tempfile.TemporaryFile(dir=str(temporary)) as stage:
        for chunk in iter(lambda: source.read(CHUNK_SIZE), b""):
            size += len(chunk)
            if size > MAX_BYTES:
                raise ValueError("Záloha překračuje limit velikosti.")
            result.update(chunk)
            stage.write(chunk)
        if result.hexdigest() != approved_sha256:
            raise ValueError("Záloha nesouhlasí s nezávisle uloženým hashem.")
        stage.seek(0)
        with ZipFile(stage) as archive:
            yield archive


@contextmanager
def _open_archive(path, temporary, approved_sha256, passphrase):
    if passphrase is None:
        with _verified_archive(path, temporary, approved_sha256) as archive:
            yield archive, None, MAX_BYTES
        return
    from app.core.storage_crypto import BACKUP_MAGIC, MAX_PORTABLE, open_portable

    with path.open("rb") as stream:
        content = stream.read(MAX_PORTABLE + 256)
    if len(content) >= MAX_PORTABLE + 256 or hashlib.sha256(content).hexdigest() != approved_sha256:
        raise ValueError("Záloha nesouhlasí s nezávisle uloženým hashem nebo překračuje limit.")
    decoded, keys = open_portable(content, passphrase, BACKUP_MAGIC)
    del content
    with BytesIO(decoded) as source, ZipFile(source) as archive:
        del decoded
        yield archive, keys.derive(b"backup database"), MAX_PORTABLE


def _restore_backup(workspace, archive_path, approved_sha256, created_packages, passphrase):
    archive_path = Path(archive_path)
    if not isinstance(approved_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", approved_sha256):
        raise ValueError("Záloha nesouhlasí s nezávisle uloženým hashem.")
    with tempfile.TemporaryDirectory(dir=str(workspace.root), prefix=".restore-") as temporary:
        root = Path(temporary)
        with _open_archive(archive_path, root, approved_sha256, passphrase) as (archive, snapshot_key, limit):
            encryption = "aes256gcm-sqlcipher" if snapshot_key else "none"
            infos = archive.infolist()
            if len(infos) > 4001 or sum(i.file_size for i in infos) > limit:
                raise ValueError("Nadlimitní záloha.")
            seen = set()
            for info in infos:
                name = safe_relative(info.filename)
                mode = info.external_attr >> 16
                if (name.casefold() in seen or info.is_dir() or info.flag_bits & 1 or
                        stat.S_IFMT(mode) and not stat.S_ISREG(mode)):
                    raise ValueError("Nepovolená struktura zálohy.")
                seen.add(name.casefold())
            if archive.getinfo("manifest.json").file_size > 1024 * 1024 or archive.getinfo("metadata.json").file_size > 2 * 1024 * 1024:
                raise ValueError("Nadlimitní metadata.")
            manifest = strict_json(archive.read("manifest.json").decode("utf-8"))
            if manifest.get("format_version") != 1 or manifest.get("encryption") != encryption or not isinstance(manifest.get("files"), dict):
                raise ValueError("Neznámý formát zálohy.")
            if set(manifest["files"]) | {"manifest.json"} != {i.filename for i in infos}:
                raise ValueError("Neúplná nebo pozměněná záloha.")
            for name, expected in manifest["files"].items():
                safe_relative(name)
                if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
                    raise ValueError("Neplatný hash souboru.")
                if name == "metadata.json":
                    meta_bytes = archive.read(name)
                    if hashlib.sha256(meta_bytes).hexdigest() != expected:
                        raise ValueError("Poškozená metadata zálohy.")
                    continue
                if name != "database/workspace.sqlite3" and not name.startswith("definitions/"):
                    raise ValueError("Neočekávaná položka zálohy.")
                target = root / name
                target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                with archive.open(name) as source:
                    head = source.read(len(SQLITE_HEADER))
                    if snapshot_key and name == "database/workspace.sqlite3" and head == SQLITE_HEADER:
                        raise ValueError("Chráněná záloha obsahuje nešifrovanou databázi.")
                    with open_private(target) as output:
                        output.write(head)
                        shutil.copyfileobj(source, output, CHUNK_SIZE)
                if digest(target) != expected:
                    raise ValueError("Poškozený obsah zálohy.")
        if "metadata.json" not in manifest["files"] or "database/workspace.sqlite3" not in manifest["files"]:
                raise ValueError("Záloha nemá povinné položky.")
        meta = strict_json(meta_bytes.decode("utf-8"))
        if meta["encryption"] != encryption:
            raise ValueError("Nesouhlasí typ zálohy.")
        org = meta["organization"]
        identity = org["id"]
        if (str(UUID(identity)) != identity or not isinstance(org["name"], str) or not org["name"].strip()
                or not re.fullmatch(r"[0-9]{8}", org["ico"]) or not re.fullmatch(r"[0-9]{10}", org["variable_symbol"])):
            raise ValueError("Neplatná organizace v záloze.")
        destination = workspace.root / "organizations" / identity
        if destination.exists() or destination.is_symlink():
            raise ValueError("Existující datový prostor se nepřepisuje.")
        parent = destination.parent
        if parent.is_symlink():
            raise ValueError("Datový kořen nesmí být odkaz.")
        parent.mkdir(mode=0o700, exist_ok=True)
        relocations = {}
        for entry in meta["packages"]:
            staged = root / safe_relative(entry["prefix"])
            checked = load_package(staged, entry["pin"])
            store = workspace.root / "definition-packages"
            target = store / checked.manifest["package_id"] / checked.manifest["version"]
            if any(p.is_symlink() for p in (store, target.parent, target)):
                raise ValueError("Úložiště definic nesmí být odkaz.")
            try:
                target.resolve().relative_to(workspace.root)
            except ValueError:
                raise ValueError("Úložiště definic uniká mimo kořen.") from None
            if target.exists():
                load_package(target, entry["pin"])
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                staged.rename(target)
                created_packages.append(target)
            relocations[(entry["old_directory"], entry["pin"])] = str(target)

        def relocate(definition):
            if definition and definition["kind"] == "pinned_package_manifest":
                definition = dict(definition, directory=relocations[(definition["directory"], definition["sha256"])])
            if definition:
                workspace._definition_profile(definition)
            return definition

        snapshot = root / "database/workspace.sqlite3"
        with database(snapshot, snapshot_key) as db:
            _verify_snapshot(db, identity, encrypted=workspace.encrypted)
            plan_ids = {p["id"] for p in meta["submission_plans"]}
            for plan in meta["submission_plans"]:
                if (plan["organization_id"] != identity or plan["base_id"] is not None and plan["base_id"] not in plan_ids
                        or not db.execute("SELECT 1 FROM drafts WHERE id=? AND import_id=?", (plan["draft_id"], plan["import_id"])).fetchone()):
                    raise ValueError("Návaznost plánů nepatří do obnovené organizace/importu.")
            for row in db.execute("SELECT id,definition FROM imports").fetchall():
                db.execute("UPDATE imports SET definition=? WHERE id=?", (dumps(relocate(strict_json(row["definition"]))), row["id"]))
            db.execute("CREATE TABLE IF NOT EXISTS restore_events (created_at TEXT, archive_sha256 TEXT, event TEXT)")
            db.execute("INSERT INTO restore_events VALUES (?,?,?)", (now(), approved_sha256, "definition_locations_relocated_content_unchanged"))
        if workspace.encrypted:
            from app.core.cipher_database import export_database

            destination_snapshot = root / "rekeyed.sqlite3"
            export_database(snapshot, snapshot_key, destination_snapshot, workspace.organization_key(identity))
            snapshot = destination_snapshot
        current = relocate(meta["current_definition"])
        created = False
        try:
            with workspace.connect_registry() as db:
                ensure_ledger(db)
                db.commit()
                db.execute("BEGIN IMMEDIATE")
                if db.execute("SELECT 1 FROM organizations WHERE id=? OR (ico=? AND variable_symbol=?)", (identity, org["ico"], org["variable_symbol"])).fetchone():
                    raise ValueError("Organizace již existuje; obnova ji nepřepisuje.")
                for claim in meta["guid_claims"]:
                    if claim["organization_id"] != identity or db.execute("SELECT 1 FROM guid_claims WHERE guid=?", (claim["guid"],)).fetchone():
                        raise ValueError("GUID v záloze koliduje s jinou evidencí.")
                    db.execute("INSERT INTO guid_claims VALUES (?,?,?,?,?)", tuple(claim[k] for k in ("guid", "organization_id", "period", "kind", "employment_id")))
                for plan in meta["submission_plans"]:
                    if plan["organization_id"] != identity:
                        raise ValueError("Plán patří jiné organizaci.")
                    db.execute("INSERT INTO submission_plans VALUES (?,?,?,?,?,?,?,?,?,?,?)", tuple(plan[k] for k in ("id", "organization_id", "period", "revision_index", "mode", "base_id", "reason", "import_id", "draft_id", "plan", "created_at")))
                db.execute("INSERT INTO organizations VALUES (?,?,?,?,?)", (identity, org["name"], org["ico"], org["variable_symbol"], dumps(org["identifiers"])))
                if current:
                    db.execute("INSERT INTO profiles VALUES (?,?)", (identity, dumps(current)))
                destination.mkdir(mode=0o700)
                created = True
                snapshot.rename(destination / "workspace.sqlite3")
        except Exception:
            if created:
                shutil.rmtree(destination)
            raise
    return workspace.organization(identity)
