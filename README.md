# Public Tender Risk Prediction — OpenCoesione

## Overview

This project builds a machine-learning system to predict the outcome of EU-co-funded public tenders in Italy before execution begins. Given a project's planned characteristics at the time of tender evaluation — budget, sector, programme type, planned timeline, geographic location — the model estimates the probability that the project will experience significant delay or cost overrun.

The system produces three outputs per project:

| Output | Type | Description |
|---|---|---|
| `is_at_risk` | Binary (0/1) | Delay > 90 days OR cost overrun > 10% |
| `delay_days` | Continuous | Expected execution delay in days |
| `kpi_completion` | Continuous (0–2) | Weighted KPI achievement ratio |

---

## Problem

Public procurement failure is costly and systematic. Italian public investment projects co-financed by EU structural funds have historically shown high rates of delay and budget overrun, with significant regional disparities. The OpenCoesione monitoring platform tracks over 800,000 projects, but evaluation currently relies on manual review and rule-based filters.

The problem: **evaluators need to assess risk before a project starts, not after it fails.** This requires an ex-ante model — one that uses only information available at tender time — rather than a post-hoc analysis of what went wrong.

This project answers the question: *given what we know at the moment of awarding a tender, how likely is this project to be delivered on time and within budget?*

---

## Data

**Source:** [OpenCoesione](https://opencoesione.gov.it) — the Italian government's open data platform for EU cohesion policy investment monitoring.

**File:** `progetti_esteso.csv` — the full "tracciato esteso" (extended schema), 199 variables per project.

**Coverage:** EU programming cycles 2007–2013, 2014–2020, and 2021–2027.

**Key variable groups:**

| Section | Variables | Role |
|---|---|---|
| Programmazione | EU programme, cycle, fund, thematic objective | Categorical features |
| CUP classification | Sector, sub-sector, category, nature | Categorical features |
| Finanziaria | Financing by source, commitments, payments | Numeric features |
| Tempi (PREV only) | Planned phase start/end dates | → Duration features |
| Soggetti | Programming body, implementer, beneficiary | Categorical + flags |
| Indicatori | KPI codes and planned values | Target construction |
| Avanzamento | Advancement status | **Excluded — ex-post leakage** |
| Tempi (EFF) | Actual phase completion dates | **Target construction only** |

**Final dataset after cleaning:**

```
Raw:     ~800,000 rows × 199 columns
Cleaned: ~750,000 rows × ~95 columns (X) + 5 target columns (y)
```

---

## Methodology

### Model

**CatBoost Gradient Boosted Trees** — chosen for three properties that match this dataset directly:

1. **Native categorical encoding** — the dataset has ~30 string columns (programme codes, sector codes, region/municipality codes). CatBoost encodes them internally using ordered target statistics, avoiding the target-leaking risk of standard target encoding and the dimensionality explosion of one-hot encoding.

2. **Native missing value handling** — many columns have 25–90% missing data. CatBoost builds dedicated "NaN buckets" at each split rather than requiring imputation, which preserves the information that missingness itself carries.

3. **No scaling or log-transformation needed** — financing amounts span six orders of magnitude. CatBoost uses quantile-based splits on oblivious trees, making it scale-invariant. Raw euro amounts are passed directly.

### Pipeline

```
progetti.csv
     ↓
load_raw()          CSV parsing: sep=";", decimal=",", encoding=ISO-8859-1
                    Date columns: float64 YYYYMMDD → datetime
     ↓
clean()             1. Binary flags for high-missingness columns
                    2. Mega-project detection (≥ €50M) + budget tier
                    3. Ex-ante temporal features from PREV dates only
                    4. Programme code decomposition (type / cycle / fund)
                    5. Row quality filters (5 rules)
                    6. Target matrix construction
                    7. Leakage drop (all EFF dates, COSTO_REALIZZATO, REALIZZATO_*)
                    8. String normalisation for all object columns
     ↓
train_test_split()  80/20, stratified on is_at_risk
     ↓
get_cat_features()  Auto-detect all object columns → pass to CatBoost
     ↓
CatBoostClassifier  cat_features=cat_cols, auto_class_weights="Balanced"
CatBoostRegressor   delay_days and kpi_completion separately
     ↓
SHAP explanations   Feature importance + per-project waterfall charts
```

### Key design decisions

- **Ex-ante only**: every feature must be available at tender evaluation time. All `DATA_*_EFF_*` columns (actual phase completion dates), `OC_STATO_*` (project status), and `COSTO_REALIZZATO` are excluded — they are outcomes, not predictors.
- **Targets are built before leakage drop** — the pipeline constructs `y` while EFF columns are still present, then removes them from `X`.
- **Mega-projects never dropped** — projects ≥ €50M receive `flag_mega_project=1` and `budget_tier=4`. Their risk profile is structurally different and the model learns this.

---

## Results

> Results will be updated after model training. Placeholder metrics below.

### Classification — `is_at_risk`

| Metric | Value |
|---|---|
| ROC-AUC | — |
| Average Precision | — |
| At-risk rate (dataset) | ~35% |

### Regression — `delay_days`

| Metric | Value |
|---|---|
| MAE | — days |
| R² | — |

### Regression — `kpi_completion`

| Metric | Value |
|---|---|
| MAE | — |
| R² | — |

### Top predictive variables (expected)

Based on domain knowledge and feature importance from preliminary runs:

1. `planned_total_duration_days` — ambition of the project plan
2. `OC_CODICE_PROGRAMMA` — which operational programme (structural fund management quality)
3. `budget_tier` — project scale category
4. `n_phases_planned` — procedural complexity
5. `ue_funding_share` — EU co-financing rate (higher = more compliance pressure)
6. `COD_REGIONE` — regional administrative capacity
7. `flag_completamento` — signals previously stalled project (strong risk predictor)
8. `days_to_execution_start` — procurement pipeline lead time

---

## Installation

```bash
# 1. Clone or download the project folder
cd Tesis/

# 2. Install dependencies
pip install pandas numpy scikit-learn catboost shap matplotlib seaborn openpyxl pyarrow

# 3. Place your data file in the project folder
#    Expected: progetti.csv (OpenCoesione tracciato esteso, CSV format)

# 4. Open JupyterLab
jupyter lab
```

**Notebook workflow:**

```python
import sys, os
sys.path.insert(0, os.getcwd())

# Step 1 — clean
from clean_catboost import run_pipeline, get_cat_features
X, y = run_pipeline("progetti.csv", outdir="data/")

# Step 2 — explore
from explore import run_eda_from_files
run_eda_from_files(x_path="data/X.parquet", y_path="data/y.parquet", outdir="plots/")

# Step 3 — split
from sklearn.model_selection import train_test_split
X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2, random_state=42)
cat_cols = get_cat_features(X_train)

# Step 4 — train
from catboost import CatBoostClassifier
clf = CatBoostClassifier(iterations=1000, depth=6, learning_rate=0.05,
                         cat_features=cat_cols, auto_class_weights="Balanced",
                         eval_metric="AUC", random_seed=42)
clf.fit(X_train, y_train["is_at_risk"],
        eval_set=(X_test, y_test["is_at_risk"]),
        early_stopping_rounds=50, verbose=100)
```

---

## Project structure

```
Tesis/
│
├── clean_catboost.py     Data cleaning, feature engineering, target construction
│                         → Exports: run_pipeline(), get_cat_features(), load_raw()
│
├── explore.py            EDA suite — 10 charts saved to plots/
│                         → Exports: run_eda_from_files(), run_eda()
│
├── progetti.csv          Raw OpenCoesione data (not committed — download separately)
│
├── data/
│   ├── X.parquet         Cleaned feature matrix (output of clean_catboost.py)
│   └── y.parquet         Target matrix (delay_days, cost_overrun, kpi_completion,
│                                        is_at_risk, has_target)
│
├── plots/                EDA charts (01_missingness.png … 10_mega_projects.png)
│
├── README.md             This file
├── methodology.md        Detailed technical description of the pipeline
├── architecture.md       System architecture diagram
└── results.md            Model metrics and interpretation
```
