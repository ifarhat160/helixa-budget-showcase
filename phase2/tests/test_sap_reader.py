"""Step 1 tests: the SAP reader and the 3 converters."""
from datetime import date

from helixa_ingest.sap_reader import (
    DEFAULT_EXPORT_DIR, parse_sap_date, parse_sap_number, read_sap_file, strip_zeros,
)


def test_parse_date():
    assert parse_sap_date("31.01.2025") == date(2025, 1, 31)
    assert parse_sap_date("00.00.0000") is None
    assert parse_sap_date("") is None


def test_parse_number():
    assert parse_sap_number("1.234,56-") == -1234.56
    assert parse_sap_number("1.234.567,89") == 1234567.89
    assert parse_sap_number("0,000") == 0.0
    assert parse_sap_number("") is None


def test_strip_zeros():
    assert strip_zeros("0000603100") == "603100"
    assert strip_zeros("HX-1001") == "HX-1001"
    assert strip_zeros("000") == "0"
    assert strip_zeros("") is None


def test_read_acdoca():
    df = read_sap_file(DEFAULT_EXPORT_DIR / "ACDOCA.txt")
    assert len(df) == 5314                       # same count as _manifest/row_counts.csv
    assert list(df.columns)[:3] == ["RLDNR", "RBUKRS", "GJAHR"]
    assert not df["SGTXT"].str.endswith(" ").any()   # trailing spaces removed


def test_row_counts_match_manifest():
    import pandas as pd
    expected = pd.read_csv(DEFAULT_EXPORT_DIR / "_manifest" / "row_counts.csv")
    for row in expected.itertuples():
        df = read_sap_file(DEFAULT_EXPORT_DIR / f"{row.file}.txt")
        assert len(df) == row.rows, row.file
