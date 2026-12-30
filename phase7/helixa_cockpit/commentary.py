"""Step 6: the monthly management comment, written by the local AI and checked figure by figure.

    python -m helixa_cockpit.commentary                 Ollama writes it (qwen3:4b, from phase5/ollama_settings.json)
    python -m helixa_cockpit.commentary --rules-only    no AI: the comment comes from a fixed template
    python -m helixa_cockpit.commentary --refresh       ignore llm_cache/ and ask the model again
    python -m helixa_cockpit.commentary --show-facts    print the facts the model receives, then stop

How it works
  1. facts      Python reads the Phase 6 tables (result vs budget for the month and the year to date,
                the bridge, the top causes, the 6+6 landing) and writes them as short sentences in k EUR.
                Python does ALL the arithmetic. The model never computes anything.
  2. AI         Ollama gets those facts and must answer in a fixed JSON shape: headline, result,
                drivers, outlook, actions (same client as the Phase 5 challenger: local, temperature 0).
  3. checks     every number in the AI text must be one of the numbers in the facts (rounding allowed:
                483k for 483.3k is fine, 500k is not), and the wording is checked too:
                - a figure of a product / cost center must be written with its code (no "FR01 price 748.72"
                  when 748.72 is the HX-1002 price),
                - the drivers must name the year-to-date causes (HX-1101, 420100, HX-1002 in June 2027),
                - actions are for H2: no Q1, Q2, H1 or January-May,
                - no reversed direction ("headcount below budget" when the facts say MORE FTE).
                One retry that names the problems, then the rules template takes over.
                A comment that fails a check is never published.
  4. outputs    reports/commentary_<yyyy>_<mm>.md and .json, powerbi_data/fact_commentary.parquet
                (for a text page in Power BI) and a "Commentary" sheet in the budget book (step 5).

Reads ../phase2/helixa.duckdb (read-only).
"""
import argparse
import hashlib
import json
import re
import sys
from datetime import datetime
from pathlib import Path

import duckdb
import pandas as pd

from helixa_cockpit.export_parquet import BUDGET_VERSION, FISCAL_YEAR, FORECAST_VERSION
from helixa_cockpit.paths import DEFAULT_DB_PATH, PHASE7_DIR, POWERBI_DATA_DIR, REPORTS_DIR
from helixa_challenger.ollama_client import OllamaBadAnswer, OllamaClient, OllamaError, load_settings
from helixa_variance.bridge import STEP_OF, STEPS

CACHE_DIR = PHASE7_DIR / "llm_cache"
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
          "October", "November", "December"]
COMPANIES = {"FR01": "Helixa France (FR01)", "US01": "Helixa USA (US01)"}
SECTIONS = [("headline", "Headline"), ("result", "Result"), ("drivers", "What drove it"),
            ("outlook", "Outlook"), ("actions", "Actions")]
MATERIAL = 5_000          # bridge steps and H2 effects smaller than 5k EUR are left out of the facts
TOP_CAUSES = 5

