"""Saved notebook revisions retain the old checkpoint and its evidence."""
import unittest
from copy import deepcopy
from tests import test_study_learning as fixtures
from v3.real_cohort import digest

class NotebookRevisionTests(unittest.TestCase):
    setUp=fixtures.StudyLearningTests.setUp
    plan=fixtures.StudyLearningTests.plan
    call=fixtures.StudyLearningTests.call
    def test_revision_replaces_active_note_without_erasing_prior_checkpoint(self):
        plan=self.plan()
        first=self.store.run_next(plan['plan_id'],self.call)
        prior=deepcopy(first['knowledge'])
        def revise(actor,stage,task):
            packet=self.call(actor,stage,task)
            ids=list(task['context']['prior_note_ids'])
            if ids:
                packet['data']['revisions']=[{'previous_note_id':ids[0],'replacement_note_index':0,
                                              'reason':'New source qualifies the previous interpretation.'}]
            return packet
        second=self.store.run_next(plan['plan_id'],revise)
        general=second['knowledge']['role_states']['general']
        self.assertEqual(general['status'],'notes_revised')
        self.assertEqual(general['after']['note_count'],1)
        self.assertEqual(general['revisions'][0]['previous_note'],prior['role_states']['general']['after']['notes'][0])
        self.assertEqual(self.store.get_version(plan['plan_id'],prior['version_id']),prior)
