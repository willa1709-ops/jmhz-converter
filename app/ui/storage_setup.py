"""Interactive Windows setup. Passwords stay in the application process."""
from pathlib import Path
import sqlite3

from app.ui.qt_compat import QtWidgets, enum


def ask_passphrase(parent, title, *, confirm=False):
    mode = enum(QtWidgets.QLineEdit, "EchoMode", "Password")
    password, ok = QtWidgets.QInputDialog.getText(parent, title, "Obnovovací heslo:", mode)
    if not ok:
        return None
    if confirm:
        repeated, ok = QtWidgets.QInputDialog.getText(parent, title, "Zopakujte obnovovací heslo:", mode)
        if not ok:
            return None
        if password != repeated:
            QtWidgets.QMessageBox.warning(parent, title, "Zadaná hesla se liší.")
            return None
    return password


def windows_workspace():
    from app.core.encrypted_workspace import GENERATION, initialize_workspace, open_workspace, recover_workspace
    from app.core.storage_crypto import StorageError
    from app.ui.qt_compat import QtCore

    paths = QtCore.QStandardPaths
    message = QtWidgets.QMessageBox
    application_data = paths.writableLocation(enum(paths, "StandardLocation", "AppDataLocation"))
    local_data = paths.writableLocation(enum(paths, "StandardLocation", "AppLocalDataLocation"))
    if not application_data or not local_data:
        message.critical(None, "Chráněné úložiště", "Datové složky uživatelského profilu nejsou dostupné.")
        return None
    root = Path(application_data) / "workspace"
    exports = Path(local_data) / "JMHZ-exports"
    files = QtWidgets.QFileDialog
    yes, no = (enum(message, "StandardButton", name) for name in ("Yes", "No"))
    try:
        if (root / GENERATION).exists():
            try:
                return open_workspace(root, exports)
            except (StorageError, ValueError, sqlite3.Error):
                if message.question(None, "Obnova klíče", "Chráněné úložiště nelze otevřít. Použít obnovovací soubor pro tento prostor?",
                                    yes | no, no) != yes:
                    return None
                filename, _ = files.getOpenFileName(None, "Šifrovaný obnovovací soubor", "", "Klíč JMHZ (*.jmhzkey)")
                if not filename:
                    return None
                password = ask_passphrase(None, "Odemykání obnovovacího souboru")
                if password is None:
                    return None
                return recover_workspace(root, exports, Path(filename), password)

        if (root / "registry.sqlite3").exists():
            prompt = ("Převést databáze do nové šifrované generace? Zavřete ostatní instance včetně starších verzí. "
                      "Původní nešifrované soubory zůstanou pro kontrolovaný návrat na disku. "
                      "Uchovávejte je na chráněném svazku.")
        else:
            prompt = "Vytvořit šifrované úložiště a samostatný obnovovací soubor? Použijte dlouhé unikátní heslo z odděleného správce hesel."
        if message.question(None, "Chráněné úložiště", prompt, yes | no, no) != yes:
            return None
        filename, _ = files.getSaveFileName(None, "Nový obnovovací soubor mimo datový prostor", "", "Klíč JMHZ (*.jmhzkey)")
        if not filename:
            return None
        password = ask_passphrase(None, "Ochrana obnovovacího souboru", confirm=True)
        if password is None:
            return None
        return initialize_workspace(root, exports, Path(filename), password, legacy_configuration=root.parent)
    except Exception as error:
        detail = str(error) if isinstance(error, StorageError) else "Ověřte oprávnění, původní databáze, místo na disku a správný obnovovací soubor."
        message.critical(None, "Chráněné úložiště nelze otevřít", detail)
        return None
