"""Link the record-level detail tables from the private evidence pipeline into data/processed.

The public atlas publishes headlines only: names, status, maps, counts and grades. Record-level
tables (ethnobotany uses, pharmacology, references, phytomedicine profiles and compound links,
grading provenance, bioeconomy profiles, review files) live in the private repository
subhadipban-lgtm/mekong-evidence-engine under atlas_detail/processed/.

The build scripts still read and write them at data/processed/<name>; this script makes each of
those paths a symlink into the engine checkout, and .gitignore keeps them out of this repository.

    python3 scripts/link_detail.py            # create or refresh the links
    ENGINE_DIR=/path/to/engine python3 scripts/link_detail.py

Without the engine checkout the full build cannot run; the published site in web/ is unaffected.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import atlas_lib as L

DETAIL_FILES = (
    "uses.csv", "pharmacology.csv", "references.csv",
    "phytomedicine_compounds.csv", "phytomedicine_profiles.csv", "phytomedicine_abs_countries.csv",
    "evidence_grade_provenance.csv", "evidence_source_assessment.csv",
    "bioeconomy_profiles.csv", "conflicts.csv", "review",
    # six-layer record tables (scripts/record_schema.py), written by scripts/backfill_records.py
    "taxon_identity.csv",
    "taxon_distribution.csv",
    "use_records.csv",
    "traditional_properties.csv",
    "activity_records.csv",
    "occurrence_source.csv",
    "compound_reports.csv",
    "fingerprint_records.csv",
    "food_uses.csv",
    "plant_evidence_summary.csv",
    "pharmacopoeia_candidates.csv",
)
ENGINE = Path(os.environ.get("ENGINE_DIR", L.ROOT.parent / "mekong-evidence-engine")).resolve()
DETAIL = ENGINE / "atlas_detail" / "processed"


def main() -> int:
    if not DETAIL.is_dir():
        sys.exit(f"link_detail: {DETAIL} not found. Clone the private evidence pipeline next to this "
                 "repository or set ENGINE_DIR; the record-level tables are not part of the public atlas.")
    for name in DETAIL_FILES:
        src, dst = DETAIL / name, L.PROCESSED / name
        if not src.exists():
            sys.exit(f"link_detail: {src} is missing in the engine checkout")
        if dst.is_symlink():
            if dst.resolve() == src.resolve():
                continue
            dst.unlink()
        elif dst.exists():
            sys.exit(f"link_detail: {dst} is a real file; move it to {src} first, then rerun")
        dst.symlink_to(src)
    print(f"link_detail: {len(DETAIL_FILES)} detail tables linked from {DETAIL}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
