import io
from datetime import date, datetime

import pytest
from openpyxl import Workbook

from app.campaigns.importer import MAX_FILE_BYTES, ImportFailed, column_key, parse_contacts
from app.campaigns.phones import mask_phone, normalize_phone


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("+91 98765-43210", "+919876543210"),
        ("098765 43210", "+919876543210"),
        ("919876543210", "+919876543210"),
        ("9876543210", "+919876543210"),
        ("0091 98765 43210", "+919876543210"),
        (9876543210, "+919876543210"),
        (9876543210.0, "+919876543210"),
        ("9876543210.0", "+919876543210"),
        ("+1 (415) 555-0100", "+14155550100"),
        ("+44 7700 900123", "+447700900123"),
    ],
)
def test_normalize_phone_accepts(raw, expected):
    assert normalize_phone(raw) == expected


@pytest.mark.parametrize(
    "raw", [None, "", "12345", "abc", "98765 4321x", "+91 12345 67890", "5876543210", 98765.5, True, "4155550100"]
)
def test_normalize_phone_rejects(raw):
    assert normalize_phone(raw) is None


def test_normalize_phone_other_default_country():
    assert normalize_phone("4155550100", "1") == "+14155550100"
    assert normalize_phone("+919876543210", "1") == "+919876543210"


def test_mask_phone():
    assert mask_phone("+919876543210") == "•••3210"
    assert mask_phone(None) is None


def test_column_key():
    assert column_key("Customer Name") == "customer_name"
    assert column_key("#Order-ID") == "order_id"
    assert column_key("  Amount (₹) ") == "amount"
    assert column_key("2nd line") == "col_2nd_line"


def test_csv_import_with_variables_errors_and_duplicates():
    content = (
        "Customer Name,Phone,Order ID,Amount\n"
        "Rahul,98765 43210,ZV1,1299\n"
        "Priya,not a number,ZV2,499\n"
        "\n"
        "Amit,+91 98765 43210,ZV3,799\n"
        "Sneha,91234 56789,ZV4,\n"
    ).encode()
    result = parse_contacts("orders.csv", content)
    assert result.phone_column == "phone"
    assert result.columns == ["customer_name", "phone", "order_id", "amount"]
    assert [(c.row, c.phone) for c in result.contacts] == [(2, "+919876543210"), (6, "+919123456789")]
    assert result.contacts[0].variables == {"customer_name": "Rahul", "order_id": "ZV1", "amount": "1299"}
    # Empty cells don't become variables (the agent's default applies instead).
    assert result.contacts[1].variables == {"customer_name": "Sneha", "order_id": "ZV4"}
    assert [(e.row, e.reason) for e in result.errors] == [(3, "invalid phone number"), (5, "duplicate phone number")]


def test_csv_semicolons_bom_and_phone_column_choice():
    content = "﻿name;mobile;alt_phone\nRavi;9876543210;9123456789\n".encode()
    default = parse_contacts("list.csv", content)
    assert default.phone_column == "mobile"
    chosen = parse_contacts("list.csv", content, phone_column="Alt Phone")
    assert chosen.phone_column == "alt_phone"
    assert chosen.contacts[0].phone == "+919123456789"
    assert chosen.contacts[0].variables == {"name": "Ravi", "mobile": "9876543210"}


def test_existing_phones_are_skipped():
    content = b"phone\n9876543210\n9123456789\n"
    result = parse_contacts("a.csv", content, existing_phones={"+919876543210"})
    assert [c.phone for c in result.contacts] == ["+919123456789"]
    assert result.errors[0].reason == "duplicate phone number"


def test_duplicate_headers_get_suffixes():
    result = parse_contacts("a.csv", b"phone,note,note\n9876543210,a,b\n")
    assert result.columns == ["phone", "note", "note_2"]
    assert result.contacts[0].variables == {"note": "a", "note_2": "b"}


def _xlsx(rows) -> bytes:
    book = Workbook()
    sheet = book.active
    for row in rows:
        sheet.append(row)
    buf = io.BytesIO()
    book.save(buf)
    return buf.getvalue()


def test_xlsx_import_handles_numbers_and_dates():
    content = _xlsx(
        [
            ["Name", "Phone Number", "Amount", "Delivery Date"],
            ["Rahul", 9876543210, 1299.0, datetime(2026, 12, 10)],
            [None, None, None, None],
            ["Priya", "+91 91234 56789", 499.5, date(2026, 12, 11)],
        ]
    )
    result = parse_contacts("Orders.XLSX", content)
    assert result.phone_column == "phone_number"
    assert [c.phone for c in result.contacts] == ["+919876543210", "+919123456789"]
    assert result.contacts[0].variables == {"name": "Rahul", "amount": "1299", "delivery_date": "2026-12-10"}
    assert result.contacts[1].variables["amount"] == "499.5"
    assert result.contacts[1].row == 4


def test_rejects_bad_files():
    with pytest.raises(ImportFailed, match="csv or .xlsx"):
        parse_contacts("contacts.pdf", b"x")
    with pytest.raises(ImportFailed, match="empty"):
        parse_contacts("a.csv", b"\n\n")
    with pytest.raises(ImportFailed, match="phone column"):
        parse_contacts("a.csv", b"name,email\nA,a@x.com\n")
    with pytest.raises(ImportFailed, match="no column called"):
        parse_contacts("a.csv", b"phone\n9876543210\n", phone_column="mobile")
    with pytest.raises(ImportFailed, match="5 MB"):
        parse_contacts("a.csv", b"x" * (MAX_FILE_BYTES + 1))
    with pytest.raises(ImportFailed, match="Excel"):
        parse_contacts("a.xlsx", b"not a zip file")


def test_row_limit(monkeypatch):
    from app.campaigns import importer

    monkeypatch.setattr(importer, "MAX_ROWS", 2)
    result = parse_contacts("a.csv", b"phone\n9876543210\n9876543211\n9876543212\n")
    assert len(result.contacts) == 2
    assert "first 2 rows" in result.errors[-1].reason
