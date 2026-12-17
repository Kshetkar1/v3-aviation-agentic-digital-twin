import unittest
from v3.source_relevance import assess, METHOD_ID
from v3.broad_research import passages

class SourceRelevanceTests(unittest.TestCase):
    def test_short_irrelevant_body_does_not_bypass(self):
        self.assertEqual(passages('Italian airport runway closure. General information.',
                                 'pushback visual separation procedures'), [])
    def test_generic_words_alone_do_not_match(self):
        self.assertFalse(assess('General engineering reference with procedures and information.',
                               'beam loading reference')['allowed'])
    def test_saved_query_rejects_unrelated_notam(self):
        query='airport apron pushback clearance standards aircraft tail swept path holding position separation ramp control coordination'
        self.assertFalse(assess('AIRCRAFT STAND CLOSED. Airport control coordination. General standards apply.',query)['allowed'])
        self.assertTrue(assess('During pushback, monitor tail clearance and separation on the apron.',query)['allowed'])
    def test_query_order_does_not_change_admission(self):
        a=assess('Tail clearance during pushback on an apron.', 'airport pushback tail clearance apron')
        b=assess('Tail clearance during pushback on an apron.', 'apron clearance tail pushback airport')
        self.assertEqual(a['allowed'],b['allowed'])
    def test_inflection_and_phrase_normalization(self):
        self.assertTrue(assess('Push-back requires visual separation.', 'pushback visual separation')['allowed'])
        self.assertTrue(assess('Beam loads are bounded.', 'beam loading reference')['allowed'])
    def test_no_substring_match(self):
        self.assertFalse(assess('The steamboat is ready.', 'beam')['allowed'])
    def test_boilerplate_query_fails_closed(self):
        result=assess('Some source text.', 'find general information reference')
        self.assertFalse(result['allowed'])
        self.assertEqual(result['method_id'],METHOD_ID)
    def test_only_core_paragraph_admits_neighbours_and_offsets_exact(self):
        text='Unrelated opening.\n\nBeam loading limits.\n\nQualification.\n\nUnrelated final.'
        spans=passages(text,'beam loading reference')
        self.assertEqual(len(spans),1)
        start,end=spans[0]
        self.assertEqual(text[start:end], 'Unrelated opening.\n\nBeam loading limits.\n\nQualification.')
        self.assertNotIn('Unrelated final',text[start:end])
    def test_long_query_padding_keeps_relevant_two_concepts(self):
        query='airport apron pushback clearance standards aircraft tail swept path holding position separation ramp control coordination'
        text='During push-back, ground personnel monitor wingtip clearance and stop movement if obstacles approach.'
        self.assertTrue(assess(text,query)['allowed'])
        self.assertTrue(passages(text,query))
    def test_holding_not_equated_with_cargo_holds(self):
        self.assertEqual(assess('Cargo holds are closed.', 'holding separation')['matched_terms'],[])
    def test_cached_irrelevant_source_is_rechecked_end_to_end(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from v3.source_gateway import FrozenSourceGateway
        from v3.source_discovery import RawSourceDiscovery
        from v3.discovery_cache import DiscoveryCache
        from v3.search_cache import CachedSearchBackend
        from v3.broad_research import BroadResearch
        with TemporaryDirectory() as temp:
            root=Path(temp).resolve()/'runtime'
            policy={'schema_version':1,'sources':[],'max_bytes':10000,'timeout_seconds':10}
            index={'schema_version':1,'coverage_status':'reviewed','held_out':[], 'assigned_history':[], 'ambiguous_patterns':[]}
            gw=FrozenSourceGateway(policy,index,root=root/'gateway')
            url='https://manuals.example.org/notices'
            def backend(request):
                return {'request_sha256':request['request_sha256'],'results':[{'url':url,'title':'Pushback separation reference','snippet':'Useful pushback information'}]}
            search=RawSourceDiscovery(gw,CachedSearchBackend(backend,root/'search','fixture'),'fixture')
            calls=[]
            def fetch(target,*_):
                calls.append(target)
                return {'url':target,'content_type':'text/plain','body':b'Airport runway closure and general information.'}
            research=BroadResearch(gw,search,lambda *_:['pushback visual separation'],DiscoveryCache(root/'cache'),fetcher=fetch)
            self.assertEqual(research('general',{})['references'],[])
            self.assertEqual(research('general',{})['references'],[])
            self.assertEqual(len(calls),1)
            import json
            audits=[json.loads(p.read_text()) for p in (root/'gateway/broad/audits').glob('*.json')]
            self.assertEqual(len(audits),2)
            for audit in audits:
                self.assertTrue(any(r.get('reason')=='insufficient_query_topic_body_match' for r in audit['records']))
    def test_short_text_retains_complete_context(self):
        text='Beam loading limits and units.'
        self.assertEqual(passages(text,'beam loading'),[(0,len(text))])
    def test_long_paragraph_not_clipped(self):
        self.assertEqual(passages('beam loading '*1000,'beam loading',100),[])

if __name__=='__main__': unittest.main()
