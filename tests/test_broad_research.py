from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from v3.source_gateway import FrozenSourceGateway
from v3.source_discovery import RawSourceDiscovery
from v3.discovery_cache import DiscoveryCache
from v3.search_cache import CachedSearchBackend
from v3.broad_research import BroadResearch, passages, _fit_windows

class BroadResearchTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve()/'runtime'
        self.policy={'schema_version':1,'sources':[],'max_bytes':10000,'timeout_seconds':10}
        entry={'identifiers':['SECRETCASE42'],'aliases':[],'urls':[],'text_fragments':['hidden final answer'],'text_fingerprints':[]}
        self.index={'schema_version':1,'coverage_status':'reviewed','held_out':[entry],'assigned_history':[],'ambiguous_patterns':[]}
        self.cache=DiscoveryCache(self.root/'cache');self.network=[];self.queries=[]
    def build(self,body=b'General beam engineering principles and load conditions.',query='beam loading reference',url='https://manuals.example.org/beam'):
        gw=FrozenSourceGateway(deepcopy(self.policy),deepcopy(self.index),root=self.root/'gateway')
        def backend(request):
            self.queries.append(request)
            return {'request_sha256':request['request_sha256'],'results':[{'url':url,'title':'Engineering reference','snippet':'Beam loading principles'}]}
        wrapped=CachedSearchBackend(backend,self.root/'query-cache','offline-fixture')
        search=RawSourceDiscovery(gw,wrapped,'offline-fixture')
        def fetch(target,*_):
            self.network.append(target);return {'url':target,'content_type':'text/plain','body':body}
        return BroadResearch(gw,search,lambda role,context:[query],self.cache,fetcher=fetch)
    def test_unlisted_source_full_screen_then_cached_without_fetch(self):
        engine=self.build();first=engine('structures',{'condition':'without_history'})
        self.assertEqual(len(first['references']),1);self.assertEqual(len(self.network),1)
        second=engine('structures',{'condition':'without_history'})
        self.assertEqual(second['references'],first['references']);self.assertEqual(len(self.network),1)
        self.assertEqual(len(self.queries),1)
        self.assertFalse(engine.formal_evaluation_eligible)
    def test_full_body_answer_is_not_released_or_cached(self):
        result=self.build(body=b'Beam manual. The hidden final answer is disclosed here.')('structures',{})
        self.assertEqual(result['references'],[])
        self.assertNotIn('hidden final answer',str(result))
        self.assertFalse(list((self.root/'cache').glob('versions/*.json')))
    def test_case_query_stops_before_search_and_fetch(self):
        result=self.build(query='SECRETCASE42')('general',{})
        self.assertEqual(result['references'],[]);self.assertFalse(self.network);self.assertFalse(self.queries)
    def test_case_domain_does_not_fetch(self):
        result=self.build(url='https://ntsb.gov/report')('general',{})
        self.assertEqual(result['references'],[]);self.assertFalse(self.network)
    def test_changed_policy_rescreens_cached_body(self):
        self.build()('structures',{})
        self.index['held_out'][0]['text_fragments'].append('beam engineering principles')
        result=self.build()('structures',{})
        self.assertEqual(result['references'],[]);self.assertEqual(len(self.network),1)
    def test_redirect_target_cannot_use_known_ntsb_policy_entry(self):
        from hashlib import sha256
        body=b'General standards.'
        self.policy['sources']=[{'source_id':'old-entry','url':'https://ntsb.gov/old',
            'kind':'background','content_sha256':sha256(body).hexdigest()}]
        engine=self.build()
        self.assertIsNone(engine._gateway('https://manuals.example.org/beam',None)._approved_source('https://ntsb.gov/old'))
    def test_fresh_screen_does_not_substitute_older_gateway_cache(self):
        from hashlib import sha256
        from datetime import datetime,timezone
        good=b'General beam engineering principles and load conditions.'
        bad=b'The hidden final answer is here.'
        url='https://manuals.example.org/beam'
        self.policy['sources']=[{'source_id':'known','url':url,'kind':'background',
            'content_sha256':sha256(good).hexdigest()}]
        engine=self.build();gateway=engine._gateway(url,None)
        legacy=gateway.root/'cache';legacy.mkdir(parents=True)
        import json
        (legacy/(sha256(good).hexdigest()+'.json')).write_text(json.dumps({'content_sha256':sha256(good).hexdigest(),'body_encoding':'utf8','content_type':'text/plain','body':good.decode()}))
        def false_previous_receipt(meta,body,condition,policy):
            return {'decision':'allowed','content_sha256':sha256(body).hexdigest(),'condition':condition,'policy_sha256':policy}
        self.cache.store(url,bad,content_type='text/plain',retrieved_at=datetime.now(timezone.utc).isoformat(),condition='without_history',policy_sha256=gateway.policy_sha256,screen=false_previous_receipt)
        result=engine('structures',{})
        self.assertEqual(result['references'],[])

    def test_policy_change_during_fetch_stops_release(self):
        from v3.broad_research import BroadResearchError
        engine=self.build()
        fetch=engine.fetcher
        def changed(*args):
            value=fetch(*args);engine.gateway.policy['max_bytes']+=1;return value
        engine.fetcher=changed
        with self.assertRaises(BroadResearchError):engine('structures',{})
    def test_final_url_is_saved_and_rechecked(self):
        from hashlib import sha256
        body=b'General beam engineering principles and load conditions.'
        start='https://manuals.example.org/beam';final='https://manuals.example.org/final'
        self.policy['sources']=[{'source_id':'known-final','url':final,'kind':'background','content_sha256':sha256(body).hexdigest()}]
        engine=self.build()
        def redirected(url,*_):
            self.network.append(url)
            return {'redirect':final} if url==start else {'url':final,'content_type':'text/plain','body':body}
        engine.fetcher=redirected
        result=engine('structures',{})
        self.assertTrue(result['references'])
        # Removing the formerly approved redirect target must revoke reuse.
        self.policy['sources']=[]
        result=self.build()('structures',{})
        self.assertFalse(result['references'])
    def test_actual_engine_accepts_research_return_schema(self):
        from v3.engine import run,demo,ScriptedProviders
        engine=self.build();engine.discovery.max_searches=50
        # A fresh instance pins the deliberately larger shared query bound.
        old=engine.discovery
        engine.discovery=RawSourceDiscovery(engine.gateway,old.backend,'offline-fixture',max_searches=50)
        result=run(demo()['narrative'],providers=ScriptedProviders(),research=engine)
        self.assertEqual(result['status'],'completed')

    def test_many_paragraphs_reach_actual_specialist_requests(self):
        from unittest.mock import patch
        from v3.engine import run,demo,ScriptedProviders
        text=('Beam detail.\n\n'*80).encode()
        research=self.build(body=text)
        research.passage_limit=1000
        old=research.discovery
        research.discovery=RawSourceDiscovery(research.gateway,old.backend,'offline-fixture',max_searches=50)
        captured=[]
        class InspectProviders(ScriptedProviders):
            def complete(self,actor,stage,task):
                if stage.startswith('specialist:'):
                    captured.append(deepcopy(task['context'].get('researched_references')))
                return super().complete(actor,stage,task)
        with patch('socket.create_connection',side_effect=AssertionError('No network')):
            result=run(demo()['narrative'],providers=InspectProviders(),research=research)
        self.assertEqual(result['status'],'completed')
        self.assertTrue(captured)
        for references in captured:
            self.assertEqual(len(references),1)
            self.assertLessEqual(len(references[0]['text']),1000)
            self.assertTrue(text.decode().startswith(references[0]['text']))
        delivered=[event['output']['references'] for event in result['events'] if event['stage']=='source_research']
        self.assertEqual(delivered,captured)

    def test_child_gateway_failure_preserves_exact_planning_receipt_not_error_text(self):
        engine=self.build()
        receipt={'request':{'context':'private fixture prompt'},
                 'response':{'model':'fixture','usage':{'input_tokens':7},
                             'budget_receipt':{'reservation':{'fixture':'saved receipt'}}}}
        class Planner:
            last_planning_receipt=None
            def __call__(self,*args):
                self.last_planning_receipt=deepcopy(receipt)
                return ['beam loading reference']
        engine.planner=Planner()
        expected=ValueError('child gateway failed')
        original_cause=RuntimeError('fixture cause')
        def fail(*args,**kwargs):raise expected from original_cause
        engine._gateway=fail
        with self.assertRaises(ValueError) as caught:
            engine('structures',{})
        self.assertIs(caught.exception,expected)
        self.assertIs(caught.exception.__cause__,original_cause)
        self.assertEqual(str(caught.exception),'child gateway failed')
        self.assertNotIn('private fixture prompt',str(caught.exception))
        self.assertEqual(caught.exception.planning_receipt,receipt)
        engine.planner.last_planning_receipt['request']['context']='later mutation'
        self.assertEqual(caught.exception.planning_receipt,receipt)
        self.assertEqual(self.network,[])

    def test_oversized_metadata_is_withheld_before_fetch(self):
        engine=self.build()
        backend=engine.discovery.backend
        def long_title(request):
            out=backend(request);out['results'][0]['title']='x'*301;return out
        engine.discovery=RawSourceDiscovery(engine.gateway,long_title,'offline-long')
        result=engine('structures',{})
        self.assertEqual(result['references'],[]);self.assertFalse(self.network)
    def test_adjacent_short_paragraphs_are_packed_without_truncation(self):
        text=('Beam detail.\n\n'*80).encode()
        engine=self.build(body=text)
        engine.passage_limit=1000
        result=engine('structures',{})
        self.assertEqual(len(result['references']),1)
        selected=result['references'][0]['text']
        self.assertLessEqual(len(selected),1000)
        self.assertTrue(text.decode().startswith(selected))
        self.assertTrue(selected.endswith('Beam detail.'))
        self.assertNotIn('selected_passages_exceed_engine_capacity',str(result))

    def test_many_disjoint_windows_keep_fitting_complete_context(self):
        self.policy['max_bytes']=100000
        text='\n\n'.join(f'Before {i}.\n\nBeam mechanics {i}.\n\nQualified limit {i}.\n\n'+
                         ('Unrelated material. '*25+'\n\n')*3 for i in range(50)).strip()
        engine=self.build(body=text.encode())
        result=engine('structures',{})
        from v3.engine import _shared_reference_context
        self.assertEqual(len(result['references']),20)
        _shared_reference_context(result['references'])
        for reference in result['references']:
            start,end=map(int,reference['id'].rsplit('-',2)[1:])
            self.assertEqual(reference['text'],text[start:end])
            self.assertIn('Before ',reference['text'])
            self.assertIn('Qualified limit ',reference['text'])
        import json
        audits=[json.loads(path.read_text()) for path in (engine.gateway.root/'broad/audits').glob('*.json')]
        selection=next(record for record in audits[0]['records'] if 'selected_spans' in record)
        self.assertGreater(selection['passage_windows_omitted'],0)
        self.assertEqual(len(selection['selected_spans']),20)

    def test_existing_reference_capacity_keeps_one_whole_new_window(self):
        existing=[{'id':f'old-{i}','title':'Prior source','url':'https://manuals.example.org/prior',
                   'text':'A previously screened whole paragraph.'} for i in range(19)]
        before=deepcopy(existing)
        content={'source_id':'new-source','text':'Beam context one.\n\nBeam context two.'}
        candidate={'title':'New source','url':'https://manuals.example.org/new'}
        spans=[(0,17),(19,len(content['text']))]
        kept,refs=_fit_windows(existing,content,candidate,spans,'beam')
        self.assertEqual(kept,[(0,17)])
        self.assertEqual(refs[0]['text'],'Beam context one.')
        self.assertEqual(existing,before)
        self.assertEqual(_fit_windows(existing+refs,content,candidate,spans,'beam'),([],[]))

    def test_byte_capacity_skips_large_window_but_keeps_smaller_whole_window(self):
        existing=[{'id':f'old-{i}','title':'Prior source','url':'https://manuals.example.org/prior',
                   'text':'x'*13000} for i in range(18)]
        content={'source_id':'new','text':'Beam '+('x'*19995)+'\n\n'+'Beam small complete paragraph.'}
        candidate={'title':'New source','url':'https://manuals.example.org/new'}
        spans=[(0,20000),(20002,len(content['text']))]
        kept,refs=_fit_windows(existing,content,candidate,spans,'beam')
        self.assertEqual(kept,[spans[1]])
        self.assertEqual(refs[0]['text'],'Beam small complete paragraph.')
        from v3.engine import _shared_reference_context
        _shared_reference_context(existing+refs)

    def test_long_paragraph_is_not_silently_truncated(self):
        self.assertEqual(passages('beam '*10000,'beam',1000),[])
    def test_passages_keep_exact_source_offsets(self):
        text=('Intro context.\n\nBeam units and assumptions.\n\nQualification.\n\n'+'Other. '*300)*10
        spans=passages(text,'beam',1000)
        self.assertTrue(spans)
        self.assertLessEqual(sum(b-a for a,b in spans),1000)
        self.assertTrue(all(text[a:b] for a,b in spans))

if __name__=='__main__':unittest.main()
