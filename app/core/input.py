"""Import bez interpretace osobních identifikátorů jako čísel."""
from __future__ import annotations

import csv
import io
from pathlib import Path

from app.core.models import SourceTable, SourceRow

MAX_BYTES = 25 * 1024 * 1024
MAX_ROWS = 100_000


def _headers(values: list[str]) -> tuple[str, ...]:
    names = tuple(v.strip() for v in values)
    if not names or any(not n for n in names) or len(set(names)) != len(names):
        raise ValueError("Hlavičky musí být neprázdné a jedinečné.")
    return names


def _read_bytes(path: Path) -> bytes:
    with path.open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("Soubor překračuje limit 25 MiB.")
    return raw


def read_csv(path: Path, encoding: str = "auto", delimiter: str = "auto") -> SourceTable:
    return _parse_csv(_read_bytes(path), encoding, delimiter)


def _parse_csv(raw: bytes, encoding: str, delimiter: str) -> SourceTable:
    if encoding == "auto":
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp1250")
    elif encoding in {"utf-8-sig", "cp1250"}:
        text = raw.decode(encoding)
    else:
        raise ValueError("Nepodporované kódování.")
    if delimiter == "auto":
        try:
            delimiter = csv.Sniffer().sniff(text[:65536], delimiters=";,\t|").delimiter
        except csv.Error as exc:
            raise ValueError("Nelze určit oddělovač. Vyberte jej ručně.") from exc
    if delimiter not in {";", ",", "\t", "|"}:
        raise ValueError("Nepodporovaný oddělovač.")
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
    try:
        names = _headers(next(reader))
        rows = []
        while True:
            number = reader.line_num + 1
            values = next(reader, None)
            if values is None:
                break
            if not values:
                continue
            if len(values) != len(names):
                raise ValueError(f"Řádek {number}: počet buněk neodpovídá hlavičce.")
            rows.append(SourceRow(number, dict(zip(names, values))))
            if len(rows) > MAX_ROWS:
                raise ValueError("Překročen limit 100 000 záznamů.")
    except StopIteration as exc:
        raise ValueError("Prázdný soubor.") from exc
    except csv.Error as exc:
        raise ValueError(f"Neplatné CSV u řádku {reader.line_num}.") from exc
    if not rows:
        raise ValueError("Soubor neobsahuje datové řádky.")
    return SourceTable(names, tuple(rows))



def read_xlsx(path: Path) -> SourceTable:
    return _parse_xlsx(_read_bytes(path))


def read_source_snapshot(path: Path, encoding: str, delimiter: str) -> tuple[SourceTable, str]:
    from hashlib import sha256

    raw = _read_bytes(path)
    table = _parse_xlsx(raw) if path.suffix.lower() == ".xlsx" else _parse_csv(raw, encoding, delimiter)
    return table, sha256(raw).hexdigest()


def _parse_xlsx(raw: bytes) -> SourceTable:
    from openpyxl import load_workbook
    from zipfile import ZipFile

    with ZipFile(io.BytesIO(raw)) as archive:
        if sum(i.file_size for i in archive.infolist()) > 100 * 1024 * 1024:
            raise ValueError("Rozbalený XLSX překračuje limit 100 MiB.")
    workbook = load_workbook(io.BytesIO(raw), read_only=True, data_only=False, keep_links=False)
    try:
        sheet = workbook.active
        if sheet.max_row and sheet.max_row > MAX_ROWS + 1:
            raise ValueError("Překročen limit 100 000 záznamů.")
        cells = sheet.iter_rows()
        header = next(cells)
        if any(c.value is not None and c.data_type != "s" for c in header):
            raise ValueError("Hlavičky XLSX musí být textové.")
        names = _headers([c.value or "" for c in header])
        rows = []
        for number, row in enumerate(cells, 2):
            if number > MAX_ROWS + 1:
                raise ValueError("Překročen limit 100 000 záznamů.")
            if all(c.value is None for c in row):
                continue
            values, numeric = {}, set()
            for name, cell in zip(names, row):
                if cell.value is None:
                    values[name] = ""
                elif cell.data_type == "s":
                    values[name] = cell.value
                elif cell.data_type == "n" and isinstance(cell.value, (int, float)):
                    from decimal import Decimal
                    value = Decimal(str(cell.value))
                    if not value.is_finite():
                        raise ValueError(f"Řádek {number}: nekonečná číselná hodnota.")
                    values[name] = format(value, "f")
                    numeric.add(name)
                else:
                    raise ValueError(f"Řádek {number}: vzorce, chyby, logické a datumové buňky nejsou podporovány.")
            rows.append(SourceRow(number, values, frozenset(numeric)))
        if not rows:
            raise ValueError("Soubor neobsahuje datové řádky.")
        return SourceTable(names, tuple(rows))
    except StopIteration as exc:
        raise ValueError("Prázdný sešit.") from exc
    finally:
        workbook.close()
