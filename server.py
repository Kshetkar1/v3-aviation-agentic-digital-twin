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
CASE_STORE = None
CASE_INIT_LOCK = threading.Lock()
RESEARCH_STORE = None
BATCH_STORE = None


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
        elif path == "/api/settings":
            try:
                from v3.settings import public_settings
                self.respond(200, public_settings())
            except Exception:
                self.respond(503, {"error": "Connection settings could not be loaded."})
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
            asset = {"/": ("index.html", "text/html"), "/index.html": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"), "/real-pilot.js": ("real-pilot.js", "text/javascript"), "/rollout-view.js": ("rollout-view.js", "text/javascript"), "/research.js": ("research.js", "text/javascript"), "/settings.js": ("settings.js", "text/javascript"), "/batch.js": ("batch.js", "text/javascript"), "/style.css": ("style.css", "text/css"),
                     "/fonts/DMSans-Variable.ttf": ("fonts/DMSans-Variable.ttf", "font/ttf"),
                     "/fonts/OFL.txt": ("fonts/OFL.txt", "text/plain")}.get(path)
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
        batch_path = path == "/api/batches" or path.startswith("/api/batches/")
        if path not in ("/api/run", "/api/cases", "/api/research/demo", "/api/research/infer", "/api/settings", "/api/settings/key", "/api/settings/models", "/api/settings/pricing") and not case_path and not prediction_path and not review_path and not stop_path and not batch_path:
            self.respond(404, {"error": "Not found."})
            return
        if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
            self.respond(415, {"error": "Send application/json."})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= MAX_BODY:
                self.respond(413, {"error": "Request must contain JSON under 2 MB."})
                return
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError("Expected a JSON object.")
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
                self.respond(200, store.approve_task(parts[2], body))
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
            if set(body) - {"narrative", "mode", "condition", "historical_reports", "admitted_model", "input_source", "knowledge_version"}:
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
