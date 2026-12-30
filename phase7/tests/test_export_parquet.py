"""Step 1: the Parquet export for Power BI."""
import duckdb
import pandas as pd
import pytest

from helixa_cockpit.export_parquet import POWERBI_TYPES, export, table_queries


def read(folder, name):
    """Read a Parquet file with DuckDB (no pyarrow needed)."""
    with duckdb.connect() as con:
        return con.execute(f"SELECT * FROM read_parquet('{(folder / f'{name}.parquet').as_posix()}')").df()


def test_every_table_is_written(powerbi_data):
    counts = pd.read_csv(powerbi_data / "_row_counts.csv")
    expected = set(table_queries(202706, pd.Timestamp("2027-07-01")))
    assert set(counts.table) == expected
    assert {p.stem for p in powerbi_data.glob("*.parquet")} == expected
    assert (counts.rows > 0).all()


def test_types_and_dictionary(powerbi_data):
    dictionary = pd.read_csv(powerbi_data / "_dictionary.csv", encoding="utf-8-sig")
    assert set(dictionary.type) <= POWERBI_TYPES          # no NULL / HUGEINT / DECIMAL columns
    assert dictionary.description.notna().all()           # every column explained
    assert dictionary.table_description.notna().all()


def test_dimension_keys_are_unique(powerbi_data):
    for name, key in [("dim_date", "period_key"), ("dim_company", "company_code"),
                      ("dim_cost_center", "cost_center"), ("dim_account", "account"),
                      ("dim_material", "material_key"), ("dim_work_center", "work_center"),
                      ("dim_version", "version"), ("dim_variance_type", "variance_type")]:
        dim = read(powerbi_data, name)
        assert dim[key].notna().all() and dim[key].is_unique, name


@pytest.mark.parametrize("fact, column, dim", [
    ("fact_pnl", "period_key", "dim_date"), ("fact_pnl", "company_code", "dim_company"),
    ("fact_pnl", "cost_center", "dim_cost_center"), ("fact_pnl", "account", "dim_account"),
    ("fact_pnl", "material_key", "dim_material"), ("fact_pnl", "version", "dim_version"),
    ("fact_variance", "variance_type", "dim_variance_type"), ("fact_variance", "period_key", "dim_date"),
    ("fact_variance", "cost_center", "dim_cost_center"), ("fact_variance", "account", "dim_account"),
    ("fact_machine_efficiency", "work_center", "dim_work_center"),
    ("fact_production", "material_key", "dim_material"), ("fact_production", "period_key", "dim_date"),
    ("fact_production_plan", "material_key", "dim_material"),
    ("fact_challenge", "cost_center", "dim_cost_center"), ("fact_challenge", "account", "dim_account"),
    ("fact_fx_rate", "period_key", "dim_date"), ("fact_machine_efficiency", "period_key", "dim_date"),
    ("fact_bridge", "company_code", "dim_company"), ("fact_top_causes", "company_code", "dim_company"),
    ("fact_reforecast_summary", "company_code", "dim_company"),
    ("fact_reforecast_effects", "company_code", "dim_company"),
])
def test_fact_keys_exist_in_dimensions(powerbi_data, fact, column, dim):
    """Every key used by a fact is in its dimension (no blank rows in Power BI visuals)."""
    key = {"fact_variance": {"variance_type": "variance_type"}}.get(fact, {}).get(column, column)
    values = set(read(powerbi_data, fact)[column].dropna())
    assert values <= set(read(powerbi_data, dim)[key]), f"{fact}.{column} missing in {dim}"


def test_result_matches_phase6(powerbi_data, cockpit_db_master):
    """SUM(result_eur) gives the same results as the Phase 6 tables."""
    pnl = read(powerbi_data, "fact_pnl")
    result = pnl[pnl.period_key // 100 == 2027].groupby("version").result_eur.sum()
    with duckdb.connect(str(cockpit_db_master), read_only=True) as con:
        cascade = dict(con.execute("SELECT version, result_k_eur FROM budget.budget_cascade").fetchall())
        recon = con.execute("SELECT SUM(budget_result_eur), SUM(actual_result_eur) "
                            "FROM variance.reconciliation").fetchone()
        landing = con.execute("SELECT landing_result FROM variance.reforecast_summary "
                              "WHERE company_code = 'GROUP'").fetchone()[0]
    assert result["BUD2027_FINAL"] / 1000 == pytest.approx(cascade["BUD2027_FINAL"], abs=0.1)
    assert result["ACT"] == pytest.approx(recon[1], abs=1)
    assert result["RF2027_6P6"] == pytest.approx(landing, abs=1)
    h1 = pnl[(pnl.version == "BUD2027_FINAL") & (pnl.period_key.between(202701, 202706))].result_eur.sum()
    assert h1 == pytest.approx(recon[0], abs=1)


def test_variances_add_up_to_the_gap(powerbi_data):
    pnl = read(powerbi_data, "fact_pnl")
    ytd = pnl[pnl.period_key.between(202701, 202706)].groupby("version").result_eur.sum()
    variance = read(powerbi_data, "fact_variance").amount_eur.sum()
    assert variance == pytest.approx(ytd["ACT"] - ytd["BUD2027_FINAL"], abs=1)
    bridge = read(powerbi_data, "fact_bridge")
    assert set(bridge.company_code) == {"FR01", "US01"}                  # group = both added up
    steps = bridge.groupby("step").amount_eur.sum()
    assert steps["Actual result"] == pytest.approx(ytd["ACT"], abs=1)
    assert steps["Budget result"] == pytest.approx(ytd["BUD2027_FINAL"], abs=1)
    middle = bridge[~bridge.step.isin(["Budget result", "Actual result"])].amount_eur.sum()
    assert steps["Budget result"] + middle == pytest.approx(steps["Actual result"], abs=12)  # rounded to 1 EUR


def test_dates_and_meta(powerbi_data):
    meta = read(powerbi_data, "meta").iloc[0]
    assert meta.as_of_period == 202706 and meta.as_of_label == "06.2027"
    dates = read(powerbi_data, "dim_date").set_index("period_key")
    assert dates.loc[202706, "month_status"] == "actual" and dates.loc[202707, "month_status"] == "forecast"
    assert dates.is_ytd.sum() == 6


def test_database_is_not_changed(cockpit_db, tmp_path):
    before = cockpit_db.read_bytes()
    export(db_path=cockpit_db, out_dir=tmp_path / "out")
    assert cockpit_db.read_bytes() == before


def test_old_files_are_removed_and_missing_db_is_explained(cockpit_db, tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "old_table.parquet").write_bytes(b"x")
    export(db_path=cockpit_db, out_dir=out)
    assert not (out / "old_table.parquet").exists()
    with pytest.raises(FileNotFoundError, match="Run Phases 2 to 6"):
        export(db_path=tmp_path / "nothing.duckdb", out_dir=out)


def test_no_2027_actuals_is_explained(cockpit_db, tmp_path):
    with duckdb.connect(str(cockpit_db)) as con:
        con.execute("DELETE FROM reporting.fact_actuals WHERE fiscal_year = 2027")
    with pytest.raises(RuntimeError, match="Run Phase 6 first"):
        export(db_path=cockpit_db, out_dir=tmp_path / "out")
