"""Phytomedicine page and per-species section for build_site.py.

Reads data/processed/phytomedicine_profiles.csv, phytomedicine_abs_countries.csv and
phytomedicine_summary.json (written by scripts/build_phytomedicine.py). The evidence-pipeline
literature retrieval (d["ev"], from build_site.load_evidence) is shown here too: the former
Evidence page was merged into this one so that literature counts, registered studies and
compound counts for a taxon sit side by side.
"""
from __future__ import annotations

import html
from pathlib import Path

import atlas_lib as L

REPO = "https://github.com/subhadipban-lgtm/global-medicinal-plant-atlas"
STAGE_LABEL = {
    "clinical-study": "Registered clinical study",
    "distinctive-bioactive": "Distinctive bioactive compound",
    "bioactive": "Bioactive compound (common)",
    "chemistry-only": "Chemistry only",
    "no-compound-data": "No COCONUT compounds",
    "not-assessed": "Not assessed (genus-level)",
}
STAGE_NOTE = {
    "clinical-study": "ClinicalTrials.gov lists at least one study whose intervention names the taxon.",
    "distinctive-bioactive": "A compound reported from five or fewer species reaches pChEMBL ≥ 6 on a target.",
    "bioactive": "A compound reaches pChEMBL ≥ 6, but every such compound is widespread in plants.",
    "chemistry-only": "Compounds are reported, none with a potent ChEMBL measurement.",
    "no-compound-data": "COCONUT names no compound for the taxon.",
}
EVIDENCE_TIERS = ("traditional", "in vitro", "in vivo", "clinical", "review", "other")
TIER_BADGES = {"traditional": "warning", "in vitro": "info", "in vivo": "primary",
               "review": "secondary", "clinical": "success", "other": "dark"}
ALERT_LABEL = {"aristolochic_acid": "aristolochic acid",
               "unsaturated_pyrrolizidine": "1,2-unsaturated pyrrolizidine alkaloid",
               "cardiac_glycoside": "cardiac glycoside"}


def e(v) -> str:
    return html.escape("" if v is None else str(v), quote=True)


def n(v) -> str:
    try:
        return f"{int(float(v or 0)):,}"
    except (TypeError, ValueError):
        return "–"


def load() -> dict:
    p = L.PROCESSED / "phytomedicine_profiles.csv"
    if not p.exists():
        return {"by": {}, "profiles": [], "abs": [], "summary": None}
    profiles = L.read_csv(p)
    return {"by": {r["species_id"]: r for r in profiles}, "profiles": profiles,
            "abs": L.read_csv(L.PROCESSED / "phytomedicine_abs_countries.csv"),
            "summary": L.read_json(L.PROCESSED / "phytomedicine_summary.json")}


DISCOVERY_URL = "https://discovery.phytospectra.com/"


def industry_note(where: str) -> str:
    """Link to the PhytoSpectra Drug Discovery Engine (the commercial lead-sourcing service built on this atlas)."""
    contact = (L.read_json(L.ROOT / "version.json").get("industry_contact") or "").strip()
    mail = f' Enquiries: <a href="mailto:{e(contact)}">{e(contact)}</a>.' if contact else ""
    link = f'<a href="{DISCOVERY_URL}" target="_blank" rel="noopener">PhytoSpectra Drug Discovery Engine</a>'
    if where == "about":
        return (f'<h2 class="h5 section-title">Drug discovery</h2>'
                f'<p class="small">The {link} builds on this atlas for drug discovery and natural-product companies: for a target, '
                f'compound or therapeutic area it ranks plant sources with their active compounds, evidence, safety, Nagoya Protocol '
                f'access routes per country and supply risk. It is a separate subscription service; the atlas itself stays open.{mail}</p>')
    return (f'<div class="alert alert-light border small d-flex flex-wrap align-items-center gap-2" role="note">'
            f'<span><strong>Looking for lead compounds?</strong> The {link} ranks plant sources for a target, compound or therapeutic area, '
            f'with access-and-benefit-sharing routes and supply risk.{mail}</span>'
            f'<a class="btn btn-sm btn-success ms-auto" href="{DISCOVERY_URL}" target="_blank" rel="noopener">discovery.phytospectra.com →</a></div>')


def tier_badge(tier: str) -> str:
    return f'<span class="badge text-bg-{TIER_BADGES.get(tier, "dark")}">{e(tier)}</span>'


def compound_gap(r: dict) -> bool:
    """COCONUT names no compound, but the atlas pharmacology table has records for the taxon."""
    return int(r["n_compounds"] or 0) == 0 and int(r["n_atlas_pharmacology_records"] or 0) > 0


def compounds_cell(r: dict) -> str:
    if compound_gap(r):
        return (f'<span title="COCONUT names no compound; the atlas pharmacology table has '
                f'{n(r["n_atlas_pharmacology_records"])} records">0<sup>†</sup></span>')
    return n(r["n_compounds"])


