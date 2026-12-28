#!/usr/bin/env python3
"""Aggregate a GBIF SIMPLE_CSV download archive into the global analysis tables.

The alternative to paging the occurrence search API taxon by taxon
(harvest_gbif_occurrences.py --global): one download request covers every atlas
taxon, GBIF builds the archive server-side, and the archive carries a citable
DOI. Make the request with scripts/make_gbif_download_predicate.py.

The aggregation itself is build_global_analyses.run(), shared with the search
harvest, so both routes produce the same tables from the same code.

Two fields the search API returns are not in SIMPLE_CSV:
  country     — resolved here from countryCode via GBIF's country enumeration
  datasetName — left empty; it is only written to the gitignored record-level
                CSV and is not used by any published table. --dataset-names
                resolves it from the GBIF registry (one request per dataset).

Usage:
  python scripts/build_global_from_download.py <download.zip> [--dataset-names]
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import sys
import urllib.request
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import atlas_lib as L  # noqa: E402
import build_global_analyses as G  # noqa: E402

UA = "global-medicinal-plant-atlas/1.0 (https://github.com/subhadipban-lgtm/global-medicinal-plant-atlas)"
COUNTRY_CACHE = L.RAW / "gbif_countries.json"


def country_names() -> dict[str, str]:
    """iso2 -> country title, as GBIF's own enumeration gives it (cached)."""
    if COUNTRY_CACHE.exists():
        return json.loads(COUNTRY_CACHE.read_text(encoding="utf-8"))
    req = urllib.request.Request("https://api.gbif.org/v1/enumeration/country",
                                 headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        data = json.loads(r.read())
    names = {c["iso2"]: c["title"] for c in data if c.get("iso2") and c.get("title")}
    COUNTRY_CACHE.parent.mkdir(parents=True, exist_ok=True)
    COUNTRY_CACHE.write_text(json.dumps(names, indent=1, ensure_ascii=False), encoding="utf-8")
    return names


def dataset_title(key: str, cache: dict[str, str]) -> str:
    if key not in cache:
        try:
            req = urllib.request.Request(f"https://api.gbif.org/v1/dataset/{key}",
                                         headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=60) as r:
                cache[key] = json.loads(r.read()).get("title", "")
        except Exception:
            cache[key] = ""
    return cache[key]


def taxon_index() -> tuple[dict[str, dict], dict[str, dict]]:
    """(key -> row) for species-level taxa, (lowercased genus -> row) for genus-level ones.

    Two atlas rows can share one GBIF key (Holarrhena pubescens, recorded in
    same_gbif_taxon_as); the later row wins, as in build_global_analyses.taxon_lookup.
    """
    by_key: dict[str, dict] = {}
    by_genus: dict[str, dict] = {}
    for r in L.read_csv(L.PROCESSED / "species_master.csv"):
        key = (r.get("gbif_taxon_key") or "").strip()
        if not key or r.get("gbif_match_type") == "HIGHERRANK":
            continue
        if r.get("taxon_rank") == "genus":
            by_genus[(r.get("genus") or r["accepted_name"]).strip().lower()] = r
        else:
            by_key[key] = r
    return by_key, by_genus


def stream(archive: Path, resolve_dataset_names: bool):
    """Yield (taxon_key, species_row, API-shaped record) from the archive."""
    by_key, by_genus = taxon_index()
    countries = country_names()
    ds_cache: dict[str, str] = {}
    unmatched = 0

    def num(v: str):
        return float(v) if v not in ("", "\\N") else None

    with zipfile.ZipFile(archive) as zf:
        members = [n for n in zf.namelist() if n.lower().endswith(".csv")]
        if not members:
            sys.exit(f"{archive}: no .csv member; is this a SIMPLE_CSV download?")
        with zf.open(members[0]) as raw:
            # SIMPLE_CSV is tab-delimited and escapes tabs and newlines inside values,
            # so quote characters are literal data: QUOTE_NONE keeps them intact.
            reader = csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8", newline=""),
                                    delimiter="\t", quoting=csv.QUOTE_NONE)
            total = matched = 0
            for rec in reader:
                total += 1
                sp = (by_key.get(rec.get("speciesKey") or "")
                      or by_key.get(rec.get("taxonKey") or "")
                      or by_genus.get((rec.get("genus") or "").strip().lower()))
                if sp is None:
                    unmatched += 1
                    continue
                matched += 1
                code = rec.get("countryCode") or ""
                yield sp["gbif_taxon_key"], sp, {
                    "occurrenceID": rec.get("occurrenceID") or "",
                    "key": rec.get("gbifID") or "",
                    "basisOfRecord": rec.get("basisOfRecord") or "",
                    "eventDate": rec.get("eventDate") or "",
                    "year": rec.get("year") or "",
                    "decimalLatitude": num(rec.get("decimalLatitude") or ""),
                    "decimalLongitude": num(rec.get("decimalLongitude") or ""),
                    "coordinateUncertaintyInMeters": rec.get("coordinateUncertaintyInMeters") or "",
                    "country": countries.get(code, code),
                    "countryCode": code,
                    "stateProvince": rec.get("stateProvince") or "",
                    "datasetKey": rec.get("datasetKey") or "",
                    "datasetName": (dataset_title(rec["datasetKey"], ds_cache)
                                    if resolve_dataset_names and rec.get("datasetKey") else ""),
                }
            print(f"  archive rows read: {total}; matched: {matched}; unmatched/no atlas taxon: {unmatched}",
                  flush=True)
            if unmatched:
                print(f"  note: {unmatched} records matched no atlas taxon and were skipped", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("archive", type=Path, help="the SIMPLE_CSV .zip from GBIF")
    ap.add_argument("--dataset-names", action="store_true",
                    help="resolve datasetName from the GBIF registry (one request per dataset)")
    args = ap.parse_args()
    if not args.archive.exists():
        sys.exit(f"{args.archive}: not found")
    return G.run(stream(args.archive, args.dataset_names))


if __name__ == "__main__":
    sys.exit(main())
