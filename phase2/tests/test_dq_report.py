"""Step 6 tests: the data quality report."""
import pytest

from helixa_ingest.build_cleaned import build_cleaned
from helixa_ingest.build_reporting import build_reporting
from helixa_ingest.dq_report import build_report
from helixa_ingest.load_raw import load_raw


@pytest.fixture(scope="module")
def report(tmp_path_factory):
    folder = tmp_path_factory.mktemp("run")
    db = folder / "test.duckdb"
    load_raw(db_path=db)
    build_cleaned(db_path=db)
    build_reporting(db_path=db)
    return build_report(db_path=db, report_path=folder / "dq_report.html")


def test_report_file_written(report):
    path, _, _ = report
    text = path.read_text(encoding="utf-8")
    assert "data quality report" in text and "<table>" in text


def test_all_planted_anomalies_caught(report):
    _, _, man = report
    assert (man["caught"] == "yes").all()


def test_issue_counts(report):
    _, data, _ = report
    assert data["by_rule"]["issues"].sum() == 27
    by_severity = data["by_severity"].set_index("severity")["issues"].to_dict()
    assert by_severity == {"high": 18, "medium": 8, "info": 1}


def test_money_at_stake_for_decimal_shift(report):
    _, data, _ = report
    eur = data["by_rule"].set_index("rule").loc["decimal_shift", "eur_at_stake"]
    assert eur == pytest.approx(590090.00 + 106733.00)
