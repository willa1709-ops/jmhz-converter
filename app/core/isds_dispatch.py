"""Guarded ISDS CreateMessage, separate from CSV and the receipt parser."""
import base64
from dataclasses import dataclass
from hashlib import sha256
from http.client import HTTPSConnection
import re
import ssl
from uuid import uuid4
from xml.etree import ElementTree as ET

from app.core.organizations import now
from app.core.xml_support import parse_local_xml

RECIPIENT = "iie254d"
ISDS_NS = "http://isds.czechpoint.cz/v20"
SOAP_NS = "http://schemas.xmlsoap.org/soap/envelope/"
ENDPOINTS = {"test": "ws1.datovka-test.gov.cz", "production": "ws1.datovka.gov.cz"}
MAX_XML = 18 * 1024 * 1024
MAX_REPLY = 1024 * 1024


class DispatchError(ValueError):
    """Public errors must not expose XML, credentials or private replies."""


class Rejected(DispatchError):
    """Explicit refusal by ISDS, not by cJMHZ."""


@dataclass(frozen=True)
class Prepared:
    organization_id: str
    import_id: str
    draft_id: str
    period: str
    sender_box: str
    recipient_box: str
    xml_sha256: str
    xml: bytes


def prepare(workspace, organization_id, import_id, draft_id, sender_box):
    org = workspace.organization(organization_id)
    imported = workspace.get_import(organization_id, import_id)
    validation = workspace.draft_validation(organization_id, import_id, draft_id)
    if validation.get("submission_ready") is not True:
        raise DispatchError("Pracovní XML není schválené k odeslání.")
    if not isinstance(sender_box, str) or not re.fullmatch(r"[a-z0-9]{7}", sender_box):
        raise DispatchError("Neplatná odesílající datová schránka.")
    if org.identifiers.get("data_box_id") and org.identifiers["data_box_id"] != sender_box:
        raise DispatchError("Nesoulad odesílající schránky s organizací.")
    xml = workspace.draft_bytes(organization_id, import_id, draft_id)
    if not isinstance(xml, bytes) or not 0 < len(xml) <= MAX_XML:
        raise DispatchError("XML není platný vstup pro běžnou datovou zprávu.")
    root = parse_local_xml(xml)
    heads = root.xpath("/*/*[local-name()='hlavicka']")
    if len(heads) != 1:
        raise DispatchError("V XML chybí jednoznačná hlavička JMHZ.")
    def value(name):
        values = heads[0].xpath("./*[local-name()=$name]/text()", name=name)
        if len(values) != 1:
            raise DispatchError("Hlavička JMHZ není jednoznačná.")
        return str(values[0]).strip()
    try:
        period = "{:04d}-{:02d}".format(int(value("rok")), int(value("mesic")))
    except (ValueError, TypeError):
        raise DispatchError("Chybné období JMHZ.") from None
    if period != imported.period.iso or value("variabilniSymbol") != org.variable_symbol or not value("idPodani"):
        raise DispatchError("Nesouhlas období, VS nebo GUID v XML.")
    return Prepared(organization_id, import_id, draft_id, period,
                    sender_box, RECIPIENT, sha256(xml).hexdigest(), xml)


def soap_request(message):
    ET.register_namespace("s", SOAP_NS)
    ET.register_namespace("v", ISDS_NS)
    root = ET.Element("{%s}Envelope" % SOAP_NS)
    body = ET.SubElement(root, "{%s}Body" % SOAP_NS)
    create = ET.SubElement(body, "{%s}CreateMessage" % ISDS_NS)
    envelope = ET.SubElement(create, "{%s}dmEnvelope" % ISDS_NS)
    ET.SubElement(envelope, "{%s}dbIDRecipient" % ISDS_NS).text = RECIPIENT
    ET.SubElement(envelope, "{%s}dmAnnotation" % ISDS_NS).text = "JMHZ " + message.period
    files = ET.SubElement(create, "{%s}dmFiles" % ISDS_NS)
    file = ET.SubElement(files, "{%s}dmFile" % ISDS_NS,
        {"dmMimeType": "application/xml", "dmFileMetaType": "main",
         "dmFileDescr": "JMHZ-" + message.period + ".xml"})
    ET.SubElement(file, "{%s}dmEncodedContent" % ISDS_NS).text = base64.b64encode(message.xml).decode("ascii")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def parse_response(content):
    try:
        if not isinstance(content, bytes) or not 0 < len(content) <= MAX_REPLY or b"<!DOCTYPE" in content.upper():
            raise ValueError()
        root = ET.fromstring(content)
        if root.tag != "{%s}Envelope" % SOAP_NS:
            raise ValueError()
        body = root.find("{%s}Body" % SOAP_NS)
        if body is None or len(body) != 1 or body[0].tag != "{%s}CreateMessageResponse" % ISDS_NS:
            raise ValueError()
        reply = body[0]
        statuses = [e.text for e in reply.iter() if e.tag.split("}")[-1] == "dmStatusCode"]
        if len(statuses) != 1:
            raise ValueError()
        if statuses[0] != "0000":
            raise Rejected("ISDS odmítlo požadavek; ověřte jeho stav.")
        ids = [e.text for e in reply.iter() if e.tag.split("}")[-1] == "dmID"]
        if len(ids) != 1 or not ids[0] or not re.fullmatch(r"[0-9]+", ids[0]):
            raise ValueError()
        return ids[0]
    except Rejected:
        raise
    except (ValueError, TypeError, ET.ParseError):
        raise DispatchError("Neurčitá odpověď ISDS. Před opakováním ověřte stav.") from None


