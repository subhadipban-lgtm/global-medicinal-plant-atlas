#!/usr/bin/env python3
"""Harvest georeferenced GBIF occurrences for every species-level atlas taxon.

Records are pulled from the GBIF occurrence search API (one taxon at a time,
300 records per page) for the six basin countries. A field subset of each
record is stored verbatim, per taxon, as gzipped JSON under
data/raw/gbif_occurrences/. The harvest is resume-safe: a taxon whose
checkpoint exists is skipped, so an interrupted run continues where it stopped.

With --global the country filter is dropped and output goes to
data/raw/gbif_occurrences_global/ as one gzipped JSON-lines file per taxon
(<key>.jsonl.gz, one record per line), streamed to disk so a taxon with ~1M
records never sits in memory. The search API cannot page past 100,000 records,
so a taxon above MAX_PER_QUERY is split into latitude bands, halved until each
band is under the limit, and records are de-duplicated by GBIF key. Earlier
global checkpoints in the single-JSON format (<key>.json.gz) still count as done.

Usage: python scripts/harvest_gbif_occurrences.py [--global] [--taxon-key K ...] [--force]
"""
from __future__ import annotations

import argparse
import csv
import gzip
import http.client
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPECIES_MASTER = ROOT / "data" / "processed" / "species_master.csv"
OUT_DIR = ROOT / "data" / "raw" / "gbif_occurrences"
SUMMARY = OUT_DIR / "_harvest_summary.json"

API = "https://api.gbif.org/v1/occurrence/search"
COUNTRIES = ["TH", "LA", "VN", "KH", "MM", "CN"]
PAGE = 300
API_OFFSET_LIMIT = 100_000  # the search API refuses offset + limit beyond this
MAX_PER_QUERY = 99_000      # split a query into latitude bands above this
MIN_BAND_DEG = 0.001     # a band this narrow is fetched as is, even if over the limit
JSONL = False            # set by --global
UA = "global-medicinal-plant-atlas/1.0 (https://github.com/subhadipban-lgtm/global-medicinal-plant-atlas)"
FIELDS = [
    "key", "occurrenceID", "basisOfRecord", "eventDate", "year", "month", "day",
    "scientificName", "acceptedScientificName", "acceptedTaxonKey", "taxonKey", "taxonRank",
    "kingdom", "family", "genus", "species",
    "decimalLatitude", "decimalLongitude", "coordinateUncertaintyInMeters", "coordinatePrecision",
    "geodeticDatum", "country", "countryCode", "stateProvince", "county", "locality",
    "recordedBy", "identifiedBy", "occurrenceStatus", "establishmentMeans", "associatedReferences",
    "license", "rightsHolder", "institutionCode", "collectionCode", "catalogNumber",
    "datasetKey", "datasetName", "publishingOrgKey", "publishingCountry",
    "iucnRedListCategory", "issue", "taxonomicStatus", "mediaType", "dateIdentified",
]


def log(msg: str) -> None:
    print(f"[{datetime.now(timezone.utc):%H:%M:%S}] {msg}", flush=True)


def fetch_json(url: str, retries: int = 8) -> dict:
    delay = 2.0
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < retries:
                retry_after = e.headers.get("Retry-After")
                wait = max(float(retry_after) if retry_after else 0.0, delay)
                log(f"    HTTP {e.code}; retrying in {wait:.0f}s")
                time.sleep(wait)
                delay = min(delay * 2, 90)
                continue
            raise
        except (OSError, http.client.HTTPException, json.JSONDecodeError) as e:
            if attempt < retries:
                log(f"    network error {e}; retrying in {delay:.0f}s")
                time.sleep(delay)
                delay = min(delay * 2, 90)
                continue
            raise
    raise RuntimeError("unreachable")


def page_url(taxon_key: int, offset: int, lat: tuple[float, float] | None = None, limit: int = PAGE) -> str:
    params = [("taxonKey", taxon_key)]
    if COUNTRIES:
        params += [("country", c) for c in COUNTRIES]
    params += [("hasCoordinate", "true"), ("hasGeospatialIssue", "false")]
    if lat is not None:
        params.append(("decimalLatitude", f"{lat[0]:g},{lat[1]:g}"))
    params += [("limit", limit), ("offset", offset)]
    return API + "?" + urllib.parse.urlencode(params)


def count(taxon_key: int, lat: tuple[float, float] | None = None) -> int:
    return int(fetch_json(page_url(taxon_key, 0, lat, limit=0)).get("count", 0))


def lat_bands(taxon_key: int, lo: float = -90.0, hi: float = 90.0) -> list[tuple[tuple[float, float], int]]:
    """Latitude bands covering [lo, hi], each holding at most MAX_PER_QUERY records.

    GBIF ranges are inclusive at both ends, so a record exactly on a shared edge
    can come back twice; the caller de-duplicates by GBIF key.
    """
    n = count(taxon_key, (lo, hi))
    if n == 0:
        return []
    if n <= MAX_PER_QUERY or hi - lo <= MIN_BAND_DEG:
        return [((lo, hi), n)]
    mid = round((lo + hi) / 2, 4)
    return lat_bands(taxon_key, lo, mid) + lat_bands(taxon_key, mid, hi)


