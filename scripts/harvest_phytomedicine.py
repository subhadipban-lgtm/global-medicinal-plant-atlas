#!/usr/bin/env python3
"""Harvest the inputs of the phytomedicine screening layer into data/raw/phytomedicine/.

Every step writes a cache file; scripts/build_phytomedicine.py reads only those caches, so the
site build needs no network. Run one step or all of them:

  python3 scripts/harvest_phytomedicine.py all
  python3 scripts/harvest_phytomedicine.py coconut chembl ctgov livertox rhea genomes abs ethnopharm

Steps and sources
  coconut   COCONUT 10-2025 full CSV (CC BY 4.0; local copy, path in $COCONUT_CSV) -> every
            compound whose `organisms` list names an atlas taxon (accepted name or GBIF
            synonym), plus congeners in the same genera (for the substitution screen).
  chembl    ChEMBL REST API (CC BY-SA 3.0): molecule record by InChIKey -> max_phase, and the
            number of distinct targets with a pChEMBL value >= 6.
  ctgov     ClinicalTrials.gov API v2: studies whose intervention names the accepted name.
  livertox  NCBI E-utilities, Bookshelf (LiverTox, NBK547852): does a LiverTox chapter name the taxon.
  rhea      Rhea release TSV (CC BY 4.0) rhea-chebi-smiles.tsv -> InChIKeys of every compound
            in a curated enzymatic reaction.
  genomes   NCBI Datasets API v2: genome assemblies for the taxon.
  abs       ABS Clearing-House (CBD) country profiles: Nagoya Protocol party status for the six
            basin countries.
  ethnopharm Europe PMC REST: title/abstract hit counts for the quoted accepted name, alone, with
            ethnopharmacology terms, with those terms and a basin-country term, and in the
            Journal of Ethnopharmacology.

Nothing here is a claim of efficacy or safety; it is a retrieval for screening.
"""
from __future__ import annotations

import csv
import io
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import atlas_lib as L  # noqa: E402

OUT = L.RAW / "phytomedicine"
UA = "global-medicinal-plant-atlas/0.9 (research build; phytomedicine screening)"
# Local copy of the COCONUT full CSV; point $COCONUT_CSV at it (storage location not recorded here).
COCONUT_DEFAULT = L.RAW / "coconut_csv-10-2025.csv"
COCONUT_KEEP = ["identifier", "standard_inchi_key", "name", "canonical_smiles", "molecular_weight",
                "alogp", "qed_drug_likeliness", "np_likeness", "lipinski_rule_of_five_violations",
                "np_classifier_pathway", "np_classifier_superclass", "np_classifier_class",
                "collections"]


# ------------------------------------------------------------------ helpers
def get(url: str, *, accept: str = "application/json", tries: int = 4, timeout: int = 60) -> bytes:
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise
            if attempt == tries - 1:
                raise
        except (urllib.error.URLError, TimeoutError):
            if attempt == tries - 1:
                raise
        time.sleep(2 * (attempt + 1))
    raise RuntimeError("unreachable")


def get_json(url: str, **kw) -> dict:
    return json.loads(get(url, **kw))


