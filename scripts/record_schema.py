#!/usr/bin/env python3
"""The six-layer plant record: one schema for the linked data every atlas plant carries.

The layers are identity, ethnopharmacological use, pharmacological / biological activity,
occurrence, molecules reported, and food use. Fields use the conventions of scripts/schema.py,
(name, type, unit, allowed, definition), and are checked with schema.check_value, so these
tables can join schema.TABLES, and QA gate 7, once they are populated.

Status: backfilled by scripts/backfill_records.py; no record is human-reviewed yet. The record-level tables live in the private evidence
engine (mekong-evidence-engine/atlas_detail), like uses.csv and pharmacology.csv today; only
plant_evidence_summary.csv, a per-plant count table, is meant for the public atlas.

Two rules run through every table:
  * Evidence level (what kind of study) and evidence_grade (how reliable the source is) are
    separate fields. Neither substitutes for the other.
  * Every record carries its source licence, so a commercial build can drop non-commercial
    sources mechanically.

Run this file to render docs/RECORD_SCHEMA.md.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import schema as S  # noqa: E402

# ---- shared vocabularies ----------------------------------------------------------------

ISO2_LIST = "re:([A-Z]{2}(;[A-Z]{2})*)?"
INCHIKEY = "re:([A-Z]{14}-[A-Z]{10}-[A-Z])?"
INCHIKEY_LIST = "re:([A-Z]{14}-[A-Z]{10}-[A-Z](;[A-Z]{14}-[A-Z]{10}-[A-Z])*)?"

# The atlas's existing use and activity categories (build_phytomedicine.USE_KEYWORDS and
# ACTIVITY_KEYWORDS share these keys), plus cardiovascular from uses.csv and an escape value.
THERAPEUTIC_CATEGORIES = ["gastrointestinal", "infectious", "dermatological", "respiratory", "musculoskeletal",
                          "neurological", "metabolic", "reproductive", "genitourinary", "inflammatory",
                          "cancer", "envenomation", "cardiovascular", "other"]

PLANT_PARTS = ["whole plant", "aerial parts", "root", "rhizome", "tuber/bulb", "bark", "stem/wood", "leaf",
               "flower", "fruit", "seed", "resin/exudate/latex", "other", "not stated"]
_PART = "|".join(PLANT_PARTS)
PLANT_PART_LIST = "re:((" + _PART + ")(; (" + _PART + "))*)?"

LICENCES = ["CC0", "public domain", "CC BY 4.0", "CC BY-SA 3.0", "CC BY-SA 4.0", "CC BY-NC 4.0",
            "copyright: citation only", "licensed under agreement", "terms pending", "unknown"]

EXTRACTION = ["manual", "machine", "machine, human-checked"]
REVIEW = ["unreviewed", "single-reviewed", "double-reviewed", "rejected"]

# Evidence level: an ordered scale of study type. L0 (traditional or pharmacopoeial use only)
# is implied by a use record with no activity record, so it does not appear in activity_records.
# Whether in silico work counts as a level is an open decision (scale-up plan §12 q6); it is
# recorded here but ranks below L1 and is left out of max_evidence_level.
EVIDENCE_LEVELS = [
    "in silico",
    "L1a in vitro, cell-free",
    "L1b in vitro, cell-based",
    "L2 in vivo, animal",
    "L3a clinical, case report or series",
    "L3b clinical, observational",
    "L3c clinical, non-randomised controlled trial",
    "L3d clinical, randomised controlled trial",
    "L3e clinical, systematic review or meta-analysis",
    "L1 in vitro, type not stated",
    "not classified",
]
SUMMARY_LEVELS = ["L0", "L1", "L2", "L3", "none"]

ANALYTICAL_METHODS = ["HPLC-UV/DAD", "HPLC-ELSD", "HPLC-fluorescence", "LC-MS", "LC-MS/MS", "LC-HRMS",
                      "GC-MS", "GC-FID", "TLC", "HPTLC", "NMR 1D", "NMR 2D", "X-ray crystallography",
                      "IR", "NIR", "Raman", "UV-Vis", "untargeted metabolomics, LC-MS",
                      "untargeted metabolomics, GC-MS", "untargeted metabolomics, NMR", "other", "not stated"]
PROVENANCE = [
    ("source_id", "string", "n/a", "fk-list:references.source_id", "Identifiers of the sources of the record."),
    ("source_licence", "string", "n/a", LICENCES, "Licence the record's values are held under; decides whether a commercial build may use it."),
    ("evidence_grade", "string", "n/a", S.GRADES + [""], "Reliability of the source, A-D under the atlas rubric; blank until the source is graded. Not the study type: see evidence_level."),
    ("extraction", "string", "n/a", EXTRACTION, "How the record was taken from the source."),
    ("review_status", "string", "n/a", REVIEW, "Human review the record has had. Only double-reviewed records count toward published claims."),
    ("extracted_on", "date", "n/a", "*", "Date the record was extracted."),
    ("notes", "text", "n/a", "*", "Free-text notes."),
]

# ---- layer 1: identity --------------------------------------------------------------------

TAXON_IDENTITY = [
    ("species_id", "string", "n/a", "fk:species_master.species_id", "Atlas taxon identifier."),
    ("accepted_name", "string", "n/a", "*", "Accepted scientific name without authors."),
    ("taxon_rank", "string", "n/a", ["species", "infraspecific", "genus"], "Rank of the atlas taxon."),
    ("wcvp_plant_name_id", "int", "n/a", "*", "WCVP plant_name_id of the accepted name."),
    ("ipni_id", "string", "n/a", r"re:(\d+-\d)?", "IPNI identifier of the accepted name, as used by POWO."),
    ("gbif_taxon_key", "int", "n/a", "*", "GBIF backbone key used for occurrence downloads."),
    ("mpns_id", "string", "n/a", "*", "Medicinal Plant Names Services identifier, when the plant is in MPNS."),
    ("mpns_version", "string", "n/a", r"re:(v\d+)?", "MPNS version the identifier was taken from."),
    ("name_match", "string", "n/a", ["exact", "synonym", "fuzzy", "manual"], "How the atlas name was matched to WCVP."),
    ("inclusion_tier", "string", "n/a", ["curated core", "global layer"],
     "Curated core: literature-derived layers extracted and audited. Global layer: database-derived links only."),
] + PROVENANCE

TAXON_DISTRIBUTION = [
    ("species_id", "string", "n/a", "fk:species_master.species_id", "Atlas taxon identifier."),
    ("wgsrpd_level3", "string", "n/a", "re:[A-Z]{3}", "TDWG/WGSRPD level-3 botanical country code."),
    ("establishment", "string", "n/a", ["native", "introduced", "doubtful", "extinct", "unknown"],
     "Establishment in that botanical country, from WCVP. GBIF occurrences alone cannot separate native from introduced."),
] + PROVENANCE

# ---- layer 2: ethnopharmacological use ---------------------------------------------------

USE_RECORDS = [
    ("use_record_id", "string", "n/a", "re:use2_[a-z0-9_]+_\\d+", "Stable identifier."),
    ("species_id", "string", "n/a", "fk:species_master.species_id", "Atlas taxon identifier."),
    ("source_type", "string", "n/a", ["ethnobotanical field survey", "folklore or oral-tradition record",
                                       "traditional-medicine system text", "pharmacopoeia monograph",
                                       "regulatory monograph", "review", "database compilation",
                                       "not classified"],
     "Kind of source. Pharmacopoeia: a national or regional pharmacopoeia. Regulatory monograph: WHO, EMA HMPC and similar. "
     "Database compilation: a curated database such as TCMID, which compiles from pharmacopoeias and literature."),
    ("medicine_system", "string", "n/a", ["TCM", "Ayurveda", "Siddha", "Unani", "Kampo", "Korean medicine",
                                           "Tibetan medicine", "Jamu", "Thai traditional medicine",
                                           "Vietnamese traditional medicine", "Lao or Khmer traditional medicine",
                                           "European herbal tradition", "African traditional medicine",
                                           "Latin American traditional medicine", "folk or local", "other", "unspecified"],
     "Medical tradition the use belongs to."),
    ("pharmacopoeia", "string", "n/a", "*", "Pharmacopoeia and edition, e.g. Chinese Pharmacopoeia 2025, when source_type is a monograph."),
    ("monograph_ref", "string", "n/a", "*", "Monograph title or number within that pharmacopoeia."),
    ("indication_verbatim", "text", "n/a", "*", "Use or indication as the source states it. Short paraphrase for copyright sources."),
    ("use_category", "string", "n/a", THERAPEUTIC_CATEGORIES, "Therapeutic category assigned from the indication."),
    ("plant_parts", "string", "n/a", PLANT_PART_LIST, "Parts used, normalised, semicolon-separated."),
    ("plant_parts_verbatim", "string", "n/a", "*", "Parts used, as the source states them."),
    ("preparation", "string", "n/a", ["decoction", "infusion", "maceration", "tincture", "powder", "paste or poultice",
                                       "oil", "juice", "smoke or vapour", "fresh", "other", "not stated"],
     "Preparation."),
    ("administration", "string", "n/a", ["oral", "topical", "inhalation", "bath", "other", "not stated"], "Route."),
    ("country_codes", "string", "n/a", ISO2_LIST, "ISO 3166-1 alpha-2 codes of the countries the use is reported from."),
    ("community", "text", "n/a", "*",
     "Community or group, only as named in the published source. Traditional knowledge is recorded as published and attributed; nothing is collected first-hand."),
] + PROVENANCE

TRADITIONAL_PROPERTIES = [
    ("property_id", "string", "n/a", "re:tp_[a-z0-9_]+_\\d+", "Stable identifier."),
    ("species_id", "string", "n/a", "fk:species_master.species_id", "Atlas taxon identifier."),
    ("drug_ref", "string", "n/a", "*", "The monograph's drug: species plus part, e.g. API:API-1:1. One species can have several drugs."),
    ("plant_parts", "string", "n/a", PLANT_PART_LIST, "Part the monograph describes."),
    ("medicine_system", "string", "n/a", ["Ayurveda", "Siddha", "Unani", "Thai traditional medicine", "TCM", "other"],
     "Tradition whose property system the term belongs to."),
    ("axis", "string", "n/a", ["rasa", "guna", "virya", "vipaka", "prabhava", "karma", "rasa_other", "virya_other", "vipaka_other",
                                "nature", "flavour", "meridian", "efficacy", "toxicity"],
     "Property axis. rasa: taste; guna: quality; virya: potency (hot/cold); vipaka: post-digestive taste; "
     "prabhava: specific action; karma: therapeutic action (Thai monographs carry karma only). "
     "TCM: nature (xing, hot to cold), flavour (wei), meridian (guijing), efficacy (gongxiao), toxicity."),
    ("position", "int", "n/a", "1..", "Order of the term within the monograph's list for that axis."),
    ("term_id", "string", "n/a", "*", "Controlled-vocabulary identifier, e.g. rasa:katu."),
    ("term_native", "string", "n/a", "*", "Term in the tradition's language (transliterated)."),
    ("term_english", "string", "n/a", "*", "English rendering."),
    ("qualifier", "string", "n/a", "*", "Qualifier on the term, e.g. ripe or unripe fruit."),
    ("relation", "string", "n/a", "*", "For karma: the action, e.g. pacifies, increases."),
    ("entity", "string", "n/a", "*", "For karma: what it acts on, e.g. Vata, Kapha, pain."),
    ("pharmacopoeia", "string", "n/a", "*", "Pharmacopoeia and volume."),
    ("monograph_ref", "string", "n/a", "*", "Monograph number and vernacular name."),
] + PROVENANCE

# ---- layer 3: pharmacological / biological activity --------------------------------------

ACTIVITY_RECORDS = [
    ("activity_id", "string", "n/a", "re:act_[a-z0-9_]+_\\d+", "Stable identifier."),
    ("species_id", "string", "n/a", "fk:species_master.species_id", "Atlas taxon identifier."),
    ("test_material", "string", "n/a", ["crude extract", "fraction", "essential oil", "isolated compound",
                                         "standardised extract or product", "whole material", "polyherbal formulation"],
     "What was tested. Polyherbal results are kept but never credited to one plant alone."),
    ("inchikey", "string", "n/a", INCHIKEY, "Compound tested, when test_material is an isolated compound."),
    ("plant_parts", "string", "n/a", PLANT_PART_LIST, "Part the material came from."),
    ("extract_solvent", "string", "n/a", "*", "Extraction solvent, as reported."),
    ("activity_category", "string", "n/a", THERAPEUTIC_CATEGORIES, "Therapeutic category of the activity."),
    ("activity_verbatim", "text", "n/a", "*", "Activity as reported."),
    ("assay_or_model", "text", "n/a", "*", "Assay, cell line, animal model or clinical population."),
    ("evidence_level", "string", "n/a", EVIDENCE_LEVELS,
     "Study type on the ordered L1-L3 scale; 'not classified' when the source record does not say what kind of study it was."),
    ("evidence_level_basis", "string", "n/a", ["rule", "reviewer"],
     "rule: assigned from the assay text by scripts/backfill_records.py. reviewer: set by a human reviewer."),
    ("outcome", "string", "n/a", ["active", "inactive", "mixed", "not reported"],
     "Result. Inactive results are recorded: dropping them biases every summary."),
    ("potency_type", "string", "n/a", ["IC50", "EC50", "ED50", "MIC", "LD50", "% inhibition", "other", ""], "Measure."),
    ("potency_value", "float", "see potency_unit", "*", "Numeric potency, when reported."),
    ("potency_unit", "string", "n/a", "*", "Unit of potency_value."),
    ("dose", "string", "n/a", "*", "Dose and duration for in vivo and clinical studies."),
    ("n_subjects", "int", "subjects", "0..", "Participants or animals, when reported."),
    ("trial_registry_id", "string", "n/a", r"re:(NCT\d{8}|ChiCTR[\w-]+|CTRI/[\w/-]+|ISRCTN\d+|TCTR\d+|[\w/-]+)?",
     "Trial registration, for clinical studies."),
    ("adverse_effects", "text", "n/a", "*", "Adverse effects or toxicity reported."),
] + PROVENANCE

# ---- layer 4: occurrence -----------------------------------------------------------------
# Occurrences are not a record table here: the per-record GBIF data stays out of git, and the
# published products are the aggregate tables (global_summary_by_species.csv and friends).
# What the record needs is the citation of the download each plant's aggregates came from.

OCCURRENCE_SOURCE = [
    ("species_id", "string", "n/a", "fk:species_master.species_id", "Atlas taxon identifier."),
    ("gbif_download_key", "string", "n/a", r"re:(\d{7}-\d{15})?", "GBIF download key."),
    ("gbif_download_doi", "string", "n/a", r"re:(10\.15468/dl\.[a-z0-9]+)?", "DOI of the GBIF download."),
    ("n_records", "int", "records", "0..", "Records of this taxon in the download after de-duplication."),
    ("n_countries", "int", "countries", "0..", "Countries with records."),
    ("downloaded_on", "date", "n/a", "*", "Date the download was created."),
]

# ---- layer 5: molecules reported ---------------------------------------------------------

COMPOUND_REPORTS = [
    ("report_id", "string", "n/a", "re:cmp_[a-z0-9_]+_\\d+", "Stable identifier."),
    ("species_id", "string", "n/a", "fk:species_master.species_id", "Atlas taxon identifier."),
    ("inchikey", "string", "n/a", INCHIKEY, "Standard InChIKey of the compound."),
    ("compound_name_verbatim", "string", "n/a", "*", "Name as the source gives it."),
    ("claim_type", "string", "n/a", ["database link", "analytical report", "pharmacopoeial marker"],
     "Database link: an organism-structure pair from a database. Analytical report: identified in a named part by a named method. "
     "Pharmacopoeial marker: the compound a monograph tests for."),
    ("analytical_methods", "string", "n/a", "*",
     "Semicolon-separated methods from: " + "; ".join(ANALYTICAL_METHODS) + ". Blank for database links."),
    ("identification_level", "string", "n/a", ["1", "2", "3", "4", ""],
     "Metabolomics Standards Initiative level: 1 confirmed against a reference standard, 2 putative annotation, "
     "3 compound class only, 4 unknown. Blank for database links."),
    ("isolated", "bool", "n/a", "*", "Compound was isolated and its structure elucidated, rather than detected in a mixture."),
    ("quantity_value", "float", "see quantity_unit", "*", "Amount, when quantified."),
    ("quantity_unit", "string", "n/a", ["mg/g dry weight", "mg/g fresh weight", "% w/w", "% v/w (essential oil)",
                                         "µg/mL extract", "other", ""], "Unit of quantity_value."),
    ("plant_parts", "string", "n/a", PLANT_PART_LIST, "Part analysed."),
    ("sample_country", "string", "n/a", ISO2_LIST, "Country the analysed material came from."),
    ("sample_origin", "string", "n/a", ["wild", "cultivated", "market", "herbarium", "not stated"], "Origin of the material."),
    ("voucher_reported", "bool", "n/a", "*", "Source cites a voucher specimen."),
    ("database", "string", "n/a", ["COCONUT", "LOTUS", "KNApSAcK", "NPASS", "other", ""], "Database, for database links."),
    ("database_id", "string", "n/a", "*", "Record identifier in that database."),
    ("pharmacopoeia_ref", "string", "n/a", "*", "Pharmacopoeia and monograph, for pharmacopoeial markers."),
] + PROVENANCE

FINGERPRINT_RECORDS = [
    ("fingerprint_id", "string", "n/a", "re:fp_[a-z0-9_]+_\\d+", "Stable identifier."),
    ("species_id", "string", "n/a", "fk:species_master.species_id", "Atlas taxon identifier."),
    ("plant_parts", "string", "n/a", PLANT_PART_LIST, "Part analysed."),
    ("technique", "string", "n/a", ["IR", "NIR", "Raman", "HPTLC", "TLC", "HPLC", "LC-MS", "GC-MS", "NMR", "other"],
     "Technique producing the whole-material fingerprint."),
    ("purpose", "string", "n/a", ["identity or authentication", "quality or standardisation", "adulteration detection",
                                   "chemotype discrimination", "geographic origin", "other"], "What the fingerprint is used for."),
    ("marker_inchikeys", "string", "n/a", INCHIKEY_LIST, "Marker compounds named in the fingerprint, if any."),
    ("data_repository_id", "string", "n/a", r"re:(MTBLS\d+|MSV\d{9}|ST\d{6}|GNPS[\w-]*|[\w./:-]+)?",
     "Deposited raw data: MetaboLights, MassIVE, Metabolomics Workbench, GNPS or a DOI."),
    ("pharmacopoeia_ref", "string", "n/a", "*", "Pharmacopoeia and monograph, when the fingerprint is a compendial test."),
    ("sample_country", "string", "n/a", ISO2_LIST, "Country the analysed material came from."),
] + PROVENANCE

# ---- layer 6: food use -------------------------------------------------------------------

FOOD_USES = [
    ("food_use_id", "string", "n/a", "re:food_[a-z0-9_]+_\\d+", "Stable identifier."),
    ("species_id", "string", "n/a", "fk:species_master.species_id", "Atlas taxon identifier."),
    ("plant_parts", "string", "n/a", PLANT_PART_LIST, "Part eaten."),
    ("food_category", "string", "n/a", ["vegetable", "fruit", "cereal or pseudocereal", "pulse", "nut or seed",
                                         "spice or condiment", "culinary herb", "beverage, tea or infusion", "oil",
                                         "sweetener", "additive or colourant", "dietary supplement", "famine food", "other"],
     "Kind of food use."),
    ("preparation_verbatim", "text", "n/a", "*", "How it is eaten, as reported."),
    ("country_codes", "string", "n/a", ISO2_LIST, "Countries the food use is reported from."),
    ("regulatory_jurisdiction", "string", "n/a", r"re:([A-Z]{2}|EU)?", "Jurisdiction of the status below: ISO2 code or EU."),
    ("regulatory_status", "string", "n/a", ["permitted food", "novel food, authorised", "novel food, not authorised",
                                             "GRAS", "food supplement only", "restricted", "prohibited", "not assessed", "unknown"],
     "Food-regulatory status in that jurisdiction."),
    ("regulation_ref", "string", "n/a", "*", "Catalogue entry, regulation or notice the status comes from."),
    ("composition_source", "string", "n/a", "*", "Composition record, e.g. a USDA FoodData Central or FooDB identifier."),
    ("safety_note", "text", "n/a", "*", "Toxicity or processing requirement noted for food use."),
] + PROVENANCE

# ---- the public per-plant headline -------------------------------------------------------

PLANT_EVIDENCE_SUMMARY = [
    ("species_id", "string", "n/a", "fk:species_master.species_id", "Atlas taxon identifier."),
    ("inclusion_tier", "string", "n/a", ["curated core", "global layer"], "As in taxon_identity."),
    ("n_use_sources", "int", "sources", "0..", "Distinct sources of use records."),
    ("n_pharmacopoeias", "int", "pharmacopoeias", "0..", "Distinct pharmacopoeias with a monograph."),
    ("medicine_systems", "string", "n/a", "*", "Semicolon-separated medicine systems with recorded use."),
    ("max_evidence_level", "string", "n/a", SUMMARY_LEVELS,
     "Highest level among double-reviewed active results: L0 use only, L1 in vitro, L2 in vivo, L3 clinical."),
    ("n_activity_l1", "int", "records", "0..", "Double-reviewed in vitro records."),
    ("n_activity_l2", "int", "records", "0..", "Double-reviewed in vivo records."),
    ("n_activity_l3", "int", "records", "0..", "Double-reviewed clinical records."),
    ("use_activity_concordance", "string", "n/a", ["L3", "L2", "L1", "none", "not assessed"],
     "Highest level at which an activity matches a traditional use category of the plant."),
    ("n_compounds_database", "int", "compounds", "0..", "Distinct compounds linked by databases."),
    ("n_compounds_analytical", "int", "compounds", "0..", "Distinct compounds in analytical reports."),
    ("n_compounds_msi1", "int", "compounds", "0..", "Distinct compounds confirmed at MSI level 1."),
    ("n_fingerprints", "int", "records", "0..", "Whole-material fingerprint records."),
    ("food_use", "string", "n/a", ["yes", "no record", "not assessed"], "Whether any food use is recorded."),
    ("food_categories", "string", "n/a", "*", "Semicolon-separated food categories."),
    ("gbif_download_doi", "string", "n/a", r"re:(10\.15468/dl\.[a-z0-9]+)?", "Download the occurrence aggregates come from."),
]

RECORD_TABLES = {
    "taxon_identity.csv": (1, "private", TAXON_IDENTITY),
    "taxon_distribution.csv": (1, "private", TAXON_DISTRIBUTION),
    "use_records.csv": (2, "private", USE_RECORDS),
    "traditional_properties.csv": (2, "private", TRADITIONAL_PROPERTIES),
    "activity_records.csv": (3, "private", ACTIVITY_RECORDS),
    "occurrence_source.csv": (4, "public", OCCURRENCE_SOURCE),
    "compound_reports.csv": (5, "private", COMPOUND_REPORTS),
    "fingerprint_records.csv": (5, "private", FINGERPRINT_RECORDS),
    "food_uses.csv": (6, "private", FOOD_USES),
    "plant_evidence_summary.csv": (0, "public", PLANT_EVIDENCE_SUMMARY),
}
LAYER_NAMES = {0: "per-plant headline", 1: "identity", 2: "ethnopharmacological use",
               3: "pharmacological / biological activity", 4: "occurrence", 5: "molecules reported", 6: "food use"}


def check_methods(value: str) -> str:
    """analytical_methods is a semicolon list from ANALYTICAL_METHODS; returns '' or a reason."""
    bad = [m for m in (v.strip() for v in (value or "").split(";")) if m and m not in ANALYTICAL_METHODS]
    return f"analytical_methods: {bad} not in the method list" if bad else ""


def validate(tables: dict[str, list[dict]]) -> list[str]:
    """Validate record tables (name -> rows) against RECORD_TABLES; returns violations."""
    lookup = {**tables}
    problems = []
    for name, rows in tables.items():
        if name not in RECORD_TABLES:
            continue
        fields = RECORD_TABLES[name][2]
        names = [f[0] for f in fields]
        for i, row in enumerate(rows, start=2):
            missing = [n for n in names if n not in row]
            if missing:
                problems.append(f"{name} row {i}: missing {missing}")
            for field in fields:
                if field[0] in row:
                    reason = S.check_value(field, row[field[0]], lookup)
                    if reason:
                        problems.append(f"{name} row {i}: {reason}")
            if "analytical_methods" in row:
                reason = check_methods(row["analytical_methods"])
                if reason:
                    problems.append(f"{name} row {i}: {reason}")
    return problems


def render() -> str:
    out = ["# Six-layer plant record schema", "",
           "Generated by `scripts/record_schema.py`; do not edit by hand. Status: **backfilled for the curated taxa; nothing human-reviewed yet** (`scripts/backfill_records.py`).", "",
           "Every atlas plant links six layers: identity, ethnopharmacological use, pharmacological / biological "
           "activity, occurrence, molecules reported, and food use. Record-level tables are private (held in the "
           "evidence engine, like `uses.csv` and `pharmacology.csv`); the public atlas publishes "
           "`plant_evidence_summary.csv` and `occurrence_source.csv` only.", "",
           "## Rules", "",
           "- **Evidence level and source reliability are separate.** `evidence_level` is the study type on an ordered "
           "scale (L1 in vitro, L2 in vivo, L3 clinical; L0 is traditional use with no activity record). `evidence_grade` "
           "is the A-D reliability of the source. Neither stands in for the other.",
           "- **Molecule claims are kept apart.** A database link, an analytical report (method plus MSI identification "
           "level), a pharmacopoeial marker, and a whole-material fingerprint (IR, NIR, HPTLC) are different claims.",
           "- **Inactive results are recorded.** `outcome` keeps negative findings.",
           "- **Every record carries its licence.** Commercial builds drop records whose `source_licence` forbids it.",
           "- **Only double-reviewed records count** toward the published per-plant summary.",
           "- **Traditional knowledge is recorded as published, with attribution.** Nothing is collected first-hand.", "",
           "## Evidence levels", "", "| Value | Counts toward |", "|---|---|"]
    for lvl in EVIDENCE_LEVELS:
        counts = {"in silico": "not counted (open decision)", "not classified": "not counted"}.get(lvl, lvl.split()[0][:2])
        out.append(f"| {lvl} | {counts} |")
    out.append("")
    for name, (layer, access, fields) in RECORD_TABLES.items():
        out += [f"## {name}", "", f"Layer: {LAYER_NAMES[layer]}. Access: {access}.", "",
                "| Field | Type | Unit | Allowed values / range | Definition |", "|---|---|---|---|---|"]
        for fname, dtype, unit, allowed, definition in fields:
            out.append(f"| `{fname}` | {dtype} | {unit if unit != 'n/a' else ''} | {S._allowed_text(allowed)} | {definition} |")
        out.append("")
    return "\n".join(out)


if __name__ == "__main__":
    import atlas_lib as L
    (L.DOCS / "RECORD_SCHEMA.md").write_text(render(), encoding="utf-8")
    n = sum(len(t[2]) for t in RECORD_TABLES.values())
    print(f"docs/RECORD_SCHEMA.md written: {len(RECORD_TABLES)} tables, {n} fields")
