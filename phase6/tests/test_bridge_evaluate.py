"""Step 4: the bridge adds up, the top causes make sense, the engine finds the planted events."""
import shutil

import duckdb
import pandas as pd
import pytest

from helixa_variance.bridge import STEPS, build_bridge, run_bridge
from helixa_variance.evaluate import evaluate
from helixa_variance.variance import run_variance


@pytest.fixture(scope="module")
def graded(actuals_db_master, exports_2027, tmp_path_factory):
    base = tmp_path_factory.mktemp("step4")
    db = base / "test.duckdb"
    shutil.copy(actuals_db_master, db)
    run_variance(db_path=db)
    bridge, top = run_bridge(db_path=db)
    card, big = evaluate(db_path=db, key_path=exports_2027 / "_manifest" / "key.csv", reports_dir=base / "reports")
    return db, bridge, top, card, big, base


def test_bridge_walks_from_budget_to_actual(graded):
    _, bridge, _, _, _, _ = graded
    assert set(bridge.company_code) == {"FR01", "US01", "GROUP"}
    for company, rows in bridge.groupby("company_code"):
        rows = rows.sort_values("step_order")
        assert len(rows) == len(STEPS) + 2
        assert rows.cumulative_eur.iloc[-2] == pytest.approx(rows.amount_eur.iloc[-1], abs=3)   # last step = actual
    group = bridge[bridge.company_code == "GROUP"].set_index("step").amount_eur
    parts = bridge[bridge.company_code != "GROUP"].groupby("step").amount_eur.sum()
    assert (group - parts.reindex(group.index)).abs().max() <= 2


def test_bridge_unit():
    detail = pd.DataFrame(dict(company_code=["FR01", "FR01", "US01"], period=[1, 1, 1],
                               variance_type=["revenue_volume", "revenue_mix", "fx"], amount_eur=[-10.0, 4.0, 3.0]))
    recon = pd.DataFrame(dict(company_code=["FR01", "US01"], period=[1, 1], budget_result_eur=[100.0, 50.0],
                              actual_result_eur=[94.0, 53.0]))
    b = build_bridge(detail, recon).set_index(["company_code", "step"]).amount_eur
    assert b[("FR01", "Sales volume & mix")] == -6
    assert b[("GROUP", "Budget result")] == 150 and b[("GROUP", "Actual result")] == 147
    assert b[("GROUP", "FX")] == 3


def test_top_cause_is_the_bizjet_volume(graded):
    _, _, top, _, _, _ = graded
    first = top.iloc[0]
    assert first.object == "HX-1101" and first.cause.startswith("quantity")
    assert "units sold" in first.explanation
    assert top.explanation.str.len().gt(10).all()


def test_engine_finds_all_planted_events(graded):
    _, _, _, card, big, base = graded
    assert card.found.all(), card[~card.found]
    assert (big.explained_by != "").all(), big[big.explained_by == ""]
    assert (base / "reports" / "variance_scorecard.csv").exists()


def test_scorecard_is_not_written_to_the_database(graded):
    db = graded[0]
    con = duckdb.connect(str(db), read_only=True)
    tables = [t for (t,) in con.execute("SELECT table_name FROM information_schema.tables").fetchall()]
    con.close()
    assert "bridge" in tables and "top_causes" in tables
    assert not [t for t in tables if "score" in t or "key" in t]
