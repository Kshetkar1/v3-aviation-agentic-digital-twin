"""Invented text checks draft selection receipts without provider execution."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from tests import test_prognosis_review as fixtures
from v3.forecast_selection import ForecastSelectionStore, ForecastSelectionError
from v3.model_contracts import digest


class ForecastSelectionTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.PrognosisReviewTests(); self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.root = self.f.root / 'draft-selection'
        self.store = ForecastSelectionStore(self.root)
        self.rules = {'family_id': 'invented-landing', 'question': self.f.study['question'],
            'forecast_event': self.f.task['forecast_event'],
            'forecast_horizon': self.f.task['forecast_horizon'], 'population': 'Invented fixture only',
            'entry_rule': 'The landing roll starts.', 'cutoff_rule': self.f.task['observation_cutoff'],
            'unknown_rule': 'Unclear order remains unavailable.', 'provenance': ['invented-only']}
        self.curator = {'reviewer': 'fixture-curator', 'scope': 'PRIVATE_CURATOR_COMMENT',
            'timing_basis': 'PRIVATE_TIMING_COMMENT', 'identity_checked': True,
            'timing_checked': True, 'outcome_leakage_checked': True}
        self.protocol = self.store.save_protocol_draft(self.rules)
        self.release = self.store.save_early_release_draft(self.protocol['sha256'], self.f.study,
            self.f.source, self.f.payload['source_window'], self.curator)
        self.packet = self.store.selector_packet(self.protocol['sha256'], self.release['sha256'],
            study=self.f.study, source=self.f.source)
        self.decision = {'status': 'eligible', 'selector': 'fixture-selector',
                         'reason': 'The supplied early cue matches the draft rule.',
                         'evidence_quotes': [self.f.early]}

    def commit(self, **overrides):
        args = {'packet_id': self.packet['sha256'], 'task': self.f.task,
                'decision': self.decision, 'study': self.f.study, 'source': self.f.source}
        args.update(overrides)
        return self.store.commit_draft(**args)

    def test_selector_packet_contains_only_early_text_and_draft_rules(self):
        text = json.dumps(self.packet)
        for absent in (self.f.later, self.f.followup, 'PRIVATE_', 'narr_cause', '"fields"',
                       '"private_review"', '"observed"', '"outcome_ref"'):
            self.assertNotIn(absent, text)
        self.assertEqual(self.packet['data']['early']['observation_text'], self.f.early)
        self.assertEqual(self.packet['data']['protocol'], self.rules)
        for value in (self.protocol, self.release, self.packet, self.commit()):
            self.assertIs(value['approved'], False)
            self.assertIs(value['execution_eligible'], False)
            self.assertEqual(value['exposure_assessment'], 'not_attested')

    def test_no_provider_outcome_loader_or_approval_called(self):
        with patch('v3.providers.LiveProviders', side_effect=AssertionError('No provider')), \
             patch.object(self.f.store, 'save_review', side_effect=AssertionError('No approval')), \
             patch.object(self.f.store, 'load_reference', side_effect=AssertionError('No outcome')):
            original = deepcopy(self.f.source)
            result = self.commit()
            self.assertEqual(self.store.get_commitment(self.packet['sha256'], study=self.f.study,
                                                       source=self.f.source), result)
            self.assertEqual(self.f.source, original)
        self.assertFalse((self.f.root / 'reviews').exists())

    def test_exact_commit_is_idempotent_conflicting_recommit_is_refused(self):
        first = self.commit()
        self.assertEqual(self.commit(), first)
        with self.assertRaisesRegex(ForecastSelectionError, 'already committed'):
            self.commit(decision={**self.decision, 'status': 'unavailable', 'reason': 'Changed interpretation.'})
        self.assertEqual(len(list((self.root / 'commitments').glob('*.json'))), 1)
        self.assertEqual(first['data']['packet_id'], self.packet['sha256'])

    def test_changed_source_or_cross_entity_refuses_before_commit(self):
        for change in ('text', 'entity', 'study'):
            with self.subTest(change=change):
                source, study = deepcopy(self.f.source), deepcopy(self.f.study)
                if change == 'text':
                    source['fields']['narr_accp'] += ' Unseen extra text.'
                    source['field_sha256']['narr_accp'] = digest(source['fields']['narr_accp'])
                elif change == 'entity':source['source']['aircraft_key'] = 'different-aircraft'
                else:study['question'] = 'A different question?'
                if change == 'study':study['config_sha256'] = digest({k:v for k,v in study.items() if k != 'config_sha256'})
                else:source['sha256'] = digest({k:v for k,v in source.items() if k != 'sha256'})
                with self.assertRaises(ValueError):self.commit(study=study, source=source)
        self.assertFalse((self.root / 'commitments').exists())

    def test_wrong_task_horizon_and_non_early_quote_are_rejected(self):
        for key in ('question', 'forecast_event', 'observation_cutoff', 'forecast_horizon'):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.commit(task={**self.f.task, key: 'Changed task wording'})
        with self.assertRaises(ForecastSelectionError):
            self.commit(decision={**self.decision, 'evidence_quotes': [self.f.later]})
        with self.assertRaises(ForecastSelectionError):
            self.commit(decision={**self.decision, 'evidence_quotes': []})

    def test_unclear_stays_unapproved_without_invented_evidence(self):
        result = self.commit(decision={**self.decision, 'status': 'unclear', 'evidence_quotes': [],
                                      'reason': 'No reproducible cutoff from supplied beginning.'})
        self.assertEqual(result['data']['decision']['status'], 'unclear')
        self.assertFalse(result['execution_eligible'])

    def test_bad_windows_and_extra_approval_fields_are_rejected(self):
        for window in ({'field': 'narr_cause', 'start': 0, 'end': 1},
                       {'field': 'narr_accp', 'start': True, 'end': 5},
                       {'field': 'narr_accp', 'start': 0, 'end': 100000}):
            with self.assertRaises(ValueError):
                self.store.save_early_release_draft(self.protocol['sha256'], self.f.study,
                                                    self.f.source, window, self.curator)
        with self.assertRaises(ValueError):self.store.save_protocol_draft({**self.rules, 'approved': True})
        with self.assertRaises(ValueError):
            self.store.save_early_release_draft(self.protocol['sha256'], self.f.study, self.f.source,
                                                self.f.payload['source_window'], {**self.curator, 'approved': True})

    def test_read_never_rewrites_and_tampered_or_promoted_receipt_fails(self):
        self.commit()
        before = {p: p.read_bytes() for p in self.root.rglob('*.json')}
        self.store.get_commitment(self.packet['sha256'], study=self.f.study, source=self.f.source)
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.rglob('*.json')})
        path = self.root / 'packets' / (self.packet['sha256'] + '.json')
        damaged = deepcopy(self.packet); damaged['execution_eligible'] = True
        damaged['sha256'] = digest({k:v for k,v in damaged.items() if k != 'sha256'})
        path.write_text(json.dumps(damaged))
        with self.assertRaises(ValueError):self.commit()

    def test_resealed_commitment_replacement_does_not_match_external_binding(self):
        committed = self.commit()
        path = self.root / 'commitments' / (committed['sha256'] + '.json')
        changed = deepcopy(committed)
        changed['data']['decision'].update(status='unavailable', reason='Substituted decision.')
        changed['sha256'] = digest({k:v for k,v in changed.items() if k != 'sha256'})
        path.write_text(json.dumps(changed))
        with self.assertRaises(ValueError):
            self.store.get_commitment(self.packet['sha256'], study=self.f.study, source=self.f.source)

    def test_nested_identity_cannot_leak_through_selector_projection(self):
        for field, value in (('source_archive', {'private_outcome': 'UNRELEASED_PAYLOAD'}),
                             ('source_sha256', {'private_outcome': 'UNRELEASED_PAYLOAD'}),
                             ('source_sha256', 'not-a-sha256'),
                             ('source_archive', 'x' * 2001),
                             ('aircraft_key', True)):
            source = deepcopy(self.f.source)
            source['source'][field] = value
            source['sha256'] = digest({k:v for k,v in source.items() if k != 'sha256'})
            with self.subTest(field=field, value_type=type(value).__name__), self.assertRaises(ValueError):
                self.store.save_early_release_draft(self.protocol['sha256'], self.f.study,
                    source, self.f.payload['source_window'], self.curator)
        study = deepcopy(self.f.study)
        study['study_id'] = {'private_outcome': 'UNRELEASED_PAYLOAD'}
        study['config_sha256'] = digest({k:v for k,v in study.items() if k != 'config_sha256'})
        with self.assertRaises(ValueError):
            self.store.save_early_release_draft(self.protocol['sha256'], study,
                self.f.source, self.f.payload['source_window'], self.curator)

    def test_private_files_and_symlink_refusal(self):
        self.commit()
        self.assertTrue(all(p.stat().st_mode & 0o777 == 0o600 for p in self.root.rglob('*.json')))
        link = self.f.root / 'linked-selection'; link.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(ValueError):ForecastSelectionStore(link)


if __name__ == '__main__':
    unittest.main()
