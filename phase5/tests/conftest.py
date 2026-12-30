"""Shared test setup for Phase 5.

The tests never need a real Ollama: FakeOllama plays the server and returns
answers we choose, so the tests run in a second on any PC (and on GitHub).

They never touch your real helixa.duckdb either: v1_db rebuilds a fresh database
in a temporary folder with the Phase 2, 3 and 4 code (actuals, driver budget,
19 templates, the simulated managers' returns, read-back into BUD2027_V1).
"""
import json
import shutil
import sys
from pathlib import Path

import pytest

PHASE5 = Path(__file__).resolve().parents[1]
ROOT = PHASE5.parent
for folder in (PHASE5, ROOT / "phase2"):
    sys.path.insert(0, str(folder))

from helixa_challenger.ollama_client import OllamaClient, load_settings   # noqa: E402  (also sets phase3/4 paths)


@pytest.fixture(scope="session")
def v1_db_master(tmp_path_factory):
    """Phases 2-4 in a temporary folder. Built once per test run (about 20 seconds)."""
    from helixa_budget.driver_budget import build_driver_budget
    from helixa_budget.drivers import load_drivers
    from helixa_budget.excel_templates import build_templates
    from helixa_budget.production_plan import build_production_plan
    from helixa_ingest.build_cleaned import build_cleaned
    from helixa_ingest.build_reporting import build_reporting
    from helixa_ingest.load_raw import load_raw
    from helixa_returns.manager_simulator import simulate
    from helixa_returns.read_returns import load_returns

    base = tmp_path_factory.mktemp("phase5")
    db = base / "test.duckdb"
    for step in (load_raw, build_cleaned, build_reporting, load_drivers, build_production_plan, build_driver_budget):
        step(db_path=db)
    templates = base / "templates"
    build_templates(db_path=db, out_dir=templates)
    returns = base / "returns"
    simulate(template_dir=templates, out_dir=returns, key_path=base / "key.csv", db_path=db)
    load_returns(returns_dir=returns, db_path=db)
    return db


@pytest.fixture
def v1_db(v1_db_master, tmp_path):
    """A fresh copy of that database for one test."""
    copy = tmp_path / "test.duckdb"
    shutil.copy(v1_db_master, copy)
    return copy


class FakeOllama:
    """A pretend Ollama server: a list of chat answers to give back, one per question."""

    def __init__(self, answers=(), models=("qwen3:4b", "llama3.2:3b"), think_error=False, down=False):
        self.answers = list(answers)
        self.models = list(models)
        self.think_error = think_error
        self.down = down
        self.requests = []

    def __call__(self, method, path, payload=None):
        from helixa_challenger.ollama_client import OllamaError, OllamaUnavailable
        self.requests.append((method, path, dict(payload) if payload else payload))
        if self.down:
            raise OllamaUnavailable("cannot reach Ollama (fake)")
        if path == "/api/version":
            return {"version": "0.0-fake"}
        if path == "/api/tags":
            return {"models": [{"name": m} for m in self.models]}
        if path == "/api/chat":
            if self.think_error and "think" in payload:
                raise OllamaError('HTTP 400: "llama3.2:3b" does not support thinking')
            answer = self.answers.pop(0)
            content = answer if isinstance(answer, str) else json.dumps(answer)
            return {"message": {"role": "assistant", "content": content}, "eval_count": 42}
        raise AssertionError(f"unexpected call {method} {path}")


@pytest.fixture
def fake_client():
    """Returns a function: make(answers=[...], **fake_options) -> (client, fake)."""
    def make(answers=(), settings_path=None, **options):
        fake = FakeOllama(answers, **options)
        return OllamaClient(load_settings(settings_path), transport=fake), fake
    return make


@pytest.fixture
def answer_key(v1_db_master):
    """The simulator's answer key of that same campaign (only evaluate.py may read it)."""
    return v1_db_master.parent / "key.csv"
