"""Metadata-only chronological membership and explicit exposure disposition.

No narrative, reference answer, SQLite source, or earlier frozen split is read
or rewritten. A candidate manifest is not permission to run the final study.
"""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
import csv
from datetime import date
from hashlib import sha256
import json
from pathlib import Path

from .real_cohort import digest


class ChronologicalCohortError(ValueError):
    pass


def _require(test, message):
    if not test:
        raise ChronologicalCohortError(message)


def _text(value, limit=500):
    return type(value) is str and 0 < len(value.strip()) <= limit


def _seal(value):
    return {**value, "manifest_sha256": digest(value)}


def _check(manifest):
    _require(type(manifest) is dict, "Invalid membership manifest.")
    copy = deepcopy(manifest); expected = copy.pop("manifest_sha256", None)
    _require(expected == digest(copy), "Membership manifest failed its integrity check.")


def create_candidate(rows, source_receipt, exposure_records=()):
    """Use metadata already checked against the stated narrative-presence rule.

    Rows contain event_id, aircraft_key, event_date, and an eligibility boolean;
    a source audit, not this routine, establishes narrative field presence.
    """
    _require(type(rows) is list and rows and type(source_receipt) is dict
             and set(source_receipt) == {"metadata_sha256", "eligibility_rule", "scope_label"}
             and all(_text(v, 2000) for v in source_receipt.values()), "Metadata and a source receipt are required.")
    groups = {}
    seen = set()
    for row in rows:
        _require(type(row) is dict and set(row) == {"event_id", "aircraft_key", "event_date", "eligible"}
                 and all(_text(row[k], 160) for k in ("event_id", "aircraft_key", "event_date"))
                 and type(row["eligible"]) is bool, "Only event metadata and eligibility flags are accepted.")
        try:
            valid_date = date.fromisoformat(row["event_date"]).isoformat() == row["event_date"]
        except ValueError:
            valid_date = False
        _require(valid_date, "Every event needs an exact ISO date.")
        key = row["event_id"], row["aircraft_key"]
        _require(key not in seen, "Duplicate aircraft records must be reconciled before membership is prepared.")
        seen.add(key)
        if not row["eligible"]:
            continue
        event = groups.setdefault(row["event_id"], {"event_id": row["event_id"], "event_date": row["event_date"], "aircraft_keys": []})
        _require(event["event_date"] == row["event_date"], "Aircraft in one event disagree on its date.")
        event["aircraft_keys"].append(row["aircraft_key"])
    ordered = sorted(groups.values(), key=lambda event: (event["event_date"], event["event_id"]))
    _require(len(ordered) >= 2, "At least two eligible events are required.")
    exposure = {}
    _require(isinstance(exposure_records, (list, tuple)), "Exposure records must be explicit metadata.")
    for item in exposure_records:
        _require(type(item) is dict and set(item) == {"event_id", "status", "reasons", "reviewer"}
                 and item["event_id"] in groups and item["event_id"] not in exposure
                 and item["status"] in ("pending", "cleared", "quarantined")
                 and type(item["reasons"]) is list and item["reasons"] and all(_text(v, 1000) for v in item["reasons"])
                 and (item["reviewer"] is None if item["status"] == "pending" else _text(item["reviewer"], 160)),
                 "Invalid explicit exposure disposition.")
        exposure[item["event_id"]] = deepcopy(item)
    training_count = (7 * len(ordered) + 5) // 10
    stage_sizes = [training_count // 5 + (i < training_count % 5) for i in range(5)]
    cursor = 0
    stages = []
    for number, size in enumerate(stage_sizes, 1):
        events = ordered[cursor:cursor+size]
        for event in events:
            event.update(group="learning", learning_stage=number)
        stages.append({"stage": number, "events": size, "cumulative_events": cursor+size,
                       "first_event_date": events[0]["event_date"] if events else None,
                       "last_event_date": events[-1]["event_date"] if events else None})
        cursor += size
    for event in ordered[training_count:]: event.update(group="test", learning_stage=None)
    for event in ordered:
        event["aircraft_keys"].sort()
        event["exposure"] = exposure.get(event["event_id"], {"event_id": event["event_id"], "status": "not_flagged",
                                                            "reasons": [], "reviewer": None})
    result = {"schema_version": 1, "status": "candidate_not_frozen", "method": "whole_event_chronological_70_30_five_stages_v1",
              "source_receipt": deepcopy(source_receipt), "events": ordered, "stages": stages,
              "counts": {"eligible_events": len(ordered), "eligible_aircraft_records": sum(len(e["aircraft_keys"]) for e in ordered),
                         "learning_events": training_count, "test_events": len(ordered)-training_count,
                         "pending_test_exposures": sum(e["group"] == "test" and e["exposure"]["status"] == "pending" for e in ordered),
                         "quarantined_test_events": sum(e["group"] == "test" and e["exposure"]["status"] == "quarantined" for e in ordered)},
              "final_study_ready": False, "membership_frozen": False,
              "limitations": ["Not flagged does not certify that an event has never been seen.",
                              "Event-date ordering does not establish report publication availability.",
                              "Presence and scope classifications are source-audit declarations, not independently reread narratives.",
                              "Quarantined events retain test membership and are never silently moved into learning."]}
    return _seal(result)


def resolve_exposures(manifest, changes):
    """Record explicit dispositions without changing any event membership."""
    _check(manifest)
    _require(manifest["membership_frozen"] is False and type(changes) is list and changes,
             "Only an unfrozen candidate can receive exposure dispositions.")
    result = deepcopy(manifest); result.pop("manifest_sha256")
    by_id = {event["event_id"]: event for event in result["events"]}
    seen = set()
    for change in changes:
        _require(type(change) is dict and set(change) == {"event_id", "status", "reasons", "reviewer"}
                 and change["event_id"] in by_id and change["event_id"] not in seen
                 and change["status"] in ("cleared", "quarantined")
                 and _text(change["reviewer"], 160) and type(change["reasons"]) is list
                 and change["reasons"] and all(_text(v, 1000) for v in change["reasons"]), "Exposure changes need an explicit reviewer and reason.")
        by_id[change["event_id"]]["exposure"] = deepcopy(change)
        seen.add(change["event_id"])
    result["parent_manifest_sha256"] = manifest["manifest_sha256"]
    result["counts"]["pending_test_exposures"] = sum(e["group"] == "test" and e["exposure"]["status"] == "pending" for e in result["events"])
    result["counts"]["quarantined_test_events"] = sum(e["group"] == "test" and e["exposure"]["status"] == "quarantined" for e in result["events"])
    return _seal(result)


def freeze_membership(manifest, reviewer, *, exposure_inventory_reviewed=False):
    _check(manifest)
    _require(_text(reviewer, 160) and exposure_inventory_reviewed is True, "Membership needs an explicit exposure-inventory review.")
    _require(manifest["counts"]["pending_test_exposures"] == 0, "Flagged test events need explicit dispositions before membership freezes.")
    result = deepcopy(manifest); result.pop("manifest_sha256")
    result.update(status="membership_frozen_study_gates_pending", membership_frozen=True,
                  parent_manifest_sha256=manifest["manifest_sha256"], membership_reviewer=reviewer,
                  exposure_inventory_reviewed=True)
    return _seal(result)


def load_audited_candidate(directory):
    """Read existing membership CSVs and hashes; no original database access."""
    directory = Path(directory).absolute()
    _require(not any(p.is_symlink() for p in (directory, *directory.parents)), "Audit files cannot use symbolic links.")
    audit = json.loads((directory / "membership_audit.json").read_text())
    names = ("candidate_event_membership.csv", "candidate_aircraft_membership.csv")
    raw = {}
    for name in names:
        path = directory / name
        _require(not path.is_symlink(), "Audit files cannot use symbolic links.")
        data = path.read_bytes()
        _require(sha256(data).hexdigest() == audit["output_sha256"][name], "Membership CSV differs from its audit hash.")
        raw[name] = data.decode("utf-8-sig")
    import io
    events = list(csv.DictReader(io.StringIO(raw[names[0]])))
    aircraft = list(csv.DictReader(io.StringIO(raw[names[1]])))
    by_id = {e["event_id"]: e for e in events}
    _require(len(by_id) == len(events) == audit["events"] and len(aircraft) == audit["aircraft_records"], "Audit membership counts disagree.")
    rows = [{"event_id": row["event_id"], "aircraft_key": row["aircraft_key"],
             "event_date": by_id[row["event_id"]]["accident_date"], "eligible": True} for row in aircraft]
    exposures = [{"event_id": event["event_id"], "status": "pending",
                  "reasons": [event["exposure_reasons"] or "Known or possible previous exposure."], "reviewer": None}
                 for event in events if event["known_or_possible_exposure"] == "True"]
    candidate = create_candidate(rows, {"metadata_sha256": digest(audit["output_sha256"]),
                                       "eligibility_rule": audit["filter"],
                                       "scope_label": "Existing source-audited eligible event inventory"}, exposures)
    _require(candidate["counts"]["learning_events"] == audit["learning_events"]
             and candidate["counts"]["test_events"] == audit["test_events"], "Chronological split differs from the reviewed candidate counts.")
    for event in candidate["events"]:
        original = by_id[event["event_id"]]
        _require(original["provisional_group"] == event["group"]
                 and (str(event["learning_stage"]) if event["learning_stage"] else "") == original["learning_stage"],
                 "Reconstructed chronology differs from the source audit.")
    return candidate
