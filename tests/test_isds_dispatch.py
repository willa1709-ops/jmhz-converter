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
    return ('<jmhz xmlns="http://schemas.cssz.cz/JMHZ/podani/1.0">'
            "<hlavicka><idPodani>00000000-0000-4000-8000-000000000001</idPodani>"
            "<typPodani>R</typPodani><variabilniSymbol>" + vs + "</variabilniSymbol>"
            "<mesic>" + month + "</mesic><rok>2026</rok></hlavicka></jmhz>").encode()


class Workspace:
    def __init__(self, path, ready=True):
        self.path, self.ready, self.xml = path, ready, synthetic_xml()
        self.org = SimpleNamespace(id="org1", ico="12345678", variable_symbol="0000000001",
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


def fake_transport(create, *, sender="abc1234", permissions=4, ico="12345678"):
    def post(body, user, password, environment, *, management=False):
        if not management:
            return create(body, user, password, environment)
        operation = ET.fromstring(body).find("{%s}Body" % SOAP_NS)[0]
        assert operation.find("{%s}dbDummy" % ISDS_NS) is not None
        if operation.tag == "{%s}GetOwnerInfoFromLogin" % ISDS_NS:
            name = "GetOwnerInfoFromLogin"
            info = f"<v:dbOwnerInfo><v:dbID>{sender}</v:dbID><v:ic>{ico}</v:ic></v:dbOwnerInfo>"
        else:
            assert operation.tag == "{%s}GetUserInfoFromLogin" % ISDS_NS
            name = "GetUserInfoFromLogin"
            info = f"<v:dbUserInfo><v:userPrivils>{permissions}</v:userPrivils></v:dbUserInfo>"
        return (f'<s:Envelope xmlns:s="{SOAP_NS}" xmlns:v="{ISDS_NS}"><s:Body>'
                f'<v:{name}Response>{info}<v:dbStatus><v:dbStatusCode>0000</v:dbStatusCode>'
                f'</v:dbStatus></v:{name}Response></s:Body></s:Envelope>').encode()
    return post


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
    malformed = positive_reply().replace(b"v:dmStatusCode", b"dmStatusCode")
    with pytest.raises(DispatchError):
        parse_response(malformed)


def test_dispatch_requires_confirmation_and_prevents_repeats(tmp_path):
    w = Workspace(tmp_path / "work.sqlite")
    p = prepare(w, "org1", "import1", "draft1", "abc1234")
    calls = []
    def fake(body, user, password, environment):
        assert history(w, "org1")[0]["state"] == "started"
        calls.append((body, environment))
        return positive_reply()
    post = fake_transport(fake)
    with pytest.raises(DispatchError):
        send(w, p, "user", "secret", confirmed=False, confirmed_hash=p.xml_sha256, post=post)
    assert not calls
    result = send(w, p, "user", "secret", confirmed=True, confirmed_hash=p.xml_sha256, post=post)
    assert result["state"] == "isds_created"
    assert result["jmhz_completeness"] == "not_determined"
    assert [row["state"] for row in history(w, "org1")] == ["isds_created"]
    assert len(calls) == 1
    with pytest.raises(DispatchError):
        send(w, p, "user", "secret", confirmed=True, confirmed_hash=p.xml_sha256, post=post)
    assert len(calls) == 1
    assert "secret" not in repr(history(w, "org1"))


def test_timeout_stays_uncertain_and_cannot_be_retried(tmp_path):
    w = Workspace(tmp_path / "work.sqlite")
    p = prepare(w, "org1", "import1", "draft1", "abc1234")
    calls = []
    def interrupted(*args):
        calls.append(1)
        raise TimeoutError("simulated")
    post = fake_transport(interrupted)
    result = send(w, p, "user", "secret", confirmed=True, confirmed_hash=p.xml_sha256,
                  post=post)
    assert result["state"] == "uncertain"
    with pytest.raises(DispatchError):
        duplicate = prepare(w, "org1", "import1", "duplicate-draft", "abc1234")
        send(w, duplicate, "user", "secret", confirmed=True, confirmed_hash=p.xml_sha256,
             post=post)
    assert calls == [1]


@pytest.mark.parametrize(("sender", "permissions"), [("different", 4), ("xyz1234", 4), ("abc1234", 8)])
def test_sender_verification_blocks_create_without_recording_attempt(tmp_path, sender, permissions):
    w = Workspace(tmp_path / "work.sqlite")
    p = prepare(w, "org1", "import1", "draft1", "abc1234")

    def create(*args):
        pytest.fail("CreateMessage must only run after verifying account and permission")

    post = fake_transport(create, sender=sender, permissions=permissions)
    with pytest.raises(DispatchError):
        send(w, p, "user", "secret", confirmed=True, confirmed_hash=p.xml_sha256, post=post)
    assert history(w, "org1") == ()


def test_history_uses_event_order_even_when_timestamps_match(tmp_path, monkeypatch):
    from app.core import isds_dispatch

    monkeypatch.setattr(isds_dispatch, "now", lambda: "2026-10-01T10:00:00+00:00")
    w = Workspace(tmp_path / "work.sqlite")
    p = prepare(w, "org1", "import1", "draft1", "abc1234")
    post = fake_transport(lambda *args: positive_reply())
    send(w, p, "user", "secret", confirmed=True, confirmed_hash=p.xml_sha256, post=post)
    assert [(row["state"], row["dm_id"]) for row in history(w, "org1")] == [("isds_created", "123456789")]


def test_organization_without_registered_box_requires_matching_owner_ico(tmp_path):
    w = Workspace(tmp_path / "work.sqlite")
    w.org.identifiers.clear()
    p = prepare(w, "org1", "import1", "draft1", "abc1234")
    post = fake_transport(lambda *args: pytest.fail("Unexpected submission"), ico="87654321")
    with pytest.raises(DispatchError):
        send(w, p, "user", "secret", confirmed=True, confirmed_hash=p.xml_sha256, post=post)
    assert history(w, "org1") == ()

    post = fake_transport(lambda *args: positive_reply())
    result = send(w, p, "user", "secret", confirmed=True, confirmed_hash=p.xml_sha256, post=post)
    assert result["dm_id"] == "123456789"


@pytest.mark.parametrize(
    ("environment", "host"),
    [("test", "ws1.czebox.cz"), ("production", "ws1.mojedatovaschranka.cz")],
)
def test_transport_uses_isds_host_and_service_path(monkeypatch, environment, host):
    from app.core import isds_dispatch

    calls = []

    class Connection:
        def __init__(self, address, **kwargs):
            calls.append(("host", address))

        def request(self, method, path, payload, headers):
            calls.append(("request", method, path, payload))

        def getresponse(self):
            return SimpleNamespace(status=200, read=lambda limit: b"<reply/>")

        def close(self):
            pass

    monkeypatch.setattr(isds_dispatch, "HTTPSConnection", Connection)
    for management, path in [(True, "/DS/DsManage"), (False, "/DS/dz")]:
        assert isds_dispatch.transport(b"<request/>", "user", "secret", environment,
                                       management=management) == b"<reply/>"
        assert calls[-2:] == [("host", host), ("request", "POST", path, b"<request/>")]
