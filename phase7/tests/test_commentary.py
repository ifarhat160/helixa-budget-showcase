"""Step 6: the monthly management comment and its figure check (fake Ollama, no real model needed)."""
import json

import duckdb
import pytest
from openpyxl import load_workbook

from helixa_challenger.ollama_client import OllamaClient, OllamaError, OllamaUnavailable, load_settings
from helixa_cockpit.budget_book import build_book
from helixa_cockpit.commentary import (check_content, check_figures, clean_answer, facts_text, load_facts,
                                       numbers_in, rules_comment, write_commentary)


class FakeOllama:
    """A pretend Ollama: gives back the prepared answers, one per question."""

    def __init__(self, answers=(), down=False):
        self.answers, self.down, self.chats = list(answers), down, 0

    def __call__(self, method, path, payload=None):
        if self.down:
            raise OllamaUnavailable("cannot reach Ollama (fake)")
        if path == "/api/version":
            return {"version": "0.0-fake"}
        if path == "/api/tags":
            return {"models": [{"name": "qwen3:4b"}]}
        if path == "/api/chat":
            self.chats += 1
            return {"message": {"content": json.dumps(self.answers.pop(0))}, "eval_count": 42}
        raise OllamaError(f"unexpected {method} {path}")


def client(fake):
    return OllamaClient(load_settings(), transport=fake)


def answer(headline="Group result 483.3k EUR below budget year to date.", extra=""):
    return {"headline": headline,
            "result": "June result 80.9k EUR vs 169.1k EUR budget. Year to date 524.4k EUR vs 1,007.6k EUR." + extra,
            "drivers": ["HX-1101 volume in the USA: 1,251 units vs 1,536 (-19%), -271.2k EUR.",
                        "Maintenance 420100 above budget: -63.4k EUR."],
            "outlook": "The 6+6 landing is 325.9k EUR vs a budget of 1,217.8k EUR.",
            "actions": ["Review the HX-1101 order book with Sales."]}


@pytest.fixture(scope="module")
def facts(cockpit_db_master):
    f = load_facts(cockpit_db_master)
    return f, facts_text(f)


def test_facts_match_the_variance_tables(facts, cockpit_db_master):
    f, text = facts
    with duckdb.connect(str(cockpit_db_master), read_only=True) as con:
        budget, actual = con.execute("SELECT SUM(budget_result_eur), SUM(actual_result_eur) "
                                     "FROM variance.reconciliation").fetchone()
    assert f["as_of"] == 202706 and f["month_name"] == "June"
    assert f["result"]["GROUP"]["ytd"]["actual"] == pytest.approx(actual)
    assert f["result"]["GROUP"]["ytd"]["budget"] == pytest.approx(budget)
    assert f"variance {(actual - budget) / 1000:+,.1f}k EUR" in text
    assert "landing" in text and "HX-1101" in text


def test_numbers_in():
    found = [(w, v, d, u) for w, v, d, u in numbers_in("Result -483.3k EUR, 1,251 units, 19%, HX-1101, Q2, 1.2 million")]
    assert [f[1] for f in found] == [483.3, 1251, 19, 1101, 1.2]
    assert found[-1][3] == "million"


def test_check_accepts_rounding_and_rejects_invented_figures(facts):
    _, text = facts
    ok = clean_answer(answer(extra=" About 483k EUR, 1.2 million budget, 48% below."))
    assert check_figures(ok, text)[1] == []
    bad = clean_answer(answer(extra=" Recovery of 150k EUR expected in Q3."))
    assert check_figures(bad, text)[1] == ["150k"]


def test_rules_template_passes_its_own_check(facts):
    f, text = facts
    comment = clean_answer(rules_comment(f))
    checked, wrong = check_figures(comment, text)
    assert checked > 10 and wrong == [] and check_content(comment, f, text) == []
    assert len(comment["drivers"]) >= 2 and comment["actions"]


def test_ai_comment_published(cockpit_db_master, tmp_path):
    fake = FakeOllama([answer()])
    result = write_commentary(db_path=cockpit_db_master, client=client(fake), reports_dir=tmp_path / "r",
                              data_dir=tmp_path / "d", cache_dir=tmp_path / "cache", progress=lambda t: None)
    assert result["source"] == "ai" and result["model"] == "qwen3:4b" and fake.chats == 1
    assert (tmp_path / "r" / "commentary_2027_06.md").exists()
    rows = duckdb.sql(f"SELECT * FROM read_parquet('{(tmp_path / 'd' / 'fact_commentary.parquet').as_posix()}')").df()
    assert list(rows.section.unique()) == ["Headline", "Result", "What drove it", "Outlook", "Actions", "About"]
    assert (rows.source == "ai").all() and len(rows) == 7 and rows.line_key.is_unique
    assert rows.text.iloc[-1].startswith("Written by the local AI (qwen3:4b)")
    # second run: from the cache, no new question
    again = FakeOllama([])
    result = write_commentary(db_path=cockpit_db_master, client=client(again), reports_dir=tmp_path / "r",
                              data_dir=tmp_path / "d", cache_dir=tmp_path / "cache", progress=lambda t: None)
    assert result["source"] == "ai" and again.chats == 0