def load_cache(name: str) -> dict:
    p = OUT / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def save_cache(name: str, obj) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / name).write_text(json.dumps(obj, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")


def taxa() -> list[dict]:
    return L.read_csv(L.PROCESSED / "species_master.csv")


def name_keys(t: dict) -> set[str]:
    """Join keys for a species-level taxon: accepted name, WFO name and GBIF synonyms."""
    keys = {L.normalize_species(t["accepted_name"]), L.normalize_species(t.get("wfo_accepted_name"))}
    for syn in json.loads(t.get("synonyms") or "[]"):
        keys.add(L.normalize_species(syn))
    return {k for k in keys if k and " " in k}


# ------------------------------------------------------------------ steps
def step_coconut() -> None:
    path = Path(os.environ.get("COCONUT_CSV", COCONUT_DEFAULT))
    if not path.exists():
        if (OUT / "coconut_atlas.csv").exists():
            print(f"coconut: {path} not found; keeping the existing cache (set COCONUT_CSV to refresh)")
            return
        sys.exit(f"COCONUT CSV not found: {path} (set COCONUT_CSV)")
    species = [t for t in taxa() if t["taxon_rank"] == "species"]
    key_to_sid: dict[str, set[str]] = {}
    for t in species:
        for k in name_keys(t):
            key_to_sid.setdefault(k, set()).add(t["species_id"])
    atlas_genera = {t["genus"].lower() for t in species}
    csv.field_size_limit(10**9)
    atlas_rows, congener_rows, scanned = [], [], 0
    with path.open(encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            scanned += 1
            orgs = row.get("organisms") or ""
            if not orgs:
                continue
            seen_cong: set[str] = set()
            matched: dict[str, list[str]] = {}
            n_org = len({L.normalize_species(o) for o in orgs.split("|") if L.normalize_species(o)})
            for org in orgs.split("|"):
                k = L.normalize_species(org)
                if not k or " " not in k:
                    continue
                for sid in key_to_sid.get(k, ()):
                    if org.strip() not in matched.setdefault(sid, []):
                        matched[sid].append(org.strip())
                if k not in key_to_sid and k.split()[0] in atlas_genera and k not in seen_cong:
                    seen_cong.add(k)
                    congener_rows.append({"congener": k, "standard_inchi_key": row["standard_inchi_key"]})
            for sid, names in matched.items():
                atlas_rows.append({"species_id": sid, "organism_verbatim": "|".join(names), "n_organisms": n_org,
                                   **{c: row.get(c, "") for c in COCONUT_KEEP}})
    OUT.mkdir(parents=True, exist_ok=True)
    for name, rows, cols in (("coconut_atlas.csv", atlas_rows, ["species_id", "organism_verbatim", "n_organisms"] + COCONUT_KEEP),
                             ("coconut_congeners.csv", congener_rows, ["congener", "standard_inchi_key"])):
        with (OUT / name).open("w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=cols)
            w.writeheader()
            w.writerows(rows)
    save_cache("coconut_meta.json", {"file": path.name, "bytes": path.stat().st_size, "rows_scanned": scanned,
                                     "atlas_links": len(atlas_rows), "congener_links": len(congener_rows),
                                     "harvested": time.strftime("%Y-%m-%d")})
    print(f"coconut: scanned {scanned:,} compounds -> {len(atlas_rows):,} atlas taxon-compound links, "
          f"{len(congener_rows):,} congener links")


def atlas_inchikeys() -> list[str]:
    rows = L.read_csv(OUT / "coconut_atlas.csv")
    return sorted({r["standard_inchi_key"] for r in rows if r["standard_inchi_key"]})


def step_chembl() -> None:
    from concurrent.futures import ThreadPoolExecutor
    base = "https://www.ebi.ac.uk/chembl/api/data"
    cache = load_cache("chembl.json")
    todo = [k for k in atlas_inchikeys() if k not in cache]
    print(f"chembl: {len(todo):,} InChIKeys to look up ({len(cache):,} cached)", flush=True)

    def molecules(chunk: list[str]) -> dict:
        url = (f"{base}/molecule.json?molecule_structures__standard_inchi_key__in={','.join(chunk)}"
               f"&only=molecule_chembl_id,max_phase,pref_name,molecule_structures&limit=100")
        found = {}
        for m in get_json(url, timeout=120).get("molecules", []):
            ik = (m.get("molecule_structures") or {}).get("standard_inchi_key")
            if ik:
                found[ik] = {"chembl_id": m["molecule_chembl_id"], "max_phase": m.get("max_phase"),
                             "pref_name": m.get("pref_name")}
        return {k: found.get(k, {"chembl_id": None}) for k in chunk}

    chunks = [todo[i:i + 40] for i in range(0, len(todo), 40)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        for j, res in enumerate(pool.map(molecules, chunks)):
            cache.update(res)
            if j % 25 == 0:
                save_cache("chembl.json", cache)
                print(f"  molecules {min((j + 1) * 40, len(todo)):,}/{len(todo):,}", flush=True)
    save_cache("chembl.json", cache)

    # potent targets: distinct targets with pChEMBL >= 6 per molecule
    by_mol = {v["chembl_id"]: k for k, v in cache.items() if v.get("chembl_id")}
    mols = sorted(m for m, k in by_mol.items() if "potent_targets" not in cache[k])
    print(f"chembl: {len(mols):,} molecules need activity counts", flush=True)

    def activities(chunk: list[str]) -> dict:
        targets: dict[str, set] = {m: set() for m in chunk}
        url = (f"{base}/activity.json?molecule_chembl_id__in={','.join(chunk)}&pchembl_value__gte=6"
               f"&only=molecule_chembl_id,target_chembl_id&limit=1000")
        while url:
            page = get_json(url, timeout=180)
            for a in page.get("activities", []):
                if a.get("target_chembl_id") and a.get("molecule_chembl_id") in targets:
                    targets[a["molecule_chembl_id"]].add(a["target_chembl_id"])
            nxt = (page.get("page_meta") or {}).get("next")
            url = ("https://www.ebi.ac.uk" + nxt) if nxt else None
        return {m: sorted(t) for m, t in targets.items()}

    chunks = [mols[i:i + 20] for i in range(0, len(mols), 20)]
    with ThreadPoolExecutor(max_workers=6) as pool:
        for j, res in enumerate(pool.map(activities, chunks)):
            for mol, targets in res.items():
                cache[by_mol[mol]]["potent_targets"] = targets
            if j % 25 == 0:
                save_cache("chembl.json", cache)
                print(f"  activities {min((j + 1) * 20, len(mols)):,}/{len(mols):,}", flush=True)
    save_cache("chembl.json", cache)


def step_ctgov() -> None:
    cache = load_cache("ctgov.json")
    for t in taxa():
        sid, name = t["species_id"], t["accepted_name"]
        if sid in cache or t["taxon_rank"] != "species":
            continue
        q = urllib.parse.urlencode({"query.intr": f'"{name}"', "pageSize": 100, "countTotal": "true",
                                    "fields": "NCTId,BriefTitle,Phase,OverallStatus,StartDate"})
        data = get_json(f"https://clinicaltrials.gov/api/v2/studies?{q}")
        studies = []
        for s in data.get("studies", []):
            ps = s.get("protocolSection", {})
            studies.append({"nct": ps.get("identificationModule", {}).get("nctId"),
                            "title": ps.get("identificationModule", {}).get("briefTitle"),
                            "phases": ps.get("designModule", {}).get("phases", []),
                            "status": ps.get("statusModule", {}).get("overallStatus")})
        cache[sid] = {"query": name, "total": data.get("totalCount", len(studies)), "studies": studies}
        save_cache("ctgov.json", cache)
        time.sleep(0.2)
    print(f"ctgov: {sum(1 for v in cache.values() if v['total']):,} taxa with at least one registered study")


def step_livertox() -> None:
    cache = load_cache("livertox.json")
    eutils = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
    for t in taxa():
        sid = t["species_id"]
        if sid in cache or t["taxon_rank"] != "species":
            continue
        term = f'"{t["accepted_name"]}"[All Fields] AND livertox[book]'
        data = get_json(f"{eutils}?{urllib.parse.urlencode({'db': 'books', 'term': term, 'retmode': 'json'})}")
        res = data.get("esearchresult", {})
        ids = res.get("idlist", [])
        titles = []
        if ids:
            summ = get_json(f"https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?db=books&id={','.join(ids[:20])}&retmode=json")
            titles = [summ["result"][i].get("title", "") for i in summ.get("result", {}).get("uids", [])]
            time.sleep(0.35)
        cache[sid] = {"term": term, "count": int(res.get("count", 0)), "ids": ids, "titles": titles}
        save_cache("livertox.json", cache)
        time.sleep(0.35)
    print(f"livertox: {sum(1 for v in cache.values() if v['count']):,} taxa named in LiverTox")


def step_rhea() -> None:
    from rdkit import Chem, RDLogger
    RDLogger.DisableLog("rdApp.*")
    url = "https://ftp.expasy.org/databases/rhea/tsv/rhea-chebi-smiles.tsv"
    text = get(url, accept="text/plain", timeout=180).decode("utf-8")
    keys = set()
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        mol = Chem.MolFromSmiles(parts[1])
        if mol is not None:
            keys.add(Chem.MolToInchiKey(mol))
    release = get("https://ftp.expasy.org/databases/rhea/rhea-release.properties", accept="text/plain").decode()
    save_cache("rhea.json", {"release": release.strip(), "inchikeys": sorted(keys),
                             "harvested": time.strftime("%Y-%m-%d")})
    print(f"rhea: {len(keys):,} InChIKeys")


def step_genomes() -> None:
    cache = load_cache("genomes.json")
    for t in taxa():
        sid = t["species_id"]
        if sid in cache or t["taxon_rank"] != "species":
            continue
        name = urllib.parse.quote(t["accepted_name"])
        url = f"https://api.ncbi.nlm.nih.gov/datasets/v2/genome/taxon/{name}/dataset_report?page_size=20&filters.exclude_atypical=false"
        try:
            data = get_json(url)
        except urllib.error.HTTPError as exc:
            data = {"error": exc.code}
        reports = data.get("reports", []) or []
        exact = [r for r in reports
                 if L.normalize_species((r.get("organism") or {}).get("organism_name")) == L.normalize_species(t["accepted_name"])]
        cache[sid] = {"total_count": data.get("total_count", 0),
                      "assemblies": [{"accession": r.get("accession"),
                                      "level": (r.get("assembly_info") or {}).get("assembly_level"),
                                      "organism": (r.get("organism") or {}).get("organism_name")} for r in exact]}
        save_cache("genomes.json", cache)
        time.sleep(0.35)
    print(f"genomes: {sum(1 for v in cache.values() if v['assemblies']):,} taxa with an assembly")


def step_abs() -> None:
    """Nagoya Protocol party status for the six basin countries, from the CBD country API."""
    out = {}
    for iso in L.BASIN_COUNTRIES:
        data = get_json(f"https://api.cbd.int/api/v2015/countries/{iso.lower()}")
        treaties = data.get("treaties", {})
        nagoya = treaties.get("XXVII8b") or {}
        out[iso] = {"country": L.COUNTRY_NAMES[iso], "nagoya_party": nagoya.get("party"),
                    "instrument": nagoya.get("instrument"), "signature": nagoya.get("signature"),
                    "absch_profile": f"https://absch.cbd.int/en/countries/{iso}"}
    save_cache("abs.json", {"harvested": time.strftime("%Y-%m-%d"), "countries": out})
    print("abs:", {k: bool(v["nagoya_party"]) for k, v in out.items()})

EPMC = "https://www.ebi.ac.uk/europepmc/webservices/rest/search?"
ETHNO_TERMS = ('(ethnopharmacolog* OR ethnobotan* OR ethnomedic* OR "traditional medicine" OR "traditional use" '
               'OR "traditional uses" OR "folk medicine" OR "indigenous medicine" OR "medicinal plants used")')
BASIN_TERMS = "(Thailand OR Thai OR Laos OR Lao OR Cambodia OR Khmer OR Vietnam OR Vietnamese OR Myanmar OR Burma OR Yunnan OR Mekong)"


def epmc_count(query: str) -> int:
    return int(get_json(EPMC + urllib.parse.urlencode(
        {"query": query, "format": "json", "pageSize": 1, "resultType": "lite"}))["hitCount"])


def step_ethnopharm() -> None:
    """Europe PMC hit counts per species-level taxon (title and abstract, accepted name only)."""
    from concurrent.futures import ThreadPoolExecutor
    cache = load_cache("ethnopharm.json").get("taxa", {})
    todo = [t for t in taxa() if t["taxon_rank"] == "species" and t["species_id"] not in cache]

    def one(t):
        q = f'TITLE_ABS:"{t["accepted_name"]}"'
        return t["species_id"], {
            "name": t["accepted_name"],
            "all": epmc_count(q),
            "ethno": epmc_count(f"({q}) AND (TITLE_ABS:{ETHNO_TERMS})"),
            "ethno_basin": epmc_count(f"({q}) AND (TITLE_ABS:{ETHNO_TERMS}) AND (TITLE_ABS:{BASIN_TERMS})"),
            "j_ethnopharmacol": epmc_count(f'({q}) AND JOURNAL:"J Ethnopharmacol"'),
        }

    with ThreadPoolExecutor(max_workers=6) as pool:
        for i, (sid, rec) in enumerate(pool.map(one, todo), 1):
            cache[sid] = rec
            if i % 50 == 0:
                print(f"ethnopharm: {i}/{len(todo)}")
    save_cache("ethnopharm.json", {"harvested": time.strftime("%Y-%m-%d"), "ethno_terms": ETHNO_TERMS,
                                   "basin_terms": BASIN_TERMS, "taxa": cache})
    print(f"ethnopharm: {len(cache)} taxa; {sum(1 for v in cache.values() if v['ethno'])} with an ethnopharmacology mention")


STEPS = {"coconut": step_coconut, "chembl": step_chembl, "ctgov": step_ctgov, "livertox": step_livertox,
         "rhea": step_rhea, "genomes": step_genomes, "abs": step_abs,
         "ethnopharm": step_ethnopharm}


def main(argv: list[str]) -> int:
    names = list(STEPS) if not argv or argv == ["all"] else argv
    for name in names:
        if name not in STEPS:
            sys.exit(f"unknown step {name}; choose from {', '.join(STEPS)}")
        print(f"== {name} ==")
        STEPS[name]()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
