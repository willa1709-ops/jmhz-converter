"""Guarded ISDS CreateMessage, separate from CSV and the receipt parser."""
import base64
from dataclasses import dataclass, field
from hashlib import sha256
from http.client import HTTPException, HTTPSConnection
import sqlite3
import re
import ssl
from uuid import UUID, uuid4
from xml.etree import ElementTree as ET
from lxml.etree import XMLSyntaxError

from app.core.organizations import now
from app.core.xml_support import parse_local_xml

RECIPIENT = "iie254d"
ISDS_NS = "http://isds.czechpoint.cz/v20"
SOAP_NS = "http://schemas.xmlsoap.org/soap/envelope/"
ENDPOINTS = {"test": "ws1.datovka-test.gov.cz", "production": "ws1.datovka.gov.cz"}
MAX_XML = 18 * 1024 * 1024
MAX_REPLY = 1024 * 1024
CREATE_PERMISSION = 0x4
JMHZ_NAMESPACES = {
    "http://schemas.cssz.cz/JMHZ/podani/1.0",
    "http://schemas.cssz.cz/JMHZ/podani/2027",
}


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
    xml: bytes = field(repr=False)
    owner_ico: str = ""


def prepare(workspace, organization_id, import_id, draft_id, sender_box):
    org = workspace.organization(organization_id)
    imported = workspace.get_import(organization_id, import_id)
    validation = workspace.draft_validation(organization_id, import_id, draft_id)
    if validation.get("submission_ready") is not True:
        raise DispatchError("Pracovní XML není schválené k odeslání.")
    if not isinstance(sender_box, str) or not re.fullmatch(r"[a-z0-9]{7}", sender_box):
        raise DispatchError("Neplatná odesílající datová schránka.")
    registered_box = org.identifiers.get("data_box_id")
    if registered_box and registered_box != sender_box:
        raise DispatchError("Nesoulad odesílající schránky s organizací.")
    xml = workspace.draft_bytes(organization_id, import_id, draft_id)
    if not isinstance(xml, bytes) or not 0 < len(xml) <= MAX_XML:
        raise DispatchError("XML není platný vstup pro běžnou datovou zprávu.")
    try:
        root = parse_local_xml(xml)
    except (ValueError, XMLSyntaxError):
        raise DispatchError("XML podání nelze načíst.") from None
    namespace = root.nsmap.get(root.prefix)
    if namespace not in JMHZ_NAMESPACES or root.tag != "{%s}jmhz" % namespace:
        raise DispatchError("XML není měsíční podání JMHZ.")
    heads = root.findall("{%s}hlavicka" % namespace)
    if len(heads) != 1:
        raise DispatchError("V XML chybí jednoznačná hlavička JMHZ.")
    def value(name):
        nodes = heads[0].findall("{%s}%s" % (namespace, name))
        if len(nodes) != 1 or len(nodes[0]):
            raise DispatchError("Hlavička JMHZ není jednoznačná.")
        return (nodes[0].text or "").strip()
    try:
        period = "{:04d}-{:02d}".format(int(value("rok")), int(value("mesic")))
        submission_id = value("idPodani")
        if str(UUID(submission_id)) != submission_id.lower():
            raise ValueError()
    except (ValueError, TypeError):
        raise DispatchError("Chybné období nebo GUID JMHZ.") from None
    if period != imported.period.iso or value("variabilniSymbol") != org.variable_symbol:
        raise DispatchError("Nesouhlas období nebo VS v XML.")
    return Prepared(organization_id, import_id, draft_id, period,
                    sender_box, RECIPIENT, sha256(xml).hexdigest(), xml,
                    "" if registered_box else org.ico)


def _soap_operation(name):
    ET.register_namespace("s", SOAP_NS)
    ET.register_namespace("v", ISDS_NS)
    root = ET.Element("{%s}Envelope" % SOAP_NS)
    body = ET.SubElement(root, "{%s}Body" % SOAP_NS)
    operation = ET.SubElement(body, "{%s}%s" % (ISDS_NS, name))
    return root, operation


