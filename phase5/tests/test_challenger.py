"""The AI challenger with a fake Ollama: prompts, JSON answers, cache, fallback to the rules."""
import duckdb
import pytest

from helixa_challenger import challenger
from helixa_challenger.challenger import ANSWER_SCHEMA, SYSTEM_PROMPT, clean_answer, run_challenger
from helixa_challenger.evidence import build_evidence

CHALLENGE = {"verdict": "challenge", "bias_type": "padding", "severity": "medium",
             "reason": "+15% with no comment.", "question_to_manager": "What is behind the +15%?",
             "accepted_amount": 1000.0}
ACCEPT = {"verdict": "accept", "bias_type": "none", "severity": "low", "reason": "Quote attached.",
          "question_to_manager": "", "accepted_amount": 0.0}


@pytest.fixture
def evidence_db(v1_db, tmp_path, monkeypatch):
    monkeypatch.setattr(challenger, "CACHE_DIR", tmp_path / "llm_cache")   # never the real cache
    evidence, _ = build_evidence(db_path=v1_db)
    return v1_db, evidence


def quiet(*_):
    pass


def test_rules_only_follows_the_rule_score(evidence_db):
    db, evidence = evidence_db
    f = run_challenger(db_path=db, rules_only=True, progress=quiet)
    assert len(f) == len(evidence) and set(f.source) == {"rules"}
    challenged = set(f[f.verdict == "challenge"].line_id)
    assert challenged == set(evidence[evidence.suspicious_by_rules].line_id)
    one_off = f.set_index("line_id").loc["420100-615200-n1"]
    assert one_off.bias_type == "one_off_repeated" and one_off.accepted_amount == one_off.total_drv
    con = duckdb.connect(str(db), read_only=True)
    assert con.execute("SELECT COUNT(*) FROM budget.challenge_findings").fetchone()[0] == len(f)
    con.close()


def test_ai_answers_are_stored_and_cached(evidence_db, fake_client):
    db, evidence = evidence_db
    n = len(evidence)
    client, fake = fake_client([CHALLENGE] * n)
    f = run_challenger(db_path=db, client=client, progress=quiet)
    assert set(f.source) == {"ai"} and (f.verdict == "challenge").all()
    chats = [p for m, path, p in fake.requests if path == "/api/chat"]
    assert len(chats) == n
    assert chats[0]["format"] == ANSWER_SCHEMA and chats[0]["messages"][0]["content"] == SYSTEM_PROMPT
    assert "Rule checks" in chats[0]["messages"][1]["content"]
    # second run: everything comes from llm_cache, no new question to the model
    client2, fake2 = fake_client([])
    f2 = run_challenger(db_path=db, client=client2, progress=quiet)
    assert f2.cached.all() and not [r for r in fake2.requests if r[1] == "/api/chat"]
    assert list(f2.verdict) == list(f.verdict)


def test_ollama_down_falls_back_to_rules(evidence_db, fake_client):
    db, _ = evidence_db
    client, _ = fake_client(down=True)
    messages = []
    f = run_challenger(db_path=db, client=client, progress=messages.append)
    assert set(f.source) == {"rules"} and "Ollama not available" in messages[0]


def test_invalid_answer_for_one_line_uses_the_rules(evidence_db, fake_client):
    db, evidence = evidence_db
    first = evidence.sort_values("line_id").line_id.iloc[0]
    client, _ = fake_client(["no json", "still no json"])
    f = run_challenger(db_path=db, client=client, only=[first], progress=quiet)
    assert f.source.iloc[0] == "rules (AI answer invalid)"


def test_clean_answer_fixes_inconsistent_answers():
    row = {"total_v1": 20000.0, "total_drv": 15000.0}
    a = clean_answer(dict(ACCEPT, bias_type="padding", question_to_manager="?"), row)
    assert a["bias_type"] == "none" and a["question_to_manager"] == "" and a["accepted_amount"] == 20000.0
    b = clean_answer(dict(CHALLENGE, accepted_amount=99999999.0), row)
    assert b["accepted_amount"] == 15000.0
    c = clean_answer(dict(CHALLENGE, bias_type="none"), row)
    assert c["bias_type"] == "other"


def test_prompt_never_contains_the_answers(evidence_db):
    _, evidence = evidence_db
    for row in evidence.to_dict("records"):
        text = challenger.user_prompt(row) + SYSTEM_PROMPT
        assert "should_be_challenged" not in text and "scenario" not in text.lower()


def test_prompt_maps_every_rule_to_a_bias_type():
    from helixa_challenger.challenger import BIAS_TYPES, RULE_TO_BIAS
    for rule, bias in RULE_TO_BIAS:
        assert f"{rule} -> {bias}" in SYSTEM_PROMPT and bias in BIAS_TYPES
    assert "ON TOP of inflation" in SYSTEM_PROMPT and "salami" in SYSTEM_PROMPT