def transport(payload, username, password, environment="production"):
    """HTTPS SOAP: fixed host, TLS validation, no redirect and no retry."""
    host = ENDPOINTS.get(environment)
    if not host or not isinstance(username, str) or not username or not isinstance(password, str) or not password:
        raise DispatchError("Neplatné prostředí nebo přihlášení ISDS.")
    token = base64.b64encode((username + ":" + password).encode("utf-8")).decode("ascii")
    connection = HTTPSConnection(host, timeout=25, context=ssl.create_default_context())
    try:
        connection.request("POST", "/DS/dz", payload,
            {"Content-Type": "text/xml; charset=utf-8", "Authorization": "Basic " + token,
             "Accept": "text/xml", "Connection": "close"})
        reply = connection.getresponse()
        content = reply.read(MAX_REPLY + 1)
        if reply.status != 200 or len(content) > MAX_REPLY:
            raise DispatchError("Odpověď ISDS není jednoznačná.")
        return content
    finally:
        connection.close()


def _tables(db):
    db.execute("""CREATE TABLE IF NOT EXISTS isds_outbound (
        id TEXT PRIMARY KEY, import_id TEXT NOT NULL, draft_id TEXT NOT NULL,
        period TEXT NOT NULL, xml_sha256 TEXT NOT NULL, sender_box TEXT NOT NULL,
        recipient_box TEXT NOT NULL, created_at TEXT NOT NULL,
        UNIQUE(draft_id, xml_sha256))""")
    db.execute("""CREATE TABLE IF NOT EXISTS isds_outbound_events (
        id TEXT PRIMARY KEY, outbound_id TEXT NOT NULL REFERENCES isds_outbound(id),
        state TEXT NOT NULL, dm_id TEXT, created_at TEXT NOT NULL)""")


def history(workspace, organization_id):
    with workspace._data(organization_id) as db:
        _tables(db)
        return tuple(dict(r) for r in db.execute(
            "SELECT o.*,e.state,e.dm_id FROM isds_outbound o JOIN isds_outbound_events e "
            "ON e.outbound_id=o.id WHERE e.created_at=(SELECT MAX(e2.created_at) "
            "FROM isds_outbound_events e2 WHERE e2.outbound_id=o.id) ORDER BY o.created_at DESC").fetchall())


def send(workspace, message, username, password, *, confirmed, confirmed_hash,
         environment="production", post=transport):
    """Persist attempt before network I/O; no automatic second submission."""
    if confirmed is not True or confirmed_hash != message.xml_sha256:
        raise DispatchError("Odeslání nebylo potvrzeno pro konkrétní XML.")
    if prepare(workspace, message.organization_id, message.import_id,
               message.draft_id, message.sender_box) != message:
        raise DispatchError("Připravené XML nebo kontext se změnily.")
    if environment not in ENDPOINTS or not username or not password:
        raise DispatchError("Chybí přihlašovací údaje nebo platné prostředí.")
    attempt = str(uuid4())
    with workspace._data(message.organization_id) as db:
        _tables(db)
        if db.execute("SELECT 1 FROM isds_outbound WHERE draft_id=? AND xml_sha256=?",
                      (message.draft_id, message.xml_sha256)).fetchone():
            raise DispatchError("Pro toto XML již existuje pokus; ověřte stav v ISDS.")
        db.execute("INSERT INTO isds_outbound VALUES (?,?,?,?,?,?,?,?)",
                   (attempt, message.import_id, message.draft_id, message.period,
                    message.xml_sha256, message.sender_box, RECIPIENT, now()))
        db.execute("INSERT INTO isds_outbound_events VALUES (?,?,?,?,?)",
                   (str(uuid4()), attempt, "started", None, now()))
    state, dm_id = "uncertain", None
    try:
        dm_id = parse_response(post(soap_request(message), username, password, environment))
        state = "isds_created"
    except Rejected:
        state = "isds_rejected"
    except Exception:
        state = "uncertain"
    finally:
        with workspace._data(message.organization_id) as db:
            _tables(db)
            db.execute("INSERT INTO isds_outbound_events VALUES (?,?,?,?,?)",
                       (str(uuid4()), attempt, state, dm_id, now()))
    return {"attempt_id": attempt, "state": state, "dm_id": dm_id,
            "jmhz_completeness": "not_determined"}
