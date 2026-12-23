#!/usr/bin/env python3
"""Add taxa from medicinal sources beyond the workbook to species_master.csv.

Intake lists live in the private evidence pipeline (atlas_detail/sources/), one row per species
the atlas did not already hold, with its GBIF backbone accepted name and key (SRC-002):

  pharmacopoeia_taxa.csv   monographs in the Ayurvedic Pharmacopoeia of India (SRC-021) or the
                           Thai Herbal Pharmacopoeia (SRC-022); n_records_IN / n_records_TH are
                           GBIF georeferenced record counts for India and Thailand at intake
  tcmid_taxa.csv           TCMID v2 herbs with an indication or TCM properties (SRC-023)

Follows the Thorel added-taxa route in merge_manual_uses.py: a taxon carries only what is known.
Name, family, GBIF key and source are filled; occurrence counts, basin presence, conservation and
phytochemistry stay empty or unknown until their harvests run for these taxa. evidence_grade is
D (insufficient verification). Each added taxon also gets an all-unknown bioeconomy profile row,
so the species/profile gate holds.

Idempotent; runs after merge_manual_uses.py in build.sh. Lists are applied in the order above,
so a species in both keeps its pharmacopoeia source and gains the TCMID one.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import atlas_lib as L  # noqa: E402
import merge_manual_uses as M  # noqa: E402

SRC = {"Ayurveda": "SRC-021", "Thai": "SRC-022", "TCM": "SRC-023"}
BOOK = {"Ayurveda": "Ayurvedic Pharmacopoeia of India", "Thai": "Thai Herbal Pharmacopoeia", "TCM": "TCMID v2"}
INTAKES = ("pharmacopoeia_taxa.csv", "tcmid_taxa.csv")
TAIL = "Occurrences, conservation status and phytochemistry not yet harvested for this taxon."


def note(t: dict, trads: list[str]) -> str:
    books = " and ".join(BOOK[x] for x in trads)
    if t.get("n_records_IN") or t.get("n_records_TH"):
        return (f"Added from {books}; GBIF georeferenced records at intake: India {t['n_records_IN'] or 'n/a'}, "
                f"Thailand {t['n_records_TH'] or 'n/a'}. {TAIL}")
    return f"Added from {books}. {TAIL}"


def main() -> int:
    lists = [(n, M.DETAIL_SOURCES / n) for n in INTAKES]
    if not any(p.is_file() for _, p in lists):
        sys.exit(f"add_source_taxa: no intake list in {M.DETAIL_SOURCES} (private evidence pipeline; set ENGINE_DIR).")
    master_path = L.PROCESSED / "species_master.csv"
    rows = L.read_csv(master_path)
    header = list(rows[0].keys())
    index = {r["species_id"]: r for r in rows}
    keys = {r["gbif_taxon_key"]: r["species_id"] for r in rows if r.get("gbif_taxon_key")}
    names = {r["accepted_name"].lower(): r["species_id"] for r in rows}

    prof_path = L.PROCESSED / "bioeconomy_profiles.csv"
    profiles = L.read_csv(prof_path)
    pfields = list(profiles[0].keys())
    pindex = {r["species_id"] for r in profiles}

    added, extended, report = {}, 0, []
    for list_name, path in lists:
        if not path.is_file():
            continue
        added[list_name] = 0
        for t in L.read_csv(path):
            name = t["accepted_name"].strip()
            sid = M.slug_id(name)
            key = t["gbif_taxon_key"].strip()
            trads = [x for x in t["traditions"].split(";") if x]
            src = [SRC[x] for x in trads]
            existing = index.get(sid) or index.get(names.get(name.lower(), "")) or (index.get(keys.get(key, "")) if key else None)
            if existing:
                # Already in the atlas: an added taxon gains this source; workbook taxa are left alone.
                ids = [x.strip() for x in (existing.get("source_ids") or "").split(";") if x.strip()]
                if any(x in ids for x in SRC.values()) and not all(x in ids for x in src):
                    existing["source_ids"] = "; ".join(dict.fromkeys(ids + src))
                    existing["notes"] = existing["notes"].replace(" " + TAIL, f" Also in {', '.join(BOOK[x] for x in trads)}. {TAIL}")
                    extended += 1
                continue
            row = {k: "" for k in header}
            row.update({
                "species_id": sid, "accepted_name": name, "family": t["family"].strip(), "genus": name.split()[0],
                "taxon_rank": "species", "synonyms": "[]", "common_names_json": "[]", "local_names_json": "{}",
                "mekong_basin_presence": "unknown", "life_form": "unknown", "wild_cultivated_status": "unknown",
                "assessment_basis": "not assessed", "cites_appendix": "unknown",
                "source_ids": "; ".join(src + ["SRC-002"]), "evidence_grade": "D",
                "gbif_taxon_key": key, "gbif_match_type": t["gbif_match_type"] if key else "",
                "gbif_vs_wfo": "no_wfo_match",
                "n_occurrence_records": "0", "n_occurrence_in_basin": "0", "n_occurrence_outside_basin": "0",
                "n_occurrence_specimen": "0", "n_occurrence_generalised": "0",
                "sensitive_species": "no", "bioeconomy_profile_available": "False", "bioeconomy_priority_tier": "unknown",
                "notes": note(t, trads),
            })
            index[sid] = row
            if key:
                keys[key] = sid
            names[name.lower()] = sid
            added[list_name] += 1
            if sid not in pindex:
                profiles.append(dict(M.PROFILE_TEMPLATE, species_id=sid))
                pindex.add(sid)

    if any(added.values()) or extended:
        L.write_csv(master_path, list(index.values()), header)
        L.write_csv(prof_path, profiles, pfields)
    M.refresh_priority_summary()
    M.refresh_sources()
    print("taxa added: " + ", ".join(f"{k} {v}" for k, v in added.items())
          + f"; added taxa gaining a further source: {extended}; species_master now {len(index)} rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
