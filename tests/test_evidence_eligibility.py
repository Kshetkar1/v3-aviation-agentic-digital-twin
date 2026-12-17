"""Invented policy/span fixtures; no real reports, answers, or provider calls."""
from copy import deepcopy
from hashlib import sha256
import unittest
from unittest.mock import patch

from tests.test_model_parameters import contract
from v3.model_contracts import digest
from v3.evidence_eligibility import (EvidenceEligibilityError, gate_encoding,
                                     validate_packet, validate_policy)


def rehash(value):
    value['sha256']=digest({k:v for k,v in value.items() if k!='sha256'})
    return value


def model():
    result=contract()
    result['context']['evidence_policy']={'schema_version':1,'rules':[
        {'node_id':'examination','eligible_evidence_types':['current_component_examination'],
         'component_id':'current_cylinder','excluded_states':['indeterminate']}]}
    return rehash(result)


def packet(m, narrative, spans=None):
    spans=spans if spans is not None else [
        {'span_id':'span-1','text':narrative,'text_sha256':sha256(narrative.encode()).hexdigest(),
         'evidence_type':'current_component_examination','component_id':'current_cylinder'}]
    return rehash({'schema_version':1,'model_contract_sha256':m['sha256'],'case_id':'invented-case',
                   'stage_id':'examination','narrative_sha256':sha256(narrative.encode()).hexdigest(),
                   'source_plan_sha256':'a'*64,'spans':spans,
                   'review':{'status':'reviewed','reviewer':'Offline fixture reviewer','scope':'Software test only'}})


def encoded(state, quote):
    return {'evidence':{'examination':state},
            'mapping':[{'node':'examination','state':state,'source_quote':quote}]}


