"""Step 2b: rule checks. Simple, explainable tests a controller runs before any AI.

Each rule looks at ONE budget line that the manager changed and says "this looks
like a budget game" (a flag), or "this looks well documented" (a mitigating sign).
The rules never see the simulator's answers: they only look at amounts and comments.

    rule                    level      what it catches
    NEW_LINE_NO_COMMENT     high       a new line with money but no explanation
    CONTINGENCY_WORD        high       "contingency", "buffer", "reserve"... = a cushion
    DUPLICATE_LINE          high       a new line with the same amounts as another line
    ONE_OFF_BACK            high       a 2026 one-off (removed by the driver budget) put back
    ABOVE_INFLATION         high       "inflation" as reason, but far above the 2.5% parameter
    DECEMBER_SPIKE          high       a big part of the year added in December ("use it or lose it")
    BIG_INCREASE            medium     more than +10% vs the driver proposal (high above +25%)
    NO_COMMENT              medium     more than +5% and no comment at all
    VAGUE_COMMENT           medium     an increase with a comment that has no fact (no number, no reference)
    ROUNDED_UP              medium     every month rounded up to whole thousands
    SALAMI                  medium     3 or more lines each raised a little (2-6%), no comment
    DOCUMENTED              mitigating the comment gives a quote, a contract, a date or a reference

score = high 3, medium 2, low 1, mitigating -2. A line with score >= 2 is "suspicious".
The AI (step 3) gets these flags as hints; it makes the final call.

Everything here is pure Python on small dicts, so it is easy to test.
"""
import re

WEIGHTS = {"high": 3, "medium": 2, "low": 1, "mitigating": -2}
SUSPICIOUS_SCORE = 2

MIN_CHANGE_LOCAL = 1000          # below this yearly change, a line is not worth a question
NO_COMMENT_PCT = 0.05
BIG_INCREASE_PCT = 0.10
VERY_BIG_INCREASE_PCT = 0.25
INFLATION_MARGIN = 0.01          # "inflation" is accepted up to parameter + 1 point
DECEMBER_SHARE = 0.15            # December gets more than 15% of the yearly amount extra
SALAMI_RANGE = (0.02, 0.06)
SALAMI_MIN_LINES = 3
DUPLICATE_TOLERANCE = 0.01

CUSHION_WORDS = re.compile(
    r"contingen|buffer|reserve|réserve|provision|safety|cushion|unforeseen|just in case|"
    r"al[ée]as|impr[ée]vu|marge de s[ée]curit", re.IGNORECASE)
INFLATION_WORDS = re.compile(r"inflation|indexation|price increase|hausse des prix|indice", re.IGNORECASE)
REFERENCE_WORDS = re.compile(
    r"quote|devis|contract|contrat|engagement letter|signed|sign[ée]|invoice|facture|\bPO\b|"
    r"purchase order|audit|tender|offer|\bref\b|reference|r[ée]f[ée]rence", re.IGNORECASE)
HAS_NUMBER = re.compile(r"\d")


def is_documented(comment):
    """A comment that a controller can check: enough words, a number and a reference word."""
    if not comment:
        return False
    words = len(comment.split())
    return words >= 6 and bool(HAS_NUMBER.search(comment)) and bool(REFERENCE_WORDS.search(comment))


def _flag(rule, level, detail):
    return {"rule": rule, "level": level, "detail": detail}


def _fmt(x):
    return f"{x:,.0f}"