def soap_request(message):
    root, create = _soap_operation("CreateMessage")
    envelope = ET.SubElement(create, "{%s}dmEnvelope" % ISDS_NS)
    ET.SubElement(envelope, "{%s}dbIDRecipient" % ISDS_NS).text = RECIPIENT
    ET.SubElement(envelope, "{%s}dmAnnotation" % ISDS_NS).text = "JMHZ " + message.period
    ET.SubElement(envelope, "{%s}dmPersonalDelivery" % ISDS_NS).text = "false"
    ET.SubElement(envelope, "{%s}dmAllowSubstDelivery" % ISDS_NS).text = "true"
    files = ET.SubElement(create, "{%s}dmFiles" % ISDS_NS)
    file = ET.SubElement(files, "{%s}dmFile" % ISDS_NS,
        {"dmMimeType": "application/xml", "dmFileMetaType": "main",
         "dmFileDescr": "JMHZ-" + message.period + ".xml"})
    ET.SubElement(file, "{%s}dmEncodedContent" % ISDS_NS).text = base64.b64encode(message.xml).decode("ascii")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _response(content, operation):
    try:
        if not isinstance(content, bytes) or not 0 < len(content) <= MAX_REPLY:
            raise ValueError()
        root = parse_local_xml(content)
        if root.tag != "{%s}Envelope" % SOAP_NS:
            raise ValueError()
        body = root.find("{%s}Body" % SOAP_NS)
        if body is None or len(body) != 1 or body[0].tag != "{%s}%sResponse" % (ISDS_NS, operation):
            raise ValueError()
        return body[0]
    except (ValueError, TypeError, XMLSyntaxError):
        raise DispatchError("Neurčitá odpověď ISDS. Před opakováním ověřte stav.") from None


def _reply_value(reply, path, pattern):
    for name in path.split("/"):
        nodes = reply.findall("{%s}%s" % (ISDS_NS, name))
        if len(nodes) != 1:
            raise DispatchError("Nejednoznačný údaj v odpovědi ISDS.")
        reply = nodes[0]
    if len(reply) or not re.fullmatch(pattern, reply.text or ""):
        raise DispatchError("Neplatný údaj v odpovědi ISDS.")
    return reply.text


def parse_response(content):
    reply = _response(content, "CreateMessage")
    status = _reply_value(reply, "dmStatus/dmStatusCode", r"[0-9]{4}")
    if status != "0000":
        if reply.findtext("{%s}dmID" % ISDS_NS):
            raise DispatchError("Rozporná odpověď ISDS obsahuje ID zprávy.")
        raise Rejected("ISDS odmítlo požadavek; ověřte jeho stav.")
    return _reply_value(reply, "dmID", r"[1-9][0-9]*")


def _verify_sender(message, username, password, environment, post):
    for operation, path, pattern in (
        ("GetOwnerInfoFromLogin", "dbOwnerInfo/dbID", r"[a-z0-9]{7}"),
        ("GetUserInfoFromLogin", "dbUserInfo/userPrivils", r"[0-9]{1,10}"),
    ):
        root, request = _soap_operation(operation)
        ET.SubElement(request, "{%s}dbDummy" % ISDS_NS)
        payload = ET.tostring(root, encoding="utf-8", xml_declaration=True)
        try:
            reply = _response(post(payload, username, password, environment, management=True), operation)
            status = _reply_value(reply, "dbStatus/dbStatusCode", r"[0-9]{4}")
            if status != "0000":
                raise DispatchError("ISDS odmítlo ověření účtu.")
            value = _reply_value(reply, path, pattern)
            if operation == "GetOwnerInfoFromLogin" and message.owner_ico:
                owner_ico = _reply_value(reply, "dbOwnerInfo/ic", r"[0-9]{8}")
                if owner_ico != message.owner_ico:
                    raise DispatchError("IČO držitele schránky nesouhlasí s organizací.")
        except (DispatchError, OSError, HTTPException):
            raise DispatchError("Přihlášení nebo oprávnění k odeslání v ISDS nelze ověřit.") from None
        if operation == "GetOwnerInfoFromLogin" and value != message.sender_box:
            raise DispatchError("Přihlášený účet patří jiné datové schránce.")
        if operation == "GetUserInfoFromLogin" and not int(value) & CREATE_PERMISSION:
            raise DispatchError("Účet ISDS nemá oprávnění odesílat datové zprávy.")


