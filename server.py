"""Local-only V3 workbench. Run with python3 server.py."""
from __future__ import annotations

import argparse
import json
import os
import threading
import uuid
from decimal import Decimal, localcontext
from contextlib import contextmanager
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
RUNS = ROOT / "runtime" / "runs"
RUN_LOCK = threading.Lock()
MAX_BODY = 2_000_000
MAX_SOURCE_CONFIGURATION_BODY = 64 * 1024 * 1024
CASE_STORE = None
CASE_INIT_LOCK = threading.Lock()
RESEARCH_STORE = None
BATCH_STORE = None
STUDY_JOBS = None
STUDY_EXECUTION_JOBS = None
TYPED_PILOT_SERVICE = None



def typed_pilot_service():
    global TYPED_PILOT_SERVICE
    with CASE_INIT_LOCK:
        if TYPED_PILOT_SERVICE is None:
            from v3.typed_pilot import TypedPilotService
            TYPED_PILOT_SERVICE = TypedPilotService(ROOT, RUN_LOCK, save_run, source_guard=parameter_source_guard)
    return TYPED_PILOT_SERVICE


def real_pilot_store():
    from v3.real_pilot import RealPilotStore
    return RealPilotStore()


def pilot_learning_context():
    from v3.pilot_context import PilotLearningContext
    return PilotLearningContext()


def pilot_rollout_store():
    from v3.pilot_rollout import RolloutPilotStore
    return RolloutPilotStore(pilot_store=real_pilot_store())


def real_research_store(identifier):
    from v3.real_research import RealResearchStore
    if not canonical_id(identifier):
        raise ValueError("Invalid real-data package identifier.")
    return RealResearchStore(ROOT / "runtime" / "real_research" / identifier)


def study_store():
    from v3.studies import StudyStore
    return StudyStore(ROOT / "runtime" / "studies", ROOT / "runtime" / "real_research")


def cohort_disposition_store():
    from v3.study_cohort import StudyCohortStore
    return StudyCohortStore(ROOT / "runtime/study_cohorts", ROOT / "runtime/real_research",
                            ROOT / "runtime/real_data")


def study_service():
    from v3.study_service import StudyService
    return StudyService(ROOT / "runtime/study_execution", studies=study_store(), learning=study_learning_store(),
                        prognosis_reviews=prognosis_review_store(), learning_reuse=learning_reuse_store())


def study_execution_jobs():
    global STUDY_EXECUTION_JOBS
    with CASE_INIT_LOCK:
        if STUDY_EXECUTION_JOBS is None:
            from v3.study_execution_jobs import StudyExecutionJobs
            STUDY_EXECUTION_JOBS = StudyExecutionJobs(study_service, RUN_LOCK, ROOT / "runtime/execution_budget.json", study_readiness, parameter_source_guard=parameter_source_guard)
    return STUDY_EXECUTION_JOBS


def model_service():
    from v3.model_service import ModelService
    return ModelService(ROOT / "runtime/model_workbench")


def execution_settings_store():
    from v3.execution_settings import ExecutionSettingsStore
    return ExecutionSettingsStore(ROOT / "runtime/study_execution_settings", study_store(), model_service())


def study_admin():
    from v3.study_admin import StudyAdmin
    return StudyAdmin(ROOT / "runtime", study_store(), study_learning_store(), model_service())


def parameter_source_guard(prepared):
    """Authenticate and rescreen parameter sources before any paid request.

    Caller-supplied 'allowed' metadata alone is never sufficient. Sources must
    match the frozen inventory and a previously verified cached text exactly.
    This check performs no network retrieval and exposes no blocked passage.
    """
    from v3.source_gateway import FrozenSourceGateway
    from v3.model_contracts import digest
    from v3.study_admin import load_source_configuration
    directory = ROOT / "runtime/research_access"
    try:
        configuration = load_source_configuration(ROOT / "runtime")
    except (OSError, ValueError):
        raise ValueError("Configure the reviewed source policy and screening index before paid parameter elicitation.") from None
    policy, index = configuration["policy"], configuration["screening"]
    gateway = FrozenSourceGateway(policy, index, root=directory / "receipts", allow_network=False,
                                  corpus_root=ROOT / "runtime/source_screening/full_corpus")
    context = prepared["source_context"]
    if context["policy_sha256"] != gateway.policy_sha256:
        raise ValueError("Prepared parameter sources do not match the active frozen source policy.")
    condition = context["condition"]
    decision = gateway._screen([json.dumps(prepared["questions"], sort_keys=True, ensure_ascii=False)], condition)
    if decision is not None:
        raise ValueError("The parameter request was withheld by server-side source screening.")
    inventory = {item["source_id"]: item for item in gateway.safe_sources(condition)}
    receipts = []
    for source in context["sources"]:
        if source["kind"] == "assigned_learning":
            expected_event = configuration["assigned_event_bindings"].get(source["source_id"])
            if expected_event is None or source["event_id"] != expected_event:
                raise ValueError("Assigned-history source event is not authenticated by the reviewed server mapping.")
        elif source["event_id"] is not None:
            raise ValueError("An event-bearing parameter source requires a reviewed assigned-history mapping.")
        entry = inventory.get(source["source_id"])
        expected_kind = "background" if source["kind"] == "shared_background" else "assigned_history"
        if entry is None or entry["kind"] != expected_kind:
            raise ValueError("A parameter source is outside the permitted source inventory.")
        result = gateway.retrieve(entry["url"], condition)
        if result["decision"] != "allowed" or result["content"]["text"] != source["text"]:
            raise ValueError("A parameter source does not match verified cached text. Retrieve and review its source first.")
        receipts.append(result["receipt"])
    purpose = prepared.get("purpose", "parameter_elicitation")
    if purpose not in ("parameter_elicitation", "prediction_parameter_source_validation"):
        raise ValueError("Unknown parameter source validation purpose.")
    receipt = {"policy_sha256": gateway.policy_sha256, "screening_sha256": gateway.index_sha256,
               "configuration_sha256": configuration.get("record_sha256"),
               "prepared_request_sha256": prepared["sha256"], "source_receipts": receipts,
               "request_sha256": digest(prepared["questions"]), "status": "allowed", "purpose": purpose}
    model_service()._write("source_checks", prepared["sha256"], receipt)
    return receipt


def runtime_identities():
    """Read configured version identities without contacting any provider."""
    from v3.providers import model_configuration
    from v3.model_contracts import digest
    models = model_configuration()["models"]
    result = {"shared_model_sha256": digest(models),
              "models": {key: {k: value.get(k) for k in ("provider", "model_id")} for key, value in models.items()},
              "source_policy_sha256": None, "screening_sha256": None, "screening_coverage": None,
              "fingerprint_coverage": None,
              "source_status": "missing", "source_reason": "No configured source policy and screening index are available."}
    directory = ROOT / "runtime/research_access"
    try:
            from v3.source_gateway import FrozenSourceGateway
            from v3.study_admin import load_source_configuration
            configuration = load_source_configuration(ROOT / "runtime")
            policy, index = configuration["policy"], configuration["screening"]
            gateway = FrozenSourceGateway(policy, index, root=directory / "receipts", allow_network=False,
                                          corpus_root=ROOT / "runtime/source_screening/full_corpus")
            result.update(source_policy_sha256=gateway.policy_sha256, screening_sha256=gateway.index_sha256,
                          screening_coverage=gateway.index["coverage_status"], source_status="configured",
                          fingerprint_coverage=gateway.summary()["fingerprint_coverage"],
                          source_reason="Configured identities only; this does not approve source coverage or start retrieval.")
    except FileNotFoundError:
        pass
    except (ValueError, OSError):
        result.update(source_status="invalid", source_reason="Configured source metadata failed validation.")
    return result


def paired_evaluation_store():
    return study_service().runner.pairs


def study_readiness(study_id):
    from v3.study_readiness import readiness
    return readiness(study_store().get(study_id), ROOT / "runtime/study_readiness")


def learning_reuse_store():
    from v3.learning_reuse import LearningReuseStore
    return LearningReuseStore(ROOT / 'runtime/learning_reuse')


def learning_reuse_view(study_id, lineage_id=None):
    study = study_store().get(study_id)
    store, learning = learning_reuse_store(), study_learning_store()
    if lineage_id is not None:
        return {'study_id': study_id, 'binding': store.get(lineage_id, study, learning), 'provider_calls': 0}
    return {'study_id': study_id, 'candidates': store.candidates(study, learning),
            'records': store.list_records(study_id), 'provider_calls': 0}


def forecast_selection_store():
    from v3.forecast_selection import ForecastSelectionStore
    return ForecastSelectionStore(ROOT / 'runtime/forecast_selection')


def prognosis_review_store():
    from v3.prognosis_review import PrognosisReviewStore
    return PrognosisReviewStore(ROOT / 'runtime/prognosis_reviews',
                                selection_store=forecast_selection_store())


def prognosis_review_context(study_id):
    study = study_store().get(study_id)
    if study.get('task_type') != 'prognosis':
        raise ValueError('Forecast reviews require a prognosis study.')
    source = real_research_store(study['package_id'])
    if source.manifest['manifest_sha256'] != study['dataset']['manifest_sha256']:
        raise ValueError('The study source package changed.')
    return prognosis_review_store(), study, source


def prognosis_review_view(study_id, review_id=None):
    store, study, source = prognosis_review_context(study_id)
    if review_id is not None:
        from v3.prognosis_review import review_source
        meta = next((r for r in store.list_records(study_id) if r['review_sha256'] == review_id), None)
        if meta is None: raise ValueError('Unknown forecast review.')
        record = store.get(review_id, study, review_source(source, meta['task_id']))
        return {'study_id': study_id, 'record': record, 'provider_calls': 0,
                'outcome_text_returned': False}
    return {'study_id': study_id, 'records': store.list_records(study_id),
            'tasks': [{'task_id': t['task_id'], 'event_date': t.get('event_date')}
                      for t in source.list_tasks()],
            'provider_calls': 0, 'outcome_text_returned': False,
            'scope': 'Event-bounded forecasts. Diagnosis reviews do not approve forecast inputs.'}