def harvest_streamed(taxon_key: int, path: Path) -> dict:
    """Global mode: stream records to <path> as JSON lines, splitting large taxa by latitude."""
    total = count(taxon_key)
    bands = [(None, total)] if total <= MAX_PER_QUERY else lat_bands(taxon_key)
    seen: set[int] = set()
    fetched = pages = truncated = 0
    tmp = path.with_name(path.name + ".part")
    with gzip.open(tmp, "wt", encoding="utf-8") as fh:
        for lat, n in bands:
            if n > MAX_PER_QUERY:
                truncated += n - MAX_PER_QUERY
            offset = 0
            while True:
                data = fetch_json(page_url(taxon_key, offset, lat))
                results = data.get("results", [])
                pages += 1
                offset += len(results)
                for rec in results:
                    k = rec.get("key")
                    if k in seen:
                        continue
                    seen.add(k)
                    fh.write(json.dumps({f: rec.get(f) for f in FIELDS}, ensure_ascii=False) + "\n")
                    fetched += 1
                if (not results or data.get("endOfRecords", True) or offset >= data.get("count", 0)
                        or offset + PAGE > API_OFFSET_LIMIT):
                    break
                time.sleep(0.15)
    tmp.replace(path)
    meta = {
        "taxonKey": taxon_key,
        "countReported": total,
        "recordsFetched": fetched,
        "pages": pages,
        "latitudeBands": 0 if total <= MAX_PER_QUERY else len(bands),
        "harvestedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    if truncated:
        meta["recordsBeyondApiLimit"] = truncated
    return meta


def harvest(taxon_key: int) -> dict:
    records: list[dict] = []
    offset, expected, pages = 0, 0, 0
    while True:
        data = fetch_json(page_url(taxon_key, offset))
        expected = data.get("count", 0)
        results = data.get("results", [])
        records.extend({f: rec.get(f) for f in FIELDS} for rec in results)
        pages += 1
        offset += len(results)
        if not results or data.get("endOfRecords", True) or offset >= expected:
            break
        time.sleep(0.15)
    return {
        "taxonKey": taxon_key,
        "countReported": expected,
        "recordsFetched": len(records),
        "pages": pages,
        "harvestedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "records": records,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--taxon-key", type=int, action="append", help="harvest only these taxon keys")
    ap.add_argument("--force", action="store_true", help="re-harvest even if a checkpoint exists")
    ap.add_argument("--global", dest="global_scope", action="store_true",
                    help="harvest worldwide occurrences, no country filter; writes to gbif_occurrences_global")
    args = ap.parse_args()
    if args.global_scope:
        global OUT_DIR, SUMMARY, COUNTRIES, JSONL
        OUT_DIR = ROOT / "data" / "raw" / "gbif_occurrences_global"
        SUMMARY = OUT_DIR / "_harvest_summary.json"
        COUNTRIES = []
        JSONL = True

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    rows = list(csv.DictReader(SPECIES_MASTER.open(encoding="utf-8")))
    targets: list[tuple[int, str]] = []
    for r in rows:
        key = r.get("gbif_taxon_key") or ""
        # Genus/family-level entries are skipped: their occurrences would mix in non-target taxa.
        if not key or r.get("gbif_match_type") == "HIGHERRANK":
            continue
        if args.taxon_key and int(key) not in args.taxon_key:
            continue
        targets.append((int(key), r["species_id"]))

    summary: dict = {}
    if SUMMARY.exists() and not args.force:
        summary = json.loads(SUMMARY.read_text())

    def checkpointed(k: int) -> bool:
        files = [OUT_DIR / f"{k}.json.gz"] + ([OUT_DIR / f"{k}.jsonl.gz"] if JSONL else [])
        return str(k) in summary and any(f.exists() for f in files)

    done = [k for k, _ in targets if checkpointed(k)]
    log(f"taxa in scope: {len(targets)} | already checkpointed: {len(done)} | to fetch: {len(targets) - len(done)}")
    failed: list[int] = []
    for i, (key, species_id) in enumerate(targets, 1):
        if checkpointed(key) and not args.force:
            continue
        legacy = OUT_DIR / f"{key}.json.gz"
        try:
            if JSONL:
                meta = harvest_streamed(key, OUT_DIR / f"{key}.jsonl.gz")
            else:
                payload = harvest(key)
        except Exception as e:
            log(f"  FAILED taxon {key} ({species_id}): {e}")
            failed.append(key)
            continue
        if JSONL:
            legacy.unlink(missing_ok=True)  # superseded by the JSON-lines file
        else:
            with gzip.open(legacy, "wt", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False)
            meta = {k: v for k, v in payload.items() if k != "records"}
        meta["speciesId"] = species_id
        summary[str(key)] = meta
        SUMMARY.write_text(json.dumps(summary, indent=1), encoding="utf-8")
        flag = "" if meta["recordsFetched"] == meta["countReported"] else "  [count mismatch]"
        bands = f", {meta['latitudeBands']} latitude bands" if meta.get("latitudeBands") else ""
        log(f"  {i:3d}/{len(targets)} {species_id:34} {meta['recordsFetched']:7d} records, {meta['pages']} page(s){bands}{flag}")

    total = sum(v.get("recordsFetched", 0) for v in summary.values())
    log(f"done: {len(summary)} taxa checkpointed, {total} records, {len(failed)} failed")
    if failed:
        log("re-run the script to retry failed taxa (checkpoints make it resume-safe)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
