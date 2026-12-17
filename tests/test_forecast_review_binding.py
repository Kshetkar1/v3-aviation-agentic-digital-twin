"""Invented sources check commitment-to-review handoff and retained privacy."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from tests import test_prognosis_review as fixtures
from v3.forecast_selection import ForecastSelectionStore
from v3.model_contracts import digest
from v3.prognosis_review import PrognosisReviewStore, PrognosisReviewError


class ForecastReviewBindingTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.PrognosisReviewTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.f.study['package_id'] = self.f.study['dataset']['package_id']
        self.f.study['config_sha256'] = digest({k:v for k,v in self.f.study.items() if k != 'config_sha256'})
        self.selection = ForecastSelectionStore(self.f.root / 'selection')
        self.reviews = PrognosisReviewStore(self.f.root / 'bound-reviews', self.selection)
        self.rules = {'family_id': 'invented-landing', 'question': self.f.study['question'],
            'forecast_event': self.f.task['forecast_event'],
            'forecast_horizon': self.f.task['forecast_horizon'], 'population': 'Invented only',
            'entry_rule': 'The roll starts.', 'cutoff_rule': self.f.task['observation_cutoff'],
            'unknown_rule': 'Unclear stays unavailable.', 'provenance': ['PRIVATE_PROTOCOL_TEXT']}
        protocol = self.selection.save_protocol_draft(self.rules)
        self.curator = {'reviewer': 'fixture-curator', 'scope': 'PRIVATE_CURATOR_TEXT',
            'timing_basis': 'PRIVATE_TIMING_TEXT', 'identity_checked': True,
            'timing_checked': True, 'outcome_leakage_checked': True}
        release = self.selection.save_early_release_draft(protocol['sha256'], self.f.study,
            self.f.source, self.f.payload['source_window'], self.curator)
        self.packet = self.selection.selector_packet(protocol['sha256'], release['sha256'],
                                                     study=self.f.study, source=self.f.source)
        self.decision = {'status': 'eligible', 'reason': 'PRIVATE_SELECTOR_REASON',
                         'selector': 'fixture selector', 'evidence_quotes': [self.f.early]}
        self.commitment = self.selection.commit_draft(self.packet['sha256'], self.f.task,
            self.decision, study=self.f.study, source=self.f.source)
        self.binding = {'packet_id': self.packet['sha256'],
                        'commitment_sha256': self.commitment['sha256']}
        self.payload = deepcopy(self.f.payload)
        self.payload['selection_commitment'] = self.binding

    def save(self, payload=None):
        return self.reviews.save_review(self.f.study, self.f.source,
                                        self.payload if payload is None else payload)

    def test_candidate_is_unapproved_safe_projection_and_read_only(self):
        before = {p:p.read_bytes() for p in self.selection.root.rglob('*.json')}
        with patch('v3.providers.LiveProviders', side_effect=AssertionError('No provider')), \
             patch.object(self.reviews, 'save_review', side_effect=AssertionError('No approval')), \
             patch.object(self.reviews, 'load_reference', side_effect=AssertionError('No outcome')):
            candidate = self.selection.review_candidate(self.packet['sha256'],
                study=self.f.study, source=self.f.source)
        self.assertIs(candidate['approved'], False)
        self.assertIs(candidate['execution_eligible'], False)
        self.assertEqual(candidate['task'], self.f.task)
        self.assertEqual(candidate['source_window'], self.f.payload['source_window'])
        self.assertEqual(candidate['selection_commitment'], self.binding)
        for forbidden in (self.f.later, self.f.followup, 'PRIVATE_', '"fields"',
                          '"observation_text"', '"decision"', '"outcome_ref"'):
            self.assertNotIn(forbidden, json.dumps(candidate))
        self.assertEqual(before, {p:p.read_bytes() for p in self.selection.root.rglob('*.json')})
        self.assertFalse(self.reviews.root.exists())

    def test_linked_review_requires_separate_explicit_approval(self):
        for field in ('approved', 'timing_checked', 'outcome_leakage_checked', 'source_identity_checked'):
            payload = deepcopy(self.payload)
            payload['review'][field] = False
            with self.subTest(field=field), self.assertRaises(PrognosisReviewError):
                self.save(payload)
        self.assertFalse(self.reviews.root.exists())
        value = self.save()
        self.assertEqual(value['schema_version'], 2)
        self.assertIs(value['approved'], True)
        self.assertEqual(value['selection_commitment'], {
            **self.binding, **self.selection.review_candidate(self.packet['sha256'],
                study=self.f.study, source=self.f.source)['selection_provenance']})
        self.assertEqual(self.reviews.get(value['review_sha256'], self.f.study, self.f.source), value)

    def test_legacy_reviews_keep_schema_one_without_selection_access(self):
        with patch.object(self.selection, 'review_candidate', side_effect=AssertionError('Legacy must not require selection')):
            legacy = self.save(self.f.payload)
            self.assertEqual(legacy['schema_version'], 1)
            self.assertNotIn('selection_commitment', legacy)
            plain = PrognosisReviewStore(self.reviews.root)
            self.assertEqual(plain.get(legacy['review_sha256'], self.f.study, self.f.source), legacy)

    def test_link_must_match_exact_committed_task_and_cutoff(self):
        for key in ('question', 'forecast_event', 'forecast_horizon', 'observation_cutoff'):
            payload = deepcopy(self.payload)
            payload['task'][key] = 'A different declared value'
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.save(payload)
        for key, value in (('start', 1), ('end', len(self.f.early) - 1)):
            payload = deepcopy(self.payload)
            payload['source_window'][key] = value
            with self.subTest(window=key), self.assertRaises(ValueError):
                self.save(payload)
        self.assertFalse(self.reviews.root.exists())

    def test_wrong_aircraft_source_version_study_or_commitment_is_rejected(self):
        for kind in ('aircraft', 'text', 'study', 'commitment'):
            study, source, payload = deepcopy(self.f.study), deepcopy(self.f.source), deepcopy(self.payload)
            if kind == 'aircraft':
                source['source']['aircraft_key'] = 'other-aircraft'
            elif kind == 'text':
                source['fields']['narr_accp'] += ' Later extra observation.'
                source['field_sha256']['narr_accp'] = digest(source['fields']['narr_accp'])
            elif kind == 'study':
                study['study_id'] = 'other-study'
                study['config_sha256'] = digest({k:v for k,v in study.items() if k != 'config_sha256'})
            else:
                payload['selection_commitment']['commitment_sha256'] = '0' * 64
            source['sha256'] = digest({k:v for k,v in source.items() if k != 'sha256'})
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                self.reviews.save_review(study, source, payload)

    def test_malformed_binding_does_not_fall_back_to_manual_review(self):
        for binding in (None, {}, {'packet_id': self.packet['sha256']},
                        {**self.binding, 'approved': True}, {**self.binding, 'packet_id':'bad'}):
            payload = deepcopy(self.payload); payload['selection_commitment'] = binding
            with self.subTest(binding=binding), self.assertRaises(ValueError):
                self.save(payload)
        with self.assertRaises(PrognosisReviewError):
            PrognosisReviewStore(self.reviews.root).save_review(self.f.study, self.f.source, self.payload)

    def test_missing_or_changed_commitment_rejected_when_reopening(self):
        value = self.save()
        with self.assertRaises(PrognosisReviewError):
            PrognosisReviewStore(self.reviews.root).get(value['review_sha256'], self.f.study, self.f.source)
        path = self.selection._path('commitments', self.commitment['sha256'])
        original = path.read_bytes()
        path.unlink()
        with self.assertRaises((ValueError, OSError)):
            self.reviews.get(value['review_sha256'], self.f.study, self.f.source)
        path.write_bytes(original)
        altered = json.loads(original)
        altered['data']['task']['observation_cutoff'] = 'After the ending'
        altered['sha256'] = digest({k:v for k,v in altered.items() if k != 'sha256'})
        path.write_text(json.dumps(altered))
        with self.assertRaises(ValueError):
            self.reviews.get(value['review_sha256'], self.f.study, self.f.source)

    def test_resealed_review_cannot_replace_resolved_provenance(self):
        value = self.save()
        path = self.reviews._path('reviews', value['review_sha256'])
        record = json.loads(path.read_text())
        changed = record['projection']
        changed['selection_commitment']['protocol_id'] = '0' * 64
        changed['outcome_ref'] = digest({k:v for k,v in changed.items() if k not in ('outcome_ref','review_sha256')})
        changed['review_sha256'] = digest({k:v for k,v in changed.items() if k != 'review_sha256'})
        record['record_sha256'] = digest({k:v for k,v in record.items() if k != 'record_sha256'})
        forged = self.reviews._path('reviews', changed['review_sha256'])
        forged.write_text(json.dumps(record))
        with self.assertRaises(PrognosisReviewError):
            self.reviews.get(changed['review_sha256'], self.f.study, self.f.source)

    def test_unresolved_selection_cannot_be_promoted_or_retargeted(self):
        for status in ('unclear', 'unavailable'):
            rules = {**self.rules, 'family_id': 'invented-' + status}
            protocol = self.selection.save_protocol_draft(rules)
            release = self.selection.save_early_release_draft(protocol['sha256'], self.f.study,
                self.f.source, self.f.payload['source_window'], self.curator)
            packet = self.selection.selector_packet(protocol['sha256'], release['sha256'],
                study=self.f.study, source=self.f.source)
            commitment = self.selection.commit_draft(packet['sha256'], self.f.task,
                {**self.decision, 'status': status}, study=self.f.study, source=self.f.source)
            with self.subTest(status=status), self.assertRaises(ValueError):
                self.selection.review_candidate(packet['sha256'], study=self.f.study, source=self.f.source)
            payload = deepcopy(self.payload)
            payload['selection_commitment'] = {'packet_id':packet['sha256'], 'commitment_sha256':commitment['sha256']}
            with self.subTest(save=status), self.assertRaises(ValueError):
                self.save(payload)

    def test_linked_projection_and_outcome_keep_existing_privacy_and_lock(self):
        value = self.save()
        self.reviews.save_outcome(value['review_sha256'], self.f.study, self.f.source, self.f.outcome)
        original = self.reviews._read
        def no_outcome(kind, identity):
            self.assertNotEqual(kind, 'outcomes')
            return original(kind, identity)
        with patch.object(self.reviews, '_read', side_effect=no_outcome):
            reopened = self.reviews.get(value['review_sha256'], self.f.study, self.f.source)
        for secret in (self.f.later, self.f.followup, 'PRIVATE_', '"observed"', '"decision"'):
            self.assertNotIn(secret, json.dumps(reopened))
        contract, pair = self.f.locked(value)
        with self.assertRaises(PrognosisReviewError):
            self.reviews.load_reference(value['review_sha256'], contract, self.f.study, self.f.source,
                                        locked_pair={'locked':False})
        reference = self.reviews.load_reference(value['review_sha256'], contract, self.f.study,
                                                self.f.source, locked_pair=pair)
        self.assertTrue(reference['scorable'])
        self.assertIn(self.f.later, reference['text'])

    def test_service_preparation_and_runtime_recheck_the_link_before_predictor(self):
        from tests.test_study_service import Learning
        from v3.engine import ScriptedProviders
        from v3.study_service import StudyService
        study, source = self.f.study, self.f.source
        release = self.save()
        class CurrentStudy:
            def get(self, identity):
                assert identity == study['study_id']
                return deepcopy(study)
        class CurrentSource:
            manifest = {'package_id':study['package_id'], 'manifest_sha256':study['dataset']['manifest_sha256']}
            def list_tasks(self):
                return [{'task_id':source['task_id'], 'review_status':'unreviewed'}]
            def latest_review(self, _):
                raise AssertionError('No diagnosis fallback')
        learning = Learning()
        learning.plan.update(study_id=study['study_id'], study_config_sha256=study['config_sha256'])
        learning.plan['dataset']['manifest_sha256'] = study['dataset']['manifest_sha256']
        learning.run_next('learn-id', None, max_reports=1)
        calls = []
        def engine(narrative, **kwargs):
            calls.append((narrative, kwargs['task']))
            return {'status':'completed', 'after':{'text':'Invented forecast only.'}}
        service = StudyService(self.f.root/'service', CurrentStudy(), learning, CurrentSource(),
                               prognosis_reviews=self.reviews, engine_runner=engine)
        settings = {'mode':'offline', 'task_scope':'full_study', 'shared_references':[],
                    'source_policy_sha256':'1'*64, 'shared_model_sha256':'2'*64,
                    'prognosis_review_ids':{source['task_id']:release['review_sha256']}}
        with patch('v3.prognosis_review.review_source', return_value=source):
            self.assertEqual(service.observation_review(study, source['task_id'],
                                                        settings['prognosis_review_ids']), release)
            prepared = service.prepare(study['study_id'], 'learn-id', settings)
            plan_id = prepared['plan']['sha256']
            self.assertEqual(prepared['plan']['plan']['tasks'][0]['narrative'], self.f.early)
            binding_path = self.selection._path('commitment_bindings', self.packet['sha256'])
            original = binding_path.read_bytes(); binding_path.unlink()
            with self.assertRaises((ValueError, OSError)):
                service.run_step(plan_id, ScriptedProviders(), budget=None,
                                 readiness=lambda *args:{'ready':True,'reasons':[]})
            self.assertEqual(calls, [])
            binding_path.write_bytes(original)
            service.run_step(plan_id, ScriptedProviders(), budget=None,
                             readiness=lambda *args:{'ready':True,'reasons':[]})
        self.assertEqual(calls, [(self.f.early, self.f.task)])
        self.assertNotIn(self.f.later, json.dumps(calls))
        self.assertNotIn('selection_commitment', json.dumps(calls))
        self.assertNotIn('PRIVATE_', json.dumps(calls))


if __name__ == '__main__':
    unittest.main()
