"""Step 4: check what the UiPath "Send" robot really sent.

The robot writes one line per e-mail to logs/send_log.csv (UiPath "Append Line"):

    timestamp,cost_center,to,status,message
    2026-12-15 11:02:13,410100,you@gmail.com,sent,
    2026-12-15 11:02:16,410200,you@gmail.com,failed,Attachment not found

This module compares that log with outbox/send_list.csv and tells you, per cost
center: sent, failed (with the reason) or not sent (the robot stopped before it).
If the robot is run twice, the LAST line of a cost center wins.

Exit code 0 when all 19 were sent, 1 otherwise: the robot (or you) can test it.
"""
import sys
from pathlib import Path

import pandas as pd

from helixa_returns.robot_setup import ConfigError, load_config

LOG_COLUMNS = ["timestamp", "cost_center", "to", "status", "message"]


def read_send_log(path):
    """The robot's log as a DataFrame (empty if the robot never ran). A header line is optional."""
    path = Path(path)
    if not path.exists() or path.stat().st_size == 0:
        return pd.DataFrame(columns=LOG_COLUMNS)
    log = pd.read_csv(path, header=None, names=LOG_COLUMNS, dtype=str, encoding="utf-8-sig",
                      on_bad_lines="skip", keep_default_na=False)
    log = log[log.timestamp != "timestamp"]                      # drop a header line if there is one
    log["status"] = log.status.str.strip().str.lower()
    log["cost_center"] = log.cost_center.str.strip()
    log["timestamp"] = pd.to_datetime(log.timestamp, errors="coerce")
    return log.reset_index(drop=True)


def send_status(send_list_path, log_path):
    """One row per cost center of the send list: status sent / failed / not sent, last attempt, message."""
    send = pd.read_csv(send_list_path, dtype=str, encoding="utf-8-sig")
    log = read_send_log(log_path)
    last = (log.sort_values("timestamp", kind="stable").groupby("cost_center").tail(1)
            [["cost_center", "timestamp", "status", "message"]])
    out = send[["cost_center", "to"]].merge(last, on="cost_center", how="left")
    out["status"] = out.status.fillna("not sent").replace("", "not sent")
    out["message"] = out.message.fillna("")
    out["attempts"] = out.cost_center.map(log.groupby("cost_center").size()).fillna(0).astype(int)
    return out.rename(columns={"timestamp": "last_attempt"})


if __name__ == "__main__":
    # Run: python -m helixa_returns.send_log   (after the UiPath Send robot)
    try:
        cfg = load_config()
    except ConfigError as exc:
        print(f"Config problem: {exc}")
        sys.exit(1)
    status = send_status(cfg["folders"]["outbox"] / "send_list.csv", cfg["folders"]["logs"] / "send_log.csv")
    print(status.drop(columns="to").to_string(index=False))
    counts = status.status.value_counts()
    print("\n" + ", ".join(f"{k}: {v}" for k, v in counts.items()))
    sys.exit(0 if counts.get("sent", 0) == len(status) else 1)