ANSWER_SCHEMA = {
    "type": "object",
    "properties": {
        "headline": {"type": "string"},
        "result": {"type": "string"},
        "drivers": {"type": "array", "items": {"type": "string"}},
        "outlook": {"type": "string"},
        "actions": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["headline", "result", "drivers", "outlook", "actions"],
}

SYSTEM_PROMPT = """You are the management controller of Helixa Aerospace, a machining plant group with two companies.
You write the monthly management comment for the CFO, in English, from the facts you are given.

Rules:
- Use ONLY the figures that appear in the facts. Never compute a new figure: no sums, no differences,
  no percentages of your own. If a figure you would like is not in the facts, write the sentence without it.
- Write amounts like the facts do, in k EUR (for example 483.3k EUR or 483k EUR).
- A negative amount is unfavourable for the result, a positive one is favourable. This is about the RESULT,
  not about the quantity: MORE people (FTE) than budgeted is unfavourable, FEWER units sold is unfavourable.
  Copy the direction words of the facts (MORE, FEWER, ABOVE, BELOW, SLOWER) and never reverse them.
- A price, a quantity or an amount that belongs to a product, a material or a cost center (codes like HX-1002,
  RM-AL7050-PL, 410100) must be written with that code in the same sentence, never as a figure of the whole company.
- January to June are closed. The outlook and the actions are about H2 (July to December):
  never ask to change Q1, Q2 or H1, and never set a target that is not in the facts.
- Be short and factual, no greetings, no bullet symbols inside the texts.

Answer in JSON:
- headline: one sentence, the message of the month.
- result: 2 or 3 sentences: the month and the year to date vs budget, group and per company.
- drivers: 3 or 4 short sentences on the YEAR-TO-DATE causes (the facts "Cause 1" to "Cause 5"), biggest first,
  each with its product or cost center code and its amount. Leave out FX and the volume effect on costs.
- outlook: 2 sentences: the 6+6 landing vs the budget, then the biggest H2 effects with their product or cost center.
- actions: 2 or 3 short actions for management for H2, each linked to a driver and naming its product or cost center."""


# ------------------------------------------------------------------ 1. facts
def k(value, sign=False):
    """12345.6 -> '12.3k EUR' (sign=True -> '+12.3k EUR' / '-12.3k EUR')."""
    return f"{value / 1000:{'+' if sign else ''},.1f}k EUR"


def fav(value):
    return "favourable" if value >= 0 else "unfavourable"


# reforecast driver -> (words when the latest value is above the budget value, words when below)
DIRECTION = {
    "selling price": ("selling price ABOVE budget", "selling price BELOW budget"),
    "volume": ("MORE units sold than budgeted", "FEWER units sold than budgeted"),
    "scrap": ("MORE scrap than budgeted", "LESS scrap than budgeted"),
    "efficiency": ("machines SLOWER than standard (more hours per part)", "machines FASTER than standard"),
    "material price": ("material bought ABOVE the budget price", "material bought BELOW the budget price"),
    "headcount": ("MORE people (FTE) than budgeted", "FEWER people (FTE) than budgeted"),
    "labour rate": ("cost per FTE ABOVE budget", "cost per FTE BELOW budget"),
    "EUR/USD": ("weaker US dollar (more USD for one EUR)", "stronger US dollar (fewer USD for one EUR)"),
    "one-off": ("one-off cost above budget", "one-off below budget"),
}


def pct(part, whole):
    return f"{part / abs(whole) * 100:+.1f}%" if whole else "n/a"


def load_facts(db_path=DEFAULT_DB_PATH):
    """The figures of the comment, computed by Python from the Phase 6 tables. Returns a dict."""
    db_path = Path(db_path)
    if not db_path.exists():
        raise FileNotFoundError(f"Database not found: {db_path}. Run Phases 2 to 6 first.")
    with duckdb.connect(str(db_path), read_only=True) as con:
        as_of = con.execute(f"SELECT MAX(period_key) FROM reporting.fact_actuals "
                            f"WHERE fiscal_year = {FISCAL_YEAR}").fetchone()[0]
        if as_of is None:
            raise RuntimeError("No 2027 actuals in the database. Run Phase 6 first.")
        month = int(as_of) % 100
        recon = con.execute("SELECT company_code, period, budget_result_eur AS budget, "
                            "actual_result_eur AS actual FROM variance.reconciliation").df()
        revenue = con.execute(f"""
            WITH a AS (SELECT company_code, -SUM(amount_eur) AS actual FROM reporting.fact_actuals f
                       JOIN reporting.dim_account d USING (account)
                       WHERE fiscal_year = {FISCAL_YEAR} AND period <= {month} AND dq_status = 'ok'
                         AND d.reporting_line = 'Revenue' GROUP BY 1),
                 b AS (SELECT company_code, -SUM(amount_eur) AS budget FROM reporting.fact_budget f
                       JOIN reporting.dim_account d USING (account)
                       WHERE version = '{BUDGET_VERSION}' AND fiscal_year = {FISCAL_YEAR} AND period <= {month}
                         AND d.reporting_line = 'Revenue' GROUP BY 1)
            SELECT company_code, a.actual, b.budget FROM a JOIN b USING (company_code)""").df()
        month_detail = con.execute(f"""SELECT company_code, variance_type, SUM(amount_eur) AS amount
            FROM variance.variance_detail WHERE fiscal_year = {FISCAL_YEAR} AND period = {month}
            GROUP BY 1, 2""").df()
        bridge = con.execute("SELECT company_code, step_order, step, amount_eur FROM variance.bridge "
                             "WHERE company_code <> 'GROUP' ORDER BY company_code, step_order").df()
        causes = con.execute("SELECT company_code, cause, cost_center, object, amount_eur, explanation FROM variance.top_causes "
                             "ORDER BY ABS(amount_eur) DESC").df()
        landing = con.execute("SELECT * FROM variance.reforecast_summary "
                              "ORDER BY company_code <> 'GROUP', company_code").df()
        effects = con.execute("SELECT company_code, driver, SUM(effect_eur) AS effect FROM variance.reforecast_effects "
                              "GROUP BY 1, 2 ORDER BY effect").df()
        assumptions = con.execute("SELECT company_code, driver, scope, budget_value, latest_value, basis "
                                  "FROM variance.reforecast_assumptions").df()

    def totals(frame):
        return {"budget": float(frame.budget.sum()), "actual": float(frame.actual.sum())}

    result = {}
    for company in ["GROUP", *COMPANIES]:
        part = recon if company == "GROUP" else recon[recon.company_code == company]
        rev = revenue if company == "GROUP" else revenue[revenue.company_code == company]
        result[company] = {"month": totals(part[part.period == month]), "ytd": totals(part[part.period <= month]),
                           "revenue": {"actual": float(rev.actual.sum()), "budget": float(rev.budget.sum())}}

    month_detail["step"] = month_detail.variance_type.map(STEP_OF)
    month_steps = month_detail.groupby("step").amount.sum()
    steps = bridge[~bridge.step.isin(["Budget result", "Actual result"])]
    ytd_steps = steps.groupby(["step_order", "step"], as_index=False).amount_eur.sum()
    return {
        "as_of": int(as_of), "month": month, "month_name": MONTHS[month - 1], "year": FISCAL_YEAR,
        "result": result,
        "month_steps": [(s, float(month_steps.get(s, 0.0))) for s, _ in STEPS],
        "ytd_steps": [(r.step, float(r.amount_eur)) for r in ytd_steps.itertuples()],
        "company_steps": {c: [(r.step, float(r.amount_eur)) for r in steps[steps.company_code == c].itertuples()]
                          for c in COMPANIES},
        "causes": causes.head(TOP_CAUSES).to_dict("records"),
        "landing": landing.to_dict("records"),
        "effects": effects.to_dict("records"),
        "assumptions": assumptions.to_dict("records"),
    }


def direction(a):
    up, down = DIRECTION.get(a["driver"], ("above budget", "below budget"))
    return up if a["latest_value"] >= a["budget_value"] else down


def effect_scope(f, e):
    return ", ".join(a["scope"] for a in f["assumptions"]
                     if a["company_code"] == e["company_code"] and a["driver"] == e["driver"]) or e["company_code"]


def facts_text(f):
    """The facts as numbered sentences: exactly what the model receives (and the only figures it may use)."""
    m, y = f["month_name"], f["year"]
    lines = [f"Month: {m} {y} (actuals January to {m}). Budget = {BUDGET_VERSION}. Reforecast = {FORECAST_VERSION} "
             f"(6 months actual + 6 months forecast). Amounts in k EUR, result = revenue - costs."]
    for company, r in f["result"].items():
        name = "Group" if company == "GROUP" else COMPANIES[company]
        mo, ytd, rev = r["month"], r["ytd"], r["revenue"]
        lines.append(f"{name}, {m} result: actual {k(mo['actual'])} vs budget {k(mo['budget'])}, "
                     f"variance {k(mo['actual'] - mo['budget'], True)}.")
        lines.append(f"{name}, year to date result: actual {k(ytd['actual'])} vs budget {k(ytd['budget'])}, "
                     f"variance {k(ytd['actual'] - ytd['budget'], True)} ({pct(ytd['actual'] - ytd['budget'], ytd['budget'])}).")
        lines.append(f"{name}, year to date revenue: actual {k(rev['actual'])} vs budget {k(rev['budget'])}, "
                     f"variance {k(rev['actual'] - rev['budget'], True)} ({pct(rev['actual'] - rev['budget'], rev['budget'])}).")
    big = [(s, a) for s, a in f["month_steps"] if abs(a) >= MATERIAL]
    lines.append(f"Group variance of {m} by driver: " + "; ".join(f"{s} {k(a, True)}" for s, a in big) + ".")
    big = [(s, a) for s, a in f["ytd_steps"] if abs(a) >= MATERIAL]
    lines.append("Group variance year to date by driver: " + "; ".join(f"{s} {k(a, True)}" for s, a in big) + ".")
    lines.append("Note: 'Volume effect on costs' is positive only because fewer parts were made (less material and "
                 "machine time bought). It is the cost side of the lower volumes, not a saving.")
    for company, steps in f["company_steps"].items():
        big = [(s, a) for s, a in steps if abs(a) >= MATERIAL]
        lines.append(f"{COMPANIES[company]} variance year to date by driver: "
                     + "; ".join(f"{s} {k(a, True)}" for s, a in big) + ".")
    for i, c in enumerate(f["causes"], start=1):
        note = ""
        if c["cause"] == "fx":
            net = sum(a for s, a in f["company_steps"].get(c["company_code"], []) if s == "FX")
            note = (f" On the result FX nets to only {k(net, True)} for {c['company_code']}, because its costs "
                    "are converted at the same rates.")
        elif c["cause"] == "cost_volume":
            note = " This is the cost side of the lower volumes, not a saving."
        lines.append(f"Cause {i} year to date ({c['company_code']}, {c['cause']}): {k(c['amount_eur'], True)} "
                     f"({fav(c['amount_eur'])}). {c['explanation']}.{note}")
    for r in f["landing"]:
        name = "Group" if r["company_code"] == "GROUP" else COMPANIES[r["company_code"]]
        lines.append(f"{name}, full year {y}: landing {k(r['landing_result'])} vs budget {k(r['budget_result'])}, "
                     f"gap {k(r['gap'], True)}; actual H1 {k(r['actual_h1'])}, forecast H2 {k(r['forecast_h2'])}.")
    for e in f["effects"]:
        if abs(e["effect"]) < MATERIAL:
            continue
        found = [a for a in f["assumptions"]
                 if a["company_code"] == e["company_code"] and a["driver"] == e["driver"]]
        scope = effect_scope(f, e)
        words = "; ".join(f"{direction(a)}: {a['basis']}" for a in found)
        lines.append(f"H2 forecast, {e['company_code']} {e['driver']} of {scope}: "
                     + (f"{words}. " if words else "")
                     + f"Effect on the H2 result vs budget: {k(e['effect'], True)} ({fav(e['effect'])}).")
    return "\n".join(f"F{i}. {line}" for i, line in enumerate(lines, start=1))


# ------------------------------------------------------------------ 3. figure check
NUMBER = re.compile(r"(?<![A-Za-z0-9.,])[-+\u2212]?(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?\s*(%|k\b|m\b|million\b|thousand\b)?",
                    re.IGNORECASE)
FREE_NUMBERS = set(range(0, 13)) | {2025, 2026, 2027, 2028}     # month numbers, small counts, years


def numbers_in(text):
    """Every number written in a text: [(as written, value, decimals, unit)]."""
    found = []
    for m in NUMBER.finditer(text):
        value = float(m.group(1).replace(",", "") + (m.group(2) or ""))
        decimals = len(m.group(2)) - 1 if m.group(2) else 0
        found.append((m.group(0).strip(), value, decimals, (m.group(3) or "").lower()))
    return found


def allowed_numbers(facts):
    return {abs(value) for _, value, _, _ in numbers_in(facts)}


def matches(value, decimals, unit, allowed):
    """Is this written number one of the facts, once rounded the way it is written?"""
    candidates = [value]
    if unit in ("m", "million"):
        candidates = [value * 1000]                       # 1.2 million EUR -> 1,200k
        decimals -= 3
    elif not unit and value >= 10_000:
        candidates.append(value / 1000)                   # 483,269 EUR -> 483.3k
    tolerance = 0.5 * 10 ** -decimals + 1e-9
    for v in candidates:
        if not unit and v in FREE_NUMBERS and decimals == 0:
            return True
        if any(abs(v - a) <= tolerance for a in allowed):
            return True
    return False


def check_figures(answer, facts):
    """-> (number of figures checked, list of figures NOT found in the facts)."""
    allowed = allowed_numbers(facts)
    checked, wrong = 0, []
    for text in answer_texts(answer):
        for written, value, decimals, unit in numbers_in(text):
            checked += 1
            if not matches(value, decimals, unit, allowed):
                wrong.append(written)
    return checked, wrong


CODE = re.compile(r"\b(RM-[A-Z0-9]+(?:-[A-Z0-9]+)*|[A-Z]{2}-[0-9A-Z]{3,}|[45]\d{5})\b")
CLOSED = re.compile(r"\b(Q1|Q2|H1|January|February|March|April|May)\b", re.IGNORECASE)
LOWER = r"(below budget|under budget|lower than (?:the )?budget\w*|fewer|less than (?:the )?budget\w*|remains? below)"
HIGHER = r"(above budget|over budget|higher than (?:the )?budget\w*|more than (?:the )?budget\w*|remains? above)"
DRIVER_WORDS = {"headcount": r"headcount|\bFTE\b|staff", "selling price": r"selling price|sales price",
                "volume": r"volume|units sold", "material price": r"material price|purchase price",
                "labour rate": r"labou?r rate|cost per FTE|wage", "scrap": r"scrap"}


def sentences(text):
    return [t for t in re.split(r"(?<=[.;!?])\s+", text or "") if t.strip()]


def fact_lines(facts):
    """[(codes in the line, [(value, ...)])] for each fact line."""
    return [(set(CODE.findall(line)), {abs(v) for _, v, _, _ in numbers_in(line)}) for line in facts.splitlines()]


def required_codes(f):
    """The product / cost center of the 3 biggest year-to-date causes (FX and volume effect on costs left out)."""
    codes = []
    for c in f["causes"]:
        if c["cause"] in ("fx", "cost_volume"):
            continue
        code = next((str(v) for v in (c.get("object"), c.get("cost_center")) if isinstance(v, str) and v), None)
        if code and code not in codes:
            codes.append(code)
    return codes[:3]


def check_content(answer, f, facts):
    """Wording checks the figure check cannot see. Returns a list of problems (empty = fine)."""
    problems, lines = [], fact_lines(facts)
    for key, _ in SECTIONS:
        items = answer[key] if isinstance(answer[key], list) else [answer[key]]
        for text in items:
            for sentence in sentences(text):
                for written, value, decimals, unit in numbers_in(sentence):
                    if not unit and decimals == 0 and value in FREE_NUMBERS:
                        continue
                    homes = [codes for codes, values in lines if matches(value, decimals, unit, values)]
                    if homes and all(homes):
                        owners = set().union(*homes)
                        if not any(code in sentence for code in owners):
                            problems.append(f"'{written}' belongs to {' or '.join(sorted(owners))}: "
                                            "name it in the same sentence")
    codes = required_codes(f)
    named = [c for c in codes if c in " ".join(answer["drivers"])]
    if len(codes) >= 2 and len(named) < 2:
        problems.append(f"'drivers' must explain the year-to-date causes and name them: {', '.join(codes)}")
    for text in answer["actions"]:
        if CLOSED.search(text):
            problems.append(f"action '{text[:60]}' is about a closed period: actions are for H2 (July to December)")
    directions = {}
    for a in f["assumptions"]:
        if a["driver"] in DRIVER_WORDS and a["latest_value"] != a["budget_value"]:
            directions.setdefault(a["driver"], set()).add(a["latest_value"] > a["budget_value"])
    others = "|".join(DRIVER_WORDS.values())
    for text in answer_texts(answer):
        for driver, ups in directions.items():
            if len(ups) != 1:
                continue
            wrong = LOWER if ups == {True} else HIGHER
            pattern = rf"(?:{DRIVER_WORDS[driver]})((?:(?!{others}).){{0,50}}?){wrong}"
            if re.search(pattern, text, re.IGNORECASE):
                problems.append(f"{driver} is {'ABOVE' if ups == {True} else 'BELOW'} budget in the facts, "
                                f"the text says the opposite")
    return list(dict.fromkeys(problems))


def answer_texts(answer):
    for key, _ in SECTIONS:
        value = answer.get(key)
        yield from (value if isinstance(value, list) else [value or ""])


def clean_answer(answer):
    """Trim the lists to their maximum size and drop empty items."""
    a = {key: answer.get(key) for key, _ in SECTIONS}
    a["drivers"] = [t.strip() for t in a["drivers"] if t and t.strip()][:4]
    a["actions"] = [t.strip() for t in a["actions"] if t and t.strip()][:3]
    for key in ("headline", "result", "outlook"):
        a[key] = (a[key] or "").strip()
    return a


def shape_problems(answer):
    problems = [f"'{key}' is empty" for key in ("headline", "result", "outlook") if not answer[key]]
    if len(answer["drivers"]) < 2:
        problems.append("'drivers' needs at least 2 items")
    if not answer["actions"]:
        problems.append("'actions' needs at least 1 item")
    return problems


# ------------------------------------------------------------------ rules template (fallback)
ACTIONS = {
    "Sales volume & mix": "Review the order book and the H2 delivery plan of the products below budget with Sales.",
    "Sales price": "Check the price agreements and discounts with the key customers before the H2 deliveries.",
    "Material price": "Ask Purchasing for a renegotiation or a second supplier on the raw materials above budget.",
    "Material usage & scrap": "Launch a quality action on the product with the highest scrap rate.",
    "Machine efficiency": "Review the machine hours per part with the production manager of the work center.",
    "Headcount": "Validate the extra FTE against the activity level before the H2 hiring decisions.",
    "Labour rate": "Review the pay rise and the overtime against the budget assumptions with HR.",
    "Other spending": "Ask the cost center manager to explain the spending above budget and confirm if it is a one-off.",
    "FX": "Review the EUR/USD hedging of the US revenue with Treasury.",
    "Volume effect on costs": "Adapt the variable costs to the lower activity level.",
}


def rules_comment(f):
    """A plain comment from a fixed template, built from the same facts (used when the AI is off or wrong)."""
    g, m = f["result"]["GROUP"], f["month_name"]
    ytd_var = g["ytd"]["actual"] - g["ytd"]["budget"]
    month_var = g["month"]["actual"] - g["month"]["budget"]
    word = "below" if ytd_var < 0 else "above"
    group_landing = next((r for r in f["landing"] if r["company_code"] == "GROUP"), None)
    result = [f"In {m} the group result is {k(g['month']['actual'])} vs a budget of {k(g['month']['budget'])} "
              f"({k(month_var, True)}).",
              f"Year to date the result is {k(g['ytd']['actual'])} vs {k(g['ytd']['budget'])}, "
              f"{k(abs(ytd_var))} {word} budget."]
    result.append(" ".join(
        f"{COMPANIES[c]}: {k(f['result'][c]['ytd']['actual'])} vs {k(f['result'][c]['ytd']['budget'])}."
        for c in COMPANIES))
    drivers = [f"{c['explanation']}: {k(c['amount_eur'], True)} ({c['company_code']})." for c in f["causes"]
               if c["cause"] not in ("fx", "cost_volume")][:4]
    outlook = []
    if group_landing:
        outlook.append(f"The 6+6 reforecast lands the group at {k(group_landing['landing_result'])} for the year "
                       f"vs a budget of {k(group_landing['budget_result'])} ({k(group_landing['gap'], True)}).")
    worst = [e for e in f["effects"] if e["effect"] <= -MATERIAL][:3]
    if worst:
        outlook.append("The biggest H2 effects are " + ", ".join(
            f"{e['driver']} of {effect_scope(f, e)} ({e['company_code']}, {k(e['effect'], True)})" for e in worst) + ".")
    worst_steps = [s for s, a in sorted(f["ytd_steps"], key=lambda x: x[1]) if a < 0 and s in ACTIONS][:3]
    return {
        "headline": f"{m} {f['year']}: the group result is {k(abs(ytd_var))} {word} budget year to date"
                    + (f" and the year is expected to land at {k(group_landing['landing_result'])}." if group_landing
                       else "."),
        "result": " ".join(result),
        "drivers": drivers,
        "outlook": " ".join(outlook),
        "actions": [ACTIONS[s] for s in worst_steps] or ["Keep the monthly follow-up of the variances."],
    }


# ------------------------------------------------------------------ 2. AI
def cache_key(model, system, user, schema):
    raw = json.dumps([model, system, user, schema], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def user_prompt(facts):
    return (f"Facts:\n{facts}\n\nWrite the management comment of this month. "
            "Every figure you write must be one of the figures above.")


def ai_comment(facts, facts_dict, client, refresh=False, cache_dir=CACHE_DIR, progress=print):
    """Ask the model, check the figures, retry once. -> (answer or None, info dict)."""
    user = user_prompt(facts)
    # facts + rules are about 2,500 tokens: give the model room for its answer and one retry
    client.settings = dict(client.settings, num_ctx=max(client.settings.get("num_ctx") or 0, 8192))
    path = Path(cache_dir) / f"{cache_key(client.model, SYSTEM_PROMPT, user, ANSWER_SCHEMA)}.json"
    if path.exists() and not refresh:
        saved = json.loads(path.read_text(encoding="utf-8"))
        return saved["answer"], dict(saved["info"], cached=True)
    attempts, prompt = [], user
    for attempt in (1, 2):
        try:
            raw, info = client.chat_json(SYSTEM_PROMPT, prompt, ANSWER_SCHEMA)
        except OllamaBadAnswer as exc:
            attempts.append({"attempt": attempt, "problem": str(exc)[:300]})
            continue
        answer = clean_answer(raw)
        checked, wrong = check_figures(answer, facts)
        problems = shape_problems(answer) + check_content(answer, facts_dict, facts)
        progress(f"  attempt {attempt}: {info['seconds']} s, {checked} figures checked, "
                 f"{len(wrong)} not in the facts{': ' + ', '.join(wrong) if wrong else ''}, "
                 f"{len(problems)} wording problems")
        for problem in problems:
            progress(f"    - {problem}")
        if not wrong and not problems:
            info = dict(info, attempts=attempt, figures_checked=checked, cached=False)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"answer": answer, "info": info}, indent=2, ensure_ascii=False),
                            encoding="utf-8")
            return answer, info
        attempts.append({"attempt": attempt, "not_in_facts": wrong, "problems": problems})
        prompt = (user + "\n\nYour previous answer was rejected. "
                  + (f"These figures are not in the facts: {', '.join(wrong)}. Use only figures from the facts, "
                     "or leave the figure out. " if wrong else "")
                  + (" Fix these problems: " + "; ".join(problems) + "." if problems else ""))
    return None, {"model": client.model, "rejected": attempts}


