"""Validated administrative study settings; saving never starts execution."""
from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import tempfile

from .model_contracts import digest, validate_model_contract, model_readiness
from .parameters import validate_parameter_snapshot
from .table_updates import freeze_update_policy
from .admission import admit
from .evaluation_protocol import VERSION as SEMANTIC_V3, POSSIBLE_CAUSES_VERSION as SEMANTIC_V4, bind_protocol
from . import prognosis_evaluation_protocol as forecast_protocol
from .prompt_profiles import validate_prompt_profile


class ExecutionSettingsError(ValueError):
    pass


def _require(value, message):
    if not value: raise ExecutionSettingsError(message)


def _hash(value):
    return type(value) is str and re.fullmatch(r"[a-f0-9]{64}", value) is not None


TASK_MODEL_FIELDS = {"model_contract", "baseline_parameter_snapshot", "history_parameter_snapshot",
                     "baseline_admitted_model", "history_admitted_model", "evidence_review_id", "applicability_review"}
GLOBAL_NUMERICAL_FIELDS = TASK_MODEL_FIELDS - {"evidence_review_id", "applicability_review"} | {"evidence_review_ids", "table_update_policy"}


def validate_task_model_bindings(settings):
    """Validate already-resolved explicit bindings, without source or model calls."""
    if "task_model_bindings" not in settings:
        return None
    _require(not GLOBAL_NUMERICAL_FIELDS.intersection(settings),
             "Per-task numerical bindings cannot be combined with global model, table, evidence or update settings.")
    mapping = settings["task_model_bindings"]
    _require(type(mapping) is dict and len(mapping) <= 100000, "Per-task numerical bindings must be a bounded task map.")
    for task_id, value in mapping.items():
        _require(type(task_id) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", task_id)
                 and type(value) is dict and set(value) == TASK_MODEL_FIELDS,
                 "Each task binding needs its explicit model, both tables/admissions, evidence review and applicability review.")
        model = validate_model_contract(value["model_contract"])
        _require(model_readiness(model)["status"] == "ready_for_parameter_review"
                 and "evidence_policy" in model["context"],
                 "A per-task model needs reviewed population, coding and applicability plus an explicit evidence policy.")
        _require(_hash(value["evidence_review_id"]), "A saved typed evidence review identity is required.")
        review = value["applicability_review"]
        _require(type(review) is dict and set(review) == {"approved", "reviewer", "scope"}
                 and review["approved"] is True
                 and all(type(review[k]) is str and 0 < len(review[k].strip()) <= 4000 for k in ("reviewer", "scope")),
                 "Each task needs an explicit applicability review; no review is inferred.")
        for prefix, condition in (("baseline", "without_history"), ("history", "with_history")):
            snapshot = validate_parameter_snapshot(value[prefix + "_parameter_snapshot"])
            package = admit(value[prefix + "_admitted_model"])
            _require(snapshot["model_contract_sha256"] == model["sha256"] and snapshot["condition"] == condition
                     and package["model"] == snapshot["model"]
                     and "parameter-snapshot:" + snapshot["sha256"] in package["review"]["parameter_sources"],
                     "Per-task tables and admissions must match the exact model and history condition.")
    return deepcopy(mapping)