def score_badge(v: str, top: int) -> str:
    if v in ("", "unknown"):
        return '<span class="badge text-bg-light border text-muted" title="No input to score">unknown</span>'
    k = int(v)
    cls = "text-bg-success" if k == top else "text-bg-primary" if k >= top - 1 and k > 0 else \
        "text-bg-info" if k > 0 else "text-bg-light border"
    return f'<span class="badge {cls}">{k}/{top}</span>'


CLASS_BADGE = {"high": "text-bg-success", "moderate": "text-bg-primary", "low": "text-bg-light border",
               "unknown": "text-bg-light border text-muted"}


def class_badge(c: str) -> str:
    return f'<span class="badge {CLASS_BADGE.get(c, "text-bg-light border")}">{e(c)}</span>'


def ivalue(v) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return -1


def taxon_link(r: dict) -> str:
    return f'<a class="taxon" href="species/{e(r["species_id"][3:])}.html">{e(r["accepted_name"])}</a>'


def stage_badge(stage: str) -> str:
    cls = {"clinical-study": "text-bg-success", "distinctive-bioactive": "text-bg-primary",
           "bioactive": "text-bg-info", "chemistry-only": "text-bg-light border",
           "no-compound-data": "text-bg-light border text-muted", "not-assessed": "text-bg-light border text-muted"}[stage]
    return f'<span class="badge {cls}" title="{e(STAGE_NOTE.get(stage, ""))}">{e(STAGE_LABEL[stage])}</span>'


def matrix_svg(summary: dict) -> str:
    stages = ["clinical-study", "distinctive-bioactive", "bioactive", "chemistry-only", "no-compound-data"]
    cols = ["0", "1", "2", "3+"]
    vals = {(s, k): summary["matrix"].get(f"{s}|{k}", 0) for s in stages for k in range(4)}
    vmax = max(vals.values()) or 1
    cw, ch, left, top = 92, 46, 236, 40
    w, h = left + cw * 4 + 10, top + ch * len(stages) + 52
    out = [f'<svg viewBox="0 0 {w} {h}" width="100%" style="max-width:{w}px" role="img" '
           'aria-label="Readiness matrix: taxa by discovery stage and number of supply-risk flags" '
           'font-family="system-ui, sans-serif" font-size="13">']
    out.append(f'<text x="{left + cw * 2}" y="16" text-anchor="middle" font-weight="600" fill="#1c2420">Supply-risk flags (lower bound)</text>')
    for j, c in enumerate(cols):
        out.append(f'<text x="{left + cw * j + cw / 2}" y="{top - 8}" text-anchor="middle" fill="#4a5550">{c}</text>')
    for i, s in enumerate(stages):
        y = top + ch * i
        out.append(f'<text x="{left - 10}" y="{y + ch / 2 + 4}" text-anchor="end" fill="#1c2420">{e(STAGE_LABEL[s])}</text>')
        for k in range(4):
            v = vals[(s, k)]
            a = 0.08 + 0.85 * (v / vmax) if v else 0
            fill = f"rgba(22,106,79,{a:.2f})" if v else "#f4f6f5"
            txt = "#ffffff" if a > 0.5 else "#1c2420"
            x = left + cw * k
            out.append(f'<rect x="{x + 2}" y="{y + 2}" width="{cw - 4}" height="{ch - 4}" rx="4" fill="{fill}">'
                       f'<title>{e(STAGE_LABEL[s])}, {cols[k]} flags: {v} taxa</title></rect>')
            out.append(f'<text x="{x + cw / 2}" y="{y + ch / 2 + 5}" text-anchor="middle" fill="{txt}" font-weight="600">{v if v else "·"}</text>')
    out.append(f'<text x="10" y="{h - 24}" fill="#4a5550" font-size="11.5">Top-left: strongest discovery signal with the fewest known supply risks.</text>')
    out.append(f'<text x="10" y="{h - 8}" fill="#4a5550" font-size="11.5">Unknown inputs are not counted as risks.</text>')
    out.append("</svg>")
    return "".join(out)


def _sort_key(r: dict):
    order = list(STAGE_LABEL)
    return (order.index(r["discovery_stage"]), -int(r["n_distinctive_bioactive"] or 0),
            -int(r["n_potent_targets"] or 0), r["accepted_name"])


