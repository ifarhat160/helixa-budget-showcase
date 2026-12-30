"""Step 2a: the 2027 SAP files and the hidden answer key."""
import pandas as pd
import pytest

from helixa_variance.simulate_2027 import EVENTS_2027, LAST_MONTH, simulate


def _read(path):
    """Read an SE16N export the simple way (all text)."""
    lines = path.read_bytes().decode("cp1252").split("\r\n")[5:]
    rows = [line.split("\t")[1:] for line in lines if line]
    return pd.DataFrame(rows[1:], columns=rows[0])


def test_files_hold_january_to_june_2027_only(exports_2027):
    acdoca = _read(exports_2027 / "ACDOCA.txt")
    assert set(acdoca.GJAHR) == {"2027"}
    assert sorted(set(acdoca.POPER)) == [f"{m:03d}" for m in range(1, LAST_MONTH + 1)]
    assert set(acdoca.BUDAT.str[-4:]) == {"2027"}
    matdoc = _read(exports_2027 / "MATDOC.txt")
    assert set(matdoc.MJAHR) == {"2027"}
    tcurr = _read(exports_2027 / "TCURR_2027.txt")
    assert len(tcurr) == 2 * LAST_MONTH and set(tcurr.KURST) == {"M", "C"}


def test_sap_quirks_are_kept(exports_2027):
    raw = (exports_2027 / "ACDOCA.txt").read_bytes()
    assert b"\r\n" in raw and raw.startswith(b"05.07.2027")
    acdoca = _read(exports_2027 / "ACDOCA.txt")
    assert acdoca.RACCT.str.len().eq(10).all()                      # leading zeros
    assert acdoca.HSL.str.endswith("-").any()                       # trailing minus
    assert acdoca.BELNR.str.len().eq(10).all()


def test_order_numbers_do_not_clash_with_2025_2026(exports_2027):
    from helixa_variance.paths import PHASE1_EXPORT_DIR
    old = set(_read(PHASE1_EXPORT_DIR / "AFKO_AFRU.txt").AUFNR)
    new = set(_read(exports_2027 / "AFKO_AFRU.txt").AUFNR)
    assert new and not (old & new)


def test_answer_key_lists_the_nine_events(exports_2027):
    key = pd.read_csv(exports_2027 / "_manifest" / "key.csv", dtype=str)
    assert list(key.event_id) == [e["event_id"] for e in EVENTS_2027]
    assert set(key.variance_type) == {"revenue_volume", "sales_price", "material_price", "material_yield",
                                      "efficiency", "labour_rate", "headcount", "spending", "fx"}
    impact = key.set_index("event_id").impact_eur.astype(float)
    assert (impact < 0).all()                                       # every event hurts the result
    assert impact["E27-08"] == -60000
    assert impact["E27-07"] == pytest.approx(-2 * 42000 / 13 * 1.45 * 4, rel=0.01)


def test_same_seed_same_files(actuals_db_master, tmp_path, exports_2027):
    simulate(db_path=actuals_db_master, out_dir=tmp_path, key_path=tmp_path / "key.csv")
    for name in ("ACDOCA.txt", "AFKO_AFRU.txt", "MATDOC.txt", "TCURR_2027.txt"):
        assert (tmp_path / name).read_bytes() == (exports_2027 / name).read_bytes(), name
