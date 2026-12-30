# Helixa Aerospace: reference data (Phase 0, v0.1)

Project: helixa-budget-challenger. Same fictional company as Smart AP (supplier invoices).
**(G)** = an assumption made for this project.

## 1. Time frame

| Item | Value |
|---|---|
| Actuals (ACDOCA, AFRU, MATDOC) | 24 months, 01.2025 to 12.2026 |
| Plan N-1 (ACDOCP version 0) | Budget 2026 |
| Budget being built | Budget 2027 (V1 → V2 → final) |
| Fiscal year | Calendar year, 12 periods (POPER 001–012) |

## 2. Organisation

| Object | SAP key | FR | US |
|---|---|---|---|
| Company code (T001-BUKRS) | BUKRS | FR01 Helixa Aerospace SAS, EUR | US01 Helixa Aerospace Inc., USD |
| Plant (T001W-WERKS) | WERKS | FR10 Toulouse (G) | US10 Wichita, Kansas (G) |
| Controlling area | KOKRS | HX00, currency EUR (group) | HX00 |
| Chart of accounts | KTOPL | HXCA (shared) | HXCA |
| Headcount | | ~72 FTE (G) | ~41 FTE (G) |
| Activity | | Tier-2 precision machined aerostructure parts and sub-assemblies (G) | same |

## 3. Programs and products (G)

Programs are fictional aircraft (no real OEM names): **SL200** single-aisle airliner, **WB9** wide-body, **BJ7** business jet.

| Material (MATNR) | Type | Description | Plant | Program | Volume / month | Selling price | Main raw material |
|---|---|---|---|---|---|---|---|
| HX-1001 | FERT | Wing-to-pylon bracket, titanium | FR10 | SL200 | 140 | 1,650 EUR | Ti-6Al-4V bar |
| HX-1002 | FERT | Fuselage frame fitting | FR10 | SL200 | 400 | 720 EUR | Al 7050 plate |
| HX-1003 | FERT | Actuator housing | FR10 | WB9 | 60 | 1,750 EUR | Inconel 718 bar |
| HX-1004 | FERT | Landing-gear door hinge assembly | FR10 | WB9 | 90 | 1,050 EUR | HX-2001 ×2 + fasteners |
| HX-2001 | HALB | Hinge arm (sub-part of HX-1004) | FR10 | WB9 | 180 | n/a | Al 2024 plate |
| HX-1101 | FERT | Wing spar fitting | US10 | BJ7 | 250 | 1,050 USD | Al 7050 plate |
| HX-1102 | FERT | Seat track segment, titanium | US10 | SL200 | 300 | 780 USD | Ti-6Al-4V bar |

Resulting revenue: FR01 about 8.6 M EUR/year, US01 about 6.0 M USD/year.

## 4. Raw materials and purchased items (G)

Standard price (MBEW-STPRS) per PEINH = 1 unit unless stated.

| Material | Type | Description | UoM | Std price FR10 | Std price US10 | Likely supplier (placeholder) |
|---|---|---|---|---|---|---|
| RM-TI64-BAR | ROH | Ti-6Al-4V bar | KG | 38.00 EUR | 42.00 USD | Alpine Titane SA |
| RM-AL7050-PL | ROH | Al 7050-T7451 plate | KG | 9.50 EUR | 10.50 USD | Nordal Aluminium |
| RM-AL2024-PL | ROH | Al 2024-T351 plate | KG | 7.00 EUR | n/a | Nordal Aluminium |
| RM-IN718-BAR | ROH | Inconel 718 bar | KG | 55.00 EUR | n/a | Ferrox Alloys |
| PP-FAST-KIT | ROH | Fastener kit (hinge assembly) | EA | 85.00 EUR | n/a | Fixavia Fasteners |
| CS-TOOLS | HIBE | Carbide cutting tools (expensed) | EA | 120.00 EUR | 130.00 USD | Carbitec Tools |
| CS-CHEM | HIBE | Anodising / passivation chemicals | L | 14.00 EUR | 15.00 USD | Chemisurf |

Subcontracting (no material master, posted to account 611000): heat treatment, external NDT. Placeholder supplier: ThermoTreat.
**These suppliers are invented. They can be swapped for another list.**

## 5. Bills of materials (G)

Quantities per 1 finished unit, including a scrap allowance. Buy-to-fly ratio is typical of machining from solid.

| Parent | Component | Qty | UoM | Note |
|---|---|---|---|---|
| HX-1001 | RM-TI64-BAR | 9.0 | KG | finished part ~1.2 kg |
| HX-1002 | RM-AL7050-PL | 14.0 | KG | |
| HX-1003 | RM-IN718-BAR | 6.0 | KG | |
| HX-1004 | HX-2001 | 2 | EA | |
| HX-1004 | PP-FAST-KIT | 1 | EA | |
| HX-2001 | RM-AL2024-PL | 4.5 | KG | |
| HX-1101 | RM-AL7050-PL | 18.0 | KG | |
| HX-1102 | RM-TI64-BAR | 5.0 | KG | |

## 6. Work centers and hourly rates (CRHD) (G)

| Work center | Plant | Description | Machines | Cost center | Rate |
|---|---|---|---|---|---|
| FR-5AX | FR10 | 5-axis machining | 6 | 410100 | 145 EUR/h |
| FR-3AX | FR10 | 3-axis machining | 2 | 410200 | 95 EUR/h |
| FR-TRN | FR10 | CNC turning | 1 | 410200 | 105 EUR/h |
| FR-SURF | FR10 | Surface treatment line | 1 | 410300 | 85 EUR/h |
| FR-NDT | FR10 | Penetrant / ultrasonic inspection | 2 | 420200 | 110 EUR/h |
| FR-ASSY | FR10 | Assembly benches | 3 | 410400 | 70 EUR/h |
| US-5AX | US10 | 5-axis machining | 3 | 510100 | 160 USD/h |
| US-3AX | US10 | 3-axis machining | 2 | 510200 | 105 USD/h |
| US-SURF | US10 | Surface treatment line | 1 | 510300 | 90 USD/h |
| US-NDT | US10 | Inspection | 1 | 520200 | 120 USD/h |

