"""Step 5a: make the fictional managers ANSWER by e-mail (test mode only).

The managers do not exist, so nobody will reply to the robot's e-mails.
This module prepares their answers: outbox/reply_list.csv, one row per
workbook of the manager simulator (simulated_returns/), in the same format as
send_list.csv. The SAME UiPath Send robot then sends them, to you:

    subject  "Re: [TEST] [BUD2027][410100] Budget 2027 template - Usinage 5 axes"
    file     simulated_returns/BUD2027_410100_Usinage_5_axes.xlsx (filled in, with biases)

Your inbox then looks exactly like a controller's inbox on return day, and the
Collect robot (step 5b) can do its real job: find the replies, save the files.

Refused when test_mode is false: simulated answers must only ever go to you.
"""
import sys
from pathlib import Path

import pandas as pd

from helixa_returns.paths import TEMPLATE_DIR
from helixa_returns.robot_setup import SEND_COLUMNS, ConfigError, load_config, prepare_folders, subject

MANAGER_NOTES = {
    "default": "Hello,<br><br>Please find my budget 2027 attached.<br><br>Best regards,<br>{responsible}",
}


def build_reply_list(cfg, template_dir=TEMPLATE_DIR):
    """Write outbox/reply_list.csv from the files in simulated_returns/. Returns the list."""
    if not cfg["test_mode"]:
        raise ConfigError("simulated replies are only sent in test mode (test_mode: true)")
    sim = cfg["folders"]["simulated_returns"]
    files = sorted(Path(sim).glob("BUD*.xlsx"))
    if not files:
        raise FileNotFoundError(f"no workbook in {sim}: run python -m helixa_returns.manager_simulator first")
    dist = pd.read_csv(Path(template_dir) / "_distribution_list.csv", dtype=str, encoding="utf-8-sig")
    by_file = {r.file: r for r in dist.itertuples()}
    rows = []
    for f in files:
        r = by_file.get(f.name)
        if r is None:
            continue                       # not a template of the distribution list
        rows.append(dict(cost_center=r.cost_center, to=cfg["test_recipient"],
                         subject="Re: " + subject(cfg, r),
                         body_html=MANAGER_NOTES["default"].format(responsible=r.responsible),
                         attachment=str(f.resolve()),
                         deadline=pd.Timestamp(r.deadline).strftime("%d.%m.%Y")))
    replies = pd.DataFrame(rows, columns=SEND_COLUMNS)
    replies.to_csv(cfg["folders"]["outbox"] / "reply_list.csv", index=False, encoding="utf-8-sig")
    return replies


if __name__ == "__main__":
    # Run: python -m helixa_returns.simulate_replies   (after manager_simulator, without --direct)
    try:
        cfg = load_config()
        prepare_folders(cfg)
        replies = build_reply_list(cfg)
    except (ConfigError, FileNotFoundError) as exc:
        print(f"Problem: {exc}")
        sys.exit(1)
    print(f"{len(replies)} manager replies ready in {cfg['folders']['outbox'] / 'reply_list.csv'}")
    print(f"First subject: {replies.subject.iloc[0]}")
    print("Now run the UiPath Send robot with in_ListFile = reply_list.csv and in_LogFile = reply_log.csv")
