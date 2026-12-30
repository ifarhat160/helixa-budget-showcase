"""Step 3: everything the UiPath robot needs, prepared by Python.

The robot should stay SIMPLE: read a list, send one e-mail per row, write a log.
All the thinking (who gets what, which subject, which text, test mode) is done
here, in Python, where it can be tested. The robot only reads the result.

1. config.json (your settings, NOT on GitHub: it holds your e-mail address).
   Copy config.example.json to config.json and type your Gmail address.
       test_mode = true   every e-mail goes to test_recipient (you), never to anyone else
       test_mode = false  e-mails go to the managers' addresses. The managers are
                          fictional: budget.<cost center>@helixa.example. ".example"
                          is a domain reserved for examples, so nothing can be delivered.
2. Folders: outbox/ (what the robot sends), returns/ (attachments it saves),
   simulated_returns/ (the manager simulator's files), logs/ (robot logs).
3. outbox/send_list.csv: one row per cost center
       cost_center, to, subject, body_html, attachment (full path), deadline
   The body is HTML on ONE line (<br> instead of line breaks), so the CSV stays
   one row per e-mail and UiPath reads it without surprises.

The subject carries a tag, e.g. "[TEST] [BUD2027][410100] Budget 2027 template - Usinage 5 axes".
When the manager replies, Gmail keeps the subject ("Re: ..."), so the Collect robot
(step 5) finds the cost center from the tag [410100] without opening the file.
"""
import argparse
import json
import re
import shutil
import sys
from pathlib import Path

import pandas as pd

from helixa_returns.paths import PHASE4_DIR, TEMPLATE_DIR

CONFIG_PATH = PHASE4_DIR / "config.json"
EXAMPLE_PATH = PHASE4_DIR / "config.example.json"
FAKE_DOMAIN = "helixa.example"
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
SEND_COLUMNS = ["cost_center", "to", "subject", "body_html", "attachment", "deadline"]


class ConfigError(ValueError):
    """config.json is missing or wrong: the message says what to fix."""


def load_config(path=CONFIG_PATH):
    path = Path(path)
    if not path.exists():
        raise ConfigError(f"{path.name} not found: copy config.example.json to config.json "
                          "and type your Gmail address in test_recipient")
    try:
        cfg = json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"{path.name} is not valid JSON (line {exc.lineno}): {exc.msg}") from exc
    if not isinstance(cfg.get("test_mode"), bool):
        raise ConfigError("test_mode must be true or false (no quotes)")
    if cfg["test_mode"]:
        to = str(cfg.get("test_recipient", ""))
        if not EMAIL.match(to) or to == "your.address@gmail.com":
            raise ConfigError("test_mode is on: put YOUR e-mail address in test_recipient")
    cfg.setdefault("subject_prefix", "[BUD2027]")
    cfg.setdefault("reply_days_before_reminder", 2)
    cfg.setdefault("folders", {})
    base = path.parent
    cfg["folders"] = {name: (base / cfg["folders"].get(name, name)).resolve()
                      for name in ("outbox", "returns", "simulated_returns", "logs")}
    return cfg


def prepare_folders(cfg):
    for folder in cfg["folders"].values():
        folder.mkdir(parents=True, exist_ok=True)


def manager_address(cost_center):
    return f"budget.{cost_center}@{FAKE_DOMAIN}"


def subject(cfg, row):
    test = "[TEST] " if cfg["test_mode"] else ""
    return f"{test}{cfg['subject_prefix']}[{row.cost_center}] Budget 2027 template - {row.cost_center_name}"


def cost_center_from_subject(text, prefix="[BUD2027]"):
    """'Re: [TEST] [BUD2027][410100] Budget...' -> '410100'. None if the tag is not there."""
    m = re.search(re.escape(prefix) + r"\[(\d{6})\]", text or "")
    return m.group(1) if m else None


def body_html(row, deadline):
    lines = [
        "Hello,",
        "",
        f"Please find attached the 2027 budget template of cost center <b>{row.cost_center} "
        f"{row.cost_center_name}</b> ({row.company_code}).",
        "Grey lines are calculated from drivers (volumes, headcount, machine hours) and are locked.",
        "Yellow lines are a proposal from your 2026 actuals: change them if needed and explain "
        "every change of more than 5% in the Comment column.",
        "",
        f"<b>Please reply to this e-mail with the completed file attached by {deadline}.</b> "
        "Keep the subject as it is: the file is read back automatically.",
        "",
        "Thank you,",
        "Finance and controlling, Helixa Aerospace",
    ]
    return "<br>".join(lines)


def build_send_list(cfg, template_dir=TEMPLATE_DIR, limit=None):
    """Write outbox/send_list.csv and copy the templates to outbox/. Returns the list.

    limit: only the first N cost centers (a small first try of the robot).
    """
    template_dir = Path(template_dir)
    dist_path = template_dir / "_distribution_list.csv"
    if not dist_path.exists():
        raise FileNotFoundError(f"{dist_path} not found: run Phase 3 (python -m helixa_budget.run_budget) first")
    dist = pd.read_csv(dist_path, dtype=str, encoding="utf-8-sig")
    if limit:
        dist = dist.head(limit)
    outbox = cfg["folders"]["outbox"]
    for old in outbox.glob("BUD*.xlsx"):
        old.unlink()
    rows = []
    for r in dist.itertuples():
        src = template_dir / r.file
        if not src.exists():
            raise FileNotFoundError(f"template missing: {src}")
        shutil.copy(src, outbox / r.file)     # the robot sends a copy, the original stays untouched
        deadline = pd.Timestamp(r.deadline).strftime("%d.%m.%Y")
        rows.append(dict(cost_center=r.cost_center,
                         to=cfg["test_recipient"] if cfg["test_mode"] else manager_address(r.cost_center),
                         subject=subject(cfg, r), body_html=body_html(r, deadline),
                         attachment=str((outbox / r.file).resolve()), deadline=deadline))
    send = pd.DataFrame(rows, columns=SEND_COLUMNS)
    send.to_csv(outbox / "send_list.csv", index=False, encoding="utf-8-sig")
    return send


if __name__ == "__main__":
    # Run: python -m helixa_returns.robot_setup [--limit 2]   (after Phase 3 built the templates)
    parser = argparse.ArgumentParser(description="Prepare folders and outbox/send_list.csv for the robot.")
    parser.add_argument("--limit", type=int, help="only the first N cost centers (first try of the robot)")
    args = parser.parse_args()
    try:
        cfg = load_config()
    except ConfigError as exc:
        print(f"Config problem: {exc}")
        sys.exit(1)
    prepare_folders(cfg)
    send = build_send_list(cfg, limit=args.limit)
    mode = "TEST MODE: every e-mail goes to you" if cfg["test_mode"] else "REAL MODE: fictional manager addresses"
    print(mode)
    print(f"{len(send)} e-mails ready in {cfg['folders']['outbox'] / 'send_list.csv'}")
    print(f"Recipients: {', '.join(sorted(set(send.to)))}")
    print(f"First subject: {send.subject.iloc[0]}")
    for name, folder in cfg["folders"].items():
        print(f"  {name:<18} {folder}")
