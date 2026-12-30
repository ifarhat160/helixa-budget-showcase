"""Step 1: read an SAP export (SE16N "text with tabs") and convert its formats.

An SAP export is not a clean CSV. This module undoes its quirks:
- Windows cp1252 encoding and CRLF line endings =>for read SAP on windows from SAP on Windows
- 4 technical header lines + 1 blank line before the column names => identify the real header row before importing the data
- every line starts with a tab (empty first ALV column) => otherwise Python may create an unwanted column called Unnamed: 0.
- text fields padded with trailing spaces
- dates "31.01.2025" (empty = "00.00.0000")
- amounts "1.234,56-" (dot = thousands, comma = decimals, minus at the end)
- numeric keys with leading zeros ("0000603100")
"""
from datetime import date, datetime #Work with dates and times
from pathlib import Path # This helps Python navigate your computer's folders and locate files
import pandas as pd # For data manipulation 

ENCODING = "cp1252" #encoding tells Python how to interpret the characters stored in a file aka western files 
HEADER_LINES = 5  # skip the five preliminary lines for this export format (4 technical lines + 1 blank line)

# Export folder: ../phase1/sap_exports (next to phase2)
DEFAULT_EXPORT_DIR = Path(__file__).resolve().parents[2] / "phase1" / "sap_exports"

# 1st function :Read an SAP file and return a table where ALL columns are text. Nothing is converted here: this is the "raw" layer. only remove the trailing padding spaces.
def read_sap_file(path) -> pd.DataFrame:
    text = Path(path).read_bytes().decode(ENCODING)
    lines = text.splitlines()[HEADER_LINES:] # skip the technical header
    rows = [line.split("\t")[1:] for line in lines if line.strip()]  # Take every non-empty line, split it at each tab, and remove its first empty column [1:] = empty first column
    header, data = rows[0], rows[1:]
    df = pd.DataFrame(data, columns=header, dtype=object)
    return df.apply(lambda col: col.str.rstrip())

# 2nd function : function that converts a date coming from an SAP export into a real Python date.
def parse_sap_date(value):
    """'31.01.2025' -> date(2025, 1, 31); '00.00.0000' or '' -> None."""
    value = (value or "").strip()
    if value in ("", "00.00.0000"):
        return None
    return datetime.strptime(value, "%d.%m.%Y").date()

# 3rd function : function that converts a number coming from an SAP export into a real Python float.
def parse_sap_number(value):
    """'1.234,56-' -> -1234.56; '0,000' -> 0.0; '' -> None."""
    value = (value or "").strip()
    if value == "":
        return None
    negative = value.endswith("-")
    value = value.rstrip("-").replace(".", "").replace(",", ".")
    number = float(value)
    return -number if negative else number

#4 th function : function that removes leading zeros from a string, but leaves other characters intact.
def strip_zeros(value):
    """'0000603100' -> '603100'; 'HX-1001' stays 'HX-1001'; '' -> None."""
    value = (value or "").strip()
    if value == "":
        return None
    if value.isdigit():
        return value.lstrip("0") or "0"
    return value


def list_export_files(export_dir=DEFAULT_EXPORT_DIR):
    """All .txt files in the export folder, in alphabetical order."""
    return sorted(Path(export_dir).glob("*.txt"))


if __name__ == "__main__":
    # Demo: python -m helixa_ingest.sap_reader
    print(f"Folder read: {DEFAULT_EXPORT_DIR}\n")
    for f in list_export_files():
        df = read_sap_file(f)
        print(f"{f.stem:<10} {len(df):>6} rows  {len(df.columns):>3} columns")

    acdoca = read_sap_file(DEFAULT_EXPORT_DIR / "ACDOCA.txt")
    sample = acdoca[["RBUKRS", "BUDAT", "RACCT", "RCNTR", "HSL"]].head(5).copy()
    print("\nACDOCA raw (SAP text):")
    print(sample.to_string(index=False))
    sample["BUDAT"] = sample["BUDAT"].map(parse_sap_date)
    sample["RACCT"] = sample["RACCT"].map(strip_zeros)
    sample["RCNTR"] = sample["RCNTR"].map(strip_zeros)
    sample["HSL"] = sample["HSL"].map(parse_sap_number)
    print("\nACDOCA converted (dates, amounts, no leading zeros):")
    print(sample.to_string(index=False))
