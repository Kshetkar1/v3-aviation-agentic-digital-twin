"""Read-only admission of saved historical knowledge for one development case.

Only a source-verified completed version can be reused. No provider, retrieval,
or answer-key access occurs here. Histories and their generated notes are never
returned for the without-history condition.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import date
import json
from pathlib import Path
import re

from .real_cohort import digest
from .costs import safe_cost_summary
from .real_learning import RealLearningError, arm_context, load_version
from .real_pilot import RealPilotError, RealPilotStore
from .real_research import RealResearchError, RealResearchStore


ROOT = Path(__file__).resolve().parents[1]


class PilotContextError(ValueError):
    pass


def _require(condition, message):
    if not condition:
        raise PilotContextError(message)


def _safe(path):
    result = Path(path).absolute()
    _require(not any(part.is_symlink() for part in (result, *result.parents)),
             "Saved pilot knowledge cannot use symbolic links.")
    return result


def _case_id(value):
    _require(type(value) is str and len(value) <= 100
             and re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", value), "Invalid development case.")


def _version_id(value):
    _require(type(value) is str and re.fullmatch(r"[a-f0-9]{64}", value), "Invalid historical knowledge version.")


def _read(path):
    path = _safe(path)
    try:
        _require(path.stat().st_size <= 8 * 1024 * 1024, "The pilot learning plan exceeds capacity.")
        value = json.loads(path.read_text())
    except (OSError, UnicodeError, ValueError):
        raise PilotContextError("The saved pilot learning plan is unavailable or invalid.") from None
    _require(type(value) is dict, "The saved pilot learning plan is invalid.")
    return value


class PilotLearningContext:
    def __init__(self, pilot_store=None, package_root=None, learning_root=None, plans_root=None):
        self.package_root = _safe(package_root if package_root is not None else ROOT / "runtime" / "real_research")
        self.learning_root = _safe(learning_root if learning_root is not None else ROOT / "runtime" / "real_learning")
        self.plans_root = _safe(plans_root if plans_root is not None else ROOT / "runtime" / "real_pilot" / "learning")
        self.pilot_store = pilot_store if pilot_store is not None else RealPilotStore(package_root=self.package_root)

    @staticmethod
    def control_context():
        """No version or source record is needed for the no-history arm."""
        return arm_context(None, "without_history")

    def load_context(self, case_id, version_id):
        _case_id(case_id); _version_id(version_id)
        try:
            case = self.pilot_store.get_case(case_id)
            _require(case.get("case_id") == case_id and case.get("development_only") is True
                     and type(case.get("contract_sha256")) is str
                     and re.fullmatch(r"[a-f0-9]{64}", case["contract_sha256"]),
                     "The development case contract is invalid.")
            plan = _read(self.plans_root / case_id / (version_id + ".json"))
            _require(plan.get("case_id") == case_id and plan.get("version_id") == version_id
                     and plan.get("contract_sha256") == case.get("contract_sha256")
                     and plan.get("execute") is True,
                     "The learning plan does not belong to the current case contract.")
            execution = plan.get("execution")
            _require(type(execution) is dict and execution.get("status") == "completed"
                     and execution.get("version_id") == version_id,
                     "The pilot learning attempt is not complete.")
            stage_id = plan.get("stage_id")
            _require(type(stage_id) is str and any(stage_id == stage.get("stage_id", stage.get("id"))
                     for stage in case.get("stages", [])), "The learning plan uses an unknown evidence stage.")
            packet = self.pilot_store.stage_input(case_id, stage_id)
            _require(packet.get("case_id") == case_id
                     and type(packet.get("narrative")) is str and packet["narrative"].strip()
                     and packet.get("provenance", {}).get("contract_sha256") == case["contract_sha256"]
                     and plan.get("observation_sha256") == digest(packet.get("narrative")),
                     "The learning plan no longer matches its reviewed observation.")
            package_id = packet.get("provenance", {}).get("package_id")
            _require(type(package_id) is str and re.fullmatch(r"[a-f0-9]{32}", package_id),
                     "The pilot source package is invalid.")
            retrieval = plan.get("retrieval")
            receipts = retrieval.get("receipts") if type(retrieval) is dict else None
            _require(type(receipts) is list and receipts and all(type(receipt) is dict for receipt in receipts),
                     "The pilot learning plan has no complete historical source receipts.")
            report_ids = [receipt.get("report_id") for receipt in receipts]
            _require(all(type(value) is str for value in report_ids) and len(report_ids) == len(set(report_ids)),
                     "The pilot learning plan contains invalid or duplicate sources.")
            store = RealResearchStore(self.package_root / package_id)
            reports = [store.learning_report(report_id) for report_id in report_ids]
            version = load_version(version_id, reports, root=self.learning_root)
            source_receipts = {source["report_id"]: source["receipt"] for source in version["sources"]}
            _require(set(source_receipts) == set(report_ids)
                     and all(source_receipts[receipt["report_id"]] == receipt for receipt in receipts),
                     "The pilot learning plan differs from the saved source receipts.")
            event_id = case.get("source", {}).get("ev_id")
            exclusions = version.get("excluded_event_ids")
            expected_exclusions = case.get("excluded_history_event_ids", [])
            _require(type(exclusions) is list and event_id in exclusions
                     and set(expected_exclusions) <= set(exclusions),
                     "The saved knowledge does not exclude this development event.")
            cutoff = case.get("event_date")
            _require(type(cutoff) is str and version.get("before_date") == cutoff,
                     "The saved historical cutoff does not match the current case.")
            try:
                cutoff_date = date.fromisoformat(cutoff)
                safe_sources = all(report["source"]["ev_id"] not in set(exclusions)
                                   and date.fromisoformat(report["event_date"]) < cutoff_date for report in reports)
            except (ValueError, KeyError, TypeError):
                safe_sources = False
            _require(safe_sources, "A saved historical source violates the event or date exclusion.")
            context = arm_context(version, "with_history")
            summary = self._summary(case, version)
            summary["cost_summary"] = self._learning_cost(plan, version)
            return {"case_id": case_id, "version_id": version_id, "arm_context": context,
                    "knowledge": self._knowledge_view(version), "summary": summary}
        except (RealLearningError, RealPilotError, RealResearchError):
            raise PilotContextError("Saved historical knowledge failed source, case, or version verification.") from None

    @staticmethod
    def _billing_metadata(record):
        """Whitelist pricing inputs so prompt, answer and arbitrary fields cannot leak."""
        result = {}
        if type(record) is not dict:
            return result
        for key in ("model", "scripted"):
            if key in record:
                result[key] = deepcopy(record[key])
        for key, allowed in (("service_tier", {"standard", "default"}), ("speed", {"standard", "default"}),
                             ("inference_geo", {"global"})):
            value = record.get(key)
            if value is not None:
                result[key] = value if type(value) is str and value in allowed else "unrecognized"
        if record.get("tools"):
            result["tools"] = [{"type": "unpriced"}]
        usage = record.get("usage")
        if type(usage) is dict:
            allowed = {"input_tokens", "output_tokens", "total_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"}
            safe_usage = {key: value if type(value) is int and 0 <= value <= 10**12 else None
                          for key, value in usage.items() if key in allowed}
            for key, keys in (("input_tokens_details", {"cached_tokens", "cache_write_tokens", "audio_tokens", "image_tokens", "video_tokens"}),
                              ("output_tokens_details", {"reasoning_tokens", "audio_tokens", "image_tokens", "video_tokens"}),
                              ("cache_creation", {"ephemeral_5m_input_tokens", "ephemeral_1h_input_tokens"})):
                value = usage.get(key)
                if type(value) is dict:
                    safe_usage[key] = {name: count if type(count) is int and 0 <= count <= 10**12 else None
                                       for name, count in value.items() if name in keys}
                    if key == "input_tokens_details" and type(value.get("cache_write_tokens_details")) is dict:
                        safe_usage[key]["cache_write_tokens_details"] = {
                            name: count if type(count) is int and 0 <= count <= 10**12 else None
                            for name, count in value["cache_write_tokens_details"].items()
                            if name in {"ttl_30m_tokens", "ttl_12h_tokens"}}
            for key in ("service_tier", "speed", "inference_geo"):
                if usage.get(key) is not None:
                    safe_usage[key] = PilotLearningContext._billing_metadata({key: usage[key]})[key]
            if usage.get("server_tool_use"):
                safe_usage["server_tool_use"] = {"unpriced": 1}
            result["usage"] = safe_usage
        return result

    def _learning_cost(self, plan, version):
        """Price the original learning calls; reuse itself makes no new calls."""
        unknown = lambda: safe_cost_summary({"mode": "live", "events": []})
        execution = plan.get("execution", {})
        attempt_id = execution.get("attempt_id")
        if type(attempt_id) is not str or re.fullmatch(r"[a-f0-9]{32}", attempt_id) is None:
            return unknown()
        directory = _safe(self.learning_root / "attempts" / attempt_id)
        try:
            completion = _read(directory / "completion.json")
            request = _read(directory / "request.json")
            _require(completion == execution and completion.get("version_id") == version["version_id"]
                     and request.get("attempt_id") == attempt_id
                     and all(request.get(key) == version.get(key) for key in
                             ("model_identity", "prompt_version", "prompt_sha256", "sources", "roles", "excluded_event_ids", "before_date")),
                     "Learning cost receipts do not match the selected knowledge version.")
            roles = completion.get("completed_roles")
            _require(type(roles) is list and len(roles) == len(set(roles))
                     and all(type(role) is str and role in version["model_receipts"] for role in roles)
                     and set(roles) == set(version["model_receipts"])
                     and completion.get("calls_attempted") == len(roles),
                     "Learning cost receipts have an incomplete role inventory.")
        except (PilotContextError, OSError, TypeError, ValueError):
            return unknown()
        events = []
        for role in roles:
            event = {"id": "historical-learning-" + role, "stage": "historical_learning",
                     "actor": version["model_identity"]["actor"], "provider": version["model_identity"]["provider"],
                     "status": "completed", "request": {"model": version["model_identity"]["model_id"]}, "response": {}}
            try:
                packet = _read(directory / (role + "-response.json"))
                response, data = packet.get("response"), packet.get("data")
                expected = version["model_receipts"][role]
                expected_notes = [{key: note[key] for key in ("text", "report_id", "quote")}
                                  for note in version["role_states"][role]["after"]["notes"]]
                _require(type(response) is dict and response.get("model") == expected["served_model"]
                         and (response.get("scripted") is True) == expected["scripted"]
                         and type(data) is dict and data.get("notes") == expected_notes
                         and data.get("limitations") == version["role_states"][role]["limitations"],
                         "Learning cost response does not match the saved notes.")
                event["request"] = self._billing_metadata(packet.get("request"))
                event["response"] = self._billing_metadata(response)
            except (PilotContextError, KeyError, OSError, TypeError, ValueError):
                # Retain a known attempted call with unknown usage, not a zero charge.
                pass
            events.append(event)
        result = safe_cost_summary({"mode": "live", "events": events})
        result["scope"] = "Original historical-learning calls; separate from later analysis runs. Reopening this knowledge makes no new provider calls."
        return result

    @staticmethod
    def _knowledge_view(version):
        """A display projection of the verified version, without raw receipts."""
        result = {key: deepcopy(version[key]) for key in (
            "version_id", "status", "method", "learning_effect", "model_identity", "model_receipts",
            "prompt_version", "prompt_sha256", "roles", "role_states", "excluded_event_ids", "before_date",
            "foundation_weights_trained", "limitations")}
        result["sources"] = [{key: deepcopy(source[key]) for key in
                              ("report_id", "source", "event_date", "field_sha256", "report_sha256")}
                             for source in version["sources"]]
        result["projection"] = "display_metadata_and_notes_of_a_verified_saved_version"
        return result

    @staticmethod
    def _summary(case, version):
        roles = version["role_states"]
        changes = [{"role": role, "status": state["status"],
                    "before_note_count": state["before"]["note_count"],
                    "after_note_count": state["after"]["note_count"],
                    "historical_report_count": len(state["after"]["report_ids"])}
                   for role, state in sorted(roles.items())]
        return {"case_id": case["case_id"], "version_id": version["version_id"],
                "status": "verified_saved_learning", "learning_effect": version["learning_effect"],
                "label": "Saved historical notes · " + case["label"],
                "source_report_ids": [source["report_id"] for source in version["sources"]],
                "source_report_count": len(version["sources"]),
                "model_identity": deepcopy(version["model_identity"]),
                "roles_with_notes": sum(change["after_note_count"] > 0 for change in changes),
                "role_changes": changes, "before_date": version["before_date"],
                "excluded_event_ids": deepcopy(version["excluded_event_ids"]),
                "foundation_weights_trained": False, "provider_calls_on_reuse": 0,
                "limitations": deepcopy(version["limitations"]) + [
                    "Earlier accident dates do not establish when historical reports were published.",
                    "Saved notes remain model-produced historical interpretations, not current observations or a calibrated causal model."]}

    def list_versions(self, case_id):
        """Validate candidates and expose only metadata, never report text/notes."""
        _case_id(case_id)
        self.pilot_store.get_case(case_id)
        directory = _safe(self.plans_root / case_id)
        if not directory.exists():
            return []
        _require(directory.is_dir(), "Pilot learning plans are unavailable.")
        summaries = []
        for path in sorted(directory.glob("*.json")):
            if re.fullmatch(r"[a-f0-9]{64}", path.stem) is None:
                continue
            try:
                summaries.append(self.load_context(case_id, path.stem)["summary"])
            except (PilotContextError, RealPilotError, OSError, TypeError, KeyError, ValueError):
                summaries.append({"case_id": case_id, "version_id": path.stem,
                                  "status": "unavailable", "label": "Saved historical notes unavailable",
                                  "reason": "The saved plan, source reports, or knowledge version could not be verified."})
        return summaries
