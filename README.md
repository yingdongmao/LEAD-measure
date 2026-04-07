# LEAD: Replication of the Leading Earnings Announcement Days Measure

This repository replicates the **LEAD** (Leading Earnings Announcement Days) measure from:

> Chan, K. F., & Marsh, T. (2022). Asset pricing on earnings announcement days.
> *Journal of Financial Economics*, 144(3), 1022–1042.
> [https://doi.org/10.1016/j.jfineco.2021.06.022](https://doi.org/10.1016/j.jfineco.2021.06.022)

---

## What is the LEAD Measure?

The paper documents that a small subset of trading days — called **LEAD days** — account for a disproportionately large share of total stock market returns over the earnings cycle. These days cluster at the start of each quarterly earnings season, when many large S&P 500 firms announce simultaneously.

### Definition (Section 2 of the paper)

A trading day `t` is classified as a **LEAD day** if it satisfies all three conditions:

1. **Day of week**: `t` falls on a Tuesday, Wednesday, or Thursday.
2. **Early in the earnings cycle**: `t` falls within the first calendar week of the quarter (weeks 1–13, where each week is a 7-day block from the start of the quarter). Specifically, `t` must be in the **earliest week** of the quarter that contains at least 50 Tue–Thu announcers.
3. **Minimum announcer threshold**: The combined Tuesday–Thursday announcer count for that week must be **≥ 50** S&P 500 firms.

Because many companies report after the market close (after 4:00 PM ET), the **effective trading date** of an announcement is shifted to the next trading day when the announcement time exceeds market close.

### Intuition

The LEAD classification captures the days at the peak of earnings season when a large critical mass of firms simultaneously release quarterly results. Chan & Marsh (2022) show that aggregate market returns are systematically elevated on these days, which they attribute to the resolution of economy-wide uncertainty embedded in earnings disclosures. The Tue–Thu restriction excludes Monday (thin pre-announcement trading) and Friday (limited post-announcement trading window).

---

## Data Sources

All data are pulled from **WRDS** (Wharton Research Data Services):

| Dataset | Library | Table | Purpose |
|---|---|---|---|
| CRSP Daily Stock Index | `crsp` | `dsi` | Trading calendar |
| CRSP S&P 500 Constituents | `crsp` | `dsp500list` | Historical S&P 500 membership |
| CRSP Security Names | `crsp` | `dsenames` | CUSIP–PERMNO mapping, exchange codes |
| IBES Actuals (US EPS) | `ibes` | `act_epsus` | Quarterly EPS announcement dates and times |

A local CSV (`Data/dsp500list.csv`) can be substituted for the WRDS `dsp500list` pull if needed (see `load_sp500_membership_from_csv`).

---

## Pipeline Overview

```
WRDS pull
  ├─ CRSP: trading calendar, S&P 500 membership, CUSIP–PERMNO names
  └─ IBES: quarterly EPS actuals (date + intraday time)
        │
        ▼
Match IBES → CRSP
  (8-digit CUSIP join, filtered to active CRSP name-date range,
   NYSE/AMEX/NASDAQ only)
        │
        ▼
S&P 500 filter
  (keep only firms that are index constituents on the announcement date)
        │
        ▼
Effective trading date assignment
  (announcements after 16:00 ET → next trading day;
   announcements on non-trading days or with missing times → dropped)
        │
        ▼
LEAD construction
  (first Tue–Thu week per quarter with ≥ 50 announcers)
        │
        ▼
Outputs
  ├─ Table 1 Panel A: distribution of daily announcer counts (LEADs vs. Other)
  ├─ Table 1 Panel B: weekday breakdown of announcements
  └─ Figure 2: bar chart of LEAD days by week-in-quarter across all quarters
```

---

## File Structure

```
LEAD.py                      # Main script (all steps above)
LEAD_README.md               # This file
requirements.txt             # Python dependencies
.gitignore
Data/
  dsp500list.csv             # S&P 500 membership history (local fallback)
  lead_days.pickle           # Output: LEAD trading days
  lead_announcements_clean.pickle  # Output: cleaned announcements with LEAD flag
```

---

## Key Functions

| Function | Description |
|---|---|
| `load_trading_calendar` | Pulls CRSP trading dates for the sample period |
| `load_sp500_membership` | Pulls historical S&P 500 constituents from WRDS |
| `load_sp500_membership_from_csv` | Loads membership from a local CSV fallback |
| `load_crsp_names` | Pulls CRSP security names for CUSIP–PERMNO matching |
| `load_ibes_announcements` | Pulls IBES quarterly EPS actuals with announcement timestamps |
| `match_ibes_to_crsp` | Merges IBES to CRSP on 8-digit CUSIP within valid name-date windows |
| `apply_sp500_filter` | Filters announcements to S&P 500 constituents on the announcement date |
| `clean_and_construct_effective_dates` | Assigns effective trading dates, strips missing/midnight timestamps |
| `construct_lead_variable` | Applies the LEAD classification rule (Tue–Thu, first week, ≥ 50 firms) |
| `replicate_partial_table1` | Replicates Table 1 Panel A and B from Chan & Marsh (2022) |
| `replicate_figure2` | Replicates Figure 2 from Chan & Marsh (2022) |

---

## Usage

### Requirements

- WRDS account with access to CRSP and IBES
- Python ≥ 3.9

### Install dependencies

```bash
pip install -r requirements.txt
```

### Configure and run

Edit the constants at the top of the `__main__` block in `LEAD.py`:

```python
WRDS_USERNAME = "your_wrds_username"
START_DATE    = "1996-01-01"
END_DATE      = "2023-12-31"
MARKET_CLOSE  = "16:00:00"
```

Then run:

```bash
python LEAD.py
```

The script will prompt for your WRDS password on first run (credentials are cached by the `wrds` package).

### Outputs

| File | Description |
|---|---|
| `Data/lead_days.pickle` | DataFrame of LEAD trading days with quarter and week metadata |
| `Data/lead_announcements_clean.pickle` | Full cleaned announcement panel with `is_lead` and `day_type` columns |
| `table1_panelA_partial.csv` | Replication of Table 1 Panel A (announcer count distribution) |
| `table1_panelB.csv` | Replication of Table 1 Panel B (weekday breakdown) |
| `figure2_replication.png` | Replication of Figure 2 (LEAD days by week-in-quarter) |
| `figure2_data.csv` | Underlying data for Figure 2 |

---

## Sample Period

The default sample matches the paper: **1996–2023** (the paper covers 1996–2019; extending to 2023 is straightforward with the same methodology).

---

## Notes and Deviations from the Paper

- **Announcement time filtering**: Observations with a missing or exactly midnight (00:00:00) announcement time (`acttims`) are dropped, as these are likely missing-time placeholders rather than true midnight releases. The paper uses a similar filter.
- **Week numbering**: Each quarter is divided into 13 equal 7-day blocks from the quarter start date, matching the paper's convention.
- **Exchange filter**: Only NYSE (exchcd=1), AMEX (exchcd=2), and NASDAQ (exchcd=3) firms are retained.
- **Duplicate handling**: When a firm has multiple IBES records on the same date, the earliest CRSP name record is kept.

---

## Citation

If you use this code, please cite the original paper:

```bibtex
@article{chan2022asset,
  title   = {Asset pricing on earnings announcement days},
  author  = {Chan, Kalok F. and Marsh, Terry},
  journal = {Journal of Financial Economics},
  volume  = {144},
  number  = {3},
  pages   = {1022--1042},
  year    = {2022},
  doi     = {10.1016/j.jfineco.2021.06.022}
}
```
