#!/usr/bin/env python3
"""Deposit the licence-audited publication release on Zenodo.

Default is a dry run: it validates inputs and prints the deposit plan without
touching the network. Pass --publish to create, upload and publish a new
version under the atlas concept DOI.

Requires ZENODO_TOKEN in the environment (Zenodo personal access token with
deposit:write and deposit:actions scopes). Use --sandbox to target
sandbox.zenodo.org.

    ZENODO_TOKEN=... python3 scripts/deposit_publications_release.py --publish
    ZENODO_TOKEN=... python3 scripts/deposit_publications_release.py --publish --sandbox
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import atlas_lib as L  # noqa: E402

DATASET = "publications_release"
CSV_PATH = L.PROCESSED / "publications_release.csv"
MANIFEST_PATH = L.PROCESSED / "publications_release_manifest.json"
README_PATH = L.ROOT / "docs" / "publications_release.md"
CONCEPT_DOI = "10.5281/zenodo.24525568"

API = {
    "production": "https://zenodo.org/api",
    "sandbox": "https://sandbox.zenodo.org/api",
}


def metadata(manifest: dict) -> dict:
    return {
        "title": "Mekong medicinal plant literature retrieval corpus (20 pilot taxa)",
        "upload_type": "dataset",
        "description": (
            "<p>One row per species-publication pair for the 20 pilot taxa of the "
            "Global Medicinal Plant Atlas, covering the full retrieval harvest "
            f"({manifest['rows']:,} rows; {manifest['unique_publications']:,} distinct "
            "publications after deduplication by DOI, then PMID, then normalised title).</p>"
            "<p>Bibliographic metadata is published for every row. Abstract text is "
            "published only for records flagged open access; closed-access abstracts are "
            "withheld and the per-row <code>licence_basis</code> column records why.</p>"
            "<p>The rows are machine-classified retrieval candidates, not verified "
            "evidence: "
            f"{manifest['needs_review']:,} rows carry <code>needs_review=1</code> and the "
            "evidence-tier labels are provisional.</p>"
        ),
        "creators": [{"name": "Banerjee, Subhadip"}],
        "license": "cc-by-4.0",
        "keywords": [
            "medicinal plants",
            "Mekong",
            "ethnopharmacology",
            "literature retrieval",
            "Greater Mekong Subregion",
        ],
        "related_identifiers": [
            {
                "relation": "isPartOf",
                "identifier": CONCEPT_DOI,
                "resource_type": "dataset",
            }
        ],
        "notes": (
            "Abstract text is excluded for closed-access records; see the licence_basis "
            "column. Metadata is CC-BY-4.0."
        ),
    }


def request(url: str, token: str, payload=None, method: str | None = None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Bearer {token}")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=120) as resp:
        body = resp.read()
    return json.loads(body) if body else {}


def upload(bucket: str, path: Path, token: str) -> None:
    req = urllib.request.Request(
        f"{bucket}/{path.name}", data=path.read_bytes(), method="PUT"
    )
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Content-Type", "application/octet-stream")
    with urllib.request.urlopen(req, timeout=600) as resp:
        resp.read()


def main() -> int:
    publish = "--publish" in sys.argv
    sandbox = "--sandbox" in sys.argv
    api = API["sandbox" if sandbox else "production"]

    for path in (CSV_PATH, MANIFEST_PATH):
        if not path.exists():
            sys.exit(f"deposit: missing {path}; run scripts/build_publications_release.py first")

    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    checksum = __import__("hashlib").sha256(CSV_PATH.read_bytes()).hexdigest()
    if checksum != manifest["sha256"]:
        sys.exit("deposit: release CSV does not match its manifest SHA-256; rebuild first")

    files = [CSV_PATH, MANIFEST_PATH] + ([README_PATH] if README_PATH.exists() else [])

    print(f"deposit plan -> {api}")
    print(f"  dataset     {DATASET} v1.0.0")
    print(f"  rows        {manifest['rows']:,}")
    print(f"  abstracts   {manifest['abstract_policy']['abstracts_published']:,} published, "
          f"{manifest['abstract_policy']['abstracts_withheld']:,} withheld")
    print(f"  sha256      {checksum}")
    print(f"  concept DOI {CONCEPT_DOI}")
    for path in files:
        print(f"  upload      {path.relative_to(L.ROOT)} ({path.stat().st_size:,} bytes)")

    if not publish:
        print("\ndry run: nothing sent. Re-run with --publish (and ZENODO_TOKEN) to deposit.")
        return 0

    token = os.environ.get("ZENODO_TOKEN", "").strip()
    if not token:
        sys.exit("deposit: set ZENODO_TOKEN (deposit:write, deposit:actions)")

    deposition = request(f"{api}/deposit/depositions", token, {"metadata": metadata(manifest)})
    dep_id = deposition["id"]
    bucket = deposition["links"]["bucket"]
    print(f"\ncreated deposition {dep_id}")

    for path in files:
        upload(bucket, path, token)
        print(f"  uploaded {path.name}")

    request(
        f"{api}/deposit/depositions/{dep_id}/actions/publish", token, None, method="POST"
    )
    print(f"published: https://doi.org/{deposition['doi']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
