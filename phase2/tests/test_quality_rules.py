"""Step 3 tests: the quality rules catch the 27 planted anomalies, and nothing else."""
import pandas as pd
import pytest

from helixa_ingest.load_raw import load_raw
from helixa_ingest.prepare import typed_tables
from helixa_ingest.quality_rules import RULES, run_quality_checks
from helixa_ingest.sap_reader import DEFAULT_EXPORT_DIR

MANIFEST = pd.read_csv(DEFAULT_EXPORT_DIR / "_manifest" / "anomalies.csv",
                       dtype=str, keep_default_na=False)


@pytest.fixture(scope="module")
def issues(tmp_path_factory):
    db = tmp_path_factory.mktemp("db") / "test.duckdb"
    load_raw(db_path=db)
    return run_quality_checks(typed_tables(db))


def as_set(df, rule_col):
    return set(zip(df[rule_col], df["table"], df["record_key"]))


def test_every_manifest_category_has_a_rule():
    assert set(MANIFEST["category"]) <= set(RULES)


@pytest.mark.parametrize("anomaly", list(MANIFEST.itertuples()), ids=lambda a: a.anomaly_id)
def test_each_planted_anomaly_is_caught(issues, anomaly):
    found = issues[(issues["rule"] == anomaly.category)
                   & (issues["table"] == anomaly.table)
                   & (issues["record_key"] == anomaly.record_key)]
    assert len(found) == 1, f"{anomaly.anomaly_id} {anomaly.description} not caught"


def test_no_false_alarms(issues):
    """Every issue found is a planted anomaly: the rules don't flag clean rows
    (and the 6 real business events, like the 85 k spindle overhaul, are NOT errors)."""
    extra = as_set(issues, "rule") - as_set(MANIFEST, "category")
    assert extra == set()


def test_severity_matches_manifest(issues):
    merged = issues.merge(MANIFEST, left_on=["rule", "table", "record_key"],
                          right_on=["category", "table", "record_key"])
    assert (merged["severity_x"] == merged["severity_y"]).all()