def render(d: dict, page) -> str:
    pm = d["phyto"]
    s = pm["summary"]
    if not s:
        raise SystemExit("phytomedicine layer missing: run scripts/build_phytomedicine.py")
    prof = [r for r in pm["profiles"] if r["taxon_rank"] == "species"]
    ranked = sorted(prof, key=_sort_key)

    cards = "".join(
        f'<div class="col"><div class="card h-100"><div class="card-body"><strong class="h4">{n(v)}</strong>'
        f'<div>{label}</div><p class="small mb-0 text-muted">{note}</p></div></div></div>' for v, label, note in [
            (s["taxa_with_compounds"], f"of {s['taxa_screened']} taxa have compounds", f"{n(s['distinct_compounds'])} distinct structures in COCONUT."),
            (s["taxa_distinctive_bioactive"], "taxa with a distinctive bioactive", "Rare compound, pChEMBL ≥ 6 on a target."),
            (s["taxa_with_registered_studies"], "taxa named in registered studies", "ClinicalTrials.gov retrieval, not validated."),
            (s["taxa_with_alerts"], "taxa with a structural alert", "Aristolochic acid, unsaturated PA or cardiac glycoside."),
            (s["taxa_with_genome"], "taxa with a genome assembly", "Prerequisite for biosynthetic production.")])

    def disc_row(r):
        trials = n(r["n_registered_studies"]) if int(r["n_registered_studies"] or 0) else "–"
        return (f'<tr><td>{taxon_link(r)}</td><td>{stage_badge(r["discovery_stage"])}</td>'
                f'<td class="text-end">{compounds_cell(r)}</td><td class="text-end">{n(r["n_distinctive_bioactive"])}</td>'
                f'<td class="text-end">{n(r["n_bioactive"])}</td><td class="text-end">{n(r["n_potent_targets"])}</td>'
                f'<td class="text-end">{trials}</td></tr>')

    disc_head = ('<thead><tr><th>Taxon</th><th>Discovery stage</th><th class="text-end">Compounds</th>'
                 '<th class="text-end" title="Reported from ≤5 species and pChEMBL ≥ 6">Distinctive bioactive</th>'
                 '<th class="text-end" title="pChEMBL ≥ 6 on any target">Bioactive</th>'
                 '<th class="text-end">Potent targets</th><th class="text-end">Registered studies</th></tr></thead>')
    top_disc = "".join(disc_row(r) for r in ranked[:25])

    alert_rows = "".join(
        f'<tr><td>{taxon_link(r)}</td><td>{e("; ".join(ALERT_LABEL[a] for a in r["structural_alerts"].split(";") if a))}</td>'
        f'<td class="text-end">{n(r["n_alert_compounds"])}</td>'
        f'<td class="text-end">{n(r["livertox_sections"]) if int(r["livertox_sections"] or 0) else "–"}</td></tr>'
        for r in sorted(prof, key=lambda r: (-int(r["n_alert_compounds"] or 0), r["accepted_name"])) if r["structural_alerts"])
    livertox_only = sorted((r for r in prof if int(r["livertox_sections"] or 0) and not r["structural_alerts"]),
                           key=lambda r: (-int(r["livertox_sections"]), r["accepted_name"]))

    non_party = [c["country"] for c in pm["abs"] if c["nagoya_party"] != "True"]
    non_party_note = (f'{", ".join(non_party)} {"is" if len(non_party) == 1 else "are"} not a Party to the Nagoya Protocol; '
                      'access there follows national biodiversity law rather than a Nagoya-compliant permit, '
                      'which still has to be checked case by case.') if non_party else "All six basin countries are Parties."

    biotech = sorted((r for r in prof if int(r["genome_assemblies"] or 0)),
                     key=lambda r: (-int(r["n_distinctive_bioactive"] or 0), r["accepted_name"]))

    risky = sorted((r for r in prof if int(r["n_supply_risk_flags"] or 0) and r["discovery_stage"] in
                    ("clinical-study", "distinctive-bioactive", "bioactive")),
                   key=lambda r: (-int(r["n_supply_risk_flags"]), _sort_key(r)))
    risk_rows = "".join(
        f'<tr><td>{taxon_link(r)}</td><td>{stage_badge(r["discovery_stage"])}</td>'
        f'<td>{e(r["supply_risk_flags"].replace(";", "; "))}</td><td>{e(r["iucn_category"]) or "–"}</td></tr>' for r in risky)

    gaps = [r for r in prof if compound_gap(r)]
    gap_note = ("" if not gaps else
                f'<p class="small text-muted"><sup>†</sup> COCONUT names no compound for {len(gaps)} taxa that do have atlas pharmacology records: '
                + ", ".join(f'{taxon_link(r)} ({n(r["n_atlas_pharmacology_records"])})' for r in gaps)
                + '. This is a coverage or naming gap in COCONUT, not an absence of chemistry; see the species pages for the atlas records.</p>')

    lit_html = literature_section(d)

    # ---- traditional-knowledge signals
    def tk_row(r):
        ep = r["ethnopharm_mentions"]
        return (f'<tr><td>{taxon_link(r)}</td><td>{score_badge(r["ethnobotanical_convergence_score"], 3)}</td>'
                f'<td class="text-end">{e(r["convergence_countries"])}</td><td class="small">{e(r["convergent_use_category"]) or "–"}</td>'
                f'<td>{score_badge(r["ethnopharmacology_score"], 4)}</td>'
                f'<td class="text-end">{n(ep) if ep != "" else "–"}</td>'
                f'<td class="text-end">{n(r["ethnopharm_basin_mentions"]) if ep != "" else "–"}</td>'
                f'<td>{stage_badge(r["discovery_stage"])}</td></tr>')
    tk_head = ('<thead><tr><th>Taxon</th><th>Convergence</th><th class="text-end">Countries</th><th>Shared use</th>'
               '<th>Ethnopharmacology</th><th class="text-end">Mentions</th>'
               '<th class="text-end" title="Mentions that also name a basin country or people">…in the basin</th><th>Discovery stage</th></tr></thead>')
    tk_key = lambda r: (-(ivalue(r["ethnobotanical_convergence_score"]) + ivalue(r["ethnopharmacology_score"])),
                        -ivalue(r["ethnopharm_mentions"]), r["accepted_name"])
    tk_ranked = sorted(prof, key=tk_key)
    tk_top = [r for r in tk_ranked if ivalue(r["ethnobotanical_convergence_score"]) == 3 or ivalue(r["ethnopharmacology_score"]) == 4]
    tk_rows = "".join(tk_row(r) for r in tk_top)
    cc, ec = s.get("convergence_score_counts", {}), s.get("ethnopharmacology_score_counts", {})
    dist = lambda c, top: " · ".join(f"{k}{'' if k == 'unknown' else '/' + str(top)}: {n(v)}" for k, v in c.items())

    # ---- bioeconomy potential
    def bio_row(r):
        return (f'<tr><td>{taxon_link(r)}</td><td>{class_badge(r["bioeconomy_potential_class"])}</td>'
                f'<td>{score_badge(r["bioeconomy_potential_score"], 6)}</td></tr>')
    bio_head = '<thead><tr><th>Taxon</th><th>Class</th><th>Score</th></tr></thead>'
    bio_key = lambda r: (["high", "moderate", "low", "unknown"].index(r["bioeconomy_potential_class"]),
                         -ivalue(r["bioeconomy_potential_score"]), r["accepted_name"])
    bio_ranked = sorted(prof, key=bio_key)
    bio_high = "".join(bio_row(r) for r in bio_ranked if r["bioeconomy_potential_class"] == "high")
    bio_mod = [r for r in bio_ranked if r["bioeconomy_potential_class"] == "moderate"]
    bc = s.get("bioeconomy_class_counts", {})

    src = s["sources"]
    coco = src["coconut"]
    body = f'''
<main class="container-fluid px-3 px-lg-4 py-3">
  <h1 class="h4 mb-1">Discovery <span class="text-muted fw-normal">— lead potential, development security and sustainability</span></h1>
  <div class="alert alert-warning small" role="note"><strong>Screening layer, not therapeutic claims.</strong>
  Every number here is a database retrieval for the {n(s["taxa_screened"])} species-level taxa of the curated core
  (the taxa with full workbook profiles). Nothing on this page states that a plant
  or compound is effective or safe. “Not found” means not found in that source, not absent in nature. The 50-paper evidence audit has not passed.</div>

  {industry_note("phytomedicine")}
  <div class="row row-cols-2 row-cols-lg-5 g-3 mb-4">{cards}</div>

  <section id="readiness" class="mb-4">
    <h2 class="h5 section-title">Readiness matrix</h2>
    <p class="small">Each species-level taxon is placed by its <strong>discovery stage</strong> (rows, strongest first) and its number of
    <strong>supply-risk flags</strong> (columns): threatened on the IUCN Red List, CITES-listed, a destructive part used, or a high harvest-pressure proxy.
    Many inputs are still unknown (most taxa have no IUCN assessment and no CITES coding in the workbook), so the flag count is a lower bound.</p>
    {matrix_svg(s)}
  </section>

  <section id="discovery" class="mb-4">
    <h2 class="h5 section-title">1 · Drug discovery potential</h2>
    <p class="small">Compounds come from COCONUT, whose organism lists combine LOTUS, KNApSAcK, NPASS, CMAUP, TCM databases and others.
    Each compound is looked up in ChEMBL by InChIKey for measured potency and clinical phase. A compound reported from
    {s["parameters"]["distinctive_max_organisms"]} or fewer species is called <em>distinctive</em>. Widespread metabolites such as quercetin or
    ursolic acid are potent on many targets but say little about a particular plant, so they count as “bioactive” but never “distinctive”.</p>
    <div class="table-responsive"><table class="table table-sm table-atlas">{disc_head}<tbody>{top_disc}</tbody></table></div>
    <p class="small text-muted">Top 25 of {n(len(ranked))} species-level taxa. Compound lists, targets and pathways per taxon are held in the restricted evidence pipeline.</p>
    {gap_note}
  </section>

  {lit_html}

  <section id="traditional-knowledge" class="mb-4">
    <h2 class="h5 section-title">Traditional-knowledge signals</h2>
    <p class="small">Two scores, kept apart because they come from different evidence. Neither says a use works.</p>
    <ul class="small">
      <li><strong>Ethnobotanical convergence (0–3)</strong>, from the atlas ethnobotany table: +1 when at least 3 basin countries report the same
      use category, +1 at 5 or more, and +1 when a reported activity in the atlas pharmacology table addresses a traditional use (for example
      a diarrhoea remedy with an antidiarrhoeal or antimicrobial assay). <em>Caveat:</em> every use record comes from one compilation, so the
      countries are not independent informants; the score marks breadth of reported use, not independent confirmation. Distribution: {dist(cc, 3)}.</li>
      <li><strong>Ethnopharmacology literature (0–4)</strong>, from Europe PMC titles and abstracts naming the accepted name with an ethnopharmacology
      term (ethnobotany, ethnomedicine, traditional or folk medicine, traditional use): +1 each at 1, 10 and 50 such papers, +1 when at least 3 of them also
      name a basin country or people. A retrieval count; papers are not read or screened. Distribution: {dist(ec, 4)}.</li>
    </ul>
    <p class="small">Taxa at the top of either score ({n(len(tk_top))}):</p>
    <div class="table-responsive"><table class="table table-sm table-atlas">{tk_head}<tbody>{tk_rows or '<tr><td colspan="8" class="text-muted">None.</td></tr>'}</tbody></table></div>
  </section>

  <section id="security" class="mb-4">
    <h2 class="h5 section-title">2 · Development security</h2>
    <h3 class="h6 mt-3">Safety signals</h3>
    <p class="small">Structural alerts are substructure matches (RDKit SMARTS) on COCONUT structures for three classes with documented serious toxicity:
    aristolochic acids (nephrotoxic, carcinogenic), 1,2-unsaturated pyrrolizidine alkaloids (hepatotoxic) and cardiac glycosides (cardiotoxic).
    A match means the structure class is reported from the taxon; dose, plant part and preparation decide actual risk.
    Only compounds filed under the accepted name count (synonym-only links are noisier). A single-compound hit is often a database
    attribution error and should be checked before use. LiverTox counts are NCBI Bookshelf sections that name the taxon.</p>
    <div class="table-responsive"><table class="table table-sm table-atlas"><thead><tr><th>Taxon</th><th>Alert classes</th>
    <th class="text-end">Alert compounds</th><th class="text-end">LiverTox sections</th></tr></thead><tbody>{alert_rows or '<tr><td colspan="4" class="text-muted">No alerts.</td></tr>'}</tbody></table></div>
    <p class="small">A further {n(len(livertox_only))} taxa are named in LiverTox without a structural alert.</p>

    <h3 class="h6 mt-4">Legal access: Nagoya Protocol status</h3>
    <p class="small">Drug discovery from a genetic resource needs prior informed consent and mutually agreed terms in the provider country.
    {e(non_party_note)}</p>
    <p class="small">Country permit routes and focal points: see the <a href="https://absch.cbd.int" target="_blank" rel="noopener">ABS Clearing-House</a>.</p>

    <h3 class="h6 mt-4">Biosynthetic route readiness</h3>
    <p class="small">A sequenced genome and compounds in curated enzymatic reactions (Rhea) are the starting points for producing a compound
    in cell culture or a microbial host instead of harvesting the plant. {n(s["taxa_with_genome"])} taxa have an NCBI genome assembly;
    {n(s["taxa_with_rhea_compound"])} have at least one compound in a Rhea reaction.</p>
  </section>

  <section id="sustainability" class="mb-4">
    <h2 class="h5 section-title">3 · Sustainability of supply</h2>
    <p class="small">Taxa with a bioactive signal that also carry a supply-risk flag. Harvest pressure and hydrological risk are detailed on the <a href="sustainability.html">Sustainability</a> page.</p>
    <div class="table-responsive"><table class="table table-sm table-atlas"><thead><tr><th>Taxon</th><th>Discovery stage</th><th>Supply-risk flags</th><th>IUCN</th></tr></thead><tbody>{risk_rows or '<tr><td colspan="4" class="text-muted">None.</td></tr>'}</tbody></table></div>
  </section>

  <section id="bioeconomy-potential" class="mb-4">
    <h2 class="h5 section-title">4 · Bioeconomy potential</h2>
    <p class="small">A screening score of six opportunity points, one each for: <em>research or market interest</em> (10 or more ethnopharmacology papers,
    or a registered study); a <em>discovery signal</em> (registered study or distinctive bioactive compound); <em>convergent traditional use</em> (3 or more
    countries); <em>recorded trade</em> (a trade note in the workbook or CITES Appendix II); <em>cultivation feasible</em> (high or moderate in the
    cultivation screen); and a <em>genome available</em> for biotechnological production. Unknown inputs score 0, so the score is a lower bound.
    Constraints are listed, not subtracted: a structural alert or threatened status keeps a taxon out of the <em>high</em> class.</p>
    <p class="small">This is not the human-coded bioeconomy priority tier in the Data catalog, which stays <em>unknown</em> until value-chain,
    trade and livelihood evidence is coded. Classes: {" · ".join(f"{k} {n(v)}" for k, v in bc.items())}.</p>
    <div class="table-responsive"><table class="table table-sm table-atlas">{bio_head}<tbody>{bio_high or '<tr><td colspan="3" class="text-muted">No taxon in the high class.</td></tr>'}</tbody></table></div>
    <p class="small text-muted">{n(len(bio_mod))} taxa are in the moderate class.</p>
  </section>

  <section id="sources" class="mb-4">
    <details><summary class="h6" style="display:list-item">Sources, versions and licences</summary>
    <ul class="small mt-2">
      <li><a href="https://coconut.naturalproducts.net" target="_blank" rel="noopener">COCONUT</a> {e(coco.get("file"))} (CC BY 4.0), {n(coco.get("rows_scanned"))} compounds scanned; names matched on accepted name, WFO name and GBIF synonyms.
        COCONUT DOIs are per compound, not per plant–compound pair, so a link is a database attribution, not a verified isolation report.</li>
      <li><a href="https://www.ebi.ac.uk/chembl/" target="_blank" rel="noopener">ChEMBL</a> REST API (CC BY-SA 3.0): molecule by InChIKey, max_phase, activities with pChEMBL ≥ {s["parameters"]["potent_pchembl"]}.</li>
      <li><a href="https://clinicaltrials.gov" target="_blank" rel="noopener">ClinicalTrials.gov</a> API v2: intervention text search on the accepted name.</li>
      <li><a href="https://www.ncbi.nlm.nih.gov/books/NBK547852/" target="_blank" rel="noopener">LiverTox</a> via NCBI E-utilities.</li>
      <li><a href="https://www.rhea-db.org" target="_blank" rel="noopener">Rhea</a> (CC BY 4.0), {e(src["rhea_release"].replace(chr(10), " "))}.</li>
      <li><a href="https://www.ncbi.nlm.nih.gov/datasets/" target="_blank" rel="noopener">NCBI Datasets</a> genome reports, exact species name.</li>
      <li>CBD country treaty records and the <a href="https://absch.cbd.int" target="_blank" rel="noopener">ABS Clearing-House</a>, retrieved {e(src["abs_harvested"])}.</li>
      <li><a href="https://europepmc.org" target="_blank" rel="noopener">Europe PMC</a> REST search, title and abstract hit counts{(", retrieved " + e(src["ethnopharm_harvested"])) if src.get("ethnopharm_harvested") else ""}.</li>
      <li>IUCN, CITES, parts used, trade notes, harvest pressure, cultivation feasibility, traditional uses and pharmacology come from the atlas tables.</li>
    </ul>
    <p class="small">Rules and field definitions: <a href="{REPO}/blob/main/docs/phytomedicine_methods.md" target="_blank" rel="noopener">docs/phytomedicine_methods.md</a>.
    The underlying record-level tables (phytomedicine profiles, taxon–compound links, ABS country records) are held in the restricted
    Mekong Evidence Pipeline; only the headline figures above are published.</p>
    <p class="small text-muted">Added at record level in the restricted evidence pipeline, not yet in the figures above: Ayurvedic Pharmacopoeia of India
    and Thai Herbal Pharmacopoeia monograph uses and properties, and TCMID v2 indications and TCM properties.
    Planned additions: further TCM databases (HERB 2.0, SymMap, ETCM) once their licences are checked; CITES Trade Database volumes;
    UN Comtrade HS 1211 trade; WHO monographs; DNA barcode availability (BOLD); patent landscape (SureChEMBL, Lens.org).</p>
    </details>
  </section>
</main>
'''
    return page("Discovery — Global Medicinal Plant Atlas", body, "phytomedicine",
                "Drug discovery potential, development security and supply sustainability of Mekong medicinal plant taxa (screening layer).",
                "none.js", need=())