def test_invented_figure_retry_then_fixed(cockpit_db_master, tmp_path):
    fake = FakeOllama([answer(extra=" 150k EUR saved."), answer()])
    result = write_commentary(db_path=cockpit_db_master, client=client(fake), reports_dir=tmp_path,
                              data_dir=tmp_path, cache_dir=tmp_path / "cache", progress=lambda t: None)
    assert result["source"] == "ai" and fake.chats == 2


def test_invented_figure_twice_falls_back_to_rules(cockpit_db_master, tmp_path):
    fake = FakeOllama([answer(extra=" 150k EUR saved."), answer(headline="Result down 999k EUR.")])
    result = write_commentary(db_path=cockpit_db_master, client=client(fake), reports_dir=tmp_path,
                              data_dir=tmp_path, cache_dir=tmp_path / "cache", progress=lambda t: None)
    assert result["source"] == "rules" and fake.chats == 2
    assert [r["not_in_facts"] for r in result["rejected_attempts"]] == [["150k"], ["999k"]]
    assert "not used" in (tmp_path / "commentary_2027_06.md").read_text(encoding="utf-8")
    assert not list((tmp_path / "cache").glob("*.json"))          # a rejected text is never cached


def test_ollama_off_uses_rules(cockpit_db_master, tmp_path):
    result = write_commentary(db_path=cockpit_db_master, client=client(FakeOllama(down=True)),
                              reports_dir=tmp_path, data_dir=tmp_path, progress=lambda t: None)
    assert result["source"] == "rules" and result["comment"]["headline"].startswith("June 2027")


def test_budget_book_gets_a_commentary_sheet(cockpit_db_master, tmp_path):
    write_commentary(db_path=cockpit_db_master, rules_only=True, reports_dir=tmp_path, data_dir=tmp_path)
    path, sheets = build_book(db_path=cockpit_db_master, reports_dir=tmp_path)
    assert sheets[:3] == ["Cover", "Summary", "Commentary"]
    ws = load_workbook(path)["Commentary"]
    assert ws["A1"].value.startswith("Management comment - June 2027")
    assert "'Commentary'!A1" in {c.hyperlink.location for row in load_workbook(path)["Cover"].iter_rows()
                                 for c in row if c.hyperlink}


def test_export_keeps_the_comment(cockpit_db_master, tmp_path):
    from helixa_cockpit.export_parquet import export
    write_commentary(db_path=cockpit_db_master, rules_only=True, reports_dir=tmp_path, data_dir=tmp_path)
    export(db_path=cockpit_db_master, out_dir=tmp_path)
    assert (tmp_path / "fact_commentary.parquet").exists()


# The first real qwen3:4b answer (on a PC without graphics card, 22.12.2026): every figure exists, but the wording is wrong.
REAL_ANSWER = {
    "headline": "Group June 2027 result significantly below budget with year to date performance deteriorating",
    "result": "Group June 2027 actuals: 80.9k EUR vs budget 169.1k EUR (-88.2k EUR). "
              "Year to date: 524.4k EUR vs budget 1,007.6k EUR (-483.3k EUR).",
    "drivers": ["Sales volume & mix reduced group June by 68.6k EUR",
                "Volume effect on costs increased group June by 15.0k EUR",
                "Sales price decreased group June by 11.9k EUR"],
    "outlook": "H2 2027 forecast shows US01 volume at 630 units vs 768 budgeted, leading to a 196.8k EUR gap. "
               "FR01 selling price and headcount will remain below budget, contributing to a 66.1k EUR and "
               "65.6k EUR gap respectively.",
    "actions": ["Address US01 volume shortfall by increasing Q2 production to meet budgeted 768 units",
                "Review FR01 headcount and labour rate to align with budgeted levels for H2",
                "Stabilize FR01 selling price to 748.72 EUR to close the 66.1k EUR gap"],
}


def test_real_answer_wording_is_caught(facts):
    f, text = facts
    answer = clean_answer(REAL_ANSWER)
    assert check_figures(answer, text)[1] == []                    # the figure check alone let it through
    problems = " | ".join(check_content(answer, f, text))
    assert "'748.72' belongs to HX-1002" in problems               # a product price written as the FR01 price
    assert "'196.8k' belongs to HX-1101" in problems               # the product is not named
    assert "year-to-date causes" in problems                       # drivers = June categories only
    assert "closed period" in problems                             # "increasing Q2 production"
    assert "headcount is ABOVE budget" in problems                 # "headcount will remain below budget"


def test_wrong_wording_twice_falls_back_to_rules(cockpit_db_master, tmp_path):
    fake = FakeOllama([REAL_ANSWER, REAL_ANSWER])
    result = write_commentary(db_path=cockpit_db_master, client=client(fake), reports_dir=tmp_path,
                              data_dir=tmp_path, cache_dir=tmp_path / "cache", progress=lambda t: None)
    assert result["source"] == "rules" and fake.chats == 2
    assert "closed period" in (tmp_path / "commentary_2027_06.md").read_text(encoding="utf-8")


def test_wrong_wording_then_fixed(cockpit_db_master, tmp_path):
    fake = FakeOllama([REAL_ANSWER, answer()])
    result = write_commentary(db_path=cockpit_db_master, client=client(fake), reports_dir=tmp_path,
                              data_dir=tmp_path, cache_dir=tmp_path / "cache", progress=lambda t: None)
    assert result["source"] == "ai" and fake.chats == 2
