"""Emit web/data/comtrade_network.json for the trade network map.

Reads the Comtrade extract produced by scripts/fetch_comtrade_unit_values.py
and joins it to Natural Earth country outlines for country centroids.

Run after the fetch script:
    python scripts/fetch_comtrade_unit_values.py
    python scripts/build_trade_network.py

Natural Earth is public domain (https://www.naturalearthdata.com/about/terms-of-use/).
"""

from __future__ import annotations

import json
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
TRADE_DIR = ROOT / "data" / "raw" / "comtrade"
BILATERAL = TRADE_DIR / "bilateral_trade_unit_values.csv"
SUMMARY = TRADE_DIR / "summary_by_hs_flow_year.csv"
MATERIAL_TABLE = ROOT / "data" / "processed" / "trade_material_summary.csv"
CENTROID_CACHE = ROOT / "data" / "raw" / "baselayers" / "ne_50m_admin_0_countries_v5.1.2.geojson"
OUT = ROOT / "web" / "data" / "comtrade_network.json"

# Pinned tag, same Natural Earth release fetch_baselayers.py uses.
NE_URL = (
    "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/v5.1.2/geojson/"
    "ne_50m_admin_0_countries.geojson"
)

# Comtrade uses S19 for Kosovo; Natural Earth carries it as KOS.
ISO_ALIASES = {"S19": "KOS"}

# Short labels for the commodity codes, raw material first. The code stays on the
# link so the page can filter on it; this is what people read.
MATERIAL_LABELS = {
    "1211": "Plants and plant parts",
    "1301": "Gums and resins",
    "1302": "Saps and extracts",
    "3301": "Essential oils",
    "300490": "Medicaments",
    "210690": "Food preparations",
}


def ring_area(ring: list[list[float]]) -> float:
    area = 0.0
    for i in range(len(ring) - 1):
        x1, y1 = ring[i][0], ring[i][1]
        x2, y2 = ring[i + 1][0], ring[i + 1][1]
        area += x1 * y2 - x2 * y1
    return area / 2.0


def ring_centroid(ring: list[list[float]]) -> tuple[float, float]:
    area = ring_area(ring)
    if area == 0:
        xs = [p[0] for p in ring]
        ys = [p[1] for p in ring]
        return sum(ys) / len(ys), sum(xs) / len(xs)
    cx = cy = 0.0
    for i in range(len(ring) - 1):
        x1, y1 = ring[i][0], ring[i][1]
        x2, y2 = ring[i + 1][0], ring[i + 1][1]
        cross = x1 * y2 - x2 * y1
        cx += (x1 + x2) * cross
        cy += (y1 + y2) * cross
    return cy / (6 * area), cx / (6 * area)  # lat, lon


def geometry_centroid(geom: dict) -> tuple[float, float] | None:
    if not geom:
        return None
    if geom["type"] == "Polygon":
        rings = [geom["coordinates"][0]]
    elif geom["type"] == "MultiPolygon":
        rings = [poly[0] for poly in geom["coordinates"]]
    else:
        return None
    rings = [r for r in rings if len(r) >= 3]
    if not rings:
        return None
    largest = max(rings, key=lambda r: abs(ring_area(r)))
    return ring_centroid(largest)


def load_centroids() -> dict[str, tuple[float, float]]:
    if not CENTROID_CACHE.exists():
        CENTROID_CACHE.parent.mkdir(parents=True, exist_ok=True)
        print(f"Downloading Natural Earth countries -> {CENTROID_CACHE.name}")
        with urllib.request.urlopen(NE_URL, timeout=120) as resp:
            CENTROID_CACHE.write_bytes(resp.read())

    geo = json.loads(CENTROID_CACHE.read_text(encoding="utf-8"))
    out: dict[str, tuple[float, float]] = {}
    for feature in geo["features"]:
        props = feature["properties"]
        keys = [props.get("ISO_A3"), props.get("ADM0_A3")]
        centroid = geometry_centroid(feature.get("geometry"))
        if centroid is None:
            continue
        for key in keys:
            if key and key != "-99":
                out.setdefault(key, centroid)
    return out


