"""Step 4 tests: the cleaned layer and cleaned.dq_issues."""
import duckdb
import pytest

from helixa_ingest.build_cleaned import build_cleaned
from helixa_ingest.load_raw import load_raw


@pytest.fixture(scope="module")
def con(tmp_path_factory):
    db = tmp_path_factory.mktemp("db") / "test.duckdb"
    load_raw(db_path=db)
    build_cleaned(db_path=db)
    con = duckdb.connect(str(db), read_only=True)
    yield con
    con.close()


def one(con, sql):
    return con.execute(sql).fetchone()[0]


def test_dq_issues_has_the_27_anomalies(con):
    assert one(con, "SELECT COUNT(*) FROM cleaned.dq_issues") == 27


def test_exact_duplicates_removed(con):
    assert one(con, "SELECT COUNT(*) FROM cleaned.acdoca") == 5314 - 2
    assert one(con, "SELECT COUNT(*) FROM cleaned.matdoc") == 1077 - 1
    assert one(con, """SELECT COUNT(*) FROM (SELECT RBUKRS, GJAHR, BELNR, DOCLN
                       FROM cleaned.acdoca GROUP BY ALL HAVING COUNT(*) > 1)""") == 0


def test_other_problems_are_flagged_not_deleted(con):
    # 27 issues - 3 duplicate rows - 1 missing FX rate = 23 flagged rows
    flagged = one(con, """SELECT (SELECT COUNT(*) FROM cleaned.acdoca WHERE dq_rules IS NOT NULL)
                               + (SELECT COUNT(*) FROM cleaned.matdoc WHERE dq_rules IS NOT NULL)
                               + (SELECT COUNT(*) FROM cleaned.afko_afru WHERE dq_rules IS NOT NULL)""")
    assert flagged == 23


def test_types(con):
    types = dict(con.execute("""SELECT column_name, data_type FROM information_schema.columns
                                WHERE table_schema = 'cleaned' AND table_name = 'acdoca'""").fetchall())
    assert types["BUDAT"] == "DATE"
    assert types["HSL"] == "DOUBLE"
    assert types["POPER"] in ("BIGINT", "INTEGER")


def test_values_converted(con):
    racct, hsl = con.execute("""SELECT RACCT, HSL FROM cleaned.acdoca
                                WHERE BELNR = '0100000002' AND DOCLN = '000001'""").fetchone()
    assert racct == "603100" and hsl == -1956.48
    assert one(con, "SELECT MAX(DATBI) FROM cleaned.csks_cskt").year == 9999


def test_special_period_reported_in_12(con):
    assert one(con, "SELECT MAX(POPER_REPORT) FROM cleaned.acdoca") == 12
    assert one(con, "SELECT COUNT(*) FROM cleaned.acdoca WHERE POPER = 13") == 1
