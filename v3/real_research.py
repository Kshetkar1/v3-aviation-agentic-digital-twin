"""Real-source preparation, source-backed report memory, and paired execution.

The test cause store is read only by ``evaluate_pair``, after both predictions
have been saved and locked. Preparation does not call any model. Candidate
observations require an explicit source/timing/leakage review before execution.
"""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import uuid
import zipfile

from .real_cohort import BASE_ARCHIVES, FIELDS, _file_hash, _rows_from_mdb, digest


ROOT = Path(__file__).resolve().parents[1]
ROLES = {
    "mechanical": ("engine", "fuel", "hydraulic", "gear", "pressure", "brake"),
    "electrical": ("electrical", "battery", "generator", "voltage", "power", "wire"),
    "avionics": ("instrument", "sensor", "autopilot", "navigation", "display", "altimeter"),
    "weather": ("weather", "wind", "icing", "ice", "rain", "turbulence", "storm"),
    "aerodynamics": ("stall", "airspeed", "lift", "pitch", "roll", "wing", "descent"),
    "structures": ("fracture", "crack", "fatigue", "structural", "fuselage", "damage"),
    "operations": ("pilot", "crew", "procedure", "checklist", "training", "approach"),
    "airports_atc": ("runway", "airport", "controller", "taxiway", "clearance", "atc"),
    "maintenance": ("maintenance", "inspection", "repair", "replacement", "mechanic"),
    "general": (),
}
ARMS = ("without_history", "with_history")


class RealResearchError(ValueError):
    pass


def _now():
    return datetime.now(timezone.utc).isoformat()


def _json_bytes(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False).encode()


def _write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.parent.is_symlink():
        raise RealResearchError("A record directory cannot be a symbolic link.")
    data = _json_bytes(value)
    with path.open("xb") as stream:
        os.chmod(path, 0o600)
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    return _file_hash(path)


def _read(path):
    if path.is_symlink():
        raise RealResearchError("A source record cannot be a symbolic link.")
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        raise RealResearchError("A saved record is unavailable or invalid.") from None


def _tokens(text):
    return re.findall(r"[a-z][a-z0-9]{2,}", text.lower())


def _id(prefix, value):
    return prefix + "-" + digest(value)[:24]


def _valid_id(value, prefix):
    if type(value) is not str or re.fullmatch(re.escape(prefix) + r"-[a-f0-9]{24}", value) is None:
        raise RealResearchError("Invalid record identifier.")


def load_cohort(path):
    envelope = _read(Path(path))
    cohort = envelope.get("cohort", {})
    check = deepcopy(cohort)
    expected = check.pop("cohort_sha256", None)
    if not expected or digest(check) != expected:
        raise RealResearchError("The frozen cohort failed its integrity check.")
    if cohort.get("evaluation_ready") is not False or set(cohort.get("partitions", {})) != {"historical_learning", "shared_test"}:
        raise RealResearchError("Unexpected cohort schema.")
    training = {r["ev_id"] for r in cohort["partitions"]["historical_learning"]}
    testing = {r["ev_id"] for r in cohort["partitions"]["shared_test"]}
    if not training or not testing or training & testing:
        raise RealResearchError("Training and test event groups must be nonempty and disjoint.")
    return cohort


def iter_source_reports(cohort, source_manifest_path, staging_root):
    """Stream only selected source rows; never print text or source errors.

    Returned training rows may contain complete text. Test rows are immediately
    separated into candidate prefixes and the evaluator-only cause store by
    ``prepare_package``. No LLM is involved in this deterministic extraction.
    """
    manifest = _read(Path(source_manifest_path))
    sources = {row["name"]: row for row in manifest.get("files", []) if row.get("name") in BASE_ARCHIVES}
    expected = {row["archive"]: row for row in cohort["sources"]}
    if set(sources) != set(expected):
        raise RealResearchError("The source manifest does not match the frozen cohort.")
    wanted = {(r["ev_id"], r["aircraft_key"]): r for r in cohort["eligible_rows"]}
    for name in sorted(sources):
        source = sources[name]
        archive = Path(source["local_path"])
        if archive.is_symlink() or source["sha256"] != expected[name]["sha256"] or _file_hash(archive) != expected[name]["sha256"]:
            raise RealResearchError("A base archive differs from the frozen source.")
        with zipfile.ZipFile(archive) as zipped:
            members = zipped.infolist()
            if len(members) != 1 or Path(members[0].filename).name != members[0].filename:
                raise RealResearchError("Unexpected base archive layout.")
            mdb = Path(staging_root) / archive.stem / members[0].filename
        if mdb.is_symlink() or _file_hash(mdb) != expected[name]["mdb_sha256"]:
            raise RealResearchError("A staged database differs from the frozen source.")
        for row in _rows_from_mdb(mdb, "narratives", "/opt/homebrew/bin/mdb-export"):
            key = row.get("ev_id"), row.get("Aircraft_Key")
            if key in wanted and wanted[key]["source_archive"] == name:
                yield {"ev_id": key[0], "aircraft_key": key[1], "source_archive": name,
                       "source_sha256": expected[name]["sha256"],
                       **{field: row.get(field, "") for field in FIELDS}}


