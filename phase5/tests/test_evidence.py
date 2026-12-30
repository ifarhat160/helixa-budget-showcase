"""The evidence pack on a full simulated budget campaign (Phases 2-4 rebuilt in a temp folder)."""
import duckdb

from helixa_challenger.evidence import build_evidence


def test_pack_has_only_changed_lines(v1_db):
    evidence, flags = build_evidence(db_path=v1_db)
    con = duckdb.connect(str(v1_db), read_only=True)
    try:
        assert con.execute("SELECT COUNT(*) FROM budget.challenge_evidence").fetchone()[0] == len(evidence)
        assert con.execute("SELECT COUNT(*) FROM budget.challenge_rule_flags").fetchone()[0] == len(flags)
    finally:
        con.close()
    # untouched templates (410200, 410400, 510200, 510300, 530100), the rejected file (490300)
    # and the late manager (420200) have no changed line
    assert not set(evidence.cost_center) & {"410200", "410400", "510200", "510300", "530100", "490300", "420200"}
    assert evidence.line_id.is_unique
    assert (evidence.line_kind.isin(["n1", "new"])).all()


def test_rules_flag_the_budget_games_and_spare_the_honest_lines(v1_db):
    evidence, _ = build_evidence(db_path=v1_db)
    rules = dict(zip(evidence.line_id, evidence.rules))
    suspicious = set(evidence[evidence.suspicious_by_rules].line_id)
    assert "ONE_OFF_BACK" in rules["420100-615200-n1"]
    assert "DUPLICATE_LINE" in rules["430100-606300-new"]
    assert "ABOVE_INFLATION" in rules["490100-613200-n1"]
    assert "CONTINGENCY_WORD" in rules["510100-615200-new"]
    assert "ROUNDED_UP" in rules["520100-615200-n1"]
    assert "DECEMBER_SPIKE" in rules["590100-626000-n1"]
    assert "SALAMI" in rules["590100-613200-n1"]
    assert {"410100-622600-new", "420300-625100-n1", "490400-626000-n1"} <= suspicious
    assert not {"410300-606300-new", "490200-622600-n1", "520200-611000-new"} & suspicious


def test_evidence_text_gives_the_facts(v1_db):
    evidence, _ = build_evidence(db_path=v1_db)
    text = evidence.set_index("line_id").evidence_text["420300-625100-n1"]
    for words in ("Travel", "+35.0%", "more customer visits", "2.5%", "Actuals", "Rule checks"):
        assert words in text
    us = evidence[evidence.company_code == "US01"].iloc[0]
    assert us.currency == "USD" and abs(us.change_eur - us.change / 1.15) < 1


def test_pack_never_contains_the_answers(v1_db):
    evidence, _ = build_evidence(db_path=v1_db)
    banned = {"category", "scenario", "scenario_id", "should_be_challenged", "description"}
    assert not banned & set(evidence.columns)
    assert not evidence.evidence_text.str.contains("bias|scenario|should_be_challenged|answer", case=False).any()


def test_driver_text_describes_the_year_not_one_month(v1_db):
    from helixa_challenger.evidence import yearly_driver_text
    assert yearly_driver_text("2026 normalised 19,429 x 1.025", 252326.0) == \
        "2026 actual normalised, 246,172 for the year, x 1.025 (fixed cost inflation)"
    evidence, _ = build_evidence(db_path=v1_db)
    text = evidence.set_index("line_id").evidence_text["420100-615200-n1"]
    assert "for the year, x 1.025" in text and "19,429" not in text


def test_each_line_sees_the_other_changes_of_its_cost_center(v1_db):
    evidence, _ = build_evidence(db_path=v1_db)
    text = evidence.set_index("line_id").evidence_text["590100-613200-n1"]
    assert "Other lines changed by the same manager" in text
    assert "622600 Fees and consulting +4.0% (no comment)" in text and "625100 Travel +4.0%" in text
    alone = evidence.set_index("line_id").evidence_text["420300-625100-n1"]
    assert "No other line changed in this cost center" in alone
