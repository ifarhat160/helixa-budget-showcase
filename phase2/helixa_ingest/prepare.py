"""Step 3 (part 1): turn the raw text tables into typed pandas tables.

The raw layer keeps SAP text ("1.956,48-"). To check the data we need real
numbers and dates, so this module converts the columns we use, with the step 1
converters. The original text columns are kept as they are; the converted ones
replace them in the copy we return.

Used by the quality rules (step 3) and later by the cleaned layer (step 4).
"""
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from helixa_ingest.load_raw import DEFAULT_DB_PATH
from helixa_ingest.sap_reader import parse_sap_date, parse_sap_number, strip_zeros

# Which columns to convert, table by table.
DATE_COLUMNS = {
    "acdoca": ["BLDAT", "BUDAT"],
    "afko_afru": ["GSTRP", "GLTRP", "BUDAT"],
    "matdoc": ["BUDAT"],
    "csks_cskt": ["DATAB", "DATBI"],
}
NUMBER_COLUMNS = {
    "acdoca": ["WSL", "HSL", "KSL", "MSL"],
    "acdocp": ["HSL", "KSL", "MSL"],
    "afko_afru": ["GAMNG", "LMNGA", "XMNGA", "ISM01"],
    "matdoc": ["MENGE", "DMBTR"],
    "tcurr": ["UKURS"],
    "crhd": ["TARIF", "KAPAZ"],
    "mara_mbew": ["STPRS"],
    "plko_plpo": ["BMSCH", "VGW01"],
    "stko_stpo": ["BMENG", "MENGE"],
}
ZERO_COLUMNS = {   # SAP keys padded with leading zeros
    "acdoca": ["RACCT", "RCNTR", "LIFNR", "AUFNR"],
    "acdocp": ["RACCT", "RCNTR"],
    "csks_cskt": ["KOSTL"],
    "ska1_skat": ["SAKNR"],
    "crhd": ["KOSTL"],
    "lfa1": ["LIFNR"],
    "matdoc": ["AUFNR", "LIFNR"],
    "afko_afru": ["AUFNR"],
}
INT_COLUMNS = {    # numbers stored as text that we want as integers
    "acdoca": ["GJAHR", "POPER"],
    "acdocp": ["GJAHR", "POPER"],
}


def read_raw_tables(db_path=DEFAULT_DB_PATH) -> dict:
    """Read every raw.<table> from DuckDB into a dict {table name: DataFrame}."""
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        names = [r[0] for r in con.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'raw'"
        ).fetchall()]
        return {name: con.execute(f"SELECT * FROM raw.{name}").df() for name in names}
    finally:
        con.close()


def to_typed(table: str, df: pd.DataFrame) -> pd.DataFrame:
    """Return a copy of one raw table with dates, numbers and keys converted."""
    df = df.copy()
    for col in DATE_COLUMNS.get(table, []):
        # "datetime64[s]" (precision = seconds) can hold SAP's "valid until 31.12.9999";
        # the pandas default (nanoseconds) stops in the year 2262.
        dates = df[col].map(parse_sap_date).tolist()
        df[col] = pd.Series(np.array(dates, dtype="datetime64[s]"), index=df.index)
    for col in NUMBER_COLUMNS.get(table, []):
        df[col] = df[col].map(parse_sap_number).astype(float)
    for col in ZERO_COLUMNS.get(table, []):
        df[col] = df[col].map(strip_zeros)
    for col in INT_COLUMNS.get(table, []):
        df[col] = df[col].astype(int)
    if table == "tcurr":
        # SAP stores TCURR dates "inverted": GDATU = 99999999 - yyyymmdd
        df["VALID_FROM"] = pd.to_datetime(
            (99999999 - df["GDATU"].astype(int)).astype(str), format="%Y%m%d")
    return df


def typed_tables(db_path=DEFAULT_DB_PATH) -> dict:
    """All raw tables, converted. {table name: typed DataFrame}"""
    return {name: to_typed(name, df) for name, df in read_raw_tables(db_path).items()}