def write_material_table() -> None:
    """Committed per-material totals, so the numbers exist outside the raw cache."""
    if not SUMMARY.exists():
        print("No summary table yet; skipping trade_material_summary.csv")
        return
    summary = pd.read_csv(SUMMARY)
    summary.insert(1, "material", summary["cmdCode"].astype(str).map(
        lambda c: MATERIAL_LABELS.get(c, c)
    ))
    MATERIAL_TABLE.parent.mkdir(parents=True, exist_ok=True)
    summary.to_csv(MATERIAL_TABLE, index=False)
    print(f"{len(summary)} rows -> {MATERIAL_TABLE.relative_to(ROOT)}")


def main() -> None:
    if not BILATERAL.exists():
        raise SystemExit(
            f"{BILATERAL} not found. Run scripts/fetch_comtrade_unit_values.py first."
        )

    df = pd.read_csv(BILATERAL)
    df = df[df["primaryValue"].notna() & (df["primaryValue"] > 0)].copy()
    if df.empty:
        raise SystemExit("No usable trade rows (primaryValue > 0) in the extract.")

    centroids = load_centroids()

    nodes: dict[str, dict] = {}
    links: list[dict] = []
    missing: set[str] = set()

    for row in df.itertuples(index=False):
        reporter_iso = ISO_ALIASES.get(str(row.reporterISO), str(row.reporterISO))
        partner_iso = ISO_ALIASES.get(str(row.partnerISO), str(row.partnerISO))

        for iso, name, is_reporter in (
            (reporter_iso, row.reporterDesc, True),
            (partner_iso, row.partnerDesc, False),
        ):
            if iso not in centroids:
                missing.add(iso)
                continue
            node = nodes.setdefault(
                iso,
                {
                    "iso3": iso,
                    "name": name if isinstance(name, str) else iso,
                    "lat": round(centroids[iso][0], 4),
                    "lon": round(centroids[iso][1], 4),
                    "reporter": False,
                    "value_usd": 0.0,
                },
            )
            node["reporter"] = node["reporter"] or is_reporter

        if reporter_iso not in centroids or partner_iso not in centroids:
            continue

        # Imports (M) flow partner -> reporter; exports (X) flow reporter -> partner.
        if row.flowCode == "M":
            source, target = partner_iso, reporter_iso
        else:
            source, target = reporter_iso, partner_iso

        value = float(row.primaryValue)
        nodes[source]["value_usd"] += value
        nodes[target]["value_usd"] += value

        uv = getattr(row, "unit_value_usd_per_kg", None)
        links.append(
            {
                "source": source,
                "target": target,
                "reporter": reporter_iso,
                "partner": partner_iso,
                "flow": row.flowCode,
                "period": str(row.period),
                "cmdCode": str(row.cmdCode),
                "material": MATERIAL_LABELS.get(str(row.cmdCode), str(row.cmdCode)),
                "value_usd": round(value, 2),
                "net_wgt_kg": None if pd.isna(row.netWgt) else round(float(row.netWgt), 2),
                "uv_usd_per_kg": None if pd.isna(uv) else round(float(uv), 3),
            }
        )

    for node in nodes.values():
        node["value_usd"] = round(node["value_usd"], 2)

    payload = {
        "meta": {
            "source": "UN Comtrade v1 (public preview)",
            "built": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            "periods": sorted({link["period"] for link in links}),
            "hs_codes": sorted({link["cmdCode"] for link in links}),
            "materials": [
                {"code": code, "label": MATERIAL_LABELS.get(code, code)}
                for code in sorted({link["cmdCode"] for link in links})
            ],
            "n_links": len(links),
            "missing_centroids": sorted(missing),
            "note": "Imports flow partner to reporter; exports flow reporter to partner.",
        },
        "nodes": sorted(nodes.values(), key=lambda n: -n["value_usd"]),
        "links": links,
    }

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")

    print(
        f"{len(links)} links, {len(nodes)} nodes -> {OUT.relative_to(ROOT)} "
        f"({OUT.stat().st_size / 1024:.0f} KB)"
    )
    if missing:
        print(f"No centroid for {sorted(missing)}; those rows are dropped.")

    write_material_table()


if __name__ == "__main__":
    main()