def literature_section(d: dict) -> str:
    """Evidence-pipeline literature retrieval for the pilot taxa, next to the database screen."""
    ev = d.get("ev") or {}
    if not ev.get("order"):
        return ""
    tot = ev["totals"]
    prof = d["phyto"]["by"]
    expanded = {t["species_id"]: t for t in (ev.get("expanded_retrieval") or {}).get("taxa", [])}
    ex_tot = (ev.get("expanded_retrieval") or {}).get("totals", {})
    rows = ""
    for sid in sorted(ev["order"], key=lambda x: -ev["summary"][x]["n_pubs"]):
        t = ev["summary"][sid]
        r = prof.get(sid, {})
        tiers = "".join(f'<td class="text-end">{n(t["tiers"].get(k, 0))}</td>' for k in EVIDENCE_TIERS)
        ex = expanded.get(sid)
        trials = int(r.get("n_registered_studies") or 0)
        rows += (f'<tr><td><a class="taxon" href="species/{e(sid[3:])}.html">{e(t["name"])}</a></td>'
                 f'<td class="text-end">{n(t["n_pubs"])}</td>{tiers}'
                 f'<td class="text-end">{n(ex["n_pubs"]) if ex else "–"}</td>'
                 f'<td class="text-end">{n(trials) if trials else "–"}</td>'
                 f'<td class="text-end">{n(t["n_compounds"])} <span class="text-muted small">({n(t["n_resolved"])})</span></td>'
                 f'<td class="text-end">{compounds_cell(r) if r else "–"}</td>'
                 f'<td>{stage_badge(r["discovery_stage"]) if r else "–"}</td></tr>')
    tier_heads = "".join(f'<th class="text-end">{tier_badge(k)}</th>' for k in EVIDENCE_TIERS)
    gms = ev.get("gms")
    gms_html = "" if not gms else (
        f'<p class="small"><strong>GMS deep-search register</strong> (Semantic Scholar retrieval and screening; kept separate from the pilot corpus): '
        f'{n(gms["papers"])} included papers, {n(gms["plants"])} plants extracted ({n(gms["wcvp"])} matched in WCVP), '
        f'{n(gms["molecule_rows"])} plant–molecule rows. Molecule and activity content is LLM-extracted from abstracts and treated as leads, not curated facts.</p>')
    ex_note = "" if not ex_tot else (
        f' A later <strong>expanded retrieval</strong> found {n(ex_tot.get("pubs"))} candidate species–publication rows '
        f'({n(ex_tot.get("unique_pubs"))} distinct publications; {n(ex_tot.get("needs_review"))} need classification review). '
        '<strong>It already contains the pilot rows, so the two columns must never be added together.</strong>')
    return f'''
  <section id="literature" class="mb-4">
    <h2 class="h5 section-title">Literature retrieval <span class="text-muted fw-normal">— evidence-pipeline pilot, {n(len(ev["order"]))} taxa</span></h2>
    <div class="alert alert-warning small" role="note">These are retrieval candidates. Species-specific claim support has not been assessed
    and the 50-paper stratified audit is incomplete. Tiers are machine-assigned by a keyword rubric (auto-rubric-v3-audit, provisional) and are never
    a measure of evidence strength.</div>
    <p class="small">For the {n(len(ev["order"]))} taxa with the most compiled pharmacology records, candidate publications were retrieved from Europe PMC,
    OpenAlex, Crossref and DOAJ (generated {e(ev.get("generated") or "n/a")}). The <strong>pilot</strong> holds {n(tot["pubs"])} tier-mapped records
    ({n(tot.get("unique_pubs"))} unique publications after deduplication by DOI, then PMID, then normalised title).{ex_note}</p>
    <p class="small">The columns answer different questions, which is why they disagree. A <em>clinical</em> paper is one whose title or abstract the rubric
    tags as clinical. A <em>registered study</em> is a ClinicalTrials.gov record whose intervention names the plant, often a multi-ingredient product.
    <em>Seeded</em> compounds are the few named in the atlas pharmacology records (in brackets: with a PubChem structure). <em>COCONUT</em> compounds
    are every structure the natural-product databases attribute to the taxon.</p>
    <div class="table-responsive"><table class="table table-sm table-atlas"><thead><tr><th>Taxon</th>
    <th class="text-end">Pilot records</th>{tier_heads}
    <th class="text-end" title="Superset of the pilot records">Expanded retrieval</th>
    <th class="text-end">Registered studies</th><th class="text-end">Seeded compounds</th>
    <th class="text-end">COCONUT compounds</th><th>Discovery stage</th></tr></thead><tbody>{rows}</tbody></table></div>
    {gms_html}
    <p class="small text-muted">Full publication and compound records (with abstracts and classification details) are held in the restricted
    evidence-pipeline repository and are available from the authors on request; only these aggregate counts are published here.</p>
  </section>'''