def _candidate_prefix(text):
    """A source-exact proposal, never an automatically approved observation."""
    if not text.strip():
        return ""
    start = len(text) - len(text.lstrip())
    remaining = text[start:]
    paragraph_end = re.search(r"\n\s*\n", remaining)
    sentence_end = re.search(r"[.!?](?:\s+|$)", remaining)
    end = min([len(remaining), 1600] + [match.end() for match in (paragraph_end, sentence_end) if match])
    return remaining[:end].rstrip()


def prepare_package(cohort, reports, output_root=None):
    """Materialize source-backed memory and review tasks without model calls.

    ``reports`` is an iterator, allowing tests to use labeled test data without
    treating it as real aviation evidence. The frozen cohort defines real
    source identities; no previous project's model outputs are used.
    """
    check = deepcopy(cohort)
    expected = check.pop("cohort_sha256", None)
    if not expected or digest(check) != expected:
        raise RealResearchError("The supplied cohort failed its integrity check.")
    root = Path(output_root) if output_root else ROOT / "runtime" / "real_research"
    if root.is_symlink():
        raise RealResearchError("The output root cannot be a symbolic link.")
    directory = root / uuid.uuid4().hex
    directory.mkdir(parents=True, mode=0o700)
    training = {r["ev_id"]: r for r in cohort["partitions"]["historical_learning"]}
    testing = {r["ev_id"]: r for r in cohort["partitions"]["shared_test"]}
    if not training or not testing or set(training) & set(testing):
        raise RealResearchError("Training and test events must be nonempty and disjoint.")
    wanted = {(r["ev_id"], r["aircraft_key"]): r for r in cohort["eligible_rows"]}
    seen, files, learning, tasks, references = set(), {}, [], [], []
    document_frequency = Counter()
    role_reports = {role: [] for role in ROLES}
    try:
        for report in reports:
            if type(report) is not dict or set(report) != {"ev_id", "aircraft_key", "source_archive", "source_sha256", *FIELDS}:
                raise RealResearchError("Unexpected report input schema.")
            key = report["ev_id"], report["aircraft_key"]
            if key not in wanted or key in seen:
                raise RealResearchError("Unexpected or duplicate report identity.")
            seen.add(key)
            row = wanted[key]
            if any(report[name] != row[name] for name in ("source_archive", "source_sha256")):
                raise RealResearchError("Report source identity differs from the frozen cohort.")
            if any(type(report[field]) is not str for field in FIELDS):
                raise RealResearchError("Source narratives must be strings.")
            flags = {field: bool(report[field].strip()) for field in FIELDS}
            if flags != row["narrative_presence"] or not ((flags["narr_accp"] or flags["narr_accf"]) and flags["narr_cause"]):
                raise RealResearchError("Report completeness differs from the frozen cohort.")
            identity = {k: report[k] for k in ("ev_id", "aircraft_key", "source_archive", "source_sha256")}
            if report["ev_id"] in training:
                report_id = _id("report", identity)
                words = Counter(_tokens(" ".join(report[field] for field in FIELDS)))
                recipients = [role for role, terms in ROLES.items() if role == "general" or any(term in words for term in terms)]
                full = {"report_id": report_id, "source": identity, "event_date": training[key[0]]["event_date"],
                        "narratives": {field: report[field] for field in FIELDS},
                        "field_sha256": {field: digest(report[field]) for field in FIELDS},
                        "recipients": recipients, "complete_source_fields_preserved": True}
                relative = "training/" + report_id + ".json"
                files[relative] = _write(directory / relative, full)
                document_frequency.update(words.keys())
                learning.append({"report_id": report_id, "source": identity, "recipients": recipients,
                                 "file": relative, "token_counts": dict(words), "token_count": sum(words.values()),
                                 "field_sha256": full["field_sha256"]})
                for role in recipients:
                    role_reports[role].append(report_id)
            else:
                task_id = _id("task", identity)
                prefix = _candidate_prefix(report["narr_accp"])
                candidate = {"task_id": task_id, "source": identity, "event_date": testing[key[0]]["event_date"],
                             "status": "review_required" if prefix else "no_factual_input_review_required",
                             "candidate_text": prefix, "source_field": "narr_accp" if prefix else None,
                             "source_field_sha256": digest(report["narr_accp"]),
                             "candidate_sha256": digest(prefix), "cause_available": True,
                             "review": {"cause_leakage_checked": False, "outcome_leakage_checked": False,
                                        "timing_checked": False, "approved": False},
                             "limitation": "A source-exact first sentence is a proposal only; it may disclose an outcome and has not been approved for prediction."}
                relative = "candidates/" + task_id + ".json"
                files[relative] = _write(directory / relative, candidate)
                tasks.append({key: candidate[key] for key in ("task_id", "event_date", "status", "candidate_sha256", "cause_available")})
                references.append({"task_id": task_id, "source": identity, "narr_cause": report["narr_cause"],
                                   "cause_sha256": digest(report["narr_cause"])})
        if seen != set(wanted):
            raise RealResearchError("Not all frozen eligible report rows were found.")
        learning.sort(key=lambda row: row["report_id"])
        knowledge = {"method": "source-backed whole-report memory with deterministic term routing and lexical retrieval",
                     "foundation_weights_trained": False, "reports": learning,
                     "document_frequency": dict(document_frequency),
                     "role_states": {role: {"earlier_report_count": 0, "updated_report_count": len(ids),
                                            "report_ids": sorted(ids), "method": "Complete source-report memory added; no verified mechanism inferred."}
                                     for role, ids in role_reports.items()},
                     "limitations": ["Keyword routing and lexical retrieval are engineering choices, not verified specialist understanding.",
                                     "No live agent has read these records during preparation.",
                                     "Retrieval may omit relevant reports; complete selected reports are never truncated."]}
        knowledge["knowledge_sha256"] = digest(knowledge)
        files["knowledge.json"] = _write(directory / "knowledge.json", knowledge)
        files["evaluator/references.json"] = _write(directory / "evaluator/references.json", references)
        files["tasks.json"] = _write(directory / "tasks.json", sorted(tasks, key=lambda row: row["task_id"]))
        manifest = {"schema_version": 1, "package_id": directory.name, "created_at": _now(),
                    "status": "real_source_prepared_review_required", "synthetic": False, "provider_calls": 0,
                    "cohort_sha256": cohort["cohort_sha256"], "sources": cohort["sources"],
                    "counts": {**cohort["counts"], "learning_reports": len(learning), "test_aircraft_tasks": len(tasks),
                               "candidate_factual_prefixes": sum(task["status"] == "review_required" for task in tasks),
                               "approved_test_tasks": 0},
                    "files": files, "knowledge_sha256": knowledge["knowledge_sha256"], "evaluation_ready": False,
                    "numerical_model_status": "unavailable_no_reviewed_real_observation_model",
                    "structured_target_status": "not_admitted",
                    "limitations": cohort["limitations"] + [
                        "NTSB Findings and Events_Sequence are retrospective investigator classifications. Their availability does not prove prediction-time observation timing.",
                        "No physical-state measurement model or reviewed transition probabilities are derived automatically from code frequencies.",
                        "Test tasks require explicit source, timing, cause-leakage and outcome-leakage review.",
                        "A single user's file permissions do not enforce predictor/evaluator process isolation."]}
        manifest["manifest_sha256"] = digest(manifest)
        _write(directory / "manifest.json", manifest)
        return directory
    except Exception:
        # Leave a factual failure receipt instead of advertising a complete package.
        _write(directory / "failure.json", {"status": "preparation_failed", "created_at": _now(),
                                             "reports_processed": len(seen), "provider_calls": 0})
        raise


