"""Bind saved study setup, reviewed cases, learning and the existing engine.

The reference capability exists only inside the post-lock evaluator callback.
No target labels or probability mappings are invented by this orchestration.
"""
from . import prognosis_evaluation_protocol as forecast_protocol
from .evaluation_protocol import POSSIBLE_CAUSES_VERSION as SEMANTIC_V4
from copy import deepcopy
import json
import math
import re

from .engine import run as engine_run, RunError
from .model_contracts import digest, task_contract, validate_model_contract, model_readiness
from .model_service import ModelService
from .real_research import RealResearchStore
from .studies import StudyStore
from .study_learning import StudyLearningStore
from .study_runner import StudyRunner, StudyRunnerError, unavailable_prognosis_descriptor
from .progress import RunCancelled, check_cancelled
from .parameters import validate_parameter_snapshot, parameter_questions
from .table_updates import validate_update_transition, freeze_update_policy, policy_admission, population_identity
from .admission import admit
from .execution_settings import validate_task_model_bindings


class StudyServiceError(ValueError):
    pass


def _require(ok, message):
    if not ok: raise StudyServiceError(message)


def validate_pilot_task_ids(settings, approved_ids):
    """A new bounded plan may select reviewed tasks; never alter its source study."""
    if 'pilot_task_ids' not in settings:
        return None
    ids = settings['pilot_task_ids']
    _require(type(ids) is list and 1 <= len(ids) <= 4
             and all(type(value) is str and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}', value) for value in ids)
             and len(set(ids)) == len(ids), 'Pilot selection requires one to four unique task IDs.')
    _require(settings.get('task_scope') == 'reviewed_tasks_only' and set(ids) <= set(approved_ids),
             'Pilot tasks must be reviewed members of the selected cohort.')
    return list(ids)


def validate_frozen_learning_predictor(settings, learning_plan, lineage, knowledge, learning_reports, configured=None):
    """Explicit Sol prediction using an unchanged Astra-authored 100-report snapshot."""
    if 'frozen_learning_predictor' not in settings:
        return None
    value = settings['frozen_learning_predictor']
    fields = {'schema_version', 'learning_lineage_id', 'knowledge_version', 'completed_reports',
              'source_model_identity', 'original_models', 'predictor_models', 'semantic_evaluator'}
    _require(type(value) is dict and set(value) == fields and type(value['schema_version']) is int
             and value['schema_version'] == 1, 'Invalid frozen-learning predictor admission.')
    _require(type(lineage) is dict and lineage.get('mode') == 'frozen_snapshot'
             and value['learning_lineage_id'] == settings.get('learning_lineage_id') == lineage.get('sha256')
             and not learning_reports, 'Cross-model prediction requires frozen history and no new learning.')
    _require(type(value['completed_reports']) is int and value['completed_reports'] == 100
             and lineage.get('starting_completed_reports') == 100
             and type(knowledge) is dict and len(knowledge.get('processed_report_ids', [])) == 100
             and value['knowledge_version'] == lineage.get('starting_version_id') == knowledge.get('version_id'),
             'The exact completed 100-report history checkpoint is required.')
    source = value['source_model_identity']
    _require(source == learning_plan.get('model_identity') and type(source) is dict
             and source.get('actor') == 'astra' and source.get('provider') == 'openai'
             and source.get('model_id') == 'gpt-6.2-astra', 'History author identity changed.')
    original, predictor = value['original_models'], value['predictor_models']
    _require(type(original) is dict and type(predictor) is dict
             and set(original) == set(predictor) == {'astra', 'fable', 'jev'}
             and type(original['astra']) is dict and original['astra'].get('provider') == source['provider']
             and original['astra'].get('model_id') == source['model_id'], 'Invalid original predictor identities.')
    baseline_ids = {'astra': ('openai', 'gpt-6.2-astra'), 'fable': ('anthropic', 'claude-fable-5-2'), 'jev': ('jev', 'jev-1.14.0')}
    _require(all(type(original[actor]) is dict and (original[actor].get('provider'), original[actor].get('model_id')) == pair
                 for actor, pair in baseline_ids.items()), 'Original model identities differ from this supported baseline.')
    expected = deepcopy(original)
    expected['astra']['model_id'] = 'gpt-6.2-sol'
    _require(predictor == expected and digest(predictor) == settings.get('shared_model_sha256'),
             'Only the Astra predictor model may change to Sol; all other configuration stays fixed.')
    evaluator = value['semantic_evaluator']
    _require(evaluator == settings.get('semantic_evaluator') and type(evaluator) is dict
             and evaluator.get('provider') == 'openai' and evaluator.get('model_id') == 'gpt-6.2-astra',
             'An independent Astra evaluator must stay explicitly pinned.')
    if configured is not None:
        _require(configured == predictor, 'Live prediction configuration differs from the frozen admission.')
    return deepcopy(value)


PREDICTOR_PROJECTION_VERSION = "reviewed_observation_projection_v1"
PROGNOSIS_PROJECTION_VERSION = "reviewed_forecast_projection_v1"
DIAGNOSIS_OBSERVATION_CUTOFF = (
    "Only the exact approved observations supplied in this run. Retrospective diagnosis; "
    "no claim is made about when these observations became available."
)


def predictor_task(study, review=None):
    """Project declared study intent, never private observation-review commentary.

    Review timing_basis may describe excluded causes, conflicts or curator
    decisions. It is an audit field, not a model input. Prognosis needs a
    separately reviewed predictor-safe release cutoff that is not available in
    the current review schema; do not invent one from audit text or the horizon.
    """
    if study.get("task_type") == "prognosis":
        _require(type(review) is dict and review.get("approved") is True,
                 "Prognosis requires a separately reviewed predictor-safe observation cutoff; private review notes cannot supply it.")
        horizon = study.get("forecast_horizon")
        _require(type(horizon) is dict and set(horizon) == {"kind", "description"}
                 and horizon["kind"] == "event", "Full-study prognosis currently supports explicit event-bounded horizons only.")
        result = deepcopy(review.get("task"))
        task_contract(result)
        _require(result["task_type"] == "prognosis" and result["question"] == study["question"]
                 and result["forecast_horizon"] == horizon["description"],
                 "Reviewed forecast task differs from its study question or event horizon.")
        return result
    _require(study.get("task_type") == "diagnosis", "Unknown study task type.")
    result = {"task_type": "diagnosis", "question": study["question"],
              "observation_cutoff": DIAGNOSIS_OBSERVATION_CUTOFF,
              "forecast_event": None, "forecast_horizon": None}
    task_contract(result)
    return result


def forecast_probability_mapping(task, result, settings):
    """Map only an explicitly named binary state from the matching saved BN.

    Missing numerical support is a coverage result. A declared but mismatched
    calculation fails its check rather than being relabeled as a probability.
    """
    empty = {'leading': None, 'candidates': [], 'probabilities': {}, 'probability_kind': 'none'}
    model = settings.get('model_contract') if type(settings) is dict else None
    if not task.get('numerical_binding') or not model:
        return empty, {'status': 'unavailable', 'reason': 'No reviewed per-task numerical binding.'}
    target = model.get('context', {}).get('prediction_target')
    if target is None:
        return empty, {'status': 'unavailable', 'reason': 'No reviewed binary prediction target is declared in this model.'}
    model = validate_model_contract(model)
    definition = task_contract(task['task'])
    _require(type(target) is dict and set(target) == {'node_id', 'state', 'forecast_event'}
             and target['node_id'] == model['target'] and target['forecast_event'] == definition['forecast_event'],
             'The binary prediction target differs from the reviewed forecast event.')
    node = next(n for n in model['nodes'] if n['id'] == model['target'])
    _require(node['kind'] == 'outcome' and len(node['states']) == 2 and target['state'] in node['states'],
             'A forecast probability requires one explicit state of a binary outcome.')
    _require(result.get('status') == 'completed' and result.get('task') == definition
             and result.get('model_contract', {}).get('sha256') == model['sha256']
             and task['numerical_binding']['model_contract_sha256'] == model['sha256'],
             'The saved forecast or numerical model differs from the frozen task.')
    arm = result.get('condition')
    _require(arm in ('without_history', 'with_history'), 'The saved forecast has no valid history condition.')
    prefix = 'baseline' if arm == 'without_history' else 'history'
    snapshot = result.get('parameter_service', {}).get('snapshot')
    _require(type(snapshot) is dict and snapshot == settings.get(prefix + '_parameter_snapshot')
             and snapshot.get('sha256') == task['numerical_binding'].get(prefix + '_table_sha256'),
             'The saved forecast used a different probability table or history condition.')
    calculation = result.get('bayesian', {})
    forecast = calculation.get('forecast_contract', {})
    _require(calculation.get('status') == 'computed' and calculation.get('invented') is False
             and forecast.get('origin') == definition['observation_cutoff']
             and forecast.get('horizon_text') == definition['forecast_horizon'] and 'horizon_seconds' not in forecast,
             'The saved forecast calculation or event horizon is not supported.')
    values = calculation.get('target_marginals', {}).get(node['id'])
    _require(type(values) is dict and set(values) == set(node['states'])
             and all(type(p) in (int, float) and math.isfinite(p) and 0 <= p <= 1 for p in values.values())
             and abs(sum(values.values()) - 1) <= 1e-9,
             'The saved binary outcome distribution is not complete and normalized.')
    _require(node['id'] not in result.get('encoding', {}).get('evidence', {})
             and node['id'] not in calculation.get('evidence', {}),
             'The future outcome cannot be supplied as observed evidence.')
    expected = [{'node_id': node['id'], 'state': state, 'event': definition['forecast_event'] + ' — ' + state}
                for state in node['states']]
    _require(forecast.get('targets') == expected, 'The calculated outcome states differ from the forecast task.')
    probability = values[target['state']]
    return {**empty, 'probabilities': {task['target_id']: probability}, 'probability_kind': 'binary'}, {
        'status': 'mapped', 'model_contract_sha256': model['sha256'], 'node_id': node['id'],
        'state': target['state'], 'target_id': task['target_id'], 'probability': probability,
        'parameter_snapshot_sha256': snapshot['sha256'], 'condition': arm,
        'source': 'saved_bayesian_target_marginal', 'categorical_decision': 'not_inferred'}