def species_section(d: dict, sid: str) -> str:
    r = d["phyto"]["by"].get(sid)
    if not r:
        return ""
    head = '<details class="mt-3" open><summary class="h5 section-title" style="display:list-item">Discovery</summary>'
    if r["taxon_rank"] != "species":
        return head + '<p class="small text-muted mb-0">Not screened: the atlas entry names only a genus.</p></details>'
    alerts = "; ".join(ALERT_LABEL[a] for a in r["structural_alerts"].split(";") if a) or "none found"
    compounds = n(r["n_compounds"])
    if compound_gap(r):
        compounds = (f'0 <span class="small">COCONUT names none, but the atlas pharmacology table above has '
                     f'{n(r["n_atlas_pharmacology_records"])} records: a database coverage or naming gap, not an absence of chemistry.</span>')
    rows = [
        ("Discovery stage", stage_badge(r["discovery_stage"])),
        ("Compounds (COCONUT)", compounds),
        ("Bioactive / distinctive bioactive", f'{n(r["n_bioactive"])} / {n(r["n_distinctive_bioactive"])} '
                                              f'<span class="text-muted small">({n(r["n_potent_targets"])} potent ChEMBL targets)</span>'),
        ("Clinical-phase compounds", n(r["n_clinical_compounds"])),
        ("Registered studies", n(r["n_registered_studies"])),
    ]
    ev = (d.get("ev") or {}).get("summary", {}).get(sid)
    if ev:
        chips = " ".join(f'{tier_badge(t)} {n(ev["tiers"].get(t, 0))}' for t in EVIDENCE_TIERS if ev["tiers"].get(t))
        ex = next((t for t in ((d["ev"].get("expanded_retrieval") or {}).get("taxa", [])) if t["species_id"] == sid), None)
        ex_txt = (f'<br><span class="text-muted small">Expanded retrieval: {n(ex["n_pubs"])} candidate rows '
                  '(includes the pilot records; do not add the two).</span>') if ex else ""
        rows += [
            ("Literature retrieval (pilot)", f'{n(ev["n_pubs"])} records, machine-tiered: {chips}{ex_txt}'),
            ("Seeded compounds", f'{n(ev["n_compounds"])} from the atlas pharmacology records '
                                 f'<span class="text-muted small">({n(ev["n_resolved"])} with a PubChem structure)</span>'),
        ]
    ep = r["ethnopharm_mentions"]
    cc = r["convergence_countries"]
    if cc == "unknown":
        conv_txt = ' <span class="small text-muted">no atlas use record</span>'
    elif cc == "0":
        conv_txt = ' <span class="small text-muted">use records name no basin country for a comparable category</span>'
    else:
        conv_txt = f' <span class="small">{e(cc)} countries share a use category</span>'
    rows += [
        ("Ethnobotanical convergence", score_badge(r["ethnobotanical_convergence_score"], 3) + conv_txt),
        ("Ethnopharmacology literature", score_badge(r["ethnopharmacology_score"], 4) + (
            f' <span class="small">{n(ep)} Europe PMC papers with an ethnopharmacology term ({n(r["ethnopharm_basin_mentions"])} naming a basin country) · '
            f'{n(r["j_ethnopharmacol_papers"])} in J. Ethnopharmacol. · {n(r["epmc_mentions"])} papers in all</span>' if ep != "" else "")),
        ("Bioeconomy potential", class_badge(r["bioeconomy_potential_class"]) + " " + score_badge(r["bioeconomy_potential_score"], 6)),
        ("Structural alerts", e(alerts)),
        ("LiverTox sections", n(r["livertox_sections"])),
        ("Genome / Rhea compounds", f'{n(r["genome_assemblies"])} assemblies {e(r["best_assembly_level"])} · {n(r["n_rhea_compounds"])} Rhea compounds'),
        ("Nagoya status of range", f'Party: {e(r["nagoya_party_countries"]) or "–"} · not a Party: {e(r["non_party_countries"]) or "–"}'),
        ("Supply-risk flags", (e(r["supply_risk_flags"].replace(";", "; ")) or "none found")
         + (f' <span class="text-muted small">(unknown: {e(r["supply_risk_unknown_inputs"])})</span>' if r["supply_risk_unknown_inputs"] else "")),
        ("Substitute congeners", n(r["n_substitute_congeners"])),
    ]
    trs = "".join(f'<tr><th scope="row" class="text-nowrap">{k}</th><td>{v}</td></tr>' for k, v in rows)
    lit_note = (' Literature counts are retrieval candidates with machine-assigned tiers, not assessed claim support; '
                'full records are available from the authors on request.') if ev else ""
    return (head + '<p class="small text-muted">Database and literature retrieval for screening, not a claim of efficacy or safety.'
            f'{lit_note} See the <a href="phytomedicine.html">Discovery</a> page for the rules'
            + (' and the <a href="phytomedicine.html#literature">literature table</a>' if ev else "") + '.</p>'
            f'<div class="table-responsive"><table class="table table-sm table-atlas"><tbody>{trs}</tbody></table></div></details>')
