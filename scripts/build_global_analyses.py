#!/usr/bin/env python3
"""Aggregate the worldwide GBIF harvest into global-scale analysis tables.

Reads data/raw/gbif_occurrences_global/ (written by harvest_gbif_occurrences.py --global),
flags each record inside/outside the Mekong basin, and writes:

  data/processed/occurrences_global.csv          one row per worldwide record, with basin_flag
  data/processed/global_summary_by_species.csv   per species: worldwide counts, basin share, country reach
  data/processed/global_grid_summary.csv         0.5-degree cell aggregation worldwide
  data/processed/global_country_summary.csv      worldwide reach per country
  data/processed/global_analysis_summary.json    headline totals
  data/geo/occurrences_global.geojson            generalised worldwide points for the map

Nothing here overwrites the six-country tables in data/processed.
"""
from __future__ import annotations

import collections
import csv
import gzip
import json
import sys
from pathlib import Path

import shapely
from shapely.geometry import shape

sys.path.insert(0, str(Path(__file__).resolve().parent))
import atlas_lib as L  # noqa: E402

RAW = L.RAW / "gbif_occurrences_global"
GRID_DEG = 0.5

OCC_COLS = [
    "occurrenceID", "species_id", "accepted_name", "gbif_taxon_key", "basisOfRecord",
    "eventDate", "year", "decimalLatitude", "decimalLongitude",
    "coordinateUncertaintyInMeters", "country", "countryCode", "stateProvince",
    "datasetKey", "datasetName", "basin_flag",
]


def basin_geometry():
    fc = json.loads((L.GEO / "mekong_basin.geojson").read_text(encoding="utf-8"))
    return shape(fc["features"][0]["geometry"])


def taxon_lookup() -> dict[str, dict]:
    rows = L.read_csv(L.PROCESSED / "species_master.csv")
    return {str(r["gbif_taxon_key"]): r for r in rows if r.get("gbif_taxon_key")}


def load_records(taxa: dict[str, dict]):
    """Yield (taxon_key, species_row, record) for every harvested file."""
    for path in sorted(RAW.glob("*.json.gz")):
        key = path.name.split(".")[0]
        row = taxa.get(key)
        if row is None:
            continue
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            payload = json.load(fh)
        for rec in payload.get("records", []):
            yield key, row, rec


