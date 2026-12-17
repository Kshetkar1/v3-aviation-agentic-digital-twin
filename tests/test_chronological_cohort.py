"""Presence-only fixtures check chronology without loading any narrative."""
from copy import deepcopy
from datetime import date, timedelta
import unittest

from v3.chronological_cohort import (create_candidate, resolve_exposures, freeze_membership,
                                    ChronologicalCohortError)


class ChronologicalCohortTests(unittest.TestCase):
    def setUp(self):
        self.rows = [{"event_id":"event-"+str(i), "aircraft_key":str(j),
                      "event_date":(date(2000,1,1)+timedelta(days=i)).isoformat(), "eligible":True}
                     for i in range(10) for j in (1,2)]
        self.source = {"metadata_sha256":"a"*64, "eligibility_rule":"(ACCP or ACCF) and cause present", "scope_label":"Test-only events"}

    def test_events_stay_together_and_five_stages_are_cumulative(self):
        manifest = create_candidate(list(reversed(self.rows)), self.source)
        self.assertEqual(manifest["counts"]["learning_events"],7)
        self.assertEqual(manifest["counts"]["test_events"],3)
        self.assertEqual([s["events"] for s in manifest["stages"]],[2,2,1,1,1])
        self.assertEqual([s["cumulative_events"] for s in manifest["stages"]],[2,4,5,6,7])
        self.assertTrue(all(len(e["aircraft_keys"])==2 for e in manifest["events"]))
        self.assertFalse(manifest["membership_frozen"])
        self.assertFalse(manifest["final_study_ready"])

    def test_pending_flags_block_freeze_and_quarantine_never_moves_membership(self):
        exposure = [{"event_id":"event-9","status":"pending","reasons":["Prior viewed case"],"reviewer":None}]
        original = create_candidate(self.rows,self.source,exposure)
        with self.assertRaises(ChronologicalCohortError): freeze_membership(original,"reviewer",exposure_inventory_reviewed=True)
        revised = resolve_exposures(original,[{"event_id":"event-9","status":"quarantined","reasons":["Explicit quarantine"],"reviewer":"reviewer"}])
        frozen = freeze_membership(revised,"reviewer",exposure_inventory_reviewed=True)
        self.assertTrue(frozen["membership_frozen"])
        self.assertFalse(frozen["final_study_ready"])
        self.assertEqual(frozen["counts"]["test_events"],3)
        event = next(e for e in frozen["events"] if e["event_id"]=="event-9")
        self.assertEqual(event["group"],"test")
        self.assertEqual(event["exposure"]["status"],"quarantined")
        self.assertEqual(original["counts"]["pending_test_exposures"],1)

    def test_no_narrative_fields_or_duplicate_records_are_accepted(self):
        bad=deepcopy(self.rows);bad[0]["narr_cause"]="Do not load this field"
        with self.assertRaises(ChronologicalCohortError):create_candidate(bad,self.source)
        with self.assertRaises(ChronologicalCohortError):create_candidate(self.rows+[self.rows[0]],self.source)
        bad=deepcopy(self.rows);bad[1]["event_date"]="2001-01-01"
        with self.assertRaises(ChronologicalCohortError):create_candidate(bad,self.source)

    def test_large_candidate_matches_approved_stage_sizes_without_default_clearance(self):
        rows=[{"event_id":"event-"+str(i),"aircraft_key":"1","event_date":(date(1987,1,1)+timedelta(days=i)).isoformat(),"eligible":True} for i in range(1948)]
        flags=[{"event_id":"event-"+str(i),"status":"pending","reasons":["Unresolved exposure"],"reviewer":None} for i in range(1935,1948)]
        manifest=create_candidate(rows,self.source,flags)
        self.assertEqual(manifest["counts"]["learning_events"],1364)
        self.assertEqual(manifest["counts"]["test_events"],584)
        self.assertEqual(manifest["counts"]["pending_test_exposures"],13)
        self.assertEqual([s["events"] for s in manifest["stages"]],[273,273,273,273,272])
        self.assertTrue(all(e["exposure"]["status"]=="not_flagged" for e in manifest["events"] if e["event_id"]=="event-0"))


if __name__ == "__main__": unittest.main()
