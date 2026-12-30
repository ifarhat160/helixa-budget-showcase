"""Step 5b, without UiPath: collect the managers' replies from Gmail with Python (IMAP).

Does the same job as the UiPath Collect robot, without UiPath:

1. Connect to Gmail over IMAP (imap.gmail.com, port 993, encrypted) with an
   APP PASSWORD: a 16-letter password Google gives for one program. It is not
   your Google password, it only opens mail, and you can delete it any time.
2. Look in the Inbox at the e-mails of the last 60 days (unread only, unless --all).
   Only their subject line is downloaded first; we do not rely on Gmail's search
   to find "[BUD2027]" (brackets confuse it), Python checks the subject itself.
3. Keep only budget REPLIES: subject starts with "Re:" and carries the tag
   [BUD2027][<6-digit cost center>]. Everything else is left untouched (still unread).
4. Save their .xlsx attachments into returns/, mark them as read, and write one
   line per e-mail to logs/collect_log.csv:
       timestamp,cost_center,subject,saved|failed,message

Where the password comes from (first found wins):
    environment variable HELIXA_GMAIL_APP_PASSWORD
    config.json "gmail_app_password"   (config.json is in .gitignore: never on GitHub)
    the text file gmail_app_password.txt in your Windows user folder, the one the UiPath Collect robot
    reads (outside the repository; another file: config.json "gmail_app_password_file")
The Gmail address is config.json "gmail_address" (default: test_recipient).
"""
import argparse
import email
import imaplib
import os
import re
import sys
from datetime import date, datetime, timedelta
from email import policy
from pathlib import Path

from helixa_returns.robot_setup import ConfigError, cost_center_from_subject, load_config, prepare_folders

IMAP_HOST = "imap.gmail.com"
PASSWORD_ENV = "HELIXA_GMAIL_APP_PASSWORD"
DAYS_BACK = 60


def credentials(cfg):
    address = cfg.get("gmail_address") or cfg.get("test_recipient")
    password = os.environ.get(PASSWORD_ENV) or cfg.get("gmail_app_password") or ""
    file = Path(cfg.get("gmail_app_password_file") or Path.home() / "gmail_app_password.txt")
    if not password and file.exists():
        password = file.read_text(encoding="utf-8-sig").strip()
    password = password.replace(" ", "")              # Google shows it as "abcd efgh ijkl mnop"
    if not address:
        raise ConfigError("put your Gmail address in gmail_address (config.json)")
    if len(password) != 16:
        raise ConfigError("put your 16-letter Gmail app password in gmail_app_password (config.json)")
    return address, password


def is_budget_reply(subject, prefix="[BUD2027]"):
    """'Re: [TEST] [BUD2027][410100] ...' -> '410100'; None for anything else."""
    subject = (subject or "").strip()
    if not re.match(r"(?i)^(re|aw)\s*:", subject):
        return None
    return cost_center_from_subject(subject, prefix)


def save_attachments(msg, returns_dir):
    """Save the .xlsx attachments of one e-mail. Returns the saved file names."""
    saved = []
    for part in msg.iter_attachments():
        name = part.get_filename()
        if not name or not name.lower().endswith(".xlsx"):
            continue
        name = Path(name).name                         # no folder in a file name
        (Path(returns_dir) / name).write_bytes(part.get_payload(decode=True))
        saved.append(name)
    return saved


def _log(path, cost_center, subject, status, message=""):
    clean = lambda s: str(s or "").replace(",", " ").replace("\r", " ").replace("\n", " ")  # noqa: E731
    with open(path, "a", encoding="utf-8") as f:
        f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S},{cost_center or ''},{clean(subject)},{status},{clean(message)}\n")


def collect_from_mailbox(imap, cfg, unread_only=True):
    """Read the Inbox through an open IMAP connection. Returns a list of dicts (one per budget reply)."""
    returns_dir = cfg["folders"]["returns"]
    log_path = cfg["folders"]["logs"] / "collect_log.csv"
    imap.select("INBOX")
    since = (date.today() - timedelta(days=DAYS_BACK)).strftime("%d-%b-%Y")   # IMAP date: 16-Oct-2026
    criteria = (["UNSEEN"] if unread_only else []) + ["SINCE", since]
    typ, data = imap.uid("SEARCH", None, *criteria)
    if typ != "OK":
        raise RuntimeError(f"Gmail search failed: {data}")
    results = []
    for uid in (data[0] or b"").split():
        typ, parts = imap.uid("FETCH", uid, "(BODY.PEEK[HEADER.FIELDS (SUBJECT)])")   # subject only, fast
        header = next((p[1] for p in parts if isinstance(p, tuple)), b"") if typ == "OK" else b""
        subject = str(email.message_from_bytes(header, policy=policy.default).get("Subject", ""))
        if is_budget_reply(subject, cfg.get("subject_prefix", "[BUD2027]")) is None:
            continue                                   # our own sent mail, a reminder, other mail: untouched
        typ, parts = imap.uid("FETCH", uid, "(BODY.PEEK[])")   # PEEK: reading does not mark as read
        raw = next((p[1] for p in parts if isinstance(p, tuple)), None)
        if typ != "OK" or raw is None:
            continue
        msg = email.message_from_bytes(raw, policy=policy.default)
        subject = str(msg.get("Subject", ""))
        cc = is_budget_reply(subject, cfg.get("subject_prefix", "[BUD2027]"))
        if cc is None:
            continue                                   # our own sent mail, a reminder...: leave it alone
        try:
            files = save_attachments(msg, returns_dir)
            if not files:
                raise ValueError("no .xlsx attachment")
            imap.uid("STORE", uid, "+FLAGS", "(\\Seen)")
            _log(log_path, cc, subject, "saved", ";".join(files))
            results.append(dict(cost_center=cc, subject=subject, status="saved", files=files))
        except Exception as exc:                       # one bad e-mail must not stop the others
            _log(log_path, cc, subject, "failed", exc)
            results.append(dict(cost_center=cc, subject=subject, status="failed", files=[], error=str(exc)))
    return results


def collect_gmail(cfg, unread_only=True):
    address, password = credentials(cfg)
    imap = imaplib.IMAP4_SSL(IMAP_HOST, 993)
    try:
        imap.login(address, password)
        return collect_from_mailbox(imap, cfg, unread_only)
    finally:
        try:
            imap.logout()
        except Exception:
            pass


if __name__ == "__main__":
    # Run: python -m helixa_returns.gmail_collect [--all]
    parser = argparse.ArgumentParser(description="Save the budget replies' attachments from Gmail into returns/.")
    parser.add_argument("--all", action="store_true", help="also read replies already marked as read")
    args = parser.parse_args()
    try:
        cfg = load_config()
        prepare_folders(cfg)
        results = collect_gmail(cfg, unread_only=not args.all)
    except ConfigError as exc:
        print(f"Config problem: {exc}")
        sys.exit(1)
    except imaplib.IMAP4.error as exc:
        print(f"Gmail refused the connection: {exc}")
        print("Check gmail_address and the app password (16 letters), and that 2-Step Verification is on.")
        sys.exit(1)
    saved = [r for r in results if r["status"] == "saved"]
    failed = [r for r in results if r["status"] == "failed"]
    for r in results:
        print(f"{r['cost_center']}  {r['status']:<6}  {', '.join(r['files']) or r.get('error', '')}")
    print(f"\nCollect finished: {len(saved)} replies saved, {len(failed)} failed "
          f"(files in {cfg['folders']['returns']}, log in logs\\collect_log.csv)")
    if not results:
        print("No unread budget reply found. Already collected? Try: python -m helixa_returns.gmail_collect --all")
