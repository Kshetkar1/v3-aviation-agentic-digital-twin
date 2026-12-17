"""Explicit cross-study references to existing historical-learning lineages.

Bindings never copy notebooks or reports and never invoke learning. The source
store retains ownership, execution locks, progress, versions and all receipts.
"""
from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import tempfile

from .model_contracts import digest
from .real_learning import _model, _roles
from .study_learning import METHOD


class LearningReuseError(ValueError):
    pass


def _require(ok, message):
    if not ok:
        raise LearningReuseError(message)


def _hash(value):
    return type(value) is str and re.fullmatch(r"[a-f0-9]{64}", value) is not None


def _safe(path):
    path = Path(path).absolute()
    _require(not any(p.is_symlink() for p in (path, *path.parents)), "Learning lineage storage cannot use symbolic links.")
    return path


def _verified(value, key):
    _require(type(value) is dict and _hash(value.get(key))
             and value[key] == digest({k: v for k, v in value.items() if k != key}),
             "A learning lineage dependency failed its integrity check.")


def _compatible(target_study, learning, plan_id):
    """Use source-store validation and full target membership, not a UI subset."""
    _verified(target_study, "config_sha256")
    plan = learning._plan(plan_id)
    _require(plan["method"] == METHOD and plan["roles"] == _roles(plan["roles"])
             and plan["model_identity"] == _model(plan["model_identity"]),
             "The source learning method, roster or model identity is invalid.")
    keys = ("package_id", "manifest_sha256", "cohort_sha256", "knowledge_sha256")
    _require(plan["dataset"] == {k: target_study["dataset"][k] for k in keys},
             "Historical learning can only be reused with the same frozen source package and cohort.")
    source_study = learning.studies.get(plan["study_id"])
    _verified(source_study, "config_sha256")
    _require(source_study["config_sha256"] == plan["study_config_sha256"], "The source study configuration changed.")
    _, inventory, target_test_ids = learning._inventory(target_study)
    by_id = {r["report_id"]: r for r in inventory}
    cohort = learning._cohort(target_study)
    dates = {(r["ev_id"], str(r["aircraft_key"])): r["event_date"] for r in cohort["eligible_rows"]}
    _require(target_test_ids <= set(plan["excluded_event_ids"]),
             "The source learning plan does not exclude every target test event.")
    ids = [r["report_id"] for r in plan["reports"]]
    _require(len(ids) == len(set(ids)) == plan["report_count"], "The source report order contains duplicates or missing records.")
    _require([r["event_date"] for r in plan["reports"]] == sorted(r["event_date"] for r in plan["reports"]),
             "The source learning order is not chronological.")
    for entry in plan["reports"]:
        row = by_id.get(entry["report_id"])
        _require(row is not None and all(entry[k] == row[k] for k in ("source", "recipients", "field_sha256"))
                 and entry["event_date"] == dates.get((entry["source"]["ev_id"], str(entry["source"]["aircraft_key"]))),
                 "A source learning report differs from the target's frozen training inventory.")
        _require(entry["source"]["ev_id"] not in target_test_ids
                 and entry["source"]["ev_id"] not in plan["excluded_event_ids"],
                 "Historical learning overlaps a target test or excluded event.")
    return plan


def _version(learning, plan, version_id):
    """Verify exact original ancestry and its frozen ordered report prefix."""
    if version_id is None:
        return None
    _require(_hash(version_id), "Invalid starting knowledge version.")
    current = learning._knowledge(plan, version_id)
    selected = current
    seen = set()
    roles = {r["id"] for r in plan["roles"]}
    while current is not None:
        identity = current["version_id"]
        _require(identity not in seen, "The source notebook ancestry contains a cycle.")
        seen.add(identity)
        ids = current.get("processed_report_ids")
        _require(type(ids) is list and 0 < len(ids) <= plan["report_count"]
                 and ids == [r["report_id"] for r in plan["reports"][:len(ids)]]
                 and current.get("plan_id") == plan["plan_id"]
                 and current.get("plan_sha256") == plan["plan_sha256"]
                 and current.get("model_identity") == plan["model_identity"]
                 and set(current.get("role_states", {})) == roles,
                 "The original notebook does not match this plan, model, roster or exact prefix.")
        entry = plan["reports"][len(ids) - 1]
        receipt = current.get("report_receipt", {})
        _require(all(receipt.get(k) == entry[k] for k in ("report_id", "source", "field_sha256")),
                 "The notebook's last report provenance differs.")
        parent = learning._knowledge(plan, current.get("parent_version_id"))
        _require((parent is None and len(ids) == 1)
                 or (parent is not None and parent.get("processed_report_ids") == ids[:-1]),
                 "The original notebook ancestry skips or repeats a report.")
        current = parent
    return selected


