"""Adversarial retrieval fixtures never contact a network or provider."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest

from v3.source_gateway import FrozenSourceGateway, SourceGatewayError, _normal


class SourceGatewayTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.url = "https://reference.example.org/manual"
        self.text = "General engineering references describe observation uncertainty."
        self.policy = {"schema_version": 1, "sources": [self.source(self.url, self.text)],
                       "max_bytes": 10000, "timeout_seconds": 10}
        self.index = {"schema_version": 1, "coverage_status": "reviewed", "held_out": [],
                      "assigned_history": [], "ambiguous_patterns": []}
        self.calls = []

    def source(self, url, text, kind="background", source_id="engineering-reference"):
        return {"source_id": source_id, "url": url, "kind": kind, "content_sha256": sha256(text.encode()).hexdigest()}

    def entry(self, **kwargs):
        return {"identifiers": [], "aliases": [], "urls": [], "text_fragments": [], "text_fingerprints": [], **kwargs}

    def gateway(self, text=None, policy=None, index=None, fetcher=None):
        text = self.text if text is None else text
        def fetch(url, size, timeout):
            self.calls.append(url)
            return {"url": url, "content_type": "text/plain", "body": text.encode()}
        return FrozenSourceGateway(policy or self.policy, index or self.index, root=self.root,
                                   fetcher=fetcher or fetch)

    def test_shared_background_is_equal_and_cached_receipt_is_rescreened(self):
        gateway = self.gateway()
        first = gateway.retrieve(self.url, "without_history", query="sensor uncertainty")
        second = gateway.retrieve(self.url, "with_history", query="sensor uncertainty")
        self.assertEqual(first["decision"], "allowed")
        self.assertEqual(first["content"], second["content"])
        self.assertTrue(second["receipt"]["cache_hit"])
        self.assertEqual(len(self.calls), 1)
        index = deepcopy(self.index)
        index["held_out"] = [self.entry(text_fragments=["observation uncertainty"])]
        blocked = self.gateway(index=index).retrieve(self.url, "with_history")
        self.assertEqual(blocked["decision"], "blocked")
        self.assertNotIn("content", blocked)
        self.assertEqual(len(self.calls), 1)

    def test_queries_titles_snippets_and_encoded_identifiers_block_before_fetch(self):
        index = deepcopy(self.index)
        index["held_out"] = [self.entry(identifiers=["SECRETCASE123"], aliases=["Private flight alias"])]
        for metadata in ({"query": "SECRETCASE123 cause"}, {"title": "Private flight alias report"},
                         {"snippet": "ＳＥＣＲＥＴＣＡＳＥ１２３"}, {"query": "%53%45%43%52%45%54CASE123"},
                         {"query": "SECRET\u200bCASE123"}, {"snippet": "SECRET\u202eCASE123"}):
            result = self.gateway(index=index).retrieve(self.url, "with_history", **metadata)
            self.assertEqual(result["decision"], "blocked")
            self.assertNotIn("SECRETCASE123", json.dumps(result))
            self.assertNotIn("Private flight alias", json.dumps(result))
        self.assertFalse(self.calls)
        self.assertNotIn("SECRETCASE123", "".join(p.read_text() for p in self.root.rglob("*.json")))

    def test_source_metadata_and_inline_markup_are_screened_before_release(self):
        self.index["held_out"] = [self.entry(identifiers=["SECRETCASE123"])]
        self.policy["sources"][0]["source_id"] = "SECRETCASE123"
        gateway = self.gateway()
        self.assertEqual(gateway.safe_sources("with_history"), [])
        self.assertEqual(gateway.retrieve(self.url, "with_history")["decision"], "blocked")
        self.assertFalse(self.calls)
        markup = "SECRET<b>CASE123</b>"
        self.policy["sources"] = [self.source(self.url, markup)]
        def fetch(url, size, timeout):
            return {"url": url, "content_type": "text/html", "body": markup.encode()}
        result = self.gateway(fetcher=fetch).retrieve(self.url, "with_history")
        self.assertEqual(result["decision"], "blocked")
        self.assertNotIn("content", result)
        self.assertFalse((self.root / "cache").exists())

    def test_credential_query_is_blocked_before_fetch_without_echo(self):
        result = self.gateway().retrieve(self.url + "?api_key=private-token", "with_history")
        self.assertEqual(result["decision"], "blocked")
        self.assertNotIn("private-token", json.dumps(result))
        self.assertFalse(self.calls)

    def test_mirrored_answer_text_and_private_fingerprint_are_blocked(self):
        text = "Reference prose says the special hidden cause was a fractured widget shaft."
        self.policy["sources"] = [self.source(self.url, text)]
        fragment = "the special hidden cause"
        index = deepcopy(self.index)
        index["held_out"] = [self.entry(text_fingerprints=[{"tokens": 4, "sha256": sha256(_normal(fragment).encode()).hexdigest()}])]
        result = self.gateway(text=text, index=index).retrieve(self.url, "without_history")
        self.assertEqual(result["decision"], "blocked")
        self.assertNotIn("fractured", json.dumps(result))
        self.assertFalse((self.root / "cache").exists())

    def test_assigned_history_and_same_hash_mirror_are_denied_to_control(self):
        second = "https://reference.example.org/training"
        self.policy["sources"].append(self.source(second, self.text, "assigned_history", "training-report"))
        gateway = self.gateway()
        self.assertEqual(gateway.safe_sources("without_history"), [])
        self.assertEqual(len(gateway.safe_sources("with_history")), 2)
        self.assertEqual(gateway.retrieve(self.url, "without_history")["decision"], "blocked")
        self.assertEqual(gateway.retrieve(second, "without_history")["decision"], "blocked")
        self.assertFalse(self.calls)
        self.assertEqual(gateway.retrieve(second, "with_history")["decision"], "allowed")

    def test_incomplete_or_ambiguous_screening_is_withheld_not_silently_allowed(self):
        index = deepcopy(self.index); index["coverage_status"] = "incomplete"
        result = self.gateway(index=index).retrieve(self.url, "with_history")
        self.assertEqual(result["decision"], "withheld")
        self.assertEqual(result["receipt"]["reason"], "screening_coverage_incomplete")
        index = deepcopy(self.index); index["ambiguous_patterns"] = ["uncertain private match"]
        result = self.gateway(index=index).retrieve(self.url, "with_history", snippet="uncertain private match")
        self.assertEqual(result["decision"], "withheld")
        self.assertFalse(self.calls)

    def test_redirect_cannot_bypass_approved_sources(self):
        def fetch(url, size, timeout):
            self.calls.append(url)
            return {"redirect": "https://unapproved.example.org/secret"}
        result = self.gateway(fetcher=fetch).retrieve(self.url, "with_history")
        self.assertEqual(result["decision"], "blocked")
        self.assertEqual(self.calls, [self.url])
        self.assertNotIn("unapproved.example", json.dumps(result))

    def test_changed_large_unsupported_and_private_address_sources_are_not_released(self):
        changed = self.gateway(text="different source version").retrieve(self.url, "with_history")
        self.assertEqual(changed["receipt"]["reason"], "source_version_changed")
        self.policy["max_bytes"] = 10
        large = self.gateway().retrieve(self.url, "with_history")
        self.assertEqual(large["receipt"]["reason"], "source_size_limit")
        blocked = self.gateway().retrieve("https://127.0.0.1/private", "with_history")
        self.assertEqual(blocked["decision"], "blocked")

    def test_development_discovery_is_automatically_screened_and_pinned(self):
        policy = {**self.policy, "sources": [], "mode": "development", "discovery_hosts": ["example.org"]}
        result = self.gateway(policy=policy).retrieve(self.url, "without_history")
        self.assertEqual(result["decision"], "allowed")
        self.assertFalse(result["content"]["formal_evaluation_eligible"])
        self.assertEqual(result["content"]["content_sha256"], sha256(self.text.encode()).hexdigest())
        self.assertEqual(len(list((self.root / "admissions").glob("*.json"))), 1)
        frozen = self.gateway(policy={**policy, "mode": "frozen"}).retrieve(self.url, "without_history")
        self.assertEqual(frozen["decision"], "withheld")

    def test_no_network_transport_is_enabled_by_default(self):
        gateway = FrozenSourceGateway(self.policy, self.index, root=self.root)
        self.assertEqual(gateway.retrieve(self.url, "with_history")["decision"], "withheld")


class PDFSourceGatewayTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.url = 'https://reference.example.org/engineering.pdf'
        self.index = {'schema_version':1,'coverage_status':'reviewed','held_out':[],
                      'assigned_history':[],'ambiguous_patterns':[]}

    def pdf(self, text='General engineering reference.', *, title=None, compressed=False, encrypted=False, image=False):
        from io import BytesIO
        try:
            from pypdf import PdfWriter
            from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
        except ImportError:
            self.skipTest('Optional pypdf dependency is unavailable; missing-parser behavior is tested separately.')
        writer=PdfWriter();page=writer.add_blank_page(width=300,height=300)
        font=DictionaryObject({NameObject('/Type'):NameObject('/Font'),NameObject('/Subtype'):NameObject('/Type1'),NameObject('/BaseFont'):NameObject('/Helvetica')})
        page[NameObject('/Resources')]=DictionaryObject({NameObject('/Font'):DictionaryObject({NameObject('/F1'):writer._add_object(font)})})
        stream=DecodedStreamObject();stream.set_data(('BT /F1 12 Tf 10 250 Td ('+text+') Tj ET').encode())
        if compressed:stream=stream.flate_encode()
        page[NameObject('/Contents')]=writer._add_object(stream)
        if title:writer.add_metadata({'/Title':title})
        if image:
            obj=DecodedStreamObject();obj.set_data(b'not-an-image')
            obj[NameObject('/Subtype')]=NameObject('/Image')
            page['/Resources'][NameObject('/XObject')]=DictionaryObject({NameObject('/I1'):writer._add_object(obj)})
        if encrypted:writer.encrypt('fixture-password')
        output=BytesIO();writer.write(output);return output.getvalue()

    def gateway(self, body, *, index=None, limit=10000):
        policy={'schema_version':1,'max_bytes':limit,'timeout_seconds':2,'sources':[
            {'source_id':'pdf-reference','url':self.url,'kind':'background','content_sha256':sha256(body).hexdigest()}]}
        return FrozenSourceGateway(policy,index or self.index,root=self.root,
            fetcher=lambda *args:{'url':self.url,'content_type':'application/pdf','body':body})

    def test_text_and_flate_pdf_screened_then_cached_without_binary_release(self):
        for compressed in (False,True):
            body=self.pdf(compressed=compressed)
            gateway=self.gateway(body)
            first=gateway.retrieve(self.url,'without_history')
            self.assertEqual(first['decision'],'allowed')
            self.assertIn('General engineering reference.',first['content']['text'])
            self.assertNotIn('%PDF-',first['content']['text'])
            second=gateway.retrieve(self.url,'with_history')
            self.assertTrue(second['receipt']['cache_hit'])
            self.assertEqual(first['content'],second['content'])

    def test_pdf_text_and_metadata_answers_block_without_caching(self):
        index=deepcopy(self.index)
        index['held_out']=[{'identifiers':['PRIVATECASE123'],'aliases':[],'urls':[],
                           'text_fragments':[],'text_fingerprints':[]}]
        for body in (self.pdf('PRIVATECASE123 hidden answer',compressed=True),self.pdf(title='PRIVATECASE123 hidden title')):
            result=self.gateway(body,index=index).retrieve(self.url,'with_history')
            self.assertEqual(result['decision'],'blocked')
            self.assertNotIn('PRIVATECASE123',json.dumps(result))
            self.assertFalse((self.root/'cache').exists())

    def test_cached_pdf_metadata_is_rescreened_before_release(self):
        body=self.pdf(title='PRIVATECASE123 fixture title')
        self.assertEqual(self.gateway(body).retrieve(self.url,'with_history')['decision'],'allowed')
        index=deepcopy(self.index)
        index['held_out']=[{'identifiers':['PRIVATECASE123'],'aliases':[],'urls':[],
                           'text_fragments':[],'text_fingerprints':[]}]
        result=self.gateway(body,index=index).retrieve(self.url,'with_history')
        self.assertEqual(result['decision'],'blocked')
        self.assertTrue(result['receipt']['cache_hit'])
        self.assertNotIn('PRIVATECASE123',json.dumps(result))

    def test_encrypted_malformed_and_image_pdfs_are_explicitly_withheld(self):
        for body,reason in ((self.pdf(encrypted=True),'pdf_encrypted'),
                            (b'%PDF-1.4\nmalformed\n%%EOF','pdf_unreadable'),
                            (self.pdf(image=True),'pdf_unsupported_content')):
            result=self.gateway(body).retrieve(self.url,'with_history')
            self.assertEqual(result['decision'],'withheld')
            self.assertEqual(result['receipt']['reason'],reason)
            self.assertNotIn('content',result)
            self.assertFalse((self.root/'cache').exists())

    def test_compressed_expansion_exceeding_capacity_is_withheld(self):
        body=self.pdf('X'*100000,compressed=True)
        self.assertLess(len(body),10000)
        result=self.gateway(body).retrieve(self.url,'with_history')
        self.assertEqual(result['decision'],'withheld')
        self.assertEqual(result['receipt']['reason'],'pdf_capacity_limit')
        self.assertFalse((self.root/'cache').exists())

    def test_missing_optional_pdf_parser_fails_closed(self):
        import builtins
        from unittest.mock import patch
        original=builtins.__import__
        def missing(name,*args,**kwargs):
            if name=='pypdf':raise ImportError('fixture missing optional parser')
            return original(name,*args,**kwargs)
        body=b'%PDF-1.4\n%%EOF'
        with patch('builtins.__import__',side_effect=missing):
            result=self.gateway(body).retrieve(self.url,'with_history')
        self.assertEqual(result['decision'],'withheld')
        self.assertEqual(result['receipt']['reason'],'pdf_parser_unavailable')


if __name__ == "__main__":
    unittest.main()
