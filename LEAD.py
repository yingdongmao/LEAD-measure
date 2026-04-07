"""
LEAD.py
=======
Replicates the LEAD (Leading Earnings Announcement Days) measure from:

    Chan, K. F., & Marsh, T. (2022). Asset pricing on earnings announcement days.
    Journal of Financial Economics, 144(3), 1022–1042.
    https://doi.org/10.1016/j.jfineco.2021.06.022

Outputs (written to Output/):
    - table1_panelA.csv / .tex   : distribution of daily announcer counts
    - table1_panelB.csv / .tex   : weekday breakdown of announcements
    - figure2_replication.pdf    : LEAD days by week-in-quarter (publication quality)
    - figure2_data.csv           : underlying data for Figure 2
    - Data/lead_days.pickle      : LEAD trading day index
    - Data/lead_announcements_clean.pickle : full cleaned announcement panel
"""

import os
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import wrds

# ── output directory ──────────────────────────────────────────
OUTPUT_DIR = "Output"
os.makedirs(OUTPUT_DIR, exist_ok=True)
os.makedirs("Data", exist_ok=True)

# ── matplotlib: publication-quality defaults ──────────────────
plt.rcParams.update({
    "font.family":       "serif",
    "font.serif":        ["Times New Roman", "DejaVu Serif"],
    "font.size":         10,
    "axes.titlesize":    10,
    "axes.labelsize":    10,
    "xtick.labelsize":   8,
    "ytick.labelsize":   8,
    "legend.fontsize":   9,
    "figure.dpi":        150,
    "axes.spines.top":   False,
    "axes.spines.right": False,
    "axes.linewidth":    0.8,
    "xtick.major.width": 0.8,
    "ytick.major.width": 0.8,
    "pdf.fonttype":      42,   # embeds fonts for journal submission
    "ps.fonttype":       42,
})

VALID_EXCHCD = {1, 2, 3}   # NYSE, AMEX, NASDAQ


# ============================================================
# 0. Helpers
# ============================================================

def next_trading_day(dt, trading_days):
    dt = pd.Timestamp(dt).normalize()
    pos = trading_days.searchsorted(dt + pd.Timedelta(days=1), side="left")
    if pos >= len(trading_days):
        return pd.NaT
    return pd.Timestamp(trading_days[pos])


def assign_effective_trading_date(ts, trading_days, market_close="16:00:00"):
    """
    If after market close, assign to next trading day.
    Otherwise assign to same day, provided that date is a trading day.
    """
    ts = pd.Timestamp(ts)
    d  = ts.normalize()
    if d not in trading_days:
        return pd.NaT
    close_ts = pd.Timestamp(f"{d.date()} {market_close}")
    if ts > close_ts:
        return next_trading_day(ts, trading_days)
    return d