class EvidenceEligibilityTests(unittest.TestCase):
    def test_explicitly_excluded_state_retained_but_not_numerical(self):
        m=model();text='The invented examination could not classify the material.';p=packet(m,text)
        original=encoded('indeterminate','could not classify the material')
        snapshots=deepcopy((m,p,original))
        with patch('v3.bayes.infer',side_effect=AssertionError('No inference here')),patch('v3.providers.urlopen',side_effect=AssertionError('No provider calls')):
            effective,receipt=gate_encoding(original,m,text,p,case_id='invented-case',stage_id='examination',source_plan_sha256='a'*64)
        self.assertEqual(effective,{'evidence':{},'mapping':[]})
        self.assertEqual(receipt['original_evidence'],{'examination':'indeterminate'})
        self.assertEqual(receipt['original_mapping'],original['mapping'])
        self.assertEqual(receipt['decisions'][0]['reason'],'excluded_by_reviewed_policy')
        self.assertEqual(receipt['decisions'][0]['disposition'],'excluded')
        decision=receipt['decisions'][0]
        self.assertEqual(text[decision['quote_start']:decision['quote_end']],decision['source_quote'])
        self.assertEqual(receipt['sha256'],digest({k:v for k,v in receipt.items() if k!='sha256'}))
        self.assertEqual((m,p,original),snapshots)

    def test_clear_states_stay_and_exclusion_is_policy_controlled(self):
        for state in ['specified_features','adequate_no_features']:
            m=model();text='An invented examination explicitly describes its finding.';p=packet(m,text);original=encoded(state,text)
            effective,receipt=gate_encoding(original,m,text,p)
            self.assertEqual(effective,original)
            self.assertEqual(receipt['decisions'][0]['disposition'],'included')
        m=model();m['context']['evidence_policy']['rules'][0]['excluded_states']=[];rehash(m)
        p=packet(m,text);original=encoded('indeterminate',text)
        self.assertEqual(gate_encoding(original,m,text,p)[0],original)

    def test_excluded_state_does_not_remove_other_eligible_node(self):
        m=model()
        m['nodes'].append({'id':'inspection_flag','label':'Invented inspected indicator',
                           'kind':'observation','states':['present','absent'],'parents':[],
                           'coding':'Invented explicit observation for a software test.'})
        m['context']['evidence_policy']['rules'].append(
            {'node_id':'inspection_flag','eligible_evidence_types':['current_indicator_inspection'],
             'component_id':'current_cylinder','excluded_states':[]})
        rehash(m)
        unclear='The invented examination was inconclusive.'
        clear='The invented indicator was explicitly reported present.'
        narrative=unclear+' '+clear
        spans=[{'span_id':identity,'text':text,'text_sha256':sha256(text.encode()).hexdigest(),
                'evidence_type':kind,'component_id':'current_cylinder'}
               for identity,text,kind in [('unclear',unclear,'current_component_examination'),
                                           ('clear',clear,'current_indicator_inspection')]]
        p=packet(m,narrative,spans)
        original={'evidence':{'examination':'indeterminate','inspection_flag':'present'},
                  'mapping':[{'node':'examination','state':'indeterminate','source_quote':unclear},
                             {'node':'inspection_flag','state':'present','source_quote':clear}]}
        before=deepcopy(original)
        effective,receipt=gate_encoding(original,m,narrative,p)
        self.assertEqual(effective,{'evidence':{'inspection_flag':'present'},
                                    'mapping':[original['mapping'][1]]})
        self.assertEqual(receipt['original_evidence'],before['evidence'])
        self.assertEqual(receipt['original_mapping'],before['mapping'])
        self.assertEqual([(d['node'],d['disposition']) for d in receipt['decisions']],
                         [('examination','excluded'),('inspection_flag','included')])
        self.assertEqual(original,before)

    def test_missing_evidence_is_not_created_or_marked_excluded(self):
        m=model();text='An invented current observation.';p=packet(m,text,spans=[])
        effective,receipt=gate_encoding({'evidence':{},'mapping':[]},m,text,p)
        self.assertEqual(effective,{'evidence':{},'mapping':[]})
        self.assertEqual(receipt['decisions'],[])

    def test_wrong_component_or_evidence_type_rejected_even_for_excluded_state(self):
        m=model();text='The invented examination was inconclusive.'
        for field,value in [('component_id','earlier_component'),('evidence_type','prior_history')]:
            p=packet(m,text);p['spans'][0][field]=value;rehash(p)
            with self.assertRaisesRegex(EvidenceEligibilityError,'not eligible'):
                gate_encoding(encoded('indeterminate',text),m,text,p)

    def test_packet_hash_model_narrative_and_expected_bindings(self):
        m=model();text='An invented current observation.';base=packet(m,text)
        p=deepcopy(base);p['review']['scope']='tampered'
        with self.assertRaises(EvidenceEligibilityError):validate_packet(p,m,text)
        for field,value in [('model_contract_sha256','b'*64),('narrative_sha256','b'*64),('schema_version',True)]:
            p=deepcopy(base);p[field]=value;rehash(p)
            with self.assertRaises(EvidenceEligibilityError):validate_packet(p,m,text)
        for binding,value in [('case_id','other-case'),('stage_id','other-stage'),('source_plan_sha256','b'*64)]:
            with self.assertRaises(EvidenceEligibilityError):validate_packet(base,m,text,**{binding:value})
        with self.assertRaises(EvidenceEligibilityError):validate_packet(None,m,text)

    def test_span_hash_absent_text_duplicate_ids_and_text_are_rejected(self):
        m=model();text='An invented current observation.'
        variants=[]
        p=packet(m,text);p['spans'][0]['text_sha256']='b'*64;variants.append(rehash(p))
        p=packet(m,text);p['spans'][0]['text']='Not in the narrative';p['spans'][0]['text_sha256']=sha256(p['spans'][0]['text'].encode()).hexdigest();variants.append(rehash(p))
        p=packet(m,text);p['spans'].append(deepcopy(p['spans'][0]));variants.append(rehash(p))
        p=packet(m,text);p['spans'].append({**p['spans'][0],'span_id':'span-2'});variants.append(rehash(p))
        for value in variants:
            with self.assertRaises(EvidenceEligibilityError):validate_packet(value,m,text)

    def test_duplicate_or_ambiguous_quotes_do_not_choose_first_match(self):
        m=model();text='An invented examination was inconclusive.'
        p=packet(m,text)
        extra='examination was inconclusive'
        p['spans'].append({**p['spans'][0],'span_id':'span-2','text':extra,'text_sha256':sha256(extra.encode()).hexdigest()});rehash(p)
        with self.assertRaisesRegex(EvidenceEligibilityError,'exactly one released'):
            gate_encoding(encoded('indeterminate','was inconclusive'),m,text,p)
        text='The token was repeated: token.';p=packet(m,text)
        with self.assertRaisesRegex(EvidenceEligibilityError,'exactly once|ambiguous offsets'):
            gate_encoding(encoded('indeterminate','token'),m,text,p)
        text='Same span. Same span.';p=packet(m,text);p['spans'][0]['text']='Same span.';p['spans'][0]['text_sha256']=sha256(b'Same span.').hexdigest();rehash(p)
        with self.assertRaisesRegex(EvidenceEligibilityError,'exactly once'):
            validate_packet(p,m,text)

    def test_quote_ambiguous_with_ineligible_or_uncovered_text_is_rejected(self):
        m=model()
        first='The current examination was inconclusive.'
        second='The earlier examination was inconclusive.'
        quote='examination was inconclusive'
        narrative=first+' '+second
        for include_other_span in [False,True]:
            p=packet(m,narrative,[{'span_id':'current','text':first,
                                  'text_sha256':sha256(first.encode()).hexdigest(),
                                  'evidence_type':'current_component_examination','component_id':'current_cylinder'}])
            if include_other_span:
                p['spans'].append({'span_id':'earlier','text':second,
                                   'text_sha256':sha256(second.encode()).hexdigest(),
                                   'evidence_type':'prior_history','component_id':'earlier_component'})
                rehash(p)
            with self.assertRaisesRegex(EvidenceEligibilityError,'exactly once'):
                gate_encoding(encoded('indeterminate',quote),m,narrative,p)
        narrative=first
        p=packet(m,narrative)
        p['spans'].append({'span_id':'overlap','text':quote,
                           'text_sha256':sha256(quote.encode()).hexdigest(),
                           'evidence_type':'prior_history','component_id':'earlier_component'})
        rehash(p)
        with self.assertRaisesRegex(EvidenceEligibilityError,'exactly one released'):
            gate_encoding(encoded('indeterminate',quote),m,narrative,p)

    def test_quote_not_in_narrative_and_invalid_mapping_shape(self):
        m=model();text='An invented current observation.';p=packet(m,text)
        variants=[encoded('indeterminate','Fabricated quote'),encoded('unknown_state',text),
                  {'evidence':{'cylinder_crack':'present'},'mapping':[{'node':'cylinder_crack','state':'present','source_quote':text}]},
                  {'evidence':{'examination':'indeterminate'},'mapping':[]},
                  {'evidence':{'examination':'indeterminate'},'mapping':[encoded('indeterminate',text)['mapping'][0]]*2}]
        for value in variants:
            with self.assertRaises(EvidenceEligibilityError):gate_encoding(value,m,text,p)

    def test_reviewed_policy_has_complete_unique_observation_rules(self):
        base=model();variants=[]
        for modify in [lambda m:m['context'].pop('evidence_policy'),
                       lambda m:m['context']['evidence_policy'].update(schema_version=True),
                       lambda m:m['context']['evidence_policy']['rules'][0].update(node_id='cylinder_crack'),
                       lambda m:m['context']['evidence_policy']['rules'][0].update(excluded_states=['not_known']),
                       lambda m:m['context']['evidence_policy']['rules'][0].update(eligible_evidence_types=['same','same']),
                       lambda m:m['context']['evidence_policy']['rules'].append(deepcopy(m['context']['evidence_policy']['rules'][0]))]:
            value=deepcopy(base);modify(value);variants.append(rehash(value))
        for value in variants:
            with self.assertRaises(EvidenceEligibilityError):validate_policy(value)
        value=deepcopy(base);value['nodes'].append({**value['nodes'][1],'id':'second_observation'});rehash(value)
        with self.assertRaises(EvidenceEligibilityError):validate_policy(value)

    def test_no_expected_states_or_probabilities_in_packet_or_policy(self):
        m=model();text='An invented current observation.'
        for target in ['packet','span','review']:
            p=packet(m,text)
            obj=p if target=='packet' else p['spans'][0] if target=='span' else p['review']
            obj['expected_state']='specified_features';rehash(p)
            with self.assertRaises(EvidenceEligibilityError):validate_packet(p,m,text)
        m['context']['evidence_policy']['rules'][0]['probability']=.9;rehash(m)
        with self.assertRaises(EvidenceEligibilityError):validate_policy(m)

    def test_invalid_unicode_is_rejected_without_echoing_source(self):
        m=model();text='An invented current observation.';p=packet(m,text)
        with self.assertRaises(EvidenceEligibilityError) as caught:
            validate_packet(p,m,'private-marker-\ud800')
        self.assertNotIn('private-marker',str(caught.exception))

    def test_unicode_offsets_are_code_points_not_byte_indices(self):
        m=model();text='Invented café — examination inconclusive.';quote='examination inconclusive';p=packet(m,text)
        _,receipt=gate_encoding(encoded('indeterminate',quote),m,text,p)
        d=receipt['decisions'][0]
        self.assertEqual(d['quote_start'],text.index(quote))
        self.assertEqual(text[d['quote_start']:d['quote_end']],quote)