def prognosis_review_candidate_view(study_id, task_id, packet_id, material_id=None):
    """Prepare an unapproved review candidate from a saved early-only commitment."""
    from v3.prognosis_review import review_source
    _, study, source_store = prognosis_review_context(study_id)
    source = review_source(source_store, task_id, material_id)
    candidate = forecast_selection_store().review_candidate(packet_id, study=study, source=source)
    return {'study_id': study_id, 'task_id': task_id, 'candidate': candidate,
            'provider_calls': 0, 'outcome_text_returned': False,
            'scope': 'Saved question and cutoff only; explicit forecast review is still required.'}


def study_evidence_context(study_id, task_id=None, model_contract_id=None, prognosis_review_id=None):
    """Resolve server-owned sources; never accept a client observation as truth."""
    from v3.study_evidence import StudyEvidenceStore
    study = study_store().get(study_id)
    source = real_research_store(study['package_id'])
    if source.manifest['manifest_sha256'] != study['dataset']['manifest_sha256']:
        raise ValueError('The study source package changed.')
    store = StudyEvidenceStore(ROOT / 'runtime/study_evidence')
    if task_id is None and model_contract_id is None:
        return store, study, source, None, None
    if not isinstance(task_id, str) or not isinstance(model_contract_id, str):
        raise ValueError('Choose a reviewed task and a saved model together.')
    if study.get('task_type') == 'prognosis':
        from v3.prognosis_review import review_source
        if not isinstance(prognosis_review_id, str):
            raise ValueError('Select the exact reviewed forecast input.')
        review = prognosis_review_store().get(prognosis_review_id, study, review_source(source, task_id))
    else:
        if prognosis_review_id is not None: raise ValueError('Forecast review cannot replace diagnosis observations.')
        review = source.latest_review(task_id)
    if review.get('approved') is not True:
        raise ValueError('This task has no approved observation review.')
    model = model_service().get_contract(model_contract_id)
    return store, study, source, review, model


def study_input_disposition_store():
    from v3.study_dispositions import StudyInputDispositionStore
    return StudyInputDispositionStore(ROOT / 'runtime/study_input_dispositions',
                                      study_store(), real_research_store)


def study_input_disposition_view(study_id):
    study = study_store().get(study_id)
    source = real_research_store(study['package_id'])
    if source.manifest['manifest_sha256'] != study['dataset']['manifest_sha256']:
        raise ValueError('The study source package changed.')
    tasks = [{key: task.get(key) for key in ('task_id', 'event_date', 'review_status')}
             for task in source.list_tasks()]
    if study.get('task_type') == 'prognosis':
        # Diagnosis approval does not establish an earlier forecast input.
        tasks = [{**task, 'diagnosis_review_status': task['review_status'],
                  'review_status': 'unreviewed_forecast'} for task in tasks]
    return {'study_id': study_id, 'tasks': tasks,
            'records': study_input_disposition_store().list(study_id), 'provider_calls': 0}


def study_evidence_view(study_id, task_id=None, model_contract_id=None, prognosis_review_id=None):
    store, study, source, review, model = study_evidence_context(study_id, task_id, model_contract_id, prognosis_review_id)
    tasks = []
    forecast_reviews = []
    if study.get('task_type') == 'prognosis':
        from v3.prognosis_review import review_source
        for meta in prognosis_review_store().list_records(study_id):
            try:
                current = prognosis_review_store().get(meta['review_sha256'], study, review_source(source, meta['task_id']))
                forecast_reviews.append({'task_id': current['task_id'], 'review_sha256': current['review_sha256']})
                if not any(t['task_id'] == current['task_id'] for t in tasks):
                    tasks.append({'task_id': current['task_id']})
            except (ValueError, OSError):
                continue
    else:
        for task in source.list_tasks():
            if task.get('review_status') == 'approved':
                current = source.latest_review(task['task_id'])
                if current.get('approved') is True:
                    tasks.append({'task_id':task['task_id'],'event_date':task.get('event_date'),
                                  'review_sha256':current['review_sha256']})
    records = store.list_records(study_id, task_id=task_id, model_contract_sha256=model_contract_id)
    for record in records:
        try:
            if study.get('task_type') == 'prognosis':
                from v3.prognosis_review import review_source
                current = prognosis_review_store().get(record['task_review_sha256'], study, review_source(source, record['task_id']))
            else:
                current = source.latest_review(record['task_id'])
            contract = model_service().get_contract(record['model_contract_sha256'])
            store.get(record['sha256'], study, current, contract)
            record['status'] = 'current'
        except (ValueError, OSError):
            record['status'] = 'stale'
    result = {'study_id':study_id,'tasks':tasks,'records':records,'provider_calls':0,
              'summary':{'ready':sum(r['status']=='current' for r in records),
                         'stale':sum(r['status']=='stale' for r in records),'approved_tasks':len(tasks)}}
    if study.get('task_type') == 'prognosis':
        result['forecast_reviews'] = forecast_reviews
    if review is not None:
        result['requirements'] = store.requirements(study, review, model)
    return result


def study_learning_store():
    from v3.study_learning import StudyLearningStore
    return StudyLearningStore(study_store=study_store(), root=ROOT / "runtime/study_learning")


def study_learning_jobs():
    global STUDY_JOBS
    with CASE_INIT_LOCK:
        if STUDY_JOBS is None:
            from v3.study_jobs import StudyLearningJobs
            from v3.providers import LiveProviders
            STUDY_JOBS = StudyLearningJobs(study_learning_store, lambda: LiveProviders(require_budget=True), RUN_LOCK)
    return STUDY_JOBS


def study_learning_path(path):
    parts = path.removeprefix("/api/studies/").split("/")
    if len(parts) not in (3, 4, 5) or parts[1] != "learning" or not canonical_id(parts[0]):
        raise ValueError("Invalid study learning resource.")
    if parts[2] != "plans" and not canonical_id(parts[2]):
        raise ValueError("Invalid learning plan.")
    if len(parts) >= 4 and parts[3] not in ("start", "stop", "versions"):
        raise ValueError("Invalid learning action.")
    if len(parts) == 5 and (parts[3] != "versions" or not __import__("re").fullmatch(r"[a-f0-9]{64}", parts[4])):
        raise ValueError("Invalid learning version.")
    return parts


@contextmanager
def execution_progress(identifier):
    from v3 import progress
    if identifier is None:
        yield
        return
    progress.begin(identifier)
    with progress.track(identifier):
        try:
            yield
        except Exception as error:
            partial = getattr(error, "partial", None)
            cancelled = isinstance(error, progress.RunCancelled) or (isinstance(partial, dict) and partial.get("status") == "cancelled")
            progress.finish(identifier, success=False, cancelled=cancelled)
            raise
        else:
            progress.finish(identifier, success=True)


def research_store():
    global RESEARCH_STORE
    with CASE_INIT_LOCK:
        if RESEARCH_STORE is None:
            from v3.research import ResearchStore
            RESEARCH_STORE = ResearchStore()
    return RESEARCH_STORE


def case_store():
    global CASE_STORE
    with CASE_INIT_LOCK:
        if CASE_STORE is None:
            from v3.cases import CaseStore
            CASE_STORE = CaseStore()
    return CASE_STORE


def batch_store():
    global BATCH_STORE
    with CASE_INIT_LOCK:
        if BATCH_STORE is None:
            from v3.batches import BatchStore
            BATCH_STORE = BatchStore(ROOT / "runtime/batches", saver=save_run, capacity_lock=RUN_LOCK)
    return BATCH_STORE


def canonical_id(value):
    try:
        parsed = uuid.UUID(value)
        return str(parsed) == value or parsed.hex == value
    except (ValueError, TypeError, AttributeError):
        return False


def run_cost(result):
    """Derived from saved usage; this never makes a provider request."""
    from v3.costs import safe_cost_summary
    return safe_cost_summary(result)


def case_cost(case):
    records = [(stage["stage_id"], stage["run"]) for stage in case.get("stages", [])]
    records += [(attempt["attempt_id"], attempt.get("partial") or {"mode": case.get("mode"), "events": []})
                for attempt in case.get("failed_attempts", [])]
    if not records:
        return run_cost({"provider_calls": 0, "events": []})
    summaries = [(identifier, run_cost(run)) for identifier, run in records]
    complete = all(summary["status"] == "complete" for _, summary in summaries)
    with localcontext() as arithmetic:
        arithmetic.prec = 60
        total = sum((Decimal(summary["known_subtotal_usd"]) for _, summary in summaries), Decimal(0))
    items = [{**item, "case_run_id": identifier} for identifier, summary in summaries for item in summary.get("items", [])]
    return {"status": "complete" if complete else "partial" if items else "unavailable",
            "estimated_cost_usd": format(total, "f") if complete else None,
            "known_subtotal_usd": format(total, "f"), "currency": "USD", "items": items,
            "missing_reasons": [reason for _, summary in summaries for reason in summary.get("missing_reasons", [])],
            "basis": "Sum of saved case stages and failed attempts at the current dated token rates; not a provider invoice.",
            "zero_reason": "No new provider calls in these recorded stages." if complete and not items else None}


def save_run(result):
    RUNS.mkdir(parents=True, exist_ok=True, mode=0o700)
    run_id = str(uuid.uuid4())
    result["run_id"] = run_id
    result["saved_at"] = datetime.now(timezone.utc).isoformat()
    result["cost_summary"] = run_cost(result)
    target = RUNS / f"{run_id}.json"
    with target.open("x") as file:
        os.chmod(target, 0o600)
        json.dump(result, file, ensure_ascii=False, indent=2, allow_nan=False)
    return result