def check_line(line, inflation=0.025, one_offs=(), other_lines=()):
    """Rule checks for one changed line.

    line        dict: account, line_kind ('n1' existing line / 'new'), comment,
                months_v1 (12 amounts), months_drv (12 amounts, zeros for a new line)
    inflation   the fixed cost inflation parameter (drivers.parameters)
    one_offs    [(period, amount_2026), ...] one-offs the driver budget removed for this line
    other_lines [(label, months), ...] the other lines of the same cost center (for duplicates)
    Returns a list of flags (dicts: rule, level, detail).
    """
    v1, drv = list(line["months_v1"]), list(line["months_drv"])
    total_v1, total_drv = sum(v1), sum(drv)
    change = total_v1 - total_drv
    pct = change / total_drv if total_drv else None
    comment = (line.get("comment") or "").strip()
    new = line["line_kind"] == "new"
    documented = is_documented(comment)
    flags = []

    if documented:
        flags.append(_flag("DOCUMENTED", "mitigating", f"comment gives facts: '{comment[:80]}'"))
    if comment and CUSHION_WORDS.search(comment):
        flags.append(_flag("CONTINGENCY_WORD", "high", f"comment '{comment}' describes a cushion, not a need"))

    if new:
        if total_v1 and not comment:
            flags.append(_flag("NEW_LINE_NO_COMMENT", "high",
                               f"new line of {_fmt(total_v1)} a year with no explanation"))
        for label, months in other_lines:
            if total_v1 and all(abs(a - b) <= DUPLICATE_TOLERANCE * max(abs(b), 1) for a, b in zip(v1, months)):
                flags.append(_flag("DUPLICATE_LINE", "high",
                                   f"same 12 amounts as the line {label} ({_fmt(total_v1)} a year): counted twice?"))
                break
    elif change >= MIN_CHANGE_LOCAL and pct is not None:
        if pct > BIG_INCREASE_PCT:
            level = "high" if pct > VERY_BIG_INCREASE_PCT else "medium"
            flags.append(_flag("BIG_INCREASE", level,
                               f"+{pct:.1%} vs driver proposal ({_fmt(total_drv)} -> {_fmt(total_v1)})"))
        if pct > NO_COMMENT_PCT and not comment:
            flags.append(_flag("NO_COMMENT", "medium", f"+{pct:.1%} with no comment"))
        if comment and INFLATION_WORDS.search(comment) and pct > inflation + INFLATION_MARGIN:
            flags.append(_flag("ABOVE_INFLATION", "high",
                               f"'{comment}' but +{pct:.1%} vs a {inflation:.1%} inflation parameter "
                               "already in the driver proposal"))
        nonzero = [m for m in v1 if m]
        if (nonzero and all(abs(m) % 1000 < 0.01 for m in nonzero)
                and not all(abs(m) % 1000 < 0.01 for m in drv if m)
                and all(a >= b - 0.01 for a, b in zip(v1, drv))):
            flags.append(_flag("ROUNDED_UP", "medium",
                               f"every month rounded up to whole thousands (+{_fmt(change)} a year)"))
        for period, amount_2026 in one_offs:
            m = int(period) - 1
            if amount_2026 and v1[m] >= 2 * drv[m] and v1[m] >= 0.5 * amount_2026:
                flags.append(_flag("ONE_OFF_BACK", "high",
                                   f"month {period}: {_fmt(v1[m])} vs {_fmt(drv[m])} proposed; the 2026 one-off "
                                   f"of {_fmt(amount_2026)} in that month was removed on purpose"))
        dec_extra = v1[11] - drv[11]
        avg_jan_nov = sum(v1[:11]) / 11
        if total_drv and dec_extra > DECEMBER_SHARE * total_drv and v1[11] > 1.5 * avg_jan_nov:
            flags.append(_flag("DECEMBER_SPIKE", "high",
                               f"December {_fmt(v1[11])} vs {_fmt(avg_jan_nov)} average Jan-Nov "
                               f"(+{_fmt(dec_extra)}, {dec_extra / total_drv:.0%} of the year)"))

    increased = (new and total_v1 > 0) or (change >= MIN_CHANGE_LOCAL)
    if increased and comment and not documented and not CUSHION_WORDS.search(comment):
        flags.append(_flag("VAGUE_COMMENT", "medium",
                           f"'{comment}' has no number, quote or reference to check"))
    return flags


def salami_flags(lines):
    """Lines of ONE cost center: {key: (pct_change, comment)}. Returns {key: flag} for the salami pattern."""
    small = [k for k, (pct, comment) in lines.items()
             if pct is not None and SALAMI_RANGE[0] <= pct <= SALAMI_RANGE[1] and not (comment or "").strip()]
    if len(small) < SALAMI_MIN_LINES:
        return {}
    return {k: _flag("SALAMI", "medium",
                     f"one of {len(small)} lines raised by {lines[k][0]:+.1%} each, no comment "
                     "(small enough not to be noticed one by one)")
            for k in small}


def score(flags):
    return sum(WEIGHTS[f["level"]] for f in flags)
