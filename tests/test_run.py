"""Checks of run.py: which command each phase gets. Run from the repository root: python -m pytest tests"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import run  # noqa: E402


@pytest.fixture
def phase4(tmp_path):
    (tmp_path / "phase4" / "returns").mkdir(parents=True)
    return tmp_path


def test_rules_only_reaches_the_two_ai_phases():
    with_option = [p for p in run.NAMES if "--rules-only" in run.command(p, rules_only=True)]
    assert with_option == [5, 7]


def test_every_phase_module_exists():
    for phase in run.NAMES:
        module = run.command(phase)[0].replace(".", "/")
        folder = run.ROOT / f"phase{phase}"
        assert (folder / f"{module}.py").exists() or (folder / module / "__main__.py").exists()


def test_files_collected_by_the_robot_are_never_replaced(phase4):
    (phase4 / "phase4" / "config.json").write_text("{}")
    assert run.command(4, root=phase4)[1] == "demo"                    # nothing collected yet
    (phase4 / "phase4" / "returns" / "BUD2027_410100_x.xlsx").write_text("x")
    assert run.command(4, root=phase4)[1] == "report"


def test_without_config_the_demo_runs_again(phase4):
    (phase4 / "phase4" / "returns" / "BUD2027_410100_x.xlsx").write_text("x")
    assert run.command(4, root=phase4)[1] == "demo"


def test_stops_when_the_database_is_missing(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(run, "DB_PATH", tmp_path / "none.duckdb")
    assert run.main(["--from", "5"]) == 1
    assert "does not exist yet" in capsys.readouterr().out


def test_without_ollama_the_ai_reports_are_not_replaced(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(run, "ollama_is_running", lambda: False)
    monkeypatch.setattr(run, "run_module", lambda *a: pytest.fail("no phase may start"))
    assert run.main([]) == 1
    assert "--rules-only" in capsys.readouterr().out
