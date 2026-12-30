"""The challenger must never see the manager simulator's answers.

phase4/simulation_answer_key.csv tells which lines are biased. If the challenger
could read it, its score would mean nothing. Only evaluate.py (step 4) may open it.
"""
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1] / "helixa_challenger"
ALLOWED = {"evaluate.py"}


def test_only_evaluate_mentions_the_answer_key():
    offenders = [p.name for p in PACKAGE.glob("*.py")
                 if p.name not in ALLOWED and "answer_key" in p.read_text(encoding="utf-8")]
    assert offenders == [], f"these files mention the answer key: {offenders}"
