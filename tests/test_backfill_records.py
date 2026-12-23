import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import backfill_records as B  # noqa: E402


class Rules(unittest.TestCase):
    def test_levels(self):
        cases = {
            "DPPH, ABTS scavenging": "L1a in vitro, cell-free",
            "Cytotoxicity (HepG2)": "L1b in vitro, cell-based",
            "Murine macrophage PGE2 release": "L1b in vitro, cell-based",
            "Antidiabetic (STZ rat)": "L2 in vivo, animal",
            "alpha-amylase inhibition (in vitro/in vivo)": "L2 in vivo, animal",
            "randomised controlled trial in patients": "L3d clinical, randomised controlled trial",
            "Extract (systematic review) antimicrobial": "not classified",
            "anti-skin-aging": "not classified",
            "clinical use": "not classified",
        }
        for text, level in cases.items():
            self.assertEqual(B.evidence_level(text), level, text)

    def test_parts(self):
        self.assertEqual(B.norm_parts("Leaf, root"), "leaf; root")
        self.assertEqual(B.norm_parts("dried stem bark"), "bark")
        self.assertEqual(B.norm_parts("—"), "not stated")
        self.assertEqual(B.norm_parts("heartwood, bark"), "stem/wood; bark")

    def test_potency(self):
        self.assertEqual(B.potency_type("IC50 73.2 µg/mL"), "IC50")
        self.assertEqual(B.potency_type("nq"), "")

    def test_pharmacopoeia_label(self):
        self.assertEqual(B.pharmacopoeia_label("Ayurveda", "API-3"), "Ayurvedic Pharmacopoeia of India, Part I, Vol. 3")
        self.assertEqual(B.pharmacopoeia_label("Thai", "THP 2020 Vol I"), "Thai Herbal Pharmacopoeia (2020 Vol I)")

    def test_tcm_axis(self):
        self.assertEqual(B.tcm_axis("Minor cold"), "nature")
        self.assertEqual(B.tcm_axis("mild"), "nature")
        self.assertEqual(B.tcm_axis("Slightly bitter"), "flavour")
        self.assertEqual(B.tcm_axis("toxic"), "toxicity")
        self.assertEqual(B.split_terms("Sweet, bitter,Extremely cold"), ["Sweet", "bitter", "Extremely cold"])
        self.assertEqual(B.split_terms("NA"), [])


if __name__ == "__main__":
    unittest.main()
