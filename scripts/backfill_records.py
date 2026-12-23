#!/usr/bin/env python3
"""Backfill the six-layer record tables (scripts/record_schema.py) from what the atlas already holds.

Sources, all record-level and private (read through the data/processed symlinks, see link_detail.py):
  species_master.csv, phytomedicine_profiles.csv   identity of the curated taxa
  uses.csv                                         ethnobotanical use records (workbook)
  pharmacology.csv                                 extract assays and isolated compounds (workbook)
  phytomedicine_compounds.csv                      COCONUT plant-compound links

Optional, with --pharmacopoeia DIR: a pharmacopoeia dataset in the ml_dataset layout (drugs.csv,
assertions_long.csv), e.g. the Ayurvedic Pharmacopoeia of India I-VI and Thai Herbal Pharmacopoeia
compilation. Its indications become use records and its rasa, guna, virya, vipaka and karma
assertions become traditional_properties rows. Only species already in species_master are
written (the tables key on species_id); the rest are listed in pharmacopoeia_candidates.csv.

Nothing here is human-reviewed: every record is written with review_status "unreviewed".
Evidence levels are assigned by the keyword rule below, with evidence_level_basis "rule", so a
reviewer can tell a rule's call from their own.

    python3 scripts/backfill_records.py [--pharmacopoeia DIR] [--out DIR]

--out defaults to the evidence engine's atlas_detail/processed (link_detail.DETAIL).
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import atlas_lib as L  # noqa: E402
import build_phytomedicine as BP  # noqa: E402
import record_schema as R  # noqa: E402

TODAY = date.today().isoformat()
NOTE_WORKBOOK = "Backfilled from the v0.9.0 workbook tables by backfill_records.py."

# ---- normalisers ---------------------------------------------------------------------------

PART_RULES = [  # (pattern, normalised part); first match per token wins
    (r"whole plant|entire plant|herb\b", "whole plant"), (r"aerial", "aerial parts"),
    (r"rhizome", "rhizome"), (r"tuber|bulb|corm", "tuber/bulb"),
    (r"bark", "bark"), (r"root", "root"),
    (r"heartwood|wood|stem|twig|branch|shoot|stalk|cane", "stem/wood"),
    (r"lea(f|ves)|foliage|frond", "leaf"), (r"flower|bud|inflorescence|petal|stigma|stamen", "flower"),
    (r"seed|kernel|nut", "seed"), (r"fruit|pericarp|peel|rind|pod|berr|pulp", "fruit"),
    (r"latex|resin|gum|exudate|sap|oleo", "resin/exudate/latex"),
]


def norm_parts(text: str) -> str:
    text = (text or "").lower().strip()
    if not text or text in {"—", "-", "nq", "n/a"}:
        return "not stated"
    out = []
    for token in re.split(r"[,;/&+]| and ", text):
        token = token.strip()
        if not token:
            continue
        part = next((p for pat, p in PART_RULES if re.search(pat, token)), "other")
        if part not in out:
            out.append(part)
    return "; ".join(out) or "not stated"


def binomial(name: str) -> str:
    words = re.sub(r"[×x] ", "", (name or "").strip()).split()
    return " ".join(words[:2]).lower() if len(words) >= 2 else ""


def use_category(text: str) -> str:
    text = (text or "").lower()
    return next((c for c, kws in BP.USE_KEYWORDS.items() if any(k in text for k in kws)), "other")


def activity_category(text: str) -> str:
    text = (text or "").lower()
    return next((c for c, kws in BP.ACTIVITY_KEYWORDS.items() if any(k in text for k in kws)), "other")


# Evidence level from assay text. A row can name several assays: it gets the highest level named.
LEVEL_RULES = [
    ("L3e clinical, systematic review or meta-analysis",
     r"meta-analys|systematic review.*(clinical|trial|patients)|(clinical|trial|patients).*systematic review"),
    ("L3d clinical, randomised controlled trial", r"randomi[sz]ed|\brct\b"),
    ("L3b clinical, observational", r"cohort|observational|cross-sectional"),
    ("L3a clinical, case report or series", r"case report|case series"),
    ("not classified", r"clinical|patients|volunteers|human subjects"),  # clinical but design unknown
    ("L2 in vivo, animal", r"\brats?\b|\bmice\b|\bmouse\b|rabbit|zebrafish|guinea pig|in vivo|animal|"
                           r"streptozotocin|alloxan|carrageenan|paw (o)?edema|writhing|hot[- ]plate|tail[- ]flick"),
    ("L1b in vitro, cell-based", r"cell|cytotox|hela|mcf-?7|hepg2|raw ?264|a549|macrophage|antibacter|antimicrob|"
                                 r"antifung|antiplasmod|falciparum|\bmic\b|antiviral|antitubercul|leishman|trypano|"
                                 r"antiprolif|apoptos|anticancer|antitumo"),
    ("L1a in vitro, cell-free", r"dpph|abts|frap|radical|glucosidase|amylase|enzyme|cholinesterase|tyrosinase|"
                                r"xanthine oxidase|lipase|ace inhibit|antioxidant|chelat|reducing power"),
    ("L1 in vitro, type not stated", r"in vitro"),
]
LEVEL_RANK = {lvl: i for i, lvl in enumerate(R.EVIDENCE_LEVELS)}


def evidence_level(text: str) -> str:
    text = (text or "").lower()
    hits = [lvl for lvl, pat in LEVEL_RULES if re.search(pat, text)]
    if re.search(r"\breview\b", text) and not any(h.startswith("L3e") for h in hits):
        return "not classified"  # a review summarises several studies; its level needs a reviewer
    if not hits:
        return "not classified"
    if "not classified" in hits and len(hits) == 1:
        return "not classified"
    ranked = [h for h in hits if h != "not classified"]
    order = ["L3e", "L3d", "L3c", "L3b", "L3a", "L2", "L1b", "L1a", "L1 "]
    return min(ranked, key=lambda h: next(i for i, o in enumerate(order) if h.startswith(o)))


INACTIVE = re.compile(r"\binactive\b|no (significant )?activity|not active|no effect|did not (show|exhibit)")
POTENCY = [("IC50", r"ic\s*50|ic₅₀"), ("EC50", r"ec\s*50|ec₅₀"), ("ED50", r"ed\s*50|ed₅₀"), ("LD50", r"ld\s*50|ld₅₀"),
           ("MIC", r"\bmic\b"), ("% inhibition", r"%")]


def potency_type(text: str) -> str:
    text = (text or "").lower()
    if not text or text in {"nq", "—"}:
        return ""
    return next((t for t, pat in POTENCY if re.search(pat, text)), "other")


def known(v: str) -> str:
    return "" if (v or "").strip() in {"—", "-", "nq"} else (v or "").strip()


def prov(source_id="", licence="CC BY 4.0", grade="", extraction="manual", notes=NOTE_WORKBOOK):
    return {"source_id": source_id, "source_licence": licence, "evidence_grade": grade, "extraction": extraction,
            "review_status": "unreviewed", "extracted_on": TODAY, "notes": notes}


def blank(fields) -> dict:
    return {f[0]: "" for f in fields}


# ---- layers --------------------------------------------------------------------------------

def identity(tiers, sm_by_id):
    rows = []
    for sid in sorted(tiers):
        s = sm_by_id[sid]
        r = blank(R.TAXON_IDENTITY)
        r.update(species_id=sid, accepted_name=s["accepted_name"], taxon_rank=s["taxon_rank"],
                 gbif_taxon_key=s["gbif_taxon_key"],
                 name_match={"EXACT": "exact", "FUZZY": "fuzzy", "MANUAL": "manual"}.get(s["gbif_match_type"], "manual"),
                 inclusion_tier=tiers[sid])
        r.update(prov("SRC-002", grade=s.get("evidence_grade", ""),
                      notes="WCVP and IPNI identifiers not yet resolved; MPNS identifier pending the Kew data request."))
        rows.append(r)
    return rows


def workbook_uses(uses):
    rows = []
    for u in uses:
        r = blank(R.USE_RECORDS)
        codes = sorted({c.strip().split("-")[0] for c in re.split(r"[,;]", u["country"]) if re.fullmatch(r"[A-Z]{2}(-\w+)?", c.strip())})
        r.update(use_record_id="use2_" + re.sub(r"[^a-z0-9_]", "_", u["use_id"].lower()) + "_1",
                 species_id=u["species_id"], source_type=classify_source(u["source_citation"]),
                 medicine_system="unspecified", indication_verbatim=u["specific_use"],
                 use_category=u["ailment_category"] if u["ailment_category"] in R.THERAPEUTIC_CATEGORIES else "other",
                 plant_parts=norm_parts(u["used_part"]), plant_parts_verbatim=u["used_part"],
                 preparation="not stated", administration="not stated", country_codes=";".join(codes))
        r.update(prov(u["source_id"], grade=u["evidence_grade"]))
        rows.append(r)
    return rows


def classify_source(citation: str) -> str:
    c = (citation or "").lower()
    if re.search(r"pharmacopoeia|pharmacopeia", c):
        return "pharmacopoeia monograph"
    if re.search(r"\bwho\b.*monograph|ema\b|hmpc", c):
        return "regulatory monograph"
    return "not classified"


def workbook_activity(pharm):
    rows = []
    for p in pharm:
        activity = known(p["reported_activity"])
        if not activity:
            continue  # isolated compound with no activity reported: a chemistry record only
        text = " ".join([activity, p["assay_or_study_type"], p["extract_or_fraction"]])
        iso = p["record_type"] == "isolated_compound"
        ext = (p["extract_or_fraction"] or "").lower()
        material = ("isolated compound" if iso else "essential oil" if "oil" in ext
                    else "fraction" if "fraction" in ext else "crude extract")
        r = blank(R.ACTIVITY_RECORDS)
        r.update(activity_id="act_" + re.sub(r"[^a-z0-9_]", "_", p["pharma_id"].lower()) + "_1",
                 species_id=p["species_id"], test_material=material, plant_parts=norm_parts(p["plant_part"]),
                 extract_solvent="" if iso else known(p["extract_or_fraction"]),
                 activity_category=activity_category(text), activity_verbatim=activity,
                 assay_or_model=known(p["assay_or_study_type"]), evidence_level=evidence_level(text),
                 evidence_level_basis="rule",
                 outcome="inactive" if INACTIVE.search(text.lower()) else "active",
                 potency_type=potency_type(p["potency_verbatim"]),
                 potency_value=p["potency_value"], potency_unit=p["potency_unit"])
        r.update(prov(p["source_id"], grade=p["evidence_grade"],
                      notes=NOTE_WORKBOOK + " Outcome and evidence level assigned by rule; potency as printed: "
                            + known(p["potency_verbatim"])))
        rows.append((r, p))
    return rows


def compounds(pharm, coconut):
    by_name = defaultdict(dict)
    for c in coconut:
        by_name[c["species_id"]].setdefault(c["name"].strip().lower(), c["inchikey"])
    rows, n = [], Counter()
    for p in pharm:
        if p["record_type"] != "isolated_compound":
            continue
        name = re.sub(r"\s*\([^)]*\)\s*$", "", p["chemical_constituents"]).strip()
        n[p["species_id"]] += 1
        r = blank(R.COMPOUND_REPORTS)
        r.update(report_id=f"cmp_{p['species_id'].removeprefix('sp_')}_{n[p['species_id']]}", species_id=p["species_id"],
                 inchikey=by_name[p["species_id"]].get(name.lower(), ""), compound_name_verbatim=name,
                 claim_type="analytical report", analytical_methods="not stated", isolated="True",
                 plant_parts=norm_parts(p["plant_part"]), sample_origin="not stated")
        r.update(prov(p["source_id"], grade=p["evidence_grade"],
                      notes=NOTE_WORKBOOK + " InChIKey matched by name to the species' COCONUT links, where one matched."))
        rows.append(r)
    for c in coconut:
        n[c["species_id"]] += 1
        r = blank(R.COMPOUND_REPORTS)
        r.update(report_id=f"cmp_{c['species_id'].removeprefix('sp_')}_{n[c['species_id']]}", species_id=c["species_id"],
                 inchikey=c["inchikey"], compound_name_verbatim=c["name"], claim_type="database link",
                 plant_parts="not stated", sample_origin="not stated", database="COCONUT", database_id=c["coconut_id"])
        r.update(prov("", extraction="machine",
                      notes=f"COCONUT organism link ({c['name_match']} name match). Licence as recorded in atlas_detail/README.md."))
        rows.append(r)
    return rows


# ---- pharmacopoeia dataset -----------------------------------------------------------------

def pharmacopoeia_label(tradition: str, volume: str) -> str:
    m = re.fullmatch(r"API-(\d+)", volume)
    if m:
        return f"Ayurvedic Pharmacopoeia of India, Part I, Vol. {m[1]}"
    return f"Thai Herbal Pharmacopoeia ({volume.removeprefix('THP ').strip()})" if volume.startswith("THP") else volume


def pharmacopoeia(src: Path, sm):
    drugs = list(csv.DictReader(open(src / "drugs.csv", encoding="utf-8")))
    assertions = list(csv.DictReader(open(src / "assertions_long.csv", encoding="utf-8")))
    index = {}
    for s in sm:
        for name in [s["accepted_name"], s.get("wfo_accepted_name", "")] + re.split(r"[;|]", s.get("synonyms", "")):
            b = binomial(name)
            if b:
                index.setdefault(b, s["species_id"])
    # Names as reported can be synonyms: the intake list (add_source_taxa.py) maps each to its
    # GBIF accepted name, which may be a taxon the atlas already held under that name.
    import merge_manual_uses as M
    intake = M.DETAIL_SOURCES / "pharmacopoeia_taxa.csv"
    ids = {s["species_id"] for s in sm}
    if intake.is_file():
        for t in L.read_csv(intake):
            sid = M.slug_id(t["accepted_name"])
            if sid in ids:
                index.setdefault(binomial(t["name_as_reported"]), sid)
    drug_sid, unmatched = {}, defaultdict(lambda: {"drugs": [], "traditions": set()})
    for d in drugs:
        b = binomial(d["species"] or d["powo_name"])
        if b in index:
            drug_sid[d["drug_id"]] = index[b]
        elif b:
            u = unmatched[b]
            u["name"] = d["species"] or d["powo_name"]
            u["family"] = d["family"]
            u["drugs"].append(d["drug_id"])
            u["traditions"].add(d["tradition"])
    meta = {d["drug_id"]: d for d in drugs}
    system = {"Ayurveda": "Ayurveda", "Thai": "Thai traditional medicine"}
    country = {"Ayurveda": "IN", "Thai": "TH"}
    uses, props, n = [], [], Counter()
    for a in assertions:
        sid = drug_sid.get(a["drug_id"])
        if not sid:
            continue
        d = meta[a["drug_id"]]
        book = pharmacopoeia_label(d["tradition"], d["source_volume"])
        mono = f"nr. {d['nr']}, {d['vernacular']}".strip(", ")
        n[sid] += 1
        base = prov({"Ayurveda": "SRC-021", "Thai": "SRC-022"}.get(d["tradition"], ""), licence="copyright: citation only",
                    notes=f"From the pharmacopoeia compilation {a['drug_id']}; terms only, no monograph text.")
        if a["axis"] == "use":
            r = blank(R.USE_RECORDS)
            r.update(use_record_id=f"use2_{sid.removeprefix('sp_')}_{n[sid]}", species_id=sid,
                     source_type="pharmacopoeia monograph", medicine_system=system.get(d["tradition"], "other"),
                     pharmacopoeia=book, monograph_ref=mono, indication_verbatim=a["term_english"],
                     use_category=use_category(a["term_english"]), plant_parts=norm_parts(d["plant_part"]),
                     plant_parts_verbatim=d["plant_part"], preparation="not stated", administration="not stated",
                     country_codes=country.get(d["tradition"], ""))
            r.update(base)
            uses.append(r)
        else:
            r = blank(R.TRADITIONAL_PROPERTIES)
            r.update(property_id=f"tp_{sid.removeprefix('sp_')}_{n[sid]}", species_id=sid, drug_ref=a["drug_id"],
                     plant_parts=norm_parts(d["plant_part"]), medicine_system=system.get(d["tradition"], "other"),
                     axis=a["axis"], position=a["position"], term_id=a["term_id"], term_native=a["term_native"],
                     term_english=a["term_english"], qualifier=a["qualifier"], relation=a.get("relation", ""),
                     entity=a.get("entity", ""), pharmacopoeia=book, monograph_ref=mono)
            r.update(base)
            props.append(r)
    candidates = [{"name": u["name"], "family": u["family"], "traditions": ";".join(sorted(u["traditions"])),
                   "n_monographs": len(u["drugs"]), "drug_ids": ";".join(u["drugs"])}
                  for _, u in sorted(unmatched.items())]
    return uses, props, candidates, len(set(drug_sid.values())), len(drugs) - len(drug_sid)


# ---- TCMID herb table ----------------------------------------------------------------------

TCM_NATURE = re.compile(r"\b(cold|cool|warm|hot|neutral|mild|flat|plain)\b")
TCM_TOXIC = re.compile(r"toxic|poison")


def tcm_axis(term: str) -> str:
    t = term.lower()
    return "toxicity" if TCM_TOXIC.search(t) else "nature" if TCM_NATURE.search(t) else "flavour"


def split_terms(text: str, seps: str = r"[;,，]") -> list[str]:
    if (text or "").strip() in ("", "NA"):
        return []
    return [x.strip(" .") for x in re.split(seps, text) if x.strip(" .")]


def tcmid(path: Path, sm):
    """TCMID v2 herb table (tab-separated, as extracted from herb-TCMID.v2.01.rar)."""
    import merge_manual_uses as M
    csv.field_size_limit(10**8)
    index = {}
    for s in sm:
        for name in [s["accepted_name"], s.get("wfo_accepted_name", "")] + re.split(r"[;|]", s.get("synonyms", "")):
            b = binomial(name)
            if b:
                index.setdefault(b, s["species_id"])
    ids = {s["species_id"] for s in sm}
    intake = M.DETAIL_SOURCES / "tcmid_taxa.csv"
    if intake.is_file():
        for t in L.read_csv(intake):
            sid = M.slug_id(t["accepted_name"])
            if sid in ids:
                index.setdefault(binomial(t["name_as_reported"]), sid)
    uses, props, n, matched, herbs = [], [], Counter(), set(), 0
    for h in csv.DictReader(open(path, encoding="utf-8", errors="replace"), delimiter="\t"):
        latin = re.sub(r"\[.*", "", h["Latin Name"] or "").replace("*", "")
        sid = index.get(binomial(latin))
        if not sid:
            continue
        herb = f"TCMID herb {h['Pinyin Name'].strip()}"
        parts = norm_parts("" if h["Use Part"] == "NA" else h["Use Part"])
        base = prov("SRC-023", licence="terms pending", extraction="machine",
                    notes=f"From the TCMID v2 herb table ({h['Pinyin Name'].strip()}, {latin.strip()}).")
        got = False
        for ind in split_terms(h["Indication"]):
            n[sid] += 1
            r = blank(R.USE_RECORDS)
            r.update(use_record_id=f"use2_tcm_{sid.removeprefix('sp_')}_{n[sid]}", species_id=sid,
                     source_type="database compilation", medicine_system="TCM", monograph_ref=herb,
                     indication_verbatim=ind, use_category=use_category(ind), plant_parts=parts,
                     plant_parts_verbatim="" if h["Use Part"] == "NA" else h["Use Part"],
                     preparation="not stated", administration="not stated")
            r.update(base)
            uses.append(r)
            got = True
        for axis, terms in (("property", split_terms(h["Properties"])), ("meridian", split_terms(h["Meridians"])),
                            ("efficacy", split_terms(h["Effect"], r"[;,，.]"))):
            for pos, term in enumerate(terms, start=1):
                n[sid] += 1
                r = blank(R.TRADITIONAL_PROPERTIES)
                r.update(property_id=f"tp_tcm_{sid.removeprefix('sp_')}_{n[sid]}", species_id=sid, drug_ref=herb,
                         plant_parts=parts, medicine_system="TCM",
                         axis=tcm_axis(term) if axis == "property" else axis, position=pos,
                         term_english=term, monograph_ref=herb)
                r.update(base)
                props.append(r)
                got = True
        if got:
            matched.add(sid)
            herbs += 1
    return uses, props, len(matched), herbs


# ---- per-plant headline --------------------------------------------------------------------

def summary(tiers, uses, props, activity, compound_rows):
    by = lambda rows, key="species_id": defaultdict(list, {k: [r for r in rows if r[key] == k] for k in {r[key] for r in rows}})
    U, P, A, C = by(uses), by(props), by(activity), by(compound_rows)
    out = []
    for sid in sorted(tiers):
        reviewed = [a for a in A[sid] if a["review_status"] == "double-reviewed" and a["outcome"] == "active"]
        levels = {a["evidence_level"][:2] for a in reviewed}
        books = {r["pharmacopoeia"] for r in U[sid] + P[sid] if r["pharmacopoeia"]}
        systems = {r["medicine_system"] for r in U[sid] + P[sid] if r["medicine_system"] not in ("", "unspecified")}
        r = blank(R.PLANT_EVIDENCE_SUMMARY)
        r.update(species_id=sid, inclusion_tier=tiers[sid],
                 n_use_sources=len({u["source_id"] or u["pharmacopoeia"] for u in U[sid]}),
                 n_pharmacopoeias=len(books), medicine_systems="; ".join(sorted(systems)),
                 max_evidence_level=next((lvl for lvl in ("L3", "L2", "L1") if lvl in levels),
                                         "L0" if U[sid] or P[sid] else "none"),
                 n_activity_l1=sum(a["evidence_level"].startswith("L1") for a in reviewed),
                 n_activity_l2=sum(a["evidence_level"].startswith("L2") for a in reviewed),
                 n_activity_l3=sum(a["evidence_level"].startswith("L3") for a in reviewed),
                 use_activity_concordance="not assessed",
                 n_compounds_database=len({c["inchikey"] for c in C[sid] if c["claim_type"] == "database link" and c["inchikey"]}),
                 n_compounds_analytical=len({c["compound_name_verbatim"].lower() for c in C[sid] if c["claim_type"] == "analytical report"}),
                 n_compounds_msi1=len({c["inchikey"] for c in C[sid] if c["identification_level"] == "1"}),
                 n_fingerprints=0, food_use="not assessed")
        out.append(r)
    return out


def main() -> int:
    import link_detail
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--pharmacopoeia", type=Path, help="directory with drugs.csv and assertions_long.csv")
    ap.add_argument("--tcmid", type=Path, help="TCMID v2 herb table, extracted from herb-TCMID.v2.01.rar")
    ap.add_argument("--out", type=Path, default=link_detail.DETAIL)
    args = ap.parse_args()

    sm = L.read_csv(L.PROCESSED / "species_master.csv")
    sm_by_id = {s["species_id"]: s for s in sm}
    # Curated core: the 333 workbook taxa. Global layer: taxa added from a pharmacopoeia
    # (add_source_taxa.py), which carry database and monograph records only.
    tiers = {r["species_id"]: "curated core" for r in L.read_csv(L.PROCESSED / "phytomedicine_profiles.csv")}
    for s in sm:
        if s["species_id"] not in tiers and any(x in (s.get("source_ids") or "") for x in ("SRC-021", "SRC-022", "SRC-023")):
            tiers[s["species_id"]] = "global layer"
    uses_in = L.read_csv(L.PROCESSED / "uses.csv")
    pharm = L.read_csv(L.PROCESSED / "pharmacology.csv")
    coconut = L.read_csv(L.PROCESSED / "phytomedicine_compounds.csv")

    use_rows = workbook_uses(uses_in)
    act_pairs = workbook_activity(pharm)
    act_rows = [a for a, _ in act_pairs]
    cmp_rows = compounds(pharm, coconut)
    prop_rows, candidates, n_pharm_taxa, n_unmatched = [], [], 0, 0
    if args.pharmacopoeia:
        p_uses, prop_rows, candidates, n_pharm_taxa, n_unmatched = pharmacopoeia(args.pharmacopoeia, sm)
        use_rows += p_uses
    n_tcm_taxa = n_tcm_herbs = 0
    if args.tcmid:
        t_uses, t_props, n_tcm_taxa, n_tcm_herbs = tcmid(args.tcmid, sm)
        use_rows += t_uses
        prop_rows += t_props

    tables = {
        "taxon_identity.csv": identity(tiers, sm_by_id), "taxon_distribution.csv": [],
        "use_records.csv": use_rows, "traditional_properties.csv": prop_rows, "activity_records.csv": act_rows,
        "occurrence_source.csv": [], "compound_reports.csv": cmp_rows, "fingerprint_records.csv": [],
        "food_uses.csv": [], "plant_evidence_summary.csv": summary(tiers, use_rows, prop_rows, act_rows, cmp_rows),
    }
    lookups = {"species_master.csv": sm, "references.csv": L.read_csv(L.PROCESSED / "references.csv")}
    problems = R.validate({**tables, **lookups})
    if problems:
        print(f"{len(problems)} schema violations; nothing written. First ones:")
        for p in problems[:20]:
            print("  ", p)
        return 1
    args.out.mkdir(parents=True, exist_ok=True)
    for name, rows in tables.items():
        L.write_csv(args.out / name, rows, fieldnames=[f[0] for f in R.RECORD_TABLES[name][2]])
    if args.pharmacopoeia:
        L.write_csv(args.out / "pharmacopoeia_candidates.csv", candidates,
                    fieldnames=["name", "family", "traditions", "n_monographs", "drug_ids"])

    lv = Counter(a["evidence_level"] for a in act_rows)
    print(f"backfill written to {args.out}")
    for name, rows in tables.items():
        print(f"  {name:30s} {len(rows):>6} rows")
    print("evidence levels (rule):", dict(lv.most_common()))
    print("outcomes:", dict(Counter(a["outcome"] for a in act_rows)))
    if args.pharmacopoeia:
        print(f"pharmacopoeia: {n_pharm_taxa} atlas taxa matched; {len(candidates)} species not in the atlas "
              f"({n_unmatched} monographs) listed in pharmacopoeia_candidates.csv")
    if args.tcmid:
        print(f"TCMID: {n_tcm_herbs} herb entries matched to {n_tcm_taxa} atlas taxa")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
