import sys
import shutil
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import atlas_lib as L  # noqa: E402
import build_global_analyses as G  # noqa: E402


def sp(species_id, accepted_name="Testus"):
    return {"species_id": species_id, "accepted_name": accepted_name}


def rec(key="", occurrenceID="", lon=None, lat=None):
    return {
        "key": key,
        "occurrenceID": occurrenceID,
        "decimalLongitude": lon,
        "decimalLatitude": lat,
        "countryCode": "",
        "country": "",
        "basisOfRecord": "",
        "eventDate": "",
        "year": "",
        "coordinateUncertaintyInMeters": "",
        "datasetKey": "",
        "datasetName": "",
    }


class DedupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._real_processed = L.PROCESSED
        self._real_geo = L.GEO
        L.PROCESSED = Path(self.tmp.name) / "processed"
        L.GEO = Path(self.tmp.name) / "geo"
        L.PROCESSED.mkdir(parents=True)
        L.GEO.mkdir(parents=True)
        shutil.copy(self._real_geo / "mekong_basin.geojson", L.GEO / "mekong_basin.geojson")

    def tearDown(self):
        L.PROCESSED = self._real_processed
        L.GEO = self._real_geo
        self.tmp.cleanup()

    def written(self):
        import csv
        with (L.PROCESSED / "occurrences_global.csv").open(encoding="utf-8", newline="") as fh:
            return list(csv.DictReader(fh))

    def test_same_occurrenceID_different_keys_both_kept(self):
        rows = [
            ("100", sp("sp_a"), rec(key="k1", occurrenceID="shared")),
            ("100", sp("sp_a"), rec(key="k2", occurrenceID="shared")),
        ]
        G.run(iter(rows))
        self.assertEqual(len(self.written()), 2)

    def test_same_key_deduplicated(self):
        rows = [
            ("200", sp("sp_b"), rec(key="dup", occurrenceID="a")),
            ("200", sp("sp_b"), rec(key="dup", occurrenceID="b")),
        ]
        G.run(iter(rows))
        self.assertEqual(len(self.written()), 1)

    def test_no_key_falls_back_to_occurrenceID(self):
        rows = [
            ("300", sp("sp_c"), rec(key="", occurrenceID="fallback")),
            ("300", sp("sp_c"), rec(key="", occurrenceID="fallback")),
            ("300", sp("sp_c"), rec(key="", occurrenceID="other")),
        ]
        G.run(iter(rows))
        self.assertEqual(len(self.written()), 2)

    def test_key_as_int_is_kept_and_deduplicated(self):
        rows = [
            ("400", sp("sp_d"), rec(key=12345, occurrenceID="oid1")),
            ("400", sp("sp_d"), rec(key=12345, occurrenceID="oid2")),
        ]
        G.run(iter(rows))
        self.assertEqual(len(self.written()), 1)


if __name__ == "__main__":
    unittest.main()
