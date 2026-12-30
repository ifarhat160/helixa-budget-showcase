"""The variance engine must find the 2027 events WITHOUT looking at the answers.

Only simulate_2027.py (writes the key), evaluate.py (grades the engine, step 4) and
run_phase6.py (only hands the path to evaluate) may mention it. Same rule as the Phase 5 challenger.
"""
from pathlib import Path

ALLOWED = {"simulate_2027.py", "evaluate.py", "run_phase6.py"}


def test_only_simulator_and_evaluate_know_the_answer_key():
    package = Path(__file__).resolve().parents[1] / "helixa_variance"
    offenders = [p.name for p in package.glob("*.py")
                 if p.name not in ALLOWED and "answer_key" in p.read_text(encoding="utf-8").lower()]
    assert offenders == []


def test_engine_modules_do_not_import_the_simulator_key_path():
    package = Path(__file__).resolve().parents[1] / "helixa_variance"
    for name in ("variance.py", "bridge.py", "reforecast.py", "variance_report.py"):
        text = (package / name).read_text(encoding="utf-8")
        assert "ANSWER_KEY" not in text and "simulate_2027" not in text, name
