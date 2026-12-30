"""Step 5b tests: the Python Gmail collector, with a FAKE mailbox (no internet, no password)."""
import json
from email.message import EmailMessage

import pytest

from helixa_returns.gmail_collect import collect_from_mailbox, credentials, is_budget_reply
from helixa_returns.robot_setup import ConfigError, load_config, prepare_folders


def mail(subject, attachment=None):
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, "me@example.com", "me@example.com"
    msg.set_content("Hello")
    if attachment:
        msg.add_attachment(b"PK fake xlsx", maintype="application",
                           subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet", filename=attachment)
    return msg.as_bytes()


class FakeGmail:
    """Answers the 3 IMAP commands the collector uses, like Gmail does."""

    def __init__(self, mails):
        self.mails = {str(i).encode(): dict(raw=raw, seen=False) for i, raw in enumerate(mails, start=1)}

    def select(self, folder):
        return "OK", [str(len(self.mails)).encode()]

    def uid(self, command, *args):
        if command == "SEARCH":
            unseen = "UNSEEN" in args
            uids = [u for u, m in self.mails.items() if not (unseen and m["seen"])]
            return "OK", [b" ".join(uids)]
        if command == "FETCH":
            uid, what = args
            raw = self.mails[uid]["raw"]
            if "HEADER.FIELDS" in what:
                raw = raw.split(b"\n\n")[0] + b"\r\n\r\n"
            return "OK", [(uid + b" (BODY[] {%d}" % len(raw), raw), b")"]
        if command == "STORE":
            self.mails[args[0]]["seen"] = True
            return "OK", [b""]
        raise AssertionError(command)


@pytest.fixture
def cfg(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"test_mode": True, "test_recipient": "me@example.com",
                                "gmail_app_password": "abcd efgh ijkl mnop"}), encoding="utf-8")
    c = load_config(path)
    prepare_folders(c)
    return c


def test_only_budget_replies_are_recognised():
    assert is_budget_reply("Re: [TEST] [BUD2027][410100] Budget 2027 template - Usinage") == "410100"
    assert is_budget_reply("RE: [BUD2027][590100] Budget") == "590100"
    assert is_budget_reply("[TEST] [BUD2027][410100] Budget 2027 template") is None      # our own sent mail
    assert is_budget_reply("[TEST] [BUD2027][420200] Reminder: budget 2027") is None
    assert is_budget_reply("RE: Candidature sur offre d'emploi") is None


def test_password_rules(cfg):
    assert credentials(cfg) == ("me@example.com", "abcdefghijklmnop")              # spaces removed
    with pytest.raises(ConfigError, match="app password"):
        credentials(dict(cfg, gmail_app_password="short"))


def test_saves_replies_marks_read_and_leaves_the_rest(cfg):
    box = FakeGmail([
        mail("Re: [TEST] [BUD2027][410100] Budget 2027 template", "BUD2027_410100_Usinage_5_axes.xlsx"),
        mail("[TEST] [BUD2027][410100] Budget 2027 template", "BUD2027_410100_Usinage_5_axes.xlsx"),
        mail("Re: [TEST] [BUD2027][490300] Budget 2027 template"),                      # forgot the file
        mail("Votre candidature"),
    ])
    results = collect_from_mailbox(box, cfg)
    assert [(r["cost_center"], r["status"]) for r in results] == [("410100", "saved"), ("490300", "failed")]
    assert (cfg["folders"]["returns"] / "BUD2027_410100_Usinage_5_axes.xlsx").exists()
    assert [m["seen"] for m in box.mails.values()] == [True, False, False, False]
    log = (cfg["folders"]["logs"] / "collect_log.csv").read_text(encoding="utf-8").splitlines()
    assert len(log) == 2 and ",saved," in log[0] and "no .xlsx attachment" in log[1]


def test_second_run_finds_nothing_new(cfg):
    box = FakeGmail([mail("Re: [BUD2027][410100] Budget", "BUD2027_410100_Usinage_5_axes.xlsx")])
    assert len(collect_from_mailbox(box, cfg)) == 1
    assert collect_from_mailbox(box, cfg) == []
    assert len(collect_from_mailbox(box, cfg, unread_only=False)) == 1                # --all


def test_password_from_the_robot_text_file(cfg, tmp_path):
    secret = tmp_path / "gmail_app_password.txt"
    secret.write_text("wxyz wxyz wxyz wxyz\n", encoding="utf-8")
    c = dict(cfg, gmail_app_password="", gmail_app_password_file=str(secret))
    assert credentials(c)[1] == "wxyzwxyzwxyzwxyz"