def transport(payload, username, password, environment="production", *, management=False):
    """HTTPS SOAP: fixed host, TLS validation, no redirect and no retry."""
    host = ENDPOINTS.get(environment)
    if not host or not isinstance(username, str) or not username or not isinstance(password, str) or not password:
        raise DispatchError("Neplatné prostředí nebo přihlášení ISDS.")
    token = base64.b64encode((username + ":" + password).encode("utf-8")).decode("ascii")
    connection = HTTPSConnection(host, timeout=25, context=ssl.create_default_context())
    try:
        path = "/DS/DsManage" if management else "/DS/dz"
        connection.request("POST", path, payload,
            {"Content-Type": "text/xml; charset=utf-8", "Authorization": "Basic " + token,
             "SOAPAction": '""', "Accept": "text/xml", "Connection": "close"})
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
            "ON e.rowid=(SELECT MAX(e2.rowid) FROM isds_outbound_events e2 "
            "WHERE e2.outbound_id=o.id) ORDER BY o.created_at DESC, o.rowid DESC").fetchall())


def send(workspace, message, username, password, *, confirmed, confirmed_hash,
         environment="production", post=transport):
    """Persist attempt before network I/O; no automatic second submission."""
    if confirmed is not True or confirmed_hash != message.xml_sha256:
        raise DispatchError("Odeslání nebylo potvrzeno pro konkrétní XML.")
    if prepare(workspace, message.organization_id, message.import_id,
               message.draft_id, message.sender_box) != message:
        raise DispatchError("Připravené XML nebo kontext se změnily.")
    if (environment not in ENDPOINTS or not isinstance(username, str) or not username
            or ":" in username or not isinstance(password, str) or not password):
        raise DispatchError("Chybí přihlašovací údaje nebo platné prostředí.")
    _verify_sender(message, username, password, environment, post)
    payload = soap_request(message)
    attempt = str(uuid4())
    with workspace._data(message.organization_id) as db:
        _tables(db)
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM isds_outbound WHERE xml_sha256=?",
                      (message.xml_sha256,)).fetchone():
            raise DispatchError("Pro toto XML již existuje pokus; ověřte stav v ISDS.")
        db.execute("INSERT INTO isds_outbound VALUES (?,?,?,?,?,?,?,?)",
                   (attempt, message.import_id, message.draft_id, message.period,
                    message.xml_sha256, message.sender_box, RECIPIENT, now()))
        db.execute("INSERT INTO isds_outbound_events VALUES (?,?,?,?,?)",
                   (str(uuid4()), attempt, "started", None, now()))
    state, dm_id = "uncertain", None
    try:
        dm_id = parse_response(post(payload, username, password, environment))
        state = "isds_created"
    except Rejected:
        state = "isds_rejected"
    except (DispatchError, OSError, HTTPException):
        state = "uncertain"
    finally:
        try:
            with workspace._data(message.organization_id) as db:
                _tables(db)
                db.execute("INSERT INTO isds_outbound_events VALUES (?,?,?,?,?)",
                           (str(uuid4()), attempt, state, dm_id, now()))
        except sqlite3.Error:
            raise DispatchError("Výsledek ISDS nelze uložit. Před opakováním ověřte odeslané zprávy.") from None
    return {"attempt_id": attempt, "state": state, "dm_id": dm_id,
            "jmhz_completeness": "not_determined"}
