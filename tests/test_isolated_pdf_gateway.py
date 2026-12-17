"""Offline gateway contract tests; the native extractor is tested separately."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

from v3.source_gateway import FrozenSourceGateway, SourceGatewayError, _fingerprint_chunks


class IsolatedPDFGatewayTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.body = b'%PDF-1.7\nOffline extractor contract fixture\n%%EOF'
        self.url = 'https://reference.example.org/manual.pdf'
        self.policy = {'schema_version': 1, 'max_bytes': 2_000_000, 'timeout_seconds': 60,
                       'pdf_profile': 'isolated_native_v1', 'sources': [
                           {'source_id': 'manual', 'url': self.url, 'kind': 'background',
                            'content_sha256': sha256(self.body).hexdigest()}]}
        self.index = {'schema_version': 1, 'coverage_status': 'reviewed',
                      'held_out': [], 'assigned_history': [], 'ambiguous_patterns': []}
        self.output = {'visible_text': 'General engineering guidance.',
                       'screening_text': 'General engineering guidance. Metadata and image text.',
                       'receipt': {'document_sha256': sha256(self.body).hexdigest(),
                                   'worker_source_sha256': 'ab'*32, 'worker_sha256': 'cd'*32,
                                   'worker_identity': 'ef'*32, 'wall_seconds': 1.5,
                                   'peak_worker_rss_bytes': 1000000, 'scope': 'whole_document',
                                   'document_pages': 1, 'page_numbers': [1], 'whole_document_preflight': True},
                       'coverage': {'extraction_complete': True, 'release_eligible': True,
                                    'complete': False, 'pages_expected': 1, 'pages_processed': 1,
                                    'low_confidence_regions': 0,
                                    'unresolved_low_confidence_regions': 0, 'empty_ocr_page_count': 0,
                                    'metadata_scanned': True, 'scope': 'whole_document',
                                    'document_pages': 1, 'page_numbers': [1]}}
        module = types.ModuleType('v3.source_pdf')
        class PDFExtractionError(ValueError):
            def __init__(self, reason):
                self.reason = reason
                super().__init__(reason)
        module.PDFExtractionError = PDFExtractionError
        module.extract_pdf = Mock(side_effect=lambda *a, **k: deepcopy(self.output))
        self.extractor = module.extract_pdf
        self.error = PDFExtractionError
        self.addCleanup(patch.stopall)
        patch.dict(sys.modules, {'v3.source_pdf': module}).start()
        self.fetcher = Mock(return_value={'url': self.url, 'content_type': 'application/pdf',
                                         'body': self.body})

    def gateway(self):
        return FrozenSourceGateway(self.policy, self.index, root=self.root, fetcher=self.fetcher)

    def protected(self, category):
        self.index[category] = [{'identifiers': ['PROTECTEDCASE123'], 'aliases': [],
                                 'urls': [], 'text_fragments': [], 'text_fingerprints': []}]

    def test_profile_is_explicit_and_larger_bound_does_not_change_legacy(self):
        self.assertEqual(self.gateway().summary()['pdf_profile'], 'isolated_native_v1')
        self.policy.pop('pdf_profile')
        with self.assertRaises(SourceGatewayError): self.gateway()
        self.policy['max_bytes'] = 10000
        self.assertEqual(self.gateway().summary()['pdf_profile'], 'legacy_text')
        self.policy['pdf_profile'] = 'unknown'
        with self.assertRaises(SourceGatewayError): self.gateway()

    def test_extractor_output_is_screened_then_only_visible_text_released(self):
        result = self.gateway().retrieve(self.url, 'without_history')
        self.assertEqual(result['decision'], 'allowed')
        self.assertEqual(result['content']['text'], self.output['visible_text'])
        self.assertNotIn('Metadata and image text', json.dumps(result))
        self.assertFalse(result['receipt']['pdf_extraction']['semantic_completeness_proven'])
        self.extractor.assert_called_once_with(self.body, timeout_seconds=60, max_bytes=2_000_000)

    def test_image_metadata_or_form_text_cannot_bypass_protected_check(self):
        self.protected('held_out')
        self.output['screening_text'] = 'PROTECTEDCASE123 appears only in image or form metadata.'
        result = self.gateway().retrieve(self.url, 'with_history')
        self.assertEqual(result['decision'], 'blocked')
        self.assertNotIn('PROTECTEDCASE123', json.dumps(result))
        self.assertFalse((self.root / 'cache').exists())

    def test_uncertain_or_partial_extraction_is_not_cached_or_released(self):
        for key in ('extraction_complete', 'release_eligible'):
            self.output['coverage'][key] = False
            result = self.gateway().retrieve(self.url, 'with_history')
            self.assertEqual(result['decision'], 'withheld')
            self.assertEqual(result['receipt']['reason'], 'pdf_extraction_incomplete_or_uncertain')
            self.assertNotIn('content', result)
            self.assertFalse((self.root / 'cache').exists())
            self.output['coverage'][key] = True

    def test_success_flag_cannot_override_inconsistent_coverage(self):
        valid = deepcopy(self.output['coverage'])
        for field, value in [('pages_processed', 0), ('pages_expected', True),
                             ('unresolved_low_confidence_regions', 1),
                             ('empty_ocr_page_count', 1), ('metadata_scanned', False)]:
            self.output['coverage'] = {**valid, field: value}
            result = self.gateway().retrieve(self.url, 'with_history')
            self.assertEqual(result['decision'], 'withheld')
            self.assertFalse((self.root / 'cache').exists())

    def test_malformed_extractor_output_is_withheld(self):
        for value in (None, [], {'coverage': None}):
            self.extractor.side_effect = None
            self.extractor.return_value = value
            result = self.gateway().retrieve(self.url, 'with_history')
            self.assertEqual(result['decision'], 'withheld')
            self.assertFalse((self.root / 'cache').exists())

    def test_wrong_document_or_unverifiable_worker_identity_is_withheld(self):
        valid = deepcopy(self.output['receipt'])
        for key, value in [('document_sha256', '00'*32), ('worker_sha256', 'unverified')]:
            self.output['receipt'] = {**valid, key: value}
            result = self.gateway().retrieve(self.url, 'with_history')
            self.assertEqual(result['decision'], 'withheld')
            self.assertFalse((self.root / 'cache').exists())

    def test_bounded_queries_preserve_cross_chunk_fingerprint_windows(self):
        words = ['word'+str(i) for i in range(150)]
        chunks = list(_fingerprint_chunks(' '.join(words), max_bytes=100))
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(c.encode()) <= 100 for c in chunks))
        for width in range(3, 9):
            for i in range(len(words)-width+1):
                window = ' '.join(words[i:i+width])
                self.assertTrue(any(' '+window+' ' in ' '+chunk+' ' for chunk in chunks))

    def test_cache_reextracts_and_rescreens_under_current_policy(self):
        self.assertEqual(self.gateway().retrieve(self.url, 'with_history')['decision'], 'allowed')
        self.protected('held_out')
        self.output['screening_text'] = 'PROTECTEDCASE123'
        result = self.gateway().retrieve(self.url, 'with_history')
        self.assertEqual(result['decision'], 'blocked')
        self.assertTrue(result['receipt']['cache_hit'])
        self.assertEqual(self.extractor.call_count, 2)
        self.assertEqual(self.fetcher.call_count, 1)

    def test_history_condition_restriction_is_unchanged(self):
        self.protected('assigned_history')
        self.output['screening_text'] = 'PROTECTEDCASE123'
        self.assertEqual(self.gateway().retrieve(self.url, 'without_history')['decision'], 'blocked')
        self.assertEqual(self.gateway().retrieve(self.url, 'with_history')['decision'], 'allowed')

    def test_extractor_error_fails_closed_without_legacy_fallback(self):
        self.extractor.side_effect = self.error('pdf_cancelled')
        result = self.gateway().retrieve(self.url, 'without_history')
        self.assertEqual(result['receipt']['reason'], 'pdf_cancelled')
        self.assertEqual(result['decision'], 'withheld')
        self.assertFalse((self.root / 'cache').exists())

    def test_unreviewed_screening_stops_before_download_and_extraction(self):
        self.index['coverage_status'] = 'incomplete'
        self.assertEqual(self.gateway().retrieve(self.url, 'without_history')['decision'], 'withheld')
        self.fetcher.assert_not_called()
        self.extractor.assert_not_called()

    def test_profile_still_has_finite_download_cap(self):
        self.policy['max_bytes'] = 10 * 1024 * 1024 + 1
        with self.assertRaises(SourceGatewayError): self.gateway()

    def selected_pages(self, pages):
        self.policy['sources'][0]['pages'] = pages
        self.output['coverage'].update(pages_expected=len(pages), pages_processed=len(pages),
                                      document_pages=46, page_numbers=pages, scope='selected_pages')
        self.output['receipt'].update(document_pages=46, page_numbers=pages, scope='selected_pages')

    def test_selected_pages_are_bound_to_request_and_receipt(self):
        self.selected_pages([33,34,35])
        result = self.gateway().retrieve(self.url, 'without_history')
        self.assertEqual(result['decision'], 'allowed')
        self.extractor.assert_called_once_with(self.body, timeout_seconds=60, max_bytes=2_000_000,
                                              pages=[33,34,35])
        receipt = result['receipt']['pdf_extraction']
        self.assertEqual(receipt['page_numbers'], [33,34,35])
        self.assertEqual(receipt['scope'], 'selected_pages')
        self.assertEqual(receipt['unselected_pages_omitted'], 43)

    def test_wrong_page_scope_or_selection_is_withheld(self):
        self.selected_pages([33,34,35])
        original = deepcopy(self.output)
        for field, value in [('page_numbers',[1,2,3]),('scope','whole_document'),('document_pages',2)]:
            self.output = deepcopy(original)
            self.output['coverage'][field] = value
            self.assertEqual(self.gateway().retrieve(self.url,'with_history')['decision'], 'withheld')
            self.assertFalse((self.root/'cache').exists())

    def test_cache_cannot_substitute_a_different_page_selection(self):
        self.selected_pages([33])
        first = self.gateway().retrieve(self.url,'with_history')
        self.assertEqual(first['decision'], 'allowed')
        self.selected_pages([34])
        second = self.gateway().retrieve(self.url,'with_history')
        self.assertTrue(second['receipt']['cache_hit'])
        self.assertEqual(second['receipt']['pdf_extraction']['page_numbers'], [34])
        self.assertNotEqual(first['receipt']['policy_sha256'], second['receipt']['policy_sha256'])
        self.assertEqual(self.extractor.call_args.kwargs['pages'], [34])

    def test_invalid_page_policies_and_partial_history_reports_rejected(self):
        for pages in ([],[1,1],[2,1],[True],[151]):
            self.policy['sources'][0]['pages'] = pages
            with self.assertRaises(SourceGatewayError): self.gateway()
        self.policy['sources'][0]['pages'] = [1]
        self.policy['sources'][0]['kind'] = 'assigned_history'
        with self.assertRaises(SourceGatewayError): self.gateway()

    def exclusion(self, **values):
        return {'identifiers': [], 'aliases': [], 'urls': [], 'text_fragments': [],
                'text_fingerprints': [], **values}

    def test_current_case_identity_is_blocked_in_both_conditions_before_fetch(self):
        self.policy['context_exclusions'] = self.exclusion(identifiers=['CURRENTCASE123'])
        for condition in ('without_history','with_history'):
            result=self.gateway().retrieve(self.url,condition,query='CURRENTCASE123 facts')
            self.assertEqual(result['decision'],'blocked')
            self.assertEqual(result['receipt']['reason'],'current_context_restricted')
            self.assertNotIn('CURRENTCASE123',json.dumps(result))
        self.fetcher.assert_not_called()
        self.extractor.assert_not_called()

    def test_current_case_fingerprint_remains_blocked_even_with_history(self):
        phrase='invented special current case evidence requires separate protection'
        self.policy['context_exclusions']=self.exclusion(text_fingerprints=[
            {'sha256':sha256(phrase.encode()).hexdigest(),'tokens':8}])
        self.output['screening_text']=phrase
        for condition in ('without_history','with_history'):
            result=self.gateway().retrieve(self.url,condition)
            self.assertEqual(result['decision'],'blocked')
            self.assertNotIn(phrase,json.dumps(result))
        self.assertFalse((self.root/'cache').exists())

    def test_new_context_exclusion_rescreens_old_cache(self):
        self.output['screening_text']='CURRENTCASE123'
        old=self.gateway().retrieve(self.url,'with_history')
        self.assertEqual(old['decision'],'allowed')
        self.policy['context_exclusions']=self.exclusion(identifiers=['CURRENTCASE123'])
        current=self.gateway().retrieve(self.url,'with_history')
        self.assertEqual(current['decision'],'blocked')
        self.assertTrue(current['receipt']['cache_hit'])
        self.assertNotEqual(old['receipt']['policy_sha256'],current['receipt']['policy_sha256'])

    def test_invalid_protected_context_rejected_without_weakening_index(self):
        self.policy['context_exclusions']=self.exclusion(text_fingerprints=[{'sha256':'bad','tokens':8}])
        with self.assertRaises(SourceGatewayError):self.gateway()

    def test_selected_clean_text_does_not_release_unselected_raw_content(self):
        self.body=b'%PDF-1.7\nPROTECTEDCASE123 on an unselected page\n%%EOF'
        self.policy['sources'][0]['content_sha256']=sha256(self.body).hexdigest()
        self.output['receipt']['document_sha256']=sha256(self.body).hexdigest()
        self.fetcher.return_value={'url':self.url,'content_type':'application/pdf','body':self.body}
        self.selected_pages([33])
        self.protected('held_out')
        result=self.gateway().retrieve(self.url,'with_history')
        self.assertEqual(result['decision'],'allowed')
        self.assertNotIn('PROTECTEDCASE123',json.dumps(result))
        self.assertEqual(result['content']['text'],self.output['visible_text'])

    def test_visible_text_is_checked_even_if_auxiliary_channel_omits_it(self):
        self.selected_pages([33])
        self.protected('held_out')
        self.output['visible_text']='PROTECTEDCASE123'
        self.output['screening_text']='Generic metadata'
        result=self.gateway().retrieve(self.url,'with_history')
        self.assertEqual(result['decision'],'blocked')
        self.assertNotIn('content',result)


if __name__ == '__main__':
    unittest.main()