def run_history():
    """Return saved-run metadata only; never execute a pipeline while browsing."""
    summaries = []
    skipped = 0
    for file in RUNS.glob("*.json"):
        if not canonical_id(file.stem) or file.is_symlink():
            continue
        try:
            result = json.loads(file.read_text())
            if not isinstance(result, dict):
                raise ValueError("Invalid saved record.")
            saved_at = result.get("saved_at")
            try:
                stamp = datetime.fromisoformat(saved_at)
                if stamp.tzinfo is None:
                    raise ValueError("Timestamp has no timezone.")
                source = "saved_at"
            except (TypeError, ValueError):
                stamp = datetime.fromtimestamp(file.stat().st_mtime, timezone.utc)
                source = "file_modified_time"
            status = result.get("status") if isinstance(result.get("status"), str) else "unknown"
            narrative = result.get("narrative") if isinstance(result.get("narrative"), str) else ""
            summaries.append({
                "run_id": file.stem,
                "created_at": stamp.astimezone(timezone.utc).isoformat(),
                "created_at_source": source,
                "mode": result.get("mode") if result.get("mode") in ("demo", "live") else "unknown",
                "condition": result.get("condition") if result.get("condition") in ("without_history", "with_history") else "unknown",
                "status": status,
                "narrative_preview": " ".join(narrative.split())[:180],
                "partial": status != "completed",
                "execution_mode": result.get("execution_mode") if isinstance(result.get("execution_mode"), str) else None,
                "cost_summary": run_cost(result),
                "batch": result.get("batch"),
                "label": result.get("label"),
                "pilot_check_status": (result["pilot_checks"].get("status")
                    if isinstance(result.get("pilot_checks"), dict)
                    and result["pilot_checks"].get("status") in ("passed", "failed", "inconclusive") else None),
            })
        except (OSError, ValueError):
            skipped += 1
    summaries.sort(key=lambda item: (item["created_at"], item["run_id"]), reverse=True)
    return {"runs": summaries, "skipped_count": skipped}


