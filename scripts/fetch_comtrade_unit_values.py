"""UN Comtrade v1 extraction of USD/kg unit values for medicinal-plant HS codes.

Pulls bilateral trade value and net weight for HS 1211, 1301, 1302, 3301,
300490 and 210690 -- raw plant material through to downstream products --
and computes cleaned unit values. Output lands in data/raw/comtrade/.

Set COMTRADE_API_KEY to use the registered-data endpoint (100k rows/call);
without it the public preview endpoint is used, which caps each response at
500 rows -- hence one reporterCode per request.

Each (period, cmdCode, reporter) response is cached under data/raw/comtrade/cache
so an interrupted run (including preview quota exhaustion) resumes instead of
re-fetching everything.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Optional, Tuple

import numpy as np
import pandas as pd
import requests

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
# Commodity codes, roughly raw material -> downstream product. The preview quota
# costs one call per (reporter, code), so material coverage is prioritised over
# extra years.
CMD_CODES = ["1211", "1301", "1302", "3301", "300490", "210690"]
# 2023 only: 2024 is still largely unreported for the Mekong reporters, and every
# extra year costs another full pass of calls.
PERIODS = ["2023"]
FLOW_CODES = "M,X"  # M = Imports, X = Exports (excludes RX/RM)

# UN M49 reporter codes. Mekong producers first, then major markets.
#   704 Viet Nam, 764 Thailand, 104 Myanmar, 116 Cambodia, 418 Lao PDR,
#   156 China, 356 India, 842 USA
REPORTER_CODES = [704, 764, 104, 116, 418, 156, 356, 842]
PARTNER_CODES: Optional[str] = None  # None = all partners

API_KEY: Optional[str] = os.getenv("COMTRADE_API_KEY", "").strip() or None
IS_PREMIUM: bool = False  # Set True only for Premium keys

OUTPUT_DIR = Path(__file__).resolve().parent.parent / "data" / "raw" / "comtrade"
CACHE_DIR = OUTPUT_DIR / "cache"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
CACHE_DIR.mkdir(parents=True, exist_ok=True)

if API_KEY:
    BASE_URL = "https://comtradeapi.un.org/data/v1/get/C/A/HS"
    MAX_RECORDS = 250_000 if IS_PREMIUM else 100_000
    MIN_INTERVAL_SEC = 0.25 if IS_PREMIUM else 1.1
else:
    BASE_URL = "https://comtradeapi.un.org/public/v1/preview/C/A/HS"
    MAX_RECORDS = 500
    MIN_INTERVAL_SEC = 1.1

KEY_COLUMNS = [
    "refYear", "period", "cmdCode", "cmdDesc",
    "flowCode", "flowDesc",
    "reporterCode", "reporterISO", "reporterDesc",
    "partnerCode", "partnerISO", "partnerDesc",
    "partner2Code", "customsCode", "motCode",
    "primaryValue", "cifvalue", "fobvalue",
    "netWgt", "isNetWgtEstimated", "grossWgt",
    "qty", "qtyUnitCode", "qtyUnitAbbr",
]


class QuotaExhausted(RuntimeError):
    """The call volume quota is spent; stop and keep whatever was collected."""


def _cache_path(period: str, cmd_code: str, reporter_code: int) -> Path:
    return CACHE_DIR / f"{period}_{cmd_code}_{reporter_code}.json"


# ---------------------------------------------------------------------------
# API client with retry, caching & canonical scope pinning
# ---------------------------------------------------------------------------
def fetch_slice(
    session: requests.Session,
    period: str,
    cmd_code: str,
    reporter_code: int,
    partner_codes: Optional[str] = PARTNER_CODES,
    flow_codes: str = FLOW_CODES,
    max_retries: int = 4,
) -> pd.DataFrame:
    """Download one (period, cmdCode, reporter) slice with canonical filters."""
    cached = _cache_path(period, cmd_code, reporter_code)
    if cached.exists():
        with cached.open() as fh:
            return pd.DataFrame(json.load(fh))

    params = {
        "period": period,
        "cmdCode": cmd_code,
        # Pin canonical scope to avoid ~2x double counting across partner2 /
        # customs / mode-of-transport breakdowns.
        "partner2Code": "0",   # 0 = World (no secondary partner split)
        "customsCode": "C00",  # C00 = all customs procedures combined
        "motCode": "0",        # 0 = all modes of transport combined
        "breakdownMode": "classic",
        "includeDesc": "true",
        "maxRecords": MAX_RECORDS,
        "flowCode": flow_codes,
        "reporterCode": reporter_code,
    }
    if partner_codes:
        params["partnerCode"] = partner_codes

    headers = {"Ocp-Apim-Subscription-Key": API_KEY} if API_KEY else {}

    for attempt in range(1, max_retries + 1):
        try:
            resp = session.get(BASE_URL, params=params, headers=headers, timeout=60)
        except requests.RequestException as exc:
            if attempt < max_retries:
                wait_s = 2.0 ** attempt
                print(
                    f"  [RETRY] {type(exc).__name__} on {period}/{cmd_code}/"
                    f"{reporter_code} (attempt {attempt}/{max_retries}); "
                    f"sleeping {wait_s:.1f}s..."
                )
                time.sleep(wait_s)
                continue
            raise RuntimeError(
                f"Comtrade API transport failure for period={period}, "
                f"cmdCode={cmd_code}, reporter={reporter_code}: {exc}"
            ) from exc

        if resp.status_code == 200:
            rows = (resp.json() or {}).get("data", []) or []
            if len(rows) >= MAX_RECORDS:
                print(
                    f"  [WARN] period={period} cmdCode={cmd_code} "
                    f"reporter={reporter_code} hit MAX_RECORDS ({MAX_RECORDS:,}); "
                    "results may be truncated."
                )
            with cached.open("w") as fh:
                json.dump(rows, fh)
            return pd.DataFrame(rows)

        if resp.status_code == 403 and "quota" in resp.text.lower():
            raise QuotaExhausted(resp.text[:300])

        if resp.status_code in (429, 500, 502, 503, 504) and attempt < max_retries:
            retry_after = resp.headers.get("Retry-After", "")
            wait_s = float(retry_after) if retry_after.isdigit() else 2.0 ** attempt
            print(
                f"  [RETRY] HTTP {resp.status_code} on {period}/{cmd_code}/"
                f"{reporter_code} (attempt {attempt}/{max_retries}); "
                f"sleeping {wait_s:.1f}s..."
            )
            time.sleep(wait_s)
            continue

        raise RuntimeError(
            f"Comtrade API failed (HTTP {resp.status_code}) for period={period}, "
            f"cmdCode={cmd_code}, reporter={reporter_code}: {resp.text[:300]}"
        )

    return pd.DataFrame()


# ---------------------------------------------------------------------------
# Cleaning & unit-value computation
# ---------------------------------------------------------------------------
def _to_nullable_bool(series: pd.Series) -> pd.Series:
    def parse_val(v):
        if isinstance(v, (bool, np.bool_)):
            return bool(v)
        if pd.isna(v):
            return pd.NA
        s = str(v).strip().lower()
        if s == "true":
            return True
        if s == "false":
            return False
        return pd.NA

    return series.map(parse_val).astype("boolean")


def clean_and_compute_unit_values(
    raw_df: pd.DataFrame,
) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Return (bilateral_df, world_df, summary_df) with USD/kg metrics and flags."""
    empty = pd.DataFrame()
    if raw_df.empty:
        return empty, empty, empty

    keep_cols = [c for c in KEY_COLUMNS if c in raw_df.columns]
    df = raw_df[keep_cols].copy()

    numeric_cols = [
        "reporterCode", "partnerCode", "partner2Code", "motCode",
        "primaryValue", "cifvalue", "fobvalue", "netWgt", "grossWgt", "qty",
    ]
    for col in numeric_cols:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")

    for col in ("period", "cmdCode", "flowCode", "customsCode"):
        if col in df.columns:
            df[col] = df[col].astype(str).str.strip()

    # Defensive canonical scope filter + deduplication
    if "partner2Code" in df.columns:
        df = df[df["partner2Code"] == 0]
    if "customsCode" in df.columns:
        df = df[df["customsCode"].str.upper() == "C00"]
    if "motCode" in df.columns:
        df = df[df["motCode"] == 0]

    dedup_keys = [
        c for c in [
            "period", "cmdCode", "flowCode", "reporterCode",
            "partnerCode", "partner2Code", "customsCode", "motCode",
        ]
        if c in df.columns
    ]
    df = df.drop_duplicates(subset=dedup_keys, keep="first").copy()

    if "isNetWgtEstimated" in df.columns:
        df["isNetWgtEstimated"] = _to_nullable_bool(df["isNetWgtEstimated"])
    else:
        df["isNetWgtEstimated"] = pd.Series(pd.NA, index=df.index, dtype="boolean")

    valid_mask = (df["primaryValue"] > 0) & (df["netWgt"] > 0)
    df["wgt_valid_for_uv"] = valid_mask
    df["unit_value_usd_per_kg"] = np.where(
        valid_mask,
        df["primaryValue"] / df["netWgt"].where(valid_mask, np.nan),
        np.nan,
    )

    world_df = df[df["partnerCode"] == 0].copy()
    bilateral_df = df[df["partnerCode"] != 0].copy()
    bilateral_df["is_confidential_partner"] = bilateral_df["partnerCode"] == 899

    # Flag extreme unit values via log10-space IQR within (period, cmdCode, flow)
    bilateral_df["uv_outlier_iqr"] = False
    for _, grp_idx in bilateral_df.groupby(["period", "cmdCode", "flowCode"]).groups.items():
        grp_uv = bilateral_df.loc[grp_idx, "unit_value_usd_per_kg"].dropna()
        if len(grp_uv) >= 10:
            log_uv = np.log10(grp_uv)
            q1, q3 = log_uv.quantile([0.25, 0.75])
            iqr = q3 - q1
            if iqr > 0:
                lower = 10 ** (q1 - 1.5 * iqr)
                upper = 10 ** (q3 + 1.5 * iqr)
                is_out = (grp_uv < lower) | (grp_uv > upper)
                bilateral_df.loc[is_out.index[is_out], "uv_outlier_iqr"] = True

    summary_rows = []
    for (period, cmd_code, flow_code), g in bilateral_df.groupby(
        ["period", "cmdCode", "flowCode"], sort=True
    ):
        valid_g = g[g["wgt_valid_for_uv"]]
        rep_g = valid_g[valid_g["isNetWgtEstimated"].eq(False)]
        est_g = valid_g[valid_g["isNetWgtEstimated"].eq(True)]

        total_val = g["primaryValue"].sum(min_count=1)
        matched_val = valid_g["primaryValue"].sum(min_count=1)
        matched_wgt = valid_g["netWgt"].sum(min_count=1)
        rep_val = rep_g["primaryValue"].sum(min_count=1)
        rep_wgt = rep_g["netWgt"].sum(min_count=1)

        weighted_uv = (
            matched_val / matched_wgt
            if pd.notna(matched_wgt) and matched_wgt > 0
            else np.nan
        )
        weighted_uv_rep = (
            rep_val / rep_wgt
            if pd.notna(rep_wgt) and rep_wgt > 0
            else np.nan
        )
        coverage_pct = (
            100.0 * matched_val / total_val
            if pd.notna(total_val) and total_val > 0 and pd.notna(matched_val)
            else np.nan
        )

        uv_series = valid_g["unit_value_usd_per_kg"].dropna()
        summary_rows.append(
            {
                "period": period,
                "cmdCode": cmd_code,
                "flowCode": flow_code,
                "n_bilateral_rows": len(g),
                "n_valid_wgt": len(valid_g),
                "n_reported_wgt": len(rep_g),
                "n_estimated_wgt": len(est_g),
                "n_outliers_iqr": int(g["uv_outlier_iqr"].sum()),
                "total_value_usd": total_val,
                "matched_value_usd": matched_val,
                "matched_net_wgt_kg": matched_wgt,
                "value_wgt_coverage_pct": coverage_pct,
                "weighted_uv_usd_per_kg": weighted_uv,
                "weighted_uv_reported_only": weighted_uv_rep,
                "p25_uv_usd_per_kg": uv_series.quantile(0.25) if len(uv_series) else np.nan,
                "median_uv_usd_per_kg": uv_series.median() if len(uv_series) else np.nan,
                "p75_uv_usd_per_kg": uv_series.quantile(0.75) if len(uv_series) else np.nan,
            }
        )

    summary_df = pd.DataFrame(summary_rows)
    return bilateral_df, world_df, summary_df


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def main() -> None:
    mode = "keyed API" if API_KEY else "public preview (500 rows/call max)"
    print(f"Running UN Comtrade v1 extraction via {mode}...")

    frames = []
    quota_hit = False
    with requests.Session() as session:
        for period in PERIODS:
            for cmd_code in CMD_CODES:
                for reporter in REPORTER_CODES:
                    if quota_hit:
                        break
                    print(f"Fetching {period} / {cmd_code} / reporter {reporter}...")
                    try:
                        df_part = fetch_slice(
                            session, period=period, cmd_code=cmd_code,
                            reporter_code=reporter,
                        )
                    except QuotaExhausted as exc:
                        print(f"\n[QUOTA] Call volume exhausted: {exc}")
                        print("Cached slices are kept; re-run later to resume.\n")
                        quota_hit = True
                        break
                    print(f"  -> {len(df_part):,} rows")
                    if not df_part.empty:
                        frames.append(df_part)
                    time.sleep(MIN_INTERVAL_SEC)
                if quota_hit:
                    break
            if quota_hit:
                break

    if not frames:
        print("No data returned. Check period availability, reporter codes, or API key.")
        return

    raw_df = pd.concat(frames, ignore_index=True)
    bilateral_df, world_df, summary_df = clean_and_compute_unit_values(raw_df)

    bilateral_path = OUTPUT_DIR / "bilateral_trade_unit_values.csv"
    world_path = OUTPUT_DIR / "world_totals.csv"
    summary_path = OUTPUT_DIR / "summary_by_hs_flow_year.csv"

    bilateral_df.to_csv(bilateral_path, index=False)
    world_df.to_csv(world_path, index=False)
    summary_df.to_csv(summary_path, index=False)

    print(f"\nSaved {len(bilateral_df):,} bilateral rows -> {bilateral_path}")
    print(f"Saved {len(world_df):,} world rows      -> {world_path}")
    print(f"Saved {len(summary_df):,} summary rows    -> {summary_path}\n")

    if not summary_df.empty:
        display_cols = [
            "period", "cmdCode", "flowCode", "n_valid_wgt",
            "value_wgt_coverage_pct", "weighted_uv_usd_per_kg",
            "weighted_uv_reported_only", "median_uv_usd_per_kg",
        ]
        print(summary_df[display_cols].round(2).to_string(index=False))


if __name__ == "__main__":
    main()
