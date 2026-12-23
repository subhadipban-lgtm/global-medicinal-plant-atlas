#!/usr/bin/env python3
"""Generate the static atlas site into web/.

Pages
  index.html     overview with the basin map and headline statistics
  explore.html   full occurrence map, filters, species table
  methods.html   sources, grading rubric, generalisation policy, software, limitations
  about.html     authors, affiliations, funding, contact
  species/index.html and species/<genus>-<species>.html   one page per taxon

Data
  web/data/species.json            the species table used by the maps and DataTables
  web/data/site_stats.json         headline numbers
  web/data/software_versions.json  versions recorded on the Methods page
  web/data/geo/                   runtime map layers (fetched by the pages; not a download page)
  web/data/geo/                    written by scripts/build_geo.py and fetch_baselayers.py

Nothing in the output depends on the date the script is run, so repeated builds are identical.

Usage: python scripts/build_site.py
"""
from __future__ import annotations

import csv
import html
import json
import platform
import re
import shutil
import sys
from collections import Counter, defaultdict
from importlib import metadata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import atlas_lib as L  # noqa: E402
from sustainability.species_section import render as sustain_section  # noqa: E402
import phytomedicine_page  # noqa: E402

VERSION = L.read_json(L.ROOT / "version.json")
DATA_CUTOFF = VERSION["data_cutoff"]
REPO = "https://github.com/subhadipban-lgtm/global-medicinal-plant-atlas"
BOOTSTRAP_CSS = ("https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/css/bootstrap.min.css",
                 "sha384-QWTKZyjpPEjISv5WaRU9OFeRpok6YctnYmDr5pNlyT2bRjXh0JMhjY6hW+ALEwIH")
BOOTSTRAP_JS = ("https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/js/bootstrap.bundle.min.js",
                "sha384-YvpcrYf0tY3lHB60NNkmXc5s9fDVZLESaAA55NDzOxhy9GkcIdslK1eN7N6jIeHz")
COUNTRY_NAMES = L.COUNTRY_NAMES
GRADE_TEXT = {
    "A": "resolved journal-article metadata",
    "B": "resolved book or reference metadata",
    "C": "resolved report metadata; row grades also include unverified citations",
    "D": "insufficient verified sources; web or no citation",
}
EVIDENCE = L.ROOT / "data" / "evidence"
# ---- macroecology (Shrestha et al. 2025 framework) ------------------------
ISO2L3 = {"CN": ("CHC", "CHS"), "KH": ("CBD",), "LA": ("LAO",), "MM": ("MYA",),
          "TH": ("THA",), "VN": ("VIE",)}
L3_LABEL = {"CHC": "China South-Central", "CHS": "China Southeast", "CBD": "Cambodia",
            "LAO": "Laos", "MYA": "Myanmar", "THA": "Thailand", "VIE": "Vietnam"}
MEKONG_L3 = {"CBD", "LAO", "MYA", "THA", "VIE", "CHC", "CHS"}
REALM_COLORS = {"Indomalaya": "#166a4f", "Palearctic": "#1f5f8b", "Afrotropic": "#b36b00",
                "Nearctic": "#7a5fa6", "Neotropic": "#4a8f8a", "Australasia": "#a63d57"}
SHRESTHA_DOI = "10.1016/j.cub.2025.09.050"
# The single Shrestha citation shown on every species page (macroecological-context
# footnote) and as footnote 1 on the Methods page. Defined once so the 333 copies
# are generated from one source rather than pasted per page.
SHRESTHA_REF = ("Shrestha et al., The human fingerprint of medicinal plant species diversity, "
                "Current Biology (2025), doi:" + SHRESTHA_DOI + ".")


def macro_class_badge(cls: str) -> str:
    if cls == "hotspot":
        return '<span class="badge badge-hotspot">hotspot</span>'
    if cls == "coldspot":
        return '<span class="badge badge-coldspot">coldspot</span>'
    if cls == "not_significant":
        return '<span class="badge text-bg-light border">not significant</span>'
    return '<span class="badge text-bg-secondary">no data</span>'


def load_macroecology() -> dict:
    mdir = L.ROOT / "data" / "processed" / "macroecology"

    def csv_of(name):
        p = mdir / name
        return L.read_csv(p) if p.exists() else []

    scatter = []
    src = L.ROOT / "data" / "raw" / "shrestha2025" / "data.csv"
    if src.exists():
        with open(src, newline="", encoding="latin-1") as f:
            for r in csv.DictReader(f):
                if r["realm"] in ("Antarctica", "Oceania"):
                    continue
                try:
                    scatter.append({"vas": float(r["vas_rich"]), "med": float(r["med_rich"]),
                                    "realm": r["realm"], "code": r["TDWG"],
                                    "name": r["LEVEL3_NAME"]})
                except (ValueError, KeyError):
                    pass
    residual = csv_of("mekong_residual_analysis.csv")
    validation = {}
    vp = mdir / "reproduction_validation.json"
    if vp.exists():
        validation = json.loads(vp.read_text(encoding="utf-8"))
    return {
        "residual": residual,
        "residual_by_code": {r["wgsrpd_code"]: r for r in residual},
        "slopes": csv_of("slope_comparison.csv"),
        "leverage": csv_of("mekong_leverage.csv"),
        "coverage": {r["species_id"]: r for r in csv_of("mekong_wcvp_coverage.csv")},
        "coldspots": csv_of("mekong_internal_coldspots.csv"),
        "validation": validation,
        "scatter": scatter,
    }


def shrestha_commit() -> str:
    p = L.ROOT / "data" / "raw" / "shrestha2025" / "commit.txt"
    return p.read_text(encoding="utf-8").strip()[:10] if p.exists() else "not cached"
NAV = [("index.html", "Atlas", "index"), ("explore.html", "Explore", "explore"),
       ("species/index.html", "Species", "species"),
       ("phytomedicine.html", "Discovery", "phytomedicine"),
       ("sustainability.html", "Sustainability", "sustainability"),
       ("methods.html", "Methods", "methods"),
       ("data.html", "Data", "data"),
       ("global.html", "Global", "global"),
        ("trade.html", "Trade", "trade"),
       ("about.html", "About", "about")]


# ------------------------------------------------------------------ small helpers
def e(value) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def n(value) -> str:
    try:
        return f"{int(float(value or 0)):,}"
    except (ValueError, TypeError):
        return "–"


def slug_of(species_id: str) -> str:
    return species_id[3:]


def badge_grade(g: str) -> str:
    return f'<span class="badge badge-grade {e(g)}" title="Evidence grade {e(g)}">{e(g)}</span>'


def badge_iucn(code: str) -> str:
    first = (code or "").split("/")[0]
    if not first:
        return '<span class="text-muted" title="No IUCN category recorded">–</span>'
    return f'<span class="badge badge-iucn {e(first)}" title="IUCN category {e(code)}">{e(code)}</span>'


def doi_link(doi: str, grade_basis: str = "") -> str:
    """Link to the confirmed article; say so when the identifier printed in the source was wrong."""
    if not doi:
        return ""
    corrected = "printed identifier was wrong" in (grade_basis or "")
    label = "Corrected DOI" if corrected else "DOI"
    title = ("The DOI printed in the source does not resolve to this article; this is the DOI of the article that was confirmed."
             if corrected else "DOI of the confirmed article")
    return f' <a href="https://doi.org/{e(doi)}" target="_blank" rel="noopener" title="{e(title)}">{label}</a>'


def north_arrow() -> str:
    return ('<div class="north-arrow" title="North is up"><svg width="18" height="26" viewBox="0 0 18 26" role="img" aria-label="North arrow">'
            '<polygon points="9,1 15,19 9,15 3,19" fill="#166a4f"/>'
            '<text x="9" y="25" text-anchor="middle" font-size="8" font-weight="700" fill="#1c2420">N</text></svg></div>')