def history_context(version, narrative):
    """Bound a cumulative notebook to the legacy engine contract, with receipts.

    Whole selected notes and every source-qualified caveat are retained. Limits
    are the engine's declared capacities, not a silent truncation of note text.
    """
    _require(type(version) is dict and type(version.get("version_id")) is str,
             "A saved learning version is required for the history condition.")
    words = set(re.findall(r"[a-z][a-z0-9]{2,}", narrative.lower()))
    states, candidates = {}, []
    for role, state in sorted(version["role_states"].items()):
        states[role] = {"role": role, "status": "no_supported_notes", "before": {"note_count": 0, "report_ids": []},
                        "after": {"note_count": 0, "report_ids": [], "notes": []}, "limitations": []}
        for note in state["after"]["notes"]:
            overlap = len(words & set(re.findall(r"[a-z][a-z0-9]{2,}", (note["text"] + " " + note["quote"]).lower())))
            candidates.append((-overlap, digest(note), role, note))
    all_ids = [item[1] for item in candidates]
    selected, reports = [], set()
    for _, identity, role, note in sorted(candidates, key=lambda item: item[:3]):
        after = states[role]["after"]
        if len(after["notes"]) >= 24 or (note["report_id"] not in reports and len(reports) >= 20):
            continue
        trial_reports = set(after["report_ids"]) | {note["report_id"]}
        original = version["role_states"][role]
        qualifiers = [q["text"] for q in original.get("limitation_sources", []) if q["report_id"] in trial_reports]
        if not original.get("limitation_sources"):
            qualifiers = original.get("limitations", [])
        qualifiers = list(dict.fromkeys(qualifiers))
        if len(qualifiers) > 20 or any(type(q) is not str or len(q) > 2000 for q in qualifiers):
            continue
        trial = deepcopy(states)
        trial[role]["after"] = {"notes": after["notes"] + [deepcopy(note)],
                                 "note_count": len(after["notes"]) + 1, "report_ids": sorted(trial_reports)}
        trial[role]["status"] = "notes_added"
        trial[role]["limitations"] = qualifiers
        # The legacy engine stores the selected notes both by role and in a
        # flattened inventory. Leave room for that duplicate representation.
        if len(json.dumps(trial, ensure_ascii=False, allow_nan=False).encode()) > 400000:
            continue
        states = trial
        reports.add(note["report_id"])
        selected.append(identity)
    flat = [deepcopy(note) for state in states.values() for note in state["after"]["notes"]]
    context = {"condition": "with_history", "knowledge_version": version["version_id"], "role_states": states,
               "historical_notes": flat, "source_report_ids": sorted(reports), "foundation_weights_trained": False,
               "limitation": "Selected whole source-backed notes from a cumulative notebook; this case-context view begins empty, not the historical learner. Full notebook retained separately. Numerical parameters are not inferred from these notes."}
    receipt = {"knowledge_version": version["version_id"], "method": "lexical_overlap_then_stable_note_hash",
               "included_note_ids": selected, "omitted_note_ids": sorted(set(all_ids) - set(selected)),
               "total_note_count": len(all_ids), "included_note_count": len(selected),
               "full_notebook_preserved": True, "source_caveats_preserved": True}
    receipt["context_bytes"] = len(json.dumps(context, ensure_ascii=False, allow_nan=False).encode())
    _require(receipt["context_bytes"] <= 1000000, "Selected history context exceeds the engine's declared capacity.")
    return context, receipt


