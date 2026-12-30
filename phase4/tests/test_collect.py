"""Step 5 tests: simulated replies, read-back after the Collect robot, reminders and corrections."""
import json
from datetime import date

import pandas as pd
import pytest

from helixa_returns.collect import collect
from helixa_returns.manager_simulator import simulate
from helixa_returns.robot_setup import ConfigError, load_config, prepare_folders
from helixa_returns.simulate_replies import build_reply_list

ME = "me.test@example.com"


@pytest.fixture
def setup(workspace, tmp_path):
    """config.json in a temp folder, simulated returns written, returns/ = what the Collect robot saved."""
    db, templates, _, _ = workspace
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"test_mode": True, "test_recipient": ME, "reply_days_before_reminder": 2}),
                    encoding="utf-8")
    cfg = load_config(path)
    prepare_folders(cfg)
    simulate(template_dir=templates, out_dir=cfg["folders"]["simulated_returns"],
             key_path=tmp_path / "key.csv", db_path=db)
    return cfg, db, templates


def robot_saves_attachments(cfg):
    """What the UiPath Collect robot does: copy the attachments of the replies into returns/."""
    for f in cfg["folders"]["simulated_returns"].glob("BUD*.xlsx"):
        (cfg["folders"]["returns"] / f.name).write_bytes(f.read_bytes())


def test_reply_list_one_reply_per_simulated_file(setup):
    cfg, _, templates = setup
    replies = build_reply_list(cfg, template_dir=templates)
    assert len(replies) == 18                                   # 19 managers, 420200 never answers
    assert set(replies.to) == {ME}
    assert replies.subject.str.startswith("Re: [TEST] [BUD2027][").all()
    saved = pd.read_csv(cfg["folders"]["outbox"] / "reply_list.csv", dtype=str, encoding="utf-8-sig")
    assert len(saved) == 18


def test_no_simulated_replies_outside_test_mode(setup):
    cfg = dict(setup[0], test_mode=False)
    with pytest.raises(ConfigError):
        build_reply_list(cfg, template_dir=setup[2])


def test_collect_finds_one_correction_and_one_reminder(setup):
    cfg, db, templates = setup
    robot_saves_attachments(cfg)
    log, fu = collect(cfg, db_path=db, template_dir=templates, today=date(2026, 12, 16))
    assert (log.status == "accepted").sum() == 17
    kinds = dict(zip(fu.cost_center, fu.kind))
    assert kinds == {"490300": "correction", "420200": "reminder"}
    correction = fu[fu.kind == "correction"].iloc[0]
    assert "not a number" in correction.body_html and correction.attachment.endswith(".xlsx")
    assert (cfg["folders"]["outbox"] / "followup_list.csv").exists()


def test_no_reminder_too_early_late_after_deadline(setup):
    cfg, db, templates = setup
    robot_saves_attachments(cfg)
    _, early = collect(cfg, db_path=db, template_dir=templates, today=date(2026, 12, 10))
    assert early.kind.tolist() == ["correction"]               # reminders only 2 days before the deadline
    _, late = collect(cfg, db_path=db, template_dir=templates, today=date(2026, 12, 21))
    assert "LATE" in late.loc[late.cost_center == "420200", "subject"].iloc[0]


def test_not_followed_up_twice_the_same_day(setup):
    cfg, db, templates = setup
    robot_saves_attachments(cfg)
    (cfg["folders"]["logs"] / "followup_log.csv").write_text(
        f"2026-12-16 09:00:00,420200,{ME},sent,\n2026-12-16 09:00:03,490300,{ME},failed,timeout\n", encoding="utf-8")
    _, fu = collect(cfg, db_path=db, template_dir=templates, today=date(2026, 12, 16))
    assert fu.cost_center.tolist() == ["490300"]               # 420200 done today, 490300 failed -> again
