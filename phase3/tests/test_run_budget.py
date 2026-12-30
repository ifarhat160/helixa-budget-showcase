"""Step 5 tests: one command for Phase 3, and the budget summary."""
import pytest

from helixa_budget.run_budget import run


@pytest.fixture(scope="module")
def result(phase2_db, tmp_path_factory):
    tmp = tmp_path_factory.mktemp("run")
    d = run(db_path=phase2_db, out_dir=tmp / "templates", report_path=tmp / "summary.html")
    return d, tmp


def test_everything_is_built(result):
    _, tmp = result
    assert len(list((tmp / "templates").glob("BUD2027_*.xlsx"))) == 19
    assert (tmp / "summary.html").stat().st_size > 5000


def test_profit_is_better_than_2026(result):
    k = result[0]["kpi"]
    assert k["profit"] > k["profit_n1"] > 0
    assert 0.05 < k["profit"] / k["revenue"] < 0.15


def test_pl_result_row_adds_up(result):
    pl = result[0]["pl"]
    lines = pl[pl.iloc[:, 0] != "RESULT"].iloc[:, 1].sum()
    assert pl[pl.iloc[:, 0] == "RESULT"].iloc[0, 1] == pytest.approx(lines, abs=1)


def test_watch_points_find_the_2026_stories(result):
    """The summary must spot the BJ7 volume, the titanium surcharge and the surface line load."""
    text = "\n".join(result[0]["watch"])
    assert "Volume HX-1101" in text
    assert "Price RM-TI64-BAR" in text
    assert "Capacity FR-SURF" in text


def test_missing_database_stops_with_a_clear_message(tmp_path):
    with pytest.raises(SystemExit, match="Database not found"):
        run(db_path=tmp_path / "nothing.duckdb")
