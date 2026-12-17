"""Invented SQLite records exercise reviewer-only narrative source overlays."""
import json
from pathlib import Path
import sqlite3
import unittest

from tests import test_p2_package as fixture_module
from v3.observation_review import prepare_review_sources, load_review_source, approve_review_source
from v3.real_research import RealResearchStore, RealResearchError


class ObservationSourceReviewTests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixture_module.P2PackageTests();self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)
        con=sqlite3.connect(self.fixture.database)
        con.execute("UPDATE part121_aircraft_narratives SET narrative__narr_accp='', narrative__narr_accf=? WHERE ev_id='event-9'",
                    ('Observed vibration. Withheld outcome sentence. Reported noise.',))
        con.commit();con.close()
        package=self.fixture.prepare();self.store=RealResearchStore(Path(package['package_path']))
        self.task=next(x['task_id'] for x in self.store.list_tasks()
                       if self.store.review_task(x['task_id'])['source']['ev_id']=='event-9')

    def material(self):
        return load_review_source(self.store,self.task)

    def review(self,material):
        text=material['fields']['narr_accf'];start=text.index('Reported noise.')
        return {'source_material_id':material['sha256'],'source_field':'narr_accf',
                'spans':[{'start':0,'end':len('Observed vibration.')},{'start':start,'end':len(text)}],
                'reviewer':'Invented fixture reviewer','timing_basis':'Before the invented outcome',
                'cause_leakage_checked':True,'outcome_leakage_checked':True,'timing_checked':True}

    def test_import_preserves_source_and_package_and_approves_nothing(self):
        original=self.fixture.database.read_bytes();manifest=(self.store.directory/'manifest.json').read_bytes()
        result=prepare_review_sources(self.store,self.fixture.database)
        self.assertEqual(result['task_count'],3);self.assertFalse(result['predictor_access'])
        self.assertEqual(self.fixture.database.read_bytes(),original)
        self.assertEqual((self.store.directory/'manifest.json').read_bytes(),manifest)
        self.assertTrue(all(x['review_status']=='unreviewed' for x in self.store.list_tasks()))
        self.assertEqual(self.store.review_task(self.task)['candidate_text'],'')
        for p in (self.store.directory/'review_sources').rglob('*.json'):
            self.assertNotIn('PRIVATE_TEST_CAUSE',p.read_text())
        with self.assertRaises(RealResearchError):self.store.latest_review(self.task)

    def test_other_narrative_can_supply_exact_reviewed_spans(self):
        prepare_review_sources(self.store,self.fixture.database);material=self.material()
        self.assertEqual(material['fields']['narr_accp'],'')
        approved=approve_review_source(self.store,self.task,self.review(material))
        self.assertEqual(approved['observation_text'],'Observed vibration.\n\nReported noise.')
        self.assertEqual(self.store.latest_review(self.task),approved)
        self.assertNotIn('Withheld outcome',approved['observation_text'])
        self.assertEqual(next(x for x in self.store.list_tasks() if x['task_id']==self.task)['review_status'],'approved')

    def test_bad_spans_cause_field_and_unreviewed_flags_rejected(self):
        prepare_review_sources(self.store,self.fixture.database);m=self.material()
        for edits in ({'source_field':'narr_cause'},{'spans':[{'start':4,'end':9999}]},
                      {'spans':[{'start':5,'end':10},{'start':1,'end':8}]},{'timing_checked':False}):
            with self.subTest(edits=edits),self.assertRaises(RealResearchError):
                approve_review_source(self.store,self.task,{**self.review(m),**edits})

    def test_changed_source_material_invalidates_saved_review(self):
        prepare_review_sources(self.store,self.fixture.database);m=self.material()
        approve_review_source(self.store,self.task,self.review(m))
        p=self.store.directory/'review_sources'/'material'/self.task/(m['sha256']+'.json')
        value=json.loads(p.read_text());value['fields']['narr_accf']='Altered text.';p.write_text(json.dumps(value))
        with self.assertRaises(RealResearchError):self.store.latest_review(self.task)

    def test_wrong_sqlite_and_symbolic_storage_are_rejected(self):
        wrong=self.fixture.root/'wrong.sqlite';wrong.write_bytes(b'not the frozen source')
        with self.assertRaises(RealResearchError):prepare_review_sources(self.store,wrong)
        overlay=self.store.directory/'review_sources';overlay.symlink_to(self.fixture.root,target_is_directory=True)
        with self.assertRaises(RealResearchError):prepare_review_sources(self.store,self.fixture.database)


if __name__=='__main__':unittest.main()
