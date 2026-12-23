#!/usr/bin/env bash
# Build the Global Medicinal Plant Atlas from the raw inputs.
#
#   ./build.sh                 rebuild everything that does not need the network
#   ./build.sh --with-harvest  also re-run the network harvests (GBIF, references, photos, WFO)
#   ./build.sh --site-only     only regenerate the site pages from the current processed tables
#
# Record-level tables come from the private evidence pipeline (ENGINE_DIR, default
# ../mekong-evidence-engine); scripts/link_detail.py links them into data/processed first.
#
# Steps, in order (each is a script under scripts/):
#   harvest (optional)  harvest_gbif_backbone.py, harvest_gbif_occurrences.py, fetch_baselayers.py,
#                       fetch_photos.py, resolve_references_crossref.py, harvest_phytomedicine.py, fetch_wfo.R
#   build               build_tables.py -> build_dictionary.py -> grade_evidence.py -> build_dwc.py
#                       -> build_bioeconomy.py -> build_phytomedicine.py -> build_geo.py -> build_site.py
#   check               qa_checks.py (gates 1,2,7,8 and those needing no browser), browser_checks.js
set -euo pipefail
cd "$(dirname "$0")"

PYTHON="${PYTHON:-python3}"
command -v "$PYTHON" >/dev/null || { echo "python not found; set PYTHON=..." >&2; exit 1; }
run() { echo; echo "== $* =="; "$@"; }

WITH_HARVEST=0
SITE_ONLY=0
for arg in "$@"; do
  case "$arg" in
    --with-harvest) WITH_HARVEST=1 ;;
    --site-only) SITE_ONLY=1 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done

run "$PYTHON" scripts/link_detail.py
if [[ $SITE_ONLY -eq 0 ]]; then
  if [[ $WITH_HARVEST -eq 1 ]]; then
    run "$PYTHON" scripts/harvest_gbif_backbone.py
    run "$PYTHON" scripts/harvest_gbif_occurrences.py
    run "$PYTHON" scripts/fetch_baselayers.py
    run bash scripts/vendor_assets.sh
    run "$PYTHON" scripts/fetch_photos.py
    run "$PYTHON" scripts/resolve_references_crossref.py
    run "$PYTHON" scripts/harvest_phytomedicine.py all
    if command -v Rscript >/dev/null; then run Rscript scripts/fetch_wfo.R; else echo "Rscript not found: skipping the World Flora Online match (data/raw/wfo_match.csv is reused)"; fi
  fi
  run "$PYTHON" scripts/build_tables.py
  run "$PYTHON" scripts/merge_manual_uses.py
  run "$PYTHON" scripts/add_source_taxa.py
  run "$PYTHON" scripts/build_dictionary.py
  run "$PYTHON" scripts/grade_evidence.py
  run "$PYTHON" scripts/build_evidence_manifest.py
  run "$PYTHON" scripts/build_contract_manifest.py
  run "$PYTHON" scripts/build_provenance.py
  run "$PYTHON" scripts/build_dwc.py
  run "$PYTHON" scripts/build_bioeconomy.py
  run "$PYTHON" scripts/build_phytomedicine.py
  run "$PYTHON" scripts/build_geo.py
  if [ -f data/raw/shrestha2025/data.csv ]; then run "$PYTHON" scripts/macroecology.py; else echo "error: data/raw/shrestha2025/data.csv missing (Shrestha et al. 2025 deposit, Zenodo 14765689) — the macroecology scatter must not ship as a placeholder" >&2; exit 1; fi
  if [ -f data/raw/wcvp/wcvp_names.csv ]; then run "$PYTHON" scripts/wcvp_match.py; else echo "skipping WCVP matching: data/raw/wcvp/wcvp_names.csv missing"; fi
  if [ -f data/raw/ne_admin1/ne_10m_admin_1_states_provinces.shp ]; then run "$PYTHON" scripts/macroecology_layers.py; else echo "skipping macroecology layers: Natural Earth admin-1 missing"; fi
  if [ -f data/raw/admin1_vascular.json ]; then run "$PYTHON" scripts/internal_coldspots.py; else echo "skipping internal coldspots: data/raw/admin1_vascular.json missing (run scripts/harvest_admin1_vascular.py)"; fi
fi
if [[ $SITE_ONLY -eq 1 ]]; then
  $PYTHON scripts/build_evidence_manifest.py --manifest || exit 1
  $PYTHON scripts/build_contract_manifest.py || exit 1
  run "$PYTHON" scripts/build_publications_release.py
  $PYTHON scripts/build_bioeconomy.py || exit 1
  $PYTHON scripts/build_phytomedicine.py || exit 1
fi
# The iNaturalist photo cache is gitignored. A checkout without it would rebuild every
# species page without its photo, so reconstruct the cache from the committed pages first.
if [ ! -f data/raw/inat_photos.json ] && git rev-parse --git-dir >/dev/null 2>&1; then
  run "$PYTHON" scripts/rebuild_photo_cache.py --ref HEAD
fi
run $PYTHON scripts/build_global_analyses.py
if [ -f data/raw/comtrade/bilateral_trade_unit_values.csv ]; then run "$PYTHON" scripts/build_trade_network.py; else echo "skipping trade network: data/raw/comtrade/bilateral_trade_unit_values.csv missing"; fi
run "$PYTHON" scripts/build_site.py
run "$PYTHON" scripts/qa_checks.py
if command -v node >/dev/null; then run node scripts/browser_checks.js; run "$PYTHON" scripts/qa_checks.py; else echo "node not found: skipping the browser checks"; fi

echo
echo "Site written to web/. Serve it locally with:"
echo "  python3 -m http.server -d web 8000"
echo "then open http://127.0.0.1:8000/"
