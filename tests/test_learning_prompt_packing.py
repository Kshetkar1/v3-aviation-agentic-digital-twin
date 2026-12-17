"""Invented learning tasks only; no files, providers or live study changes."""
from copy import deepcopy
import json
import math
import unittest
from v3.model_contracts import digest
from v3.learning_prompt_packing import pack, unpack, validate, VERSION, LearningPromptPackingError


def task():
    notes=[{'text':'A lesson with uncertainty.', 'report_id':'r1', 'quote':'Exact α quote.',
            'quote_fields':['narr_accp'],'limits':['Cannot generalize.']},
           {'text':'A conflicting observation.', 'report_id':'r2', 'quote':'Different exact quote.',
            'quote_fields':['narr_accf'],'limits':['Only this context.']}]
    return {'instructions':'Existing instructions remain unchanged.',
            'context':{'complete_historical_reports':[{'report_id':'r3','narratives':{
                'narr_accp':'All early text.','narr_accf':'All factual text.','narr_cause':'Assigned historical finding.'}}],
                'prior_specialist_knowledge':{'notes':notes,'limitations':['All qualifications.'],
                    'limitation_sources':[{'report_id':'r1','text':'Cannot generalize.'}]},
                'prior_note_ids':{digest(n):deepcopy(n) for n in notes},'role':{'id':'general'}},
            'output_schema':{'revisions':[{'previous_note_id':'exact supplied ID'}]}}


class LearningPromptPackingTests(unittest.TestCase):
    def test_exact_roundtrip_reports_notes_qualifiers_ids_and_determinism(self):
        original=task();before=deepcopy(original);envelope=pack(original)
        self.assertEqual(envelope,pack(deepcopy(original)));self.assertEqual(original,before)
        self.assertEqual(envelope['packing_version'],VERSION)
        self.assertEqual(validate(envelope,original_task=original),envelope)
        self.assertEqual(json.dumps(unpack(envelope),ensure_ascii=False),json.dumps(original,ensure_ascii=False))
        self.assertEqual(envelope['packed_task']['context']['prior_specialist_knowledge'],original['context']['prior_specialist_knowledge'])
        self.assertEqual(envelope['packed_task']['context']['complete_historical_reports'],original['context']['complete_historical_reports'])
        self.assertEqual(list(envelope['packed_task']['context']['prior_note_ids']),list(original['context']['prior_note_ids']))
        self.assertEqual(list(envelope['packed_task']['context']['prior_note_ids'].values()),[0,1])
        receipt=envelope['receipt'];self.assertEqual(receipt['receipt_sha256'],digest({k:v for k,v in receipt.items() if k!='receipt_sha256'}))
        self.assertLess(receipt['packed_json_bytes'],receipt['original_json_bytes'])

    def test_empty_and_duplicate_notes_are_not_dropped_or_reordered(self):
        empty=task();empty['context']['prior_specialist_knowledge']['notes']=[];empty['context']['prior_note_ids']={}
        self.assertEqual(unpack(pack(empty)),empty)
        duplicate=task();duplicate['context']['prior_specialist_knowledge']['notes'].append(deepcopy(duplicate['context']['prior_specialist_knowledge']['notes'][0]))
        result=pack(duplicate);self.assertEqual(result['receipt']['note_count'],3);self.assertEqual(result['receipt']['reference_count'],2)
        self.assertEqual(unpack(result),duplicate)

    def test_copies_do_not_mutate_original_or_saved_envelope(self):
        original=task();envelope=pack(original);saved=deepcopy(envelope)
        restored=unpack(envelope);restored['context']['prior_note_ids'].clear()
        checked=validate(envelope);checked['packed_task']['context']['prior_specialist_knowledge']['notes'][0]['limits'].append('changed')
        self.assertEqual(envelope,saved);self.assertEqual(original,task())

    def test_invalid_indexes_booleans_hashes_versions_and_receipts_fail(self):
        original=pack(task());key=next(iter(original['packed_task']['context']['prior_note_ids']))
        for value in (-1,True,0.0,'0',[],{},99):
            bad=deepcopy(original);bad['packed_task']['context']['prior_note_ids'][key]=value
            with self.subTest(value=value),self.assertRaises(LearningPromptPackingError):unpack(bad)
        for mutation in ('version','envelope_field','receipt_field','hash','table','missing_ref'):
            bad=deepcopy(original)
            if mutation=='version':bad['packing_version']='other'
            elif mutation=='envelope_field':bad['extra']=True
            elif mutation=='receipt_field':bad['receipt']['note_count']=True
            elif mutation=='hash':bad['receipt']['receipt_sha256']='0'*64
            elif mutation=='table':bad['packed_task']['context']['prior_specialist_knowledge']['notes'][0]['quote']='forged'
            else:bad['packed_task']['context']['prior_note_ids'].pop(key)
            with self.subTest(mutation=mutation),self.assertRaises(LearningPromptPackingError):validate(bad)

    def test_source_hash_mismatch_missing_refs_and_different_wire_note_rejected(self):
        for mutation in ('wrong_key','missing_key','wrong_note','different_order','no_context','tuple','nonstring_key','nan'):
            original=task();ids=original['context']['prior_note_ids'];key=next(iter(ids))
            if mutation=='wrong_key':ids['0'*64]=ids.pop(key)
            elif mutation=='missing_key':ids.pop(key)
            elif mutation=='wrong_note':ids[key]['quote']='changed'
            elif mutation=='different_order':ids[key]=dict(reversed(list(ids[key].items())))
            elif mutation=='no_context':original.pop('context')
            elif mutation=='tuple':original['extra']=(1,2)
            elif mutation=='nonstring_key':original[3]='not JSON key'
            else:original['extra']=math.nan
            with self.subTest(mutation=mutation),self.assertRaises(LearningPromptPackingError):pack(original)

    def test_fully_valid_other_task_does_not_pass_external_binding(self):
        original=task();other=task();other['instructions']='Different task.'
        envelope=pack(other);self.assertEqual(validate(envelope),envelope)
        with self.assertRaises(LearningPromptPackingError):validate(envelope,original_task=original)

    def test_cycles_oversize_and_non_object_note_fail_without_text_leak(self):
        cyclic=task();cyclic['secret']=cyclic
        for original in (cyclic,{**task(),'secret':'PRIVATE_SENTINEL'*30000}):
            with self.assertRaises(LearningPromptPackingError) as caught:pack(original)
            self.assertNotIn('PRIVATE_SENTINEL',str(caught.exception))
        bad=task();bad['context']['prior_specialist_knowledge']['notes'][0]='not an object'
        with self.assertRaises(LearningPromptPackingError):pack(bad)