def week_of_quarter_from_calendar_quarter(dates):
    """
    Divide each calendar quarter into 13 equal 7-day blocks.
    Week numbering starts at 1.  Matches Chan & Marsh (2022).
    """
    dates  = pd.to_datetime(dates)
    qstart = dates.dt.to_period("Q").dt.start_time
    return ((dates - qstart).dt.days // 7) + 1


def build_timestamp_from_date_time(date_series, time_series):
    """
    Combine date and intraday-time fields into a single Timestamp.
    Missing times are filled with 00:00:00 and later filtered out.
    """
    d = pd.to_datetime(date_series, errors="coerce")
    t = time_series.astype(str).str.strip()
    bad = {"", "nan", "NaN", "None", "NAT", "NaT", "<NA>"}
    t = t.where(~t.isin(bad), other=np.nan)
    ts = pd.to_datetime(
        d.dt.strftime("%Y-%m-%d") + " " + t.fillna("00:00:00"),
        errors="coerce",
    )
    return ts


# ============================================================
# 1. WRDS pulls
# ============================================================

def load_trading_calendar(conn, start_date, end_date):
    sql = f"""
        select date
        from crsp.dsi
        where date between '{start_date}' and '{end_date}'
        order by date
    """
    cal = conn.raw_sql(sql, date_cols=["date"])
    cal["date"] = pd.to_datetime(cal["date"])
    return cal


def load_sp500_membership_from_csv(csv_path, start_date, end_date):
    """Load historical S&P 500 constituents from a local CRSP export."""
    sp = pd.read_csv(csv_path)
    sp = sp[["PERMNO", "MbrStartDt", "MbrEndDt"]].copy()
    sp = sp.rename(columns={"PERMNO": "permno", "MbrStartDt": "start", "MbrEndDt": "ending"})
    sp["start"]  = pd.to_datetime(sp["start"],  errors="coerce")
    sp["ending"] = pd.to_datetime(sp["ending"], errors="coerce")
    sp["ending"] = sp["ending"].fillna(pd.Timestamp("2099-12-31"))
    start_date   = pd.to_datetime(start_date)
    end_date     = pd.to_datetime(end_date)
    sp = sp.loc[~((sp["ending"] < start_date) | (sp["start"] > end_date))].copy()
    sp["permno"] = pd.to_numeric(sp["permno"], errors="coerce").astype("Int64")
    sp = sp.dropna(subset=["permno", "start"]).copy()
    sp = sp.drop_duplicates(subset=["permno", "start", "ending"])
    return sp.sort_values(["permno", "start"]).reset_index(drop=True)


def load_sp500_membership(conn, start_date, end_date):
    """Historical S&P 500 constituents from CRSP (WRDS pull)."""
    sql = f"""
        select permno, start, ending
        from crsp.dsp500list
        where not (ending < '{start_date}' or start > '{end_date}')
        order by permno, start
    """
    sp = conn.raw_sql(sql, date_cols=["start", "ending"])
    sp["start"]  = pd.to_datetime(sp["start"])
    sp["ending"] = pd.to_datetime(sp["ending"])
    return sp


def load_crsp_names(conn, start_date, end_date):
    """Historical CUSIP–PERMNO mapping and exchange codes from CRSP names file."""
    sql = f"""
        select permno, ncusip, namedt, nameendt, exchcd, ticker
        from crsp.dsenames
        where not (nameendt < '{start_date}' or namedt > '{end_date}')
        order by permno, namedt
    """
    names = conn.raw_sql(sql, date_cols=["namedt", "nameendt"])
    names["namedt"]   = pd.to_datetime(names["namedt"])
    names["nameendt"] = pd.to_datetime(names["nameendt"])
    names["ncusip"]   = names["ncusip"].astype(str).str[:8]
    return names


def load_ibes_announcements(conn, start_date, end_date):
    """
    Quarterly EPS actuals from IBES (act_epsus).
    Uses actdats/acttims (actual announcement date/time).
    """
    sql = f"""
        select
            ticker, cusip, oftic, cname,
            pends, measure, pdicity,
            anndats, anntims, actdats, acttims,
            value, curr_act, usfirm
        from ibes.act_epsus
        where actdats between '{start_date}' and '{end_date}'
          and measure  = 'EPS'
          and pdicity  = 'QTR'
          and usfirm   = 1
        order by ticker, actdats
    """
    ibes = conn.raw_sql(sql, date_cols=["pends", "anndats", "actdats"])
    for col in ["pends", "anndats", "actdats"]:
        ibes[col] = pd.to_datetime(ibes[col], errors="coerce")
    ibes["cusip8"] = ibes["cusip"].astype(str).str[:8]
    return ibes


# ============================================================
# 2. Matching + cleaning
# ============================================================

def match_ibes_to_crsp(ibes, names):
    """
    Join IBES announcements to CRSP on 8-digit CUSIP, restricting
    to the announcement date falling within CRSP name-date windows.
    NYSE/AMEX/NASDAQ only (exchcd ∈ {1, 2, 3}).
    """
    names_sub = names[["permno", "ncusip", "namedt", "nameendt", "exchcd"]].copy()
    x = ibes.merge(names_sub, left_on="cusip8", right_on="ncusip", how="left")
    x = x[(x["actdats"] >= x["namedt"]) & (x["actdats"] <= x["nameendt"])].copy()
    x = x[x["exchcd"].isin(VALID_EXCHCD)].copy()
    x = x.sort_values(["ticker", "actdats", "permno", "namedt"])
    x = x.drop_duplicates(subset=["ticker", "actdats", "cusip8"], keep="first")
    return x


def apply_sp500_filter(df, sp500):
    """
    Retain only announcements from firms that were S&P 500 constituents
    on the actual announcement date (point-in-time membership).
    """
    x  = df.copy()
    sp = sp500.copy()

    x["actdats"]  = pd.to_datetime(x["actdats"],  errors="coerce")
    sp["start"]   = pd.to_datetime(sp["start"],   errors="coerce")
    sp["ending"]  = pd.to_datetime(sp["ending"],  errors="coerce")
    sp["ending"]  = sp["ending"].fillna(pd.Timestamp("2099-12-31"))
    x["permno"]   = pd.to_numeric(x["permno"],  errors="coerce")
    sp["permno"]  = pd.to_numeric(sp["permno"], errors="coerce")

    x  = x.dropna(subset=["permno", "actdats"]).copy()
    sp = sp.dropna(subset=["permno", "start", "ending"]).copy()
    sp = sp[["permno", "start", "ending"]].drop_duplicates().copy()

    common = np.intersect1d(x["permno"].unique(), sp["permno"].unique())
    x  = x[x["permno"].isin(common)].copy().reset_index(drop=True)
    sp = sp[sp["permno"].isin(common)].copy()

    sp_groups = {
        p: g[["start", "ending"]].sort_values(["start", "ending"]).to_numpy()
        for p, g in sp.groupby("permno", sort=False)
    }

    keep = np.zeros(len(x), dtype=bool)
    for permno, idx in x.groupby("permno", sort=False).groups.items():
        intervals = sp_groups.get(permno)
        if intervals is None or len(intervals) == 0:
            continue
        idx   = np.asarray(list(idx))
        dates = x.loc[idx, "actdats"].to_numpy(dtype="datetime64[ns]")
        mask  = np.zeros(len(dates), dtype=bool)
        for s, e in zip(intervals[:, 0].astype("datetime64[ns]"),
                        intervals[:, 1].astype("datetime64[ns]")):
            mask |= (dates >= s) & (dates <= e)
        keep[idx] = mask

    x = x.loc[keep].copy()
    x = x.sort_values(["ticker", "actdats", "permno"])
    x = x.drop_duplicates(subset=["ticker", "actdats", "cusip8"], keep="first")
    return x


def clean_and_construct_effective_dates(df, trading_calendar, market_close="16:00:00"):
    """
    1. Build intraday timestamps from actdats + acttims.
    2. Drop observations with missing/midnight timestamps or weekend dates.
    3. Assign effective trading date: after-close announcements → next trading day.
    """
    x = df.copy()
    trading_days = pd.DatetimeIndex(
        pd.to_datetime(trading_calendar["date"]).sort_values().unique()
    )

    x["announce_ts"] = build_timestamp_from_date_time(x["actdats"], x["acttims"])
    x = x[x["announce_ts"].dt.time != pd.Timestamp("00:00:00").time()].copy()
    x = x[x["announce_ts"].dt.dayofweek < 5].copy()

    x["trading_date"] = x["announce_ts"].apply(
        lambda ts: assign_effective_trading_date(ts, trading_days, market_close=market_close)
    )
    x = x.dropna(subset=["trading_date"]).copy()

    x["quarter"]         = x["trading_date"].dt.to_period("Q")
    x["weekday"]         = x["trading_date"].dt.day_name()
    x["week_of_quarter"] = week_of_quarter_from_calendar_quarter(x["trading_date"])
    return x


# ============================================================
# 3. LEAD construction
# ============================================================

def construct_lead_variable(ann):
    """
    Identify LEAD days following Chan & Marsh (2022, Section 2).

    A trading day t is a LEAD day if:
      (i)  t is a Tuesday, Wednesday, or Thursday;
      (ii) t falls in the first week of the quarter in which the combined
           Tue–Thu S&P 500 announcer count reaches ≥ 50 firms.

    Returns
    -------
    ann2      : full announcement DataFrame with is_lead flag and day_type label
    lead_days : DataFrame of unique LEAD trading dates
    """
    tue_thu = ann[ann["weekday"].isin(["Tuesday", "Wednesday", "Thursday"])].copy()

    week_counts = (
        tue_thu.groupby(["quarter", "week_of_quarter"], as_index=False)
        .size()
        .rename(columns={"size": "n_announcers_tue_thu"})
    )
    eligible = week_counts[week_counts["n_announcers_tue_thu"] >= 50].copy()

    first_lead_week = (
        eligible.sort_values(["quarter", "week_of_quarter"])
        .groupby("quarter", as_index=False).first()
        [["quarter", "week_of_quarter"]]
        .rename(columns={"week_of_quarter": "lead_week_of_quarter"})
    )

    lead_days = (
        tue_thu.merge(first_lead_week, on="quarter", how="inner")
        .loc[lambda x: x["week_of_quarter"] == x["lead_week_of_quarter"],
             ["quarter", "week_of_quarter", "trading_date", "weekday"]]
        .drop_duplicates()
        .sort_values(["quarter", "trading_date"])
        .reset_index(drop=True)
    )
    lead_days["is_lead"] = 1

    ann2 = ann.merge(
        lead_days[["trading_date", "is_lead"]],
        on="trading_date", how="left", validate="m:1",
    )
    ann2["is_lead"]   = ann2["is_lead"].fillna(0).astype(int)
    ann2["day_type"]  = np.where(ann2["is_lead"] == 1, "LEADs", "Other days")
    return ann2, lead_days


# ============================================================
# 4. Table 1 (Panel A and Panel B)
# ============================================================

def replicate_partial_table1(ann_clean):
    """
    Replicates Table 1 of Chan & Marsh (2022).

    Panel A : distribution of daily S&P 500 announcer counts.
    Panel B : weekday breakdown of total announcements.
    """
    daily_counts = (
        ann_clean.groupby(["trading_date", "day_type"], as_index=False)
        .size().rename(columns={"size": "n_announcers"})
    )

    panel_a = (
        daily_counts.groupby("day_type")["n_announcers"]
        .agg(
            Mean="mean", Min="min",
            p5=lambda x: x.quantile(0.05),
            p25=lambda x: x.quantile(0.25),
            Median=lambda x: x.quantile(0.50),
            p75=lambda x: x.quantile(0.75),
            p95=lambda x: x.quantile(0.95),
            Max="max",
        ).T
    )

    panel_b = (
        ann_clean.groupby(["weekday", "day_type"], as_index=False).size()
        .pivot(index="weekday", columns="day_type", values="size")
        .reindex(["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"])
    )
    panel_b.loc["Total"] = panel_b.sum(numeric_only=True)
    if "LEADs" in panel_b.columns:
        panel_b.loc["Monday",  "LEADs"] = np.nan
        panel_b.loc["Friday",  "LEADs"] = np.nan

    return panel_a, panel_b


def save_tables(panel_a, panel_b, out_dir):
    """Save Panel A and Panel B as CSV and LaTeX."""
    # ── Panel A ──────────────────────────────────────────────
    pa = panel_a.copy()
    pa.index.name = "Statistic"

    pa.to_csv(os.path.join(out_dir, "table1_panelA.csv"))

    pa_fmt = pa.copy()
    for col in pa_fmt.columns:
        pa_fmt[col] = pa_fmt[col].map(lambda v: f"{v:.1f}" if pd.notna(v) else "")
    latex_a = pa_fmt.to_latex(
        caption=(
            r"Distribution of daily S\&P 500 announcer counts. "
            r"Replication of Table 1 Panel A of "
            r"\citet{chan2022asset}."
        ),
        label="tab:table1_panelA",
        column_format="l" + "r" * pa_fmt.shape[1],
        escape=False,
    )
    with open(os.path.join(out_dir, "table1_panelA.tex"), "w") as f:
        f.write(latex_a)

    # ── Panel B ──────────────────────────────────────────────
    pb = panel_b.copy()
    pb.index.name = "Weekday"

    pb.to_csv(os.path.join(out_dir, "table1_panelB.csv"))

    pb_fmt = pb.copy()
    for col in pb_fmt.columns:
        pb_fmt[col] = pb_fmt[col].map(
            lambda v: f"{int(v):,}" if pd.notna(v) else ""
        )
    latex_b = pb_fmt.to_latex(
        caption=(
            r"Weekday distribution of S\&P 500 earnings announcements. "
            r"Replication of Table 1 Panel B of "
            r"\citet{chan2022asset}. "
            r"LEAD days are restricted to Tuesday--Thursday by construction."
        ),
        label="tab:table1_panelB",
        column_format="l" + "r" * pb_fmt.shape[1],
        escape=False,
        na_rep="",
    )
    with open(os.path.join(out_dir, "table1_panelB.tex"), "w") as f:
        f.write(latex_b)

    print(f"  Tables saved to {out_dir}/")


# ============================================================
# 5. Figure 2
# ============================================================

def replicate_figure2(lead_days, out_dir):
    """
    Replicates Figure 2 of Chan & Marsh (2022).

    Bar chart of LEAD days per week-in-quarter, coloured by calendar quarter.
    Saved as both PDF (vector, for publication) and PNG (300 dpi, for preview).
    """
    tmp = lead_days.copy()
    tmp["q_in_year"] = tmp["quarter"].dt.quarter

    fig2 = (
        tmp.groupby(["q_in_year", "week_of_quarter"], as_index=False)
        .size().rename(columns={"size": "n_lead_days"})
    )
    full = pd.MultiIndex.from_product(
        [range(1, 5), range(1, 14)], names=["q_in_year", "week_of_quarter"]
    ).to_frame(index=False)
    fig2 = full.merge(fig2, on=["q_in_year", "week_of_quarter"], how="left")
    fig2["n_lead_days"] = fig2["n_lead_days"].fillna(0)

    # ── colours matching a typical journal palette ────────────
    colours = ["#2166ac", "#4dac26", "#d01c8b", "#f1a340"]
    quarter_labels = ["Q1 (Jan–Mar)", "Q2 (Apr–Jun)",
                      "Q3 (Jul–Sep)", "Q4 (Oct–Dec)"]

    fig, ax = plt.subplots(figsize=(7, 3.5))

    for q, colour, label in zip(range(1, 5), colours, quarter_labels):
        sub = fig2[fig2["q_in_year"] == q]
        x_pos = sub["week_of_quarter"].values + (q - 1) * 13
        ax.bar(x_pos, sub["n_lead_days"].values,
               width=0.85, color=colour, label=label, linewidth=0)

    # quarter dividers
    for q in range(1, 4):
        ax.axvline(q * 13 + 0.5, color="black", linewidth=0.6, linestyle="--", alpha=0.4)

    ax.set_xticks(np.arange(1, 53))
    ax.set_xticklabels(
        [str(((i - 1) % 13) + 1) for i in range(1, 53)],
        fontsize=7,
    )
    ax.set_xlabel("Week within quarter", labelpad=6)
    ax.set_ylabel("Number of LEAD days", labelpad=6)
    ax.yaxis.set_major_locator(mticker.MaxNLocator(integer=True))

    ax.legend(
        frameon=False, ncol=2, loc="upper right",
        handlelength=1.2, handletextpad=0.5, columnspacing=1.0,
    )

    # quarter labels along the x-axis
    for q in range(1, 5):
        mid = (q - 1) * 13 + 7
        ax.text(mid, -0.12, f"Q{q}", ha="center", va="top",
                fontsize=8, transform=ax.get_xaxis_transform())

    fig.tight_layout(pad=0.5)

    pdf_path = os.path.join(out_dir, "figure2_replication.pdf")
    png_path = os.path.join(out_dir, "figure2_replication.png")
    fig.savefig(pdf_path, bbox_inches="tight")
    fig.savefig(png_path, dpi=300, bbox_inches="tight")
    plt.close(fig)

    fig2.to_csv(os.path.join(out_dir, "figure2_data.csv"), index=False)
    print(f"  Figure 2 saved to {out_dir}/")
    return fig2


# ============================================================
# 6. Main
# ============================================================

if __name__ == "__main__":

    WRDS_USERNAME = "maoyingdong"
    START_DATE    = "1996-01-01"
    END_DATE      = "2023-12-31"
    MARKET_CLOSE  = "16:00:00"
    SP500_CSV     = "Data/dsp500list.csv"   # local CSV fallback for S&P 500 membership

    # ── Step 1: data pull ─────────────────────────────────────
    print("Connecting to WRDS...")
    conn = wrds.Connection(wrds_username=WRDS_USERNAME)

    print("  Loading CRSP trading calendar...")
    trading_calendar = load_trading_calendar(conn, START_DATE, END_DATE)

    print("  Loading CRSP names / CUSIP history...")
    names = load_crsp_names(conn, START_DATE, END_DATE)

    print("  Loading IBES quarterly EPS announcements...")
    ibes = load_ibes_announcements(conn, START_DATE, END_DATE)

    conn.close()
    print(f"  Trading days  : {len(trading_calendar):,}")
    print(f"  CRSP names    : {len(names):,}")
    print(f"  IBES raw rows : {len(ibes):,}")

    print("  Loading S&P 500 membership from CSV...")
    sp500 = load_sp500_membership_from_csv(SP500_CSV, START_DATE, END_DATE)
    print(f"  S&P 500 rows  : {len(sp500):,}")

    # ── Step 2: matching and filtering ───────────────────────
    print("\nMatching IBES -> CRSP...")
    ann = match_ibes_to_crsp(ibes, names)
    print(f"  Matched: {len(ann):,}")

    print("Applying historical S&P 500 filter...")
    ann = apply_sp500_filter(ann, sp500)
    print(f"  After S&P 500 filter: {len(ann):,}")

    print("Cleaning timestamps and assigning effective trading dates...")
    ann = clean_and_construct_effective_dates(ann, trading_calendar, MARKET_CLOSE)
    print(f"  After cleaning: {len(ann):,}")

    # ── Step 3: LEAD construction ─────────────────────────────
    print("\nConstructing LEAD variable...")
    ann_clean, lead_days = construct_lead_variable(ann)

    print("\nSanity checks")
    print("-" * 50)
    print(f"  Final sample           : {len(ann_clean):,} announcements")
    print(f"  LEAD day observations  : {ann_clean['is_lead'].sum():,}")
    print(f"  Unique LEAD days       : {lead_days['trading_date'].nunique():,}")
    tmp = lead_days.copy()
    tmp["q"] = tmp["quarter"].dt.quarter
    print("\n  LEAD days by calendar quarter:")
    print(tmp.groupby("q").size().to_string())

    # ── Step 4: outputs ───────────────────────────────────────
    print("\nReplicating Table 1...")
    panel_a, panel_b = replicate_partial_table1(ann_clean)
    print("\n  Panel A (distribution of daily announcer counts):")
    print(panel_a.to_string(float_format="{:.1f}".format))
    print("\n  Panel B (weekday breakdown):")
    print(panel_b.to_string())
    save_tables(panel_a, panel_b, OUTPUT_DIR)

    print("\nReplicating Figure 2...")
    replicate_figure2(lead_days, OUTPUT_DIR)

    # ── Step 5: save intermediate data ───────────────────────
    lead_days.to_pickle("Data/lead_days.pickle")
    ann_clean.to_pickle("Data/lead_announcements_clean.pickle")

    print("\nAll outputs written to:")
    print(f"  {OUTPUT_DIR}/table1_panelA.csv  (.tex)")
    print(f"  {OUTPUT_DIR}/table1_panelB.csv  (.tex)")
    print(f"  {OUTPUT_DIR}/figure2_replication.pdf  (.png)")
    print(f"  {OUTPUT_DIR}/figure2_data.csv")
    print(f"  Data/lead_days.pickle")
    print(f"  Data/lead_announcements_clean.pickle")