# ------------------------------------------------------------------ 4. outputs
def source_line(source, model, checked):
    who = f"the local AI ({model})" if source == "ai" else "the rules template (AI not used)"
    return f"Written by {who}. {checked} figures checked against the variance tables, all found."


def to_rows(answer, f, source, model, checked, generated):
    """One row per sentence, for Power BI. line_key gives the reading order (sort the text column by it)."""
    rows = []
    parts = [(label, answer[key]) for key, label in SECTIONS] + [("About", source_line(source, model, checked))]
    for order, (label, items) in enumerate(parts, start=1):
        items = items if isinstance(items, list) else [items]
        for item_order, text in enumerate(items, start=1):
            rows.append({"as_of_period": f["as_of"], "as_of_label": f"{f['month']:02d}.{f['year']}",
                         "section_order": order, "section": label, "item_order": item_order,
                         "line_key": order * 100 + item_order, "text": text,
                         "source": source, "model": model or "", "figures_checked": checked,
                         "generated_at": generated})
    return pd.DataFrame(rows)


def markdown(answer, f, source, model, checked, rejected):
    lines = [f"# Helixa Aerospace - management comment {f['month_name']} {f['year']}", "",
             f"*{source_line(source, model, checked)}*", "",
             f"**{answer['headline']}**", "", "## Result", "", answer["result"], "", "## What drove it", ""]
    lines += [f"- {t}" for t in answer["drivers"]]
    lines += ["", "## Outlook", "", answer["outlook"], "", "## Actions", ""]
    lines += [f"- {t}" for t in answer["actions"]]
    if rejected:
        lines += ["", "## Why the AI text was not used", ""]
        for r in rejected:
            reasons = ([f"figures not in the facts: {', '.join(r['not_in_facts'])}"] if r.get("not_in_facts") else [])
            reasons += r.get("problems", []) + ([r["problem"]] if r.get("problem") else [])
            lines.append(f"- attempt {r['attempt']}: " + "; ".join(reasons))
    return "\n".join(lines) + "\n"


