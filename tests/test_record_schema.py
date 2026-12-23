import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import record_schema as R  # noqa: E402

SPECIES = [{"species_id": "sp_eclipta_prostrata"}]
REFS = [{"source_id": "src_example"}]
PROV = {"source_id": "src_example", "source_licence": "CC BY 4.0", "evidence_grade": "A",
        "extraction": "manual", "review_status": "double-reviewed", "extracted_on": "2026-12-23", "notes": ""}


def row(fields, **values):
    out = {f[0]: "" for f in fields}
    out.update(PROV)
    out.update(values)
    return out


def check(name, r):
    return R.validate({name: [r], "species_master.csv": SPECIES, "references.csv": REFS})


class RecordSchema(unittest.TestCase):
    def test_categories_match_build(self):
        import build_phytomedicine as bp
        built = set(bp.USE_KEYWORDS) | set(bp.ACTIVITY_KEYWORDS)
        self.assertTrue(built <= set(R.THERAPEUTIC_CATEGORIES), built - set(R.THERAPEUTIC_CATEGORIES))

    def test_field_names_unique(self):
        for name, (_, _, fields) in R.RECORD_TABLES.items():
            names = [f[0] for f in fields]
            self.assertEqual(len(names), len(set(names)), name)

    def test_valid_activity_record(self):
        r = row(R.ACTIVITY_RECORDS, activity_id="act_eclipta_prostrata_1", species_id="sp_eclipta_prostrata",
                test_material="crude extract", plant_parts="aerial parts", evidence_level_basis="rule", activity_category="metabolic",
                evidence_level="L2 in vivo, animal", outcome="active", potency_type="", n_subjects="24")
        self.assertEqual(check("activity_records.csv", r), [])

    def test_bad_evidence_level_rejected(self):
        r = row(R.ACTIVITY_RECORDS, activity_id="act_eclipta_prostrata_1", species_id="sp_eclipta_prostrata",
                test_material="crude extract", plant_parts="leaf", activity_category="metabolic",
                evidence_level="in vivo", outcome="active")
        self.assertTrue(any("evidence_level" in p for p in check("activity_records.csv", r)))

    def test_compound_report_methods_and_inchikey(self):
        ok = row(R.COMPOUND_REPORTS, report_id="cmp_eclipta_prostrata_1", species_id="sp_eclipta_prostrata",
                 inchikey="XEHFSYYAGCUKEN-UHFFFAOYSA-N", claim_type="analytical report",
                 analytical_methods="LC-MS/MS; NMR 2D", identification_level="1", plant_parts="leaf",
                 sample_country="TH", sample_origin="wild", database="")
        self.assertEqual(check("compound_reports.csv", ok), [])
        bad = dict(ok, analytical_methods="LCMS", inchikey="not-a-key")
        problems = check("compound_reports.csv", bad)
        self.assertTrue(any("analytical_methods" in p for p in problems))
        self.assertTrue(any("inchikey" in p for p in problems))

    def test_unknown_species_rejected(self):
        r = row(R.FOOD_USES, food_use_id="food_x_1", species_id="sp_not_in_atlas", plant_parts="leaf",
                food_category="vegetable", regulatory_status="unknown")
        self.assertTrue(any("species_id" in p for p in check("food_uses.csv", r)))

    def test_render(self):
        text = R.render()
        for name in R.RECORD_TABLES:
            self.assertIn(f"## {name}", text)


if __name__ == "__main__":
    unittest.main()
