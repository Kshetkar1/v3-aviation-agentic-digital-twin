from copy import deepcopy
import json
import unittest
from v3.evidence_packing import pack_task, unpack_task, EvidencePackingError, _hash

class EvidencePackingTests(unittest.TestCase):
    def task(self):
        quote = 'Observed vibration remains uncertain; no cause is established. ' * 12
        return {'instructions':'Preserve uncertainties.', 'context':{
            'observations':[quote], 'candidates':[{'id':'c1','quote':quote,'kind':'hypothesis'}],
            'draft':{'evidence':quote}, 'literal_marker':{'evidence_ref':'e1'},
            'missing':None, 'temperature':-1.5}, 'output_schema':{'answer':'text'}}

    def test_exact_nested_roundtrip_and_instruction_schema_preserved(self):
        t=self.task(); before=deepcopy(t); result=pack_task(t)
        self.assertTrue(result['receipt']['applied'])
        self.assertLess(result['receipt']['packed_bytes'],result['receipt']['original_bytes'])
        self.assertEqual(unpack_task(result['task'],result['receipt']),t)
        self.assertEqual(t,before)
        self.assertEqual(result['task']['instructions'],t['instructions'])
        self.assertEqual(result['task']['output_schema'],t['output_schema'])
        self.assertEqual(len(result['task']['context']['evidence_texts']),1)

    def test_deterministic_and_unicode(self):
        t=self.task();t['context']['unicode']=['温度 ± 1 °C '*40]*3
        self.assertEqual(pack_task(t),pack_task(deepcopy(t)))
        out=pack_task(t);self.assertEqual(unpack_task(out['task'],out['receipt']),t)
        stored=json.loads(json.dumps(out,ensure_ascii=False))
        self.assertEqual(unpack_task(stored['task'],stored['receipt']),t)

    def test_no_benefit_keeps_original(self):
        t={'instructions':'x','context':{'one':'short','two':'short'},'output_schema':{}}
        out=pack_task(t);self.assertFalse(out['receipt']['applied']);self.assertEqual(out['task'],t)
        self.assertEqual(unpack_task(out['task'],out['receipt']),t)

    def test_qualified_strings_are_not_packed_when_overhead_is_larger(self):
        t={'context':{'a':'x'*64,'b':'x'*64}}
        out=pack_task(t,min_length=64)
        self.assertFalse(out['receipt']['applied'])
        self.assertEqual(out['task'],t)

    def test_invalid_threshold_and_receipt_numeric_types_rejected(self):
        for threshold in [True,0,63,'160']:
            with self.assertRaises(EvidencePackingError):pack_task(self.task(),min_length=threshold)
        out=pack_task(self.task());out['receipt']['packed_bytes']=True
        out['receipt']['receipt_sha256']=_hash({k:v for k,v in out['receipt'].items() if k!='receipt_sha256'})
        with self.assertRaises(EvidencePackingError):unpack_task(out['task'],out['receipt'])

    def test_separate_requests_do_not_share_registry(self):
        first=pack_task(self.task());other=self.task();other['context']['new']='other'
        second=pack_task(other)
        with self.assertRaises(EvidencePackingError):unpack_task(second['task'],first['receipt'])

    def test_tampered_text_and_receipt_fail(self):
        out=pack_task(self.task());bad=deepcopy(out)
        bad['task']['context']['evidence_texts']['e1'] += ' invented'
        with self.assertRaises(EvidencePackingError):unpack_task(bad['task'],bad['receipt'])
        bad=deepcopy(out);bad['receipt']['references'][0]['id']='unknown'
        with self.assertRaises(EvidencePackingError):unpack_task(bad['task'],bad['receipt'])

    def reseal(self,out):
        out['receipt']['packed_sha256']=_hash(out['task'])
        raw={k:v for k,v in out['receipt'].items() if k!='receipt_sha256'}
        out['receipt']['receipt_sha256']=_hash(raw)
        return out

    def test_resealed_bad_reference_and_missing_reference_fail(self):
        for kind in ['bad_id','missing','duplicate','negative','bool']:
            bad=deepcopy(pack_task(self.task()))
            if kind=='bad_id':bad['receipt']['references'][0]['id']='unknown'
            if kind=='missing':bad['receipt']['references'].pop()
            if kind=='duplicate':bad['receipt']['references'].append(deepcopy(bad['receipt']['references'][0]))
            if kind=='negative':bad['receipt']['references'][0]['path']=['observations',-1]
            if kind=='bool':bad['receipt']['references'][0]['path']=['observations',True]
            self.reseal(bad)
            with self.subTest(kind=kind),self.assertRaises(EvidencePackingError):unpack_task(bad['task'],bad['receipt'])

    def test_nonfinite_cycles_types_and_depth_rejected(self):
        for value in [float('nan'),float('inf'),{1:'not-string'},set()]:
            with self.assertRaises(EvidencePackingError):pack_task({'context':{'x':value}})
        cycle=[];cycle.append(cycle)
        with self.assertRaises(EvidencePackingError):pack_task({'context':{'x':cycle}})
        tree={};p=tree
        for _ in range(70):p['x']={};p=p['x']
        with self.assertRaises(EvidencePackingError):pack_task({'context':tree})

    def test_qualifiers_and_provenance_are_not_collapsed(self):
        t=self.task();t['context']['different']=t['context']['observations'][0]+' Not confirmed.'
        t['context']['sources']=[{'source_id':'a','quote':t['context']['observations'][0]},
                                 {'source_id':'b','quote':t['context']['observations'][0]}]
        out=pack_task(t);restored=unpack_task(out['task'],out['receipt'])
        self.assertEqual(restored,t)
        self.assertNotEqual(restored['context']['different'],restored['context']['observations'][0])

if __name__=='__main__':unittest.main()
