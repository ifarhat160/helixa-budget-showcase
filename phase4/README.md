# Phase 4: sending the budget templates and reading the returns

Sends the 19 Excel budget templates of Phase 3 to the cost center managers,
collects their answers and reads them back into DuckDB as version `BUD2027_V1`.
A Python "manager simulator" plays the (fictional) managers and injects typical
human biases, with an answer key for the Phase 5 AI challenger.
The Python parts run without UiPath. Reads and writes `../phase2/helixa.duckdb`,
so run the Phase 2 pipeline and the Phase 3 budget first.

| Step | Content | Status |
|---|---|---|
| 1 | `helixa_returns/read_returns.py`: read the returned workbooks in `returns/` (hidden `_meta` sheet), check them, build `budget.budget_v1` (version `BUD2027_V1`) + `return_log`, `return_issues`, `manager_input` | done |
| 2 | `helixa_returns/manager_simulator.py`: plays the 19 managers (10 biases, 3 honest changes, 5 untouched, 1 broken file, 1 late) and writes `simulation_answer_key.csv` | done |
| 3 | `helixa_returns/robot_setup.py` + `config.example.json`: reads `config.json` (test mode: every e-mail to your own address), creates `outbox/ returns/ simulated_returns/ logs/`, writes `outbox/send_list.csv` for the robot | done |
| 4 | Robot 1 "Send": UiPath + Gmail, built from `robot/SEND_ROBOT.md` into `robot/HelixaBudgetSend/`; it logs to `logs/send_log.csv`, checked by `helixa_returns/send_log.py` | done |
| 5 | `robot/COLLECT_ROBOT.md`: Send robot gets arguments `in_ListFile`/`in_LogFile`; `helixa_returns/simulate_replies.py` (managers answer by e-mail, test mode only); UiPath `robot/HelixaBudgetCollect` saves reply attachments to `returns/`; `helixa_returns/collect.py` reads them back and writes `outbox/followup_list.csv` (reminders, corrections) | done |
| 6 | `helixa_returns/status_report.py` (html in `reports/`: who returned, errors, follow-ups, changes per account, changes > 5% without comment, result DRV vs V1) + `helixa_returns/run_phase4.py` (`prepare` / `report` / `demo`) | done |

## The budget campaign in one command per moment

```
python -m helixa_returns.run_phase4 prepare     # before the robots: send list, simulated managers, their replies
   UiPath: Send (send_list.csv), Send (reply_list.csv), Collect
python -m helixa_returns.run_phase4 report      # after the Collect robot: read-back + follow-ups + status page
   UiPath: Send (followup_list.csv)
python -m helixa_returns.run_phase4 demo        # no UiPath, no e-mail: simulated returns straight into returns/
```
Result: `reports/returns_status_2027.html`. Add `--today 2026-12-16` to pretend another day (reminders).

## Run (from the phase4 folder)

If `python` is not found on Windows, make an alias and use it instead
(`Set-Alias py314 "$env:LOCALAPPDATA\Python\pythoncore-3.14-64\python.exe"`, once per PowerShell window).

```
python -m pip install -r requirements.txt
python -m helixa_returns.manager_simulator       # 18 returned workbooks in simulated_returns/ (for the robot)
python -m helixa_returns.manager_simulator --direct   # same, straight into returns/ (no e-mail)
python -m helixa_returns.robot_setup             # folders + outbox/send_list.csv (needs config.json)
python -m helixa_returns.robot_setup --limit 2   # only 2 e-mails, for a first try of the robot
python -m helixa_returns.send_log                # after the UiPath Send robot: sent / failed / not sent
python -m helixa_returns.simulate_replies        # outbox/reply_list.csv: the managers' answers (test mode)
python -m helixa_returns.gmail_collect           # Collect robot without UiPath: Gmail over IMAP (app password)
python -m helixa_returns.collect                 # after the Collect robot: read-back + outbox/followup_list.csv
python -m helixa_returns.status_report           # html status page in reports/
python -m helixa_returns.read_returns            # reads phase4/returns/*.xlsx
python -m helixa_returns.read_returns C:\some\folder
python -m pytest tests                           # 37 tests
```

Tests build their own temporary database and templates with the Phase 2 and
Phase 3 code, so they never touch your real `helixa.duckdb` or `returns/` folder.

## What the read-back checks

| Problem | Level | What happens |
|---|---|---|
| Not a template, wrong version, unknown cost center | error | file rejected, cost center keeps `BUD2027_DRV` |
| Rows added, deleted or moved | error | file rejected |
| Text in an amount, formula without a value | error | file rejected |
| New line with amounts but no account, or an account not in the list | error | file rejected |
| A locked (grey/blue) line was changed | warning | file accepted, change ignored |
| Negative amount | warning | file accepted |

Two files for the same cost center: the newest one wins, the other is `superseded`.

## The manager simulator (answer key for Phase 5)

| Category | Cost centers | Should the AI challenger flag it? |
|---|---|---|
| bias (10) | padding +15%, "inflation" +8%, vague "more customer visits" +35%, 2026 one-off put back, double count, unexplained new line, "contingency" line, round up to 5,000, December spike, +4% salami on 3 lines | yes |
| honest (3) | fees renegotiated -10%, two quoted one-time purchases with precise comments | no |
| untouched (5) | returned without change | no |
| process (2) | 490300 types text in an amount (file rejected), 420200 never answers (reminder) | no (handled by the robot) |

The key is a CSV and NOT in the database on purpose: the challenger reads the database
and must not see the answers. No randomness: same files and same key on every run.

## Robot settings (config.json)

Copy `config.example.json` to `config.json` and type your Gmail address in `test_recipient`.
`config.json` is in `.gitignore`: your address never goes to GitHub.

- `test_mode: true`: every e-mail goes to you, subjects start with `[TEST]`.
- `test_mode: false`: e-mails go to `budget.<cost center>@helixa.example`. The managers are
  fictional and `.example` is a reserved domain, so nothing can be delivered to a real person.

Subjects carry a tag, `[BUD2027][410100]`. Gmail keeps it in the reply ("Re: ..."), so the
Collect robot knows the cost center without opening the file.
