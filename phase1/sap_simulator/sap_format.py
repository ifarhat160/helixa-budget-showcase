"""Formatting helpers that reproduce SE16N / ALV "text with tabs" exports.

Quirks reproduced (Phase 2 must undo all of them):
- cp1252 ("ANSI") encoding, CRLF line endings
- a 4-line technical header, then a blank line, then the column header
- an empty first column (ALV exports start every line with a tab)
- dates dd.mm.yyyy, empty dates as 00.00.0000
- amounts 1.234,56- (dot thousands, comma decimals, trailing minus)
- quantities with 3 decimals, numeric keys left-padded with zeros
- text fields right-padded with spaces to their SAP length
"""
from datetime import date
from pathlib import Path
import pandas as pd

ENCODING = "cp1252"
NEWLINE = "\r\n"


def alpha(value, length=10):
    """SAP ALPHA conversion: pad numeric keys with leading zeros."""
    if value is None or value == "" or (isinstance(value, float) and pd.isna(value)):
        return ""
    s = str(value).strip()
    return s.zfill(length) if s.isdigit() else s


def sap_date(d):
    if d is None or (isinstance(d, float) and pd.isna(d)) or d == "":
        return "00.00.0000"
    if isinstance(d, str):
        return d
    return d.strftime("%d.%m.%Y")


def sap_amount(x, decimals=2):
    """1234.5 -> '1.234,50' ; -1234.5 -> '1.234,50-'"""
    if x is None or (isinstance(x, float) and pd.isna(x)):
        return ""
    neg = x < 0
    s = f"{abs(x):,.{decimals}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return s + ("-" if neg else "")


def sap_qty(x):
    return sap_amount(x, 3)


def pad(text, length):
    return str(text if text is not None else "")[:length].ljust(length)


def write_se16n(df: pd.DataFrame, path: Path, table: str, run_date: date, user="HXBATCH"):
    """Write a dataframe of already-formatted strings as an SE16N export."""
    lines = [
        f"{run_date.strftime('%d.%m.%Y')}{' ' * 20}Dynamic List Display{' ' * 20}1",
        f"Table:{chr(9)}{table}",
        f"Displayed Fields:{chr(9)}{len(df.columns)} of {len(df.columns)}{chr(9)}Fixed Columns:{chr(9)}0",
        f"Exported by:{chr(9)}{user}",
        "",
        "\t" + "\t".join(df.columns),
    ]
    for row in df.astype(str).itertuples(index=False):
        lines.append("\t" + "\t".join(row))
    path.write_bytes((NEWLINE.join(lines) + NEWLINE).encode(ENCODING, errors="replace"))


def read_se16n(path: Path) -> pd.DataFrame:
    """Reference reader (used by tests; Phase 2 will have its own)."""
    text = Path(path).read_bytes().decode(ENCODING)
    rows = [l.split("\t")[1:] for l in text.split(NEWLINE)[5:] if l]
    return pd.DataFrame(rows[1:], columns=rows[0])


def parse_amount(s: str) -> float:
    s = s.strip()
    if not s:
        return 0.0
    neg = s.endswith("-")
    v = float(s.rstrip("-").replace(".", "").replace(",", "."))
    return -v if neg else v