class ExecutionSettingsStore:
    def __init__(self, root, studies, models, cohorts=None):
        self.root, self.studies, self.models = Path(root), studies, models
        self.cohorts=cohorts

    def _path(self, study_id):
        _require(type(study_id) is str and re.fullmatch(r"[a-f0-9]{32}", study_id), "Invalid study identifier.")
        path = self.root / (study_id + ".json")
        _require(not any(p.is_symlink() for p in (path, *path.parents)), "Settings storage cannot use symbolic links.")
        return path

    def _resolve(self, settings, study=None, *, bind_default=False):
        required = {"mode", "task_scope", "shared_references", "source_policy_sha256", "shared_model_sha256"}
        optional = {"model_contract", "baseline_parameter_snapshot", "history_parameter_snapshot", "baseline_admitted_model",
                    "history_admitted_model", "screening_sha256", "semantic_evaluator", "semantic_reference_review", "table_update_policy",
                    "cohort_disposition_id", "analysis_group", "cohort_selection", "evidence_review_ids", "input_disposition_ids", "evaluation_protocol", "task_model_bindings", "prognosis_review_ids", "learning_lineage_id", "prompt_profile", "frozen_learning_predictor", "broad_research_method", "pilot_task_ids"}
        aliases = {"model_contract_id": ("model_contract", self.models.get_contract),
                   "baseline_snapshot_id": ("baseline_parameter_snapshot", self.models.get_snapshot),
                   "history_snapshot_id": ("history_parameter_snapshot", self.models.get_snapshot),
                   "baseline_admission_id": ("baseline_admitted_model", lambda value: self.models.get_admission(value)["package"]),
                   "history_admission_id": ("history_admitted_model", lambda value: self.models.get_admission(value)["package"])}
        _require(type(settings) is dict and required <= set(settings) and set(settings) <= required | optional | set(aliases),
                 "Supply explicit mode, task scope, references and source/model identities; unknown settings are not accepted.")
        result = (forecast_protocol.bind_protocol(settings) if forecast_protocol.semantic_version(settings) == forecast_protocol.VERSION else bind_protocol(settings))
        if 'broad_research_method' in result:
            from .broad_method import validate_broad_method
            method = validate_broad_method(result['broad_research_method'])
            _require(method['source_policy_sha256'] == result['source_policy_sha256']
                     and method['screening_sha256'] == result.get('screening_sha256'),
                     'Broad research must retain the declared source policy and screening index.')
        if 'pilot_task_ids' in result:
            ids = result['pilot_task_ids']
            _require(type(ids) is list and 1 <= len(ids) <= 4
                     and all(type(i) is str and re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', i) for i in ids)
                     and len(set(ids)) == len(ids),
                     'Choose one to four exact pilot task IDs.')
        if "prompt_profile" in result:
            result["prompt_profile"] = validate_prompt_profile(result["prompt_profile"])
            _require(study is None or study.get("task_type") == result["prompt_profile"]["task_type"],
                     "The causal-focus profile applies only to a diagnosis study.")
        for name, (target, loader) in aliases.items():
            if name in result:
                _require(target not in result, "Use a saved identity or its object, not both.")
                _require(type(result[name]) is str and bool(result[name].strip()), "Saved model and table identities must be strings.")
                result[target] = loader(result.pop(name))
        if "task_model_bindings" in result:
            _require(type(result["task_model_bindings"]) is dict, "Per-task numerical bindings must be a task map.")
            for binding in result["task_model_bindings"].values():
                _require(type(binding) is dict, "Per-task numerical binding must be an object.")
                for name, (target, loader) in aliases.items():
                    if name in binding:
                        _require(target not in binding and type(binding[name]) is str and bool(binding[name].strip()),
                                 "Use one saved identity or one object for each per-task numerical record.")
                        binding[target] = loader(binding.pop(name))
            validate_task_model_bindings(result)
        _require(result["mode"] in ("live", "offline") and result["task_scope"] in ("full_study", "reviewed_tasks_only"),
                 "Choose an explicit execution mode and task scope.")
        _require(all(_hash(result[k]) for k in ("source_policy_sha256", "shared_model_sha256")), "Valid frozen source/model hashes are required.")
        if "screening_sha256" in result: _require(_hash(result["screening_sha256"]), "Invalid screening identity.")
        if 'input_disposition_ids' in result:
            mapping=result['input_disposition_ids']
            _require(type(mapping) is dict and len(mapping)<=100000 and all(
                type(task) is str and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}',task) and _hash(record)
                for task,record in mapping.items()), 'Input dispositions must map task IDs to saved record hashes.')
        if "learning_lineage_id" in result:
            _require(_hash(result["learning_lineage_id"]), "A saved learning lineage identity is required.")
        if 'prognosis_review_ids' in result:
            mapping = result['prognosis_review_ids']
            _require(study is not None and study.get('task_type') == 'prognosis',
                     'Forecast reviews belong only to a prognosis study.')
            _require(type(mapping) is dict and len(mapping) <= 100000 and all(
                type(task) is str and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}', task) and _hash(record)
                for task, record in mapping.items()),
                'Forecast reviews must map task IDs to immutable reviewed forecast hashes.')
        if study is not None and study.get('task_type') == 'prognosis':
            _require(study.get('forecast_horizon', {}).get('kind') == 'event',
                     'Full-study prognosis currently requires an event-bounded horizon; duration horizons are not implemented.')
            _require(result.get('semantic_evaluator') is None or forecast_protocol.semantic_version(result) == forecast_protocol.VERSION,
                     'The diagnosis text-scoring protocol cannot score forecasts. Prognosis text remains pending review.')
        if study is not None and study.get("task_type") != "prognosis":
            _require(forecast_protocol.semantic_version(result) != forecast_protocol.VERSION, "Forecast text scoring requires a prognosis study.")
        from .engine import _shared_reference_context
        _shared_reference_context(result["shared_references"])
        contract = validate_model_contract(result["model_contract"]) if result.get("model_contract") is not None else None
        if 'evidence_review_ids' in result:
            mapping=result['evidence_review_ids']
            _require(contract is not None and 'evidence_policy' in contract['context'],
                     'Typed evidence review IDs require a model with an explicit evidence policy.')
            _require(type(mapping) is dict and len(mapping)<=100000 and all(
                type(task) is str and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}',task) and _hash(record)
                for task,record in mapping.items()), 'Typed evidence reviews must map task IDs to saved record hashes.')
        for prefix, condition in (("baseline", "without_history"), ("history", "with_history")):
            snapshot = result.get(prefix + "_parameter_snapshot")
            package = result.get(prefix + "_admitted_model")
            if snapshot is not None:
                snapshot = validate_parameter_snapshot(snapshot)
                _require(contract is not None and snapshot["model_contract_sha256"] == contract["sha256"]
                         and snapshot["condition"] == condition, "Saved table differs from its model or history condition.")
            if package is not None:
                admitted = admit(package)
                _require(snapshot is not None and admitted["model"] == snapshot["model"]
                         and "parameter-snapshot:" + snapshot["sha256"] in admitted["review"]["parameter_sources"],
                         "Admission must identify the matching saved table.")
        if result.get("semantic_evaluator") is not None:
            semantic = result["semantic_evaluator"]
            _require(type(semantic) is dict and set(semantic) == {"provider", "model_id", "prompt_version"}
                     and all(type(v) is str and v.strip() for v in semantic.values())
                     and semantic["prompt_version"] in {"paired_semantic_review_v1","paired_semantic_review_v2_blinded",SEMANTIC_V3, SEMANTIC_V4, forecast_protocol.VERSION}, "Invalid semantic evaluator identity.")
        if result.get("semantic_reference_review") is not None:
            review = result["semantic_reference_review"]
            _require(type(review) is dict and set(review) == {"approved", "reviewer", "scope"}
                     and review["approved"] is True and all(type(review[k]) is str and review[k].strip() for k in ("reviewer", "scope")),
                     "Reference suitability requires an explicit review declaration.")
        if result.get("table_update_policy") is not None: result["table_update_policy"] = freeze_update_policy(result["table_update_policy"])
        if bind_default and result.get('cohort_disposition_id') is None:
            _require(study is not None,'A saved study is required to choose its approved cohort.')
            if self.cohorts is None:
                from .study_cohort import StudyCohortStore
                self.cohorts=StudyCohortStore(self.root.parent/'study_cohorts',
                    getattr(self.studies,'packages_root',self.root.parent/'real_research'),self.root.parent/'real_data')
            approved=self.cohorts.list(study['package_id'])
            _require(len(approved)<=1,'Multiple approved cohort dispositions exist; choose one explicitly.')
            if approved:result['cohort_disposition_id']=approved[0]['sha256']
            else:result.pop('cohort_disposition_id',None)
        if result.get('cohort_disposition_id') is not None:
            _require(study is not None,'A cohort disposition requires its saved study.')
            if self.cohorts is None:
                from .study_cohort import StudyCohortStore
                self.cohorts=StudyCohortStore(self.root.parent/'study_cohorts',self.studies.packages_root,self.root.parent/'real_data')
            selection=self.cohorts.selection(result['cohort_disposition_id'],study,result.get('analysis_group','primary'))
            _require('cohort_selection' not in result or result['cohort_selection']==selection,
                     'Supplied cohort selection differs from the saved disposition.')
            result.update(analysis_group=selection['analysis_group'],cohort_selection=selection)
        else:
            _require('analysis_group' not in result and 'cohort_selection' not in result,'An analysis group needs a saved disposition.')
        digest(result)
        return result

    def save(self, study_id, settings):
        study = self.studies.get(study_id)
        resolved = self._resolve(settings,study,bind_default=True)
        path = self._path(study_id)
        if path.exists():
            try:
                previous = self.get(study_id)
                if previous["settings_sha256"] == digest(resolved): return previous
            except ValueError:
                pass
        stored=deepcopy(settings)
        if resolved.get('cohort_disposition_id') is not None:
            stored.update({key:deepcopy(resolved[key]) for key in ('cohort_disposition_id','analysis_group','cohort_selection')})
        value = {"schema_version": 1, "study_id": study_id, "study_config_sha256": study["config_sha256"],
                 "stored_settings": stored, "settings_sha256": digest(resolved),
                 "saved_at": datetime.now(timezone.utc).isoformat(), "execution_started": False}
        value["record_sha256"] = digest(value)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(dir=path.parent, prefix=".settings-")
        try:
            with os.fdopen(fd, "w") as stream:
                os.fchmod(stream.fileno(), 0o600)
                json.dump(value, stream, sort_keys=True, allow_nan=False)
                stream.flush(); os.fsync(stream.fileno())
            os.replace(name, path)
        finally:
            Path(name).unlink(missing_ok=True)
        return {**value, "settings": resolved}

    def get(self, study_id):
        study = self.studies.get(study_id)
        value = json.loads(self._path(study_id).read_text(), parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
        # Preserve manually saved legacy settings without claiming old review metadata.
        if "stored_settings" not in value:
            resolved = self._resolve(value,study)
            return {"study_id": study_id, "stored_settings": value, "settings": resolved,
                    "settings_sha256": digest(resolved), "legacy_unversioned": True, "execution_started": False}
        _require(value.get("record_sha256") == digest({k: v for k, v in value.items() if k != "record_sha256"})
                 and value["study_config_sha256"] == study["config_sha256"] and value["study_id"] == study_id,
                 "Saved settings changed or belong to another study version.")
        resolved = self._resolve(value["stored_settings"],study)
        _require(digest(resolved) == value["settings_sha256"], "A referenced model or table changed.")
        return {**value, "settings": resolved}
