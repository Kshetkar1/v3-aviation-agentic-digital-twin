"""Independent whole-history wire-size probes; invented text and no network."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from v3.engine import ROLES, ScriptedProviders, demo, run, RunError
from v3.model_contracts import digest
from v3.providers import ProviderError
from v3.study_service import history_context


def long_observation(size=40000):
    base=demo()['narrative']
    return base+' '+('x'*(size-len(base)-1))


def notebook(char='x', *, caveats=True):
    report='report-'+'a'*24
    notes=[{'text':char*1990+str(i),'quote':char*4990+str(i),'report_id':report,
            'quote_fields':['narr_accp'],'status':'model_interpretation_not_independently_verified'}
           for i in range(24)]
    return {'version_id':'f'*64,'role_states':{
        role['id']:{'after':{'notes':deepcopy(notes) if role['id']=='general' else []},
                    'limitations':['A retained note is a hypothesis, not a verified current cause.'] if role['id']=='general' and caveats else [],
                    'limitation_sources':[{'report_id':report,'text':'A retained note is a hypothesis, not a verified current cause.'}]
                         if role['id']=='general' and caveats else []}
        for role in ROLES}}


def references():
    return [{'id':'background'+str(i),'title':'Invented generic background',
             'url':'https://example.com/'+str(i),'text':'reference '*5000} for i in range(2)]


def independent_body(kind, actor, task):
    prompt=json.dumps(task,ensure_ascii=False,allow_nan=False)
    if kind=='openai':
        return {'model':'fixture-'+actor,'input':prompt,'store':False,'max_output_tokens':6000,
                'reasoning':{'effort':'low'}}
    return {'model':'fixture-'+actor,'max_tokens':6000,
            'messages':[{'role':'user','content':prompt}], 'output_config':{'effort':'low'}}


class WireProbe(ScriptedProviders):
    def __init__(self,kind='openai'):
        self.kind=kind;self.calls=[]
        self.configuration={'models':{actor:{'provider':kind,'model_id':'fixture-'+actor}
                                       for actor in ('astra','fable')}}

    def complete(self,actor,stage,task):
        body=independent_body(self.kind,actor,task)
        size=len(json.dumps(body,allow_nan=False).encode('utf-8'))
        self.calls.append({'actor':actor,'stage':stage,'task':deepcopy(task),'wire_bytes':size})
        if size>400000:
            raise ProviderError('Invented offline probe exceeded unchanged wire cap.',request_sent=False)
        return super().complete(actor,stage,task)


class HistoryWirePackingTests(unittest.TestCase):
    def execute(self, kind='openai', char='x', *, shared=True, research=True, provider=None):
        version=notebook(char);before=deepcopy(version);narrative=long_observation()
        history,selection=history_context(version,narrative)
        original=deepcopy(history);provider=provider or WireProbe(kind)
        refs=references() if shared else None
        def lookup(role,context):
            return {'references':references(),'receipts':[
                {'source_id':r['id'],'status':'allowed','reason':'Invented control','policy_sha256':'1'*64}
                for r in references()]}
        with patch('v3.providers.urlopen',side_effect=AssertionError('No network')):
            result=run(narrative,mode='live',condition='with_history',providers=provider,
                       historical_knowledge=history,shared_references=refs,research=lookup if research else None)
        self.assertEqual(version,before);self.assertEqual(history,original)
        return result,provider,history,selection

    def assert_packing(self,result,provider,history):
        general=next(c for c in provider.calls if c['stage']=='specialist:general')
        receipt=result['historical_context_packing']['general']
        state=general['task']['context']['historical_knowledge']['state']
        sent=state['after']['notes'];all_notes=history['role_states']['general']['after']['notes']
        self.assertLess(len(sent),len(all_notes));self.assertGreater(len(sent),0)
        self.assertEqual(state['after']['note_count'],len(sent))
        self.assertEqual(state['after']['report_ids'],sorted({n['report_id'] for n in sent}))
        self.assertEqual(state['limitations'],history['role_states']['general']['limitations'])
        self.assertTrue(all(n in all_notes for n in sent),'Only whole original notes are retained')
        self.assertEqual(receipt['included_note_ids'],[digest(n) for n in sent])
        self.assertEqual(receipt['omitted_note_ids'],[digest(n) for n in all_notes if n not in sent])
        self.assertEqual(general['task']['context']['historical_note_ids'],receipt['included_note_ids'])
        self.assertEqual(receipt['wire_bytes'],general['wire_bytes'])
        self.assertEqual(receipt['limit_bytes'],400000)
        self.assertLessEqual(max(c['wire_bytes'] for c in provider.calls),400000)
        self.assertEqual(result['historical_note_usage']['general']['status'],'not_reported')
        for call in provider.calls:
            if call['stage']=='coordinate':
                self.assertNotIn('historical_knowledge',call['task']['context'])
                self.assertNotIn('historical_notes',json.dumps(call['task']))
        self.assertEqual(result['historical_learning'],history | {'learning_effect':'notes_added'})

    def test_ascii_static_and_retrieved_references_pack_actual_request_for_both_providers(self):
        for kind in ('openai','anthropic'):
            with self.subTest(kind=kind):
                result,provider,history,_=self.execute(kind)
                self.assertEqual(result['status'],'completed')
                self.assert_packing(result,provider,history)
                general=next(c for c in provider.calls if c['stage']=='specialist:general')
                self.assertEqual(general['task']['context']['shared_references'],references())
                self.assertEqual(general['task']['context']['researched_references'],references())
                self.assertEqual(general['task']['context']['current_narrative'],long_observation())

    def test_unicode_is_sized_after_real_json_escaping_without_truncation(self):
        for kind in ('openai','anthropic'):
            with self.subTest(kind=kind):
                result,provider,history,_=self.execute(kind,'é',shared=False,research=False)
                self.assertEqual(result['status'],'completed')
                self.assert_packing(result,provider,history)

    def test_known_static_base_overflow_rejects_before_any_model_call(self):
        version=notebook();history,_=history_context(version,long_observation())
        provider=WireProbe()
        refs=[{'id':'ref'+str(i),'title':'Invented Unicode source','url':'https://example.com/'+str(i),
               'text':'é'*40000} for i in range(3)]
        lookup=unittest.mock.Mock(side_effect=AssertionError('No research call before static sizing'))
        with patch('v3.providers.urlopen',side_effect=AssertionError('No network')):
            with self.assertRaisesRegex(RunError,'without historical notes'):
                run(long_observation(),mode='live',condition='with_history',providers=provider,
                    historical_knowledge=history,shared_references=refs,research=lookup)
        self.assertEqual(provider.calls,[]);lookup.assert_not_called()

    def test_new_retrieved_base_overflow_stops_at_that_specialist_not_before_prior_work(self):
        history,_=history_context(notebook(),long_observation());provider=WireProbe()
        refs=[{'id':'ref'+str(i),'title':'Invented Unicode source','url':'https://example.com/'+str(i),
               'text':'é'*40000} for i in range(3)]
        def lookup(role,context):
            return {'references':refs,'receipts':[
                {'source_id':r['id'],'status':'allowed','reason':'Invented control','policy_sha256':'1'*64}
                for r in refs]}
        with self.assertRaisesRegex(RunError,'without historical notes') as raised:
            run(long_observation(),mode='live',condition='with_history',providers=provider,
                historical_knowledge=history,research=lookup)
        self.assertEqual([c['stage'] for c in provider.calls],['coordinate','coordinate'])
        partial=raised.exception.partial
        self.assertTrue(any(e['stage']=='source_research' and e['status']=='completed' for e in partial['events']))
        self.assertTrue(any(e['stage'].startswith('specialist:') and e['status']=='failed'
                            and e['historical_context_packing']['base_wire_bytes']>400000 for e in partial['events']))

    def test_used_note_attribution_accepts_only_ids_actually_sent(self):
        class ReportingProbe(WireProbe):
            def complete(inner,actor,stage,task):
                packet=super(ReportingProbe,inner).complete(actor,stage,task)
                if stage.startswith('specialist:'):
                    packet['data']['learning_notes_used']=task['context'].get('historical_note_ids',[])[:1]
                return packet
        result,provider,_,_=self.execute(provider=ReportingProbe())
        provided=result['historical_context_packing']['general']['included_note_ids']
        self.assertEqual(result['historical_note_usage']['general']['note_ids'],provided[:1])
        self.assertEqual(result['historical_note_usage']['general']['status'],'model_reported')

    def test_omitted_note_attribution_is_rejected_without_rewriting_saved_response(self):
        original=notebook();all_ids={digest(n) for n in original['role_states']['general']['after']['notes']}
        class WrongReport(WireProbe):
            def complete(inner,actor,stage,task):
                packet=super(WrongReport,inner).complete(actor,stage,task)
                if stage=='specialist:general':
                    omitted=all_ids-set(task['context'].get('historical_note_ids',[]))
                    packet['data']['learning_notes_used']=[sorted(omitted)[0]]
                return packet
        with self.assertRaisesRegex(RunError,'not provided') as raised:self.execute(provider=WrongReport())
        partial=raised.exception.partial
        event=next(e for e in partial['events'] if e['stage']=='specialist:general')
        self.assertIn('learning_notes_used',event['output']['result'])
        self.assertEqual(event['status'],'rejected','The returned packet is retained and explicitly rejected by validation')

    def test_qualifiers_that_cannot_fit_are_not_stripped_to_squeeze_in_notes(self):
        version=notebook();role=version['role_states']['general'];original=deepcopy(version)
        role['limitations']=[('é'*1980)+str(i) for i in range(20)]
        role['limitation_sources']=[{'report_id':'report-'+'a'*24,'text':text} for text in role['limitations']]
        original=deepcopy(version);history,_=history_context(version,long_observation())
        self.assertTrue(history['role_states']['general']['after']['notes'])
        provider=WireProbe();refs=references()
        def lookup(role,context):
            return {'references':refs,'receipts':[
                {'source_id':ref['id'],'status':'allowed','reason':'Invented control','policy_sha256':'1'*64}
                for ref in refs]}
        result=run(long_observation(),mode='live',condition='with_history',providers=provider,
                   historical_knowledge=history,shared_references=refs,research=lookup)
        general=next(c for c in provider.calls if c['stage']=='specialist:general')
        receipt=result['historical_context_packing']['general']
        self.assertEqual(receipt['included_note_ids'],[])
        self.assertEqual(len(receipt['omitted_note_ids']),len(history['role_states']['general']['after']['notes']))
        self.assertNotIn('historical_knowledge',general['task']['context'])
        self.assertEqual(version,original)
        self.assertEqual(result['status'],'completed')

    def test_stop_arriving_during_packing_prevents_specialist_dispatch(self):
        from v3.history_packing import pack_history_task
        from v3.progress import RunCancelled
        history,_=history_context(notebook(),long_observation())
        provider=WireProbe();stopped=[]
        def pack_then_stop(*args,**kwargs):
            value=pack_history_task(*args,**kwargs)
            stopped.append(True)
            return value
        def cancel():
            if stopped:raise RunCancelled('Stopped during offline packing')
        with patch('v3.history_packing.pack_history_task',side_effect=pack_then_stop):
            with self.assertRaises(RunError) as caught:
                run(long_observation(),mode='live',condition='with_history',providers=provider,
                    historical_knowledge=history,cancel_check=cancel)
        self.assertEqual(caught.exception.partial['status'],'cancelled')
        self.assertEqual([c['stage'] for c in provider.calls],['coordinate','coordinate'])