def main() -> int:
    if not RAW.exists():
        print(f"no worldwide harvest at {RAW}; run harvest_gbif_occurrences.py --global first")
        return 0

    basin = basin_geometry()
    taxa = taxon_lookup()
    seen: set[str] = set()
    rows: list[dict] = []

    for key, sp, rec in load_records(taxa):
        oid = str(rec.get("occurrenceID") or rec.get("key") or "")
        if oid:
            if oid in seen:
                continue
            seen.add(oid)
        lon, lat = rec.get("decimalLongitude"), rec.get("decimalLatitude")
        if lon is None or lat is None:
            flag = "no_coordinates"
        else:
            flag = "in_basin" if shapely.contains_xy(basin, float(lon), float(lat)) else "outside_basin"
        rows.append({
            "occurrenceID": oid,
            "species_id": sp["species_id"],
            "accepted_name": sp["accepted_name"],
            "gbif_taxon_key": key,
            "basisOfRecord": rec.get("basisOfRecord") or "",
            "eventDate": rec.get("eventDate") or "",
            "year": rec.get("year") or "",
            "decimalLatitude": lat if lat is not None else "",
            "decimalLongitude": lon if lon is not None else "",
            "coordinateUncertaintyInMeters": rec.get("coordinateUncertaintyInMeters") or "",
            "country": rec.get("country") or "",
            "countryCode": rec.get("countryCode") or "",
            "stateProvince": rec.get("stateProvince") or "",
            "datasetKey": rec.get("datasetKey") or "",
            "datasetName": rec.get("datasetName") or "",
            "basin_flag": flag,
        })

    if not rows:
        print("worldwide harvest is empty")
        return 0

    L.write_csv(L.PROCESSED / "occurrences_global.csv", rows, OCC_COLS)

    # Per species: worldwide counts, basin share, country reach.
    by_sp: dict[str, list[dict]] = collections.defaultdict(list)
    for r in rows:
        by_sp[r["species_id"]].append(r)
    sp_rows = []
    for sid, recs in by_sp.items():
        countries = sorted({r["countryCode"] for r in recs if r["countryCode"]})
        sp_rows.append({
            "species_id": sid,
            "accepted_name": recs[0]["accepted_name"],
            "n_records_global": len(recs),
            "n_in_basin": sum(1 for r in recs if r["basin_flag"] == "in_basin"),
            "n_outside_basin": sum(1 for r in recs if r["basin_flag"] == "outside_basin"),
            "n_no_coordinates": sum(1 for r in recs if r["basin_flag"] == "no_coordinates"),
            "n_countries_global": len(countries),
            "countries_global": ";".join(countries),
        })
    sp_rows.sort(key=lambda r: -r["n_records_global"])
    L.write_csv(L.PROCESSED / "global_summary_by_species.csv", sp_rows)

    # Worldwide 0.5-degree cell aggregation.
    cells: dict[tuple[int, int], dict] = {}
    for r in rows:
        if r["basin_flag"] == "no_coordinates":
            continue
        lat, lon = float(r["decimalLatitude"]), float(r["decimalLongitude"])
        ci, cj = int(lat // GRID_DEG), int(lon // GRID_DEG)
        cell = cells.setdefault((ci, cj), {
            "cell_lat": round(ci * GRID_DEG + GRID_DEG / 2, 3),
            "cell_lon": round(cj * GRID_DEG + GRID_DEG / 2, 3),
            "n_records": 0, "species": set(), "in_basin": False,
        })
        cell["n_records"] += 1
        cell["species"].add(r["species_id"])
        if r["basin_flag"] == "in_basin":
            cell["in_basin"] = True
    grid_rows = [{
        "cell_lat": c["cell_lat"], "cell_lon": c["cell_lon"],
        "n_records": c["n_records"], "n_species": len(c["species"]),
        "in_basin": "yes" if c["in_basin"] else "no",
    } for c in cells.values()]
    grid_rows.sort(key=lambda r: -r["n_records"])
    L.write_csv(L.PROCESSED / "global_grid_summary.csv", grid_rows)

    # Worldwide reach per country.
    by_country: dict[str, list[dict]] = collections.defaultdict(list)
    for r in rows:
        if r["countryCode"]:
            by_country[r["countryCode"]].append(r)
    country_rows = [{
        "countryCode": code,
        "country": recs[0]["country"],
        "n_records": len(recs),
        "n_species": len({r["species_id"] for r in recs}),
        "n_in_basin": sum(1 for r in recs if r["basin_flag"] == "in_basin"),
    } for code, recs in by_country.items()]
    country_rows.sort(key=lambda r: -r["n_records"])
    L.write_csv(L.PROCESSED / "global_country_summary.csv", country_rows)

    # Generalised map points: one feature per occupied cell, weighted by record count.
    features = [{
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [r["cell_lon"], r["cell_lat"]]},
        "properties": {"n": r["n_records"], "s": r["n_species"], "b": 1 if r["in_basin"] == "yes" else 0},
    } for r in grid_rows]
    (L.GEO / "occurrences_global.geojson").write_text(json.dumps({
        "type": "FeatureCollection",
        "name": "occurrences_global",
        "cell_size_degrees": GRID_DEG,
        "note": "Worldwide atlas records, generalised to one point per 0.5-degree cell.",
        "features": features,
    }), encoding="utf-8")

    summary = {
        "cell_size_degrees": GRID_DEG,
        "n_records_global": len(rows),
        "n_species_with_records": len(sp_rows),
        "n_in_basin": sum(1 for r in rows if r["basin_flag"] == "in_basin"),
        "n_outside_basin": sum(1 for r in rows if r["basin_flag"] == "outside_basin"),
        "n_countries": len(country_rows),
        "n_cells": len(grid_rows),
        "top_countries": [{"countryCode": r["countryCode"], "n_records": r["n_records"]} for r in country_rows[:10]],
    }
    L.write_json(L.PROCESSED / "global_analysis_summary.json", summary)
    print(json.dumps(summary, indent=1)[:800])
    return 0


if __name__ == "__main__":
    sys.exit(main())
