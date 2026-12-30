# Phase 5: the AI budget challenger (Ollama, local)

Reads the managers' returns (`BUD2027_V1`, Phase 4) and challenges them like a
management controller: "why +35% on travel?", "isn't this the 2026 overhaul coming
back?". The AI model runs on your own PC with [Ollama](https://ollama.com): no data
leaves the PC, no API key, no cost.

**Rule:** the challenger never sees `phase4/simulation_answer_key.csv`. Only
`evaluate.py` (step 4) opens it, to score the challenger. A test checks this.

| Step | Content | Status |
|---|---|---|
| 1 | Install Ollama + model, `helixa_challenger/ollama_client.py` (talks to Ollama, forces JSON answers, checks them, retries once) + smoke test | done |
| 2 | `evidence.py` + `rules.py`: facts per changed budget line (DRV vs V1, comment, 2025/2026 actuals, one-offs, parameters) and 12 rule checks -> `budget.challenge_evidence`, `budget.challenge_rule_flags` | done |
| 3 | `challenger.py`: prompt, JSON answer (verdict, bias type, severity, reason, question, accepted amount), cache in `llm_cache/`, rules fallback -> `budget.challenge_findings` | done |
| 4 | `evaluate.py`: score the AI and the rules against the answer key (target: 9 of 10 games found, no false alarm) -> `reports/challenger_scorecard.csv` + `challenger_summary.csv` (never in the database). Labels: the strongest rule check names the game, the AI's own label is kept in `ai_bias_type` | done |
| 5 | `challenge_report.py`: `reports/challenge_report_2027.html` + `outbox/challenge_list.csv` (one e-mail per challenged cost center, tag `[CHAL2027]`) + `outbox/challenges/CHAL2027_<cc>.xlsx` (questions, yellow answer column) for the Phase 4 Send robot | done |
| 6 | `run_phase5.py`: the whole Phase 5 in one command | done |

## The rule checks (step 2)

Before any AI, `rules.py` runs the checks a controller does by eye, on every line the
manager changed. Each flag has a level; the line's score is high 3, medium 2, mitigating -2.
Score 2 or more = suspicious by the rules.

| Rule | Level | Catches |
|---|---|---|
| NEW_LINE_NO_COMMENT | high | new line with money and no explanation |
| CONTINGENCY_WORD | high | "contingency", "buffer", "reserve"... |
| DUPLICATE_LINE | high | new line with the same 12 amounts as another line |
| ONE_OFF_BACK | high | a 2026 one-off, removed by the driver budget, put back |
| ABOVE_INFLATION | high | "inflation" as reason, but more than parameter + 1 point |
| DECEMBER_SPIKE | high | a big part of the year added in December |
| BIG_INCREASE | medium (high > 25%) | more than +10% vs the driver proposal |
| NO_COMMENT | medium | more than +5%, no comment |
| VAGUE_COMMENT | medium | an increase with a comment without number or reference |
| ROUNDED_UP | medium | every month rounded up to whole thousands |
| SALAMI | medium | 3+ lines each raised 2-6%, no comment |
| DOCUMENTED | mitigating | comment with a quote, contract, date or reference |

The AI (step 3) reads these flags as hints and makes the final call, with a question for the manager.

## Model choice (PC with 8 GB RAM, no graphics card)

| Model | Download | Use |
|---|---|---|
| `qwen3:4b` | about 2.5 GB | default (in `ollama_settings.json`), good at reasoning and JSON. Its "thinking" mode is switched off (`"think": false`) to stay fast. |
| `llama3.2:3b` | about 2 GB | fallback if qwen3:4b is too slow or runs out of memory |

On a CPU-only PC expect roughly 5 to 10 words per second. Close Chrome and UiPath
Studio while the challenger runs, they also need memory.

## Settings: `ollama_settings.json`

`model` (which model), `temperature: 0` and `seed: 42` (same question = same answer),
`num_ctx: 4096` (how much text the model reads at once), `timeout_seconds`.
No password or personal data in it, so it is committed to GitHub.

## The whole Phase 5 in one command

```
python -m helixa_challenger.run_phase5                  # evidence -> AI challenger -> score -> report + e-mails
python -m helixa_challenger.run_phase5 --rules-only     # same without Ollama
python -m helixa_challenger.run_phase5 --deadline 2027-01-08 --no-mails
```
Then UiPath: the Phase 4 Send robot, with arguments
`in_ListFile = ...\phase5\outbox\challenge_list.csv` and `in_LogFile = ...\phase5\logs\challenge_log.csv`.
E-mails follow `phase4/config.json` (test mode: all to you). The tag `[CHAL2027]` keeps the managers'
answers away from the Collect robot, which only picks up `[BUD2027]` replies.

## Run step by step (from the phase5 folder)

If `python` is not found on Windows, make an alias and use it instead
(`Set-Alias py314 "$env:LOCALAPPDATA\Python\pythoncore-3.14-64\python.exe"`, once per PowerShell window).

```
python -m pip install -r requirements.txt
python -m pytest tests                                  # 49 tests, no Ollama needed (fake server); builds its own temp database
python -m helixa_challenger.ollama_client               # smoke test with the real Ollama
python -m helixa_challenger.ollama_client --model llama3.2:3b
python -m helixa_challenger.evidence                    # step 2: evidence pack + rule checks (needs Phase 4 done)
python -m helixa_challenger.evidence --show 420300-625100-n1   # the full text the AI will read for one line
python -m helixa_challenger.challenger                  # step 3: the AI challenges every changed line (~30 s a line)
python -m helixa_challenger.challenger --only 420300-625100-n1   # one line only
python -m helixa_challenger.challenger --rules-only     # no AI, the rule checks decide
python -m helixa_challenger.challenger --refresh        # ask the model again (ignore llm_cache/)
python -m helixa_challenger.evaluate                    # step 4: score vs phase4/simulation_answer_key.csv
python -m helixa_challenger.challenge_report            # step 5: html report + outbox/challenge_list.csv
ollama list                                             # installed models
ollama ps                                               # model in memory, how much RAM
```
