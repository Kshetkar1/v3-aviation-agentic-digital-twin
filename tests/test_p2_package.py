"""An invented SQLite snapshot checks P2 copying and reference segregation."""
import csv
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from v3.chronological_cohort import create_candidate
from v3.p2_package import prepare_p2_package, P2PackageError
from v3.real_research import RealResearchStore
from v3.studies import StudyStore


class P2PackageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.database = self.root / "fixture.sqlite"
        rows = [{"event_id":"event-"+str(i),"aircraft_key":"1","event_date":"2000-01-"+str(i+1).zfill(2),"eligible":True} for i in range(10)]
        candidate = create_candidate(rows,{"metadata_sha256":"a"*64,"eligibility_rule":"presence rule","scope_label":"fixture"})
        connection = sqlite3.connect(self.database)
        connection.execute("CREATE TABLE part121_aircraft_narratives (ev_id TEXT,Aircraft_Key TEXT,event__ev_date TEXT,event__ev_type TEXT,far_part TEXT,ntsb_no TEXT,regis_no TEXT,narrative_source TEXT,narrative__narr_accp TEXT,narrative__narr_accf TEXT,narrative__narr_cause TEXT)")
        for i,row in enumerate(rows):
            connection.execute("INSERT INTO part121_aircraft_narratives VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                 (row["event_id"],"1",row["event_date"],"ACC" if i%2 else "INC","121","CASE"+str(i),"N00"+str(i),"fixture",
                  "An engine observation was recorded.","A complete factual field.","TRAIN_CAUSE" if i<7 else "PRIVATE_TEST_CAUSE"))
        connection.commit();connection.close()
        self.audit = self.root / "audit";self.audit.mkdir()
        event_file = self.audit / "candidate_event_membership.csv"
        with event_file.open("w",newline="") as stream:
            writer=csv.DictWriter(stream,fieldnames=["event_id","accident_date","provisional_group","learning_stage","eligible_aircraft_records","known_or_possible_exposure","ready_for_untouched_test","exposure_reasons"]);writer.writeheader()
            for event in candidate["events"]:
                writer.writerow({"event_id":event["event_id"],"accident_date":event["event_date"],"provisional_group":event["group"],"learning_stage":event["learning_stage"] or "", "eligible_aircraft_records":1,"known_or_possible_exposure":event["event_id"]=="event-9","ready_for_untouched_test":False,"exposure_reasons":"prior view" if event["event_id"]=="event-9" else ""})
        aircraft_file=self.audit / "candidate_aircraft_membership.csv"
        with aircraft_file.open("w",newline="") as stream:
            writer=csv.DictWriter(stream,fieldnames=["event_id","aircraft_key","provisional_group"]);writer.writeheader()
            writer.writerows({"event_id":e["event_id"],"aircraft_key":"1","provisional_group":e["group"]} for e in candidate["events"])
        (self.audit / "membership_audit.json").write_text(json.dumps({"events":10,"aircraft_records":10,"learning_events":7,"test_events":3,
           "filter":"(nonblank narr_accp OR nonblank narr_accf) AND nonblank narr_cause",
           "output_sha256":{f.name:sha256(f.read_bytes()).hexdigest() for f in (event_file,aircraft_file)}}))

    def prepare(self):
        return prepare_p2_package(self.database,self.audit,package_root=self.root/'packages',cohort_root=self.root/'cohorts',screening_root=self.root/'screening')

    def test_read_only_source_becomes_separate_candidate_package_and_private_index(self):
        before=self.database.read_bytes()
        result=self.prepare()
        self.assertEqual(before,self.database.read_bytes())
        self.assertEqual(result["counts"]["training_events"],7)
        self.assertEqual(result["counts"]["test_events"],3)
        self.assertEqual(result["pending_test_exposures"],1)
        self.assertFalse(result["final_study_ready"])
        package=Path(result["package_path"])
        for path in package.rglob('*.json'):
            if 'evaluator' not in path.parts:
                self.assertNotIn('PRIVATE_TEST_CAUSE',path.read_text())
        index=json.loads(Path(result["screening_path"]).read_text())
        self.assertEqual(index["coverage_status"],"incomplete")
        self.assertEqual(len(index["held_out"]),3)
        self.assertEqual(len(index["assigned_history"]),7)
        self.assertNotIn('PRIVATE_TEST_CAUSE',json.dumps(index))
        self.assertEqual(RealResearchStore(package).summary()["counts"]["approved_test_tasks"],0)
        self.assertTrue(StudyStore(self.root/'studies',self.root/'packages').datasets()[0]["available"])

    def test_membership_change_is_rejected_without_guessing_a_replacement(self):
        connection=sqlite3.connect(self.database)
        connection.execute("DELETE FROM part121_aircraft_narratives WHERE ev_id='event-0'")
        connection.commit();connection.close()
        with self.assertRaises(P2PackageError):self.prepare()
        self.assertFalse((self.root/'packages').exists())


if __name__=='__main__':unittest.main()
