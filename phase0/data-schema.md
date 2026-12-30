# Helixa Aerospace: data schema (Phase 0, v0.1)

Companion to `reference-data.md`. Flow: SAP-style .txt extracts → DuckDB bronze → silver → gold.

## 1. Source extracts (bronze, one table per file, all columns as text)

| File | Content | Key fields |
|---|---|---|
| T001.txt | Company codes | BUKRS, BUTXT, WAERS |
| T001W.txt *(added)* | Plants | WERKS, NAME1, BUKRS |
| CSKS_CSKT.txt | Cost centers | KOKRS, KOSTL, DATBI, BUKRS, KOSAR, VERAK, KTEXT |
| SKA1_SKAT.txt | Accounts | KTOPL, SAKNR, TXT50, account type |
| MARA_MBEW.txt | Materials + valuation | MATNR, MTART, MEINS, BWKEY, STPRS, PEINH, WAERS |
| STKO_STPO.txt *(added)* | Bills of materials | MATNR (parent), IDNRK (component), MENGE, MEINS |
| CRHD.txt | Work centers | ARBPL, WERKS, KOSTL, rate, capacity |
| PLKO_PLPO.txt *(added)* | Routings | MATNR, VORNR, ARBPL, VGW01 (time/unit) |
| LFA1.txt *(added, shared with Smart AP)* | Suppliers | LIFNR, NAME1, LAND1, WAERS |
| AFKO_AFRU.txt | Production orders + confirmations | AUFNR, MATNR, WERKS, ARBPL, LMNGA, ISM01, BUDAT |
| MATDOC.txt | Stock movements | MBLNR, BWART (101/261), MATNR, WERKS, MENGE, DMBTR, BUDAT |
| ACDOCA.txt | Actuals journal | RBUKRS, GJAHR, POPER, RACCT, RCNTR, MATNR, LIFNR, HSL, WSL, RWCUR, KSL |
| ACDOCP.txt | Plan data | RBUKRS, GJAHR, POPER, RACCT, RCNTR, CATEGORY (version), HSL |
| TCURR.txt | FX rates | KURST (M avg, B budget, closing), FCURR, TCURR, GDATU, UKURS |

*(added)* = not in the brief's list. BOMs and routings are needed to compute driver-based standard costs; LFA1 is the join point with Smart AP.

## 2. Silver (typed and cleaned)

Same tables with: dates parsed from dd.mm.yyyy, amounts from `1.234,56-` to signed decimals, leading zeros stripped, duplicates removed, and anomalies written to `silver.dq_issues` (unknown cost center, bad period, duplicate document) instead of being dropped silently.

## 3. Gold (star schema)

```mermaid
erDiagram
    dim_company ||--o{ dim_plant : has
    dim_company ||--o{ dim_cost_center : owns
    dim_plant ||--o{ dim_work_center : contains
    dim_cost_center ||--o{ dim_work_center : "carries cost of"
    dim_material ||--o{ bridge_bom : "parent / component"
    dim_material ||--o{ bridge_routing : "routed on"
    dim_work_center ||--o{ bridge_routing : performs
    dim_program ||--o{ dim_material : groups

    dim_period ||--o{ fact_actuals : ""
    dim_company ||--o{ fact_actuals : ""
    dim_cost_center ||--o{ fact_actuals : ""
    dim_account ||--o{ fact_actuals : ""
    dim_material |o--o{ fact_actuals : ""
    dim_supplier |o--o{ fact_actuals : ""

    dim_period ||--o{ fact_budget : ""
    dim_cost_center ||--o{ fact_budget : ""
    dim_account ||--o{ fact_budget : ""
    dim_version ||--o{ fact_budget : ""

    dim_period ||--o{ fact_production : ""
    dim_material ||--o{ fact_production : ""
    dim_work_center ||--o{ fact_production : ""

    dim_period ||--o{ fact_stock_movement : ""
    dim_material ||--o{ fact_stock_movement : ""

    dim_period ||--o{ fact_fx_rate : ""

    fact_budget }o--|| drv_inputs : "computed from"
```

| Table | Grain | Source |
|---|---|---|
| dim_company | BUKRS | T001 |
| dim_plant | WERKS | T001W |
| dim_cost_center | KOSTL (valid version) | CSKS_CSKT |
| dim_account | SAKNR + reporting line (revenue, material, labour, overheads, FX) | SKA1_SKAT |
| dim_material | MATNR × plant, with std price | MARA_MBEW |
| dim_program | SL200, WB9, BJ7 | reference file |
| dim_work_center | ARBPL, with rate and capacity | CRHD |
| dim_supplier | LIFNR | LFA1 (Smart AP) |
| dim_period | GJAHR × POPER | generated |
| dim_version | ACT, BUD2026, BUD2027_V1, V2, FINAL, RF (reforecast) | generated |
| bridge_bom | parent × component | STKO_STPO |
| bridge_routing | material × work center | PLKO_PLPO |
| fact_actuals | company × period × account × cost center (× material, supplier) | ACDOCA |
| fact_budget | version × company × period × account × cost center | ACDOCP + loaded Excel templates |
| fact_production | order × work center × period: qty, actual hours | AFKO_AFRU |
| fact_stock_movement | material × period × movement type: qty, value | MATDOC |
| fact_fx_rate | period × rate type | TCURR |
| drv_inputs | driver × grain (volume, price, cycle time, rate, headcount…) | budget driver files |

## 4. Key rules

- **Currency:** store local (HSL) and group EUR (KSL). US01 converts at average rate for actuals, budget rate for plan; the FX variance is the gap between the two.
- **Sign:** SAP convention, costs positive, revenue negative; flip only in reporting views.
- **Cost center validity:** join on KOSTL with DATAB ≤ posting date ≤ DATBI.
- **Variance engine (Phase 6)** reads `fact_actuals`, `fact_budget`, `fact_production`, `bridge_bom`, `bridge_routing` to split variances into price, quantity, yield, hourly rate and FX.
- **Smart AP link:** ACDOCA lines from supplier invoices carry LIFNR, so the same invoice can be traced in both projects.
