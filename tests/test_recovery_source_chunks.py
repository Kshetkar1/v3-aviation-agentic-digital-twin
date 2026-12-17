"""Replay source checks for invented full sources and their lossless parts."""
from copy import deepcopy
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from v3.model_contracts import digest
from v3.research_tools import _reference_parts
from v3.typed_pilot import TypedPilotError, TypedPilotService, _RecoveryReplay


class RecoverySourceChunkTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.service = TypedPilotService(Path(self.temp.name).resolve(), threading.Lock(), lambda value: value)
        self.policy_hash = 'a' * 64
        self.screening_hash = 'b' * 64
        self.data = {'registered': {'config': {'source_policy_sha256': self.policy_hash,
                                              'screening_sha256': self.screening_hash}},
                     'source': {'policy': {}, 'screening': {}}}
        self.url = 'https://example.test/manual'
        self.text = ('Invented résumé source.\n' * 2600) + 'End.'
        self.receipt = {'decision': 'allowed', 'policy_sha256': self.policy_hash,
                        'screening_sha256': self.screening_hash, 'content_sha256': 'c' * 64,
                        'source_ref_sha256': digest('canonical'),
                        'pdf_extraction': {'page_numbers': [2, 4, 5]}}
        self.receipt['receipt_sha256'] = digest(self.receipt)
        self.parts, self.handoff = _reference_parts('canonical', self.url, self.text, self.receipt)
        self.events = [
            {'stage': 'source_research_plan', 'input': {'source_handoffs': [self.handoff]}},
            {'stage': 'source_research', 'output': {'references': self.parts,
             'receipts': [{'source_id': part['id'], 'status': 'allowed',
                           'policy_sha256': self.policy_hash} for part in self.parts]}}]
        self.current = {'decision': 'allowed', 'receipt': deepcopy(self.receipt),
                        'content': {'source_id': 'canonical', 'url': self.url, 'text': self.text}}

    def check(self, events=None, current=None):
        with patch('v3.source_gateway.FrozenSourceGateway') as gateway:
            gateway.return_value.retrieve.return_value = deepcopy(current or self.current)
            self.service._check_recovery_sources(self.data, {'events': deepcopy(events or self.events)})
            self.assertFalse(gateway.call_args.kwargs['allow_network'])
            return gateway.return_value.retrieve.call_count

    def test_full_source_is_rescreened_once_and_all_parts_reconstruct(self):
        self.assertGreater(len(self.parts), 1)
        self.assertEqual(self.check(self.events + deepcopy(self.events)), 1)

    def test_altered_text_offset_hash_or_canonical_identity_is_rejected(self):
        for change in ('text', 'offset', 'hash', 'canonical', 'receipt'):
            with self.subTest(change=change):
                events = deepcopy(self.events)
                h = events[0]['input']['source_handoffs'][0]
                if change == 'text':
                    events[1]['output']['references'][0]['text'] += ' changed'
                elif change == 'offset':
                    h['parts'][0]['end'] -= 1
                elif change == 'hash':
                    h['text_sha256'] = 'd' * 64
                elif change == 'canonical':
                    h['canonical_source_id'] = 'other'
                else:
                    h['source_receipt']['content_sha256'] = 'e' * 64
                with self.assertRaises(TypedPilotError):
                    self.check(events)

    def test_missing_or_unbound_part_and_changed_full_source_are_rejected(self):
        missing = deepcopy(self.events)
        missing[1]['output']['references'].pop()
        with self.assertRaisesRegex(TypedPilotError, 'missing or repeated'):
            self.check(missing)
        with self.assertRaises(TypedPilotError):
            self.check(self.events[1:])
        changed = deepcopy(self.current)
        changed['content']['text'] += ' changed'
        with self.assertRaises(TypedPilotError):
            self.check(current=changed)

    def test_whole_source_block_and_missing_part_receipt_stay_blocked(self):
        blocked = deepcopy(self.current)
        blocked['decision'] = 'blocked'
        with self.assertRaises(TypedPilotError):
            self.check(current=blocked)
        events = deepcopy(self.events)
        events[1]['output']['receipts'][0]['status'] = 'withheld'
        with self.assertRaisesRegex(TypedPilotError, 'allowed receipt'):
            self.check(events)

    def test_existing_whole_reference_is_still_accepted(self):
        current = deepcopy(self.current)
        current['content']['text'] = 'Short whole source.'
        events = [{'stage': 'source_research', 'output': {
            'references': [{'id': 'canonical', 'url': self.url, 'text': 'Short whole source.'}],
            'receipts': [{'source_id': 'canonical', 'status': 'allowed',
                          'policy_sha256': self.policy_hash}]}}]
        self.assertEqual(self.check(events, current), 1)

    def test_recovery_scope_is_not_expanded_to_source_failures_or_prognosis(self):
        with self.assertRaisesRegex(TypedPilotError, 'encoding only'):
            _RecoveryReplay({'events': [{'stage': 'source_research', 'status': 'failed'}]}, [], None, {})
        with patch.object(self.service, '_inputs', return_value=({'protocol_version': 2}, {'ready': True})):
            with self.assertRaisesRegex(TypedPilotError, 'not yet supported for prognosis'):
                self.service.prepare_recovery('a' * 64, 'b' * 32)


if __name__ == '__main__':
    unittest.main()
