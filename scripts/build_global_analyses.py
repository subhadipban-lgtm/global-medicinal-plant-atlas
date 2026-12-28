#!/usr/bin/env python3
"""Aggregate the worldwide GBIF harvest into global-scale analysis tables.

Reads data/raw/gbif_occurrences_global/ (written by harvest_gbif_occurrences.py --global),
flags each record inside/outside the Mekong basin, and writes:

  data/processed/occurrences_global.csv          one row per worldwide record, with basin_flag
                                                 (local build material: gitignored, too large and record-level)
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

import numpy as np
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
    geom = shape(fc["features"][0]["geometry"])
    shapely.prepare(geom)
    return geom


def taxon_lookup() -> dict[str, dict]:
    rows = L.read_csv(L.PROCESSED / "species_master.csv")
    return {str(r["gbif_taxon_key"]): r for r in rows if r.get("gbif_taxon_key")}


def harvest_files() -> list[tuple[str, Path]]:
    """One file per taxon key; the JSON-lines file wins over an older single-JSON checkpoint."""
    files: dict[str, Path] = {}
    for path in sorted(RAW.glob("*.json.gz")):
        files[path.name.split(".")[0]] = path
    for path in sorted(RAW.glob("*.jsonl.gz")):
        files[path.name.split(".")[0]] = path
    return sorted(files.items())


def iter_records(path: Path):
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        if path.name.endswith(".jsonl.gz"):
            for line in fh:
                if line.strip():
                    yield json.loads(line)
        else:
            yield from json.load(fh).get("records", [])


def batched(it, size: int = 50_000):
    batch = []
    for x in it:
        batch.append(x)
        if len(batch) == size:
            yield batch
            batch = []
    if batch:
        yield batch


def harvest_stream(taxa: dict[str, dict]):
    """Flat (taxon_key, species_row, record) stream over the API-harvest checkpoints."""
    for key, path in harvest_files():
        sp = taxa.get(key)
        if sp is None:
            continue
        n = 0
        for rec in iter_records(path):
            n += 1
            yield key, sp, rec
        print(f"  {sp['species_id']:34} {n:8d} records", flush=True)


def main() -> int:
    if not RAW.exists():
        print(f"no worldwide harvest at {RAW}; run harvest_gbif_occurrences.py --global first")
        return 0
    return run(harvest_stream(taxon_lookup()))


def run(records) -> int:
    """Aggregate a flat (taxon_key, species_row, record) stream into the global tables.

    Both routes feed this: the occurrence-search harvest and a GBIF download
    archive (scripts/build_global_from_download.py), so the aggregation itself
    exists once.
    """
    basin = basin_geometry()
    seen: set[int | str] = set()
    n_total = n_in = n_out = 0
    n_duplicates = 0
    by_sp: dict[str, dict] = {}
    cells: dict[tuple[int, int], dict] = {}
    by_country: dict[str, dict] = {}

    # Streamed: records are flagged and written a batch at a time, and only the
    # aggregates are kept in memory, so ~4M worldwide records fit in a few hundred MB.
    occ_path = L.PROCESSED / "occurrences_global.csv"
    occ_path.parent.mkdir(parents=True, exist_ok=True)
    with occ_path.open("w", encoding="utf-8", newline="") as out_fh:
        writer = csv.DictWriter(out_fh, fieldnames=OCC_COLS, lineterminator="\n")
        writer.writeheader()
        for batch in batched(records):
            keep = []
            for key, sp, rec in batch:
                oid_raw = rec.get("occurrenceID") or ""
                key_raw = str(rec.get("key") or "")
                oid = str(oid_raw)
                if key_raw:
                    dedupe_key: int | str = int(key_raw) if key_raw.isdigit() else key_raw
                else:
                    dedupe_key = oid
                if dedupe_key in seen:
                    n_duplicates += 1
                    continue
                seen.add(dedupe_key)
                keep.append((oid, key, sp, rec))
            coords = [(i, float(r.get("decimalLongitude")), float(r.get("decimalLatitude")))
                      for i, (_, _, _, r) in enumerate(keep)
                      if r.get("decimalLongitude") is not None and r.get("decimalLatitude") is not None]
            inside = set()
            if coords:
                idx, xs, ys = zip(*coords)
                hits = shapely.contains_xy(basin, np.array(xs), np.array(ys))
                inside = {i for i, h in zip(idx, hits) if h}
            has_xy = {c[0] for c in coords}
            for i, (oid, key, sp, rec) in enumerate(keep):
                lon, lat = rec.get("decimalLongitude"), rec.get("decimalLatitude")
                flag = ("no_coordinates" if i not in has_xy
                        else "in_basin" if i in inside else "outside_basin")
                row = {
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
                }
                writer.writerow(row)
                n_total += 1
                n_in += flag == "in_basin"
                n_out += flag == "outside_basin"

                s_ = by_sp.setdefault(sp["species_id"], {
                    "accepted_name": sp["accepted_name"], "n": 0, "in": 0, "out": 0, "none": 0,
                    "countries": set()})
                s_["n"] += 1
                s_["in" if flag == "in_basin" else "out" if flag == "outside_basin" else "none"] += 1
                code = row["countryCode"]
                if code:
                    s_["countries"].add(code)
                    c_ = by_country.setdefault(code, {"country": row["country"], "n": 0,
                                                      "species": set(), "in": 0})
                    c_["n"] += 1
                    c_["species"].add(sp["species_id"])
                    c_["in"] += flag == "in_basin"
                if flag != "no_coordinates":
                    ci, cj = int(float(lat) // GRID_DEG), int(float(lon) // GRID_DEG)
                    cell = cells.setdefault((ci, cj), {
                        "cell_lat": round(ci * GRID_DEG + GRID_DEG / 2, 3),
                        "cell_lon": round(cj * GRID_DEG + GRID_DEG / 2, 3),
                        "n_records": 0, "species": set(), "in_basin": False,
                    })
                    cell["n_records"] += 1
                    cell["species"].add(sp["species_id"])
                    if flag == "in_basin":
                        cell["in_basin"] = True

    if not n_total:
        print("worldwide harvest is empty")
        return 0

    # Per species: worldwide counts, basin share, country reach.
    sp_rows = [{
        "species_id": sid,
        "accepted_name": v["accepted_name"],
        "n_records_global": v["n"],
        "n_in_basin": v["in"],
        "n_outside_basin": v["out"],
        "n_no_coordinates": v["none"],
        "n_countries_global": len(v["countries"]),
        "countries_global": ";".join(sorted(v["countries"])),
    } for sid, v in by_sp.items()]
    sp_rows.sort(key=lambda r: (-r["n_records_global"], r["species_id"]))
    L.write_csv(L.PROCESSED / "global_summary_by_species.csv", sp_rows)

    # Worldwide 0.5-degree cell aggregation.
    grid_rows = [{
        "cell_lat": c["cell_lat"], "cell_lon": c["cell_lon"],
        "n_records": c["n_records"], "n_species": len(c["species"]),
        "in_basin": "yes" if c["in_basin"] else "no",
    } for c in cells.values()]
    grid_rows.sort(key=lambda r: (-r["n_records"], r["cell_lat"], r["cell_lon"]))
    L.write_csv(L.PROCESSED / "global_grid_summary.csv", grid_rows)

    # Worldwide reach per country.
    country_rows = [{
        "countryCode": code,
        "country": v["country"],
        "n_records": v["n"],
        "n_species": len(v["species"]),
        "n_in_basin": v["in"],
    } for code, v in by_country.items()]
    country_rows.sort(key=lambda r: (-r["n_records"], r["countryCode"]))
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
        "n_records_global": n_total,
        "n_species_with_records": len(sp_rows),
        "n_in_basin": n_in,
        "n_outside_basin": n_out,
        "n_countries": len(country_rows),
        "n_cells": len(grid_rows),
        "top_countries": [{"countryCode": r["countryCode"], "n_records": r["n_records"]} for r in country_rows[:10]],
        "n_duplicates_dropped": n_duplicates,
    }
    L.write_json(L.PROCESSED / "global_analysis_summary.json", summary)
    print(json.dumps(summary, indent=1)[:800])
    print(f"  duplicates dropped: {n_duplicates}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
