"""Step 2 tests: the manager simulator and its answer key."""
import duckdb
import pandas as pd
import pytest

from helixa_returns.manager_simulator import simulate
from helixa_returns.read_returns import load_returns


@pytest.fixture
def simulated(workspace, tmp_path):
    db, templates, returns, _ = workspace
    key = simulate(template_dir=templates, out_dir=returns, key_path=tmp_path / "key.csv", db_path=db)
    return db, returns, key, tmp_path / "key.csv"


def test_one_workbook_per_manager_except_the_late_one(simulated):
    _, returns, key, _ = simulated
    files = list(returns.glob("BUD2027_*.xlsx"))
    assert len(files) == 18
    assert not any("420200" in f.name for f in files)          # 420200 never answers
    assert key.loc[key.scenario == "late", "cost_center"].tolist() == ["420200"]


def test_answer_key_has_ten_biases_and_three_honest_changes(simulated):
    key = simulated[2]
    by_cat = key.groupby("category")["scenario_id"].nunique()
    assert by_cat["bias"] == 10 and by_cat["honest"] == 3 and by_cat["untouched"] == 5 and by_cat["process"] == 2
    assert set(key.loc[key.category == "bias", "should_be_challenged"]) == {"yes"}
    assert set(key.loc[key.category != "bias", "should_be_challenged"]) == {"no"}


def test_key_is_written_as_csv(simulated):
    key, path = simulated[2], simulated[3]
    assert len(pd.read_csv(path, dtype=str, encoding="utf-8-sig")) == len(key)


def test_one_off_is_put_back(simulated):
    key = simulated[2]
    row = key[key.scenario == "one_off_repeated"].iloc[0]
    assert row.cost_center == "420100" and row.effect > 80000      # the 104k overhaul of October 2026


def test_read_back_matches_the_key(simulated):
    """Every euro the simulator added is found again in BUD2027_V1, cost center by cost center."""
    db, returns, key, _ = simulated
    log = load_returns(returns, db_path=db)
    assert (log.status == "rejected").sum() == 1
    assert log.loc[log.status == "rejected", "cost_center"].iloc[0] == "490300"
    con = duckdb.connect(str(db), read_only=True)
    diff = con.sql("""SELECT cost_center, SUM(amount_local) AS v1 FROM budget.budget_v1 GROUP BY 1""").df() \
        .merge(con.sql("""SELECT cost_center, SUM(amount_local) AS drv FROM budget.driver_budget GROUP BY 1""").df(),
               on="cost_center")
    con.close()
    diff = diff.dropna(subset=["cost_center"]).set_index("cost_center")
    expected = key.groupby("cost_center")["effect"].sum()
    for cc, effect in expected.items():
        assert diff.loc[cc, "v1"] - diff.loc[cc, "drv"] == pytest.approx(effect, abs=0.5), cc


def test_same_result_every_run(simulated, workspace, tmp_path):
    db, _, key, _ = simulated
    again = simulate(template_dir=workspace[1], out_dir=tmp_path / "again", key_path=tmp_path / "again.csv",
                     db_path=db)
    pd.testing.assert_frame_equal(key, again)