def commentary_name(as_of):
    return f"commentary_{as_of // 100}_{as_of % 100:02d}"


def write_commentary(db_path=DEFAULT_DB_PATH, client=None, rules_only=False, refresh=False,
                     reports_dir=REPORTS_DIR, data_dir=POWERBI_DATA_DIR, cache_dir=CACHE_DIR,
                     generated=None, progress=print):
    """Write the comment of the last closed month. Returns the result dict (also saved as .json)."""
    f = load_facts(db_path)
    facts = facts_text(f)
    generated = generated or datetime.now().replace(microsecond=0)
    answer, source, model, rejected = None, "rules", None, []
    if not rules_only:
        client = client or OllamaClient(load_settings())
        try:
            client.check()
        except OllamaError as exc:
            progress(f"Ollama not available ({exc}).\nThe rules template writes the comment (source = rules).")
        else:
            progress(f"Asking {client.model} for the {f['month_name']} comment...")
            answer, info = ai_comment(facts, f, client, refresh=refresh, cache_dir=cache_dir, progress=progress)
            if answer:
                source, model = "ai", client.model
                if info.get("cached"):
                    progress("  answer from llm_cache/ (use --refresh to ask again)")
            else:
                rejected = info["rejected"]
                progress("The AI text was rejected twice: the rules template writes the comment instead.")
    if answer is None:
        answer = clean_answer(rules_comment(f))
    checked, wrong = check_figures(answer, facts)
    if source == "rules" and (wrong or check_content(answer, f, facts)):   # only if the template itself is wrong
        raise AssertionError(f"rules template failed its own checks: {wrong} {check_content(answer, f, facts)}")

    name = commentary_name(f["as_of"])
    reports_dir, data_dir = Path(reports_dir), Path(data_dir)
    reports_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)
    (reports_dir / f"{name}.md").write_text(markdown(answer, f, source, model, checked, rejected), encoding="utf-8")
    result = {"as_of": f["as_of"], "month": f"{f['month_name']} {f['year']}", "source": source, "model": model,
              "figures_checked": checked, "generated_at": generated.isoformat(), "comment": answer,
              "rejected_attempts": rejected, "facts": facts}
    (reports_dir / f"{name}.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    rows = to_rows(answer, f, source, model, checked, generated)
    target = (data_dir / "fact_commentary.parquet").as_posix().replace("'", "''")
    with duckdb.connect() as con:
        con.register("comment_rows", rows)
        con.execute(f"""COPY (SELECT CAST(as_of_period AS BIGINT) AS as_of_period, as_of_label,
                                     CAST(section_order AS BIGINT) AS section_order, section,
                                     CAST(item_order AS BIGINT) AS item_order, CAST(line_key AS BIGINT) AS line_key,
                                     text, source, model,
                                     CAST(figures_checked AS BIGINT) AS figures_checked,
                                     CAST(generated_at AS TIMESTAMP) AS generated_at
                              FROM comment_rows ORDER BY section_order, item_order)
                        TO '{target}' (FORMAT parquet, COMPRESSION snappy)""")
    return result


def latest_commentary(reports_dir=REPORTS_DIR, as_of=None):
    """The saved comment (dict) for that month, or None. Used by the budget book."""
    reports_dir = Path(reports_dir)
    if as_of:
        path = reports_dir / f"{commentary_name(as_of)}.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    found = sorted(reports_dir.glob("commentary_*.json"))
    return json.loads(found[-1].read_text(encoding="utf-8")) if found else None


def main(argv=None):
    parser = argparse.ArgumentParser(description="Monthly management comment (Ollama + figure check).")
    parser.add_argument("--rules-only", action="store_true", help="no AI, use the rules template")
    parser.add_argument("--refresh", action="store_true", help="ignore llm_cache/ and ask the model again")
    parser.add_argument("--model", help="another Ollama model, e.g. llama3.2:3b")
    parser.add_argument("--show-facts", action="store_true", help="print the facts given to the model and stop")
    args = parser.parse_args(argv)
    try:
        if args.show_facts:
            print(facts_text(load_facts()))
            return 0
        client = None if args.rules_only else OllamaClient(load_settings(model=args.model))
        result = write_commentary(client=client, rules_only=args.rules_only, refresh=args.refresh)
    except (RuntimeError, FileNotFoundError, duckdb.IOException) as problem:
        print(problem)
        print("(If the database is open in another program, close it and try again.)")
        return 1
    except PermissionError as problem:
        print(f"Cannot write {problem.filename}: close it (Excel, Power BI?) and run again.")
        return 1
    c = result["comment"]
    who = f"AI ({result['model']})" if result["source"] == "ai" else "rules template"
    print(f"\n{result['month']} - written by {who}, {result['figures_checked']} figures checked, all in the facts\n")
    print(c["headline"], "\n")
    print(c["result"], "\n")
    for t in c["drivers"]:
        print(" -", t)
    print("\n" + c["outlook"], "\n")
    for t in c["actions"]:
        print(" >", t)
    name = commentary_name(result["as_of"])
    print(f"\n-> {REPORTS_DIR / (name + '.md')}\n-> {POWERBI_DATA_DIR / 'fact_commentary.parquet'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