def _descends(learning, plan, latest, anchor):
    if anchor is None:
        return True
    current = latest
    while current is not None:
        if current["version_id"] == anchor:
            return True
        current = learning._knowledge(plan, current["parent_version_id"])
    return False


class LearningReuseStore:
    def __init__(self, root):
        self.root = _safe(root)

    def _path(self, identity):
        _require(_hash(identity), "Invalid learning reuse identity.")
        return _safe(self.root / (identity + ".json"))

    def _read(self, identity):
        path = self._path(identity)
        _require(path.is_file() and path.stat().st_size <= 1_000_000, "The learning reuse binding is unavailable or too large.")
        try:
            value = json.loads(path.read_text(), parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
        except (ValueError, UnicodeError):
            raise LearningReuseError("The learning reuse binding is unreadable.") from None
        _verified(value, "sha256")
        _require(value["sha256"] == identity, "The learning reuse filename and content differ.")
        return value

    def _write(self, value):
        path = self._path(value["sha256"])
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        data = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()
        _require(len(data) <= 1_000_000, "Learning reuse binding exceeds capacity.")
        fd, temporary = tempfile.mkstemp(dir=self.root, prefix=".reuse-")
        try:
            with os.fdopen(fd, "wb") as stream:
                os.fchmod(stream.fileno(), 0o600); stream.write(data); stream.flush(); os.fsync(stream.fileno())
            try:
                os.link(temporary, path)
            except FileExistsError:
                _require(self._read(value["sha256"]) == value, "An immutable learning reuse binding already differs.")
        finally:
            Path(temporary).unlink(missing_ok=True)

    @staticmethod
    def _identity(target, plan):
        return {"target_study_id": target["study_id"], "target_study_config_sha256": target["config_sha256"],
                "source_study_id": plan["study_id"], "source_study_config_sha256": plan["study_config_sha256"],
                "source_plan_id": plan["plan_id"], "source_plan_sha256": plan["plan_sha256"],
                "dataset": deepcopy(plan["dataset"]), "roles_sha256": digest(plan["roles"]),
                "model_identity": deepcopy(plan["model_identity"]), "method": plan["method"],
                "ordered_reports_sha256": digest(plan["reports"]),
                "excluded_event_ids_sha256": digest(plan["excluded_event_ids"])}

    def create(self, target_study, learning_store, *, source_plan_id, mode, starting_version_id):
        _require(type(mode) is str and mode in {"frozen_snapshot", "continuation"},
                 "Choose frozen_snapshot or continuation explicitly.")
        with learning_store._lock(source_plan_id):
            plan = _compatible(target_study, learning_store, source_plan_id)
            state = learning_store._state(plan)
            latest = _version(learning_store, plan, state["latest_version_id"])
            _require(state["completed_reports"] == (len(latest["processed_report_ids"]) if latest else 0),
                     "The source progress and notebook prefix disagree.")
            starting = _version(learning_store, plan, starting_version_id)
            _require(_descends(learning_store, plan, latest, starting_version_id),
                     "The selected snapshot is not an ancestor of the current source plan.")
            if mode == "frozen_snapshot":
                _require(starting is not None, "Frozen reuse needs an existing nonempty learning snapshot.")
            else:
                _require(state["status"] in {"ready", "completed_batch", "learning_complete"}
                         and not state["resume_required"] and not learning_store._unconfirmed(plan),
                         "Resolve the source plan's active, failed or uncertain operation before reusing continuation.")
                _require(starting_version_id == state["latest_version_id"], "Continuation must start at the current exact source checkpoint.")
            value = {"schema_version": 1, "kind": "explicit_learning_reuse", **self._identity(target_study, plan),
                     "mode": mode, "starting_version_id": starting_version_id,
                     "starting_completed_reports": len(starting["processed_report_ids"]) if starting else 0,
                     "starting_processed_report_ids_sha256": digest(starting["processed_report_ids"] if starting else []),
                     "created_at": datetime.now(timezone.utc).isoformat(), "copies_learning": False,
                     "provider_calls": 0, "limitation": "Explicit reference to original evidence and checkpoints; no new training, numerical approval or accuracy claim."}
            value["sha256"] = digest(value)
            self._write(value)
            return deepcopy(value)

    def resolve(self, identity, target_study, learning_store):
        value = self._read(identity)
        with learning_store._lock(value["source_plan_id"]):
            plan = _compatible(target_study, learning_store, value["source_plan_id"])
            expected = self._identity(target_study, plan)
            keys = {"schema_version", "kind", *expected, "mode", "starting_version_id", "starting_completed_reports",
                    "starting_processed_report_ids_sha256", "created_at", "copies_learning", "provider_calls", "limitation", "sha256"}
            _require(set(value) == keys and value["schema_version"] == 1 and value["kind"] == "explicit_learning_reuse"
                     and value["mode"] in {"frozen_snapshot", "continuation"}
                     and value["copies_learning"] is False and value["provider_calls"] == 0
                     and all(value[k] == v for k, v in expected.items()),
                     "The learning reuse binding differs from its target, original plan or frozen method.")
            starting = _version(learning_store, plan, value["starting_version_id"])
            _require(value["starting_completed_reports"] == (len(starting["processed_report_ids"]) if starting else 0)
                     and value["starting_processed_report_ids_sha256"] == digest(starting["processed_report_ids"] if starting else []),
                     "The pinned learning prefix differs.")
            state = learning_store._state(plan)
            # Within this locked resolution the pinned chain has already been
            # fully validated. Reuse it only for the identical content identity;
            # a later resolve starts fresh, and a distinct latest chain still
            # gets its own complete validation.
            latest = (starting if state["latest_version_id"] == value["starting_version_id"]
                      else _version(learning_store, plan, state["latest_version_id"]))
            _require(state["completed_reports"] == (len(latest["processed_report_ids"]) if latest else 0)
                     and _descends(learning_store, plan, latest, value["starting_version_id"]),
                     "Current learning no longer descends from the explicitly selected checkpoint.")
            if value["mode"] == "frozen_snapshot":
                _require(starting is not None, "A frozen snapshot cannot be empty.")
                knowledge = starting
            else:
                _require(state["status"] in {"ready", "completed_batch", "learning_complete"}
                         and not state["resume_required"] and not learning_store._unconfirmed(plan),
                         "The reused continuation has an active, failed or uncertain operation.")
                knowledge = latest
            return {"binding": deepcopy(value), "plan": deepcopy(plan), "knowledge": deepcopy(knowledge), "progress": deepcopy(state)}

    def get(self, identity, target_study, learning_store):
        return self.resolve(identity, target_study, learning_store)["binding"]

    def list_records(self, target_study_id):
        """Safe saved-link metadata; get/resolve must still validate current inputs."""
        result = []
        for path in sorted(self.root.glob("*.json")):
            if not _hash(path.stem):
                continue
            value = self._read(path.stem)
            if value.get("target_study_id") != target_study_id:
                continue
            _require(value.get("kind") == "explicit_learning_reuse"
                     and value.get("mode") in {"frozen_snapshot", "continuation"},
                     "Invalid saved learning reuse metadata.")
            result.append({key: deepcopy(value[key]) for key in
                ("sha256", "source_plan_id", "source_study_id", "target_study_id", "mode",
                 "starting_version_id", "starting_completed_reports", "created_at")})
        return result

    def candidates(self, target_study, learning_store):
        """Metadata only: no notebook, report narrative or source identifiers returned."""
        result = []
        for path in sorted(learning_store.root.glob("*/plan.json")):
            plan_id = path.parent.name
            if re.fullmatch(r"[a-f0-9]{32}", plan_id) is None:
                continue
            try:
                plan = _compatible(target_study, learning_store, plan_id)
                state = learning_store._state(plan)
                result.append({"source_plan_id": plan_id, "source_study_id": plan["study_id"],
                    "source_plan_sha256": plan["plan_sha256"], "model_identity": deepcopy(plan["model_identity"]),
                    "method": plan["method"], "roles_sha256": digest(plan["roles"]), "role_count": len(plan["roles"]),
                    "report_count": plan["report_count"], "completed_reports": state["completed_reports"],
                    "latest_version_id": state["latest_version_id"], "status": state["status"],
                    "continuation_available": state["status"] in {"ready", "completed_batch", "learning_complete"}
                        and not state["resume_required"] and not learning_store._unconfirmed(plan),
                    "requires_explicit_binding": True})
            except (ValueError, OSError, KeyError):
                continue
        return result