def history_inventory():
    result = run_history()
    store = case_store()
    cases = []
    for directory in store.root.iterdir():
        if not directory.is_dir() or directory.is_symlink() or len(directory.name) != 32 or not canonical_id(directory.name):
            continue
        try:
            case = store.get_case(directory.name)
            stages = case["stages"]
            cases.append({key: case[key] for key in
                          ("case_id", "label", "mode", "condition", "created_at", "current_stage_id")})
            cases[-1].update({"stage_count": len(stages),
                              "failed_attempt_count": len(case["failed_attempts"]),
                              "updated_at": stages[-1]["created_at"] if stages else case["created_at"],
                              "created_at_source": "case_created_at", "cost_summary": case_cost(case)})
        except (OSError, ValueError, KeyError):
            result["skipped_count"] += 1
    result["cases"] = sorted(cases, key=lambda item: item["updated_at"], reverse=True)
    return result


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        # Narratives and provider responses do not belong in access logs.
        pass

    def respond(self, status, value, content_type="application/json; charset=utf-8"):
        body = json.dumps(value, ensure_ascii=False, allow_nan=False).encode() if content_type.startswith("application/json") else value
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        report_page = content_type.startswith("text/html") and "/reports/" in urlsplit(self.path).path
        policy = ("default-src 'none'; style-src 'self' 'unsafe-inline'; font-src 'self' data:; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'" if report_page else
                  "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.send_header("Content-Security-Policy", policy)
        self.end_headers()
        self.wfile.write(body)

    def local_request(self):
        authority = self.headers.get("Host", "")
        allowed = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
        if authority not in allowed:
            self.respond(403, {"error": "Only this local workbench may access the server."})
            return False
        origin = self.headers.get("Origin")
        if origin and origin != f"http://{authority}":
            self.respond(403, {"error": "Cross-origin requests are disabled."})
            return False
        return True

    def do_GET(self):
        if not self.local_request():
            return
        path = urlsplit(self.path).path
        if path in ("/api/config", "/api/demo"):
            from v3 import engine
        if path == "/api/config":
            self.respond(200, engine.config())
        elif path == "/api/usage-tracker":
            try:
                from v3.usage_tracker import usage_report, load_usage_runs
                records = load_usage_runs(ROOT / "runtime")
                value = usage_report(ROOT / "runtime/execution_budget.json", runs=records['runs'])
                value['attribution_scan'] = records['scan']
                self.respond(200, value)
            except Exception:
                self.respond(503, {'error': 'Saved usage records are unavailable; no provider call was made.'})
        elif path == "/api/session-usage":
            try:
                from v3.session_usage import session_usage
                self.respond(200, session_usage(ROOT / "runtime"))
            except Exception:
                self.respond(503, {'error': 'Conversation usage is unavailable.'})
        elif path == "/api/settings/search":
            try:
                from v3.search_settings import public_status
                self.respond(200, public_status())
            except Exception:
                self.respond(503, {"error": "Search connection status is unavailable."})
        elif path == "/api/settings":
            try:
                from v3.settings import public_settings
                self.respond(200, public_settings())
            except Exception:
                self.respond(503, {"error": "Connection settings could not be loaded."})
        elif path == "/api/typed-pilots" or path.startswith("/api/typed-pilots/"):
            try:
                if path == "/api/typed-pilots":
                    result = typed_pilot_service().catalog()
                else:
                    parts = path.removeprefix("/api/typed-pilots/").split("/")
                    if len(parts) == 1:
                        result = typed_pilot_service().get(parts[0])
                    elif len(parts) == 3 and parts[1] == "attempts":
                        result = typed_pilot_service().status(parts[0], parts[2])
                    elif len(parts) == 3 and parts[1] == "recoveries":
                        result = typed_pilot_service().get_recovery(parts[0], parts[2])
                    else:
                        raise ValueError("Unknown typed pilot resource.")
                self.respond(200, result)
            except (ValueError, KeyError, TypeError):
                self.respond(404, {"error": "Typed pilot resource is unavailable."})
            except OSError:
                self.respond(503, {"error": "Typed pilot storage is unavailable."})
        elif path == "/api/batches":
            self.respond(200, {"batches": batch_store().list()})
        elif path.startswith("/api/batches/"):
            try:
                self.respond(200, batch_store().get(path.removeprefix("/api/batches/")))
            except ValueError:
                self.respond(404, {"error": "Batch not found."})
        elif path == "/api/settings/models":
            try:
                from v3.settings import public_model_options
                self.respond(200, public_model_options())
            except Exception:
                self.respond(503, {"error": "Model choices could not be loaded."})
        elif path == "/api/settings/pricing":
            try:
                from v3.costs import load_pricing
                self.respond(200, load_pricing())
            except ValueError:
                self.respond(400, {"error": "The local price catalog is unavailable or invalid."})
        elif path.startswith("/api/progress/"):
            from v3 import progress
            identifier = path.removeprefix("/api/progress/")
            if not canonical_id(identifier):
                self.respond(404, {"error": "Run progress is unavailable."})
                return
            record = progress.get(identifier)
            self.respond(200 if record is not None else 404, record or {"error": "Run progress is not available yet."})
        elif path == "/api/demo":
            self.respond(200, engine.demo())
        elif path == "/api/case-demo":
            from v3.cases import demo_case
            self.respond(200, demo_case())
        elif path == "/api/research/model":
            from v3.research_model import default_model
            self.respond(200, default_model())
        elif path == "/api/research/experiments":
            self.respond(200, {"experiments": research_store().list_experiments()})
        elif path == "/api/cohort-dispositions":
            try:
                from urllib.parse import parse_qs
                query = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
                if (set(query) != {"package_id"} or len(query["package_id"]) != 1
                        or not canonical_id(query["package_id"][0])):
                    raise ValueError("Choose one real-data package.")
                self.respond(200, {"dispositions": cohort_disposition_store().list(query["package_id"][0])})
            except (ValueError, OSError):
                self.respond(404, {"error": "Saved cohort dispositions are unavailable for this package."})
        elif path.startswith("/api/cohort-dispositions/"):
            try:
                self.respond(200, cohort_disposition_store().get(path.removeprefix("/api/cohort-dispositions/")))
            except (ValueError, OSError):
                self.respond(404, {"error": "The saved cohort disposition is unavailable."})
        elif path == "/api/studies/datasets":
            try:
                self.respond(200, {"datasets": study_store().datasets()})
            except (ValueError, OSError):
                self.respond(503, {"error": "The study dataset catalog is unavailable."})
        elif path == "/api/studies":
            try:
                self.respond(200, {"studies": study_store().list_studies()})
            except (ValueError, OSError):
                self.respond(503, {"error": "Saved study configurations are unavailable."})
        elif path == "/api/models/contracts":
            from v3.model_contracts import development_model_contracts, model_readiness
            records = development_model_contracts()
            self.respond(200, {"contracts": records,
                               "readiness": [model_readiness(c) for c in records]})
        elif path == "/api/execution-budget":
            from v3.execution_budget import ExecutionBudget, BudgetError
            try:
                self.respond(200, ExecutionBudget(ROOT / "runtime/execution_budget.json").status())
            except BudgetError:
                self.respond(200, {"configured": False, "reason": "Set an explicit budget before paid execution."})
        elif path == "/api/runtime/identities":
            try:
                self.respond(200, runtime_identities())
            except (ValueError, OSError):
                self.respond(503, {"error": "Configured runtime identities are unavailable."})
        elif path == "/api/research-access/configuration":
            try: self.respond(200, study_admin().source_status())
            except (ValueError, OSError): self.respond(404, {"error": "No reviewed source configuration is active."})
        elif path.startswith("/api/research-access/sources/"):
            try: self.respond(200, study_admin().sources(path.removeprefix("/api/research-access/sources/")))
            except (ValueError, OSError): self.respond(404, {"error": "Permitted source metadata is unavailable."})
        elif path.startswith("/api/learning-codings/"):
            try:
                from v3.study_admin import load_coding_receipt
                self.respond(200, load_coding_receipt(ROOT / "runtime", path.removeprefix("/api/learning-codings/")))
            except (ValueError, OSError): self.respond(404, {"error": "The reviewed coding receipt is unavailable."})
        elif path.startswith("/api/studies/") and path.endswith("/readiness-record"):
            try:
                study_id = path.removeprefix("/api/studies/").removesuffix("/readiness-record")
                self.respond(200, study_admin().readiness_record(study_id))
            except (ValueError, OSError): self.respond(404, {"error": "The saved readiness review is unavailable."})
        elif path.startswith('/api/studies/') and path.endswith('/learning-lineages'):
            try:
                from urllib.parse import parse_qs
                query = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
                if query and (set(query) != {'lineage_id'} or len(query['lineage_id']) != 1):
                    raise ValueError('Choose one saved learning lineage.')
                study_id = path.removeprefix('/api/studies/').removesuffix('/learning-lineages')
                if not canonical_id(study_id): raise ValueError('Invalid study identity.')
                self.respond(200, learning_reuse_view(study_id, query['lineage_id'][0] if query else None))
            except (ValueError, OSError):
                self.respond(409, {'error': 'Compatible learning is unavailable or currently active. Refresh after the current report finishes.'})
        elif path.startswith('/api/studies/') and path.endswith('/prognosis-candidate'):
            try:
                from urllib.parse import parse_qs
                query = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
                if (not {'task_id', 'packet_id'} <= set(query)
                        or not set(query) <= {'task_id', 'packet_id', 'material_id'}
                        or any(len(v) != 1 or not v[0] for v in query.values())):
                    raise ValueError('Choose one task and saved early-question packet.')
                study_id = path.removeprefix('/api/studies/').removesuffix('/prognosis-candidate')
                if not canonical_id(study_id): raise ValueError('Invalid study identity.')
                self.respond(200, prognosis_review_candidate_view(study_id, query['task_id'][0],
                    query['packet_id'][0], query['material_id'][0] if 'material_id' in query else None))
            except (ValueError, OSError):
                self.respond(404, {'error': 'The saved early-question commitment or its source is unavailable.'})
        elif path.startswith('/api/studies/') and path.endswith('/prognosis-reviews'):
            try:
                from urllib.parse import parse_qs
                query = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
                if query and (set(query) != {'review_id'} or len(query['review_id']) != 1):
                    raise ValueError('Choose one saved forecast review.')
                study_id = path.removeprefix('/api/studies/').removesuffix('/prognosis-reviews')
                if not canonical_id(study_id): raise ValueError('Invalid study identity.')
                self.respond(200, prognosis_review_view(study_id, query['review_id'][0] if query else None))
            except (ValueError, OSError):
                self.respond(404, {'error': 'The reviewed forecast or its source is unavailable.'})
        elif path.startswith("/api/studies/") and path.endswith("/evidence-reviews"):
            try:
                from urllib.parse import parse_qs
                query = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
                if query and (not {'task_id','model_contract_id'} <= set(query) or not set(query) <= {'task_id','model_contract_id','prognosis_review_id'} or any(len(v)!=1 for v in query.values())):
                    raise ValueError('Choose one reviewed task and model together.')
                study_id = path.removeprefix('/api/studies/').removesuffix('/evidence-reviews')
                if not canonical_id(study_id):raise ValueError('Invalid study identity.')
                self.respond(200, study_evidence_view(study_id,
                    query['task_id'][0] if query else None, query['model_contract_id'][0] if query else None,
                    query['prognosis_review_id'][0] if 'prognosis_review_id' in query else None))
            except (ValueError, OSError):
                self.respond(404, {'error':'The reviewed evidence or its current source binding is unavailable.'})
        elif path.startswith('/api/studies/') and path.endswith('/input-dispositions'):
            try:
                study_id = path.removeprefix('/api/studies/').removesuffix('/input-dispositions')
                if not canonical_id(study_id) or urlsplit(self.path).query:
                    raise ValueError('Invalid input-disposition request.')
                self.respond(200, study_input_disposition_view(study_id))
            except (ValueError, OSError):
                self.respond(404, {'error':'Input dispositions or their current source bindings are unavailable.'})
        elif path == "/api/models/catalog":
            try:
                self.respond(200, {"models": model_service().catalog()})
            except (ValueError, OSError):
                self.respond(503, {"error": "The model catalog is unavailable."})
        elif path.startswith("/api/models/"):
            try:
                parts = path.removeprefix("/api/models/").split("/")
                if len(parts) == 3 and parts[0] == "preparations" and parts[2] == "status":
                    self.respond(200, model_service().status(parts[1]))
                    return
                if len(parts) != 2 or parts[0] not in ("contracts", "preparations", "snapshots", "admissions"):
                    raise ValueError("Unknown model resource.")
                method = {"contracts": "get_contract", "preparations": "get_preparation", "snapshots": "get_snapshot", "admissions": "get_admission"}[parts[0]]
                self.respond(200, getattr(model_service(), method)(parts[1]))
            except (ValueError, OSError):
                self.respond(404, {"error": "The saved model resource is unavailable."})
        elif path.startswith("/api/studies/") and path.endswith("/execution-settings"):
            try:
                study_id = path.removeprefix("/api/studies/").removesuffix("/execution-settings")
                settings = execution_settings_store()
                if not settings._path(study_id).exists():
                    self.respond(404, {"error": "No execution settings have been saved for this study.", "settings_status": "absent"})
                else:
                    self.respond(200, settings.get(study_id))
            except (ValueError, OSError):
                self.respond(409, {"error": "Saved execution settings could not be verified. Restore or explicitly save configuration before preparing.", "settings_status": "invalid"})
        elif path.startswith("/api/studies/") and "/reports/" in path:
            try:
                parts = path.removeprefix("/api/studies/").split("/")
                if len(parts) != 3 or parts[1] != "reports" or parts[2] not in {"p1","p2","p3","p4","combined","evidence"}:
                    raise ValueError("Unknown study report.")
                study = study_store().get(parts[0])
                store = paired_evaluation_store()
                from v3.study_reports import render_study_report, study_evidence_bundle, gather_study_report_inputs
                inputs = gather_study_report_inputs(study, study_learning_store(), study_service(), legacy_paired_store=store)
                readiness = study_readiness(parts[0])
                if parts[2] == "evidence":
                    self.respond(200, study_evidence_bundle(study, inputs["learning_plans"], inputs["pairs"], readiness, executions=inputs["executions"]))
                else:
                    self.respond(200, render_study_report(study, inputs["learning_plans"], inputs["pairs"], readiness,
                                                        part=parts[2], executions=inputs["executions"]).encode("utf-8"), "text/html; charset=utf-8")
            except (ValueError,OSError):
                self.respond(404,{"error":"The saved study report is unavailable."})
        elif path.startswith("/api/studies/") and "/execution/" in path:
            try:
                parts = path.removeprefix("/api/studies/").split("/")
                study_store().get(parts[0])
                service = study_service()
                if len(parts) != 3 or parts[1] != "execution":
                    raise ValueError("Invalid execution resource.")
                if parts[2] == "plans":
                    plans = []
                    for file in (service.io.root / "bindings").glob("*.json"):
                        binding = service._binding(file.stem)
                        if binding["study_id"] == parts[0]:
                            state = service.runner.status(file.stem)
                            plans.append({"plan_id":file.stem,"status":state["status"]})
                    self.respond(200, {"plans": plans})
                else:
                    self.respond(200, study_execution_jobs().status(parts[0], parts[2]))
            except (ValueError, OSError):
                self.respond(404, {"error":"The saved study execution is unavailable."})
        elif path.startswith("/api/studies/") and path.endswith("/readiness"):
            try:
                study_id = path.removeprefix("/api/studies/").removesuffix("/readiness")
                self.respond(200, study_readiness(study_id))
            except ValueError:
                self.respond(404, {"error": "The study readiness record is unavailable."})
        elif path.startswith("/api/studies/") and path.endswith("/qc-pairs"):
            try:
                study_id = path.removeprefix("/api/studies/").removesuffix("/qc-pairs")
                study_store().get(study_id)
                if urlsplit(self.path).query:
                    raise ValueError("QC metadata listing takes no query parameters.")
                fields = ("pair_id", "case_id", "task_type", "locked", "evaluated", "analysis_group", "cohort_disposition_id", "qc_supported", "qc_protocol")
                records = [{key: row[key] for key in fields if key in row}
                           for row in paired_evaluation_store().list_pairs(study_id)]
                self.respond(200, {"runs": records})
            except (ValueError, OSError):
                self.respond(404, {"error": "The saved QC pair metadata is unavailable."})
        elif path.startswith("/api/studies/") and "/runs" in path:
            try:
                parts = path.removeprefix("/api/studies/").split("/")
                if len(parts) not in (2, 3, 4) or parts[1] != "runs":
                    raise ValueError("Invalid saved study result path.")
                study_store().get(parts[0])
                store = paired_evaluation_store()
                if len(parts) == 2:
                    records = store.list_pairs(parts[0])
                    completed = [(row, store.get(row["pair_id"])["pair"]["contract"])
                                 for row in records if row.get("locked") and row.get("evaluated")]
                    from v3.evaluation_protocol import POSSIBLE_CAUSES_VERSION
                    separate_methods = any(contract.get("semantic_evaluator", {}).get("prompt_version") == POSSIBLE_CAUSES_VERSION
                                           for _, contract in completed)
                    groups = {}
                    for row, contract in completed:
                        task = {k: contract.get(k) for k in ("task_type", "target_id", "horizon", "cohort_disposition_id", "analysis_group")}
                        if separate_methods:
                            version = contract.get("semantic_evaluator", {}).get("prompt_version")
                            labels = {POSSIBLE_CAUSES_VERSION: "Clarified possible-causes review (v4)",
                                      "paired_semantic_review_v3_rubric_bound": "Earlier rubric-bound diagnosis review (v3)",
                                      "paired_semantic_review_v2_blinded": "Earlier answer-only blinded review (v2)",
                                      "paired_semantic_review_v1": "Legacy semantic review (v1)",
                                      "paired_prognosis_semantic_v1": "Forecast-specific review"}
                            task["evaluation_method"] = {"prompt_version": version,
                                "protocol_sha256": contract.get("evaluation_protocol", {}).get("sha256"),
                                "label": labels.get(version, "Earlier evaluator (version not recorded)")}
                        key = json.dumps(task, sort_keys=True)
                        groups.setdefault(key, []).append(row["pair_id"])
                    summaries = []
                    for key, ids in groups.items():
                        task = json.loads(key)
                        method = task.pop("evaluation_method", None)
                        group = {"task": task, "results": store.summarize(ids)}
                        if method is not None: group["evaluation_method"] = method
                        summaries.append(group)
                    summary = {"groups": summaries,
                               "pending_pairs": sum(not r.get("evaluated") for r in records)}
                    self.respond(200, {"runs": records, "summary": summary})
                else:
                    record = store.get(parts[2])
                    if record["pair"]["contract"]["study_id"] != parts[0]:
                        raise ValueError("The saved result belongs to another study.")
                    if len(parts) == 4:
                        if parts[3] == "qc-packet":
                            self.respond(200, store.export_qc_packet(parts[2]))
                        elif parts[3] == "qc-reviews":
                            self.respond(200, store.qc_reviews(parts[2]))
                        else:
                            raise ValueError("Invalid quality-control resource.")
                        return
                    record["predictions_locked"] = record["locked"]
                    if record["locked"] and record["evaluated"]:
                        record["evaluation"] = store.reviewed_evaluation(parts[2])
                    self.respond(200, record)
            except (ValueError, OSError):
                self.respond(404, {"error": "The saved paired study result is unavailable."})
        elif path.startswith("/api/studies/") and "/learning/" in path:
            try:
                parts = study_learning_path(path)
                if len(parts) == 4 and parts[3] == "versions":
                    study_learning_jobs().status(parts[0], parts[2])
                    self.respond(200, {"versions": study_learning_store().list_versions(parts[2])})
                    return
                if len(parts) == 5:
                    study_learning_jobs().status(parts[0], parts[2])
                    self.respond(200, study_learning_store().get_version(parts[2], parts[4]))
                    return
                if len(parts) != 3:
                    raise ValueError("Invalid learning resource.")
                if parts[2] == "plans":
                    self.respond(200, {"plans": study_learning_store().list_plans(parts[0])})
                else:
                    self.respond(200, study_learning_jobs().status(parts[0], parts[2]))
            except (ValueError, OSError):
                self.respond(404, {"error": "The learning plan or its sources are unavailable."})
        elif path.startswith("/api/studies/"):
            try:
                self.respond(200, study_store().get(path.removeprefix("/api/studies/")))
            except (ValueError, OSError):
                self.respond(404, {"error": "The saved study or its source package is unavailable."})
        elif path == "/api/real-research/packages":
            from v3.real_research import list_packages
            self.respond(200, {"packages": list_packages()})
        elif path == "/api/real-pilot/cases":
            try:
                self.respond(200, {"cases": real_pilot_store().list_cases()})
            except (ValueError, OSError):
                self.respond(503, {"error": "The development case list could not be read or its sources verified."})
        elif path.startswith("/api/real-pilot/cases/"):
            parts = path.removeprefix("/api/real-pilot/cases/").split("/")
            try:
                store = real_pilot_store()
                if len(parts) == 1:
                    self.respond(200, store.get_case(parts[0]))
                elif len(parts) == 3 and parts[1] == "stages":
                    self.respond(200, store.stage_input(parts[0], parts[2]))
                elif len(parts) == 4 and parts[1] == "stages" and parts[3] == "rollout":
                    self.respond(200, pilot_rollout_store().calculate(parts[0], parts[2]))
                elif len(parts) == 2 and parts[1] == "learning":
                    self.respond(200, {"versions": pilot_learning_context().list_versions(parts[0])})
                elif len(parts) == 3 and parts[1] == "learning":
                    context = pilot_learning_context().load_context(parts[0], parts[2])
                    self.respond(200, {"summary": context["summary"], "knowledge": context["knowledge"]})
                else:
                    self.respond(404, {"error": "Development case not found."})
            except (ValueError, OSError):
                self.respond(404, {"error": "The development case could not be read or its source verified."})
        elif path.startswith("/api/real-research/"):
            parts = path.removeprefix("/api/real-research/").split("/")
            try:
                store = real_research_store(parts[0])
                if len(parts) == 1:
                    self.respond(200, store.summary())
                elif len(parts) == 2 and parts[1] == "knowledge":
                    self.respond(200, store.knowledge_summary())
                elif len(parts) == 2 and parts[1] == "tasks":
                    self.respond(200, {"tasks": store.list_tasks()})
                elif len(parts) == 3 and parts[1] == "tasks":
                    self.respond(200, store.review_task(parts[2]))
                elif len(parts) == 4 and parts[1] == "tasks" and parts[3] == "review-source":
                    from v3.observation_review import load_review_source
                    self.respond(200, load_review_source(store, parts[2]))
                elif len(parts) == 3 and parts[1] == "reports":
                    self.respond(200, store.learning_report(parts[2]))
                else:
                    self.respond(404, {"error": "Real-data resource not found."})
            except (ValueError, OSError):
                self.respond(404, {"error": "The real-data resource could not be read or verified."})
        elif path == "/api/research/calculations":
            self.respond(200, {"calculations": research_store().list_calculations()})
        elif path.startswith("/api/research/calculations/"):
            identifier = path.removeprefix("/api/research/calculations/")
            if not canonical_id(identifier):
                self.respond(404, {"error": "Calculation not found."})
                return
            try:
                self.respond(200, research_store().get_calculation(identifier))
            except (ValueError, FileNotFoundError):
                self.respond(404, {"error": "Saved calculation is unavailable."})
        elif path.startswith("/api/research/experiments/"):
            parts = path.removeprefix("/api/research/experiments/").split("/")
            if not canonical_id(parts[0]):
                self.respond(404, {"error": "Experiment not found."})
                return
            try:
                if len(parts) == 1:
                    self.respond(200, research_store().get(parts[0]))
                elif len(parts) == 2 and parts[1] == "predictions":
                    self.respond(200, {"predictions": research_store().list_predictions(parts[0])})
                elif len(parts) == 3 and parts[1] == "predictions":
                    self.respond(200, research_store().get_prediction(parts[0], parts[2]))
                elif len(parts) == 3 and parts[1] == "reports" and parts[2] in ("p1", "p2", "p3", "p4", "combined"):
                    self.respond(200, research_store().report(parts[0], parts[2]).encode(), "text/html; charset=utf-8")
                elif len(parts) == 3 and parts[1] == "reports" and parts[2] in ("p1.pdf", "p2.pdf", "p3.pdf", "p4.pdf", "combined.pdf"):
                    from v3.research_pdf import render_pdf
                    self.respond(200, render_pdf(research_store().get(parts[0]), parts[2][:-4]), "application/pdf")
                else:
                    self.respond(404, {"error": "Report not found."})
            except (ValueError, FileNotFoundError):
                self.respond(404, {"error": "Saved experiment or report is unavailable."})
        elif path == "/api/cases":
            self.respond(200, {"cases": case_store().list_cases()})
        elif path.startswith("/api/cases/"):
            case_id = path.removeprefix("/api/cases/")
            if not canonical_id(case_id):
                self.respond(404, {"error": "Case not found."})
                return
            try:
                self.respond(200, case_store().get_case(case_id))
            except (ValueError, FileNotFoundError):
                self.respond(404, {"error": "Case not found."})
        elif path == "/api/runs":
            self.respond(200, {"runs": sorted(p.stem for p in RUNS.glob("*.json"))})
        elif path == "/api/run-history":
            self.respond(200, run_history())
        elif path == "/api/history":
            self.respond(200, history_inventory())
        elif path.startswith("/api/runs/"):
            run_id = path.removeprefix("/api/runs/")
            cost_only = run_id.endswith("/cost")
            if cost_only:
                run_id = run_id.removesuffix("/cost")
            try:
                if not canonical_id(run_id):
                    raise ValueError()
                file = RUNS / f"{run_id}.json"
                saved = json.loads(file.read_text())
                if cost_only:
                    self.respond(200, {"cost_summary": run_cost(saved)})
                    return
                if "outcomes" not in saved:
                    from v3.outcomes import summarize_outcomes
                    saved["outcomes"] = summarize_outcomes(saved)
                saved["cost_summary"] = run_cost(saved)
                self.respond(200, saved)
            except (ValueError, FileNotFoundError):
                self.respond(404, {"error": "Saved run not found."})
        else:
            asset = {"/": ("index.html", "text/html"), "/index.html": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"), "/real-pilot.js": ("real-pilot.js", "text/javascript"), "/rollout-view.js": ("rollout-view.js", "text/javascript"), "/research.js": ("research.js", "text/javascript"), "/study-setup.js": ("study-setup.js", "text/javascript"), "/study-evidence.js": ("study-evidence.js", "text/javascript"), "/study-prognosis.js": ("study-prognosis.js", "text/javascript"), "/learning-reuse.js": ("learning-reuse.js", "text/javascript"), "/study-quality-control.js": ("study-quality-control.js", "text/javascript"), "/typed-pilot.js": ("typed-pilot.js", "text/javascript"), "/study-learning.js": ("study-learning.js", "text/javascript"), "/trace-inspector.js": ("trace-inspector.js", "text/javascript"), "/model-workbench.js": ("model-workbench.js", "text/javascript"), "/execution-budget.js": ("execution-budget.js", "text/javascript"), "/study-execution.js": ("study-execution.js", "text/javascript"), "/settings.js": ("settings.js", "text/javascript"), "/search-connection.js": ("search-connection.js", "text/javascript"), "/batch.js": ("batch.js", "text/javascript"), "/style.css": ("style.css", "text/css"),
                     "/fonts/DMSans-Variable.ttf": ("fonts/DMSans-Variable.ttf", "font/ttf"),
                     "/fonts/OFL.txt": ("fonts/OFL.txt", "text/plain")}.get(path)
            if not asset:
                if path in ('/usage-tracker.js', '/session-usage.js'):
                    asset = (path.removeprefix('/'), 'text/javascript')
            if not asset:
                self.respond(404, {"error": "Not found."})
                return
            try:
                content_type = asset[1] if asset[1].startswith("font/") else asset[1] + "; charset=utf-8"
                self.respond(200, (WEB / asset[0]).read_bytes(), content_type)
            except FileNotFoundError:
                self.respond(503, {"error": "Workbench interface is not installed."})

    def do_POST(self):
        if not self.local_request():
            return
        path = urlsplit(self.path).path
        case_path = path.startswith("/api/cases/") and path.endswith("/stages")
        prediction_path = path.startswith("/api/research/experiments/") and path.endswith("/predictions")
        review_path = path.startswith("/api/real-research/") and path.endswith("/review")
        stop_path = path.startswith("/api/progress/") and path.endswith("/stop")
        typed_pilot_path = path.startswith("/api/typed-pilots/")
        batch_path = path == "/api/batches" or path.startswith("/api/batches/")
        learning_path = path.startswith("/api/studies/") and "/learning/" in path
        execution_path = path.startswith("/api/studies/") and "/execution/" in path
        qc_path = path.startswith("/api/studies/") and "/runs/" in path and path.endswith(("/qc-reviews", "/qc-adjudications"))
        model_path = path.startswith("/api/models/")
        execution_settings_path = path.startswith("/api/studies/") and path.endswith("/execution-settings")
        admin_path = (path in ("/api/research-access/configuration", "/api/research-access/retrieve", "/api/learning-codings")
                      or path.startswith("/api/studies/") and (path.endswith("/readiness-record") or path.endswith("/evidence-reviews") or path.endswith('/input-dispositions') or path.endswith('/prognosis-reviews') or path.endswith('/prognosis-outcomes') or path.endswith('/learning-lineages')))
        if path not in ("/api/execution-budget", "/api/run", "/api/cases", "/api/studies", "/api/cohort-dispositions", "/api/research/demo", "/api/research/infer", "/api/settings", "/api/settings/search", "/api/settings/key", "/api/settings/models", "/api/settings/pricing") and not case_path and not prediction_path and not review_path and not stop_path and not batch_path and not learning_path and not execution_path and not model_path and not execution_settings_path and not admin_path and not typed_pilot_path and not qc_path:
            self.respond(404, {"error": "Not found."})
            return
        if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
            self.respond(415, {"error": "Send application/json."})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            body_limit = MAX_SOURCE_CONFIGURATION_BODY if path == "/api/research-access/configuration" else MAX_BODY
            if not 0 < length <= body_limit:
                limit_label = "64 MiB" if path == "/api/research-access/configuration" else "2 MB"
                self.respond(413, {"error": "Request must contain JSON no larger than " + limit_label + "."})
                return
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError("Expected a JSON object.")
            if qc_path:
                parts = path.removeprefix("/api/studies/").split("/")
                if len(parts) != 4 or parts[1] != "runs":
                    raise ValueError("Invalid quality-control resource.")
                fields = {"packet_sha256", "reviewer", "response"}
                if parts[3] == "qc-adjudications":
                    fields |= {"review_ids", "reason"}
                if set(body) != fields:
                    raise ValueError("Supply the exact packet, reviewer and complete independent review.")
                if not RUN_LOCK.acquire(blocking=False):
                    self.respond(409, {"error": "Wait for active execution before saving quality control."})
                    return
                try:
                    study_store().get(parts[0])
                    store = paired_evaluation_store()
                    if store.get(parts[2])["pair"]["contract"]["study_id"] != parts[0]:
                        raise ValueError("The paired result belongs to another study.")
                    try:
                        if parts[3] == "qc-adjudications":
                            result = store.adjudicate_qc(parts[2], **body)
                        else:
                            result = store.save_qc_review(parts[2], **body)
                    except OSError:
                        self.respond(503, {"error": "The quality-control save could not be confirmed. Refresh the saved result before retrying.", "save_status": "unconfirmed"})
                        return
                finally:
                    RUN_LOCK.release()
                self.respond(201, result)
                return
            if typed_pilot_path:
                from v3.typed_pilot import TypedPilotError
                parts = path.removeprefix("/api/typed-pilots/").split("/")
                recovery_start = len(parts) == 4 and parts[1] == "recoveries" and parts[3] == "start"
                if recovery_start:
                    if set(body) != {"acknowledge_unknown"} or body["acknowledge_unknown"] is not True:
                        raise ValueError("Recovery requires explicit acknowledgement of the prior unknown request.")
                elif body:
                    raise ValueError("Typed pilot actions take an empty request; model and evidence records are server-owned.")
                try:
                    if len(parts) == 4 and parts[1] == "stages" and parts[3] == "start":
                        result = typed_pilot_service().start(parts[0], parts[2])
                        self.respond(202, result)
                    elif len(parts) == 4 and parts[1] == "attempts" and parts[3] == "evaluate-prognosis":
                        if not RUN_LOCK.acquire(blocking=False):
                            self.respond(409, {"error": "Wait for active execution before evaluating the saved prognosis."})
                            return
                        try:
                            result = typed_pilot_service().evaluate_prognosis(parts[0], parts[2])
                        finally:
                            RUN_LOCK.release()
                        self.respond(200, result)
                    elif len(parts) == 4 and parts[1] == "attempts" and parts[3] == "stop":
                        self.respond(200, typed_pilot_service().stop(parts[0], parts[2]))
                    elif len(parts) == 4 and parts[1] == "attempts" and parts[3] == "retry":
                        self.respond(202, typed_pilot_service().retry(parts[0], parts[2]))
                    elif len(parts) == 4 and parts[1] == "attempts" and parts[3] == "prepare-recovery":
                        self.respond(200, typed_pilot_service().prepare_recovery(parts[0], parts[2]))
                    elif recovery_start:
                        self.respond(202, typed_pilot_service().recover(parts[0], parts[2], acknowledge_unknown=True))
                    else:
                        raise ValueError("Unknown typed pilot action.")
                except OSError:
                    self.respond(503, {"error": "Typed pilot action could not be confirmed. Refresh its saved progress before retrying.", "execution_status": "unconfirmed"})
                except TypedPilotError as error:
                    self.respond(409, {"error": str(error), "execution_status": "not_started"})
                return
            if path == "/api/execution-budget":
                from v3.execution_budget import ExecutionBudget
                if set(body) != {"max_usd", "max_calls", "max_seconds"}:
                    raise ValueError("Supply dollar, call and time limits.")
                self.respond(200, ExecutionBudget(ROOT / "runtime/execution_budget.json").configure(**body))
                return
            if path == "/api/studies":
                try:
                    saved_study = study_store().create(body)
                except OSError:
                    self.respond(503, {"error": "The study save could not be confirmed. Check saved configurations before retrying.",
                                       "save_status": "unconfirmed"})
                    return
                self.respond(201, saved_study)
                return
            if path == "/api/cohort-dispositions":
                if set(body) != {"package_id", "quarantined_event_ids", "review"}:
                    raise ValueError("Supply package identity, quarantined event identities and explicit review.")
                if not RUN_LOCK.acquire(blocking=False):
                    self.respond(409, {"error": "Wait for active execution before saving a cohort disposition."})
                    return
                response_status = 201
                try:
                    try:
                        result = cohort_disposition_store().create(body["package_id"], body["quarantined_event_ids"], body["review"])
                    except OSError:
                        response_status = 503
                        result = {"error": "The cohort disposition save could not be confirmed. Refresh saved dispositions before retrying.",
                                  "save_status": "unconfirmed"}
                finally:
                    RUN_LOCK.release()
                self.respond(response_status, result)
                return
            if admin_path:
                if not RUN_LOCK.acquire(blocking=False):
                    self.respond(409, {"error": "Wait for active execution before changing or retrieving reviewed setup."})
                    return
                try:
                    admin = None if path.endswith(('/evidence-reviews', '/input-dispositions', '/prognosis-reviews', '/prognosis-outcomes', '/learning-lineages')) else study_admin()
                    if path == "/api/research-access/configuration":
                        result = admin.activate_sources(body)
                    elif path == "/api/research-access/retrieve":
                        if set(body) != {"source_id", "condition"}: raise ValueError("Select only a configured source ID and condition.")
                        result = admin.retrieve(body["source_id"], body["condition"])
                    elif path == "/api/learning-codings":
                        result = admin.save_coding(body)
                    elif path.endswith('/learning-lineages'):
                        if set(body) != {'source_plan_id', 'mode', 'starting_version_id'}:
                            raise ValueError('Select an original plan, reuse mode and exact starting checkpoint.')
                        study_id = path.removeprefix('/api/studies/').removesuffix('/learning-lineages')
                        if not canonical_id(study_id): raise ValueError('Invalid study identity.')
                        result = learning_reuse_store().create(study_store().get(study_id), study_learning_store(),
                            source_plan_id=body['source_plan_id'], mode=body['mode'],
                            starting_version_id=body['starting_version_id'])
                    elif path.endswith('/prognosis-reviews'):
                        if set(body) != {'task_id', 'payload'}:
                            raise ValueError('Supply a task and its explicit forecast review.')
                        study_id = path.removeprefix('/api/studies/').removesuffix('/prognosis-reviews')
                        if not canonical_id(study_id): raise ValueError('Invalid study identity.')
                        store, study, source = prognosis_review_context(study_id)
                        payload = body['payload']
                        if type(payload) is not dict or payload.get('task_id') != body['task_id']:
                            raise ValueError('Forecast review must identify the chosen task.')
                        from v3.prognosis_review import review_source
                        result = store.save_review(study, review_source(source, body['task_id']), payload)
                    elif path.endswith('/prognosis-outcomes'):
                        if set(body) != {'review_id', 'payload'}:
                            raise ValueError('Supply the forecast review and a separate private outcome review.')
                        study_id = path.removeprefix('/api/studies/').removesuffix('/prognosis-outcomes')
                        if not canonical_id(study_id): raise ValueError('Invalid study identity.')
                        store, study, source = prognosis_review_context(study_id)
                        from v3.prognosis_review import review_source
                        meta = next((r for r in store.list_records(study_id) if r['review_sha256'] == body['review_id']), None)
                        if meta is None: raise ValueError('Unknown forecast review.')
                        store.save_outcome(body['review_id'], study, review_source(source, meta['task_id']), body['payload'])
                        result = {'study_id': study_id, 'review_id': body['review_id'],
                                  'saved': True, 'provider_calls': 0,
                                  'outcome_text_returned': False}
                    elif path.endswith('/evidence-reviews'):
                        if not {'task_id','model_contract_id','packet','review'} <= set(body) or not set(body) <= {'task_id','model_contract_id','packet','review','prognosis_review_id'}:
                            raise ValueError('Supply a reviewed task, model, typed packet and explicit review.')
                        study_id = path.removeprefix('/api/studies/').removesuffix('/evidence-reviews')
                        if not canonical_id(study_id):raise ValueError('Invalid study identity.')
                        store, study, _, source_review, model = study_evidence_context(
                            study_id, body['task_id'], body['model_contract_id'], body.get('prognosis_review_id'))
                        result = store.create(study, source_review, model, body['packet'], body['review'])
                    elif path.endswith('/input-dispositions'):
                        if set(body) != {'task_id', 'review'}:
                            raise ValueError('Supply a task and its explicit unavailable-input review.')
                        study_id = path.removeprefix('/api/studies/').removesuffix('/input-dispositions')
                        if not canonical_id(study_id):
                            raise ValueError('Invalid study identity.')
                        result = study_input_disposition_store().save(study_id, body['task_id'], body['review'])
                    else:
                        study_id = path.removeprefix("/api/studies/").removesuffix("/readiness-record")
                        result = admin.save_readiness(study_id, body)
                    self.respond(201, result)
                except OSError:
                    self.respond(503, {"error": "Reviewed setup save could not be confirmed. Refresh its saved record before retrying.", "save_status": "unconfirmed"})
                finally:
                    RUN_LOCK.release()
                return
            if execution_settings_path:
                if set(body) != {"settings"}:
                    raise ValueError("Supply the explicit execution settings object.")
                study_id = path.removeprefix("/api/studies/").removesuffix("/execution-settings")
                try:
                    self.respond(201, execution_settings_store().save(study_id, body["settings"]))
                except OSError:
                    self.respond(503, {"error": "Execution settings save is unconfirmed. Refresh before retrying.", "save_status": "unconfirmed"})
                return
            if model_path:
                parts = path.removeprefix("/api/models/").split("/")
                service = model_service()
                try:
                    if parts == ["contracts"] and set(body) == {"contract"}:
                        self.respond(201, service.create_contract(body["contract"]))
                    elif parts == ["preparations"] and set(body) == {"contract_id", "context"}:
                        self.respond(201, service.prepare(body["contract_id"], body["context"]))
                    elif len(parts) == 3 and parts[0] == "preparations" and parts[2] == "elicit":
                        if set(body) - {"retry_unconfirmed"} or type(body.get("retry_unconfirmed", False)) is not bool:
                            raise ValueError("Supply only an explicit retry-unconfirmed choice.")
                        prepared = service.get_preparation(parts[1])
                        if prepared["readiness"]["status"] != "ready_for_parameter_review":
                            raise ValueError("Review population, coding and applicability before requesting parameters.")
                        prior_operation = service.status(parts[1])
                        if prior_operation["status"] == "completed":
                            self.respond(200, service.get_snapshot(prior_operation["snapshot_id"]))
                            return
                        from v3.execution_budget import ExecutionBudget
                        ExecutionBudget(ROOT / "runtime/execution_budget.json").status()
                        if not RUN_LOCK.acquire(blocking=False):
                            self.respond(409, {"error": "Another provider operation is active."})
                            return
                        try:
                            # Recheck source identity under the same capacity lock
                            # that excludes concurrent source/model mutations.
                            parameter_source_guard(prepared)
                            from v3.providers import LiveProviders
                            result = service.elicit(parts[1], LiveProviders(require_budget=True),
                                                    retry_unconfirmed=body.get("retry_unconfirmed", False))
                            self.respond(200, result)
                        except ValueError as error:
                            status = service.status(parts[1])
                            self.respond(400, {"error": str(error), "operation": status,
                                               "execution_status": "unconfirmed" if status["in_flight_question"] else "stopped"})
                        finally:
                            RUN_LOCK.release()
                    elif len(parts) == 3 and parts[0] == "snapshots" and parts[2] == "updates" and set(body) == {"records", "prior_strengths", "coding_review"}:
                        self.respond(201, service.apply_update(parts[1], body["records"], prior_strengths=body["prior_strengths"], coding_review=body["coding_review"]))
                    elif len(parts) == 3 and parts[0] == "snapshots" and parts[2] == "admission" and set(body) == {"review"}:
                        self.respond(201, service.save_admission(parts[1], body["review"]))
                    else:
                        raise ValueError("Unknown model-workbench action or request fields.")
                except OSError:
                    self.respond(503, {"error": "The model operation save is unconfirmed. Refresh its saved status before retrying.", "save_status": "unconfirmed"})
                return
            if execution_path:
                try:
                    parts = path.removeprefix("/api/studies/").split("/")
                    if len(parts) == 3 and parts[2] == "plans":
                        if set(body) != {"learning_plan_id", "execution_settings"}:
                            raise ValueError("Select a learning plan and saved execution settings.")
                        settings = body["execution_settings"]
                        if settings == {}:
                            try:
                                settings = execution_settings_store().get(parts[0])["settings"]
                            except FileNotFoundError:
                                self.respond(400, {"error": "Save the execution configuration before starting the study. No execution or provider call was started.",
                                                   "execution_status": "not_started"})
                                return
                        live_preparation = isinstance(settings, dict) and settings.get("mode") == "live"
                        if live_preparation and not RUN_LOCK.acquire(blocking=False):
                            self.respond(409, {"error": "Wait for active execution before preparing a live plan."})
                            return
                        try:
                            if live_preparation:
                                current = runtime_identities()
                                for field in ("source_policy_sha256", "screening_sha256", "shared_model_sha256"):
                                    if current.get(field) is None or settings.get(field) != current[field]:
                                        raise ValueError("Live preparation requires current source, screening and model identities. Refresh the configured identities before preparing.")
                            result = study_service().prepare(parts[0], body["learning_plan_id"], settings)
                        finally:
                            if live_preparation:
                                RUN_LOCK.release()
                        self.respond(201, study_execution_jobs().status(parts[0],result["plan"]["sha256"]))
                    elif len(parts) == 4 and parts[3] == "start":
                        if set(body) - {"resume","retry_unconfirmed","continuous"}:
                            raise ValueError("Unknown execution controls.")
                        self.respond(202, study_execution_jobs().start(parts[0],parts[2],**body))
                    elif len(parts) == 4 and parts[3] in ("pause","stop") and not body:
                        self.respond(200, study_execution_jobs().control(parts[0],parts[2],parts[3]))
                    else:
                        raise ValueError("Unknown study execution action.")
                    return
                except OSError:
                    self.respond(503, {"error": "Execution could not be confirmed. Refresh saved progress before retrying.", "execution_status": "unconfirmed"})
                    return
            if learning_path:
                parts = study_learning_path(path)
                try:
                    if len(parts) == 3 and parts[2] == "plans":
                        if body:
                            raise ValueError("Preparing a learning plan takes an empty request.")
                        from v3.engine import ROLES
                        from v3.providers import model_configuration
                        model = model_configuration()["models"]["astra"]
                        plan = study_learning_store().prepare(parts[0], ROLES,
                            {"actor": "astra", "provider": model["provider"], "model_id": model["model_id"]})
                        result = study_learning_jobs().status(parts[0], plan["plan_id"])
                        self.respond(201, result)
                    elif len(parts) == 4 and parts[3] == "start":
                        if not {"max_reports", "resume"} <= set(body) or set(body) - {"max_reports", "resume", "retry_unconfirmed", "continuous"}:
                            raise ValueError("Supply only the report count and explicit resume choice.")
                        result = study_learning_jobs().start(parts[0], parts[2], **body)
                        self.respond(202, result)
                    elif len(parts) == 4 and parts[3] == "stop":
                        if body:
                            raise ValueError("Stop takes an empty request.")
                        self.respond(200, study_learning_jobs().stop(parts[0], parts[2]))
                    else:
                        raise ValueError("Invalid learning action.")
                except OSError:
                    self.respond(503, {"error": "The learning action could not be confirmed. Refresh its saved status before retrying.",
                                       "execution_status": "unconfirmed"})
                return
            if batch_path:
                from v3.batches import BatchBusy
                try:
                    if path == "/api/batches":
                        self.respond(202, batch_store().start(body))
                    else:
                        parts = path.removeprefix("/api/batches/").split("/")
                        if body or not (len(parts) == 2 and parts[1] == "stop" or len(parts) == 4 and parts[1] == "jobs" and parts[3] == "stop"):
                            raise ValueError("Use an empty stop request for the batch or a batch job.")
                        self.respond(200, batch_store().stop(parts[0], parts[2] if len(parts) == 4 else None))
                except BatchBusy as error:
                    self.respond(409, {"error": str(error)})
                return
            if stop_path:
                from v3 import progress
                identifier = path.removeprefix("/api/progress/").removesuffix("/stop")
                if not canonical_id(identifier):
                    self.respond(404, {"error": "Run progress is unavailable."})
                    return
                if body:
                    raise ValueError("Stop does not accept input overrides.")
                record = progress.request_stop(identifier)
                self.respond(200 if record is not None else 404, record or {"error": "Run progress is unavailable."})
                return
            progress_id = None
            if path == "/api/run" or case_path:
                progress_id = body.pop("progress_id", None)
                if progress_id is not None and not canonical_id(progress_id):
                    raise ValueError("Invalid run progress identifier.")
            if path == "/api/settings/models":
                if body:
                    raise ValueError("Model refresh does not accept input overrides.")
                from v3.settings import refresh_model_options
                if not RUN_LOCK.acquire(blocking=False):
                    self.respond(409, {"error": "Wait for active runs to finish before refreshing provider model lists."})
                    return
                try:
                    self.respond(200, refresh_model_options())
                except Exception:
                    self.respond(503, {"error": "Provider model lists could not be refreshed."})
                finally:
                    RUN_LOCK.release()
                return
            if review_path:
                parts = path.removeprefix("/api/real-research/").split("/")
                if len(parts) != 4 or parts[1] != "tasks":
                    raise ValueError("Invalid real-data review request.")
                store = real_research_store(parts[0])
                if not RUN_LOCK.acquire(blocking=False):
                    self.respond(409, {"error":"Wait for active runs before changing reviewed observations."})
                    return
                try:
                    if "source_material_id" in body:
                        from v3.observation_review import approve_review_source
                        result = approve_review_source(store, parts[2], body)
                    else:
                        result = store.approve_task(parts[2], body)
                    self.respond(200, result)
                finally:
                    RUN_LOCK.release()
                return
            if path == "/api/settings/pricing":
                from v3.costs import save_pricing
                if not RUN_LOCK.acquire(blocking=False):
                    self.respond(409, {"error": "Wait for active runs to finish before changing pricing settings."})
                    return
                try:
                    self.respond(200, save_pricing(body))
                finally:
                    RUN_LOCK.release()
                return
            if path == "/api/settings/key":
                if set(body) != {"provider", "action"} or body.get("action") not in ("reveal", "copy"):
                    raise ValueError("Choose a provider and an explicit show or copy action.")
                from v3.settings import read_key_for_user
                try:
                    self.respond(200, read_key_for_user(body["provider"]))
                except Exception:
                    self.respond(400, {"error": "The saved key could not be accessed. Its value was not returned."})
                return
            if path == "/api/settings/search":
                if not RUN_LOCK.acquire(blocking=False):
                    self.respond(409, {"error": "Wait for active runs to finish before saving a search connection."})
                    return
                try:
                    from v3.search_settings import save_search_key
                    self.respond(200, save_search_key(body))
                except Exception:
                    self.respond(400, {"error": "The search key could not be confirmed saved. Refresh its status before retrying."})
                finally:
                    RUN_LOCK.release()
                return
            if path == "/api/settings":
                from v3.settings import save_settings, SettingsError
                if not RUN_LOCK.acquire(blocking=False):
                    self.respond(409, {"error": "Wait for the active run to finish before changing connections."})
                    return
                try:
                    self.respond(200, save_settings(body))
                except SettingsError as error:
                    payload = {"error": str(error)}
                    for field in ("saved", "failed_provider"):
                        value = getattr(error, field, None)
                        if value is not None:
                            payload[field] = value
                    self.respond(400, payload)
                except Exception:
                    self.respond(503, {"error": "Connection settings could not be saved. No secret values are returned."})
                finally:
                    RUN_LOCK.release()
                return
            if prediction_path:
                identifier = path.removeprefix("/api/research/experiments/").removesuffix("/predictions")
                if not canonical_id(identifier) or set(body) != {"label", "observations", "synthetic"}:
                    raise ValueError("Supply a case label, observations and explicit synthetic confirmation for a saved experiment.")
                if not RUN_LOCK.acquire(blocking=False):
                    self.respond(409, {"error": "A run is already in progress."})
                    return
                try:
                    self.respond(200, research_store().predict_case(identifier, **body))
                finally:
                    RUN_LOCK.release()
                return
            if path == "/api/research/demo":
                if body:
                    raise ValueError("The synthetic experiment has a fixed, inspectable protocol; no input overrides are accepted.")
                if not RUN_LOCK.acquire(blocking=False):
                    self.respond(409, {"error": "An experiment or run is already in progress."})
                    return
                try:
                    self.respond(200, research_store().run_demo())
                finally:
                    RUN_LOCK.release()
                return
            if path == "/api/research/infer":
                from v3.research_model import default_model
                if set(body) - {"model", "observations", "prior", "evidence_kind", "title"}:
                    raise ValueError("Unknown numerical model input.")
                kind = body.get("evidence_kind", "synthetic")
                if kind == "real" and "model" not in body:
                    raise ValueError("Real observations require an explicitly supplied reviewed model; invented defaults are forbidden.")
                model = body.get("model", default_model())
                self.respond(200, research_store().run_calculation(model, body.get("observations", []),
                    prior=body.get("prior"), evidence_kind=kind, title=body.get("title")))
                return
            if path == "/api/cases":
                if set(body) - {"label", "mode", "condition", "historical_reports"}:
                    raise ValueError("Unknown case options.")
                if not isinstance(body.get("label"), str) or not body["label"].strip():
                    raise ValueError("A case label is required.")
                if body.get("mode", "demo") not in ("demo", "live"):
                    raise ValueError("Choose demo or live mode.")
                if body.get("condition", "without_history") not in ("without_history", "with_history"):
                    raise ValueError("Unknown history condition.")
                self.respond(201, case_store().create_case(**body))
                return
            if case_path:
                case_id = path[len("/api/cases/"):-len("/stages")]
                if not canonical_id(case_id):
                    self.respond(404, {"error": "Case not found."})
                    return
                if set(body) != {"evidence", "expected_previous_stage_id"}:
                    raise ValueError("Supply evidence and the expected previous stage.")
                if not RUN_LOCK.acquire(blocking=False):
                    self.respond(409, {"error": "A run is already in progress. Wait for it to finish."})
                    return
                try:
                    with execution_progress(progress_id):
                        result = case_store().append_stage(case_id, **body)
                    self.respond(200, result)
                finally:
                    RUN_LOCK.release()
                return
            if set(body) - {"narrative", "mode", "condition", "historical_reports", "admitted_model", "input_source", "knowledge_version", "task", "model_contract", "parameter_snapshot", "shared_initial_parameters"}:
                raise ValueError("Unknown run options.")
            if not isinstance(body.get("narrative"), str):
                raise ValueError("A narrative is required.")
            if body.get("mode", "demo") not in ("demo", "live"):
                raise ValueError("Choose demo or live mode.")
            if body.get("condition", "without_history") not in ("without_history", "with_history"):
                raise ValueError("Unknown history condition.")
            history = body.get("historical_reports", [])
            if not isinstance(history, list) or any(not isinstance(x, str) for x in history):
                raise ValueError("Historical reports must be a list of complete report texts.")
            if body.get("condition", "without_history") == "without_history" and history:
                raise ValueError("Without-history runs cannot contain historical reports.")
            if "shared_initial_parameters" in body and type(body["shared_initial_parameters"]) is not bool:
                raise ValueError("Shared initial parameters must be an explicit boolean.")
            shared_preparation = None
            if body.get("shared_initial_parameters"):
                from v3.parameters import validate_parameter_snapshot
                shared_snapshot = validate_parameter_snapshot(body.get("parameter_snapshot"))
                shared_preparation = model_service().prepare(shared_snapshot["model_contract_sha256"],
                                                            shared_snapshot["source_context"])
            input_provenance = None
            physical_model_evidence = None
            knowledge_version = body.pop("knowledge_version", None)
            if knowledge_version is not None and "input_source" not in body:
                raise ValueError("Saved learning requires a source-verified development case.")
            if "input_source" in body:
                source = body.pop("input_source")
                if type(source) is not dict or set(source) != {"case_id", "stage_id", "contract_sha256"}:
                    raise ValueError("A prepared input requires its case, stage and source contract.")
                packet = real_pilot_store().stage_input(source["case_id"], source["stage_id"])
                if body.get("mode") != "live" or body["narrative"].strip() != packet["narrative"].strip():
                    raise ValueError("The submitted observations differ from the prepared real source.")
                if source["contract_sha256"] != packet["provenance"]["contract_sha256"]:
                    raise ValueError("The prepared source contract has changed. Reload it before running.")
                input_provenance = {key: packet[key] for key in ("case_id", "stage_id", "label", "source", "review", "provenance", "limitations")}
                physical_model_evidence = pilot_rollout_store().calculate(packet["case_id"], packet["stage_id"])
                if any(physical_model_evidence.get("provenance", {}).get(key) != packet["provenance"].get(key)
                       for key in ("contract_sha256", "source_field_sha256")):
                    raise ValueError("The calculation source changed after input verification. Reload the case before running.")
                references = json.loads((ROOT / "config/real_shared_references.json").read_text())["references"]
                body["shared_references"] = references
                if body.get("condition", "without_history") == "with_history":
                    if knowledge_version is None or history:
                        raise ValueError("Choose a verified saved learning version; additional manual history is not allowed for this prepared case.")
                    context = pilot_learning_context().load_context(packet["case_id"], knowledge_version)
                    body["historical_knowledge"] = context["arm_context"]
                    input_provenance["knowledge_version"] = context["version_id"]
                elif knowledge_version is not None:
                    raise ValueError("Without-history runs cannot receive a historical learning version.")
        except (ValueError, json.JSONDecodeError) as error:
            payload = {"error": str(error)}
            for name in ("case_id", "attempt_id", "calculation_id", "prediction_id", "batch_id", "partial"):
                value = getattr(error, name, None)
                if value is not None:
                    payload[name] = value
            self.respond(409 if isinstance(payload.get("partial"), dict) and payload["partial"].get("status") == "cancelled" else 400, payload)
            return
        if not RUN_LOCK.acquire(blocking=False):
            self.respond(409, {"error": "A run is already in progress. Wait for it to finish."})
            return
        try:
            from v3 import engine
            with execution_progress(progress_id):
                if shared_preparation is not None:
                    parameter_source_guard(shared_preparation)
                result = engine.run(**body)
            if input_provenance is not None:
                result["input_provenance"] = input_provenance
            if physical_model_evidence is not None:
                result["physical_model_evidence"] = physical_model_evidence
            self.respond(200, save_run(result))
        except ValueError as error:
            payload = {"error": str(error)}
            partial = getattr(error, "partial", None)
            if isinstance(partial, dict):
                if input_provenance is not None:
                    partial["input_provenance"] = input_provenance
                if physical_model_evidence is not None:
                    partial["physical_model_evidence"] = physical_model_evidence
                payload["partial"] = save_run(partial)
            self.respond(409 if isinstance(partial, dict) and partial.get("status") == "cancelled" else 400, payload)
        except Exception:
            message = "The run stopped because a stage failed. No substitute prediction was generated."
            failed = {"mode": body.get("mode", "demo"),
                                "condition": body.get("condition", "without_history"),
                                "narrative": body["narrative"],
                                "historical_reports": body.get("historical_reports", []),
                                "status": "failed", "events": [], "error": message,
                                "warnings": ["The failure occurred without a returned stage trace. No stage outputs were reconstructed."]}
            if input_provenance is not None:
                failed["input_provenance"] = input_provenance
            if physical_model_evidence is not None:
                failed["physical_model_evidence"] = physical_model_evidence
            partial = save_run(failed)
            self.respond(502, {"error": message, "partial": partial})
        finally:
            RUN_LOCK.release()


def make_server(port=8763):
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8763)
    args = parser.parse_args()
    server = make_server(args.port)
    print(f"V3 local workbench: http://127.0.0.1:{server.server_port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()
