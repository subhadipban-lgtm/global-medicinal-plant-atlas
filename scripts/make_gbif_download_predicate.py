#!/usr/bin/env python3
"""Write the GBIF download predicate for the worldwide atlas harvest.

One download request covers every species-level atlas taxon at once, instead of
paging the occurrence search API taxon by taxon. GBIF builds the archive
server-side and mints a citable DOI for it, which is what version.json requires
before v1.0.0.

The predicate mirrors the filters the search harvest uses:
  taxonKey in <the atlas keys>, hasCoordinate=true, hasGeospatialIssue=false.
A GBIF TAXON_KEY predicate matches the taxon and everything below it, exactly as
`taxonKey=` does in the search API, so the two routes select the same records.

Writes docs/gbif_download_predicate.json. `creator` and `notificationAddresses`
are left as placeholders: they are account details, so the repository never
carries them and you fill them in when you submit.

Usage: python scripts/make_gbif_download_predicate.py [--format SIMPLE_CSV|DWCA]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import atlas_lib as L  # noqa: E402

OUT = L.ROOT / "docs" / "gbif_download_predicate.json"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--format", default="SIMPLE_CSV", choices=["SIMPLE_CSV", "DWCA"])
    args = ap.parse_args()

    rows = L.read_csv(L.PROCESSED / "species_master.csv")
    keys, ranks = [], {"species": 0, "genus": 0}
    for r in rows:
        key = (r.get("gbif_taxon_key") or "").strip()
        if not key or r.get("gbif_match_type") == "HIGHERRANK":
            continue
        keys.append(key)
        ranks[r.get("taxon_rank", "species")] = ranks.get(r.get("taxon_rank", "species"), 0) + 1

    keys = sorted(set(keys), key=int)
    request = {
        "creator": "YOUR_GBIF_USERNAME",
        "notificationAddresses": ["YOUR_EMAIL"],
        "sendNotification": True,
        "format": args.format,
        "predicate": {
            "type": "and",
            "predicates": [
                {"type": "in", "key": "TAXON_KEY", "values": keys},
                {"type": "equals", "key": "HAS_COORDINATE", "value": "true"},
                {"type": "equals", "key": "HAS_GEOSPATIAL_ISSUE", "value": "false"},
            ],
        },
    }
    L.write_json(OUT, request)
    print(f"{OUT.relative_to(L.ROOT)}: {len(keys)} taxon keys "
          f"({ranks.get('species', 0)} species-level, {ranks.get('genus', 0)} genus-level), format {args.format}")
    print("Fill in creator and notificationAddresses, then submit:")
    print("  curl -u USER:PASS -H 'Content-Type: application/json' "
          f"-d @{OUT.relative_to(L.ROOT)} https://api.gbif.org/v1/occurrence/download/request")
    return 0


if __name__ == "__main__":
    sys.exit(main())