class RealResearchStore:
    def __init__(self, directory):
        if Path(directory).is_symlink():
            raise RealResearchError("The package directory cannot be a symbolic link.")
        self.directory = Path(directory).resolve()
        self.manifest = _read(self.directory / "manifest.json")
        check = deepcopy(self.manifest)
        expected = check.pop("manifest_sha256", None)
        if not expected or digest(check) != expected:
            raise RealResearchError("The package manifest failed its integrity check.")

    def _source(self, relative):
        if relative not in self.manifest["files"] or Path(relative).is_absolute() or ".." in Path(relative).parts:
            raise RealResearchError("Unknown source record.")
        path = self.directory / relative
        if any(parent.is_symlink() for parent in (path, *path.parents)) or _file_hash(path) != self.manifest["files"][relative]:
            raise RealResearchError("A source record failed its integrity check.")
        return _read(path)

    def summary(self):
        result = {key: deepcopy(self.manifest[key]) for key in
                ("package_id", "status", "synthetic", "provider_calls", "cohort_sha256", "counts",
                 "knowledge_sha256", "evaluation_ready", "numerical_model_status", "limitations")}
        result["counts"]["approved_test_tasks"] = sum(task.get("review_status") == "approved" for task in self.list_tasks())
        return result

    def list_tasks(self):
        tasks = self._source("tasks.json")
        for task in tasks:
            task["review_status"] = "unreviewed"
            if list((self.directory / "reviews" / task["task_id"]).glob("*.json")):
                try:
                    review = self.latest_review(task["task_id"])
                    task["review_status"] = "approved"
                    task["review_sha256"] = review["review_sha256"]
                except RealResearchError:
                    task["review_status"] = "invalid_review"
        return tasks

    def knowledge_summary(self):
        knowledge = self._source("knowledge.json")
        return {"method": knowledge["method"], "foundation_weights_trained": False,
                "knowledge_sha256": knowledge["knowledge_sha256"], "limitations": knowledge["limitations"],
                "role_states": knowledge["role_states"],
                "report_receipts": [{k: row[k] for k in ("report_id", "source", "recipients", "field_sha256")}
                                    for row in knowledge["reports"]]}

    def learning_report(self, report_id):
        _valid_id(report_id, "report")
        return self._source("training/" + report_id + ".json")

    def review_task(self, task_id):
        _valid_id(task_id, "task")
        return self._source("candidates/" + task_id + ".json")

    def approve_task(self, task_id, review):
        """Record the review declaration; source spans prevent invented inputs."""
        candidate = self.review_task(task_id)
        fields = {"reviewer", "start", "end", "cause_leakage_checked", "outcome_leakage_checked", "timing_checked", "timing_basis"}
        if type(review) is not dict or set(review) != fields:
            raise RealResearchError("Review needs source span, reviewer, timing basis and all leakage checks.")
        if any(review[name] is not True for name in ("cause_leakage_checked", "outcome_leakage_checked", "timing_checked")):
            raise RealResearchError("All three review checks must be explicitly affirmed.")
        if any(type(review[name]) is not str or not review[name].strip() for name in ("reviewer", "timing_basis")):
            raise RealResearchError("A reviewer and a stated timing basis are required.")
        start, end, original = review["start"], review["end"], candidate["candidate_text"]
        if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(original) or not original[start:end].strip():
            raise RealResearchError("The approved input must be an exact nonempty span of the candidate source.")
        approved = {"review_id": uuid.uuid4().hex, "task_id": task_id, "created_at": _now(), "review": deepcopy(review),
                    "candidate_sha256": candidate["candidate_sha256"], "source": candidate["source"],
                    "source_field": candidate["source_field"], "observation_text": original[start:end],
                    "source_field_sha256": candidate["source_field_sha256"], "approved": True,
                    "limitation": "Software validates the declaration and source span, not the reviewer's semantic judgement."}
        approved["review_sha256"] = digest(approved)
        _write(self.directory / "reviews" / task_id / (approved["review_id"] + ".json"), approved)
        return approved

    def latest_review(self, task_id):
        _valid_id(task_id, "task")
        paths = list((self.directory / "reviews" / task_id).glob("*.json"))
        if not paths:
            raise RealResearchError("This test task has no approved source/timing/leakage review.")
        reviews = [_read(path) for path in paths]
        review = max(reviews, key=lambda record: (record["created_at"], record["review_id"]))
        check = deepcopy(review); expected = check.pop("review_sha256", None)
        candidate = self.review_task(task_id)
        if digest(check) != expected or review["candidate_sha256"] != candidate["candidate_sha256"] or review.get("approved") is not True:
            raise RealResearchError("The saved review is invalid or no longer matches its source.")
        if review.get("schema_version") == 2:
            from .observation_review import validate_review_source
            validate_review_source(self, review)
        elif "schema_version" in review:
            raise RealResearchError("Unsupported observation review version.")
        return review

    def retrieve(self, observation_text, limit=3, max_characters=150000, *,
                 exclude_event_ids=None, before_event_date=None):
        """Retrieve whole training reports after event/date isolation.

        Event exclusion applies to every aircraft in that event and to the term
        statistics used for ranking. A date cutoff uses the event date only;
        it does not establish when a historical investigation was published.
        """
        if type(limit) is not int or not 1 <= limit <= 20 or type(max_characters) is not int or max_characters <= 0:
            raise RealResearchError("Invalid retrieval bounds.")
        if type(observation_text) is not str:
            raise RealResearchError("The retrieval query must be observation text.")
        if exclude_event_ids is None:
            exclude_event_ids = []
        if type(exclude_event_ids) not in (list, tuple) or any(
                type(value) is not str or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}", value) is None
                for value in exclude_event_ids):
            raise RealResearchError("Invalid excluded event identifiers.")
        excluded = sorted(set(exclude_event_ids))
        excluded_set = set(excluded)

        def valid_date(value):
            if type(value) is not str or re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) is None:
                return False
            try:
                datetime.strptime(value, "%Y-%m-%d")
            except ValueError:
                return False
            return True

        if before_event_date is not None and not valid_date(before_event_date):
            raise RealResearchError("Invalid historical event-date cutoff.")
        knowledge = self._source("knowledge.json")
        eligible, document_frequency, loaded_sources = [], Counter(), {}
        excluded_by_event, excluded_by_date = 0, 0
        for report in knowledge["reports"]:
            event_id = report.get("source", {}).get("ev_id")
            if type(event_id) is not str or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}", event_id) is None:
                raise RealResearchError("A historical report has an invalid event identity.")
            _valid_id(report.get("report_id"), "report")
            if report.get("file") != "training/" + report["report_id"] + ".json":
                raise RealResearchError("Historical retrieval is restricted to training reports.")
            if event_id in excluded_set:
                excluded_by_event += 1
                continue
            if before_event_date is not None:
                # Older prepared indexes omit dates; verify the canonical
                # training record rather than trusting an optional index value.
                source_record = self._source(report["file"])
                if source_record.get("source") != report["source"] or source_record.get("report_id") != report["report_id"]:
                    raise RealResearchError("A historical report differs from its training index.")
                event_date = source_record.get("event_date")
                if not valid_date(event_date):
                    raise RealResearchError("A historical report is missing a valid event date.")
                if event_date >= before_event_date:
                    excluded_by_date += 1
                    continue
                loaded_sources[report["report_id"]] = source_record
            eligible.append(report)
            document_frequency.update(term for term, count in report["token_counts"].items() if count > 0)
        if not eligible:
            raise RealResearchError("No historical report remains after event/date exclusions; no history was fabricated.")
        query = Counter(_tokens(observation_text)); total = len(eligible)
        ranked = []
        for report in eligible:
            score = sum(count * math.log1p(total / (1 + document_frequency.get(term, 0)))
                        * report["token_counts"].get(term, 0) / max(1, report["token_count"])
                        for term, count in query.items())
            if score > 0:
                ranked.append((-score, report["report_id"], report))
        if not ranked:
            raise RealResearchError("No historical report matched the approved observation; no history was fabricated.")
        reports, receipts, used, skipped_capacity = [], [], 0, 0
        for negative, report_id, index in sorted(ranked)[:limit]:
            report = loaded_sources.get(report_id) or self._source(index["file"])
            if report.get("source") != index["source"] or report.get("report_id") != report_id:
                raise RealResearchError("A historical report differs from its training index.")
            text = "\n\n".join(field + ":\n" + report["narratives"][field] for field in FIELDS)
            if used + len(text) > max_characters:
                skipped_capacity += 1
                continue
            used += len(text); reports.append(text)
            receipts.append({"report_id": report_id, "source": report["source"], "score": -negative,
                             "event_date": report.get("event_date"), "characters": len(text),
                             "whole_report": True, "field_sha256": report["field_sha256"]})
        if not reports:
            raise RealResearchError("Matching complete reports exceed capacity; no report was truncated.")
        return {"historical_reports": reports, "receipts": receipts, "knowledge_sha256": knowledge["knowledge_sha256"],
                "selection_method": "deterministic term-weighted retrieval from the training partition only",
                "excluded_event_ids": excluded, "before_event_date": before_event_date,
                "cohort_sha256": self.manifest["cohort_sha256"],
                "chronology_basis": "Event dates only; report publication or observation availability dates are not established.",
                "candidate_counts": {"indexed_reports": len(knowledge["reports"]), "eligible_reports": total,
                                     "excluded_event_reports": excluded_by_event, "excluded_date_reports": excluded_by_date,
                                     "matching_reports": len(ranked), "returned_reports": len(reports),
                                     "capacity_skipped_reports": skipped_capacity},
                "filtered_pool_sha256": digest({"reports": [r["report_id"] for r in eligible],
                                                "document_frequency": dict(document_frequency),
                                                "excluded_event_ids": excluded, "before_event_date": before_event_date,
                                                "cohort_sha256": self.manifest["cohort_sha256"],
                                                "knowledge_sha256": knowledge["knowledge_sha256"]})}

    def run_pair(self, task_id, runner, shared_references, *, history_limit=3, execution_settings=None):
        """Execute two arms using an explicitly injected, authorized runner.

        runner(request_dict) must honor shared references/settings and return a
        JSON-serializable result. No default provider is instantiated here.
        """
        if not callable(runner) or type(shared_references) is not list or not shared_references:
            raise RealResearchError("An explicit runner and shared engineering references are required.")
        review = self.latest_review(task_id)
        retrieval = self.retrieve(review["observation_text"], history_limit)
        run_id = uuid.uuid4().hex
        directory = self.directory / "runs" / run_id
        record = {"run_id": run_id, "task_id": task_id, "created_at": _now(), "status": "running",
                  "review": review, "knowledge_sha256": self.manifest["knowledge_sha256"],
                  "shared_references": deepcopy(shared_references), "execution_settings": deepcopy(execution_settings or {}),
                  "history_selection": retrieval["receipts"], "arms": {}, "evaluation_status": "not_started"}
        _write(directory / "request.json", record)
        for arm in ARMS:
            request = {"condition": arm, "mode": "live", "narrative": review["observation_text"],
                       "historical_reports": [] if arm == "without_history" else retrieval["historical_reports"],
                       "shared_references": deepcopy(shared_references), "execution_settings": deepcopy(execution_settings or {}),
                       "knowledge_sha256": None if arm == "without_history" else retrieval["knowledge_sha256"]}
            try:
                result = runner(deepcopy(request))
                _json_bytes(result)
                status = "completed" if isinstance(result, dict) and result.get("status") == "completed" else "failed"
                arm_record = {"status": status, "result": result, "request_sha256": digest(request)}
            except Exception as problem:
                arm_record = {"status": "failed", "error_type": type(problem).__name__,
                              "error": "The injected runner failed; no replacement result was generated.", "request_sha256": digest(request)}
            _write(directory / (arm + ".json"), arm_record)
            record["arms"][arm] = arm_record
        record["status"] = "completed" if all(record["arms"][arm]["status"] == "completed" for arm in ARMS) else "failed"
        record["completed_at"] = _now()
        _write(directory / "predictions.json", record)
        if record["status"] == "completed":
            _write(directory / "prediction_lock.json", {"run_id": run_id, "task_id": task_id,
                     "predictions_sha256": _file_hash(directory / "predictions.json"), "locked_at": _now()})
        return record

    def evaluate_pair(self, run_id, scorer):
        """Only this evaluation method reads the cause store, after a lock."""
        if type(run_id) is not str or not re.fullmatch(r"[a-f0-9]{32}", run_id) or not callable(scorer):
            raise RealResearchError("A saved run and explicit evaluation method are required.")
        directory = self.directory / "runs" / run_id
        lock = _read(directory / "prediction_lock.json")
        record = _read(directory / "predictions.json")
        if lock.get("predictions_sha256") != _file_hash(directory / "predictions.json") or record.get("status") != "completed":
            raise RealResearchError("Both predictions must be complete, unchanged and locked before evaluation.")
        if (directory / "evaluation.json").exists():
            raise RealResearchError("This saved pair already has an evaluation; it cannot be overwritten.")
        attempt = uuid.uuid4().hex
        _write(directory / "evaluation_attempts" / (attempt + ".json"), {"run_id": run_id, "task_id": record["task_id"],
                 "predictions_sha256": lock["predictions_sha256"], "opened_at": _now()})
        reference = next((r for r in self._source("evaluator/references.json") if r["task_id"] == record["task_id"]), None)
        if reference is None:
            raise RealResearchError("The evaluator reference is unavailable.")
        try:
            scores = scorer(deepcopy(record["arms"]), deepcopy(reference))
            _json_bytes(scores)
        except Exception as problem:
            _write(directory / "evaluation_attempts" / (attempt + "-failure.json"), {
                "status": "failed", "error_type": type(problem).__name__,
                "reason": "Evaluation callback failed; no scores were reconstructed."})
            raise RealResearchError("Evaluation failed; the attempt was saved separately.") from None
        result = {"run_id": run_id, "task_id": record["task_id"], "created_at": _now(),
                  "prediction_lock_sha256": digest(lock), "reference_sha256": reference["cause_sha256"],
                  "scores": scores, "limitation": "Scoring validity depends on the explicitly supplied evaluation method."}
        _write(directory / "evaluation.json", result)
        return result

    def pilot_plan(self, task_ids, *, input_tokens_per_arm=None, output_tokens_per_arm=None,
                   input_price_per_million=None, output_price_per_million=None):
        """A bounded plan, not an authorization or automatic paid execution."""
        if type(task_ids) is not list or not 1 <= len(task_ids) <= 10 or len(set(task_ids)) != len(task_ids):
            raise RealResearchError("A pilot plan requires one to ten distinct reviewed tasks.")
        for task in task_ids:
            self.latest_review(task)
        values = (input_tokens_per_arm, output_tokens_per_arm, input_price_per_million, output_price_per_million)
        if any(value is not None and (type(value) not in (int, float) or not math.isfinite(value) or value < 0) for value in values):
            raise RealResearchError("Token estimates and supplied prices must be finite and nonnegative.")
        estimate = (len(task_ids) * 2 * (input_tokens_per_arm * input_price_per_million + output_tokens_per_arm * output_price_per_million) / 1_000_000
                    if all(value is not None for value in values) else None)
        return {"task_ids": task_ids, "cases": len(task_ids), "paired_arms": len(task_ids) * 2,
                "estimated_currency_units": estimate, "price_status": "supplied_estimate" if estimate is not None else "rates_and_token_estimates_required",
                "execution_started": False, "limitation": "Use summed per-stage token/cost estimates for the whole arm; measured usage must replace estimates after the pilot."}

    def get_run(self, run_id):
        if type(run_id) is not str or re.fullmatch(r"[a-f0-9]{32}", run_id) is None:
            raise RealResearchError("Invalid run identifier.")
        directory = self.directory / "runs" / run_id
        record = _read(directory / "predictions.json")
        if record.get("run_id") != run_id:
            raise RealResearchError("Saved run identity mismatch.")
        if record.get("status") == "completed":
            lock = _read(directory / "prediction_lock.json")
            if lock.get("predictions_sha256") != _file_hash(directory / "predictions.json"):
                raise RealResearchError("Saved predictions differ from their lock.")
        return record

    def list_runs(self):
        records = []
        for directory in (self.directory / "runs").glob("*"):
            if re.fullmatch(r"[a-f0-9]{32}", directory.name) is None:
                continue
            try:
                record = self.get_run(directory.name)
                records.append({key: record[key] for key in ("run_id", "task_id", "status", "created_at")})
            except RealResearchError:
                records.append({"run_id": directory.name, "status": "unavailable", "created_at": ""})
        return sorted(records, key=lambda row: row["created_at"], reverse=True)


def list_packages(root=None):
    base = Path(root) if root else ROOT / "runtime" / "real_research"
    results = []
    for directory in base.glob("*"):
        if not directory.is_dir() or not re.fullmatch(r"[a-f0-9]{32}", directory.name):
            continue
        try:
            results.append(RealResearchStore(directory).summary())
        except (RealResearchError, OSError):
            results.append({"package_id": directory.name, "status": "unavailable"})
    return results
