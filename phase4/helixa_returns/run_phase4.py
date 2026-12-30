"""Step 6b: Phase 4 in one command per moment of the budget campaign.

The robots (UiPath) do the e-mail part; between them, Python does the thinking.
This command runs the Python parts in the right order:

    python -m helixa_returns.run_phase4 prepare   BEFORE the robots
        robot_setup (send_list.csv) -> manager_simulator (simulated_returns/)
        -> simulate_replies (reply_list.csv)
        then: UiPath Send (send_list), Send (reply_list), Collect

    python -m helixa_returns.run_phase4 report    AFTER the Collect robot
        collect (read-back BUD2027_V1 + followup_list.csv) -> status_report (html)
        then: UiPath Send (followup_list)

    python -m helixa_returns.run_phase4 demo      WITHOUT UiPath and without e-mail
        manager_simulator --direct (files straight into returns/) -> collect -> status_report
        For a portfolio demo or a PC without UiPath. Empties returns/ first.
        Works without config.json (made-up address, nothing is sent).

Options: --today 2026-12-16 (pretend another day, for reminders), --limit 2 (prepare: first 2 e-mails).
"""
import argparse
import sys
from datetime import date

from helixa_returns.collect import collect
from helixa_returns.manager_simulator import DEFAULT_KEY_PATH, simulate
from helixa_returns.paths import PHASE4_DIR
from helixa_returns.robot_setup import CONFIG_PATH, ConfigError, build_send_list, load_config, prepare_folders
from helixa_returns.simulate_replies import build_reply_list
from helixa_returns.status_report import DEFAULT_REPORT_PATH, build_status_report


def prepare(cfg, limit=None):
    send = build_send_list(cfg, limit=limit)
    print(f"1/3 send list: {len(send)} e-mails in outbox\\send_list.csv")
    key = simulate(out_dir=cfg["folders"]["simulated_returns"])
    print(f"2/3 manager simulator: {key.file.nunique()} returned workbooks in simulated_returns\\, "
          f"answer key {DEFAULT_KEY_PATH.name}")
    replies = build_reply_list(cfg)
    print(f"3/3 manager replies: {len(replies)} e-mails in outbox\\reply_list.csv")
    print("\nNext (UiPath): Send robot with send_list.csv, then with reply_list.csv, then the Collect robot.")
    print("Then: python -m helixa_returns.run_phase4 report")


def report(cfg, today=None):
    log, fu = collect(cfg, today=today)
    counts = log.status.value_counts()
    print(f"1/2 read-back: {len(log)} files, " + ", ".join(f"{k} {v}" for k, v in counts.items()))
    print(f"    follow-ups: {len(fu)} e-mails in outbox\\followup_list.csv "
          + (f"({', '.join(fu.cost_center + ' ' + fu.kind)})" if len(fu) else ""))
    d = build_status_report(logs_dir=cfg["folders"]["logs"])
    res = d["result"]
    print(f"2/2 status report: {DEFAULT_REPORT_PATH}")
    print(f"    result V1 {res.get('BUD2027_V1', 0):,.0f} k EUR vs DRV {res.get('BUD2027_DRV', 0):,.0f} k")
    if len(fu):
        print("\nNext (UiPath): Send robot with followup_list.csv / followup_log.csv")


def demo_config():
    """Settings for a demo without config.json: default folders, a reserved .example address."""
    folders = {name: PHASE4_DIR / name for name in ("outbox", "returns", "simulated_returns", "logs")}
    return dict(test_mode=True, test_recipient="demo@helixa.example", subject_prefix="[BUD2027]",
                reply_days_before_reminder=2, folders=folders)


def demo(cfg, today=None):
    for old in cfg["folders"]["returns"].glob("BUD*.xlsx"):
        old.unlink()
    key = simulate(out_dir=cfg["folders"]["returns"])
    print(f"demo: {key.file.nunique()} simulated returns written straight into returns\\ (no e-mail)")
    report(cfg, today)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Phase 4: run the Python parts of the budget campaign.")
    parser.add_argument("moment", choices=["prepare", "report", "demo"])
    parser.add_argument("--today", type=date.fromisoformat, help="pretend today is this date (YYYY-MM-DD)")
    parser.add_argument("--limit", type=int, help="prepare: only the first N e-mails of send_list.csv")
    args = parser.parse_args()
    try:
        cfg = demo_config() if args.moment == "demo" and not CONFIG_PATH.exists() else load_config()
    except ConfigError as exc:
        print(f"Config problem: {exc}")
        sys.exit(1)
    prepare_folders(cfg)
    if args.moment == "prepare":
        prepare(cfg, args.limit)
    elif args.moment == "report":
        report(cfg, args.today)
    else:
        demo(cfg, args.today)
