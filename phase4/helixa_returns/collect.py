"""Step 5c: after the Collect robot saved the attachments, read them back and prepare follow-ups.

The UiPath Collect robot (step 5b) only moves files: it saves the attachments of
the replies into returns/ and logs them in logs/collect_log.csv. This module
does the thinking:

1. Read back every file in returns/ (step 1, read_returns.load_returns) -> BUD2027_V1.
2. Decide who needs a follow-up e-mail, written to outbox/followup_list.csv
   (same format as send_list.csv, so the SAME Send robot sends them):
     correction  the cost center's file was REJECTED: the e-mail lists the errors
                 and attaches the manager's own file, to fix and send again
     reminder    no file at all, and we are less than `reply_days_before_reminder`
                 days before the deadline (or past it): the template is attached again
   A cost center already followed up TODAY (logs/followup_log.csv says 'sent')
   is not followed up twice the same day.

Run it with --today 2026-12-16 to pretend it is another day (demo, tests).
"""
import argparse
import sys
from datetime import date

import duckdb
import pandas as pd

from helixa_returns.paths import DEFAULT_DB_PATH, TEMPLATE_DIR
from helixa_returns.read_returns import load_returns
from helixa_returns.robot_setup import SEND_COLUMNS, ConfigError, load_config, manager_address, prepare_folders
from helixa_returns.send_log import read_send_log


def _to(cfg, cc):
    return cfg["test_recipient"] if cfg["test_mode"] else manager_address(cc)


def _tag(cfg, cc):
    return ("[TEST] " if cfg["test_mode"] else "") + f"{cfg['subject_prefix']}[{cc}]"


def followups(cfg, log, issues, dist, today):
    """The follow-up e-mails as a DataFrame (SEND_COLUMNS + kind)."""
    returns_dir, outbox = cfg["folders"]["returns"], cfg["folders"]["outbox"]
    done_today = set()
    flog = read_send_log(cfg["folders"]["logs"] / "followup_log.csv")
    if len(flog):
        done_today = set(flog.loc[(flog.status == "sent") & (flog.timestamp.dt.date == today), "cost_center"])
    accepted = set(log.loc[log.status == "accepted", "cost_center"])
    rejected = set(log.loc[log.status == "rejected", "cost_center"]) - accepted
    rows = []
    for r in dist.itertuples():
        cc = r.cost_center
        deadline = pd.Timestamp(r.deadline).date()
        due = deadline.strftime("%d.%m.%Y")
        if cc in accepted or cc in done_today:
            continue
        if cc in rejected:
            file = log.loc[(log.cost_center == cc) & (log.status == "rejected"), "file"].iloc[-1]
            errors = issues[(issues.cost_center == cc) & (issues.severity == "error")]
            listed = "".join(f"<li>{'row ' + str(int(e.row)) + ': ' if pd.notna(e.row) else ''}{e.message}</li>"
                             for e in errors.itertuples())
            body = ("Hello,<br><br>Thank you for your budget 2027 file. We could not read it automatically:"
                    f"<ul>{listed}</ul>Please correct the file attached and reply to this e-mail with it "
                    f"by {due}.<br><br>Thank you,<br>Finance and controlling, Helixa Aerospace")
            rows.append(dict(cost_center=cc, to=_to(cfg, cc),
                             subject=f"{_tag(cfg, cc)} Please correct and resend your budget 2027 file",
                             body_html=body, attachment=str((returns_dir / file).resolve()), deadline=due,
                             kind="correction"))
        elif (deadline - today).days <= cfg["reply_days_before_reminder"]:
            late = today > deadline
            body = ("Hello,<br><br>"
                    + (f"Your budget 2027 file was due on {due} and we have not received it yet."
                       if late else f"Friendly reminder: your budget 2027 file is due on {due}.")
                    + " The template is attached again. Please reply to this e-mail with the completed file."
                    "<br><br>Thank you,<br>Finance and controlling, Helixa Aerospace")
            template = outbox / r.file if (outbox / r.file).exists() else TEMPLATE_DIR / r.file
            rows.append(dict(cost_center=cc, to=_to(cfg, cc),
                             subject=f"{_tag(cfg, cc)} {'LATE' if late else 'Reminder'}: budget 2027 template "
                                     f"due {due} - {r.cost_center_name}",
                             body_html=body, attachment=str(template.resolve()), deadline=due, kind="reminder"))
    return pd.DataFrame(rows, columns=SEND_COLUMNS + ["kind"])


def collect(cfg, db_path=DEFAULT_DB_PATH, template_dir=TEMPLATE_DIR, today=None):
    """Read back returns/, write outbox/followup_list.csv. Returns (return_log, followups)."""
    today = today or date.today()
    dist = pd.read_csv(template_dir / "_distribution_list.csv", dtype=str, encoding="utf-8-sig")
    log = load_returns(cfg["folders"]["returns"], db_path=db_path)
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        issues = con.sql("SELECT * FROM budget.return_issues").df()
    finally:
        con.close()
    fu = followups(cfg, log, issues, dist, today)
    fu[SEND_COLUMNS].to_csv(cfg["folders"]["outbox"] / "followup_list.csv", index=False, encoding="utf-8-sig")
    return log, fu


if __name__ == "__main__":
    # Run: python -m helixa_returns.collect [--today 2026-12-16]   (after the UiPath Collect robot)
    parser = argparse.ArgumentParser(description="Read back the returns and prepare reminders / corrections.")
    parser.add_argument("--today", type=date.fromisoformat, help="pretend today is this date (YYYY-MM-DD)")
    args = parser.parse_args()
    try:
        cfg = load_config()
    except ConfigError as exc:
        print(f"Config problem: {exc}")
        sys.exit(1)
    prepare_folders(cfg)
    log, fu = collect(cfg, today=args.today)
    counts = log.status.value_counts()
    print(f"Files read: {len(log)}  " + "  ".join(f"{k}: {v}" for k, v in counts.items()))
    if len(fu):
        print(f"\n{len(fu)} follow-up e-mails ready in {cfg['folders']['outbox'] / 'followup_list.csv'}")
        print(fu[["cost_center", "kind", "subject"]].to_string(index=False))
        print("\nNow run the UiPath Send robot with in_ListFile = followup_list.csv and in_LogFile = followup_log.csv")
    else:
        print("\nNo follow-up needed today.")
