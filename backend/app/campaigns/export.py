"""Campaign results as a CSV: the uploaded columns plus what each call found."""
from __future__ import annotations

import csv
import io
import re
from typing import Any, Dict, List

from app.core.store import Doc

RESULT_COLUMNS = ["status", "attempts", "last_result", "outcome", "summary", "last_call_id"]
_NUMBER = re.compile(r"^[+-]?[\d\s().-]+$")


def _safe(value: Any) -> str:
    """Neutralise spreadsheet formulas (=, +, -, @) in untrusted cells; plain
    numbers like "+91 98765 43210" or "-20" are left alone."""
    if value is None:
        return ""
    text = str(value)
    if text[:1] in ("=", "+", "-", "@") and not _NUMBER.match(text):
        return "'" + text
    return text


def _ordered_keys(rows: List[Dict[str, Any]]) -> List[str]:
    keys: Dict[str, None] = {}
    for row in rows:
        for key in row:
            keys.setdefault(key, None)
    return list(keys)


def contacts_csv(contacts: List[Doc]) -> str:
    variable_keys = _ordered_keys([c.variables or {} for c in contacts])
    analysis_keys = _ordered_keys([c.analysis or {} for c in contacts])
    header = ["row", "phone", *variable_keys, *RESULT_COLUMNS, *(f"analysis_{k}" for k in analysis_keys)]

    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(header)
    for c in contacts:
        variables, analysis = c.variables or {}, c.analysis or {}
        writer.writerow(
            [
                c.row,
                c.phone,
                *(_safe(variables.get(k)) for k in variable_keys),
                *(_safe(c.get(k)) for k in RESULT_COLUMNS),
                *(_safe(analysis.get(k)) for k in analysis_keys),
            ]
        )
    return out.getvalue()
