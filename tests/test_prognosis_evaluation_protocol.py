"""Invented forecast text verifies opt-in review without thresholds or calls."""
from copy import deepcopy
import unittest

from v3 import evaluation_protocol as diagnosis
from v3.prognosis_evaluation_protocol import (
    VERSION, builtin_protocol, validate_protocol, bind_protocol, evaluation_context, semantic_version,
    validate_context, validate_reference_assessment, validate_judgments, PrognosisEvaluationProtocolError)
from v3.model_contracts import digest


TASK = {'task_type': 'prognosis', 'question': 'Will the aircraft veer before stopping?',
        'observation_cutoff': 'After the initial vibration and before later movement.',
        'forecast_event': 'Rightward veer', 'forecast_horizon': 'Remaining landing roll through stopping'}
EARLY = 'The crew reported vibration at deployment.'
OUTCOME = 'The aircraft then veered right.'
FOLLOWUP = 'It came to a complete stop on the runway.'
REFERENCE = '[outcome] ' + OUTCOME + '\n[follow_up] ' + FOLLOWUP


def assessment(status='scorable'):
    return {'status': status, 'reason': 'The ordered source identifies the same aircraft and horizon.',
            'evidence_quotes': [{'source': 'observation', 'quote': EARLY},
                                {'source': 'reference', 'quote': OUTCOME},
                                {'source': 'reference', 'quote': FOLLOWUP}],
            'core_events': [{'claim': 'The aircraft veered before stopping.', 'reference_quotes': [OUTCOME, FOLLOWUP]}]
                           if status == 'scorable' else []}


def judgment(text, kind='categorical', category='correct'):
    return {'status': 'reviewed', 'category': category, 'reason': 'The explicit event matches within the horizon.',
            'claim_kind': kind, 'evidence_quotes': [{'source': 'prediction', 'quote': text},
                                                    {'source': 'reference', 'quote': OUTCOME}]}


