"""Phone number cleanup for contact lists."""
from __future__ import annotations

import re
from typing import Any, Optional

E164 = re.compile(r"^\+[1-9]\d{7,14}$")


def normalize_phone(raw: Any, default_country_code: str = "91") -> Optional[str]:
    """E.164 form ("+919876543210") of a number as people type it into a
    sheet, or None if it can't be a phone number.

    Handles "+91 98765-43210", "098765 43210", "919876543210",
    "9876543210" (local, gets the default country code) and Excel's habit of
    turning numbers into floats ("9876543210.0").
    """
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, float):
        if not raw.is_integer():
            return None
        raw = int(raw)
    text = str(raw).strip()
    if text.endswith(".0") and text[:-2].isdigit():
        text = text[:-2]
    if not text or re.search(r"[A-Za-z]", text):
        return None

    plus = text.startswith("+") or text.startswith("00")
    digits = re.sub(r"\D", "", text)
    if text.startswith("00"):
        digits = digits[2:]
    cc = default_country_code.lstrip("+")

    if not plus:
        digits = digits.lstrip("0") if len(digits.lstrip("0")) >= 10 else digits
        if cc == "91" and len(digits) == 10:
            digits = cc + digits
        elif cc != "91" and not digits.startswith(cc):
            digits = cc + digits
        elif cc == "91" and not (len(digits) == 12 and digits.startswith("91")):
            return None

    number = "+" + digits
    if not E164.match(number):
        return None
    # Indian mobiles start with 6–9 after the country code.
    if number.startswith("+91") and (len(number) != 13 or number[3] not in "6789"):
        return None
    return number


def mask_phone(number: Optional[str]) -> Optional[str]:
    return f"•••{number[-4:]}" if number else number
