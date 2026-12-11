"""Explicit JMHZ dispatch dialog; working XML remains blocked."""
from hashlib import sha256
import sqlite3

from app.ui.qt_compat import QtWidgets, enum
from app.core.isds_dispatch import DispatchError, history, prepare, send, RECIPIENT

STATES = {
    "started": "Výsledek neznámý. Ověřte odeslané zprávy v ISDS.",
    "uncertain": "Výsledek neznámý. Ověřte odeslané zprávy v ISDS.",
    "isds_rejected": "ISDS požadavek odmítlo.",
    "isds_created": "ISDS vytvořilo zprávu. Přijetí JMHZ zatím není potvrzeno.",
}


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
        self.sender.setReadOnly(bool(self.sender.text()))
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
        if not ready:
            status = "Pracovní XML není schválené k odeslání."
        elif not self.sender.text():
            status = "Zadejte ID schránky. ISDS ověří IČO jejího držitele."
        else:
            status = "Odeslání přes produkční ISDS."
        self.result = QtWidgets.QLabel(status)
        self.result.setWordWrap(True)
        layout.addWidget(self.result)
        self.attempts = QtWidgets.QPlainTextEdit()
        self.attempts.setReadOnly(True)
        layout.addWidget(QtWidgets.QLabel("Pokusy o odeslání v tomto období"))
        layout.addWidget(self.attempts)
        actions = QtWidgets.QHBoxLayout()
        self.send_button = QtWidgets.QPushButton("Odeslat JMHZ")
        self.can_send = ready
        self.refresh_history()
        self.send_button.clicked.connect(self.send_now)
        actions.addWidget(self.send_button)
        close_button = QtWidgets.QPushButton("Zavřít")
        close_button.clicked.connect(self.reject)
        actions.addWidget(close_button)
        layout.addLayout(actions)

    def refresh_history(self):
        period = self.workspace.get_import(self.organization_id, self.import_id).period.iso
        attempts = [row for row in history(self.workspace, self.organization_id) if row["period"] == period]
        lines = []
        for row in attempts:
            message_id = " (dmID " + row["dm_id"] + ")" if row["dm_id"] else ""
            lines.append("{0}  {1}{2}\n{3}".format(
                row["created_at"], STATES[row["state"]], message_id, row["xml_sha256"]))
        self.attempts.setPlainText("\n\n".join(lines) or "Zatím bez pokusu.")
        enabled = self.can_send and not any(row["xml_sha256"] == self.xml_hash for row in attempts)
        self.send_button.setEnabled(enabled)
        self.username.setEnabled(enabled)
        self.password.setEnabled(enabled)

    def send_now(self):
        if not self.send_button.isEnabled():
            return
        try:
            prepared = prepare(self.workspace, self.organization_id, self.import_id,
                               self.draft_id, self.sender.text().strip())
        except ValueError:
            self.result.setText("Nelze ověřit finální XML, organizaci nebo odesílající schránku.")
            return
        if prepared.xml_sha256 != self.xml_hash:
            self.result.setText("XML se změnilo. Otevřete dialog znovu.")
            self.send_button.setEnabled(False)
            return
        prompt = ("Odeslat JMHZ {0} přes produkční ISDS ze schránky {1} do schránky {2}?"
                  "\nSHA-256: {3}").format(prepared.period, prepared.sender_box, RECIPIENT, self.xml_hash)
        yes = enum(QtWidgets.QMessageBox, "StandardButton", "Yes")
        no = enum(QtWidgets.QMessageBox, "StandardButton", "No")
        choice = QtWidgets.QMessageBox.question(self, "Potvrdit skutečné odeslání", prompt, yes | no, no)
        if choice != yes:
            return
        self.send_button.setEnabled(False)
        try:
            result = send(self.workspace, prepared, self.username.text(), self.password.text(),
                          confirmed=True, confirmed_hash=self.xml_hash)
            self.result.setText(STATES[result["state"]])
        except DispatchError as error:
            self.result.setText(str(error))
        except (ValueError, sqlite3.Error):
            self.result.setText("Nelze ověřit místní evidenci. Před opakováním zkontrolujte ISDS.")
        finally:
            self.password.clear()
            try:
                self.refresh_history()
            except (ValueError, sqlite3.Error):
                self.result.setText("Nelze načíst historii. Před opakováním zkontrolujte ISDS.")
