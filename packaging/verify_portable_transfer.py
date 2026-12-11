"""Transfer only a generated synthetic encrypted backup between two CI hosts."""
import argparse
import hashlib
import json
import os
from pathlib import Path
from secrets import token_urlsafe
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.core.backups import create_backup, restore_backup
from app.core.encrypted_workspace import LOCAL_KEY, initialize_workspace, open_workspace
from app.core.receipts import receipt_detail

SYNTHETIC_PHRASE = "public password for the synthetic CI test vector only"


def create_transfer(output):
    from app.platforms.preview import seed_workspace
    from app.core.receipts import import_receipt

    output.mkdir()
    with TemporaryDirectory(prefix="jmhz-transfer-source-") as temporary:
        root = Path(temporary)
        source, entries = seed_workspace(root / "legacy")
        _, org, imported, draft = next(entry for entry in entries if entry[0]["id"] == "b-2026-09")
        pdf = b"%PDF-1.4\n% synthetic acceptance attachment\n"
        receipt = import_receipt(source, org.id, imported.id, draft, pdf, True)
        expected = receipt_detail(source, org.id, imported.id, receipt)
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from secrets import token_bytes

        nonce = token_bytes(12)
        ephemeral = AESGCM(AESGCM.generate_key(256))
        protected = initialize_workspace(source.root, None, root / "source.jmhzkey", token_urlsafe(24),
                                         protect=lambda secret: nonce + ephemeral.encrypt(nonce, secret, None))
        result = create_backup(protected, org.id, output / "synthetic.jmhzbak", passphrase=SYNTHETIC_PHRASE)
        (protected.root / LOCAL_KEY).unlink()
        (root / "source.jmhzkey").unlink()
        source_xml = protected.draft_bytes(org.id, imported.id, draft)
        report = {"sha256": result["sha256"], "organization": org.id,
                  "import": imported.id, "draft": draft, "receipt": receipt,
                  "receipt_sha256": expected["sha256"], "xml_sha256": hashlib.sha256(source_xml).hexdigest()}
        (output / "synthetic-test-vector.json").write_text(json.dumps(report), encoding="utf-8")


def restore_transfer(source):
    if os.name != "nt":
        raise ValueError("The portable transfer target must use Windows DPAPI.")
    reference = json.loads((source / "synthetic-test-vector.json").read_text(encoding="utf-8"))
    with TemporaryDirectory(prefix="jmhz-transfer-target-") as temporary:
        root = Path(temporary)
        destination = initialize_workspace(root / "target", None, root / "target.jmhzkey", token_urlsafe(24))
        organization = restore_backup(destination, source / "synthetic.jmhzbak", reference["sha256"],
                                      passphrase=SYNTHETIC_PHRASE)
        reopened = open_workspace(root / "target")
        record = receipt_detail(reopened, organization.id, reference["import"], reference["receipt"])
        xml = reopened.draft_bytes(organization.id, reference["import"], reference["draft"])
        if (organization.id != reference["organization"] or record["sha256"] != reference["receipt_sha256"]
                or hashlib.sha256(xml).hexdigest() != reference["xml_sha256"]):
            raise ValueError("The restored synthetic archive differs from the original.")
    print("Restored synthetic backup from the independent Linux runner under Windows DPAPI. XML and receipt hashes match.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["create", "restore"])
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    (create_transfer if args.action == "create" else restore_transfer)(args.directory)