class PrognosisEvaluationProtocolTests(unittest.TestCase):
    def test_optional_version_dispatch_handles_null_without_approving_identity(self):
        for value in ({}, {'semantic_evaluator': None}, {'semantic_evaluator': 'bad'}, None):
            self.assertIsNone(semantic_version(value))
        self.assertEqual(semantic_version({'semantic_evaluator': {'prompt_version': VERSION}}), VERSION)

    def test_distinct_protocol_and_explicit_binding_leave_diagnosis_unchanged(self):
        original = diagnosis.builtin_protocol()
        value = builtin_protocol()
        self.assertEqual(value['prompt_version'], VERSION)
        self.assertEqual(value['task_type'], 'prognosis')
        self.assertEqual(validate_protocol(value), value)
        settings = {'semantic_evaluator': {'provider': 'fixture', 'model_id': 'fixture', 'prompt_version': VERSION}}
        self.assertEqual(bind_protocol(settings)['evaluation_protocol'], value)
        self.assertNotIn('evaluation_protocol', settings)
        with self.assertRaises(PrognosisEvaluationProtocolError): validate_protocol(original)
        with self.assertRaises(diagnosis.EvaluationProtocolError): diagnosis.validate_protocol(value)
        self.assertEqual(diagnosis.builtin_protocol(), original)

    def test_protocol_change_requires_a_new_version_not_a_resealed_hash(self):
        value = builtin_protocol(); value['category_rules']['correct'] = 'Everything is correct'
        value['sha256'] = digest({k:v for k,v in value.items() if k != 'sha256'})
        with self.assertRaises(PrognosisEvaluationProtocolError): validate_protocol(value)
        with self.assertRaises(PrognosisEvaluationProtocolError): bind_protocol({'evaluation_protocol': builtin_protocol()})

    def test_context_matches_exact_cutoff_target_and_event_horizon(self):
        value = evaluation_context(TASK, EARLY)
        contract = {'task_type': 'prognosis', 'task_sha256': digest(TASK), 'observations_sha256': digest(EARLY),
                    'horizon': {'kind': 'event', 'description': TASK['forecast_horizon']}}
        self.assertEqual(validate_context(value, contract), value)
        for key in ('question', 'observation_cutoff', 'forecast_event', 'forecast_horizon'):
            altered = dict(TASK, **{key: 'Different event scope'})
            with self.subTest(key=key), self.assertRaises(PrognosisEvaluationProtocolError):
                validate_context(evaluation_context(altered, EARLY), contract)
        for horizon in ({'kind': 'time', 'value': 10, 'unit': 'seconds'}, None):
            with self.assertRaises(PrognosisEvaluationProtocolError):
                validate_context(value, dict(contract, horizon=horizon))
        wrong = dict(TASK, task_type='diagnosis', forecast_event=None, forecast_horizon=None)
        with self.assertRaises(PrognosisEvaluationProtocolError): evaluation_context(wrong, EARLY)

    def test_common_assessment_requires_early_outcome_and_followthrough_quotes(self):
        self.assertEqual(validate_reference_assessment(assessment(), REFERENCE, EARLY), assessment())
        for index in (0, 1, 2):
            value = assessment(); value['evidence_quotes'].pop(index)
            with self.subTest(index=index), self.assertRaises(PrognosisEvaluationProtocolError):
                validate_reference_assessment(value, REFERENCE, EARLY)
        value = assessment(); value['evidence_quotes'][1]['quote'] = 'Invented later outcome'
        with self.assertRaises(PrognosisEvaluationProtocolError):
            validate_reference_assessment(value, REFERENCE, EARLY)
        with self.assertRaises(PrognosisEvaluationProtocolError):
            validate_reference_assessment(assessment(), OUTCOME + FOLLOWUP, EARLY)

    def test_missing_outcome_can_be_unscorable_but_cannot_invent_core_events(self):
        value = assessment('unscorable')
        self.assertEqual(validate_reference_assessment(value, REFERENCE, EARLY), value)
        value['core_events'] = assessment()['core_events']
        with self.assertRaises(PrognosisEvaluationProtocolError):
            validate_reference_assessment(value, REFERENCE, EARLY)

    def test_categorical_and_explicit_negative_claims_keep_supported_verdicts(self):
        for text, category in [('It will veer before stopping.', 'correct'),
                               ('It will not veer before stopping.', 'incorrect')]:
            scores = {'answer_1': judgment(text, category=category)}
            result = validate_judgments(scores, {'answer_1': {'text': text}}, REFERENCE, assessment())
            self.assertEqual(result['answer_1']['category'], category)
            self.assertEqual(scores['answer_1']['category'], category)

    def test_probability_only_is_not_thresholded_for_either_realized_outcome(self):
        for text in ('There is a 40 percent chance of a veer.', 'There is a 70 percent chance of a veer.'):
            for category in ('correct', 'incorrect'):
                scores = {'answer_1': judgment(text, 'probabilistic_only', category)}
                before = deepcopy(scores)
                result = validate_judgments(scores, {'answer_1': {'text': text}}, REFERENCE, assessment())
                self.assertEqual(result['answer_1']['category'], 'pending_review')
                self.assertIn('No threshold', result['answer_1']['reason'])
                self.assertEqual(scores, before)

    def test_abstention_unclear_and_failure_are_not_successes(self):
        for kind, text, expected in [('abstention', 'Not enough evidence.', 'unanswered'),
                                     ('unclear', 'It might do something later.', 'pending_review')]:
            scores = {'answer_1': judgment(text, kind)}
            result = validate_judgments(scores, {'answer_1': {'text': text}}, REFERENCE, assessment())
            self.assertEqual(result['answer_1']['category'], expected)
        scores = {'answer_1': judgment('A partial forecast.')}
        result = validate_judgments(scores, {'answer_1': {'text': 'A partial forecast.', 'status': 'failed'}}, REFERENCE, assessment())
        self.assertEqual(result['answer_1']['category'], 'unanswered')

    def test_common_unscorable_or_pending_overrides_both_answer_verdicts(self):
        predictions = {'answer_1': {'text': 'It will veer.'}, 'answer_2': {'text': 'It will not veer.'}}
        scores = {key: judgment(value['text']) for key,value in predictions.items()}
        for status in ('unscorable', 'pending_review'):
            result = validate_judgments(scores, predictions, REFERENCE, assessment(status))
            self.assertEqual({v['category'] for v in result.values()}, {status})

    def test_opaque_ids_and_exact_quotes_are_required(self):
        text = 'It will veer.'
        scores = {'answer_1': judgment(text)}
        for predictions in ({'with_history': {'text': text}}, {'answer_2': {'text': text}}):
            with self.assertRaises(PrognosisEvaluationProtocolError):
                validate_judgments(scores, predictions, REFERENCE, assessment())
        value = deepcopy(scores); value['answer_1']['evidence_quotes'][0]['quote'] = 'Another sentence'
        with self.assertRaises(PrognosisEvaluationProtocolError):
            validate_judgments(value, {'answer_1': {'text': text}}, REFERENCE, assessment())
        value = deepcopy(scores); value['answer_1']['evidence_quotes'].pop()
        with self.assertRaises(PrognosisEvaluationProtocolError):
            validate_judgments(value, {'answer_1': {'text': text}}, REFERENCE, assessment())

    def test_wrong_event_or_horizon_categorical_claim_can_be_scored_incorrect(self):
        for text in ('The other aircraft will veer.', 'It will veer on its next flight.'):
            scores = {'answer_1': judgment(text, category='incorrect')}
            self.assertEqual(validate_judgments(scores, {'answer_1': {'text': text}}, REFERENCE,
                                               assessment())['answer_1']['category'], 'incorrect')


if __name__ == '__main__':
    unittest.main()
