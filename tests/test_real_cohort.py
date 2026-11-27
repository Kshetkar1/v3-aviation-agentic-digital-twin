from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from v3.real_cohort import CohortError, prepare, save_preparation


class RealCohortTests(unittest.TestCase):
    def metadata(self, count=10):
        sources = [{"archive": name, "sha256": letter * 64, "listed_date": "release date",
                    "bytes": 100, "mdb_sha256": letter * 64}
                   for name, letter in (("Pre2008.zip", "a"), ("avall.zip", "b"))]
        rows = [{"ev_id": f"event-{i}", "aircraft_key": "1", "far_part": " 121 ",
                 "event_type": "ACC", "event_year": 2000, "event_date": "2000-01-01",
                 "source_archive": "Pre2008.zip", "source_sha256": "a" * 64,
                 "narrative_presence": {"narr_accp": True, "narr_accf": False, "narr_cause": True}}
                for i in range(count)]
        return {"schema_version": 1, "sources": sources, "rows": rows}

    def test_whole_event_split_is_deterministic_and_order_independent(self):
        metadata = self.metadata()
        second_aircraft = deepcopy(metadata["rows"][0]); second_aircraft["aircraft_key"] = "2"
        metadata["rows"].append(second_aircraft)
        result = prepare(metadata, "fixed-seed")
        reordered = deepcopy(metadata); reordered["rows"].reverse()
        self.assertEqual(result["partitions"], prepare(reordered, "fixed-seed")["partitions"])
        train = {r["ev_id"] for r in result["partitions"]["historical_learning"]}
        test = {r["ev_id"] for r in result["partitions"]["shared_test"]}
        self.assertFalse(train & test)
        self.assertEqual((len(train), len(test)), (7, 3))
        self.assertEqual(sum(len(r["aircraft"]) for group in result["partitions"].values() for r in group), 11)
        self.assertFalse(result["evaluation_ready"])

    def test_either_input_narrative_with_cause_is_required(self):
        metadata = self.metadata()
        metadata["rows"][0]["narrative_presence"] = {"narr_accp": False, "narr_accf": True, "narr_cause": True}
        metadata["rows"][1]["narrative_presence"] = dict.fromkeys(("narr_accp", "narr_accf", "narr_cause"), True)
        metadata["rows"][2]["narrative_presence"]["narr_cause"] = False
        metadata["rows"][3]["narrative_presence"]["narr_accp"] = False
        metadata["rows"][4]["far_part"] = "135"
        metadata["rows"][5]["event_type"] = "INC"
        metadata["rows"][6]["event_year"] = 1981; metadata["rows"][6]["event_date"] = "1981-01-01"
        result = prepare(metadata, "seed")
        self.assertEqual({r["ev_id"] for r in result["eligible_rows"]}, {"event-0", "event-1", "event-7", "event-8", "event-9"})

    def test_viewed_events_are_forced_to_training(self):
        result = prepare(self.metadata(), "seed", ["event-0", "event-9"])
        train = {r["ev_id"] for r in result["partitions"]["historical_learning"]}
        self.assertTrue({"event-0", "event-9"}.issubset(train))
        with self.assertRaises(CohortError): prepare(self.metadata(), "seed", ["absent-event"])
        with self.assertRaises(CohortError): prepare(self.metadata(), "seed", [f"event-{i}" for i in range(8)])

    def test_missing_flags_text_fields_and_duplicate_ids_are_rejected(self):
        mutations = [lambda d: d["rows"][0].pop("narrative_presence"),
                     lambda d: d["rows"][0].update(narr_accp="Unwanted text"),
                     lambda d: d["rows"][0]["narrative_presence"].update(narr_cause="Not a boolean"),
                     lambda d: d["rows"].append(deepcopy(d["rows"][0]))]
        for mutate in mutations:
            data = self.metadata(); mutate(data)
            with self.assertRaises(CohortError): prepare(data, "seed")

    def test_provenance_and_dates_must_match(self):
        for field, value in (("source_sha256", "c" * 64), ("event_year", 2001), ("event_date", "bad")):
            data = self.metadata(); data["rows"][0][field] = value
            with self.assertRaises(CohortError): prepare(data, "seed")

    def test_save_is_new_private_metadata_only_bundle(self):
        result = prepare(self.metadata(), "seed")
        with tempfile.TemporaryDirectory() as folder:
            first = save_preparation(result, folder); second = save_preparation(result, folder)
            self.assertNotEqual(first, second)
            saved = json.loads((first / "cohort.json").read_text())
            self.assertFalse(saved["narrative_text_saved"])
            self.assertEqual(saved["cohort"], result)
            self.assertEqual((first / "cohort.json").stat().st_mode & 0o777, 0o600)
            bad = deepcopy(result); bad["seed"] = "changed"
            with self.assertRaises(CohortError): save_preparation(bad, folder)


if __name__ == "__main__":
    unittest.main()
