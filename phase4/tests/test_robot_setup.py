"""Step 3 tests: config.json, folders and the robot's send list."""
import json

import pandas as pd
import pytest

from helixa_returns.robot_setup import (ConfigError, build_send_list, cost_center_from_subject, load_config,
                                        prepare_folders)

ME = "me.test@example.com"     # any address works for the tests: nothing is sent


def write_config(tmp_path, **changes):
    cfg = {"test_mode": True, "test_recipient": ME, "subject_prefix": "[BUD2027]",
           "folders": {"outbox": "outbox", "returns": "returns", "simulated_returns": "sim", "logs": "logs"}}
    cfg.update(changes)
    path = tmp_path / "config.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    return path


def test_missing_config_explains_what_to_do(tmp_path):
    with pytest.raises(ConfigError, match="copy config.example.json"):
        load_config(tmp_path / "config.json")


def test_test_mode_needs_a_real_address(tmp_path):
    with pytest.raises(ConfigError, match="test_recipient"):
        load_config(write_config(tmp_path, test_recipient="your.address@gmail.com"))
    with pytest.raises(ConfigError, match="true or false"):
        load_config(write_config(tmp_path, test_mode="yes"))


def test_folders_are_created_next_to_the_config(tmp_path):
    cfg = load_config(write_config(tmp_path))
    prepare_folders(cfg)
    for name in ("outbox", "returns", "sim", "logs"):
        assert (tmp_path / name).is_dir()


def test_test_mode_sends_everything_to_me(budget_db, tmp_path):
    _, templates, _ = budget_db
    cfg = load_config(write_config(tmp_path))
    prepare_folders(cfg)
    send = build_send_list(cfg, template_dir=templates)
    assert len(send) == 19
    assert set(send.to) == {ME}
    assert send.subject.str.startswith("[TEST] [BUD2027][").all()
    assert all((tmp_path / "outbox" / p.split("\\")[-1].split("/")[-1]).exists() for p in send.attachment)
    again = pd.read_csv(tmp_path / "outbox" / "send_list.csv", dtype=str, encoding="utf-8-sig")
    assert len(again) == 19 and not again.body_html.str.contains("\n").any()   # one line per e-mail


def test_real_mode_only_uses_fictional_addresses(budget_db, tmp_path):
    _, templates, _ = budget_db
    cfg = load_config(write_config(tmp_path, test_mode=False, test_recipient=""))
    prepare_folders(cfg)
    send = build_send_list(cfg, template_dir=templates)
    assert send.to.str.endswith("@helixa.example").all()
    assert not send.subject.str.contains("TEST").any()


def test_cost_center_found_in_reply_subject():
    assert cost_center_from_subject("Re: [TEST] [BUD2027][410100] Budget 2027 template - Usinage") == "410100"
    assert cost_center_from_subject("RE: TR: [BUD2027][590100] Budget") == "590100"
    assert cost_center_from_subject("Lunch on Friday?") is None


def test_limit_for_a_first_try(budget_db, tmp_path):
    _, templates, _ = budget_db
    cfg = load_config(write_config(tmp_path))
    prepare_folders(cfg)
    send = build_send_list(cfg, template_dir=templates, limit=2)
    assert len(send) == 2 and len(list((tmp_path / "outbox").glob("BUD*.xlsx"))) == 2