class StudyService:
    def __init__(self, root, studies=None, learning=None, research_store=None, engine_runner=None, cohorts=None, evidence=None,
                 input_dispositions=None, prognosis_reviews=None, learning_reuse=None):
        self.io = ModelService(root)
        self.studies = studies if studies is not None else StudyStore()
        self.learning = learning if learning is not None else StudyLearningStore(self.studies)
        self.research_store = research_store
        self.engine = engine_runner or engine_run
        self.runner = StudyRunner(self.io.root / "runner")
        self.cohorts = cohorts
        from .study_evidence import StudyEvidenceStore
        self.evidence=evidence if evidence is not None else StudyEvidenceStore(self.io.root.parent/'study_evidence')
        self.input_dispositions=input_dispositions
        self.prognosis_reviews=prognosis_reviews
        self.learning_reuse=learning_reuse

    def _learning_reuse_store(self):
        if self.learning_reuse is None:
            from .learning_reuse import LearningReuseStore
            self.learning_reuse = LearningReuseStore(self.io.root.parent / 'learning_reuse')
        return self.learning_reuse

    def _prognosis_store(self):
        if self.prognosis_reviews is None:
            from .prognosis_review import PrognosisReviewStore
            self.prognosis_reviews = PrognosisReviewStore(self.io.root.parent / 'study_prognosis')
        return self.prognosis_reviews

    def observation_review(self, study, task_id, prognosis_review_ids=None):
        """Read only the explicitly selected early release for a forecast."""
        source = self._source(study)
        if study['task_type'] == 'diagnosis':
            return source.latest_review(task_id)
        selected = prognosis_review_ids or {}
        _require(type(selected) is dict and task_id in selected,
                 'Prognosis requires a separately reviewed predictor-safe observation cutoff selected for each task.')
        from .prognosis_review import review_source
        return self._prognosis_store().get(selected[task_id], study, review_source(source, task_id))

    def _input_disposition_store(self):
        if self.input_dispositions is None:
            from .study_dispositions import StudyInputDispositionStore
            self.input_dispositions=StudyInputDispositionStore(self.io.root.parent/'study_input_dispositions',
                self.studies, lambda package_id: self._source({'package_id': package_id}))
        return self.input_dispositions

    def _cohort_store(self):
        if self.cohorts is None:
            from .study_cohort import StudyCohortStore
            self.cohorts = StudyCohortStore(self.io.root.parent / 'study_cohorts',getattr(self.studies,'packages_root',self.io.root.parent/'real_research'),
                getattr(self.learning,'cohort_root',self.io.root.parent / 'real_data'))
        return self.cohorts

    def _selection(self, study, settings):
        if settings.get('cohort_disposition_id') is None:
            approved=self._cohort_store().list(study['package_id'])
            _require(len(approved)<=1,'Multiple approved cohort dispositions exist; choose one explicitly.')
            if approved:
                settings['cohort_disposition_id']=approved[0]['sha256']
            else:
                _require('analysis_group' not in settings and 'cohort_selection' not in settings,
                         'An analysis group requires an approved cohort disposition.')
                settings.pop('cohort_disposition_id',None)
                return None
        selection=self._cohort_store().selection(settings['cohort_disposition_id'],study,settings.get('analysis_group','primary'))
        _require('cohort_selection' not in settings or settings['cohort_selection']==selection,
                 'Supplied cohort selection differs from the immutable disposition.')
        settings.update(analysis_group=selection['analysis_group'],cohort_selection=selection)
        return selection

    def _source(self, study):
        if callable(self.research_store): return self.research_store(study["package_id"])
        if self.research_store is not None: return self.research_store
        return RealResearchStore(self.studies.packages_root / study["package_id"])

    def catalog(self, study_id, *, task_ids=None, prognosis_review_ids=None):
        study = self.studies.get(study_id)
        source = self._source(study)
        _require(source.manifest["package_id"] == study["package_id"]
                 and source.manifest["manifest_sha256"] == study["dataset"]["manifest_sha256"],
                 "Source package differs from the saved study.")
        tasks, approved, blocked = source.list_tasks(), [], []
        for task in tasks:
            if task_ids is not None and task['task_id'] not in task_ids:
                continue
            if study['task_type'] == 'prognosis' and task['task_id'] not in (prognosis_review_ids or {}):
                blocked.append({'task_id': task['task_id'], 'reason': 'prognosis_review_not_selected'})
                continue
            if study['task_type'] == 'diagnosis' and task.get("review_status") != "approved":
                blocked.append({"task_id": task["task_id"], "reason": task.get("review_status", "unreviewed")})
                continue
            try:
                review = self.observation_review(study, task["task_id"], prognosis_review_ids)
                _require(review.get("approved") is True and bool(review.get("observation_text", "").strip()),
                         "Task has no approved observation text.")
                approved.append({"task_id": task["task_id"], "event_date": task.get("event_date"),
                                 "review_sha256": review["review_sha256"], "source": deepcopy(review["source"]),
                                 "observation_text": review["observation_text"],
                                 **({'task': predictor_task(study, review)} if study['task_type'] == 'prognosis' else {})})
            except ValueError:
                blocked.append({"task_id": task["task_id"], "reason": "invalid_or_unavailable_review"})
        result = {"study_id": study_id, "study": study, "approved_tasks": approved, "blocked_tasks": blocked,
                "approved_count": len(approved), "total_count": len(approved)+len(blocked), "reference_answers_opened": False,
                "ready_for_preparation": bool(approved)}
        if study['task_type'] == 'prognosis':
            result['available_prognosis_reviews'] = self._prognosis_store().list_records(study_id)
        return result

    @staticmethod
    def _validate_task_parameter_boundaries(task_models, learning_plan, source):
        if not task_models:
            return
        learning_events = {row['source']['ev_id'] for row in learning_plan['reports']}
        # Public task summaries intentionally omit event identities. Read only
        # the package-authenticated membership metadata, never a case narrative.
        test_events = set(learning_plan.get('excluded_event_ids', []))
        if 'membership_candidate.json' in getattr(source, 'manifest', {}).get('files', {}):
            membership = source._source('membership_candidate.json')
            _require(type(membership) is dict and membership.get('manifest_sha256') ==
                     digest({k:v for k,v in membership.items() if k != 'manifest_sha256'}),
                     'Package event membership failed its integrity check.')
            rows = membership.get('events')
            _require(type(rows) is list and all(type(row) is dict
                     and row.get('group') in {'learning', 'test'}
                     and type(row.get('event_id')) is str and bool(row['event_id']) for row in rows)
                     and len({row['event_id'] for row in rows}) == len(rows),
                     'Full package event membership is invalid.')
            assigned = {row['event_id'] for row in rows if row['group'] == 'learning'}
            _require(learning_events <= assigned, 'Learning plan is outside assigned package membership.')
            test_events.update(row['event_id'] for row in rows if row['group'] == 'test')
        else:
            # Injectable metadata-only stores used by offline implementations.
            # No fallback to current-case or evaluator content is permitted.
            for row in source.list_tasks():
                event = row.get('source', {}).get('ev_id')
                _require(type(event) is str and bool(event),
                         'Full test event metadata is required to validate per-task numerical sources.')
                test_events.add(event)
        _require(not learning_events.intersection(test_events), 'Learning and test event partitions overlap.')
        for selected in task_models.values():
            for prefix in ('baseline', 'history'):
                snapshot = selected[prefix + '_parameter_snapshot']
                initial = set(snapshot['initial_source_event_ids'])
                counted = set(snapshot['counted_event_ids'])
                source_events = set()
                for entry in snapshot['source_context']['sources']:
                    if entry['kind'] == 'shared_background':
                        _require(entry['event_id'] is None,
                                 'Shared background parameter sources cannot carry accident event identities.')
                    else:
                        source_events.add(entry['event_id'])
                events = initial | counted | source_events
                if prefix == 'baseline':
                    _require(not events, 'Without-history tables cannot include initial or counted historical events.')
                else:
                    _require(events <= learning_events and not events.intersection(test_events),
                             'History table event provenance must use assigned learning events only, never test events.')

    def prepare(self, study_id, learning_plan_id, execution_settings):
        required = {"mode", "task_scope", "shared_references", "source_policy_sha256", "shared_model_sha256"}
        optional = {"model_contract", "baseline_parameter_snapshot", "history_parameter_snapshot",
                    "baseline_admitted_model", "history_admitted_model", "screening_sha256",
                    "semantic_evaluator", "semantic_reference_review", "table_update_policy",
                    "cohort_disposition_id", "analysis_group", "cohort_selection", "evidence_review_ids", "input_disposition_ids",
                    "evaluation_protocol", "task_model_bindings", "prognosis_review_ids", "learning_lineage_id", "prompt_profile", "frozen_learning_predictor", "broad_research_method", "pilot_task_ids"}
        settings = deepcopy(execution_settings)
        _require(type(settings) is dict and required <= set(settings) and set(settings) <= required | optional,
                 "Execution settings require explicit mode, task scope, references and frozen policy/model identities.")
        if "broad_research_method" in settings:
            from .broad_method import validate_broad_method
            validate_broad_method(settings["broad_research_method"])
            _require(all(settings['broad_research_method'][key] == settings.get(key)
                         for key in ('source_policy_sha256', 'screening_sha256')),
                     'Broad method source policy or screening differs from this study.')
        if "prompt_profile" in settings:
            from .prompt_profiles import validate_prompt_profile
            settings["prompt_profile"] = validate_prompt_profile(settings["prompt_profile"])
        from .evaluation_protocol import bind_protocol
        settings = (forecast_protocol.bind_protocol(settings) if forecast_protocol.semantic_version(settings) == forecast_protocol.VERSION else bind_protocol(settings))
        selection=self._selection(self.studies.get(study_id),settings)
        study = self.studies.get(study_id)
        forecast_ids = settings.get('prognosis_review_ids', {})
        if "prompt_profile" in settings:
            _require(study["task_type"] == settings["prompt_profile"]["task_type"],
                     "The causal-focus profile applies only to a diagnosis study.")
        _require(type(forecast_ids) is dict and all(type(k) is str and type(v) is str
                 and re.fullmatch(r'[a-f0-9]{64}', v) for k,v in forecast_ids.items()),
                 'Prognosis review selections must map task IDs to immutable review hashes.')
        if study['task_type'] == 'diagnosis':
            _require(forecast_protocol.semantic_version(settings) != forecast_protocol.VERSION, 'Forecast text scoring requires a prognosis study.')
            _require(not forecast_ids, 'Diagnosis cannot use prognosis review selections.')
        else:
            _require(forecast_ids or settings.get('input_disposition_ids'), 'Prognosis requires a separately reviewed predictor-safe observation cutoff or explicit unavailable record for each task.')
            _require(settings.get('semantic_evaluator') is None and 'evaluation_protocol' not in settings or forecast_protocol.semantic_version(settings) == forecast_protocol.VERSION,
                     'Prognosis semantic scoring requires a separate validated outcome/horizon protocol.')

        catalog=self.catalog(study_id,task_ids=set(selection['task_ids']) if selection else None,
                             prognosis_review_ids=forecast_ids)
        full_catalog_count = len(catalog['approved_tasks']) + len(catalog['blocked_tasks'])
        pilot_ids = validate_pilot_task_ids(settings, {t['task_id'] for t in catalog['approved_tasks']})
        if pilot_ids is not None:
            catalog = {**catalog, 'approved_tasks': [t for t in catalog['approved_tasks'] if t['task_id'] in pilot_ids],
                       'blocked_tasks': []}
        _require(set(forecast_ids) <= {t['task_id'] for t in catalog['approved_tasks']},
                 'A prognosis review selection is invalid or outside the selected group.')
        disposition_ids=settings.get('input_disposition_ids',{})
        _require(type(disposition_ids) is dict and all(type(task_id) is str and
                 re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}',task_id) and
                 type(record_id) is str and re.fullmatch(r'[a-f0-9]{64}',record_id)
                 for task_id,record_id in disposition_ids.items()), 'Input dispositions must map task IDs to saved record hashes.')
        approved_ids={t['task_id'] for t in catalog['approved_tasks']}
        blocked_ids={t['task_id'] for t in catalog['blocked_tasks']}
        _require(not set(disposition_ids)&approved_ids,
                 'An approved observation and unavailable-input disposition cannot both select the same task.')
        _require(set(disposition_ids)<=blocked_ids, 'Input disposition selects an unknown or out-of-group task.')
        dispositions={}
        for task_id,record_id in disposition_ids.items():
            try:
                record=self._input_disposition_store().get(study_id,record_id)
            except (ValueError, OSError):
                if study['task_type'] == 'prognosis':
                    raise StudyServiceError('Diagnosis input-unavailable dispositions cannot supply prognosis; a current schema2 forecast disposition is required.') from None
                raise
            _require(record.get('task_id')==task_id and record.get('status')=='input_unavailable'
                     and record.get('sha256')==record_id and record.get('approved') is True,
                     'Input disposition does not match its selected task or approval.')
            if study['task_type'] == 'prognosis':
                _require(record.get('schema_version') == 2 and record.get('kind') == 'reviewed_prognosis_input_disposition'
                         and record.get('task_type') == 'prognosis' and record.get('study_config_sha256') == study['config_sha256']
                         and record.get('question') == study['question'] and record.get('forecast_horizon') == study['forecast_horizon'],
                         'Diagnosis input-unavailable dispositions cannot supply a prognosis task or cutoff; an exact schema2 forecast disposition is required.')
            else:
                _require(record.get('schema_version',1) == 1 and record.get('task_type','diagnosis') == 'diagnosis',
                         'Forecast input dispositions cannot replace diagnosis observations.')
            dispositions[task_id]=record
        _require(catalog['approved_tasks'] or dispositions and settings['mode']=='offline',
                 'No reviewed observation tasks are available. Live studies need runnable comparisons; offline accounting needs explicit input dispositions.')
        if selection:
            _require(full_catalog_count==selection['task_count'],
                     'The selected group differs from the source task inventory.')
        _require(type(settings["task_scope"]) is str and settings["task_scope"] in {"reviewed_tasks_only", "full_study"}, "Choose an explicit task scope.")
        unresolved=[task for task in catalog['blocked_tasks'] if task['task_id'] not in dispositions]
        _require(settings["task_scope"] != "full_study" or not unresolved,
                 "Full study remains blocked by unreviewed observation tasks; no silent exclusions were made.")
        safe_task = predictor_task(study) if study['task_type'] == 'diagnosis' else None
        task_definitions = {t['task_id']: (deepcopy(t['task']) if safe_task is None else safe_task)
                            for t in catalog['approved_tasks']}
        task_models = validate_task_model_bindings(settings)
        if task_models is not None:
            _require(set(task_models) <= {t['task_id'] for t in catalog['approved_tasks']},
                     'A numerical binding must identify a selected task with usable reviewed observations.')
        typed_model=settings.get('model_contract')
        _require(typed_model is None or type(typed_model) is dict,'A model contract must be an object.')
        typed=typed_model is not None and 'evidence_policy' in typed_model.get('context',{})
        typed_ids=settings.get('evidence_review_ids')
        frozen_evidence={}
        if task_models is not None:
            source_store = self._source(catalog['study'])
            for task_id, model_selection in task_models.items():
                model = model_selection['model_contract']
                exact = task_definitions[task_id]
                _require(model['task_type'] == exact['task_type'] and model['question'] == exact['question']
                         and model['horizon'] == exact['forecast_horizon']
                         and (exact['task_type'] != 'prognosis' or model['context'].get('forecast_event') == exact['forecast_event']),
                         'Per-task numerical model differs from the exact study question, type or horizon.')
                review = self.observation_review(study, task_id, forecast_ids)
                selected_review = next(t for t in catalog['approved_tasks'] if t['task_id'] == task_id)
                _require(review.get('task_id') == task_id and review['review_sha256'] == selected_review['review_sha256'],
                         'Per-task observation review changed during preparation.')
                saved = self.evidence.get(model_selection['evidence_review_id'], catalog['study'], review, model)
                frozen_evidence[task_id] = {'record_id': saved['sha256'], 'packet_sha256': saved['evidence_packet']['sha256'],
                    'evidence_binding': saved['evidence_binding'], 'narrative_sha256': saved['narrative_sha256']}
        elif typed:
            typed_model=validate_model_contract(typed_model)
            _require(type(typed_ids) is dict and set(typed_ids)=={t['task_id'] for t in catalog['approved_tasks']},
                     'Every selected reviewed task requires exactly one saved typed evidence review; extra task IDs are not accepted.')
            source_store=self._source(catalog['study'])
            for task in catalog['approved_tasks']:
                review=self.observation_review(study, task['task_id'], forecast_ids)
                _require(review.get('task_id')==task['task_id'] and review['review_sha256']==task['review_sha256'],
                         'Observation review changed or belongs to another task during preparation.')
                saved=self.evidence.get(typed_ids[task['task_id']],catalog['study'],review,typed_model)
                frozen_evidence[task['task_id']]={'record_id':saved['sha256'],
                    'packet_sha256':saved['evidence_packet']['sha256'],'evidence_binding':saved['evidence_binding'],
                    'narrative_sha256':saved['narrative_sha256']}
        else:
            _require(typed_ids is None,'Typed evidence reviews require an explicit model evidence policy.')
        if settings.get("semantic_evaluator") is not None:
            identity = settings["semantic_evaluator"]
            _require(type(identity) is dict and set(identity) == {"provider", "model_id", "prompt_version"}
                     and all(type(x) is str and x.strip() for x in identity.values())
                     and identity["prompt_version"] in {"paired_semantic_review_v1","paired_semantic_review_v2_blinded",
                                                        "paired_semantic_review_v3_rubric_bound", SEMANTIC_V4, forecast_protocol.VERSION}, "Invalid semantic evaluator identity.")
        if settings.get("semantic_reference_review") is not None:
            review = settings["semantic_reference_review"]
            _require(type(review) is dict and set(review) == {"approved", "reviewer", "scope"}
                     and review["approved"] is True and all(type(review[k]) is str and review[k].strip() for k in ("reviewer", "scope")),
                     "Text reference suitability requires explicit approval, reviewer and scope.")
        from .engine import _shared_reference_context
        _shared_reference_context(settings["shared_references"])
        for key, condition in (("baseline_parameter_snapshot", "without_history"), ("history_parameter_snapshot", "with_history")):
            if settings.get(key) is not None:
                snapshot = validate_parameter_snapshot(settings[key])
                _require(snapshot["condition"] == condition, "Initial table belongs to the wrong history condition.")
                _require(settings.get("model_contract") is not None and snapshot["model_contract_sha256"] == settings["model_contract"]["sha256"],
                         "Initial table needs its matching explicit model contract.")
                self.io.snapshots.save(snapshot)
        if settings.get("table_update_policy") is not None:
            policy = freeze_update_policy(settings["table_update_policy"])
            settings["table_update_policy"] = policy
            initial = settings.get("history_parameter_snapshot")
            package = settings.get("history_admitted_model")
            _require(initial is not None and package is not None, "An update policy needs an explicitly reviewed initial history table.")
            _require(model_readiness(initial["model_contract"])["status"] == "ready_for_parameter_review",
                     "An update policy cannot bypass population or coding review.")
            _require(policy["initial_snapshot_sha256"] == initial["sha256"]
                     and policy["model_contract_sha256"] == initial["model_contract_sha256"]
                     and policy["population_sha256"] == population_identity(initial["model_contract"])
                     and policy["source_policy_sha256"] == initial["source_context"]["policy_sha256"] == settings["source_policy_sha256"]
                     and set(policy["prior_strengths"]) == {r["row_id"] for r in initial["rows"]},
                     "Update policy differs from its initial model, population, strengths or source scope.")
            admitted = admit(package)
            _require(admitted["model"] == initial["model"] and "parameter-snapshot:" + initial["sha256"] in admitted["review"]["parameter_sources"],
                     "Initial admission must review this exact history table.")
            self.io._write("table_admissions", digest({"snapshot": initial["sha256"], "policy": policy["sha256"]}),
                           {"package": package, "method": "initial_explicit_review", "calibration_claim": False}, immutable=True)
        study = catalog["study"]
        learning = self.learning.status(learning_plan_id)
        lp, progress, knowledge = learning["plan"], learning["progress"], learning["knowledge"]
        lineage = None
        if settings.get('learning_lineage_id') is not None:
            reuse = self._learning_reuse_store().resolve(settings['learning_lineage_id'], study, self.learning)
            lineage = reuse['binding']
            _require(lineage['source_plan_id'] == learning_plan_id, 'The selected lineage belongs to another learning plan.')
            lp, progress, knowledge = reuse['plan'], reuse['progress'], reuse['knowledge']
            # A frozen snapshot can intentionally be older than the source's
            # current progress; its effective prefix is the saved version.
            if lineage['mode'] == 'frozen_snapshot':
                progress = {**progress, 'completed_reports': lineage['starting_completed_reports']}
        else:
            _require(lp["study_id"] == study_id and lp["study_config_sha256"] == study["config_sha256"],
                     "Learning plan belongs to a different study version.")
        _require(lp["dataset"]["manifest_sha256"] == study["dataset"]["manifest_sha256"],
                 "Learning and test source packages differ.")
        self._validate_task_parameter_boundaries(task_models, lp, self._source(study))
        for selected in (task_models or {}).values():
            for prefix in ('baseline', 'history'):
                self.io.snapshots.save(selected[prefix + '_parameter_snapshot'])
        tasks = []
        reviews = {}
        all_learning_events = {row["source"]["ev_id"] for row in lp["reports"]}
        source_tasks={task['task_id']:task for task in self._source(study).list_tasks()}
        selected_by_id={task['task_id']:task for task in catalog['approved_tasks']}
        selected_by_id.update({task_id:{'task_id':task_id,'event_date':source_tasks[task_id].get('event_date'),
                              'source':{'ev_id':record['event_id']},'observation_text':''}
                              for task_id,record in dispositions.items()})
        # Preserve the frozen source inventory order, including unavailable
        # entries in their original positions; review status is not a schedule.
        selected_sources=[selected_by_id[task_id] for task_id in source_tasks if task_id in selected_by_id]
        for source in selected_sources:
            _require(source["source"]["ev_id"] not in all_learning_events,
                     "A reviewed test event is present in the learning plan, including its completed prefix.")
            forecast_unavailable = study['task_type'] == 'prognosis' and source['task_id'] in dispositions
            if forecast_unavailable:
                record = dispositions[source['task_id']]
                task_entry = {'task_id':source['task_id'], 'case_id':source['task_id'], 'event_id':record['event_id'],
                              'target_id':None, 'task':unavailable_prognosis_descriptor(record), 'narrative':'',
                              'observations_sha256':digest(''), 'reviewed':True,
                              'input_disposition':{'schema_version':2,'status':'input_unavailable',
                                  'record_sha256':record['sha256'],'reason_code':record['reason_code'],'reason':record['reason']}}
                tasks.append(task_entry)
                continue
            exact = deepcopy(task_definitions[source['task_id']] if safe_task is None else safe_task)
            horizon = exact["forecast_horizon"]
            if settings.get("model_contract") is not None:
                model = validate_model_contract(settings["model_contract"])
                _require(model["task_type"] == exact["task_type"] and model["question"] == exact["question"],
                         "Selected numerical model does not match the saved study question.")
                _require(exact["task_type"] != "prognosis" or model["horizon"] == horizon,
                         "Saved study and numerical model forecast horizons differ.")
                _require(exact['task_type'] != 'prognosis' or model['context'].get('forecast_event') == exact['forecast_event'],
                         'Saved forecast event and numerical model differ.')
            task_entry={"task_id": source["task_id"], "case_id": source["task_id"],
                          "event_id": source["source"]["ev_id"], "target_id": "question-" + digest({k:exact[k] for k in ("task_type","question","forecast_event","forecast_horizon")})[:32],
                          "task": exact, "narrative": source["observation_text"],
                          "observations_sha256": digest(source["observation_text"]), "reviewed": True}
            if source['task_id'] in dispositions:
                record=dispositions[source['task_id']]
                task_entry['input_disposition']={'status':'input_unavailable','record_sha256':record['sha256'],
                    'reason_code':record['reason_code'],'reason':record['reason']}
            else:
                reviews[source["task_id"]] = source["review_sha256"]
                if task_models is not None and source['task_id'] in task_models:
                    selected_model = task_models[source['task_id']]
                    task_entry['numerical_binding'] = {
                        'model_contract_sha256': selected_model['model_contract']['sha256'],
                        'baseline_table_sha256': selected_model['baseline_parameter_snapshot']['sha256'],
                        'history_table_sha256': selected_model['history_parameter_snapshot']['sha256']}
            tasks.append(task_entry)
        offset = progress["completed_reports"]
        reports = [{"report_id": row["report_id"], "event_id": row["source"]["ev_id"], "source_sha256": row["report_sha256"]}
                   for row in lp["reports"][offset:]]
        accounting_only = study['task_type'] == 'prognosis' and settings['mode'] == 'offline' and not catalog['approved_tasks'] and bool(dispositions)
        if accounting_only or lineage is not None and lineage['mode'] == 'frozen_snapshot':
            reports = []
        validate_frozen_learning_predictor(settings, lp, lineage, knowledge, reports)
        initial = knowledge["version_id"] if knowledge else digest({"learning_plan_id": learning_plan_id, "state": "empty_notebook"})
        table = lambda key: settings.get(key, {}).get("sha256") if settings.get(key) is not None else None
        prepared = self.runner.prepare({"study_id": study_id, "mode": settings["mode"], "learning_reports": reports,
            "tasks": tasks, "shared_settings": deepcopy(settings),
            "frozen": {"dataset_sha256": study["dataset"]["manifest_sha256"], "shared_settings_sha256": digest(settings),
                       "source_policy_sha256": settings["source_policy_sha256"], "shared_model_sha256": settings["shared_model_sha256"],
                       "baseline_table_sha256": table("baseline_parameter_snapshot"),
                       "initial_history_knowledge_sha256": initial, "initial_history_table_sha256": table("history_parameter_snapshot")}})
        binding = {"plan_id": prepared["sha256"], "study_id": study_id, "study_config_sha256": study["config_sha256"],
                   "learning_plan_id": learning_plan_id, "learning_plan_sha256": lp["plan_sha256"],
                   "learning_offset": offset, "approved_reviews": reviews, "blocked_tasks": unresolved,
                   "scope": settings["task_scope"], "reference_answers_opened_during_preparation": False,
                   "predictor_projection_version": (PROGNOSIS_PROJECTION_VERSION if study['task_type'] == 'prognosis'
                                                     else PREDICTOR_PROJECTION_VERSION),
                   "predictor_tasks_sha256": digest([{ "task_id": t["task_id"], "task": t["task"]} for t in tasks])}
        if selection is not None:binding['cohort_selection']=deepcopy(selection)
        if typed or task_models is not None:binding['evidence_reviews']=deepcopy(frozen_evidence)
        if dispositions:binding['input_dispositions']=deepcopy(dispositions)
        if accounting_only:binding['unavailable_accounting_only']=True
        if study['task_type'] == 'prognosis':binding['prognosis_review_ids']=deepcopy(forecast_ids)
        if lineage is not None:binding['learning_lineage']=deepcopy(lineage)
        binding["sha256"] = digest(binding)
        self.io._write("bindings", prepared["sha256"], binding, immutable=True)
        return {"plan": prepared, "binding": binding, "status": self.status(prepared["sha256"])}

    def _binding(self, plan_id):
        value = self.io._read("bindings", plan_id)
        _require(value.get("plan_id") == plan_id and value.get("sha256") == digest({k: v for k, v in value.items() if k != "sha256"}),
                 "Study execution binding changed.")
        _require(self.studies.get(value["study_id"])["config_sha256"] == value["study_config_sha256"],
                 "Saved study settings changed.")
        if value.get('cohort_selection') is not None:
            selected=value['cohort_selection']
            current=self._cohort_store().selection(selected['cohort_disposition_id'],self.studies.get(value['study_id']),selected['analysis_group'])
            _require(selected==current,'Saved execution cohort selection changed.')
        return value

    def status(self, plan_id):
        binding = self._binding(plan_id)
        state = self.runner.status(plan_id)
        learning = self.learning.status(binding["learning_plan_id"])
        source_live_progress = None
        if binding.get('learning_lineage', {}).get('mode') == 'frozen_snapshot':
            source_live_progress = deepcopy(learning['progress'])
            frozen_knowledge = self.learning.get_version(binding['learning_plan_id'], state['knowledge_sha256'])
            effective_progress = {**learning['progress'], 'status': 'frozen_snapshot',
                'completed_reports': binding['learning_offset'], 'latest_version_id': frozen_knowledge['version_id'],
                'current_report_id': None, 'current_role': None, 'attempt_id': None,
                'provider_calls': 0, 'cached_calls': 0, 'unconfirmed_calls': 0,
                'reason': 'This execution reuses a fixed saved notebook and performs no new learning calls.'}
            learning = {**learning, 'knowledge': frozen_knowledge, 'progress': effective_progress}
            from .study_protocol import project_learning
            learning.update(project_learning(learning['plan'], effective_progress, frozen_knowledge))
            if 'stage_checkpoints' in learning:
                used_reports = set(frozen_knowledge['processed_report_ids'])
                learning['stage_checkpoints'] = [record for record in learning['stage_checkpoints']
                    if set(record.get('processed_report_ids', [])) <= used_reports]
        pairs = [self.runner.pairs.get(pair_id) for pair_id in state["pair_ids"]]
        runs, events = [], []
        for pair in pairs:
            for arm, record in pair["predictions"].items():
                raw = record["prediction"].get("raw_output")
                runs.append({"pair_id": pair["pair"]["pair_id"], "condition": arm,
                             "status": record["prediction"]["status"], "result": deepcopy(raw)})
                if type(raw) is dict: events = deepcopy(raw.get("events", []))
        if not events: events = deepcopy(learning.get("events", []))
        for cancelled in state.get("cancellations", []):
            raw = cancelled.get("partial")
            if type(raw) is dict and "events" in raw:
                runs.append({"pair_id": cancelled["operation"].get("pair_id"),
                             "condition": cancelled["operation"].get("arm"), "status": "cancelled", "result": deepcopy(raw)})
        table_change = next((r.get("receipt", {}).get("table_update") for r in reversed(state["learning_receipts"])
                             if r.get("receipt", {}).get("table_update")), None)
        prepared = self.runner.get_plan(plan_id)['plan']
        numerical = None
        if 'task_model_bindings' in prepared['shared_settings']:
            unavailable_inputs = sum('input_disposition' in t for t in prepared['tasks'])
            available = sum('numerical_binding' in t for t in prepared['tasks'])
            numerical = {'mode': 'per_task_frozen_tables', 'total_tasks': len(prepared['tasks']),
                         'reviewed_numerical_bindings': available,
                         'numerical_unavailable_tasks': len(prepared['tasks']) - unavailable_inputs - available,
                         'input_unavailable_tasks': unavailable_inputs,
                         'reason': 'A binding is reviewed applicability, not a calibration or successful-run claim.'}
        reuse = None
        if binding.get('learning_lineage') is not None:
            lineage = binding['learning_lineage']
            effective = binding['learning_offset'] + state['learning_index']
            total = len(learning['plan']['reports'])
            reuse = {'lineage_id': lineage['sha256'], 'mode': lineage['mode'],
                     'source_study_id': lineage['source_study_id'], 'source_plan_id': lineage['source_plan_id'],
                     'starting_version_id': lineage['starting_version_id'],
                     'execution_start_version_id': prepared['frozen']['initial_history_knowledge_sha256'],
                     'effective_knowledge_version_id': state['knowledge_sha256'],
                     'reused_reports': binding['learning_offset'], 'new_reports': state['learning_index'],
                     'effective_reports': effective, 'source_plan_reports': total,
                     'source_current_completed_reports': (source_live_progress or learning['progress'])['completed_reports'],
                     'source_progress_scope': 'The learning record shows the notebook used here; source_live_progress is original lineage activity only.',
                     'full_history_completed': effective == total,
                     'scope': 'Frozen partial history only; no remaining reports will run.' if lineage['mode'] == 'frozen_snapshot'
                              else 'One original learning lineage; its saved prefix is reused without repeat calls.'}
        accounting = None
        if binding.get('unavailable_accounting_only') is True:
            source_progress = source_live_progress or learning['progress']
            completed = source_progress['completed_reports']
            total = len(learning['plan']['reports'])
            accounting = {'status':'forecast_inputs_unavailable', 'learning_reports_executed':0,
                          'source_learning_completed_reports':completed,'source_learning_total_reports':total,
                          'source_learning_complete':completed == total,
                          'scope':'Unavailable-input accounting only. No new learning or predictions; source learning progress is separate.'}
        return {"plan_id": plan_id, "binding": binding, "state": state, "learning": learning,
                **({'unavailable_accounting':accounting} if accounting is not None else {}),
                **({'learning_reuse': reuse} if reuse is not None else {}),
                **({'source_live_progress': source_live_progress} if source_live_progress is not None else {}),
                "numerical_coverage": numerical,
                "parameter_update": ({"status": "computed", **table_change} if table_change else None),
                "pairs": pairs, "raw_runs": runs, "events": events,
                "events_scope": "previous_saved_run" if (state.get("in_flight") or {}).get("phase") == "predict" else
                                "latest_saved_run" if runs else "saved_learning",
                "active_operation": deepcopy(state.get("in_flight")),
                "scope": "Unavailable forecast inputs accounted for; historical learning remains separate and may be incomplete" if accounting is not None else "partial reviewed-task execution" if binding["blocked_tasks"] else "All selected cases reviewed, including any marked input unavailable",
                "reference_access": "Reference data is not included in this status response."}

    def _validated_execution(self, plan_id):
        """Recheck persisted inputs without constructing a provider or opening answers."""
        binding = self._binding(plan_id)
        prepared = self.runner.get_plan(plan_id)["plan"]
        settings = prepared["shared_settings"]
        if "prompt_profile" in settings:
            from .prompt_profiles import validate_prompt_profile
            validate_prompt_profile(settings["prompt_profile"])
        study = self.studies.get(binding['study_id'])
        if "prompt_profile" in settings:
            _require(study["task_type"] == settings["prompt_profile"]["task_type"],
                     "The causal-focus profile applies only to a diagnosis study.")
        prognosis = study['task_type'] == 'prognosis'
        projection = PROGNOSIS_PROJECTION_VERSION if prognosis else PREDICTOR_PROJECTION_VERSION
        _require(binding.get("predictor_projection_version") == projection,
                 "This execution predates predictor-safe observation projection. Prepare a new execution; saved results remain unchanged.")
        accounting_only = binding.get('unavailable_accounting_only') is True
        expected_accounting = prognosis and prepared['mode'] == 'offline' and all('input_disposition' in t for t in prepared['tasks'])
        _require(accounting_only == expected_accounting and (not accounting_only or not prepared['learning_reports']),
                 'Unavailable forecast accounting cannot execute learning or hide runnable tasks.')
        forecast_ids = settings.get('prognosis_review_ids', {})
        if prognosis:
            _require(type(forecast_ids) is dict
                     and forecast_ids == binding.get('prognosis_review_ids')
                     and set(forecast_ids) == {t['task_id'] for t in prepared['tasks'] if 'input_disposition' not in t},
                     'The frozen prognosis review selection changed or is incomplete.')
            _require(settings.get('semantic_evaluator') is None and 'evaluation_protocol' not in settings or forecast_protocol.semantic_version(settings) == forecast_protocol.VERSION,
                     'Prognosis semantic scoring requires a separate validated outcome/horizon protocol.')
            for task in prepared['tasks']:
                if 'input_disposition' in task:
                    continue
                review = self.observation_review(study, task['task_id'], forecast_ids)
                _require('input_disposition' not in task and task['task'] == predictor_task(study, review)
                         and review['review_sha256'] == binding['approved_reviews'][task['task_id']]
                         and task['narrative'] == review['observation_text']
                         and task['observations_sha256'] == digest(review['observation_text'])
                         and task['event_id'] == review['source']['ev_id'] and task['case_id'] == task['task_id']
                         and task['target_id'] == 'question-' + digest({k: task['task'][k] for k in
                             ('task_type', 'question', 'forecast_event', 'forecast_horizon')})[:32],
                         'The frozen prognosis task, early observations or source changed.')
            safe_projection = True
        else:
            safe_task = predictor_task(study)
            safe_projection = all(task['task'] == safe_task for task in prepared['tasks'])
        _require(safe_projection
                 and binding.get("predictor_tasks_sha256") == digest(
                     [{"task_id": task["task_id"], "task": task["task"]} for task in prepared["tasks"]]),
                 "The execution task contains unreviewed predictor context. Prepare a new execution from the approved observations.")
        frozen_dispositions=binding.get('input_dispositions',{})
        _require(type(frozen_dispositions) is dict and set(frozen_dispositions)==
                 {task['task_id'] for task in prepared['tasks'] if 'input_disposition' in task},
                 'The execution unavailable-input bindings are incomplete.')
        _require(settings.get('input_disposition_ids',{})==
                 {task_id:record.get('sha256') for task_id,record in frozen_dispositions.items()},
                 'The execution unavailable-input identities differ from its frozen settings.')
        for task in prepared['tasks']:
            if task['task_id'] not in frozen_dispositions:continue
            record=frozen_dispositions[task['task_id']]
            current=self._input_disposition_store().get(binding['study_id'],record['sha256'])
            expected_disposition={'status':'input_unavailable','record_sha256':record['sha256'],
                                  'reason_code':record['reason_code'],'reason':record['reason']}
            if prognosis:
                _require(record.get('schema_version') == 2 and record.get('kind') == 'reviewed_prognosis_input_disposition'
                         and record.get('task_type') == 'prognosis' and record.get('study_config_sha256') == study['config_sha256']
                         and record.get('question') == study['question'] and record.get('forecast_horizon') == study['forecast_horizon']
                         and task['task'] == unavailable_prognosis_descriptor(record) and task['target_id'] is None,
                         'The forecast-unavailable task descriptor changed.')
                expected_disposition['schema_version']=2
            _require(current==record and task['event_id']==record['event_id'] and task['narrative']==''
                     and task['observations_sha256']==digest('') and task['input_disposition']==expected_disposition,
                     'An unavailable-input review changed; prepare a new execution.')
        evidence_records={}
        if settings.get('cohort_disposition_id') is None:
            _require(not self._cohort_store().list(study['package_id']),
                     'This saved execution predates the approved cohort disposition. Prepare a new group-bound execution; the old record remains viewable.')
        source = self._source(study)
        pilot_ids = validate_pilot_task_ids(settings, binding['approved_reviews'])
        if pilot_ids is not None:
            expected_order = [t['task_id'] for t in source.list_tasks() if t['task_id'] in pilot_ids]
            _require([t['task_id'] for t in prepared['tasks']] == expected_order
                     and set(expected_order) == set(pilot_ids),
                     'Frozen pilot task selection or source order changed.')
        typed_model=settings.get('model_contract')
        task_models = validate_task_model_bindings(settings)
        if task_models is not None:
            expected_tasks = set(task_models)
            _require(expected_tasks <= {t['task_id'] for t in prepared['tasks'] if 'input_disposition' not in t},
                     'Per-task numerical binding refers to an unavailable or unselected input.')
            for task in prepared['tasks']:
                selection = task_models.get(task['task_id'])
                expected = None if selection is None else {'model_contract_sha256': selection['model_contract']['sha256'],
                    'baseline_table_sha256': selection['baseline_parameter_snapshot']['sha256'],
                    'history_table_sha256': selection['history_parameter_snapshot']['sha256']}
                _require(task.get('numerical_binding') == expected,
                         'The frozen task numerical binding changed; prepare a new execution.')
        else:
            expected_tasks = {t['task_id'] for t in prepared['tasks'] if 'input_disposition' not in t}
        if task_models is not None or typed_model is not None and 'evidence_policy' in typed_model.get('context',{}):
            frozen=binding.get('evidence_reviews')
            _require(type(frozen) is dict and set(frozen)==expected_tasks,
                     'The execution lacks complete frozen typed evidence reviews; prepare a new execution.')
            evidence_ids = ({task_id: value['evidence_review_id'] for task_id,value in task_models.items()}
                            if task_models is not None else settings.get('evidence_review_ids'))
            _require(evidence_ids=={task_id:entry.get('record_id') for task_id,entry in frozen.items()},
                     'The frozen typed evidence IDs differ from the execution settings.')
            for task in prepared['tasks']:
                if task['task_id'] not in expected_tasks:continue
                review=self.observation_review(study, task['task_id'], forecast_ids)
                _require(review.get('task_id')==task['task_id'] and review['review_sha256']==binding['approved_reviews'][task['task_id']],
                         'Observation review changed; prepare a new execution plan.')
                model = task_models[task['task_id']]['model_contract'] if task_models is not None else typed_model
                _require(model['task_type'] == task['task']['task_type'] and model['question'] == task['task']['question']
                         and model['horizon'] == task['task']['forecast_horizon']
                         and (not prognosis or model['context'].get('forecast_event') == task['task']['forecast_event']),
                         'Per-task model no longer matches the exact task.')
                saved=self.evidence.get(frozen[task['task_id']]['record_id'],study,review,model)
                _require(frozen[task['task_id']]=={'record_id':saved['sha256'],
                    'packet_sha256':saved['evidence_packet']['sha256'],'evidence_binding':saved['evidence_binding'],
                    'narrative_sha256':saved['narrative_sha256']}, 'The frozen typed evidence binding changed.')
                evidence_records[task['task_id']]=saved
        lp = self.learning.status(binding["learning_plan_id"])["plan"]
        _require(lp["plan_sha256"] == binding["learning_plan_sha256"], "Learning source plan changed.")
        if settings.get('learning_lineage_id') is not None:
            reuse = self._learning_reuse_store().resolve(settings['learning_lineage_id'], study, self.learning)
            lineage = reuse['binding']
            _require(lineage == binding.get('learning_lineage') and lineage['source_plan_id'] == binding['learning_plan_id']
                     and reuse['plan'] == lp, 'The saved shared learning lineage changed.')
            offset = binding['learning_offset']
            _require(type(offset) is int and lineage['starting_completed_reports'] <= offset <= len(lp['reports']),
                     'The execution learning prefix is invalid.')
            if offset:
                initial = self.learning.get_version(binding['learning_plan_id'],
                                                    prepared['frozen']['initial_history_knowledge_sha256'])
                _require(initial is not None and initial['processed_report_ids'] == [r['report_id'] for r in lp['reports'][:offset]],
                         'The execution starting notebook differs from its original saved prefix.')
            else:
                initial = None
                _require(prepared['frozen']['initial_history_knowledge_sha256'] == digest(
                    {'learning_plan_id': binding['learning_plan_id'], 'state': 'empty_notebook'}),
                    'An empty learning prefix cannot name a saved notebook.')
            if accounting_only:
                _require(not prepared['learning_reports'], 'Unavailable-input accounting cannot execute source learning.')
            elif lineage['mode'] == 'frozen_snapshot':
                _require(not prepared['learning_reports'] and offset == lineage['starting_completed_reports']
                         and initial is not None and initial['version_id'] == lineage['starting_version_id'],
                         'Frozen learning reuse cannot run later reports or change its saved version.')
            else:
                expected_reports = [{'report_id': r['report_id'], 'event_id': r['source']['ev_id'], 'source_sha256': r['report_sha256']}
                                    for r in lp['reports'][offset:]]
                _require(prepared['learning_reports'] == expected_reports,
                         'Continuation must use the original remaining learning sequence.')
        else:
            _require(binding.get('learning_lineage') is None and lp['study_id'] == binding['study_id']
                     and lp['study_config_sha256'] == study['config_sha256'],
                     'Learning plan belongs to a different study version without an explicit lineage.')
        validate_frozen_learning_predictor(settings, lp, binding.get('learning_lineage'),
            initial if settings.get('learning_lineage_id') else None, prepared['learning_reports'])
        self._validate_task_parameter_boundaries(task_models, lp, source)
        # An approved span cannot be replaced between preparation and running.
        checkpoint = self.runner.status(plan_id)
        if (checkpoint["learning_index"] == len(prepared["learning_reports"])
                and checkpoint["task_index"] < len(prepared["tasks"])):
            task_id = prepared["tasks"][checkpoint["task_index"]]["task_id"]
            if task_id not in frozen_dispositions:
                _require(self.observation_review(study, task_id, forecast_ids)["review_sha256"] == binding["approved_reviews"][task_id],
                         "Observation review changed; prepare a new execution plan.")
        return binding, prepared, settings, source, evidence_records, lp, checkpoint

    @staticmethod
    def _local_input_pending(plan, state):
        return (state['learning_index'] == len(plan['learning_reports'])
                and state['task_index'] < len(plan['tasks'])
                and state['in_flight'] is None
                and 'input_disposition' in plan['tasks'][state['task_index']])

    def local_step_available(self, plan_id):
        """Read-only eligibility for local bookkeeping, with full input revalidation."""
        _, plan, _, _, _, _, state = self._validated_execution(plan_id)
        return self._local_input_pending(plan, state)

    def run_local_step(self, plan_id):
        """Record exactly one reviewed unavailable input, or return None.

        Configured learning must already be checkpointed. No readiness, budget,
        provider or reference capability is supplied to this local-only step.
        """
        _, plan, _, _, _, _, state = self._validated_execution(plan_id)
        if not self._local_input_pending(plan, state):
            return None
        def forbidden(*args, **kwargs):
            raise StudyServiceError('A local input-disposition step cannot execute external work.')
        self.runner.run_step(plan_id, learning_step=forbidden, predictor=forbidden,
                             reference_loader=forbidden, readiness=forbidden, budget=None)
        return self.status(plan_id)

    def validate_parameter_sources(self, plan_id, parameter_source_guard):
        """Recheck all frozen numerical sources without constructing a provider."""
        _, prepared, settings, _, _, _, _ = self._validated_execution(plan_id)
        selections = list(settings['task_model_bindings'].values()) if 'task_model_bindings' in settings else [settings]
        snapshots = {value['sha256']: value for selection in selections
                     for key in ('baseline_parameter_snapshot', 'history_parameter_snapshot')
                     for value in [selection.get(key)] if value is not None}
        if snapshots:
            _require(callable(parameter_source_guard), 'Live numerical execution requires authenticated parameter-source checks.')
        for value in snapshots.values():
            snapshot = validate_parameter_snapshot(value)
            _require(snapshot['source_context']['policy_sha256'] == settings['source_policy_sha256'],
                     'Numerical parameter sources differ from the frozen execution source policy.')
            descriptor = {'source_context': deepcopy(snapshot['source_context']),
                          'questions': parameter_questions(snapshot['model_contract'], snapshot['source_context']),
                          'purpose': 'prediction_parameter_source_validation'}
            descriptor['sha256'] = digest(descriptor)
            receipt = parameter_source_guard(descriptor)
            _require(type(receipt) is dict and receipt.get('status') == 'allowed'
                     and receipt.get('prepared_request_sha256') == descriptor['sha256']
                     and receipt.get('policy_sha256') == settings['source_policy_sha256']
                     and ('screening_sha256' not in settings or
                          receipt.get('screening_sha256') == settings['screening_sha256']),
                     'Parameter-source guard did not return a matching authenticated allowed receipt.')
        return {'validated_snapshots': len(snapshots), 'provider_calls': 0}

    def run_step(self, plan_id, provider, *, budget, readiness, research=None, prediction_mapper=None,
                 reference_mapper=None, reference_loader=None, retry_unconfirmed=False,
                 semantic_matcher=None, table_updater=None, admission_factory=None, parameter_source_guard=None):
        _require(all(callback is None or callable(callback) for callback in
                     (research, prediction_mapper, reference_mapper, reference_loader, semantic_matcher, table_updater, admission_factory, parameter_source_guard)),
                 "Optional research and mapping capabilities must be callable.")
        binding, prepared, settings, source, evidence_records, lp, checkpoint = self._validated_execution(plan_id)
        prognosis = self.studies.get(binding['study_id'])['task_type'] == 'prognosis'
        _require(not prognosis or prediction_mapper is None,
                 'Prognosis probability mappings must come from the validated saved Bayesian result.')
        _require(not prognosis or semantic_matcher is None or forecast_protocol.semantic_version(settings) == forecast_protocol.VERSION,
                 'Prognosis semantic scoring requires a separate validated outcome/horizon protocol.')
        _require('task_model_bindings' not in settings or table_updater is None,
                 'Per-task frozen models do not support a global automatic table updater.')
        if prepared['mode'] == 'live':
            self.validate_parameter_sources(plan_id, parameter_source_guard)
        if table_updater is not None:
            _require(settings.get("history_parameter_snapshot") is not None,
                     "A table updater requires an explicit initial history table; no prior is invented.")
        _require(admission_factory is None or settings.get("table_update_policy") is not None,
                 "Automatic derivative admission requires an explicit frozen update policy.")
        if settings["mode"] == "live":
            configured = getattr(provider, "configuration", {}).get("models", {})
            _require(digest(configured) == settings["shared_model_sha256"],
                     "The live provider differs from the frozen study model configuration.")
            if "broad_research_method" in settings:
                from .broad_method import validate_broad_method, method_record
                validate_broad_method(settings["broad_research_method"])
                _require(getattr(research, 'formal_evaluation_eligible', None) is False
                         and method_record(research) == settings['broad_research_method'],
                         'Broad research differs from its explicit frozen development method.')
            elif getattr(research, 'formal_evaluation_eligible', None) is False:
                raise StudyServiceError('Broad research requires an explicit frozen method record.')
            gateway = getattr(research, "gateway", None)
            _require(gateway is not None and gateway.policy_sha256 == settings["source_policy_sha256"],
                     "The active source policy does not match the frozen study policy.")
            _require(settings.get("screening_sha256") == gateway.index_sha256,
                     "The active source screening index differs from the frozen study index.")
            identity = lp["model_identity"]
            cross_model = validate_frozen_learning_predictor(settings, lp, binding.get('learning_lineage'),
                self.learning.get_version(binding['learning_plan_id'], prepared['frozen']['initial_history_knowledge_sha256'])
                    if settings.get('frozen_learning_predictor') is not None else None,
                prepared['learning_reports'], configured=configured)
            if cross_model is None:
                _require(configured.get(identity["actor"], {}).get("model_id") == identity["model_id"],
                         "The live learning provider differs from the frozen learning model.")
            else:
                _require(semantic_matcher is not None and
                         getattr(semantic_matcher, 'evaluator_identity', None) == settings['semantic_evaluator'],
                         'Cross-model prediction requires the independently bound Astra evaluator.')
            if binding.get('learning_lineage') is not None:
                _require(configured.get(identity['actor'], {}).get('provider') == identity.get('provider'),
                         'The reused learning provider differs from its original provider identity.')

        def learn(report, context):
            _require(settings.get('frozen_learning_predictor') is None,
                     'Cross-model prediction admission forbids all new learning.')
            current = self.learning.status(binding["learning_plan_id"])
            known = current["knowledge"]
            if known and report["report_id"] in known["processed_report_ids"]:
                _require(known["report_receipt"]["report_id"] == report["report_id"],
                         "Learning advanced outside this execution; prepare again before continuing.")
                result = current
            else:
                index = current["progress"]["completed_reports"]
                _require(index < len(lp["reports"]) and lp["reports"][index]["report_id"] == report["report_id"],
                         "Learning checkpoint differs from the requested report.")
                def stop_check():
                    if self.runner._control(plan_id) in {"pause", "stop"}:
                        raise RunCancelled("Study stopped by user.")
                    check_cancelled()
                try:
                    result = self.learning.run_next(binding["learning_plan_id"], provider.complete, max_reports=1,
                                                    resume=True, retry_unconfirmed=retry_unconfirmed, cancel_check=stop_check,
                                                    request_body_builder=getattr(provider, "request_body", None))
                except RunCancelled as error:
                    latest = self.learning.status(binding["learning_plan_id"])
                    if latest["knowledge"] and latest["knowledge"]["report_receipt"]["report_id"] == report["report_id"]:
                        result = latest
                    else:
                        error.safe_to_resume = latest["progress"].get("unconfirmed_calls", 0) == 0
                        raise
            version = result["knowledge"]
            _require(version and version["report_receipt"]["report_id"] == report["report_id"],
                     "Learning did not produce the expected saved checkpoint.")
            table_id = context["table_sha256"]
            table_receipt = None
            if table_updater is not None:
                previous = self.io.snapshots.load(table_id)
                cache_id = digest({"plan_id": plan_id, "report_id": report["report_id"], "parent_table": table_id})
                try:
                    saved_update = self.io._read("table_steps", cache_id)
                    updated = self.io.snapshots.load(saved_update["snapshot_id"])
                except FileNotFoundError:
                    updated = table_updater(deepcopy(report), deepcopy(version), deepcopy(previous))
                    updated = validate_update_transition(previous, updated, [report["event_id"]])
                    self.io.snapshots.save(updated)
                    self.io._write("table_steps", cache_id, {"snapshot_id": updated["sha256"]}, immutable=True)
                updated = validate_update_transition(previous, updated, [report["event_id"]])
                _require(all(set(item["report_ids"]) <= {report["report_id"]}
                             for item in updated["update_receipt"]["accepted"]),
                         "The table updater counted a report other than the current source.")
                table_id = updated["sha256"]
                table_receipt = deepcopy(updated["update_receipt"])
                policy = settings.get("table_update_policy")
                if policy is not None:
                    old_admission = self.io._read("table_admissions", digest({"snapshot": previous["sha256"], "policy": policy["sha256"]}))["package"]
                    _require(old_admission["model"] == previous["model"], "Parent table admission does not match the saved table.")
                    expected = policy_admission(updated, old_admission, policy)
                    admission_key = digest({"snapshot": table_id, "policy": policy["sha256"]})
                    try:
                        package = self.io._read("table_admissions", admission_key)["package"]
                    except FileNotFoundError:
                        package = admission_factory(deepcopy(updated), deepcopy(old_admission), deepcopy(policy)) if admission_factory else expected
                    candidate = admit(package)
                    _require(candidate["model"] == updated["model"] and
                             set(expected["review"]["parameter_sources"]) <= set(candidate["review"]["parameter_sources"]),
                             "Derivative admission must name the exact new table, parent and approved policy.")
                    self.io._write("table_admissions", admission_key,
                                   {"package": package, "method": "validated_under_preapproved_update_policy",
                                    "policy_sha256": policy["sha256"], "parent_snapshot": previous["sha256"], "calibration_claim": False}, immutable=True)
            stage_checkpoint = None
            if callable(getattr(self.learning, "record_stage_checkpoint", None)):
                stage_checkpoint = self.learning.record_stage_checkpoint(
                    binding["learning_plan_id"], version["version_id"],
                    parameter_snapshot=self.io.snapshots.load(table_id) if table_id is not None else None,
                    execution_plan_id=plan_id)
            return {"knowledge_sha256": version["version_id"], "table_sha256": table_id,
                    "receipt": {"report_id": report["report_id"], "knowledge_version": version["version_id"],
                                "learning_plan_id": binding["learning_plan_id"],
                                "stage_checkpoint": stage_checkpoint,
                                "probability_parameters_learned": bool(table_receipt and table_receipt["accepted"]),
                                "table_update": table_receipt,
                                "table_update_source": {"report_id": report["report_id"], "event_id": report["event_id"],
                                                        "source_sha256": report["source_sha256"]} if table_receipt else None}}

        def predict(task, arm, context):
            _require('input_disposition' not in task, 'Unavailable inputs cannot be sent to a predictor.')
            def stop_check():
                if self.runner._control(plan_id) in {"pause", "stop"}:
                    raise RunCancelled("Study case stopped by user.")
            kwargs = {"mode": "live", "condition": arm, "providers": provider,
                      "shared_references": settings["shared_references"], "task": task["task"], "research": research,
                      "cancel_check": stop_check}
            if "prompt_profile" in settings:
                from .prompt_profiles import validate_prompt_profile
                kwargs["prompt_profile"] = validate_prompt_profile(settings["prompt_profile"])
            if task['task_id'] in evidence_records:
                saved=evidence_records[task['task_id']]
                kwargs.update(evidence_packet=deepcopy(saved['evidence_packet']),
                              evidence_binding=deepcopy(saved['evidence_binding']))
            selection = None
            if arm == "with_history":
                version = self.learning.get_version(binding["learning_plan_id"], context["provenance"]["knowledge_sha256"])
                kwargs["historical_knowledge"], selection = history_context(version, task["narrative"])
            key = "baseline" if arm == "without_history" else "history"
            selected_settings = settings.get('task_model_bindings', {}).get(task['task_id'], {}) if 'task_model_bindings' in settings else settings
            for argument, setting in (("model_contract", "model_contract"),
                                      ("parameter_snapshot", key + "_parameter_snapshot"),
                                      ("admitted_model", key + "_admitted_model")):
                if selected_settings.get(setting) is not None: kwargs[argument] = deepcopy(selected_settings[setting])
            if arm == "with_history" and context["provenance"]["table_sha256"] is not None:
                current_table = self.io.snapshots.load(context["provenance"]["table_sha256"])
                kwargs["parameter_snapshot"] = current_table
                if settings.get("table_update_policy") is not None:
                    policy = settings["table_update_policy"]
                    cached = self.io._read("table_admissions", digest({"snapshot": current_table["sha256"], "policy": policy["sha256"]}))
                    kwargs["admitted_model"] = cached["package"]
                package = kwargs.get("admitted_model")
                if package is not None and (package.get("model") != current_table["model"] or
                        "parameter-snapshot:" + current_table["sha256"] not in package.get("review", {}).get("parameter_sources", [])):
                    # A reviewed original table does not automatically confer
                    # admission on a changed table, even when its math is valid.
                    kwargs.pop("admitted_model")
            try:
                raw = self.engine(task["narrative"], **kwargs)
            except RunError as error:
                if error.partial is None: raise
                raw = deepcopy(error.partial)
                if raw.get("status") == "cancelled":
                    cancelled = RunCancelled("Study case stopped by user.")
                    cancelled.partial = raw
                    cancelled.safe_to_resume = True
                    raise cancelled from None
            if selection is not None: raw["historical_context_selection"] = selection
            if 'task_model_bindings' in settings:
                raw['numerical_availability'] = {'status': 'reviewed_binding' if selected_settings else 'unavailable',
                    'model_contract_sha256': selected_settings.get('model_contract', {}).get('sha256'),
                    'reason': 'Explicit frozen per-task model and tables.' if selected_settings else
                              'No reviewed numerical model binding for this task; no model was substituted.'}
            status = "completed" if raw.get("status") == "completed" else "failed"
            prediction = {"status": status, "leading": None, "candidates": [], "probabilities": {},
                          "probability_kind": "none", "text": raw.get("after", {}).get("text", "No completed answer."),
                          "raw_output": raw}
            if prognosis:
                if status == 'completed':
                    try:
                        mapped, receipt = forecast_probability_mapping(task, raw, selected_settings)
                        prediction.update(mapped)
                    except StudyServiceError as error:
                        receipt = {'status': 'failed', 'reason': str(error)}
                        raw['status'] = 'failed'
                        prediction['status'] = 'failed'
                else:
                    receipt = {'status': 'unavailable', 'reason': 'No completed forecast calculation.'}
                raw['forecast_probability_mapping'] = receipt
            elif prediction_mapper is not None:
                mapped = prediction_mapper(deepcopy(task), deepcopy(raw))
                _require(type(mapped) is dict and set(mapped) == {"leading", "candidates", "probabilities", "probability_kind"},
                         "Prediction mapping must explicitly define reviewed target codes.")
                prediction.update(mapped)
            return prediction

        def reference(contract):
            # Invoked only by PairedEvaluationStore after its verified lock.
            task_type = contract["task_type"]
            if task_type == "prognosis":
                from .prognosis_review import review_source
                task_id = contract['case_id']
                pair = next((self.runner.pairs.get(pair_id) for pair_id in self.runner.status(plan_id)['pair_ids']
                             if self.runner.pairs.get(pair_id)['pair']['contract'] == contract), None)
                _require(pair is not None and pair['locked'], 'Prognosis outcomes require the matching locked pair.')
                return self._prognosis_store().load_reference(
                    settings['prognosis_review_ids'][task_id], contract,
                    self.studies.get(binding['study_id']), review_source(source, task_id), locked_pair=pair)
            if reference_loader is not None:
                return reference_loader(deepcopy(contract))
            originals = source._source("evaluator/references.json")
            original = next((r for r in originals if r["task_id"] == contract["case_id"]), None)
            _require(original is not None, "The locked task has no evaluator reference.")
            _require(type(original.get("narr_cause")) is str and original["narr_cause"].strip()
                     and original.get("cause_sha256") == digest(original["narr_cause"]),
                     "The evaluator cause is missing or differs from its source hash.")
            if reference_mapper is not None:
                return reference_mapper(deepcopy(contract), deepcopy(original))
            text_review = settings.get("semantic_reference_review")
            text_eligible = (settings.get("semantic_evaluator") is not None and semantic_matcher is not None
                             and type(text_review) is dict and text_review.get("approved") is True)
            return {"task_type": task_type, "reviewed": text_eligible, "scorable": text_eligible, "accepted_targets": [],
                    "contradicted_targets": [], "answer_space_complete": False, "binary_labels": {},
                    "categorical_target": None, "horizon": contract["horizon"],
                    "source_receipt": {"task_id": original["task_id"], "cause_sha256": original["cause_sha256"],
                                       "status": "approved_text_comparison_only" if text_eligible else "target_mapping_not_reviewed",
                                       "text_review": deepcopy(text_review)}, "text": original["narr_cause"]}

        self.runner.run_step(plan_id, learning_step=learn, predictor=predict, reference_loader=reference,
                             readiness=readiness, budget=budget, retry_unconfirmed=retry_unconfirmed,
                             semantic_matcher=semantic_matcher)
        return self.status(plan_id)

    def request_pause(self, plan_id):
        binding = self._binding(plan_id)
        if not binding.get('unavailable_accounting_only') and binding.get('learning_lineage', {}).get('mode') != 'frozen_snapshot':
            self.learning.request_stop(binding["learning_plan_id"])
        return self.runner.request_pause(plan_id)

    def request_stop(self, plan_id):
        binding = self._binding(plan_id)
        if not binding.get('unavailable_accounting_only') and binding.get('learning_lineage', {}).get('mode') != 'frozen_snapshot':
            self.learning.request_stop(binding["learning_plan_id"])
        return self.runner.request_stop(plan_id)

    def resume(self, plan_id):
        self._binding(plan_id)
        return self.runner.resume(plan_id)
