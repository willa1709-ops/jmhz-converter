"""Explicit JMHZ dispatch dialog; working XML remains blocked."""
from hashlib import sha256

from app.ui.qt_compat import QtWidgets, enum
from app.core.isds_dispatch import DispatchError, prepare, send, RECIPIENT


class ISDSDialog(QtWidgets.QDialog):
    def __init__(self, workspace, organization_id, import_id, draft_id, parent=None):
        super().__init__(parent)
        self.workspace, self.organization_id = workspace, organization_id
        self.import_id, self.draft_id = import_id, draft_id
        org = workspace.organization(organization_id)
        imported = workspace.get_import(organization_id, import_id)
        self.setWindowTitle("JMHZ – odeslání datovou schránkou")
        self.resize(540, 300)
        layout = QtWidgets.QVBoxLayout(self)
        self.summary = QtWidgets.QLabel(
            "Organizace: {0} | VS: {1}\nObdobí: {2}\nPříjemce ČSSZ: {3}".format(
                org.name, org.variable_symbol, imported.period.iso, RECIPIENT))
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        form = QtWidgets.QFormLayout()
        self.sender = QtWidgets.QLineEdit(org.identifiers.get("data_box_id", ""))
        self.username = QtWidgets.QLineEdit()
        self.password = QtWidgets.QLineEdit()
        self.password.setEchoMode(enum(QtWidgets.QLineEdit, "EchoMode", "Password"))
        form.addRow("Odesílající schránka", self.sender)
        form.addRow("Uživatelské jméno ISDS", self.username)
        form.addRow("Heslo ISDS (neukládá se)", self.password)
        layout.addLayout(form)
        xml = workspace.draft_bytes(organization_id, import_id, draft_id)
        self.xml_hash = sha256(xml).hexdigest()
        layout.addWidget(QtWidgets.QLabel("SHA-256 XML: " + self.xml_hash))
        ready = workspace.draft_validation(organization_id, import_id, draft_id).get("submission_ready") is True
        self.result = QtWidgets.QLabel("Odeslání povoleno pouze pro schválené finální XML." if ready
                                      else "BLOKOVÁNO: aktuální XML je pracovní a nemá schválenou připravenost.")
        self.result.setWordWrap(True)
        layout.addWidget(self.result)
        actions = QtWidgets.QHBoxLayout()
        self.send_button = QtWidgets.QPushButton("Odeslat JMHZ")
        self.send_button.setEnabled(ready)
        self.send_button.clicked.connect(self.send_now)
        actions.addWidget(self.send_button)
        close_button = QtWidgets.QPushButton("Zavřít")
        close_button.clicked.connect(self.reject)
        actions.addWidget(close_button)
        layout.addLayout(actions)

    def send_now(self):
        try:
            prepared = prepare(self.workspace, self.organization_id, self.import_id,
                               self.draft_id, self.sender.text().strip())
        except (ValueError, DispatchError):
            self.result.setText("Nelze ověřit finální XML, organizaci nebo odesílající schránku.")
            return
        prompt = "Opravdu odeslat měsíční JMHZ {0} do datové schránky {1}?\nSHA-256: {2}".format(
            prepared.period, RECIPIENT, prepared.xml_sha256)
        choice = QtWidgets.QMessageBox.question(self, "Potvrdit skutečné odeslání", prompt)
        if choice != enum(QtWidgets.QMessageBox, "StandardButton", "Yes"):
            return
        self.send_button.setEnabled(False)
        try:
            result = send(self.workspace, prepared, self.username.text(), self.password.text(),
                          confirmed=True, confirmed_hash=prepared.xml_sha256)
            if result["state"] == "isds_created":
                self.result.setText("ISDS vytvořilo zprávu {0}. Přijetí JMHZ ještě není potvrzeno.".format(result["dm_id"]))
            elif result["state"] == "isds_rejected":
                self.result.setText("ISDS požadavek odmítlo. Před opakováním ověřte historii.")
            else:
                self.result.setText("Stav je NEURČITÝ. NIKDY neopakovat bez ověření datové schránky.")
        except (ValueError, DispatchError):
            self.result.setText("Podání neproběhlo. Ověřte připravenost a historii ISDS.")
        finally:
            self.password.clear()
