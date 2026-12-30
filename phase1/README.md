# Phase 1: Helixa SAP export simulator

Generates 24 months (01.2025 to 12.2026) of fake SAP S/4HANA extracts for Helixa Aerospace
(FR01 EUR / US01 USD) from the Phase 0 reference data, with planted data-quality errors that
Phase 2 (DuckDB ingestion) must catch. Seeded: same inputs, same bytes.

## Run

```bash
pip install -r requirements.txt
python -m sap_simulator                    # reads ../phase0/reference-data, writes sap_exports/
python -m sap_simulator --suppliers my_LFA1.csv   # swap in the Smart AP supplier list
python -m pytest tests
```

## Folder layout

```
phase1/
  sap_simulator/
    config.py        simulation assumptions and business events (all tunable)
    generate.py      production, goods movements, actuals, plan, export
    anomalies.py     planted errors + manifest
    sap_format.py    SE16N/ALV formatting (and a reference reader)
  tests/             format, determinism, anomaly presence
  sap_exports/       generated .txt files + _manifest/
```

## Outputs (`sap_exports/`)

| File | Rows | Content |
|---|---|---|
| T001, T001W, CSKS_CSKT, SKA1_SKAT, MARA_MBEW, STKO_STPO, CRHD, PLKO_PLPO, LFA1 | small | Master data from Phase 0 |
| TCURR | 48 | Average (M), closing (C) and budget (P) EUR/USD rates |
| AFKO_AFRU | ~910 | 2 production orders per product per month, one confirmation per routing step (yield, scrap, machine hours) |
| MATDOC | ~1,080 | 101 receipts (purchases and finished goods), 261 issues to orders |
| ACDOCA | ~5,300 | Actuals journal, P&L accounts only |
| ACDOCP | ~1,590 | Plan BUD2026, driver-based at standard |
| _manifest/anomalies.csv | 27 | Every planted error with its record key and the check that should catch it |
| _manifest/business_events.csv | 6 | Real variances to find in Phase 6 (not errors) |

## SAP quirks reproduced

cp1252 encoding and CRLF; 4-line technical header then a blank line; every line starts with a tab
(empty first ALV column); dates `dd.mm.yyyy`, empty dates `00.00.0000`; amounts `1.234,56-`;
quantities with 3 decimals; accounts, cost centers, suppliers, documents and orders padded with
leading zeros; text fields padded with trailing spaces; TCURR dates stored inverted
(`99999999 - yyyymmdd`); supplier and billing lines start at DOCLN 000002 because the
customer/vendor line is filtered out of the P&L extract.

## Planted anomalies (27)

Duplicate supplier invoices (3), duplicate extract rows (3), unknown cost center 499999 (4),
FR01 posting on a US01 cost center (2), POPER ≠ month of BUDAT (3), special period 013 (1, info),
unknown account 699999 (1), revenue sign error (1), amount ×100 (2), missing cost center (2),
US01 KSL not converted to EUR (1), wrong component issued to an order (1), confirmation hours ×10 (1),
unknown work center (1), missing closing rate 09.2026 (1).

## Business events (real variances, not errors) => les événements opérationnels qui expliquent pourquoi les coûts réels ou le chiffre d'affaires s'écartent du budget.

Titanium +9% from 04.2026, FR-5AX cycle time +12% (07-10.2026), " hausse de MP"
one-off spindle overhaul 85 k EUR (10.2026), "une révision exceptionnelle de la broche d'une machine coûte 85 000 € en octobre 2026"
HX-1003 scrap 7% in 2026, "l'entreprise consomme des matières premières et des heures de production pour fabriquer des pièces qui ne peuvent pas être vendues."
BJ7 demand -20% from 05.2026 " par expemple la demande du produit BJ7 diminue de 20 % à partir de mai 2026"
2 unbudgeted FTE in 510100."par expemple le responsable d'un département a recruté deux personnes qui n'étaient pas prévues dans le budget."

## Modelling choices (guesses, see config.py)

- ACDOCA is a P&L-only extract, so documents do not balance("c'est un extrait analytique de compte de résultat"). XBLNR (invoice reference) is joined from BKPF so Phase 2 can find duplicate invoices.
- Raw material invoices post to 601000 on the logistics cost center with MATNR; 603100 holds the stock change at standard.
- Machine hours are charged to orders through 943000 ("c'est un numéro de compte utilisé pour le simulateur" ) at the plan rate (2026 = CRHD rate,2025 = rate / 1.025). Maintenance and methods are assessed to production on 944000.
- MBEW standard prices are the 2026 standards; 2025 purchase prices are 2% lower.( "hypothèse pour Prix standard et Prix réel d'achat")
- FR01 pays a 13th month in December. FR01 has small realised FX gains/losses.("En France, le 13ᵉ mois est une rémunération supplémentaire")
- to simplify ,Energy, rent, IT, travel and fees have no supplier: the placeholder LFA1 has none for them.

## Swapping the suppliers

Only `LFA1` changes. The supplier csv needs `LIFNR, NAME1, LAND1, WAERS, SUPPLIES, DEFAULT_ACCOUNT`.
`SUPPLIES` lists material numbers separated by `;`; service suppliers are matched on
`DEFAULT_ACCOUNT` (611000). A supplier is picked when its currency matches the company code;
when none matches, LIFNR stays empty.
