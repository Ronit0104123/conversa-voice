"""
Read a contact list from a CSV or Excel file.

The first row is the header. One column holds the phone number (detected by
name, or chosen by the user); every other column becomes a {{variable}} for
that contact's call, keyed by the header in snake_case, so a sheet with
"Customer Name, Order ID, Amount" fills {{customer_name}}, {{order_id}} and
{{amount}} in the agent's prompt.

Bad rows don't fail the import: they're reported with their row number and
the reason, and the good rows go in.
"""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Dict, Iterable, Iterator, List, Optional

from app.campaigns.phones import normalize_phone

MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_ROWS = 10_000
MAX_VALUE_CHARS = 500

PHONE_HEADERS = ("phone", "phone_number", "mobile", "mobile_number", "number", "contact_number", "msisdn", "phone_no")


class ImportFailed(ValueError):
    """The file as a whole can't be used (wrong type, empty, no phone column)."""


@dataclass
class RowError:
    row: int  # 1-based, as shown in a spreadsheet (the header is row 1)
    reason: str
    value: str = ""


@dataclass
class ParsedContact:
    row: int
    phone: str
    variables: Dict[str, str]


@dataclass
class ImportResult:
    columns: List[str]
    phone_column: str
    contacts: List[ParsedContact] = field(default_factory=list)
    errors: List[RowError] = field(default_factory=list)


def column_key(header: Any) -> str:
    """'Customer Name' → 'customer_name', '#Order-ID' → 'order_id'."""
    key = re.sub(r"[^0-9a-zA-Z]+", "_", str(header or "").strip()).strip("_").lower()
    if key and key[0].isdigit():
        key = f"col_{key}"
    return key[:64]


def _unique_keys(headers: Iterable[Any]) -> List[str]:
    keys: List[str] = []
    for i, header in enumerate(headers, start=1):
        key = column_key(header) or f"column_{i}"
        base, n = key, 2
        while key in keys:
            key = f"{base}_{n}"
            n += 1
        keys.append(key)
    return keys


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, datetime):
        value = value.date() if value.time() == datetime.min.time() else value
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return str(value).strip()[:MAX_VALUE_CHARS]


def _csv_rows(content: bytes) -> Iterator[List[Any]]:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = content.decode("latin-1")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    yield from csv.reader(io.StringIO(text), dialect)


def _xlsx_rows(content: bytes) -> Iterator[List[Any]]:
    from openpyxl import load_workbook

    try:
        book = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception as e:  # openpyxl raises several unrelated types for bad files
        raise ImportFailed("That file isn't a readable Excel workbook.") from e
    try:
        for row in book.worksheets[0].iter_rows(values_only=True):
            yield list(row)
    finally:
        book.close()


def _rows(filename: str, content: bytes) -> Iterator[List[Any]]:
    name = filename.lower()
    if name.endswith((".xlsx", ".xlsm")):
        return _xlsx_rows(content)
    if name.endswith((".csv", ".tsv", ".txt")):
        return _csv_rows(content)
    raise ImportFailed("Upload a .csv or .xlsx file.")


def _pick_phone_column(keys: List[str], requested: Optional[str]) -> str:
    if requested:
        key = column_key(requested)
        if key not in keys:
            raise ImportFailed(f"There's no column called '{requested}'. Columns: {', '.join(keys)}.")
        return key
    for candidate in PHONE_HEADERS:
        if candidate in keys:
            return candidate
    for key in keys:
        if "phone" in key or "mobile" in key:
            return key
    raise ImportFailed(f"Couldn't find a phone column. Name it 'phone' or pick one. Columns: {', '.join(keys)}.")


def parse_contacts(
    filename: str,
    content: bytes,
    *,
    phone_column: Optional[str] = None,
    default_country_code: str = "91",
    existing_phones: Iterable[str] = (),
) -> ImportResult:
    if len(content) > MAX_FILE_BYTES:
        raise ImportFailed("The file is larger than 5 MB.")
    rows = _rows(filename, content)

    header = next((r for r in rows if any(_cell(v) for v in r)), None)
    if header is None:
        raise ImportFailed("The file is empty.")
    keys = _unique_keys(header)
    phone_key = _pick_phone_column(keys, phone_column)
    phone_index = keys.index(phone_key)

    result = ImportResult(columns=keys, phone_column=phone_key)
    seen = set(existing_phones)
    data_rows = 0
    for row_number, row in enumerate(rows, start=2):
        values = [_cell(v) for v in row]
        if not any(values):
            continue
        data_rows += 1
        if data_rows > MAX_ROWS:
            result.errors.append(RowError(row_number, f"Only the first {MAX_ROWS} rows are imported."))
            break
        raw_phone = row[phone_index] if phone_index < len(row) else None
        phone = normalize_phone(raw_phone, default_country_code)
        if phone is None:
            result.errors.append(RowError(row_number, "invalid phone number", _cell(raw_phone)))
            continue
        if phone in seen:
            result.errors.append(RowError(row_number, "duplicate phone number", phone))
            continue
        seen.add(phone)
        variables = {
            key: value for key, value in zip(keys, values) if key != phone_key and value
        }
        result.contacts.append(ParsedContact(row=row_number, phone=phone, variables=variables))
    return result
