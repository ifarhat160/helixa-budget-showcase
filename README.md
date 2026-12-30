# Helixa Budget Challenger

**An end-to-end budget and performance cycle for a fictional aerospace plant, built like a management controller
would run it: SAP extracts, driver-based budget, automated campaign, a local AI that challenges the managers,
variance analysis, reforecast and a Power BI cockpit.**

`Python` `DuckDB` `pandera` `Excel (openpyxl)` `UiPath` `Ollama (qwen3:4b)` `Power BI` `pytest`

![Overview page of the Power BI cockpit](phase7/screenshots/page1_overview.png)

## The business case

**Helixa Aerospace** makes machined aircraft parts in two companies: **FR01** (France, EUR) and **US01** (USA, USD).
It has 19 cost centers and 10 work centers. The project follows its 2027 budget from the first SAP extract
to the June 2027 review, and answers the questions a CFO asks:

| Question | Answer from the project |
|---|---|
| What should the budget be? | A driver-based result of **1,237k EUR** (volumes x bill of materials x price, hours x rate) |
| What did the managers send back? | **919k EUR**: a net 317k EUR of extra costs |
| How much of that is justified? | After the AI challenge, the final budget is **1,218k EUR** |
| Where are we at the end of June 2027? | **524k EUR** vs 1,008k budgeted: **-483k EUR** |
| Why? | First cause: wing spar fitting HX-1101, 19% fewer units sold (**-271k EUR**) |
| Where will the year land? | **326k EUR** in the 6+6 reforecast, 892k EUR below budget |

## How it works

```mermaid
flowchart LR
    A["1. SAP simulator<br/>SE16N-style files"] --> B["2. Ingestion<br/>quality rules"]
    B --> DB[("DuckDB")]
    DB --> C["3. Driver-based budget<br/>19 Excel templates"]
    C --> D["4. UiPath robots<br/>send and collect by e-mail"]
    D --> E["5. AI challenger<br/>local LLM + rule checks"]
    E --> DB
    DB --> F["6. Variance engine<br/>and 6+6 reforecast"]
    F --> G["7. Power BI cockpit<br/>budget book, AI comment"]
```

| Phase | What it does | Details |
|---|---|---|
| 0 | Reference data: companies, cost centers, products, routings, rates, budget drivers | [phase0](phase0/reference-data.md) |
| 1 | Simulates 24 months of SAP S/4HANA extracts (ACDOCA, ACDOCP, MATDOC, AFKO/AFRU...) with real SAP formats and planted errors | [phase1](phase1/README.md) |
| 2 | Loads them into DuckDB (raw, cleaned, reporting) with quality rules and an HTML report | [phase2](phase2/README.md) |
| 3 | Builds the 2027 budget from drivers and generates one protected Excel template per cost center | [phase3](phase3/README.md) |
| 4 | UiPath robots e-mail the templates, collect the replies and prepare reminders; Python checks every returned file | [phase4](phase4/README.md) |
| 5 | A local AI reviews each changed line, asks the manager a question and proposes an amount | [phase5](phase5/README.md) |
| 6 | Splits budget vs actual into 13 causes, builds the bridge and the reforecast | [phase6](phase6/README.md) |
| 7 | Power BI cockpit, Excel budget book and a monthly comment written by the AI | [phase7](phase7/README.md) |

## Measured results

The simulators plant known errors, budget games and business events. An answer key is kept away from the
engines, so each one can be graded.

| What is tested | Result |
|---|---|
| SAP data errors caught by the quality rules | **27 / 27** |
| Budget games found by the AI challenger (padding, one-off put back, double count...) | **10 / 10** |
| Honest budget changes wrongly challenged | **0 / 3** |
| 2027 business events found by the variance engine | **9 / 9** |
| Budget to actual gap left unexplained | **less than 1 EUR** |

**How to read these scores.** All data is simulated, and I wrote the rules knowing which kinds of budget games
exist, so 10 / 10 shows that the method works, not how it would score on a real campaign. The rule checks alone
also find 10 / 10. The AI adds the reasoning and the question to the manager. On its own it named the right type
of game for 6 lines out of 12, so the final label comes from the rules. An event counts as found when the
engine is within 15% of the planted amount.

## The cockpit

**Variance bridge:** from budget to actual, cause by cause

![Variance bridge page](phase7/screenshots/page2_variance_bridge.png)

**Cost centers:** how the budget was built, and what the AI challenged

![Cost centers page](phase7/screenshots/page3_cost_centers.png)

**Operations:** machine efficiency, scrap and production

![Operations page](phase7/screenshots/page4_operations.png)

**Management comment:** written by the local AI, with the controller's proposed actions

![Management comment page](phase7/screenshots/page5_management_comment.png)

## Run it

You need Python 3.12 or later. Ollama is optional, and so are UiPath and Power BI.

```powershell
python -m pip install -r requirements.txt
python run.py                 # phases 1 to 7, with Ollama running
python run.py --rules-only    # the same without AI
python run.py --from 5        # restart at phase 5
python run.py --tests         # the test suites of phases 1 to 7
```

Without AI the whole run takes about 10 seconds. With `qwen3:4b` on a PC with 8 GB of RAM and no graphics card, the first
run takes several minutes, then the answers are cached. The run rebuilds the database, the Excel
templates and the reports, and sends no e-mail.

The Power BI file is not in this repository. The screenshots above show it on a plain background. The data it reads
(`phase7/powerbi_data`) and its model as code (`phase7/powerbi/helixa_model.tmdl`) are.

## Design choices

- **The AI never calculates.** Python does the arithmetic. The AI judges and writes, and every figure in its
  monthly comment must exist in the data. Otherwise the text is refused and a template takes over.
- **The AI is local.** Budget data never leaves the PC, and there is no API key or cost.
- **Variances add up.** The causes sum to the gap between budget and actual, per company and per month.
- **Robots move files, Python decides.** The UiPath robots only send and collect. The checks are in tested code.

## Limits and next steps

- The managers are simulated and accept every proposal of the challenger. A real campaign needs another round.
- The budget has no internal overhead allocation (account 944000) while the actuals do. Compare cost centers on
  primary costs only.
- The AI challenger should be tested on budget games its rules were not written for.

## Data

Helixa Aerospace, its suppliers and its figures are fictional. It is also the company of my Smart AP project
(supplier invoice processing).
