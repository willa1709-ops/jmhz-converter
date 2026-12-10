"""Synthetic-only ISDS tests: network transport is always replaced by a fake."""
from contextlib import contextmanager
from hashlib import sha256
from types import SimpleNamespace
import sqlite3
from xml.etree import ElementTree as ET

import pytest
from app.core.isds_dispatch import (DispatchError, RECIPIENT, SOAP_NS, ISDS_NS,
                                    prepare, soap_request, parse_response, send, history)


def synthetic_xml(month="9", vs="0000000001"):
    return ("<jmhz><hlavicka><idPodani>00000000-0000-4000-8000-000000000001</idPodani>"
            "<typPodani>R</typPodani><variabilniSymbol>" + vs + "</variabilniSymbol>"
            "<mesic>" + month + "</mesic><rok>2026</rok></hlavicka></jmhz>").encode()


class Workspace:
    def __init__(self, path, ready=True):
        self.path, self.ready, self.xml = path, ready, synthetic_xml()
        self.org = SimpleNamespace(id="org1", variable_symbol="0000000001",
                                   identifiers={"data_box_id": "abc1234"})
        self.imported = SimpleNamespace(id="import1", organization_id="org1",
                                        period=SimpleNamespace(iso="2026-09"))
    def organization(self, org_id):
        if org_id != self.org.id:
            raise ValueError("different organization")
        return self.org
    def get_import(self, org_id, import_id):
        self.organization(org_id)
        if import_id != self.imported.id:
            raise ValueError("different import")
        return self.imported
    def draft_validation(self, org_id, import_id, draft_id):
        self.get_import(org_id, import_id)
        return {"submission_ready": self.ready}
    def draft_bytes(self, org_id, import_id, draft_id):
        self.get_import(org_id, import_id)
        return self.xml
    @contextmanager
    def _data(self, org_id):
        self.organization(org_id)
        db = sqlite3.connect(str(self.path))
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        finally:
            db.close()


def positive_reply(number="123456789"):
    return ("<s:Envelope xmlns:s='" + SOAP_NS + "' xmlns:v='" + ISDS_NS + "'>"
            "<s:Body><v:CreateMessageResponse><v:dmStatus><v:dmStatusCode>0000</v:dmStatusCode>"
            "</v:dmStatus><v:dmID>" + number +
            "</v:dmID></v:CreateMessageResponse></s:Body></s:Envelope>").encode()


def test_approval_and_context_gates(tmp_path):
    w = Workspace(tmp_path / "work.sqlite", ready=False)
    with pytest.raises(DispatchError):
        prepare(w, "org1", "import1", "draft1", "abc1234")
    w.ready = True
    with pytest.raises(DispatchError):
        prepare(w, "org1", "import1", "draft1", "different")
    w.xml = synthetic_xml(vs="0000000002")
    with pytest.raises(DispatchError):
        prepare(w, "org1", "import1", "draft1", "abc1234")
    w.xml = synthetic_xml(month="10")
    with pytest.raises(DispatchError):
        prepare(w, "org1", "import1", "draft1", "abc1234")


def test_soap_has_exact_xml_and_fixed_recipient(tmp_path):
    w = Workspace(tmp_path / "work.sqlite")
    p = prepare(w, "org1", "import1", "draft1", "abc1234")
    req = ET.fromstring(soap_request(p))
    assert req.find(".//{%s}dbIDRecipient" % ISDS_NS).text == RECIPIENT
    encoded = req.find(".//{%s}dmEncodedContent" % ISDS_NS).text
    import base64
    assert base64.b64decode(encoded) == w.xml
    assert p.xml_sha256 == sha256(w.xml).hexdigest()
    assert parse_response(positive_reply()) == "123456789"
    with pytest.raises(DispatchError):
        parse_response(b"<invalid/>")


def test_dispatch_requires_confirmation_and_prevents_repeats(tmp_path):
    w = Workspace(tmp_path / "work.sqlite")
    p = prepare(w, "org1", "import1", "draft1", "abc1234")
    calls = []
    def fake(body, user, password, environment):
        calls.append((body, environment))
        return positive_reply()
    with pytest.raises(DispatchError):
        send(w, p, "user", "secret", confirmed=False, confirmed_hash=p.xml_sha256, post=fake)
    assert not calls
    result = send(w, p, "user", "secret", confirmed=True, confirmed_hash=p.xml_sha256, post=fake)
    assert result["state"] == "isds_created"
    assert result["jmhz_completeness"] == "not_determined"
    assert len(history(w, "org1")) == 1
    assert len(calls) == 1
    with pytest.raises(DispatchError):
        send(w, p, "user", "secret", confirmed=True, confirmed_hash=p.xml_sha256, post=fake)
    assert len(calls) == 1
    assert "secret" not in repr(history(w, "org1"))


def test_timeout_stays_uncertain_and_cannot_be_retried(tmp_path):
    w = Workspace(tmp_path / "work.sqlite")
    p = prepare(w, "org1", "import1", "draft1", "abc1234")
    calls = []
    def interrupted(*args):
        calls.append(1)
        raise TimeoutError("simulated")
    result = send(w, p, "user", "secret", confirmed=True, confirmed_hash=p.xml_sha256,
                  post=interrupted)
    assert result["state"] == "uncertain"
    with pytest.raises(DispatchError):
        send(w, p, "user", "secret", confirmed=True, confirmed_hash=p.xml_sha256,
             post=interrupted)
    assert calls == [1]
