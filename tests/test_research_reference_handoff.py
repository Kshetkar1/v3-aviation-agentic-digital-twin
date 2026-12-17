"""Lossless screened-reference handoff, using invented local text only."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import tempfile
import unittest

from v3.engine import _shared_reference_context
from v3.research_tools import ResearchPlanError, SpecialistResearch


class ResearchReferenceHandoffTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.text = 'Invented text.'
        self.decision = 'allowed'
        self.count = 1
        outer = self

        class Gateway:
            root = Path(outer.temp.name).resolve()
            policy = {'mode': 'frozen', 'sources': [
                {'url': 'https://example.test/' + str(i)} for i in range(5)]}
            policy_sha256 = 'a' * 64

            def safe_sources(self, condition):
                return deepcopy(self.policy['sources'])

            def retrieve(self, url, condition, query):
                sid = 'CANONICAL-SOURCE-' + url.rsplit('/', 1)[1]
                return {'decision': outer.decision,
                        'receipt': {'receipt_id': 'receipt-' + sid,
                                    'reason': 'Whole selected text screened',
                                    'policy_sha256': self.policy_sha256,
                                    'pdf_extraction': {'page_numbers': [2, 4, 5]}},
                        'content': {'source_id': sid, 'url': url, 'text': outer.text}}

        class Provider:
            def complete(self, actor, stage, task):
                return {'request': {'fixture': True}, 'response': {'usage': {'output_tokens': 7}},
                        'data': {'sources': [{'url': 'https://example.test/' + str(i),
                                             'query': 'engineering'} for i in range(outer.count)]}}

        self.research = SpecialistResearch(Gateway(), Provider(), max_sources=5)

    def test_large_unicode_source_is_lossless_and_has_one_canonical_identity(self):
        self.text = ('Invented résumé text.\n' * 3000) + 'End.'
        result = self.research('mechanical', {'condition': 'without_history'})
        refs = result['references']
        self.assertGreater(len(refs), 1)
        self.assertEqual(''.join(ref['text'] for ref in refs), self.text)
        self.assertTrue(all(0 < len(ref['text']) <= 50000 for ref in refs))
        self.assertEqual(len({ref['id'] for ref in refs}), len(refs))
        self.assertTrue(all('CANONICAL-SOURCE-0' in ref['title'] and 'One screened source' in ref['title'] for ref in refs))
        self.assertEqual(_shared_reference_context(refs), refs)
        self.assertEqual({r['source_id'] for r in result['receipts']}, {r['id'] for r in refs})
        handoffs = result['planning_receipt']['request']['source_handoffs']
        self.assertEqual(len(handoffs), 1)
        handoff = handoffs[0]
        self.assertEqual(handoff['canonical_source_id'], 'CANONICAL-SOURCE-0')
        self.assertEqual(handoff['source_receipt']['pdf_extraction']['page_numbers'], [2, 4, 5])
        self.assertEqual(handoff['text_sha256'], sha256(self.text.encode()).hexdigest())
        self.assertEqual(handoff['parts'][0]['start'], 0)
        self.assertEqual(handoff['parts'][-1]['end'], len(self.text))
        for part, ref in zip(handoff['parts'], refs):
            self.assertEqual(self.text[part['start']:part['end']], ref['text'])
            self.assertEqual(part['text_sha256'], sha256(ref['text'].encode()).hexdigest())
        self.assertTrue(all(a['end'] == b['start'] for a, b in zip(handoff['parts'], handoff['parts'][1:])))

    def test_small_source_retains_original_reference_identity(self):
        self.text = 'x' * 50000
        result = self.research('general', {})
        self.assertEqual(result['references'][0]['id'], 'CANONICAL-SOURCE-0')
        self.assertEqual(result['references'][0]['text'], self.text)
        self.assertNotIn('source_handoffs', result['planning_receipt']['request'])

    def test_aggregate_overflow_is_explicit_and_not_silently_trimmed(self):
        self.text = 'invented ' * 10000
        self.count = 3
        with self.assertRaises(ResearchPlanError) as caught:
            self.research('general', {})
        self.assertEqual(caught.exception.reason_code, 'source_context_capacity')
        self.assertIn('No source text was truncated', str(caught.exception))
        self.assertEqual(caught.exception.response['usage']['output_tokens'], 7)

    def test_blocked_whole_source_never_becomes_allowed_chunks(self):
        self.text = 'blocked content ' * 5000
        self.decision = 'blocked'
        result = self.research('general', {})
        self.assertEqual(result['references'], [])
        self.assertEqual(result['receipts'][0]['status'], 'blocked')
        self.assertNotIn('source_handoffs', result['planning_receipt']['request'])


if __name__ == '__main__':
    unittest.main()
