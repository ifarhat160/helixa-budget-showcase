"""Smoke tests: format quirks, determinism, and that every planted anomaly is in the output."""
from pathlib import Path

import pytest

from sap_simulator.generate import build
from sap_simulator.sap_format import parse_amount, read_se16n, sap_amount, sap_date

REF = Path(__file__).resolve().parents[2] / "phase0" / "reference-data"


@pytest.fixture(scope="module")
def out(tmp_path_factory):
    d = tmp_path_factory.mktemp("exports")
    build(REF, d)
    return d


def test_amount_format():
    assert sap_amount(-1234.5) == "1.234,50-"
    assert sap_amount(1234567.891) == "1.234.567,89"
    assert parse_amount("1.234,50-") == -1234.5


def test_date_format():
    from datetime import date
    assert sap_date(date(2026, 3, 5)) == "05.03.2026"


def test_deterministic(out, tmp_path):
    build(REF, tmp_path)
    for f in ("ACDOCA.txt", "MATDOC.txt", "AFKO_AFRU.txt", "_manifest/anomalies.csv"):
        assert (out / f).read_bytes() == (tmp_path / f).read_bytes(), f


def test_anomalies_present(out):
    import pandas as pd
    man = pd.read_csv(out / "_manifest" / "anomalies.csv", dtype=str, keep_default_na=False)
    a = read_se16n(out / "ACDOCA.txt")
    keys = ("RBUKRS=" + a.RBUKRS + "|GJAHR=" + a.GJAHR + "|BELNR=" + a.BELNR + "|DOCLN=" + a.DOCLN)
    for r in man[man.table == "ACDOCA"].itertuples():
        assert r.record_key in set(keys), r.anomaly_id
    assert (a.RCNTR == "0000499999").sum() == 4
    assert keys.duplicated().sum() == 2


def test_cost_centers_padded(out):
    c = read_se16n(out / "CSKS_CSKT.txt")
    assert c.KOSTL.str.len().eq(10).all() and c.KOSTL.str.startswith("0000").all()