Capacity: 2 shifts, ~320 h/machine/month, 80% target efficiency.

## 7. Routings: cycle times in hours per unit (G)

| Product | 5AX | 3AX | TRN | SURF | NDT | ASSY |
|---|---|---|---|---|---|---|
| HX-1001 | 3.5 | | | 0.3 | 0.4 | 0.5 |
| HX-1002 | 2.0 | | | 0.4 | 0.2 | |
| HX-1003 | 2.0 | | 2.5 | | 0.5 | |
| HX-2001 | | 1.2 | | 0.2 | | |
| HX-1004 | | | | | 0.3 | 1.5 |
| HX-1101 | 2.8 | | | 0.5 | 0.3 | |
| HX-1102 | | 1.6 | | | 0.2 | |

Check: FR-5AX load ≈ 1,410 h/month for 6 machines (~73% of capacity), which leaves room for a capacity-variance story.

## 8. Cost centers (CSKS/CSKT)

Codes are 6 digits; extracts pad them to 10 (0000410100). Category: P = production, S = service, A = admin.

| KOSTL | BUKRS | Name | Cat. | Owner role (for templates and emails) |
|---|---|---|---|---|
| 410100 | FR01 | Usinage 5 axes | P | Responsable atelier usinage |
| 410200 | FR01 | Usinage 3 axes et tournage | P | Responsable atelier usinage |
| 410300 | FR01 | Traitement de surface | P | Responsable traitement de surface |
| 410400 | FR01 | Assemblage | P | Responsable assemblage |
| 420100 | FR01 | Maintenance | S | Responsable maintenance |
| 420200 | FR01 | Qualité et CND | S | Responsable qualité |
| 420300 | FR01 | Méthodes / industrialisation | S | Responsable méthodes |
| 430100 | FR01 | Logistique et magasin | S | Responsable logistique |
| 490100 | FR01 | Direction usine | A | Directeur d'usine |
| 490200 | FR01 | Finance et contrôle de gestion | A | DAF |
| 490300 | FR01 | Ressources humaines | A | RRH |
| 490400 | FR01 | Informatique | A | Responsable IT |
| 510100 | US01 | Machining 5-axis | P | Machining manager |
| 510200 | US01 | Machining 3-axis | P | Machining manager |
| 510300 | US01 | Surface treatment | P | Surface treatment lead |
| 520100 | US01 | Maintenance | S | Maintenance manager |
| 520200 | US01 | Quality and NDT | S | Quality manager |
| 530100 | US01 | Logistics and warehouse | S | Logistics manager |
| 590100 | US01 | Plant management and finance | A | Plant controller |

That gives 19 Excel budget templates, one per cost center. Planned anomaly: postings on 499999, which is not in CSKS.

## 9. Chart of accounts HXCA (SKA1/SKAT)

French PCG-style numbers, padded to 10 digits in extracts (0000611000). Supplier invoices from Smart AP would post to the accounts marked AP.

| Account | Name | Type | AP |
|---|---|---|---|
| 701000 | Sales of finished goods | Revenue | |
| 706000 | Services sold (repairs, NRE) | Revenue | |
| 601000 | Raw material purchases | Primary cost | ✓ |
| 602100 | Consumables (tools, chemicals) | Primary cost | ✓ |
| 603100 | Change in raw material stock | Primary cost | |
| 606100 | Energy (electricity, gas) | Primary cost | ✓ |
| 606300 | Small equipment | Primary cost | ✓ |
| 611000 | Subcontracting (heat treatment, NDT) | Primary cost | ✓ |
| 613200 | Rent | Primary cost | ✓ |
| 615200 | Maintenance and repairs | Primary cost | ✓ |
| 622600 | Fees and consulting | Primary cost | ✓ |
| 625100 | Travel | Primary cost | ✓ |
| 626000 | Telecom and IT services | Primary cost | ✓ |
| 641000 | Salaries | Primary cost | |
| 645000 | Social charges | Primary cost | |
| 681100 | Depreciation | Primary cost | |
| 666000 | FX losses | Financial | |
| 766000 | FX gains | Financial | |
| 943000 | Activity allocation (machine hours) | Secondary cost | |
| 944000 | Overhead assessment | Secondary cost | |

## 10. Budget drivers

| Driver | Grain | Value | Feeds |
|---|---|---|---|
| Sales volume | product × month | section 3, ±10% seasonality, August -40% in FR (G) | revenue, material, hours |
| BOM quantity | product × component | section 5 | 601000 |
| Material price | material × year | section 4, +3% for 2027 (G) | 601000, purchase price variance |
| Cycle time | product × work center | section 7 | machine hours, efficiency variance |
| Hourly rate | work center × year | section 6, +2.5% for 2027 (G) | 943000, rate variance |
| Scrap rate | product | 3% (G) | yield variance |
| Headcount | cost center × month | FR ~72, US ~41 FTE (G) | 641000 |
| Average salary | company | FR 42k EUR gross, US 62k USD (G) | 641000 |
| Social charge rate | company | FR 45%, US 25% (G) | 645000 |
| Energy | plant | kWh per machine hour × price (G) | 606100 |
| Fixed costs | cost center × account | N-1 actual + inflation 2.5% (G) | other primary costs |
| FX EUR/USD | month | average, closing and budget rate (2027 budget 1.15) (G) | US01 conversion, FX variance |