def human(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return ""


MAP_LEGEND = '''<div class="map-legend legend-grade">
  <div><strong>Occurrence records</strong> · colour = evidence grade</div>
  <div><span class="sw" style="background:#1b5e20"></span>A resolved journal metadata</div>
  <div><span class="sw" style="background:#b36b00"></span>B reference book or flora</div>
  <div><span class="sw" style="background:#66707a"></span>C specimen or observation</div>
  <div><span class="sw" style="background:#fff;border:2px solid #66707a;width:10px;height:10px"></span>hollow = observation · filled = specimen</div>
  <div><span class="sw" style="background:#166a4f;opacity:.2;border:1px dashed #166a4f"></span>Mekong basin boundary</div>
  <div><span class="sw" style="background:#1f5f8b;border-radius:2px"></span>Mekong River</div>
</div>'''


# ------------------------------------------------------------------ page shell
def page(title: str, body: str, active: str, description: str, script: str, need: tuple = ("map",), base: str = "") -> str:
    links = "".join(
        f'<a class="nav-link{" active" if key == active else ""}" data-page="{key}" href="{href}">{label}</a>'
        for href, label, key in NAV)
    css, css_sri = BOOTSTRAP_CSS
    js, js_sri = BOOTSTRAP_JS
    tags = []
    if "map" in need:
        tags += ['<link href="assets/vendor/leaflet/leaflet.css" rel="stylesheet">',
                 '<link href="assets/vendor/markercluster/MarkerCluster.css" rel="stylesheet">',
                 '<link href="assets/vendor/markercluster/MarkerCluster.Default.css" rel="stylesheet">']
    if "table" in need:
        tags += ['<link href="assets/vendor/datatables/dataTables.bootstrap5.min.css" rel="stylesheet">']
    scripts = []
    if "table" in need:
        scripts += ["assets/vendor/jquery/jquery.min.js"]
    if "map" in need:
        scripts += ["assets/vendor/leaflet/leaflet.js", "assets/vendor/markercluster/leaflet.markercluster.js"]
    if "table" in need:
        scripts += ["assets/vendor/datatables/dataTables.min.js", "assets/vendor/datatables/dataTables.bootstrap5.min.js"]
    if "map" in need:
        scripts += ["assets/js/common.js", "assets/js/map.js", f"assets/js/{script}"]
    elif script and script != "none.js":
        scripts += ["assets/js/common.js", f"assets/js/{script}"]
    return f'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
{"<base href='" + base + "'>" if base else ""}
<title>{e(title)}</title>
<meta name="description" content="{e(description)}">
<link href="{css}" rel="stylesheet" integrity="{css_sri}" crossorigin="anonymous">
<link href="assets/css/atlas.css" rel="stylesheet">
{"".join(tags)}
</head>
<body data-page="{active}">
<nav class="navbar navbar-expand-md navbar-atlas navbar-dark">
  <div class="container-fluid px-3 px-lg-4">
    <a class="navbar-brand" href="index.html">🌿 Global Medicinal Plant Atlas</a>
    <button class="navbar-toggler" type="button" data-bs-toggle="collapse" data-bs-target="#atlasNav" aria-label="Toggle navigation"><span class="navbar-toggler-icon"></span></button>
    <div class="collapse navbar-collapse" id="atlasNav"><ul class="navbar-nav ms-auto">{links}</ul></div>
  </div>
</nav>
{body}
<footer class="atlas">
  <div class="container-fluid px-3 px-lg-4">
    <div class="row g-3">
      <div class="col-md-5">
        <strong>Global Medicinal Plant Atlas</strong> · version {e(VERSION["version"])} · data as of {e(DATA_CUTOFF)}<br>
        Occurrence records from <a href="https://www.gbif.org" target="_blank" rel="noopener">GBIF</a>; names from the GBIF backbone and
        <a href="https://www.worldfloraonline.org" target="_blank" rel="noopener">World Flora Online</a>; basin boundary
        <a href="https://doi.org/10.5281/zenodo.7622998" target="_blank" rel="noopener">Tiwari et al. (Zenodo, CC-BY 4.0)</a>;
        photos © iNaturalist contributors under their own licences.<br>
        <strong>Dataset DOI: <a href="https://doi.org/{e(VERSION["dataset_doi"])}" target="_blank" rel="noopener">{e(VERSION["dataset_doi"])}</a></strong> (concept DOI {e(VERSION["concept_doi"])}).
      </div>
      <div class="col-md-4">
        <a href="{REPO}" target="_blank" rel="noopener">Source code and documentation</a><br>
        <a href="{REPO}/blob/main/docs/QA_REPORT.md" target="_blank" rel="noopener">QA report</a> ·
        <a href="{REPO}/blob/main/docs/CONFLICT_REPORT.md" target="_blank" rel="noopener">Conflict report</a> ·
        <a href="{REPO}/blob/main/docs/data_dictionary.md" target="_blank" rel="noopener">Data dictionary</a>
      </div>
      <div class="col-md-3 text-md-end">Research resource; not medical advice.<br><a href="about.html">Contact</a></div>
    </div>
  </div>
</footer>
<script src="{js}" integrity="{js_sri}" crossorigin="anonymous"></script>
{"".join(f'<script src="{s}"></script>' for s in scripts)}
</body>
</html>
'''


# ------------------------------------------------------------------ data
EXPECTED_CONTRACT_SCHEMA = "1.0"


def check_contract_schema() -> None:
    """Fail loudly if a mirrored evidence contract has an unexpected schema
    version. Silent drift between the engine contract and this build is forbidden."""
    cdir = L.ROOT / "data" / "evidence" / "contract"
    if not cdir.exists():
        return
    import sys as _sys
    for f in sorted(cdir.glob("*.json")):
        try:
            sv = json.loads(f.read_text(encoding="utf-8")).get("schema_version")
        except json.JSONDecodeError as exc:
            _sys.exit(f"contract schema check: {f.name} is not valid JSON ({exc})")
        if sv != EXPECTED_CONTRACT_SCHEMA:
            _sys.exit(
                f"contract schema mismatch: {f.name} has schema_version {sv!r}, "
                f"build expects {EXPECTED_CONTRACT_SCHEMA!r} — refusing to build")


def load_evidence() -> dict:
    """Evidence-pipeline pilot data (Milestone 1), built from the committed
    contract aggregates so the page reproduces on a clean checkout:

      contract/species_publications.json        per-taxon publication IDs (2,317 total)
      contract/species_evidence_tier_counts.json per-taxon tier breakdown (sums to 2,317)
      contract/species_network_summary.json
      pilot_species.csv, species_compound.csv, prisma_flow.json

    The full publications.csv / search_log.csv (the restricted evidence-pipeline
    tables) are NOT read: they are gitignored and withheld from publication, and
    the aggregate per-taxon publication counts here are identical to what those
    tables would yield after the tier assignment.
    """
    out = {"summary": {}, "pubs": {}, "order": [], "generated": "",
           "totals": {"pubs": 0, "compounds": 0, "resolved": 0}}
    # Prefer the committed, numbers-only manifest: identical aggregates, and
    # sufficient on a clean checkout (the restricted inputs are not in the repo).
    manifest_path = L.PROCESSED / "evidence_manifest.json"
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        out["generated"] = manifest.get("generated", "")
        out["gms"] = manifest.get("gms")
        out["expanded_retrieval"] = manifest.get("expanded_retrieval")
        out["totals"]["unique_pubs"] = manifest.get("totals", {}).get("unique_pubs", 1880)
        out["totals"]["needs_review"] = manifest.get("totals", {}).get("needs_review", 190)
        for t in manifest["taxa"]:
            sid = t["species_id"]
            out["summary"][sid] = {
                "name": t["name"], "family": t["family"],
                "n_pubs": t["n_pubs"],
                "tiers": t["tiers"],
                "n_compounds": t["n_compounds"],
                "n_resolved": t["n_resolved"],
                "network": t.get("network", {}),
            }
            out["totals"]["pubs"] += t["n_pubs"]
            out["totals"]["compounds"] += t["n_compounds"]
            out["totals"]["resolved"] += t["n_resolved"]
        out["order"] = sorted(out["summary"], key=lambda s: out["summary"][s]["name"].lower())
        return out
    # Full (restricted) build path: rebuild the aggregates directly from the
    # local contract files + pilot/compounds present on disk.
    tiers_path = EVIDENCE / "contract" / "species_evidence_tier_counts.json"
    pubs_path = EVIDENCE / "contract" / "species_publications.json"
    pilot_path = EVIDENCE / "pilot_species.csv"
    if not (tiers_path.exists() and pubs_path.exists() and pilot_path.exists()):
        return out
    tiers = json.loads(tiers_path.read_text(encoding="utf-8")).get("species_evidence_tier_counts", {})
    pub_ids = json.loads(pubs_path.read_text(encoding="utf-8")).get("species_publications", {})
    network = {}
    ns_path = EVIDENCE / "contract" / "species_network_summary.json"
    if ns_path.exists():
        network = json.loads(ns_path.read_text(encoding="utf-8")).get("species_network_summary", {})
    prisma_path = EVIDENCE / "prisma_flow.json"
    if prisma_path.exists():
        out["generated"] = json.loads(prisma_path.read_text(encoding="utf-8")).get("generated", "")
    pilot = {r["species_id"]: r for r in L.read_csv(pilot_path)}
    compounds = defaultdict(lambda: {"n": 0, "resolved": 0})
    for c in L.read_csv(EVIDENCE / "species_compound.csv"):
        compounds[c["species_id"]]["n"] += 1
        if c["structure_status"] == "resolved":
            compounds[c["species_id"]]["resolved"] += 1
    gms = None
    gms_pub = EVIDENCE / "publications_gms.csv"
    if gms_pub.exists():
        n_gms_pubs = sum(1 for _ in L.read_csv(gms_pub))
        n_gms_comp = n_gms_plants = n_gms_wcvp = 0
        gms_comp = EVIDENCE / "compounds_gms.csv"
        if gms_comp.exists():
            n_gms_comp = sum(1 for _ in L.read_csv(gms_comp))
        gms_cov = EVIDENCE / "gms_wcvp_coverage.csv"
        if gms_cov.exists():
            cov_rows = L.read_csv(gms_cov)
            n_gms_plants = len(cov_rows)
            n_gms_wcvp = sum(1 for r in cov_rows if r["in_wcvp"] == "1")
        gms = {"papers": n_gms_pubs, "plants": n_gms_plants, "wcvp": n_gms_wcvp, "molecule_rows": n_gms_comp}
    out["gms"] = gms
    for sid, row in pilot.items():
        n_pubs = len(pub_ids.get(sid, []))
        out["summary"][sid] = {
            "name": row["accepted_name"], "family": row["family"],
            "n_pubs": n_pubs,
            "tiers": tiers.get(sid, {}),
            "n_compounds": compounds[sid]["n"],
            "n_resolved": compounds[sid]["resolved"],
            "network": network.get(sid, {}),
        }
        out["totals"]["pubs"] += n_pubs
        out["totals"]["compounds"] += compounds[sid]["n"]
        out["totals"]["resolved"] += compounds[sid]["resolved"]
    out["order"] = sorted(out["summary"], key=lambda s: out["summary"][s]["name"].lower())
    return out


ADDED_SOURCES = {"SRC-011": "the Thorel survey", "SRC-021": "the Ayurvedic Pharmacopoeia of India",
                 "SRC-022": "the Thai Herbal Pharmacopoeia", "SRC-023": "TCMID v2"}


def joined(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def species_composition(sm) -> dict:
    """Taxa added outside the workbook, by the source that brought them in (first match wins)."""
    added = {}
    for r in sm:
        ids = (r.get("source_ids") or "").replace(" ", "").split(";")
        for src in ("SRC-021", "SRC-022", "SRC-023", "SRC-011"):
            if src in ids:
                added[src] = added.get(src, 0) + 1
                break
    return {"total": len(sm), "added": sum(added.values()), "by_source": added}


def load() -> dict:
    d = {t: L.read_csv(L.PROCESSED / f"{t}.csv") for t in
         ("species_master", "uses", "pharmacology", "conservation_trade", "references")}
    d["uses_by"], d["pharm_by"], d["cons_by"] = defaultdict(list), defaultdict(list), {}
    for u in d["uses"]:
        d["uses_by"][u["species_id"]].append(u)
    for p in d["pharmacology"]:
        d["pharm_by"][p["species_id"]].append(p)
    for c in d["conservation_trade"]:
        d["cons_by"].setdefault(c["species_id"], c)
    path = L.RAW / "inat_photos.json"
    # Only photos whose iNaturalist taxon name equals the accepted name are shown.
    d["photos"] = {k: v for k, v in (L.read_json(path) if path.exists() else {}).items()
                   if v and v.get("url") and v.get("name_matches")}
    d["evidence"] = L.read_json(L.PROCESSED / "evidence_summary.json")
    d["occ"] = L.read_json(L.PROCESSED / "occurrence_build_summary.json")
    d["geo"] = L.read_json(L.GEO / "_occurrence_geo_summary.json")
    d["layers"] = L.read_json(L.GEO / "_layer_provenance.json")
    d["ev"] = load_evidence()
    d["macro"] = load_macroecology()
    for key, name in (("sust_pressure", "harvest_pressure_summary.csv"),
                      ("sust_hydro", "hydrological_fragmentation.csv"),
                      ("sust_sdm", "sdm_results.csv"),
                      ("sust_sdm_perf", "sdm_performance.csv"),
                      ("sust_cult", "cultivation_summary.csv")):
        path = L.PROCESSED / name
        d[key] = L.read_csv(path) if path.exists() else []
    d["sust_pressure_by"] = {r["species_id"]: r for r in d["sust_pressure"]}
    d["sust_hydro_by"] = {r["species_id"]: r for r in d["sust_hydro"]}
    d["sust_sdm_perf_by"] = {r["species_id"]: r for r in d["sust_sdm_perf"]}
    d["sust_sdm_by"] = {r["species_id"]: r for r in d["sust_sdm"]}
    d["bioeconomy_by"] = {r["species_id"]: r for r in L.read_csv(L.PROCESSED / "bioeconomy_profiles.csv")}
    d["sust_cult_by"] = {r["species_id"]: r for r in d["sust_cult"]}
    d["phyto"] = phytomedicine_page.load()
    return d


def species_json(d: dict) -> list[dict]:
    out = []
    for r in d["species_master"]:
        out.append({
            "id": r["species_id"], "name": r["accepted_name"], "authorship": r["scientific_name_authorship"],
            "family": r["family"], "genus": r["genus"], "taxon_rank": r["taxon_rank"],
            "countries": [c for c in r["countries_present"].split(",") if c],
            "occ_countries": [c for c in r["occurrence_countries"].split(",") if c],
            "grade": r["evidence_grade"], "iucn": r["iucn_category_code"].split("/")[0],
            "iucn_full": r["iucn_category_code"], "cites_appendix": r["cites_appendix"], "life_form": r["life_form"],
            "n_in_basin": int(r["n_occurrence_in_basin"] or 0), "n_records": int(r["n_occurrence_records"] or 0),
            "n_outside": int(r["n_occurrence_outside_basin"] or 0), "sensitive": r["sensitive_species"],
            "sensitivity_reason": r["sensitivity_reason"],
            "synonyms": json.loads(r["synonyms"] or "[]"), "local_names": json.loads(r["local_names_json"] or "{}"),
            "n_uses": len(d["uses_by"].get(r["species_id"], [])),
            "n_pharm": len(d["pharm_by"].get(r["species_id"], [])), "same_as": r["same_gbif_taxon_as"],
        })
    return out


def software_versions(layers: dict) -> dict:
    def vendor(path: str, pattern: str) -> str:
        found = re.search(pattern, (L.WEB / "assets" / "vendor" / path).read_text(encoding="utf-8", errors="replace"))
        return found.group(1) if found else "unknown"

    packages = {}
    for dist in ("openpyxl", "shapely", "pyshp"):
        try:
            packages[dist] = metadata.version(dist)
        except metadata.PackageNotFoundError:
            packages[dist] = "unknown"
    return {
        "Python": platform.python_version(),
        "Python packages": ", ".join(f"{k} {v}" for k, v in packages.items()),
        "R / WorldFlora": "4.6.1 / 1.14-5 (taxonomic matching, scripts/match_wfo.R)",
        "Leaflet": vendor("leaflet/leaflet.js", r'version="([\d.]+)"'),
        "Leaflet.markercluster": "1.5.3",
        "DataTables": vendor("datatables/dataTables.min.js", r'"(\d+\.\d+\.\d+)"'),
        "DataTables Bootstrap 5 integration": "2.1.8",
        "jQuery": vendor("jquery/jquery.min.js", r"jQuery v([\d.]+)"),
        "Bootstrap (CDN, subresource integrity pinned)": "5.3.3",
        "Natural Earth": layers.get("mekong_river_naturalearth.geojson", {}).get("natural_earth_version", "v5.1.2"),
        "Basemap": "CARTO Positron raster tiles",
    }


# ------------------------------------------------------------------ pages
def home(d: dict) -> str:
    sp, ev, geo = d["species_master"], d["evidence"], d["geo"]
    sust_hp = sum(1 for r in d["sust_pressure"] if r["harvest_pressure_class"] in ("high", "very high"))
    bio_unknown = sum(1 for r in d["bioeconomy_by"].values()
                   if r.get("bioeconomy_priority_tier", "unknown") == "unknown")
    sust_hy = sum(1 for r in d["sust_hydro"] if r["hydrological_vulnerability_class"] == "high")
    sust_sdm_state = "not assessed" if not any(r.get("projected_range_change_pct") for r in d["sust_sdm"]) else "exploratory results available"
    in_basin = geo["inside_basin"]
    grades = ev.get("species_by_grade", {})
    # Why B and C read 0: a taxon needs two distinct resolved sources of one type.
    rows_by_grade = defaultdict(int)
    for table in ev.get("rows_by_grade", {}).values():
        for g, k in table.items():
            rows_by_grade[g] += k
    d_single = ev.get("single_verified_source_share_by_grade", {}).get("D", {}).get("single_verified_source", 0)
    cult_ok = sum(1 for r in d["sust_cult"] if r.get("cultivation_feasibility_class") in ("high", "moderate"))
    ev_tot = d["ev"]["totals"]
    # A headline tile equal to the inventory size read as "nothing assessed";
    # state the bioeconomy-tier status as a layer summary instead.
    bio_tiered = len(sp) - bio_unknown
    bio_fields = ("value_chain_type", "trade_exposure", "certification_readiness",
                  "livelihood_dependence", "market_price_proxy")
    bio_coded = sum(1 for r in d["bioeconomy_by"].values()
                    if any((r.get(f) or "unknown").strip() not in ("", "unknown") for f in bio_fields))
    bio_line = (f"{n(bio_tiered)} of {n(len(sp))} taxa assigned a priority tier; value-chain, trade and price fields coded for "
                f"{n(bio_coded)} taxa (separate from evidence grades and IUCN status)")
    outside_n = geo["outside_basin"]["records"]
    countries = "".join(f'<option value="{c}">{e(COUNTRY_NAMES[c])}</option>'
                        for c in sorted(COUNTRY_NAMES, key=lambda c: COUNTRY_NAMES[c]))
    n_ungraded = len(sp) - sum(grades.get(g, 0) for g in ("A", "B", "C", "D"))
    ungraded_note = (f"The other {n(n_ungraded)} taxa were added from sources outside the workbook and have not been graded yet."
                     if n_ungraded > 0 else "")
    grade_line = " ".join(f'{badge_grade(g)} <span class="text-light">{n(grades.get(g, 0))}</span>' for g in ("A", "B", "C", "D"))
    return page("Global Medicinal Plant Atlas", f'''
<header class="hero">
  <div class="container-fluid px-3 px-lg-4 py-4 py-lg-5">
    <div class="row g-4 align-items-center">
      <div class="col-lg-7">
        <h1 class="display-6">Global Medicinal Plant Atlas</h1>
        <p class="lead mt-3">Where medicinal plants of the Mekong basin occur, how they are used, what is known about their chemistry,
        and how strong the evidence behind each statement is — for Cambodia, China (Yunnan and Guangxi), Laos, Myanmar, Thailand and Vietnam.</p>
        <p class="small">A curated inventory of {n(len(sp))} taxa from selected sources, not a complete census of Mekong medicinal flora.
        <a class="text-light" href="sustainability.html#coverage-scope">Why macroecology reports larger counts</a>.</p>
        <div class="mt-4 d-flex flex-wrap gap-3">
          <a class="btn btn-success btn-lg" href="explore.html">Explore occurrences</a>
          <a class="btn btn-outline-light btn-lg" href="species/index.html">Browse {n(len(sp))} taxa</a>
          <a class="btn btn-outline-light btn-lg" href="methods.html">Methods</a>
        </div>
      </div>
      <div class="col-lg-5">
        <div class="row g-3">
          <div class="col-6 stat"><div class="n">{n(len(sp))}</div><div class="l">taxa in the curated inventory</div></div>
          <div class="col-6 stat"><div class="n">{n(in_basin["records"])}</div><div class="l">occurrence records inside the basin</div></div>
          <div class="col-6 stat"><div class="n">6</div><div class="l">basin countries</div></div>
          <div class="col-6 stat"><div class="n">{n(in_basin["species"])}</div><div class="l">taxa with records inside the basin</div></div>
          <div class="col-6 stat"><div class="n">{n(len(d["uses"]))}</div><div class="l">ethnobotanical use records</div></div>
          <div class="col-6 stat"><div class="n">{n(len(d["pharmacology"]))}</div><div class="l">pharmacology records</div></div>
        </div>
        <div class="small mt-3">Taxa by best evidence grade: {grade_line}</div>
        <p class="small mt-1 mb-0 grade-note">Grades describe source provenance, not claim support. A taxon takes a grade only with two distinct
          resolved sources of the same type, so B and C read 0: no book citation has resolved yet (B), and the {n(rows_by_grade["C"])} C-graded
          records cite sources that could not be confirmed. {n(d_single)} of the {n(grades.get("D", 0))} D taxa have one verified source.
          {ungraded_note}
          <a class="text-light" href="methods.html">Grading rubric</a></p>
        <div class="atlas-status-strip mt-3" role="list" aria-label="Atlas layer summaries">
          <a role="listitem" class="status-pill" href="phytomedicine.html#literature"><strong>Literature retrieval (pilot):</strong>
            {n(ev_tot["pubs"])} records · {n(ev_tot.get("unique_pubs", 1880))} unique publications across {n(len(d["ev"]["order"]))} taxa</a>
          <a role="listitem" class="status-pill" href="sustainability.html"><strong>Sustainability:</strong>
            {e(sust_hp)} taxa with high / very high pressure proxies · {e(sust_hy)} with high dam proximity · climate SDM {e(sust_sdm_state)}</a>
          <a role="listitem" class="status-pill" href="sustainability.html#cultivation-screening"><strong>Chemistry &amp; cultivation:</strong>
            {n(ev_tot["compounds"])} pilot compound records ({n(ev_tot["resolved"])} with resolved structures) · {n(cult_ok)} of {n(len(d["sust_cult"]))}
            screened taxa with high or moderate cultivation feasibility</a>
          <a role="listitem" class="status-pill" href="data.html#ds-bioeconomy_priority_summary"><strong>Bioeconomy priority:</strong>
            {bio_line}</a>
        </div>
      </div>
    </div>
  </div>
</header>
<main class="container-fluid px-3 px-lg-4 py-4">
  <h2 class="h4">Occurrence records</h2>
  <p class="text-muted small mb-2">Every one of the {n(in_basin["records"])} georeferenced records that falls inside the basin boundary, coloured by evidence grade.
  {n(geo["outside_basin"]["records"])} further records from the same countries lie outside the basin. In-basin records are shown as published; out-of-basin
  records are generalised to one point per species per half-degree cell.</p>
  <div class="d-flex flex-wrap align-items-center gap-2 mb-2" role="group" aria-label="Map record scope">
    <div class="btn-group btn-group-sm map-scope-toggle" id="mapScope" data-outside="{outside_n}">
      <input class="btn-check" type="radio" name="mapScope" id="scopeInBasin" value="in" checked disabled>
      <label class="btn btn-outline-secondary" for="scopeInBasin">In-basin records ({n(in_basin["records"])})</label>
      <input class="btn-check" type="radio" name="mapScope" id="scopeAll" value="all" disabled>
      <label class="btn btn-outline-secondary" for="scopeAll">All records ({n(outside_n + in_basin["records"])})</label>
    </div>
    <span class="small text-muted" id="scopeNote" aria-live="polite">The record scope can be switched once the in-basin layer has loaded.</span>
  </div>
  <div class="map-shell map-home">
    <div class="map" id="map" role="application" aria-label="Map of occurrence records inside the Mekong basin"></div>
    <div class="map-tools">{north_arrow()}</div>
    <div class="map-status" id="homeStatus" aria-live="polite">Loading records…</div>
    {MAP_LEGEND}
    <div class="map-legend legend-scope">
      <div><strong>Record scope</strong></div>
      <div><span class="sw" style="background:#1b5e20"></span>in-basin record (inside the basin boundary)</div>
      <div><span class="sw" style="background:#66707a;opacity:.55"></span>out-of-basin record (same six countries, outside the basin; generalised to a half-degree cell)</div>
    </div>
    <div id="homeLoading" class="map-status map-loading" role="status" aria-live="polite">
      <span class="spinner" aria-hidden="true"></span>
      <span>Loading {n(in_basin["records"])} in-basin records (<span id="homeLoadingStep">0 of 3 parts ready</span>)…</span>
      <noscript>The map needs JavaScript; every table is downloadable from the Data page.</noscript>
    </div>
  </div>
  <div class="row g-3 mt-1 align-items-center">
    <div class="col-auto"><label class="small text-muted me-2" for="homeCountry">Country</label>
      <select class="form-select form-select-sm d-inline-block w-auto" id="homeCountry"><option value="">All</option>{countries}</select></div>
    <div class="col-auto"><label class="small text-muted me-2" for="homeSearch">Find a species</label>
      <input class="form-control form-control-sm d-inline-block w-auto" id="homeSearch" placeholder="e.g. Curcuma, Zingiberaceae"></div>
  </div>
  <div class="row g-3 mt-1">
    <div class="col-md-6 col-xl-3"><div class="card h-100"><div class="card-body"><h3 class="h6 card-title">Explore</h3>
      <p class="small mb-2">Clustered occurrences with filters for species, country, family, life form, IUCN status and CITES appendix.</p>
      <a href="explore.html">Open the explore page</a></div></div></div>
    <div class="col-md-6 col-xl-3"><div class="card h-100"><div class="card-body"><h3 class="h6 card-title">Species</h3>
      <p class="small mb-2">One page per taxon: map, ethnobotany, pharmacology, conservation status and links to GBIF, WFO and POWO.</p>
      <a href="species/index.html">Browse all taxa</a></div></div></div>
    <div class="col-md-6 col-xl-3"><div class="card h-100"><div class="card-body"><h3 class="h6 card-title">Methods</h3>
      <p class="small mb-2">Sources, the evidence-grading rubric, the coordinate generalisation policy and the limitations.</p>
      <a href="methods.html">Read the methods</a></div></div></div>
    <div class="col-md-6 col-xl-3"><div class="card h-100"><div class="card-body"><h3 class="h6 card-title">Cite the dataset</h3>
      <p class="small mb-2">The data are archived on Zenodo with a citable DOI; the Darwin Core Archive and every table are downloadable from the record.</p>
      <a href="https://doi.org/{e(VERSION["dataset_doi"])}" target="_blank" rel="noopener">Open the Zenodo record</a></div></div></div>
  </div>
  <aside class="contribute-box mt-3" aria-labelledby="contribute-heading">
    <h3 class="h6" id="contribute-heading">Contributing field survey data</h3>
    <p class="small mb-0">Plot, transect or voucher records from the basin reach this atlas through GBIF. Publish them as a
      <a href="https://dwc.tdwg.org/" target="_blank" rel="noopener">Darwin Core</a> occurrence or sampling-event dataset via an IPT or a
      <a href="https://www.gbif.org/publishing-data" target="_blank" rel="noopener">GBIF-registered publisher</a>, and the next GBIF download
      picks them up. Generalise coordinates for threatened or heavily harvested taxa before publishing, as the atlas itself does
      (<a href="methods.html">coordinate generalisation policy</a>), and keep community and ethnobotanical knowledge under the holders&rsquo;
      prior informed consent and the applicable access-and-benefit-sharing rules. The atlas&rsquo;s own Darwin Core Archive is on the
      <a href="https://doi.org/{e(VERSION["dataset_doi"])}" target="_blank" rel="noopener">Zenodo record</a>.</p>
  </aside>
</main>
''', "index", "Interactive atlas of medicinal plants of the Mekong basin: occurrences, uses, pharmacology, conservation.", "index.js")


def explore(d: dict) -> str:
    boxes = "".join(
        f'<div class="form-check form-check-inline"><input class="form-check-input" type="checkbox" value="{g}" id="grade{g}" checked>'
        f'<label class="form-check-label" for="grade{g}">{badge_grade(g)}</label></div>' for g in ("A", "B", "C", "D"))
    return page("Explore — Global Medicinal Plant Atlas", f'''
<main class="container-fluid px-3 px-lg-4 py-3">
  <h1 class="h4 mb-1">Occurrence records</h1>
  <p class="text-muted small mb-2">Colour shows the <strong>evidence grade</strong> of each record; filled markers are specimen-based and hollow markers are observations.
  A cluster opens the list of species it contains. Inside the basin every record is shown; outside it, records are generalised to half-degree cells.</p>
  <div class="map-shell map-explore">
    <div class="map" id="map" role="application" aria-label="Map of occurrence records"></div>
    <div class="filter-panel"><div class="card"><div class="card-body">
      <strong class="small">Filters</strong>
      <form id="filterPanel">
        <label class="mt-2" for="q">Search name, synonym or family</label>
        <input class="form-control" id="q" placeholder="e.g. Curcuma, Zingiberaceae" autocomplete="off">
        <label class="mt-2" for="fSpecies">Species</label><select class="form-select" id="fSpecies"><option value="">Loading…</option></select>
        <label class="mt-2" for="fCountry">Country (several allowed)</label><select class="form-select" id="fCountry" multiple size="6"></select>
        <div id="gradeBoxes" class="mt-2"><span class="d-block">Evidence grade</span>{boxes}</div>
        <label class="mt-2" for="fFamily">Family</label><select class="form-select" id="fFamily"></select>
        <label class="mt-2" for="fLifeForm">Life form</label><select class="form-select" id="fLifeForm"></select>
        <label class="mt-2" for="fIucn">IUCN status</label><select class="form-select" id="fIucn"></select>
        <label class="mt-2" for="fCites">CITES appendix</label><select class="form-select" id="fCites"></select>
        <div class="mt-3 border-top pt-2">
          <input class="form-check-input" type="checkbox" id="bioeconLayer" autocomplete="off">
          <label class="form-check-label small" for="bioeconLayer"><strong>Bioeconomy priority</strong> overlay</label>
          <div class="small text-muted mt-1" id="bioeconNote">Off by default. Colours each 5 km cell by the count of high-priority bioeconomy taxa it holds; a count of taxa, not a value.</div>
        </div>
        <div class="d-grid gap-2 mt-3"><button class="btn btn-sm btn-outline-secondary" type="button" id="resetFilters">Reset filters</button></div>
      </form>
    </div></div></div>
    <div class="map-tools">{north_arrow()}</div>
    <div class="map-status" id="mapStatus">Loading records…</div>
    {MAP_LEGEND}
    <div class="map-legend legend-bioecon" id="bioeconLegend" hidden>
      <div><strong>Bioeconomy priority</strong> <span class="text-muted small">cells with at least one high-priority taxon</span></div>
      <div><span class="sw" style="background:#b71c1c"></span>≥1 high-priority bioeconomy taxa in the cell</div>
      <div class="small text-muted">Count of taxa per 5 km cell, not a monetary value.</div>
    </div>
    <div id="loading" class="map-status" style="top:.7rem;left:.7rem;bottom:auto">Loading {n(d["geo"]["inside_basin"]["records"])} records…</div>
  </div>
  <div class="d-flex flex-wrap align-items-baseline gap-3 mt-4">
    <h2 class="h5 mb-0">Species database</h2>
    <span class="small text-muted"><span id="nSpeciesShown">–</span> species on the map · the table follows the filters</span>
    <button class="btn btn-sm btn-outline-success ms-auto" id="exportVisible">Download table as CSV</button>
  </div>
  <div class="table-responsive mt-2">
    <table class="table table-striped table-hover table-atlas nowrap" id="speciesTable">
      <thead><tr><th>Accepted name</th><th>Family</th><th>Countries with records</th><th>Evidence grade</th><th>IUCN status</th>
      <th title="Published records inside the Mekong basin boundary">Records in basin</th>
      <th title="Published records anywhere in the six basin countries">Records in countries</th><th>Species page</th></tr></thead>
      <tbody></tbody>
    </table>
  </div>
  <p class="small text-muted">Records come from GBIF and are limited to those with an open licence, a recognised basis of record and verifiable metadata.
  Occurrence records are specimens or observations, which the rubric grades C; the evidence grade of a species reflects the literature behind its uses and pharmacology.</p>
</main>
''', "explore", "Explore occurrence records of Mekong medicinal plants on a clustered map with filters.", "explore.js", need=("map", "table"))


def scatter_svg(d: dict) -> str:
    """Vascular vs medicinal diversity scatter with realm regression lines.

    Raises instead of degrading when the Shrestha input is missing: a build that
    silently renders "unavailable" shipped this page empty before.
    """
    pts = d["macro"]["scatter"]
    slopes = {s["realm"]: s for s in d["macro"]["slopes"]}
    if not pts or not slopes:
        sys.exit("macroecology scatter: Shrestha input missing or empty "
                 "(data/raw/shrestha2025/data.csv) — refusing to render a placeholder")
    W, H, P = 880, 540, 52
    xmax = max(p["vas"] for p in pts) * 1.03
    ymax = max(p["med"] for p in pts) * 1.03
    X = lambda v: P + v / xmax * (W - 2 * P)
    Y = lambda v: H - P - v / ymax * (H - 2 * P)
    out = [f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="Vascular versus medicinal plant diversity by botanical country" style="max-width:100%;height:auto">']
    for gx in (0, 5000, 10000, 15000, 20000, 25000):
        out.append(f'<line x1="{X(gx):.1f}" y1="{Y(0):.1f}" x2="{X(gx):.1f}" y2="{Y(ymax):.1f}" stroke="#e5e8eb"/>')
        out.append(f'<text x="{X(gx):.1f}" y="{H - P + 16}" text-anchor="middle" font-size="11" fill="#66707a">{gx:,}</text>')
    for gy in (0, 2000, 4000, 6000, 8000):
        out.append(f'<line x1="{X(0):.1f}" y1="{Y(gy):.1f}" x2="{X(xmax):.1f}" y2="{Y(gy):.1f}" stroke="#e5e8eb"/>')
        out.append(f'<text x="{P - 8}" y="{Y(gy):.1f}" text-anchor="end" font-size="11" fill="#66707a">{gy:,}</text>')
    for realm, s in slopes.items():
        sub = [p for p in pts if p["realm"] == realm]
        if len(sub) < 2:
            continue
        x0, x1 = min(p["vas"] for p in sub), max(p["vas"] for p in sub)
        y0 = float(s["intercept"]) + float(s["slope"]) * x0
        y1 = float(s["intercept"]) + float(s["slope"]) * x1
        out.append(f'<line x1="{X(x0):.1f}" y1="{Y(y0):.1f}" x2="{X(x1):.1f}" y2="{Y(y1):.1f}" '
                   f'stroke="{REALM_COLORS.get(realm, "#999")}" stroke-width="2" opacity="0.8">'
                   f'<title>{realm}: +{float(s["slope"]) * 1000:.0f} medicinal per 1,000 vascular</title></line>')
    label_pos = {"CHC": (-12, -12), "CHS": (8, 4), "MYA": (-6, 6), "THA": (-10, -12),
                 "VIE": (10, 4), "LAO": (10, 6), "CBD": (-12, 10)}
    for p in pts:
        ismek = p["code"] in MEKONG_L3
        r = 5.5 if ismek else 2.4
        out.append(f'<circle cx="{X(p["vas"]):.1f}" cy="{Y(p["med"]):.1f}" r="{r}" '
                   f'fill="{REALM_COLORS.get(p["realm"], "#999")}" opacity="{0.95 if ismek else 0.4}" '
                   f'stroke="{"#1c2420" if ismek else "none"}">'
                   f'<title>{e(p["name"])}: {p["vas"]:,} vascular, {p["med"]:,} medicinal ({e(p["realm"])})</title></circle>')
    for p in pts:
        if p["code"] in MEKONG_L3:
            dx, dy = label_pos.get(p["code"], (8, -8))
            out.append(f'<text x="{X(p["vas"]) + dx:.1f}" y="{Y(p["med"]) + dy:.1f}" font-size="11.5" font-weight="600" fill="#1c2420">{e(p["name"])}</text>')
    out.append(f'<text x="{W / 2}" y="{H - 10}" text-anchor="middle" font-size="12" fill="#1c2420">Vascular plant species per botanical country (WCVP)</text>')
    out.append(f'<text x="16" y="{H / 2}" transform="rotate(-90 16 {H / 2})" text-anchor="middle" font-size="12" fill="#1c2420">Medicinal plant species per botanical country (MPNS)</text>')
    out.append("</svg>")
    leg = "".join(f'<span class="me-2"><span style="display:inline-block;width:10px;height:10px;background:{c};border-radius:50%"></span> {e(r)}</span>'
                  for r, c in REALM_COLORS.items())
    return "".join(out) + f'<div class="small text-muted mt-1">{leg} · highlighted points = Mekong botanical countries</div>'


def scatter_caption(slopes: list[dict]) -> str:
    """Figure caption: fitted slope and n per realm, matching the realm-slope
    table's precision (slope x1,000)."""
    parts = " · ".join(
        f'{s["realm"]} slope {float(s["slope"]) * 1000:.0f} per 1,000 vascular (n = {n(s["n"])})'
        for s in sorted(slopes, key=lambda x: -float(x["slope"])))
    return ('<p class="small text-muted mb-2"><strong>Figure.</strong> Vascular vs medicinal plant diversity per botanical country, '
            f'reproduced from the Shrestha et al. 2025 global analysis (their Figure 2) with the atlas\'s own refit. '
            f'{parts}. Highlighted and labelled points are the seven Mekong botanical countries.</p>')


def macroecology(d: dict) -> str:
    comp = species_composition(d["species_master"])
    if comp["added"]:
        expansion_status = (f"Status: no taxa added from the regional totals, which name no species. "
                            f"{n(comp['added'])} taxa have since been added from species-level medicinal sources "
                            f"({joined([ADDED_SOURCES[k] for k in sorted(comp['by_source'])])}), each with its source "
                            "citation and GBIF accepted name; their basin presence has not been reviewed.")
    else:
        expansion_status = "Status: awaiting a species-level medicinal list; no taxa added from regional totals."
    m = d["macro"]
    resid = m["residual"]
    val = m["validation"]
    slopes = sorted(m["slopes"], key=lambda s: -float(s["slope"]))
    cold = m["coldspots"]
    n_cold = sum(1 for r in cold if r["classification"] == "coldspot")
    n_prio = sum(1 for r in cold if str(r["priority_for_fieldwork"]).lower() == "true")
    n_hot = sum(1 for r in resid if r["classification"] == "hotspot")
    indo = next((s for s in slopes if s["realm"] == "Indomalaya"), {})
    aus = next((s for s in slopes if s["realm"] == "Australasia"), {})

    resid_rows = "".join(
        f'<tr><td>{e(r["botanical_country"])}</td><td class="text-end">{n(r["vascular_diversity"])}</td>'
        f'<td class="text-end">{n(r["medicinal_diversity"])}</td><td class="text-end">{n(r["predicted_medicinal_diversity"])}</td>'
        f'<td class="text-end">{"+" if float(r["residual"]) > 0 else ""}{r["residual"]}</td>'
        f'<td class="text-end">{r["residual_p_value"]}</td><td>{macro_class_badge(r["classification"])}</td></tr>'
        for r in resid)
    slope_rows = "".join(
        f'<tr><td>{e(s["realm"])}</td><td class="text-end">{n(s["n"])}</td>'
        f'<td class="text-end">{float(s["slope"]) * 1000:.0f}</td>'
        f'<td class="text-end">[{float(s["ci_low"]) * 1000:.0f}, {float(s["ci_high"]) * 1000:.0f}]</td></tr>'
        for s in slopes)
    lev_rows = "".join(
        f'<tr><td>{e(r["botanical_country"])}</td><td class="text-end">{n(r["vascular_diversity"])}</td>'
        f'<td class="text-end">{n(r["medicinal_diversity"])}</td><td class="text-end">{n(r["indomalaya_fitted"])}</td>'
        f'<td class="text-end">{"+" if float(r["indomalaya_residual"]) > 0 else ""}{r["indomalaya_residual"]}</td>'
        f'<td class="text-end">{r["leverage"]}</td></tr>' for r in m["leverage"])
    prio = [r for r in cold if str(r["priority_for_fieldwork"]).lower() == "true"]
    prio_rows = "".join(
        f'<tr><td>{e(r["admin1"])}</td><td>{e(COUNTRY_NAMES.get(r["country"], r["country"]))}</td>'
        f'<td class="text-end">{n(r["vascular_diversity"])}</td><td class="text-end">{n(r["medicinal_diversity"])}</td>'
        f'<td class="text-end">{r["residual"]}</td><td class="text-end">{r["residual_p_value"]}</td>'
        f'<td class="text-end">{r["human_occupancy"]}</td>'
        f'<td><span class="badge text-bg-success">documentation-review candidate</span></td></tr>' for r in prio)
    val_html = ""
    if val:
        val_html = (f'<p class="small">Reproduction check (QA gate 1): our med ~ vas residuals correlate '
                    f'<strong>r = {val.get("corr_med_vas_residuals_vs_published")}</strong> with the residuals column '
                    f'shipped in the authors\u2019 repository (data.csv), showing close numerical agreement; '
                    f'Indomalaya slope {val.get("indomalaya_slope")} is the steepest of the six realms: '
                    f'{str(val.get("indomalaya_is_steepest")).lower()}.</p>')
    if cold:
        cold_note = (f'<p class="small">At admin-1 scale: {n(len(cold))} provinces modelled, '
                     f'{n(sum(1 for r in cold if r["classification"] == "hotspot"))} hotspots, '
                     f'{n(n_cold)} coldspots, of which <strong>{n(n_prio)}</strong> combine a significant negative '
                     f'residual with long human occupancy and are flagged for documentation review.</p>')
    else:
        cold_note = '<p class="small text-muted">The admin-1 coldspot analysis is being harvested (GBIF vascular species counts per province); the table and map layer appear when the harvest lands.</p>'

    return f'''
<section id="macroecology" aria-labelledby="macroecology-heading">
  <h2 id="macroecology-heading" class="h4 mb-1">Macroecology <span class="text-muted fw-normal">— medicinal plant diversity at Mekong scale</span></h2>
  <div id="coverage-scope" class="alert alert-info">
    <h3 class="h6">Two datasets, different coverage</h3>
    <p><strong>Atlas inventory: {n(len(d["species_master"]))} curated taxa.</strong> Selected ethnobotanical and pharmacological sources;
    this is not a census. Inclusion does not establish a verified occurrence inside the watershed for every taxon.</p>
    <p><strong>Macroecology: regional species totals from a separate global study.</strong> The thousands shown below refer to entire
    botanical countries, which extend beyond the Mekong basin. They combine medicinal-use listings with native distributions;
    presence in a region does not establish medicinal use by its local communities.</p>
    <p class="mb-0">Do not add the regional totals: species recur across countries. Dividing the atlas count by those totals would not
    measure completeness. The 333 botanical countries retained in the global model are also unrelated to the atlas's taxon count.
    <a href="#coverage-expansion">Species-list expansion status</a>.</p>
  </div>
  <p class="small text-muted">A global analysis of medicinal plant diversity across 369 botanical countries<sup>1</sup> identified human occupancy time as its
  second-most important predictor. This section reproduces the residual analysis on the published data for the seven botanical countries that contain the
  Mekong basin, and extends it to sub-national (province) scale.</p>

  <div class="row g-3 mb-3">
    <div class="col-6 col-md-3"><div class="stat"><div class="n">{n(len(resid))}</div><div class="l">Mekong botanical countries</div></div></div>
    <div class="col-6 col-md-3"><div class="stat"><div class="n">{n(n_hot)}</div><div class="l">significant hotspots</div></div></div>
    <div class="col-6 col-md-3"><div class="stat"><div class="n">{indo.get("slope") and float(indo["slope"]) * 1000:.0f}</div><div class="l">medicinal per 1,000 vascular (Indomalaya)</div></div></div>
    <div class="col-6 col-md-3"><div class="stat"><div class="n">{aus.get("slope") and float(aus["slope"]) * 1000:.0f}</div><div class="l">medicinal per 1,000 vascular (Australasia, flattest)</div></div></div>
  </div>

  <h2 class="h5 section-title">Mekong residuals (medicinal ~ vascular)</h2>
  {val_html}
  <div class="table-responsive"><table class="table table-striped table-atlas">
    <thead><tr><th>Botanical country</th><th class="text-end">Vascular species</th><th class="text-end">Medicinal species</th>
    <th class="text-end">Predicted medicinal</th><th class="text-end">Residual</th><th class="text-end">p (two-tailed)</th><th>Classification</th></tr></thead>
    <tbody>{resid_rows}</tbody></table></div>

  <h2 class="h5 section-title">Where the Mekong sits on the global line</h2>
  {scatter_caption(slopes)}
  <div class="row g-4">
    <div class="col-lg-8">{scatter_svg(d)}</div>
    <div class="col-lg-4">
      <h3 class="h6">Realm slopes (medicinal ~ vascular)</h3>
      <div class="table-responsive"><table class="table table-sm table-atlas">
        <thead><tr><th>Realm</th><th class="text-end">n</th><th class="text-end">Slope / 1,000 vascular</th><th class="text-end">95% CI</th></tr></thead>
        <tbody>{slope_rows}</tbody></table></div>
      <h3 class="h6 mt-3">Mekong countries vs the Indomalaya line</h3>
      <div class="table-responsive"><table class="table table-sm table-atlas">
        <thead><tr><th>Country</th><th class="text-end">Vascular</th><th class="text-end">Medicinal</th><th class="text-end">Fitted</th><th class="text-end">Residual</th><th class="text-end">Leverage</th></tr></thead>
        <tbody>{lev_rows}</tbody></table></div>
    </div>
  </div>

  <details class="my-3"><summary>Interpretation of the global framework</summary>
  <h2 class="h5 section-title">Reading the Mekong through the global framework</h2>
  <div class="card"><div class="card-body small">
    <p>Six of the seven botanical countries have positive residuals classified as significant by the reproduced global model.
    These are whole-region patterns, not a count of medicinal plants within the watershed. The global association with human occupancy
    provides context; this regional reproduction does not establish a causal mechanism or local medicinal use.</p>
    <p>Cambodia has a positive but non-significant residual. That result alone cannot establish that it is the basin's leading
    documentation gap. Comparisons of documentation need comparable searches and sampling effort across regions.</p>
  </div></div>

  </details>
  <h2 class="h5 section-title mt-4">Internal coldspots <span class="text-muted fw-normal">— the sub-national extension</span></h2>
  <div class="alert alert-warning small"><strong>Exploratory documentation patterns.</strong> This province-level extension uses the
  limited atlas inventory, not the global medicinal-species list. Low counts can reflect source selection, collecting effort,
  missing records or taxonomic gaps. Coldspots are candidates for documentation review, not evidence of biological scarcity or
  validated fieldwork priorities. The global model's reproduction does not validate this separate extension.</div>
  {cold_note}
  {f'<div class="table-responsive mb-3"><table class="table table-striped table-atlas"><thead><tr><th>Province</th><th>Country</th><th class="text-end">Vascular species</th><th class="text-end">Documented medicinal taxa</th><th class="text-end">Residual</th><th class="text-end">p</th><th class="text-end">Occupancy (kyr)</th><th></th></tr></thead><tbody>{prio_rows}</tbody></table></div>' if prio_rows else ""}
  <div class="map-shell map-macro">
    <div class="map" id="macroMap" role="application" aria-label="Macroecology layers: internal coldspots, global residuals, human occupancy, language diversity"></div>
    <div class="map-tools">{north_arrow()}</div>
    <div class="map-status" id="mapStatus">Loading layers\u2026</div>
    <div class="map-legend legend-macro">
      <div><strong>Internal coldspots (admin-1)</strong> <span class="sw" style="background:#c0392b"></span>hotspot <span class="sw" style="background:#2471a3"></span>coldspot <span class="sw" style="background:#d5dbdb"></span>not significant</div>
      <div><strong>Global residual (Shrestha 2025)</strong> <span class="sw" style="background:#c0392b"></span>hotspot <span class="sw" style="background:#f5b041"></span>not significant</div>
      <div><strong>Human occupancy</strong> darker = longer occupation</div>
      <div><strong>Language diversity</strong> darker = more languages</div>
    </div>
  </div>
  <p class="small text-muted mt-2">Layers toggle in the map control. Occupancy values are Shrestha et al.\u2019s published country-level column (reused, not re-derived);
  language richness is aggregated from Glottolog language points to admin-1 polygons and shown as context only.</p>

  <section id="coverage-expansion" class="my-4" aria-labelledby="coverage-expansion-heading">
    <h3 id="coverage-expansion-heading" class="h5">Expanding species coverage</h3>
    <p>The source audit on 26 November 2026 found regional totals in the
    <a href="https://github.com/nawalshrestha/med_plants">study repository</a> and a native vascular-plant distribution file in
    <a href="https://zenodo.org/records/14765689">Zenodo</a>. Neither inspected deposit supplies the medicinal-species membership list needed for an atlas expansion.</p>
    <p>The study used MPNS v12. <a href="https://www.kew.org/science/our-science/science-services/medicinal-plant-names-services">Kew offers tailored MPNS data subsets</a>;
    its current portal describes v15. A new version must be labelled separately from the study reproduction.</p>
    <p><strong>{expansion_status}</strong>
    Candidates will need accepted-name reconciliation, a medicinal-source citation, and basin-presence review before inclusion.
    A regional native-range record alone is insufficient to confirm watershed presence.</p>
    <a href="{REPO}/blob/main/docs/coverage_expansion.md">Source audit and inclusion workflow</a>
  </section>
  <details class="my-3"><summary>Macroecology methods and references</summary>
  <h2 class="h5 section-title">Methods and reproducibility</h2>
  <ul class="small">
    <li><strong>Data</strong>: Shrestha et al. 2025 repository (<code>nawalshrestha/med_plants</code>, data.csv, reused under the paper\u2019s DOI and commit hash recorded in the source register);
    WCVP (sftp.kew.org, retrieved 2026-11-25); WGSRPD level-3 boundaries (tdwg/wgsrpd); Glottolog (Zenodo record 24104033); Natural Earth 10m admin-1; GBIF occurrence API
    (vascular species counts per province, taxonKey=6).</li>
    <li><strong>Botanical countries</strong>: the residual analysis uses the seven WGSRPD level-3 units that intersect the basin
    (Cambodia, Laos, Myanmar, Thailand, Vietnam, China South-Central, China Southeast); the homepage\u2019s \u201c6 basin countries\u201d refers to
    national boundaries, which are a different spatial unit.</li>
    <li><strong>Model</strong>: ordinary least squares, med_rich ~ vas_rich, over all botanical countries except Antarctica and Oceania (the authors\u2019 exclusion).
    Significance: |residual| &gt; 1.96 SD (the authors\u2019 threshold in residual_histogram.R); the table reports the two-tailed normal-approximation p.</li>
    <li><strong>Extension</strong>: the same model refit at admin-1 scale inside the basin using GBIF vascular species counts per province and the atlas\u2019s documented
    medicinal taxa per province. Differences from the global model are documented in the manuscript.</li>
    <li><strong>Scripts</strong>: <code>scripts/macroecology.py</code>, <code>scripts/macroecology_layers.py</code>, <code>scripts/wcvp_match.py</code>,
    <code>scripts/harvest_admin1_vascular.py</code>, <code>scripts/internal_coldspots.py</code>. Inputs cached under <code>data/raw/shrestha2025/</code>.</li>
    <li><strong>MPNS v12</strong>: mpns.science.kew.org was unavailable (Cloudflare 5xx) on 2026-11-25; MPNS membership badges show as unavailable and the country-level
    medicinal values come from the published dataset, which is MPNS-derived.</li>
  </ul>
  <h2 class="h5 section-title">References</h2>
  <ol class="small">
    <li>Shrestha et al., The human fingerprint of medicinal plant species diversity, Current Biology (2025),
    <a href="https://doi.org/{SHRESTHA_DOI}" target="_blank" rel="noopener">doi:{SHRESTHA_DOI}</a>.</li>
  </ol>
  </details>
</section>
<script>
document.addEventListener('DOMContentLoaded', () => {{
  const CARTO_KEY = 'cb1_5f90_1_2200dcf519089dbbd5552a5c';
  const map = L.map('macroMap', {{ attributionControl: false, minZoom: 4, maxZoom: 12 }})
    .setView([18.5, 102.5], 5);
  L.control.attribution({{ position: 'bottomright', prefix: false }})
    .addAttribution('&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a> contributors &copy; <a href="https://carto.com/attributions" target="_blank" rel="noopener">CARTO</a> · macroecology layers: Shrestha et al. 2025 data (CC-BY-4.0), Glottolog, Natural Earth (public domain)')
    .addTo(map);
  L.tileLayer(`https://basemaps.cartocdn.com/rastertiles/light_all/{{z}}/{{x}}/{{y}}.png?key=${{CARTO_KEY}}`, {{
    maxZoom: 19, attribution: ''
  }}).addTo(map);

  const status = document.getElementById('mapStatus');
  const fail = (msg) => {{ status.textContent = msg; }};
  const geo = (path, style, popup) => fetch(path)
    .then(r => {{ if (!r.ok) throw new Error(r.status); return r.json(); }})
    .then(d => L.geoJSON(d, {{ style, onEachFeature: (f, l) => popup && l.bindPopup(popup(f)) }}))
    .catch(e => fail(`Could not load ${{path}} (${{e.message}})`));

  const over = {{}};
  Promise.all([
    geo('data/geo/internal_coldspots_mekong.geojson',
        f => ({{ fillColor: f.properties.classification === 'hotspot' ? '#c0392b' : f.properties.classification === 'coldspot' ? '#2471a3' : '#d5dbdb',
                 weight: 0.6, color: '#fff', fillOpacity: 0.65 }}),
        f => `<strong>${{f.properties.admin1}}</strong> (${{f.properties.country}})<br>vascular species: ${{f.properties.vascular_diversity}}<br>documented medicinal taxa: ${{f.properties.medicinal_diversity}}<br>residual: ${{f.properties.residual}} (p = ${{f.properties.residual_p_value}})<br>occupancy: ${{f.properties.human_occupancy}} kyr · ${{f.properties.human_occupancy_class}}${{f.properties.priority_for_fieldwork ? '<br><strong>fieldwork priority</strong>' : ''}}`)
      .then(l => {{ if (l) over['Internal coldspots (admin-1)'] = l; }}),
    geo('data/geo/global_residual_mekong.geojson',
        f => ({{ fillColor: f.properties.classification === 'hotspot' ? '#c0392b' : f.properties.classification === 'not_significant' ? '#f5b041' : '#b2babb',
                 weight: 1, color: '#fff', fillOpacity: 0.55 }}),
        f => `<strong>${{f.properties.name}}</strong><br>residual: ${{f.properties.residual}} (p = ${{f.properties.residual_p_value}})<br>${{f.properties.vascular_diversity}} vascular · ${{f.properties.medicinal_diversity}} medicinal<br><span class="small">Shrestha et al. 2025 classification</span>`)
      .then(l => {{ if (l) over['Global residual (Shrestha 2025)'] = l; }}),
    geo('data/geo/human_occupancy_mekong.geojson',
        f => {{ const h = f.properties.human_occupancy_kyr; const t = h == null ? 0.12 : 0.15 + 0.6 * Math.min(1, (h - 40) / 30);
               return {{ fillColor: '#5d4037', weight: 1, color: '#fff', fillOpacity: t }}; }},
        f => `<strong>${{f.properties.name}}</strong><br>human occupancy: ${{f.properties.human_occupancy_kyr}} kyr (Shrestha et al. 2025, reused as published)`)
      .then(l => {{ if (l) over['Human occupancy'] = l; }}),
    geo('data/geo/language_diversity_mekong.geojson',
        f => {{ const n = f.properties.n_languages; const t = 0.12 + 0.55 * Math.min(1, n / 40);
               return {{ fillColor: '#1f5f8b', weight: 0.5, color: '#fff', fillOpacity: t }}; }},
        f => `<strong>${{f.properties.name}}</strong> (${{f.properties.country}})<br>languages: ${{f.properties.n_languages}} (Glottolog, context only)`)
      .then(l => {{ if (l) over['Language diversity (context)'] = l; }}),
    fetch('data/geo/mekong_basin_display.geojson').then(r => r.json())
      .then(d => L.geoJSON(d, {{ style: {{ color: '#166a4f', weight: 1.5, dashArray: '4 4', fill: false }} }}).addTo(map))
      .catch(() => {{}})
  ]).then(() => {{
    L.control.layers(null, over, {{ position: 'topright', collapsed: false }}).addTo(map);
    if (over['Internal coldspots (admin-1)']) over['Internal coldspots (admin-1)'].addTo(map);
    if (over['Global residual (Shrestha 2025)']) over['Global residual (Shrestha 2025)'].addTo(map);
    status.textContent = '';
  }});
}});
</script>
'''


DETAIL_NOTE = ('<p class="small text-muted mb-0">Headline summary only. Record-level detail (uses, assays, potencies and '
               'sources) is held in the restricted Mekong Evidence Pipeline and is available from the authors on request.</p>')


def _grade_mix(rows: list[dict]) -> str:
    counts = Counter(r["evidence_grade"] for r in rows if r.get("evidence_grade"))
    return " ".join(f'{badge_grade(g)} {n(counts[g])}' for g in sorted(counts))


def use_table(uses: list[dict]) -> str:
    """Headline only: use categories and grades, no individual records."""
    if not uses:
        return '<p class="text-muted">No ethnobotanical use records in the atlas for this taxon.</p>'
    cats = Counter(u["ailment_category"] for u in uses if u["ailment_category"])
    chips = " ".join(f'<span class="badge text-bg-light">{e(c)} ({n(k)})</span>' for c, k in cats.most_common())
    return (f'<p class="mb-1">Use categories: {chips}</p><p class="small mb-1">Evidence grades: {_grade_mix(uses)}</p>' + DETAIL_NOTE)


def pharm_table(pharm: list[dict]) -> str:
    """Headline only: record types and grades, no activities, constituents or potencies."""
    if not pharm:
        return '<p class="text-muted">No pharmacology records in the atlas for this taxon.</p>'
    ext = sum(p["record_type"] == "extract_assay" for p in pharm)
    return (f'<p class="mb-1">{n(ext)} extract assay{"s" if ext != 1 else ""} · {n(len(pharm) - ext)} isolated-compound '
            f'record{"s" if len(pharm) - ext != 1 else ""}</p><p class="small mb-1">Evidence grades: {_grade_mix(pharm)}</p>' + DETAIL_NOTE)


def bioeconomy_section(d: dict, sid: str) -> str:
    prof = d["bioeconomy_by"].get(sid)
    available = prof and str(prof.get("bioeconomy_profile_available", "False")) == "True"
    if not available:
        return ('<details class="mt-3"><summary class="h5 section-title" style="display:list-item">Bioeconomy</summary>'
                '<p class="small text-muted mb-0">No bioeconomy profile available for this taxon. The bioeconomy screening layer '
                'catalogues value-chain, trade, certification and livelihood evidence only where a citable study covers the taxon; '
                'in this release no atlas taxon is covered by the two value-chain studies retrieved, so no profile exists yet. '
                'See the <a href="data.html">Data catalog</a> and Methods.</p></details>')

    tier = prof.get("bioeconomy_priority_tier") or "unknown"
    return ('<details class="mt-3"><summary class="h5 section-title" style="display:list-item">Bioeconomy</summary>'
            f'<p class="mb-1">Bioeconomy priority tier: <strong>{e(tier)}</strong> <span class="text-muted small">(derived; see Methods)</span></p>'
            '<p class="small text-muted mb-0">Value-chain, trade, certification and livelihood codings with their sources are held in the '
            'restricted Mekong Evidence Pipeline and are available from the authors on request.</p></details>')


def species_page(d: dict, r: dict) -> str:
    sid = r["species_id"]
    uses, pharm, cons = d["uses_by"].get(sid, []), d["pharm_by"].get(sid, []), d["cons_by"].get(sid)
    name = r["accepted_name"]
    query = name.replace(" ", "+")
    synonyms = json.loads(r["synonyms"] or "[]")
    wb_countries = ", ".join(COUNTRY_NAMES.get(c, c) for c in r["countries_present"].split(",") if c) or "–"
    occ_countries = ", ".join(COUNTRY_NAMES.get(c, c) for c in r["occurrence_countries"].split(",") if c) or "none recorded"

    photo_html = ""
    photo = d["photos"].get(sid)
    if photo:
        photo_html = (f'<div class="species-photo"><img src="{e(photo["url"].replace("/medium.", "/large."))}" alt="{e(name)}" loading="lazy">'
                      f'<div class="cap">Photo: <a href="https://www.inaturalist.org/taxa/{e(photo.get("inat_id"))}" target="_blank" rel="noopener">'
                      f'{e(photo.get("attribution") or "iNaturalist")}</a> · {e((photo.get("license") or "").upper())} · iNaturalist</div></div>')
    flags = [badge_grade(r["evidence_grade"]), badge_iucn(r["iucn_category_code"])]
    if r["cites_appendix"] != "unknown":
        flags.append(f'<span class="badge text-bg-secondary">CITES {e(r["cites_appendix"])}</span>')
    if r["sensitive_species"] == "yes":
        flags.append('<span class="badge badge-sens" title="Coordinates of this species are generalised in the atlas">Sensitive species</span>')
    if r["taxon_rank"] == "genus":
        flags.append('<span class="badge text-bg-dark">genus-level record</span>')
    cov = d["macro"]["coverage"].get(sid)
    if cov:
        if cov["match_type"] == "exact":
            flags.append(f'<span class="badge text-bg-success" title="Accepted name in WCVP ({cov["wcvp_name_id"]})">WCVP accepted</span>')
        elif cov["match_type"] == "synonym":
            flags.append(f'<span class="badge text-bg-info" title="In WCVP as a synonym of {e(cov["wcvp_accepted_name"])}">WCVP synonym</span>')
        elif cov["match_type"] == "spelling_variant":
            flags.append(f'<span class="badge text-bg-warning" title="Closest WCVP name: {e(cov["wcvp_accepted_name"])} - verify spelling">WCVP spelling check</span>')
        else:
            flags.append('<span class="badge text-bg-secondary" title="No WCVP name match recorded">WCVP unmatched</span>')
        flags.append('<span class="badge text-bg-secondary" title="MPNS v12 unavailable on 2026-11-25; membership not assessed">MPNS unavailable</span>')
    extra = ""
    if r["sensitive_species"] == "yes":
        extra += f'<dt>Sensitive species</dt><dd>Coordinates of its records are generalised: {e(r["sensitivity_reason"])}</dd>'
    if r["same_gbif_taxon_as"]:
        other = r["same_gbif_taxon_as"]
        extra += (f'<dt>Same species as</dt><dd>This name and <a href="species/{slug_of(other)}.html"><i>{e(other[3:].replace("_", " "))}</i></a> '
                  'are one accepted species; its occurrence records are listed there.</dd>')
    if synonyms:
        extra += "<dt>Synonyms</dt><dd>" + e("; ".join(synonyms[:12]) + (" …" if len(synonyms) > 12 else "")) + "</dd>"
    resid_map = d["macro"]["residual_by_code"]
    units, parts = [], []
    for iso in [c for c in r["countries_present"].split(",") if c]:
        for u in ISO2L3.get(iso, ()):
            if u not in units and u in resid_map:
                units.append(u)
    for u in units:
        rec = resid_map[u]
        if rec["classification"] == "hotspot":
            parts.append(f'{L3_LABEL[u]} is a medicinal-diversity <strong>hotspot</strong> '
                         f'(residual +{rec["residual"]}, p = {rec["residual_p_value"]})')
        elif rec["classification"] == "coldspot":
            parts.append(f'{L3_LABEL[u]} is a medicinal-diversity <strong>coldspot</strong> '
                         f'(residual {rec["residual"]}, p = {rec["residual_p_value"]})')
        else:
            parts.append(f'{L3_LABEL[u]} is not significantly above expectation '
                         f'(residual +{rec["residual"]}, p = {rec["residual_p_value"]})')
    if parts:
        extra += ('<dt>Macroecological context</dt><dd class="small">Among this taxon\'s countries, '
                  + "; ".join(parts)
                  + f'<sup>1</sup><br><span class="text-muted">¹ {SHRESTHA_REF}</span></dd>')
    cons_html = ""
    if cons:
        cons_html = f'''
<h2 class="h5 section-title">Conservation and trade</h2>
<dl class="row">
  <dt class="col-sm-3">IUCN category</dt><dd class="col-sm-9">{badge_iucn(r["iucn_category_code"])} <span class="text-muted">({e(cons["assessment_basis"])})</span></dd>
  <dt class="col-sm-3">Threat status</dt><dd class="col-sm-9">{e(cons["iucn_status"])}</dd>
  <dt class="col-sm-3">CITES</dt><dd class="col-sm-9">{e(cons["cites_status_verbatim"] or "not recorded")}</dd>
  <dt class="col-sm-3">Trade</dt><dd class="col-sm-9">{e(cons["trade_notes"])}</dd>
</dl>'''
    outside = int(r["n_occurrence_outside_basin"] or 0)
    gbif_link = ""
    if r["gbif_taxon_key"]:
        gbif_link = '<a href="https://www.gbif.org/species/' + e(r["gbif_taxon_key"]) + '" target="_blank" rel="noopener">GBIF</a> · '
    sust_html = sustain_section(d, sid)
    bio_html = bioeconomy_section(d, sid) + phytomedicine_page.species_section(d, sid)
    return page(f"{name} — Global Medicinal Plant Atlas", f'''
<main class="container-fluid px-3 px-lg-4 py-3">
  <nav aria-label="breadcrumb"><ol class="breadcrumb small"><li class="breadcrumb-item"><a href="index.html">Atlas</a></li>
  <li class="breadcrumb-item"><a href="species/index.html">Species</a></li><li class="breadcrumb-item active" aria-current="page">{e(name)}</li></ol></nav>
  <h1 class="h3"><span class="taxon">{e(name)}</span> <span class="text-muted fw-normal small">{e(r["scientific_name_authorship"])}</span></h1>
  <div class="mb-3">{" ".join(flags)}</div>
  <div class="row g-4">
    <div class="col-lg-5">
      {photo_html}
      <dl class="glance">
        <dt>Family</dt><dd>{e(r["family"] or "–")} <span class="text-muted">(genus <i>{e(r["genus"])}</i>)</span></dd>
        <dt>Occurrence records</dt><dd><strong>{n(r["n_occurrence_in_basin"])}</strong> inside the Mekong basin · <strong>{n(r["n_occurrence_records"])}</strong> in the six basin countries</dd>
        <dt>Countries with records</dt><dd>{occ_countries}</dd>
        <dt>Countries in the ethnobotanical inventory</dt><dd>{wb_countries}</dd>
        <dt>Life form</dt><dd>{e(r["life_form"])}</dd>
        <dt>Parts used</dt><dd>{e(r["parts_used"] or "–")}</dd>
        <dt>Evidence grade</dt><dd>{badge_grade(r["evidence_grade"])} <span class="text-muted small">source category supported by at least two distinct verified DOI sources; D means insufficient verification</span></dd>
        <dt>IUCN category</dt><dd>{badge_iucn(r["iucn_category_code"])} <span class="text-muted small">({e(r["assessment_basis"])})</span></dd>
        <dt>CITES appendix</dt><dd>{e(r["cites_appendix"])}</dd>
        {extra}
        <dt>External databases</dt><dd>
          {gbif_link}
          <a href="https://powo.science.kew.org/results?q={e(query)}" target="_blank" rel="noopener">Plants of the World Online</a> ·
          <a href="https://www.worldfloraonline.org/search?query={e(query)}" target="_blank" rel="noopener">World Flora Online</a></dd>
      </dl>
    </div>
    <div class="col-lg-7">
      <h2 class="h5">Distribution</h2>
      <p class="small text-muted">Filled markers are specimen-based records, hollow markers are observations. The dashed outline is the Mekong basin boundary.</p>
      <div class="map-shell map-species"><div class="map" id="map" data-file="geo/species/{e(slug_of(sid))}" data-name="{e(name)}" data-family="{e(r["family"])}" role="application" aria-label="Distribution of {e(name)}"></div>
        <div class="map-tools">{north_arrow()}</div>
        <div id="mapEmpty" class="map-status">Loading records…</div>
      </div>
      <p class="small mt-2 mb-0"><a href="explore.html?taxon={e(query)}">Open in the explore map</a>{
        f" · {n(outside)} further records from the same countries lie outside the basin" if outside else ""}</p>
    </div>
  </div>
  <h2 class="h5 section-title">Ethnobotany ({len(uses)} use record{"s" if len(uses) != 1 else ""})</h2>
  {use_table(uses)}
  {f'<h2 class="h5 section-title">Pharmacology ({len(pharm)} record{"s" if len(pharm) != 1 else ""})</h2>' + pharm_table(pharm) if pharm else ""}
  {cons_html}
  {sust_html}
  {bio_html}
  <h2 class="h5 section-title">How to cite this page</h2>
  <div class="citation-box">Global Medicinal Plant Atlas (version {e(VERSION["version"])}). <i>{e(name)}</i>. Occurrence data: GBIF (harvested {e(DATA_CUTOFF)}),
  generalised for sensitive species. Basin boundary: Tiwari et al., Zenodo, doi:10.5281/zenodo.7622998.
  Dataset DOI: <a href="https://doi.org/{e(VERSION["dataset_doi"])}" target="_blank" rel="noopener">https://doi.org/{e(VERSION["dataset_doi"])}</a>.</div>
</main>
''', "species", f"{name} in the Global Medicinal Plant Atlas", "species.js", base="../")


def species_index(d: dict) -> str:
    by_genus = defaultdict(list)
    for r in d["species_master"]:
        by_genus[r["genus"]].append(r)
    parts = []
    for genus in sorted(by_genus, key=str.lower):
        items = ""
        for r in by_genus[genus]:
            ev_link = (f' · <a class="small" href="phytomedicine.html#literature">literature</a>'
                       if r["species_id"] in d["ev"]["summary"] else "")
            items += (f'<li class="mb-1"><a class="taxon" href="species/{slug_of(r["species_id"])}.html">{e(r["accepted_name"])}</a> '
                      f'{badge_grade(r["evidence_grade"])} {badge_iucn(r["iucn_category_code"])} '
                      f'<span class="text-muted">{n(r["n_occurrence_in_basin"])} in basin</span>{ev_link}</li>')
        parts.append(f'<div class="col-md-6 col-xl-4 mb-3"><h3 class="h6"><i>{e(genus)}</i> '
                     f'<span class="text-muted fw-normal">({len(by_genus[genus])})</span></h3><ul class="list-unstyled small">{items}</ul></div>')
    return page("All taxa — Global Medicinal Plant Atlas", f'''
<main class="container-fluid px-3 px-lg-4 py-3">
  <h1 class="h4">All taxa ({len(d["species_master"])})</h1>
  <p class="text-muted small">Alphabetical by genus. After each name: the taxon's best evidence grade, its IUCN category, and the number of its records inside the basin.</p>
  <div class="row">{''.join(parts)}</div>
</main>''', "species", "All taxa in the Global Medicinal Plant Atlas", "none.js", need=(), base="../")


def methods(d: dict) -> str:
    ev, occ, geo, layers = d["evidence"], d["occ"], d["geo"], d["layers"]
    st = occ["stats"]
    pending = ("access pending", "not consulted", "not yet")

    def status(note: str) -> str:
        low = note.lower()
        return "not yet accessed" if any(p in low for p in pending) else "used"

    refs = "".join(
        f'<tr><td><code>{e(r["source_id"])}</code></td><td>{e(r["full_citation"])}</td><td>{e(r["license"])}</td>'
        f'<td>{status(r["notes"])}</td></tr>' for r in sorted(d["references"], key=lambda r: r["source_id"]))
    # Per-taxon source counts from the provenance export, for the transparency
    # paragraph and the median-source column of the rubric table.
    prov_path = L.PROCESSED / "evidence_grade_provenance.csv"
    prov = {r["species_id"]: r for r in L.read_csv(prov_path)} if prov_path.exists() else {}
    def grade_sources(g: str) -> list[int]:
        return [int(p["n_sources"]) for p in prov.values() if p["grade"] == g]
    def median(vals: list[int]) -> float:
        if not vals:
            return 0.0
        s = sorted(vals); mid = len(s) // 2
        return s[mid] if len(s) % 2 else (s[mid - 1] + s[mid]) / 2
    prov_html = '<p class="small">Source verification, study design and claim-level support are separate. Bibliographic resolution does not verify efficacy or species-specific claims. The full distribution below counts distinct resolved DOI sources per taxon; unverified books remain a coverage gap.</p>'
    for grade in "ABCD":
        members = [p for p in prov.values() if p["grade"] == grade]
        singles = sum(int(p.get("n_verified_sources", 0)) == 1 for p in members)
        prov_html += f'<p class="small">Grade {grade}: {singles}/{len(members)} taxa have exactly one verified source ({100*singles/len(members) if members else 0:.1f}%).</p>'
    # Per-taxon source lists are record-level detail and stay in the evidence pipeline.
    rubric = "".join(
        f'<tr><td>{badge_grade(g)}</td><td>{e(GRADE_TEXT[g])}</td><td class="text-end">{n(ev.get("species_by_grade", {}).get(g, 0))}</td>'
        f'<td class="text-end">{n(ev.get("rows_by_grade", {}).get("uses.csv", {}).get(g, 0))}</td>'
        f'<td class="text-end">{n(ev.get("rows_by_grade", {}).get("pharmacology.csv", {}).get(g, 0))}</td>'
        f'<td class="text-end">{median(grade_sources(g)):g}</td></tr>' for g in ("A", "B", "C", "D"))
    names = {s["species_id"]: s["accepted_name"] for s in d["species_master"]}
    sensitive = "".join(f'<tr><td><i>{e(names.get(sid, sid))}</i></td><td>{e(occ["sensitive_species"][sid])}</td></tr>'
                        for sid in occ["sensitive_species_with_published_records"])
    countries = "".join(
        f'<tr><td>{e(COUNTRY_NAMES[c])}</td><td class="text-end">{n(occ["published_by_country"][c]["in_basin"])}</td>'
        f'<td class="text-end">{n(occ["published_by_country"][c]["outside_basin"])}</td></tr>' for c in L.BASIN_COUNTRIES)
    versions = "".join(f"<tr><td>{e(k)}</td><td>{e(v)}</td></tr>" for k, v in software_versions(layers).items())
    basis = occ["basis_of_published"]
    river = layers.get("mekong_river_wwf_arcgis (runtime only, not published)", {})
    ne_river = layers.get("mekong_river_naturalearth.geojson", {})
    return page("Methods — Global Medicinal Plant Atlas", f'''
<main class="container-fluid px-3 px-lg-4 py-3">
  <h1 class="h4">Methods</h1><p class="small">Passing QA means the build is traceable, schema-compliant, and behaves as expected. It does not mean individual scientific claims have been verified.</p>
  <p class="lead small text-muted">How the atlas is built, graded and checked. Every step is a script in <code>scripts/</code>; running <code>build.sh</code> regenerates the whole site from the raw inputs.</p>

  <h2 class="h5 section-title">Data sources</h2>
  <div class="table-responsive"><table class="table table-sm table-atlas"><thead><tr><th>Source</th><th>Citation</th><th>Licence</th><th>Status</th></tr></thead><tbody>{refs}</tbody></table></div>

  <p><a href="{REPO}/blob/main/docs/evidence_revision_report.md">Evidence revision report and outstanding audit gates</a></p>
  <p class="small">Potency values from different assays, endpoints, extracts and units cannot establish a cross-study ranking. No matched-endpoint potency ranking has been established.</p>
  <h2 class="h5 section-title">Evidence grading rubric</h2>
  <p class="small">Provisional provenance grades: row grades describe citation metadata, while species grades require at least two distinct resolved DOI sources of the same category. Author–year matches and unconfirmed journal citations cannot confer A. Bibliographic verification, study design and claim support are separate; claims have not been individually verified.</p>
  <div class="table-responsive"><table class="table table-sm table-atlas"><thead><tr><th>Grade</th><th>Definition</th><th class="text-end">Taxa</th><th class="text-end">Use records</th><th class="text-end">Pharmacology records</th><th class="text-end">Median citation keys / taxon</th></tr></thead><tbody>{rubric}</tbody></table></div>
  {prov_html}
  <p class="small">{len(ev.get("citation_issues", []))} citations were found to carry an error (a wrong DOI or PMID, or a misspelled journal or author) while grading; each is listed in the repository's QA report.</p>

  <h2 class="h5 section-title">Occurrence records</h2>
  <p class="small">Records were harvested from the GBIF occurrence search API on {e(DATA_CUTOFF)} for each species-level atlas taxon in the six basin countries (georeferenced, without geospatial issues):
  {n(st.get("harvested", 0))} records from {n(occ.get("gbif_datasets", 0))} GBIF datasets. A record is published only if it has an open licence, a recognised basis of record and verifiable metadata
  ({n(occ["published"])} published; {n(occ["excluded_grade_d"])} excluded). Of the published records, {n(basis.get("PRESERVED_SPECIMEN", 0) + basis.get("MATERIAL_SAMPLE", 0) + basis.get("LIVING_SPECIMEN", 0))} are specimen-based
  and {n(basis.get("HUMAN_OBSERVATION", 0))} are observations. Each record was tested against the Mekong basin boundary:</p>
  <div class="table-responsive"><table class="table table-sm table-atlas"><thead><tr><th>Country</th><th class="text-end">Published records inside the basin</th><th class="text-end">Published records outside the basin</th></tr></thead><tbody>{countries}</tbody></table></div>
  <p class="small">Country-level counts therefore overstate basin presence: {n(st.get("published_in_basin", 0))} published records fall inside the basin and {n(st.get("published_outside_basin", 0))} outside it.
  The map shows the in-basin records in full; records outside the basin appear only when switched on, generalised to one point per species per half-degree cell.</p>

  <h2 class="h5 section-title">Coordinate generalisation policy</h2>
  <p class="small">Exact localities of threatened medicinal plants can lead collectors to wild populations, so the atlas generalises the coordinates of <strong>sensitive species</strong>:
  those with an IUCN category of Critically Endangered, Endangered or Vulnerable (as recorded in the project workbook or attached by GBIF) or listed in CITES Appendix I or II.</p>
  <ul class="small">
    <li><strong>Critically Endangered</strong> — coordinates rounded to 0.1 decimal degrees (about 11 km).</li>
    <li><strong>Endangered, Vulnerable, or CITES Appendix I or II</strong> — coordinates rounded to 0.01 decimal degrees (about 1.1 km).</li>
    <li>For every generalised record the locality text is removed and the coordinate uncertainty is raised to at least the rounding cell; the record states this in
      <code>dataGeneralizations</code> and <code>informationWithheld</code>.</li>
    <li>All other records keep the precision supplied by GBIF, capped at five decimals.</li>
  </ul>
  <p class="small">{n(st.get("generalised", 0))} of {n(st.get("harvested", 0))} harvested records were generalised. Species with published records affected:</p>
  <div class="table-responsive"><table class="table table-sm table-atlas"><thead><tr><th>Species</th><th>Reason</th></tr></thead><tbody>{sensitive}</tbody></table></div>

  <h2 class="h5 section-title">Geospatial layers</h2>
  <ul class="small">
    <li><strong>Mekong basin boundary</strong> — 96 catchment polygons dissolved into one boundary, EPSG:4326, from the Zenodo deposit of Tiwari et al. (doi:10.5281/zenodo.7622998, CC-BY 4.0),
      derived from an SRTM basin mask by Dang et al. 2022 (<i>Sci Total Environ</i> 831:154833). The boundary is also the test surface that classifies every record as inside or outside the basin.</li>
    <li><strong>Mekong River centreline</strong> — rendered from the WWF-Laos feature service on ArcGIS Online, which states no licence, so it is loaded from the publisher at run time and not redistributed
      ({e(river.get("vertices", "–"))} vertices when last checked). The committed fallback is the Natural Earth 1:10m centreline (public domain, {e(ne_river.get("vertices", "–"))} vertices).</li>
    <li><strong>Country outlines</strong> — Natural Earth 1:110m (public domain), unfilled: the atlas reports basin presence and does not shade countries.</li>
    <li><strong>Basemap</strong> — CartoDB Positron raster tiles (© CARTO; © OpenStreetMap contributors).</li>
  </ul>

  <h2 class="h5 section-title">Software</h2>
  <div class="table-responsive"><table class="table table-sm table-atlas"><thead><tr><th>Component</th><th>Version</th></tr></thead><tbody>{versions}</tbody></table></div>

  <h2 class="h5 section-title">Macroecology <span class="text-muted fw-normal">(global residual framework)</span></h2>
  <p class="small">The atlas reproduces the residual analysis of a global study of 369 botanical countries<sup>1</sup> on the published
  data for the seven botanical countries that contain the Mekong basin, and extends it to admin-1 (province) scale as an internal
  under-documentation screen. Model: ordinary least squares, medicinal richness ~ vascular richness, over all botanical countries except
  Antarctica and Oceania (the authors' exclusion); significance at |residual| &gt; 1.96 SD per their residual_histogram.R. Reproduction is
  validated against the residuals column shipped in their repository (r = {e(d["macro"]["validation"].get("corr_med_vas_residuals_vs_published", "n/a"))}).
  The sub-national extension fits the same model on GBIF vascular species counts per province against the number of atlas medicinal taxa
  with occurrence records in that province; provinces with significantly negative residuals in areas of long human occupancy (reused from
  the authors' country-level column) are flagged as fieldwork priorities — the documented difference from the global model is stated on the
  macroecology page and in the manuscript. Human occupancy is reused at its published resolution, never re-derived; language diversity
  (Glottolog points aggregated to admin-1) is mapped as context only, since the global model found only indirect climate-mediated effects.</p>
  <p class="small text-muted">¹ {SHRESTHA_REF}</p>

  <h2 class="h5 section-title">Evidence pipeline <span class="text-muted fw-normal">(pilot)</span></h2>
  <p class="small">A parallel evidence layer maps publications, compounds and — from its Milestone 2 — compound–target–pathway networks for atlas taxa.
  Pilot scope: the {n(len(d["ev"]["order"]))} taxa with the most pharmacology records. Publications come from Europe PMC (primary) and OpenAlex
  (secondary), searched by accepted name and synonyms with a fixed query template; every query is recorded in the PRISMA search log
  (<code>data/evidence/search_log.csv</code>). Evidence tiers are assigned by an automated keyword rubric (<code>auto-rubric-v3-audit (provisional)</code>) on title
  and abstract; rows the rubric cannot place are flagged <code>needs_review</code> for a human queue — machine classification is never presented as
  evidence strength. Compounds are seeded from the pharmacology table and resolved against PubChem (CID, InChIKey, SMILES); unresolved names are
  flagged rather than guessed. Milestone-1 metadata is a citation-sorted slice (top 100 per query), so tier shares are not yet corpus-wide; full
  pagination arrives with the scheduled living review. Target promotion (Milestone 2) uses a two-independent-lines rule: prediction in two engines,
  or prediction plus literature-mined support.</p>

  <h2 class="h5 section-title">Bioeconomy extraction <span class="text-muted fw-normal">(screening layer)</span></h2>
  <p class="small">The bioeconomy layer records, per taxon, the value-chain type, trade exposure, certification readiness,
  livelihood dependence, equity flag, valuation method and a market-price proxy where one is documented. Sources are registered in
  <a href="{REPO}/blob/main/docs/bioeconomy_sources.csv" target="_blank" rel="noopener">docs/bioeconomy_sources.csv</a>; the coding rules and the
  priority-tier derivation are in <a href="{REPO}/blob/main/docs/bioeconomy_priority_rule.md" target="_blank" rel="noopener">docs/bioeconomy_priority_rule.md</a>.
  The priority tier (high / medium / low / unknown) is derived, never coded: a taxon is <code>high</code> only when all three inputs — documented
  trade exposure, documented moderate-or-high livelihood dependence, and an applicable certification standard — are in place.</p>
  <p class="small">Scope was narrowed to the two value-chain studies retrieved for this release: the Cao Bang Geopark jiaogulan study
  (PLOS ONE, doi:10.1371/journal.pone.0324746) and the Naban River Watershed study (Ethnobotany Research and Applications,
  doi:10.32859/ERA.19.21.1-12). <strong>Neither study covers any of the 333 curated-core taxa</strong> (they cover <i>Gynostemma pentaphyllum</i>,
  <i>Asparagus filicinus</i>, <i>A. subscandens</i>, <i>Paris polyphylla</i>, <i>Stemona tuberosa</i> and <i>Tacca chantrieri</i>), so every
  coded field is <code>unknown</code> in this release. <code>unknown</code> is the documented result, not a gap to be filled: no
  pharmacology-corpus inference was made, no market price was imputed, and no per-species bioprospecting value is claimed (the published
  bioprospecting range of roughly $200 to $2M per plant is cited in the literature only as context). Documented CITES appendices in
  <code>conservation_trade.csv</code> are noted per taxon as pointers for a later coding pass. Market prices, where they exist in the two
  studies, are proxies with an explicit currency, unit, date and source — not valuations, and never aggregated.</p>

  <h2 class="h5 section-title">Limitations</h2>
  <ul class="small">
    <li>Ethnobotanical, pharmacological and trade content comes from a project workbook that cites primary literature per row; the workbook itself is not redistributed.</li>
    <li>Local names in Khmer, Lao, Thai, Vietnamese, Burmese and Chinese are not yet recorded: the Tier-2 reference books and the Lancang-Mekong Traditional Medicine Resources Database are not yet accessed.</li>
    <li>Occurrence records are not re-identified and carry the names GBIF supplies; {n(len(occ.get("genus_level_taxa_without_occurrence_data", [])))} workbook entries name only a genus and have no occurrence data.</li>
    <li>The GBIF harvest is an API snapshot without a download DOI; a DOI-citable GBIF download should replace it at release.</li>
    <li>IUCN categories come from the workbook trade sheet and from GBIF, not from the IUCN API.</li>
    <li>The map shows records, and a record is not evidence that a plant is used medicinally at that place.</li>
  </ul>
  <p class="small">Quality-assurance results and the conflict report (taxonomic synonyms, country-versus-basin discrepancies, citation errors, coordinate outliers) are in the repository under <code>docs/</code>.</p>
</main>
''', "methods", "Methods of the Global Medicinal Plant Atlas: sources, evidence grading, coordinate generalisation, software.", "none.js", need=())


def methodology_flow() -> str:
    """Flow diagram section, sourced from docs/methodology_flow.md."""
    text = (L.ROOT / "docs" / "methodology_flow.md").read_text(encoding="utf-8")
    block = text.split("```mermaid", 1)[1].split("```", 1)[0]
    return f'''<section class="container-fluid px-3 px-lg-4 py-5" id="methodology-flow">
<h2 class="h4">Methodology flow</h2>
<p class="small">End-to-end build flow, as implemented by <code>build.sh</code>.
Grading is bibliographic provenance, not claim support.</p>
<pre class="mermaid">{block}</pre>
<script type="module">import mermaid from "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";
mermaid.initialize({{ startOnLoad: true, theme: "neutral", flowchart: {{ htmlLabels: true, useMaxWidth: true }} }});</script>
</section>
'''


def load_registry() -> list[dict]:
    """The Zenodo registry. Every dataset shown on the Data tab must have a row here; the build
    fails when one does not, so a dataset can never silently exist without a deposit plan."""
    path = L.PROCESSED / "zenodo_registry.csv"
    if not path.exists():
        sys.exit("data: data/processed/zenodo_registry.csv is missing; every catalogued dataset needs a Zenodo row")
    rows = L.read_csv(path)
    for r in rows:
        if not (r.get("license") or "").strip():
            sys.exit(f"data: dataset {r['dataset_id']} has no licence in zenodo_registry.csv")
        if not (r.get("version") or "").strip():
            sys.exit(f"data: dataset {r['dataset_id']} has no version in zenodo_registry.csv")
        doi = (r.get("version_doi") or "").strip()
        if not (doi.startswith("DOI pending") or doi.startswith("10.")):
            sys.exit(f"data: dataset {r['dataset_id']} has an invalid DOI {doi!r}; use a Zenodo DOI "
                     "or 'DOI pending — contact corresponding author'")
    return rows


def _doi_cell(r: dict) -> str:
    doi = (r.get("version_doi") or "").strip()
    if doi.startswith("10."):
        return (f'<a href="https://doi.org/{e(doi)}" target="_blank" rel="noopener">{e(doi)}</a>'
                f'<div class="small text-muted">concept {e(r.get("concept_doi"))}</div>')
    return f'<span class="text-muted">{e(doi)}</span><div class="small text-muted">{e(r.get("deposit_plan", ""))}</div>'


def _bibtex(r: dict) -> str:
    key = "global_atlas_" + r["dataset_id"] + "_v" + r["version"].replace(".", "_")
    title = "Global Medicinal Plant Atlas — " + r["dataset_name"] + " (version " + r["version"] + ")"
    lines = ["@misc{" + key + ",",
             "  author       = {Banerjee, Subhadip and Charoensub, Rawiwan},",
             "  title        = {" + title + "},",
             "  year         = {2026},",
             "  publisher    = {Zenodo},",
             "  version      = {" + r["version"] + "},",
             "  license      = {" + r["license"] + "},"]
    doi = (r.get("version_doi") or "").strip()
    if doi.startswith("10."):
        lines += ["  doi          = {" + doi + "},",
                  "  url          = {https://doi.org/" + doi + "}"]
    else:
        lines += ["  note         = {DOI pending — contact the corresponding author}"]
    lines.append("}")
    return "\n".join(lines)


def data(d: dict) -> str:
    """The Data tab: a catalog and citation page, not a download page.

    Every dataset row comes from data/processed/zenodo_registry.csv. A row carries a Zenodo DOI or
    the literal state 'DOI pending — contact corresponding author'; licence and version are
    mandatory and the build fails without them (see load_registry).
    """
    reg = load_registry()

    cat_rows = []
    for r in reg:
        rows_n = str(r["rows"])
        rows_cell = n(rows_n) if rows_n.isdigit() else e(rows_n)
        cat_rows.append(
            f'<tr><td><strong id="ds-{e(r["dataset_id"])}">{e(r["dataset_name"])}</strong>'
            f'<div class="small text-muted"><code>{e(r["dataset_id"])}</code></div></td>'
            f'<td class="small">{e(r["description"])}</td>'
            f'<td class="text-nowrap">{rows_cell}</td>'
            f'<td class="small">{e(r["format"])}</td>'
            f'<td class="text-nowrap">{e(r["version"])}</td>'
            f'<td class="small">{e(r["license"])}</td>'
            f'<td class="small">{_doi_cell(r)}</td>'
            f'<td class="small">{e(r["related_publication"])}</td>'
            f'<td class="small">{e(r["dataset_id"])}</td></tr>')
    catalog_html = "".join(cat_rows)

    cm_path = L.ROOT / "data" / "evidence_manifest.json"
    if not cm_path.exists():
        sys.exit("data: data/evidence_manifest.json is missing (run scripts/build_contract_manifest.py)")
    cm = json.loads(cm_path.read_text(encoding="utf-8"))
    base = "https://subhadipban-lgtm.github.io/global-medicinal-plant-atlas/data/evidence/"
    ep_rows = []
    for ep in cm["endpoints"]:
        status = ep["access_status"]
        badge = ("text-bg-warning" if status.startswith("pending")
                 else "text-bg-success" if status.startswith("public")
                 else "text-bg-secondary")
        served = ep.get("served_at") or []
        if status.startswith("pending"):
            example = '<span class="text-muted">endpoint not built — no public request</span>'
        elif served:
            example = f'<code>curl -i &quot;{served[0]}&quot;</code>'
        else:
            example = f'<code>curl -i &quot;{base}{e(ep["endpoint"])}&quot;</code>'
        sha = ep.get("sha256")
        ep_rows.append(
            f'<tr><td><code>{e(ep["endpoint"])}</code></td>'
            f'<td><span class="badge {badge}">{e(status)}</span></td>'
            f'<td class="small">{e(ep.get("schema_version") or "—")}</td>'
            f'<td class="small">{e(ep["rows"]) if ep.get("rows") is not None else "—"}</td>'
            f'<td class="small text-break"><code>{(sha[:16] + "…") if sha else "—"}</code></td>'
            f'<td class="small">{example}</td></tr>')
    contract_html = "".join(ep_rows)

    dict_rows = []
    ndict = 0
    for path in sorted((L.ROOT / "data").glob("dictionary_*.csv")):
        name = path.stem.replace("dictionary_", "")
        ndict += 1
        for f in L.read_csv(path):
            field = f.get("field") or ""
            definition = f.get("definition") or ""
            allowed = f.get("allowed_values") or f.get("allowed_values_or_units") or ""
            typ = f.get("type") or "—"
            src = f.get("source_requirement") or f.get("source") or ""
            dict_rows.append(
                f'<tr><td><code>{e(name)}</code></td>'
                f'<td><code>{e(field)}</code></td>'
                f'<td class="small">{e(definition)}</td>'
                f'<td class="small">{e(typ)}</td>'
                f'<td class="small">{e(allowed)}</td>'
                f'<td class="small">{e(src)}</td></tr>')
    dict_html = "".join(dict_rows)

    cite_blocks = []
    for r in reg:
        doi = (r.get("version_doi") or "").strip()
        if doi.startswith("10."):
            cite = (f'Global Medicinal Plant Atlas: {e(r["dataset_name"])}, version {e(r["version"])}. '
                    f'Banerjee S, Charoensub R. 2026. Zenodo. '
                    f'<a href="https://doi.org/{e(doi)}" target="_blank" rel="noopener">https://doi.org/{e(doi)}</a> '
                    f'(concept DOI {e(r["concept_doi"])}). Licence: {e(r["license"])}.')
        else:
            cite = (f'Global Medicinal Plant Atlas: {e(r["dataset_name"])}, version {e(r["version"])}. '
                    f'Banerjee S, Charoensub R. 2026. DOI pending — contact the corresponding author. '
                    f'Licence: {e(r["license"])}.')
        cite_blocks.append(
            f'<details class="mb-2"><summary class="small">{e(r["dataset_name"])} · v{e(r["version"])}</summary>'
            f'<div class="citation-box small mt-2">{cite}</div>'
            f'<pre class="small bg-light p-2 mt-1">{e(_bibtex(r))}</pre></details>')

    total = len(reg)
    deposited = sum(1 for r in reg if (r.get("version_doi") or "").startswith("10."))
    pending = total - deposited
    site_doi = VERSION["dataset_doi"]
    concept_doi = VERSION["concept_doi"]

    return page("Data — Global Medicinal Plant Atlas", f'''
<main class="container-fluid px-3 px-lg-4 py-4">
  <h1 class="h4">Data catalog</h1><p class="small">Passing QA means the build is traceable, schema-compliant, and behaves as expected. It does not mean individual scientific claims have been verified.</p>

  <h2 class="h5 section-title">1 · Overview</h2>
  <p class="small">All static datasets are archived on Zenodo with DOIs. The evidence-pipeline contract JSON
  is committed in the repository under <code>data/evidence/contract/</code> (aggregate metadata only;
  the website serves no <code>/data/evidence/</code> endpoint). This page is the catalog: it describes
  each dataset, its schema, its licence, its version, and how to cite it.
  {n(total)} datasets are catalogued: {n(deposited)} deposited and {n(pending)} with a DOI pending.
  This is <strong>not</strong> a download page; the files live on Zenodo.</p>

  <h2 class="h5 section-title">2 · Dataset catalog</h2>
  <div class="table-responsive"><table class="table table-sm table-striped table-atlas align-middle" id="catalogTable">
    <thead><tr><th>Dataset</th><th>Description</th><th>Rows</th><th>Format</th><th>Version</th>
    <th>Licence</th><th>Zenodo DOI</th><th>Related publication</th><th>Dictionary</th></tr></thead>
    <tbody>{catalog_html}</tbody></table></div>
  <p class="small text-muted">A "DOI pending" row states what will be deposited and under which concept
  DOI; no DOI is invented. The bioeconomy layer is a screening layer and is 100% <code>unknown</code> in
  this release, because no atlas taxon is covered by the two value-chain studies citable to date;
  <code>unknown</code> is the documented result, not a gap to be filled.</p>

  <h2 class="h5 section-title">3 · Live contract (the living layer)</h2>
  <p class="small">The evidence pipeline publishes its integration contract from two live, public bases —
  the <a href="https://api-service-dyzfz7h7lq-uc.a.run.app/contract/manifest.json" target="_blank" rel="noopener">api-service</a>
  and the <a href="https://storage.googleapis.com/mekong-evidence-engine-public/contract/manifest.json" target="_blank" rel="noopener">public GCS bucket</a>
  — and the same files are committed in the repository under <code>data/evidence/contract/</code>. The
  contract is <strong>aggregate metadata only</strong> (per-taxon publication identifiers, tier counts,
  network summary counts and status stubs — no abstracts, titles or full text). The website itself
  serves no <code>/data/evidence/</code> endpoint (an on-site request returns 404); the <code>curl</code>
  line targets the live api-service endpoint. The table states each endpoint's real status, its schema
  version, its row count and the first 16 characters of its SHA-256, so a reader can verify that the
  copy they download is the one this build describes. <code>species_publications.json</code> carries
  publication identifiers only and is excluded from future repository syncs.</p>
  <div class="table-responsive"><table class="table table-sm table-atlas">
    <thead><tr><th>Endpoint</th><th>Status</th><th>Schema</th><th>Rows</th><th>SHA-256</th><th>Example request</th></tr></thead>
    <tbody>{contract_html}</tbody></table></div>
  <p class="small">The restricted engine inputs (the publications table with titles and abstracts, the
  compound table, the search log) remain unpublished and are available from the corresponding author on
  request. Everything else is archived on Zenodo. Requests: open an issue in the
  <a href="{REPO}/issues" target="_blank" rel="noopener">repository</a> or write to the corresponding
  author listed on the <a href="about.html">About</a> page, quoting the endpoint name and the SHA-256
  above.</p>

  <h2 class="h5 section-title">4 · Data dictionary</h2>
  <p class="small text-muted">Filterable table rendered from the union of {n(ndict)} <code>data/dictionary_*.csv</code>
  files. Type a dataset name or a field name to filter.</p>
  <div class="table-responsive"><table class="table table-sm table-striped table-atlas" id="dictTable">
    <thead><tr><th>Dataset</th><th>Field</th><th>Definition</th><th>Type</th><th>Allowed values</th><th>Source requirement</th></tr></thead>
    <tbody>{dict_html}</tbody></table></div>

  <h2 class="h5 section-title">5 · How to cite</h2>
  <p class="small">Site-level citation for the atlas as a whole:</p>
  <div class="citation-box small">Banerjee S, Charoensub R. 2026. Global Medicinal Plant Atlas (version {e(VERSION["version"])},
  data as of {e(DATA_CUTOFF)}). Zenodo. <a href="https://doi.org/{e(site_doi)}" target="_blank" rel="noopener">https://doi.org/{e(site_doi)}</a>
  (concept DOI {e(concept_doi)}).</div>
  <p class="small mt-3">Per-dataset citation and a ready-to-paste BibTeX entry:</p>
  {"".join(cite_blocks)}

  <h2 class="h5 section-title">6 · Provenance and reproducibility</h2>
  <ul class="small">
    <li>Evidence-pipeline environment: <a href="{REPO}/blob/main/docs/evidence_environment.md" target="_blank" rel="noopener">docs/evidence_environment.md</a></li>
    <li>Harvest-pressure and hydrological layer environment: <a href="{REPO}/blob/main/docs/sustainability_environment.md" target="_blank" rel="noopener">docs/sustainability_environment.md</a></li>
    <li>Bioeconomy sources, retrieval dates and licences: <a href="{REPO}/blob/main/docs/bioeconomy_sources.csv" target="_blank" rel="noopener">docs/bioeconomy_sources.csv</a></li>
    <li>Zenodo deposit order and metadata: <a href="{REPO}/blob/main/docs/zenodo_deposit_plan.md" target="_blank" rel="noopener">docs/zenodo_deposit_plan.md</a></li>
  </ul>
  <p class="small">The site is reproducible from the archived data with the Python version listed on the Methods page
  and one command: <code>./build.sh --site-only</code>.
  Raw caches (GBIF, World Flora Online, WCVP, Natural Earth, Shrestha et al. 2025, Zenodo 7803254)
  are listed in <code>docs/</code> with their source DOIs; raw inputs are not redistributed where their
  licence does not permit it.</p>

  <h2 class="h5 section-title">7 · Contact and issues</h2>
  <p class="small">Corresponding author: Subhadip Banerjee, Medicinal Plant Innovation Centre,
  Mae Fah Luang University, Chiang Rai, Thailand 57100 — reachable through the
  <a href="{REPO}/issues" target="_blank" rel="noopener">GitHub issue tracker</a>. Please include the
  dataset name and the DOI version (or the SHA-256 for a contract endpoint) in any error report, so the
  exact build can be identified.</p>
</main>
''', "data", "Catalog of every dataset in the Global Medicinal Plant Atlas: schema, licence, version and Zenodo DOI.",
        "data.js", need=("table",))


def scan_download_links(pages: dict[str, str]) -> list[tuple[str, str]]:
    """Return every in-site href to a raw data file. Only the live contract endpoints under
    data/evidence/ are permitted; everything else must point at Zenodo."""
    pattern = re.compile(r'href="([^"]+\.(?:csv|json|geojson|tif|graphml|sdf|xml))(?:\?[^"]*)?"')
    bad = []
    for name, html in pages.items():
        for href in pattern.findall(html):
            if href.startswith(("http://", "https://", "data/evidence/", "//")):
                continue
            bad.append((name, href))
    return bad


def about(d: dict) -> str:
    return page("About — Global Medicinal Plant Atlas", f'''
<main class="container px-3 px-lg-4 py-3">
  <h1 class="h4">About the atlas</h1><p class="small">Passing QA means the build is traceable, schema-compliant, and behaves as expected. It does not mean individual scientific claims have been verified.</p>
  <p class="small text-muted">This page records authorship, affiliation, funding and contact.</p>
  <h2 class="h5 section-title">Authors and affiliations</h2>
  <ul class="small">
    <li>Subhadip Banerjee — Medicinal Plant Innovation Centre, Mae Fah Luang University, Chiang Rai, Thailand 57100</li>
    <li>Rawiwan Charoensub — Medicinal Plant Innovation Centre, Mae Fah Luang University, Chiang Rai, Thailand 57100</li>
  </ul>
  <h2 class="h5 section-title">Funding</h2>
  <p class="small"><em>To be completed by the authors.</em></p>
  <h2 class="h5 section-title">Contact</h2>
  <p class="small">Please report errors or suggest data sources by opening an issue in the <a href="{REPO}/issues" target="_blank" rel="noopener">repository</a>.</p>
  {phytomedicine_page.industry_note("about")}
  <h2 class="h5 section-title">Scope</h2>
  <p class="small">The atlas covers medicinal vascular plants recorded in the Mekong basin or reported for it from Cambodia, China (Yunnan and Guangxi), Laos, Myanmar, Thailand and Vietnam.
  Taxa added from pharmacopoeias and TCM databases may occur elsewhere; a few medicinal algae are included and named as such. Occurrence records are not evidence of medicinal use.</p>
</main>
''', "about", "About the Global Medicinal Plant Atlas", "none.js", need=())


def sustainability(d: dict) -> str:
    performance = {r["species_id"]: r for r in L.read_csv(L.PROCESSED / "sdm_performance.csv")}
    assessed = [r for r in performance.values() if r["confidence_flag"] != "not assessed"]
    low_confidence = sum(r["confidence_flag"].startswith("low") for r in assessed)
    pressure = d["sust_pressure"]
    hydro = d["sust_hydro"]
    sdm = d["sust_sdm"]
    cult = d["sust_cult"]
    names = {s["species_id"]: s["accepted_name"] for s in d["species_master"]}

    def row_pressure(r):
        tier = r["harvest_pressure_class"].capitalize()
        missing = float(r["local_use_score"] or 0) == 0
        label = tier + (" (demographic proxy, no use data)" if missing else " proxy")
        confidence = "no-use-data" if missing else "Use data recorded; proxy only"
        formula = "Cell index = normalized log(1 + population density) × normalized species richness × normalized summed use score; taxon score = mean over occupied cells. No taxon-specific harvest observations."
        return (f'<tr><td><a class="taxon" href="species/{r["species_id"][3:]}.html">{e(names.get(r["species_id"], r["species_id"]))}</a></td>'
                f'<td>{e(r["local_use_score"])}</td><td>{e(r["mean_harvest_pressure_in_range"])}</td>'
                f'<td title="{e(formula)}">{e(label)}</td><td title="{e(formula)}">{confidence}</td></tr>')

    def row_hydro(r):
        count = int(r["n_occurrences_in_basin"])
        tier = r["hydrological_vulnerability_class"]
        label = f"{tier} (low-evidence, n={count})" if count < 3 else f"{tier} proximity"
        confidence = "Single-occurrence" if count == 1 else "Two occurrences" if count == 2 else "Proximity proxy only"
        note = "Fewer than three in-basin occurrences is flagged as low evidence; the numeric proximity threshold is unchanged."
        return (f'<tr data-n-occurrences="{count}"><td><a class="taxon" href="species/{r["species_id"][3:]}.html">{e(names.get(r["species_id"], r["species_id"]))}</a></td>'
                f'<td class="text-end">{count}</td><td class="text-end">{e(r["pct_within_10km_major_dam"])}%</td>'
                f'<td title="{note}">{e(label)}</td><td title="{note}">{confidence}</td></tr>')

    top_pressure = "".join(row_pressure(r) for r in sorted(pressure, key=lambda r: -float(r["mean_harvest_pressure_in_range"]))[:15])
    high_pressure_n = sum(r["harvest_pressure_class"] in ("high", "very high") for r in pressure)
    high_hydro_n = sum(r["hydrological_vulnerability_class"] == "high" for r in hydro)
    top_hydro = "".join(row_hydro(r) for r in sorted(hydro, key=lambda r: -float(r["pct_within_10km_major_dam"]))[:15])
    bio_assessed = sum(r.get("bioeconomy_priority_tier", "unknown") != "unknown" for r in d["bioeconomy_by"].values())
    summary = "".join(f'<div class="col"><div class="card h-100"><div class="card-body"><strong class="h4">{n(value)}</strong><div>{label}</div><p class="small mb-0">{note}</p></div></div></div>' for value, label, note in [
        (len(pressure), "Harvest-pressure scores", "Proxy coverage, not measured harvest."),
        (high_pressure_n, "High / very high proxies", "Read each taxon’s evidence flag."),
        (len(hydro), "Hydrological assessments", "Occurrence proximity to major dams."),
        (high_hydro_n, "High dam proximity", "Small samples are explicitly flagged."),
        (bio_assessed, "Bioeconomy assessments", "Available studies do not cover the inventory.")])

    sdm_block = ""
    if sdm and any(r.get("projected_range_change_pct") for r in sdm):
        vuln = [r for r in sdm if r.get("scenario") == "ssp585" and r.get("projected_range_change_pct") not in (None, "")]
        top_sdm = "".join(
            f'<tr><td><a class="taxon" href="species/{r["species_id"][3:]}.html">{e(names.get(r["species_id"], r["species_id"]))}</a></td>'
            f'<td class="text-end">{e(r.get("projected_range_change_pct", ""))}%</td>'
            f'<td><span class="badge text-bg-secondary">{e(r.get("climate_vulnerability_tier", ""))}</span></td>'
            f'<td>{e(performance.get(r["species_id"], {}).get("confidence_flag", "not assessed"))}; AUC {e(r.get("auc", ""))}, TSS {e(r.get("tss", ""))}</td></tr>'
            for r in sorted(vuln, key=lambda r: float(r.get("projected_range_change_pct") or 0))[:15])
        sdm_block = f'''<h2 id="climate-screening" class="h5 mt-4">Climate screening — SSP5-8.5, 2041–2060</h2>
        <p class="small text-muted">Projected change in climatically suitable area using WorldClim 2.1 and MIROC6; conditional scenario projections, not forecasts.
        {len(assessed)} taxa modelled; {len(performance) - len(assessed)} not assessed. {len(assessed) - low_confidence} models meet both AUC ≥ 0.7 and TSS ≥ 0.4; this is a performance threshold, not independent scientific validation. <strong>{low_confidence} of {len(assessed)} models have low confidence (AUC &lt; 0.7 or TSS &lt; 0.4).</strong>
        The table shows the 15 largest projected losses, including low-confidence models; it is not a conservation priority ranking.</p>
        <div class="table-responsive"><table class="table table-sm table-atlas"><thead><tr><th>Taxon</th><th class="text-end">Projected range change</th><th>Vulnerability tier</th><th>Model confidence</th></tr></thead><tbody>{top_sdm}</tbody></table></div>'''
    else:
        sdm_block = '''<div class="alert alert-secondary small"><strong id="climate-screening">SDM scope.</strong> 162 taxa had at least ten occupied 5 km cells and were modelled;
        171 were not assessed (119 with 1&ndash;9 occupied cells, 52 with no in-basin records). Predictors are WorldClim 2.1
        (2.5 arc-min, resolution-matched to the 5 km grid) as a documented substitution for EM-Earth; see the
        <a href="https://github.com/subhadipban-lgtm/global-medicinal-plant-atlas/blob/main/docs/sdm_methods.md" target="_blank" rel="noopener">SDM methods</a>.</div>'''

    cult_block = ""
    if cult:
        top_cult = "".join(
            f'<tr><td><a class="taxon" href="species/{r["species_id"][3:]}.html">{e(names.get(r["species_id"], r["species_id"]))}</a></td>'
            f'<td class="text-end">{e(r.get("cultivation_feasible_area_km2", ""))}</td>'
            f'<td>{e(r.get("cultivation_feasibility_class", ""))}</td></tr>'
            for r in sorted(cult, key=lambda r: -float(r.get("cultivation_feasible_area_km2") or 0))[:15])
        cult_block = f'''<h2 id="cultivation-screening" class="h5 mt-4">Cultivation-feasible area (screening)</h2>
        <p class="small text-muted">Intersection of climatically suitable, water-available and already-converted land. Uses WorldClim precipitation and Hargreaves PET in place of GLEAM. Inherits uncertainty from the climate models; agronomic field validation is required before any recommendation.</p>
        <div class="table-responsive"><table class="table table-sm table-atlas"><thead><tr><th>Taxon</th><th class="text-end">Feasible area (km&sup2;)</th><th>Feasibility class</th></tr></thead><tbody>{top_cult}</tbody></table></div>'''
    else:
        cult_block = '''<div class="alert alert-secondary small"><strong id="cultivation-screening">Cultivation screening.</strong> Water availability uses WorldClim precipitation and a
        Hargreaves PET estimate in place of GLEAM. Classes are the share of each taxon's climatically suitable range that is water-available and
        already converted land. See the
        <a href="https://github.com/subhadipban-lgtm/global-medicinal-plant-atlas/blob/main/docs/cultivation_methods.md" target="_blank" rel="noopener">cultivation methods</a>.</div>'''

    return page("Sustainability — Global Medicinal Plant Atlas", f'''
<main class="container-fluid px-3 px-lg-4 py-3">
  <h1 class="h4">Sustainability</h1>
  <p class="text-muted">Medicinal plant diversity, harvest pressure and hydrological risk across the Mekong basin.</p>
  <p class="small">Use these layers to explore research gaps and environmental exposure. Pressure and dam proximity are proxies; climate and cultivation outputs are exploratory screens.</p>
  <div class="row row-cols-1 row-cols-md-3 row-cols-xl-5 g-2 mb-3">{summary}</div>
  <nav class="nav nav-pills gap-2 mb-4" aria-label="Sustainability sections">
    <a class="nav-link" href="#macroecology">Macroecology</a>
    <a class="nav-link" href="#harvest-pressure">Harvest pressure</a>
    <a class="nav-link" href="#hydrological-risk">Hydrological risk</a>
    <a class="nav-link" href="#climate-screening">Climate screening</a>
    <a class="nav-link" href="#cultivation-screening">Cultivation screening</a>
  </nav>
{macroecology(d)}
  <section id="harvest-pressure" class="mt-4" aria-labelledby="pressure-heading">
  <h2 id="pressure-heading" class="h4">Harvest pressure &amp; hydrological risk</h2>
  <p class="small text-muted">Two operational indices of conservation pressure on the atlas taxa, built from the hydroclimatic synthesis of
  Tiwari et al. 2023 (<a href="https://doi.org/10.1038/s41597-023-02193-0" target="_blank" rel="noopener">Scientific Data</a>,
  <a href="https://doi.org/10.5281/zenodo.7803254" target="_blank" rel="noopener">Zenodo 7803254</a>, CC-BY-4.0): a harvest-pressure proxy
  (2050 population density × species richness × graded use score) and a hydrological-fragmentation index (share of in-basin occurrences within
  10 km of a major dam). The harvest-pressure index is a proxy, not measured offtake; the hydrological index is distance-based and does not model
  flow alteration, sediment trapping or groundwater drawdown.</p>

  <div class="row g-3 mb-3">
    <div class="col-md-6 col-xl-3"><div class="card h-100"><div class="card-body">
      <div class="n" style="font-size:1.5rem;font-weight:700;color:#166a4f">{e(len(pressure))}</div>
      <div class="l small text-muted">taxa scored for harvest pressure</div></div></div></div>
    <div class="col-md-6 col-xl-3"><div class="card h-100"><div class="card-body">
      <div class="n" style="font-size:1.5rem;font-weight:700;color:#b36b00">{e(high_pressure_n)}</div>
      <div class="l small text-muted">taxa with high / very high pressure proxies</div></div></div></div>
    <div class="col-md-6 col-xl-3"><div class="card h-100"><div class="card-body">
      <div class="n" style="font-size:1.5rem;font-weight:700;color:#1f5f8b">{e(len(hydro))}</div>
      <div class="l small text-muted">taxa assessed for hydrological fragmentation</div></div></div></div>
    <div class="col-md-6 col-xl-3"><div class="card h-100"><div class="card-body">
      <div class="n" style="font-size:1.5rem;font-weight:700;color:#a63d2f">{e(high_hydro_n)}</div>
      <div class="l small text-muted">taxa with high dam proximity</div></div></div></div>
  </div>

  <div class="map-shell map-explore">
    <div class="map" id="map" role="application" aria-label="Harvest pressure and hydrological risk summary map"></div>
    <div class="map-tools">{north_arrow()}</div>
    <div class="map-status" id="sustStatus" role="status" aria-live="polite">Loading layers…</div>
    <div class="map-legend legend-grade">
      <div><strong>Sustainability layers</strong> (switch in the layer control)</div>
      <div><span class="sw" style="background:#f2efe9"></span>harvest pressure: low</div>
      <div><span class="sw" style="background:#e5c37f"></span>moderate</div>
      <div><span class="sw" style="background:#cf8a4e"></span>high</div>
      <div><span class="sw" style="background:#a63d2f"></span>very high</div>
      <div><span class="sw" style="background:#1f5f8b;border-radius:2px"></span>major dam · circle = 10 km buffer</div>
    </div>
  </div>

  <h2 class="h5 mt-4">Highest harvest-pressure proxies</h2>
  <p class="small text-muted mb-1"><strong>Note on the use score.</strong> Use score is 0.0 for taxa with no recorded ethnobotanical use in the current
  corpus. For these taxa the pressure score reflects population density and species richness only and should be read as a demographic proxy,
  not as evidence of harvest pressure on the species.</p>
  <p class="small text-muted">By the evidence-weighted mean harvest-pressure proxy across the cells where the taxon occurs
  (<a href="https://github.com/subhadipban-lgtm/global-medicinal-plant-atlas/blob/main/docs/harvest_pressure_methods.md" target="_blank" rel="noopener">methods</a>).</p>
  <details class="my-3" open><summary>Harvest-pressure ranked table and evidence flags</summary>
  <div class="table-responsive"><table class="table table-sm table-atlas"><thead><tr><th>Taxon</th><th>Use score</th><th>Mean pressure</th><th>Class</th><th>Confidence</th></tr></thead><tbody>{top_pressure}</tbody></table></div>
  </details>

  <h2 id="hydrological-risk" class="h5 mt-4">Hydrological risk</h2>
  <p class="small text-muted">Share of in-basin occurrences within 10 km of a major dam (distance-based proxy, not a measured ecological impact). Fewer than 3 records is flagged as low evidence for interpretation, without changing the underlying class (see
  <a href="https://github.com/subhadipban-lgtm/global-medicinal-plant-atlas/blob/main/docs/hydrological_methods.md" target="_blank" rel="noopener">methods</a>).</p>
  <details class="my-3" open><summary>Hydrological ranked table and evidence flags</summary>
  <div class="table-responsive"><table class="table table-sm table-atlas"><thead><tr><th>Taxon</th><th class="text-end">In-basin records</th><th class="text-end">Within 10 km</th><th>Class</th><th>Confidence</th></tr></thead><tbody>{top_hydro}</tbody></table></div>
  </details>

  {sdm_block}
  {cult_block}

  <details class="my-3"><summary>Pressure, hydrology and screening methods</summary>
  <h2 class="h5 mt-4">Methods and reproducibility</h2>
  <ul class="small">
    <li><a href="https://github.com/subhadipban-lgtm/global-medicinal-plant-atlas/blob/main/docs/harmonization_methods.md" target="_blank" rel="noopener">Harmonization</a> —
      5 km Albers equal-area grid, 31,922 in-basin cells, per-variable resampling rules.</li>
    <li><a href="https://github.com/subhadipban-lgtm/global-medicinal-plant-atlas/blob/main/docs/harvest_pressure_methods.md" target="_blank" rel="noopener">Harvest pressure</a> —
      SSP2-2050 population × species richness × evidence-weighted use score.</li>
    <li><a href="https://github.com/subhadipban-lgtm/global-medicinal-plant-atlas/blob/main/docs/hydrological_methods.md" target="_blank" rel="noopener">Hydrological fragmentation</a> —
      distance to 232 major dams, 10 km threshold.</li>
    <li><a href="{REPO}/blob/main/docs/sdm_methods.md">Climate model methods and validation</a>.</li>
    <li><a href="{REPO}/blob/main/docs/cultivation_methods.md">Cultivation screening methods</a>.</li>
  </ul>
  <p class="small text-muted">Source data: Tiwari et al. 2023, Zenodo doi:10.5281/zenodo.7803254 (CC-BY-4.0); inventory and provenance in
  <a href="https://github.com/subhadipban-lgtm/global-medicinal-plant-atlas/blob/main/docs/zenodo7803254_inventory.md" target="_blank" rel="noopener">docs/</a>.</p>
  </details>
</section>
</main>
''', "sustainability", "Macroecology, harvest pressure and hydrological risk for Mekong medicinal plant taxa.", "sustainability.js", need=("map",))


def global_scope(d: dict) -> str:
    summary_path = L.PROCESSED / "global_analysis_summary.json"
    if not summary_path.exists():
        return page("Worldwide reach Global Medicinal Plant Atlas",
                    "<p>The worldwide GBIF harvest has not been run yet "
                    "(<code>python scripts/harvest_gbif_occurrences.py --global</code>).</p>",
                    "global", "Worldwide occurrence coverage for the atlas taxa.",
                    "none.js", need=())
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    species_rows = L.read_csv(L.PROCESSED / "global_summary_by_species.csv")
    country_rows = L.read_csv(L.PROCESSED / "global_country_summary.csv")
    total = summary["n_records_global"] or 1
    basin_share = 100.0 * summary["n_in_basin"] / total

    def stat(label: str, value: str, note: str) -> str:
        return (f'<div class="col-6 col-md-3"><div class="border rounded p-3 h-100">'
                f'<div class="h4 mb-1">{value}</div>'
                f'<div class="small text-muted">{label}</div>'
                f'<div class="small text-muted">{note}</div></div></div>')

    stats = "".join([
        stat("worldwide records", n(summary["n_records_global"]), "georeferenced GBIF records"),
        stat("taxa with records", n(summary["n_species_with_records"]), "of the atlas species list"),
        stat("countries", n(summary["n_countries"]), "worldwide administrative units"),
        stat("basin share", f"{basin_share:.1f}%", f'{n(summary["n_in_basin"])} records inside the Mekong basin'),
    ])

    # Progress comes from the harvest summary: a taxon counts once its file is complete
    # (the harvester writes <key>.jsonl.gz only when a taxon has finished).
    raw_global = L.RAW / "gbif_occurrences_global"
    harvest_summary = raw_global / "_harvest_summary.json"
    done_keys = set(json.loads(harvest_summary.read_text(encoding="utf-8"))) if harvest_summary.exists() else set()
    harvested = sum(1 for k in done_keys
                    if (raw_global / f"{k}.jsonl.gz").exists() or (raw_global / f"{k}.json.gz").exists())
    expected = sum(1 for r in d["species_master"]
                   if r.get("gbif_taxon_key") and r.get("gbif_match_type") != "HIGHERRANK")
    comp = species_composition(d["species_master"])
    if comp["added"]:
        parts = joined([f"{n(v)} from {ADDED_SOURCES[k]}" for k, v in sorted(comp["by_source"].items())])
        species_list_note = (f"The species list holds {n(comp['total'])} taxa: the curated Mekong inventory plus {parts}. "
                             "Added taxa carry name, family, GBIF key and source until their occurrence, conservation and "
                             "chemistry harvests run; a taxon counts above only once its worldwide harvest is complete.")
    else:
        species_list_note = (f"The species list itself is still the Mekong inventory of {n(comp['total'])} taxa; "
                             "extending the list is a curation decision, not a harvest.")
    banner = "" if harvested >= expected else (
        f'<div class="alert alert-warning small">Harvest in progress: {n(harvested)} of {n(expected)} taxa '
        'collected worldwide. The numbers below are partial and grow until the harvest finishes.</div>')

    country_html = "".join(
        f'<tr><td>{e(r["country"])}</td><td>{e(r["countryCode"])}</td>'
        f'<td class="text-end">{n(int(r["n_records"]))}</td>'
        f'<td class="text-end">{n(int(r["n_species"]))}</td>'
        f'<td class="text-end">{n(int(r["n_in_basin"]))}</td></tr>'
        for r in country_rows[:20])

    species_html = "".join(
        f'<tr><td><i>{e(r["accepted_name"])}</i></td>'
        f'<td class="text-end">{n(int(r["n_records_global"]))}</td>'
        f'<td class="text-end">{n(int(r["n_in_basin"]))}</td>'
        f'<td class="text-end">{n(int(r["n_outside_basin"]))}</td>'
        f'<td class="text-end">{n(int(r["n_countries_global"]))}</td></tr>'
        for r in species_rows[:40])

    body = f'''
<main class="container py-4">
<h1 class="h3">Worldwide reach of the atlas taxa</h1>
<p class="lead">Atlas taxa are harvested worldwide, not just inside the Mekong basin.
The same records that the basin analyses use are now also aggregated at global scale.</p>
{banner}
<div class="row g-3 my-3">{stats}</div>

<h2 class="h5 mt-4">Worldwide reach by country</h2>
<table class="table table-sm table-striped">
<thead><tr><th>Country</th><th>Code</th><th class="text-end">Records</th>
<th class="text-end">Taxa</th><th class="text-end">In basin</th></tr></thead>
<tbody>{country_html}</tbody></table>
<p class="small text-muted">Top {min(20, len(country_rows))} of {len(country_rows)} countries and territories.</p>

<h2 class="h5 mt-4">Worldwide records per taxon</h2>
<table class="table table-sm table-striped">
<thead><tr><th>Taxon</th><th class="text-end">Records</th><th class="text-end">In basin</th>
<th class="text-end">Outside basin</th><th class="text-end">Countries</th></tr></thead>
<tbody>{species_html}</tbody></table>
<p class="small text-muted">Top {min(40, len(species_rows))} of {len(species_rows)} taxa with worldwide records.</p>

<h2 class="h5 mt-4">What is and is not global yet</h2>
<ul class="small">
<li>Worldwide occurrence records: harvested at global extent, {n(summary["n_cells"])} occupied
{summary["cell_size_degrees"]}&deg; cells.</li>
<li>Basin-clipped analyses (SDM suitability, harvest pressure, hydrological fragmentation,
bioeconomy priorities): still Mekong-only. They depend on a 5 km equal-area basin grid and on
basin-masked climate layers.</li>
<li>{species_list_note}</li>
</ul>
</main>'''
    return page("Worldwide reach Global Medicinal Plant Atlas", body, "global",
                "Worldwide occurrence coverage for the atlas taxa: records, countries, basin share.",
                "none.js", need=())


def main() -> int:
    check_contract_schema()
    d = load()
    if not d["species_master"][0]["evidence_grade"]:
        sys.exit("evidence grades are empty: run scripts/grade_evidence.py before building the site")
    web_data = L.WEB / "data"
    web_data.mkdir(parents=True, exist_ok=True)
    (web_data / "species.json").write_text(json.dumps(species_json(d), ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    L.write_json(web_data / "software_versions.json", software_versions(d["layers"]))
    L.write_json(web_data / "site_stats.json", {
        "version": VERSION["version"], "data_cutoff": DATA_CUTOFF, "taxa": len(d["species_master"]),
        "taxa_species_level": sum(s["taxon_rank"] == "species" for s in d["species_master"]),
        "use_records": len(d["uses"]), "pharmacology_records": len(d["pharmacology"]),
        "occurrence_records_published": d["occ"]["published"],
        "occurrence_records_in_basin": d["occ"]["stats"].get("published_in_basin", 0),
        "occurrence_records_outside_basin": d["occ"]["stats"].get("published_outside_basin", 0),
        "taxa_with_records_in_basin": d["geo"]["inside_basin"]["species"],
        "species_by_grade": d["evidence"].get("species_by_grade", {})})
    # macroecology geo layers for the macroecology page (CSVs stay in the
    # repository and the Zenodo deposit - no CSVs on the website)
    geo_dest = web_data / "geo"
    geo_dest.mkdir(parents=True, exist_ok=True)
    for layer in ("human_occupancy_mekong.geojson", "language_diversity_mekong.geojson",
                  "global_residual_mekong.geojson", "internal_coldspots_mekong.geojson",
                  "mekong_dams.geojson", "harvest_pressure_tiers.geojson"):
        src = L.GEO / layer
        if not src.exists():
            sys.exit(f"Required map layer missing: {src}")
        shutil.copyfile(src, geo_dest / layer)
    bio_cells = L.PROCESSED / "bioeconomy_priority_cells.geojson"
    if bio_cells.exists():
        shutil.copyfile(bio_cells, geo_dest / "bioeconomy_priority_cells.geojson")
    pages = {"index.html": home(d), "explore.html": explore(d),
             "evidence.html": ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
                 '<meta http-equiv="refresh" content="0;url=phytomedicine.html#literature">'
                 '<title>Evidence — Phytomedicine</title></head><body>'
                 '<p><a href="phytomedicine.html#literature">The evidence-pipeline literature summary is now part of the Discovery page.</a></p>'
                 '</body></html>'),
             "macroecology.html": ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
                 '<meta http-equiv="refresh" content="0;url=sustainability.html#macroecology">'
                 '<title>Macroecology — Sustainability</title></head><body>'
                 '<p><a href="sustainability.html#macroecology">Macroecology is now part of Sustainability.</a></p>'
                 '</body></html>'),
             "sustainability.html": sustainability(d),
             "phytomedicine.html": phytomedicine_page.render(d, page),
             "methods.html": methods(d).replace("<footer", methodology_flow() + "<footer", 1),
             "data.html": data(d),
             "about.html": about(d),
 "global.html": global_scope(d),
        "trade.html": page(
            "Trade network | Global Medicinal Plant Atlas",
            '''<main class="container px-3 px-lg-4 py-3">
  <h1 class="h4">Trade network</h1>
  <p class="small">Bilateral UN Comtrade flows for medicinal-plant commodity codes.
  Imports run from the partner country to the reporting country; exports run the other
  way. Arc thickness and country circles scale with trade value.</p>
  <div class="row g-2 align-items-end mb-3">
    <div class="col-6 col-md-2">
      <label class="form-label small mb-1" for="trade-hs">HS code</label>
      <select class="form-select form-select-sm" id="trade-hs"></select>
    </div>
    <div class="col-6 col-md-2">
      <label class="form-label small mb-1" for="trade-year">Year</label>
      <select class="form-select form-select-sm" id="trade-year"></select>
    </div>
    <div class="col-12 col-md-4">
      <span class="small text-muted d-block mb-1">Flows shown</span>
      <div class="form-check form-check-inline">
        <input class="form-check-input" type="checkbox" id="trade-flow-imports" data-trade-flow value="M" checked>
        <label class="form-check-label small" for="trade-flow-imports">Imports</label>
      </div>
      <div class="form-check form-check-inline">
        <input class="form-check-input" type="checkbox" id="trade-flow-exports" data-trade-flow value="X" checked>
        <label class="form-check-label small" for="trade-flow-exports">Exports</label>
      </div>
    </div>
  </div>
  <div class="map-shell map-trade">
    <div class="map" id="trade-map" role="application" aria-label="World map of medicinal-plant trade flows"></div>
    <div class="map-status" id="trade-status" role="status" aria-live="polite">Loading trade data…</div>
  </div>
  <p class="small text-muted mt-2">
    Imports are drawn warm brown, exports blue; thickest arcs carry the most value.
    <span class="fw-semibold">Green circles</span> mark the reporting countries in the extract.
  </p>
  <h2 class="h5 section-title mt-4">Largest flows</h2>
  <div class="table-responsive">
    <table class="table table-sm small" id="trade-table">
      <caption class="small text-muted">Top flows for the current filters, so the numbers stay readable without the map.</caption>
      <thead><tr><th scope="col">Material</th><th scope="col">Route</th><th scope="col">Flow</th>
        <th scope="col" class="text-end">Value</th>
        <th scope="col" class="text-end">Net weight</th>
        <th scope="col" class="text-end">USD/kg</th></tr></thead>
      <tbody><tr><td colspan="6" class="text-muted">Loading…</td></tr></tbody>
    </table>
  </div>
  <p class="small text-muted">Source: UN Comtrade via <code>scripts/fetch_comtrade_unit_values.py</code>,
  network built by <code>scripts/build_trade_network.py</code>. Country outlines and centroids from
  Natural Earth (public domain).</p>
</main>''',
            "trade",
            "World map of UN Comtrade medicinal-plant trade flows between reporting countries and their partners.",
            "trade.js",
            need=("map",),
        ),
        "species/index.html": species_index(d)}
    pages.update({f"species/{slug_of(r['species_id'])}.html": species_page(d, r) for r in d["species_master"]})
    for path, content in pages.items():
        target = L.WEB / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    referenced_geo = set()
    for content in list(pages.values()) + [p.read_text() for p in (L.WEB / "assets" / "js").glob("*.js")]:
        referenced_geo.update(re.findall(r"data/geo/[A-Za-z0-9_./-]+\.geojson", content))
    missing_geo = sorted(path for path in referenced_geo if not (L.WEB / path).is_file())
    if missing_geo:
        sys.exit("Required GeoJSON assets missing: " + ", ".join(missing_geo))
    bad = scan_download_links(pages)
    if bad:
        sys.exit("build: in-site data-download links are not permitted (use Zenodo DOIs): "
                 + "; ".join(f"{p} -> {h}" for p, h in bad[:10]))
    print(f"pages written: {len(pages)} ({len(d['species_master'])} taxon pages) · version {VERSION['version']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
