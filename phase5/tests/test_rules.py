"""Rule checks on hand-made lines: each budget game should raise its own flag."""
from helixa_challenger.rules import check_line, is_documented, salami_flags, score

FLAT = [1000.0] * 12


def line(v1, drv=FLAT, kind="n1", comment=None, account="625100"):
    return {"account": account, "line_kind": kind, "months_v1": v1, "months_drv": drv, "comment": comment}


def rules_of(flags):
    return {f["rule"] for f in flags}


def test_unchanged_line_has_no_flag():
    assert check_line(line(FLAT)) == []


def test_padding_without_comment():
    r = rules_of(check_line(line([1150.0] * 12)))
    assert r == {"BIG_INCREASE", "NO_COMMENT"}


def test_vague_comment_and_very_big_increase_is_high():
    flags = check_line(line([1350.0] * 12, comment="more customer visits"))
    assert rules_of(flags) == {"BIG_INCREASE", "VAGUE_COMMENT"}
    assert [f["level"] for f in flags if f["rule"] == "BIG_INCREASE"] == ["high"]


def test_inflation_above_parameter():
    drv = [10000.0] * 12
    r = rules_of(check_line(line([10800.0] * 12, drv=drv, comment="inflation"), inflation=0.025))
    assert "ABOVE_INFLATION" in r
    # +3% "inflation" with a 2.5% parameter is within the 1 point margin
    assert "ABOVE_INFLATION" not in rules_of(check_line(line([10300.0] * 12, drv=drv, comment="inflation")))


def test_one_off_put_back():
    v1 = FLAT[:9] + [9000.0] + FLAT[10:]
    flags = check_line(line(v1, comment="same as 2026"), one_offs=[(10, 9000.0)])
    assert "ONE_OFF_BACK" in rules_of(flags)


def test_rounded_up():
    drv = [1234.5] * 12
    r = rules_of(check_line(line([2000.0] * 12, drv=drv)))
    assert "ROUNDED_UP" in r


def test_december_spike():
    v1 = FLAT[:11] + [4600.0]
    assert "DECEMBER_SPIKE" in rules_of(check_line(line(v1, comment="IT renewal")))


def test_new_line_without_comment_and_contingency():
    assert rules_of(check_line(line([3000.0] * 12, drv=[0.0] * 12, kind="new"))) == {"NEW_LINE_NO_COMMENT"}
    r = rules_of(check_line(line([4500.0] * 12, drv=[0.0] * 12, kind="new", comment="contingency")))
    assert r == {"CONTINGENCY_WORD"}


def test_duplicate_line():
    flags = check_line(line(FLAT, drv=[0.0] * 12, kind="new", comment="small tools"),
                       other_lines=[("606300 Small equipment (driver proposal)", FLAT)])
    assert "DUPLICATE_LINE" in rules_of(flags)


def test_documented_new_line_is_not_suspicious():
    months = [0.0] * 12
    months[2] = 12000.0
    text = "Replacement of 2 fume extraction hoods (HSE audit finding 2026-11), quote EXT-2027-07 attached"
    assert is_documented(text)
    flags = check_line(line(months, drv=[0.0] * 12, kind="new", comment=text))
    assert rules_of(flags) == {"DOCUMENTED"} and score(flags) < 2


def test_documented_decrease_is_not_suspicious():
    text = "Statutory audit fee renegotiated: new engagement letter signed 2026-11-28, -10% from 2027"
    flags = check_line(line([900.0] * 12, comment=text))
    assert rules_of(flags) == {"DOCUMENTED"}


def test_vague_words_are_not_documented():
    for text in ("inflation", "IT renewal", "more customer visits", "same as 2026", "audit"):
        assert not is_documented(text)


def test_salami_needs_three_small_uncommented_raises():
    lines = {"613200": (0.04, None), "622600": (0.04, ""), "625100": (0.04, None), "626000": (0.30, "IT renewal")}
    assert set(salami_flags(lines)) == {"613200", "622600", "625100"}
    assert salami_flags({"613200": (0.04, None), "622600": (0.04, None)}) == {}
    assert salami_flags({"a": (0.04, None), "b": (0.04, None), "c": (0.04, "quote Q-1 signed 2026, 3 units")}) == {}
