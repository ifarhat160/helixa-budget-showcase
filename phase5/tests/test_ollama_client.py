import json

import pytest

from helixa_challenger.ollama_client import (SMOKE_SCHEMA, OllamaBadAnswer, OllamaClient, OllamaModelMissing,
                                             OllamaUnavailable, load_settings, smoke_test, validate)
from helixa_challenger.paths import SETTINGS_PATH

GOOD = {"verdict": "challenge", "reason": "+35% with flat volumes", "question_to_manager": "Which visits?"}


def test_settings_file_is_read_and_overrides_win():
    s = load_settings()
    assert s["model"] == json.loads(SETTINGS_PATH.read_text())["model"]
    assert s["temperature"] == 0
    assert load_settings(model="llama3.2:3b")["model"] == "llama3.2:3b"
    assert load_settings(model=None)["model"] == s["model"]     # None = keep the file value


def test_validate_finds_wrong_shapes():
    assert validate(GOOD, SMOKE_SCHEMA) == []
    assert "missing 'reason'" in validate({"verdict": "accept", "question_to_manager": ""}, SMOKE_SCHEMA)[0]
    assert "not one of" in validate(dict(GOOD, verdict="maybe"), SMOKE_SCHEMA)[0]
    schema = {"type": "array", "items": {"type": "object", "properties": {"amount": {"type": "number"}}}}
    assert validate([{"amount": 3}], schema) == []
    assert "should be a number" in validate([{"amount": "3"}], schema)[0]


def test_model_names_with_and_without_tag(fake_client):
    client, _ = fake_client(models=["qwen3:4b", "mistral:latest"])
    assert client.has_model("qwen3:4b")
    assert client.has_model("mistral")              # mistral = mistral:latest
    assert not client.has_model("llama3.2:3b")


def test_check_explains_missing_model(fake_client):
    client, _ = fake_client(models=["llama3.2:3b"])
    with pytest.raises(OllamaModelMissing, match="ollama pull qwen3:4b"):
        client.check()


def test_ollama_down_gives_clear_error(fake_client):
    client, _ = fake_client(down=True)
    with pytest.raises(OllamaUnavailable):
        client.version()


def test_chat_json_sends_schema_and_fixed_settings(fake_client):
    client, fake = fake_client([GOOD])
    answer, info = client.chat_json("system", "user", SMOKE_SCHEMA)
    assert answer == GOOD and info["attempts"] == 1
    payload = fake.requests[-1][2]
    assert payload["format"] == SMOKE_SCHEMA and payload["stream"] is False
    assert payload["options"]["temperature"] == 0 and payload["options"]["seed"] == 42
    assert payload["think"] is False


def test_bad_answer_is_retried_once_then_accepted(fake_client):
    client, fake = fake_client(["not json at all", GOOD])
    answer, info = client.chat_json("system", "user", SMOKE_SCHEMA)
    assert answer == GOOD and info["attempts"] == 2
    retry_messages = fake.requests[-1][2]["messages"]
    assert "rejected" in retry_messages[-1]["content"]


def test_bad_answer_twice_raises(fake_client):
    client, _ = fake_client([{"verdict": "maybe"}, {"verdict": "maybe"}])
    with pytest.raises(OllamaBadAnswer, match="not one of"):
        client.chat_json("system", "user", SMOKE_SCHEMA)


def test_model_without_thinking_mode_still_works(fake_client):
    client, fake = fake_client([GOOD, GOOD], think_error=True)
    client.chat_json("s", "u", SMOKE_SCHEMA)
    client.chat_json("s", "u", SMOKE_SCHEMA)
    chats = [p for m, path, p in fake.requests if path == "/api/chat"]
    assert "think" in chats[0] and "think" not in chats[1] and "think" not in chats[2]


def test_smoke_test_runs_end_to_end(fake_client, capsys):
    client, _ = fake_client([GOOD])
    smoke_test(client)
    out = capsys.readouterr().out
    assert "1/3" in out and "challenge" in out


def test_real_transport_reports_ollama_off():
    # port 9 (discard) on localhost: nothing listens there, like Ollama switched off
    client = OllamaClient(load_settings(ollama_url="http://127.0.0.1:9", timeout_seconds=3))
    with pytest.raises(OllamaUnavailable, match="Ollama"):
        client.version()
