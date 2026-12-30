"""Scoring the challenger against the manager simulator's answer key."""
import duckdb
import pytest

from helixa_challenger import challenger
from helixa_challenger.challenger import final_label, run_challenger
from helixa_challenger.evaluate import evaluate, load_answer_key
from helixa_challenger.evidence import build_evidence

CHALLENGE = {"verdict": "challenge", "bias_type": "salami_slicing", "severity": "high", "reason": "r",
             "question_to_manager": "q?", "accepted_amount": 0.0}
ACCEPT = {"verdict": "accept", "bias_type": "none", "severity": "low", "reason": "r",
          "question_to_manager": "", "accepted_amount": 0.0}


@pytest.fixture
def campaign(v1_db, tmp_path, monkeypatch):
    monkeypatch.setattr(challenger, "CACHE_DIR", tmp_path / "llm_cache")
    evidence, _ = build_evidence(db_path=v1_db)
    return v1_db, evidence


def quiet(*_):
    pass


def test_key_lines_match_the_line_ids(answer_key):
    key = load_answer_key(answer_key)
    assert set(key.category) == {"bias", "honest"}
    assert len(key[key.category == "bias"]) == 12 and key[key.category == "bias"].scenario_id.nunique() == 10
    assert "430100-606300-new" in set(key.line_id) and "420100-615200-n1" in set(key.line_id)


def test_rules_alone_meet_the_target(campaign, answer_key, tmp_path):
    db, _ = campaign
    run_challenger(db_path=db, rules_only=True, progress=quiet)
    card, summary = evaluate(db_path=db, key_path=answer_key, out_path=tmp_path / "card.csv")
    rules = summary.set_index("method").loc["rules"]
    assert rules.games_found == 10 and rules.lines_found == 12 and rules.false_alarms == 0
    assert rules.target_met and (tmp_path / "card.csv").exists()


def test_challenging_everything_gives_false_alarms(campaign, answer_key, fake_client, tmp_path):
    db, evidence = campaign
    client, _ = fake_client([CHALLENGE] * len(evidence))
    run_challenger(db_path=db, client=client, progress=quiet)
    _, summary = evaluate(db_path=db, key_path=answer_key, out_path=tmp_path / "card.csv")
    ai = summary.set_index("method").loc["AI"]
    assert ai.games_found == 10 and ai.false_alarms == 3 and not ai.target_met
    # labels come from the strongest rule, so most are right even though the AI said "salami" everywhere
    assert ai.right_label >= 10 and ai.ai_own_label == 3


def test_accepting_everything_finds_nothing(campaign, answer_key, fake_client, tmp_path):
    db, evidence = campaign
    client, _ = fake_client([ACCEPT] * len(evidence))
    run_challenger(db_path=db, client=client, progress=quiet)
    _, summary = evaluate(db_path=db, key_path=answer_key, out_path=tmp_path / "card.csv")
    ai = summary.set_index("method").loc["AI"]
    assert ai.games_found == 0 and ai.false_alarms == 0 and ai.missed_games.count("S") == 10


def test_final_label_prefers_the_strongest_rule():
    row = {"rules": "BIG_INCREASE,ONE_OFF_BACK,VAGUE_COMMENT"}
    assert final_label(CHALLENGE, row) == ("one_off_repeated", "rules")
    assert final_label(CHALLENGE, {"rules": "DOCUMENTED"}) == ("salami_slicing", "ai")
    assert final_label(ACCEPT, row) == ("none", "ai")


def test_score_is_never_written_to_the_database(campaign, answer_key, tmp_path):
    db, _ = campaign
    run_challenger(db_path=db, rules_only=True, progress=quiet)
    evaluate(db_path=db, key_path=answer_key, out_path=tmp_path / "card.csv")
    con = duckdb.connect(str(db), read_only=True)
    tables = {t for (t,) in con.execute("SELECT table_name FROM information_schema.tables").fetchall()}
    columns = {c for (c,) in con.execute("SELECT column_name FROM information_schema.columns").fetchall()}
    con.close()
    assert not {t for t in tables if "score" in t or "key" in t}
    assert not {"scenario", "scenario_id", "should_be_challenged"} & columns
