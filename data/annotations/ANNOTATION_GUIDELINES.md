# Annotation guidelines (v1.0)

The gold set records, for each filing, what a careful analyst would read off the primary financial statements, plus the debt covenants disclosed in the filing and a set of questions with answers and evidence pages. It is the ground truth for every accuracy metric in `eval/`.

## Provenance and review status

The first pass of annotations (status `draft`) was made by Claude, an AI assistant. It read the filing pages through poppler's `pdftotext -layout`, which is independent of this project's own PyMuPDF parser and extractor, so the extractor's errors are not copied into the gold set. A value moves to `verified` only after a person has checked it against the page image with the review tool:

```bash
python -m eval.review_annotations data/annotations/3M_2022_10K.yaml
```

Until every file is `verified`, metrics computed on it are reported as **draft** in `eval/results.md`.

## What to annotate

- **Statements.** Use the income statement, balance sheet and cash-flow statement in Item 8, not selected data, MD&A tables or notes.
- **Periods.** Annotate the current and prior fiscal year. The period label is the calendar year in which the fiscal year ends, as printed in the column header. For example, Best Buy's year ended 28 January 2023 is `2023`.
- **Numbers.** Record numbers as printed, in the statement's stated units (millions for all six filings), with the page number a reader would cite (the PDF page index, 1-based).
- **Missing lines.** Annotate a concept only when the statement presents it on a single line. Do not add up components to fill it in. For example, Amcor shows inventory components but no total, so it has no `inventories` annotation.

## Concepts and sign conventions

| Concept | Rule |
|---|---|
| `revenue` | Total revenue or net sales line. |
| `cost_of_revenue` | Total cost of sales or cost of revenue, **positive**. Use the total line where one exists (AMD: "Total cost of sales"). Omit when costs are split without a total (Boeing). |
| `gross_profit` | Only when printed. |
| `sga` | Selling, general and administrative, **positive**. "Marketing, general and administrative" (AMD) and "General and administrative" (Boeing) count. |
| `rnd` | Research and development, **positive**. |
| `operating_income` | Operating income/profit, or loss from operations as a **negative** number. |
| `interest_expense` | Interest expense, **positive**. Omit when only a net figure is shown (PepsiCo: "Net interest expense and other"). |
| `pretax_income` | Income before income taxes, including "and equity in income of affiliates" variants. |
| `income_tax` | Tax **expense positive, benefit negative**, whatever the printed sign convention. |
| `net_income` | Net income attributable to the parent's shareholders. When no attribution line exists, use net income. |
| `eps_basic`, `eps_diluted` | Per-share figures as printed (losses negative). |
| `cash` | Cash and cash equivalents on the balance sheet. |
| `receivables` | Trade or accounts receivable, net. |
| `inventories` | Total inventories, single line only. |
| `ppe_net` | Property, plant and equipment, **net** of depreciation. |
| `accounts_payable` | Accounts or trade payables. Omit when combined with other liabilities on one line (PepsiCo). |
| `long_term_debt` | Long-term debt excluding the current portion. |
| `total_liabilities` | Only when printed. |
| `total_equity` | Total equity **including** noncontrolling interests when the filing shows that total (Boeing: total equity, not total shareholders' deficit). |
| `depreciation_amortization` | The D&A line in the cash-flow statement (Amcor's line includes impairment; annotate it as printed). |
| `cfo`, `cfi`, `cff` | Net cash from operating, investing and financing activities, signed. |
| `capex` | Purchases of property, plant and equipment, **positive**. |
| `fx_effect` | Effect of exchange-rate changes on cash, signed. |
| `net_change_cash`, `cash_begin`, `cash_end` | The figures in the cash roll-forward, including restricted cash when the filing's roll-forward includes it. |

Concepts deliberately not annotated: short-term debt, because presentation varies too much between filers to define one consistent concept.

## Covenants

Record every financial maintenance covenant stated in the filing. For each, record:
- the metric (`leverage_ratio`, `interest_coverage`, `debt_to_capitalization`, `net_worth`, ...);
- the direction: `max` (the ratio must not exceed the threshold) or `min`;
- the numeric threshold;
- the facility it belongs to;
- whether the filing states the company was in compliance;
- the page.

## Questions

Each question has a numeric or short answer, the evidence page(s), and an answer type (`number`, `percent`, `ratio`, `text`). Answers that need arithmetic also record the formula. External questions from FinanceBench keep their original ID and answer and are scored separately.
