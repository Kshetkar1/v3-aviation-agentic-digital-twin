"""Metadata-only preparation of a real Part 121 research cohort.

Narrative contents are reduced to presence flags inside the source reader. They
are never returned, saved, logged, or supplied to the partition function. This
module does not prepare prediction inputs or certify answer-blind evaluation.
"""
from __future__ import annotations

from copy import deepcopy
import csv
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import uuid
import zipfile


FIELDS = ("narr_accp", "narr_accf", "narr_cause")
ROW_KEYS = frozenset({"ev_id", "aircraft_key", "far_part", "event_type", "event_year",
                      "event_date", "source_archive", "source_sha256", "narrative_presence"})
SOURCE_KEYS = frozenset({"archive", "sha256", "listed_date", "bytes", "mdb_sha256"})
BASE_ARCHIVES = frozenset({"Pre2008.zip", "avall.zip"})
ROOT = Path(__file__).resolve().parents[1]


class CohortError(ValueError):
    """Fixed-message failure that never includes narrative contents."""


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def _file_hash(path):
    result = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def _hash_string(value):
    return type(value) is str and re.fullmatch(r"[a-f0-9]{64}", value) is not None


def prepare(safe_metadata, seed, training_only_event_ids=()):
    """Return a deterministic 70/30 split of whole eligible events.

    Input has exactly ``schema_version``, ``sources`` and ``rows``. A row's
    narrative_presence maps the three source field names to booleans only.
    Requiring a caller-supplied seed and preserving the training-only constraint
    makes the partition reproducible and keeps viewed walkthroughs out of test.
    """
    if type(seed) is not str or not seed.strip() or len(seed) > 200:
        raise CohortError("A nonempty partition seed of at most 200 characters is required.")
    if type(safe_metadata) is not dict or set(safe_metadata) != {"schema_version", "sources", "rows"}:
        raise CohortError("Expected only the metadata schema, source records, and rows.")
    if safe_metadata["schema_version"] != 1 or type(safe_metadata["sources"]) is not list or type(safe_metadata["rows"]) is not list:
        raise CohortError("Invalid metadata schema.")
    source_map = {}
    for source in safe_metadata["sources"]:
        if type(source) is not dict or set(source) != SOURCE_KEYS:
            raise CohortError("Unknown or missing source metadata fields.")
        if source["archive"] not in BASE_ARCHIVES or source["archive"] in source_map:
            raise CohortError("Expected one record per allowed base archive; weekly revisions are separate.")
        if not _hash_string(source["sha256"]) or not _hash_string(source["mdb_sha256"]):
            raise CohortError("Source integrity hashes are required.")
        if type(source["bytes"]) is not int or source["bytes"] <= 0 or type(source["listed_date"]) is not str:
            raise CohortError("Invalid source size or release date.")
        source_map[source["archive"]] = source
    if set(source_map) != BASE_ARCHIVES:
        raise CohortError("Both frozen base archives are required.")
    selected, seen = [], set()
    for row in safe_metadata["rows"]:
        if type(row) is not dict or set(row) != ROW_KEYS:
            raise CohortError("Unknown or missing row metadata fields; narrative text is forbidden.")
        if any(type(row[k]) is not str or not row[k].strip() for k in
               ("ev_id", "aircraft_key", "source_archive", "source_sha256")):
            raise CohortError("Event, aircraft, and source identity are required.")
        if row["source_archive"] not in source_map or row["source_sha256"] != source_map[row["source_archive"]]["sha256"]:
            raise CohortError("Row source identity does not match its source record.")
        if type(row["far_part"]) is not str or type(row["event_type"]) is not str or type(row["event_year"]) is not int:
            raise CohortError("Invalid operating rule, event classification, or event year.")
        try:
            date = datetime.strptime(row["event_date"], "%Y-%m-%d")
        except (TypeError, ValueError):
            raise CohortError("Each event needs a valid ISO date.") from None
        if date.year != row["event_year"]:
            raise CohortError("Event date and full event year disagree.")
        flags = row["narrative_presence"]
        if type(flags) is not dict or set(flags) != set(FIELDS) or any(type(v) is not bool for v in flags.values()):
            raise CohortError("Narrative presence must contain exactly three boolean flags.")
        key = row["ev_id"], row["aircraft_key"]
        if key in seen:
            raise CohortError("Duplicate event/aircraft rows require revision reconciliation before preparation.")
        seen.add(key)
        if (row["far_part"].strip() == "121" and row["event_type"].strip() == "ACC"
                and 1982 <= row["event_year"] <= 2026
                and (flags["narr_accp"] or flags["narr_accf"]) and flags["narr_cause"]):
            selected.append(deepcopy(row))
    selected.sort(key=lambda row: (row["ev_id"], row["aircraft_key"]))
    groups = {}
    for row in selected:
        group = groups.setdefault(row["ev_id"], {"ev_id": row["ev_id"], "event_date": row["event_date"],
                    "event_year": row["event_year"], "aircraft": []})
        if group["event_date"] != row["event_date"] or group["event_year"] != row["event_year"]:
            raise CohortError("Rows within an event disagree on date or year.")
        group["aircraft"].append({"aircraft_key": row["aircraft_key"], "source_archive": row["source_archive"],
                                   "source_sha256": row["source_sha256"], "narrative_presence": row["narrative_presence"]})
    count = len(groups)
    if count < 2:
        raise CohortError("At least two eligible events are required for a train/test split.")
    if not isinstance(training_only_event_ids, (list, tuple, set, frozenset)) or any(type(v) is not str for v in training_only_event_ids):
        raise CohortError("Training-only events must be a collection of event identifiers.")
    forced = set(training_only_event_ids)
    if not forced.issubset(groups):
        raise CohortError("A training-only event is absent from the eligible cohort.")
    training_count = (7 * count + 5) // 10
    if len(forced) > training_count:
        raise CohortError("Too many training-only events for the requested split.")
    ranked = sorted(set(groups) - forced, key=lambda event: (digest({"seed": seed, "ev_id": event}), event))
    training_ids = forced | set(ranked[:training_count - len(forced)])
    training = [groups[event] for event in sorted(training_ids)]
    testing = [groups[event] for event in sorted(set(groups) - training_ids)]
    result = {"schema_version": 1, "algorithm": "whole_event_sha256_rank_70_30_v1", "seed": seed,
              "selector": {"far_part": "121", "event_type": "ACC", "year_min": 1982, "year_max": 2026,
                           "input_fields": ["narr_accp", "narr_accf"], "input_policy": "at_least_one_nonblank",
                           "reference_field": "narr_cause", "reference_policy": "nonblank",
                           "join_keys": ["ev_id", "Aircraft_Key"]},
              "sources": sorted(deepcopy(list(source_map.values())), key=lambda source: source["archive"]),
              "metadata_sha256": digest(safe_metadata), "eligible_rows": selected,
              "training_only_event_ids": sorted(forced),
              "counts": {"candidate_aircraft_records": len(seen), "eligible_aircraft_records": len(selected),
                         "eligible_events": count, "training_events": len(training), "test_events": len(testing),
                         "training_aircraft_records": sum(len(x["aircraft"]) for x in training),
                         "test_aircraft_records": sum(len(x["aircraft"]) for x in testing)},
              "partitions": {"historical_learning": training, "shared_test": testing},
              "experiment_contract": {"with_history": "Learn from the historical-learning partition only; test on shared_test.",
                                      "without_history": "Do not access historical-learning reports; test on identical shared_test.",
                                      "references": "Test cause text is evaluator-only and remains unread until predictions are locked.",
                                      "shared_knowledge": "Use the same external engineering references in both conditions."},
              "evaluation_ready": False,
              "limitations": ["Metadata presence does not establish narrative completeness or factual correctness.",
                              "Input narratives require review for cause/outcome disclosure and observation timing.",
                              "Prior exposure and foundation-model pretraining are not certified absent.",
                              "This is a deterministic split, not completed historical learning or a test run.",
                              "Weekly updates remain separate; replacement and deletion semantics have not been reconciled.",
                              "Operating-system isolation of predictor and evaluator is not established by file layout."]}
    result["cohort_sha256"] = digest(result)
    return result


def _rows_from_mdb(mdb, table, executable):
    """Yield rows internally; subprocess diagnostics are never surfaced as data."""
    csv.field_size_limit(2**31 - 1)
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen([str(executable), "-D", "%Y-%m-%d", "-T", "%Y-%m-%d %H:%M:%S", str(mdb), table],
                                   stdout=subprocess.PIPE, stderr=errors)
        try:
            with io.TextIOWrapper(process.stdout, encoding="utf-8", newline="") as stream:
                reader = csv.DictReader(stream)
                if not reader.fieldnames:
                    raise CohortError("Source table export has no schema.")
                for row in reader:
                    if None in row or any(value is None for value in row.values()):
                        raise CohortError("Source table contains a malformed row; contents suppressed.")
                    yield row
            if process.wait() or errors.tell():
                raise CohortError("Source export failed; diagnostic contents suppressed.")
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()


def scan_source_manifest(manifest_path, staging_root, executable="/opt/homebrew/bin/mdb-export"):
    """Verify base archives and reduce real MDB records to safe metadata.

    Only booleans survive the narrative reader. The caller may inspect returned
    metadata but must not treat its presence checks as answer-safety review.
    """
    try:
        manifest = json.loads(Path(manifest_path).read_text())
        files = manifest["files"]
    except (OSError, ValueError, KeyError, TypeError):
        raise CohortError("Cannot read the source download manifest.") from None
    selected = [record for record in files if record.get("name") in BASE_ARCHIVES]
    if len(selected) != 2:
        raise CohortError("The download manifest must identify both base archives exactly once.")
    sources, safe_rows = [], []
    for source in sorted(selected, key=lambda record: record["name"]):
        archive = Path(source["local_path"])
        if archive.is_symlink() or _file_hash(archive) != source["sha256"] or archive.stat().st_size != source["actual_bytes"]:
            raise CohortError("Source archive integrity does not match the download manifest.")
        try:
            with zipfile.ZipFile(archive) as zipped:
                members = zipped.infolist()
                if len(members) != 1 or Path(members[0].filename).name != members[0].filename or not members[0].filename.lower().endswith(".mdb"):
                    raise CohortError("Unexpected source archive layout.")
                member = members[0]
                member_hash = hashlib.sha256()
                with zipped.open(member) as stream:
                    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                        member_hash.update(chunk)
        except (OSError, zipfile.BadZipFile):
            raise CohortError("Source archive cannot be verified.") from None
        mdb = Path(staging_root) / archive.stem / member.filename
        if mdb.is_symlink() or _file_hash(mdb) != member_hash.hexdigest():
            raise CohortError("Staged database differs from its verified original archive.")
        sources.append({"archive": source["name"], "sha256": source["sha256"],
                        "listed_date": source["listed_date"], "bytes": source["actual_bytes"],
                        "mdb_sha256": member_hash.hexdigest()})
        events = {}
        for row in _rows_from_mdb(mdb, "events", executable):
            try:
                year = int(row["ev_year"])
                date = row["ev_date"][:10]
                parsed = datetime.strptime(date, "%Y-%m-%d")
            except (KeyError, TypeError, ValueError):
                continue
            if parsed.year == year and row.get("ev_type", "").strip() == "ACC" and 1982 <= year <= 2026:
                events[row["ev_id"]] = {"event_year": year, "event_date": date}
        aircraft = {}
        for row in _rows_from_mdb(mdb, "aircraft", executable):
            if row.get("far_part", "").strip() == "121" and row.get("ev_id") in events:
                key = row["ev_id"], row["Aircraft_Key"]
                if key in aircraft:
                    raise CohortError("Source contains duplicate event/aircraft identities.")
                aircraft[key] = {"ev_id": key[0], "aircraft_key": key[1], "far_part": row["far_part"],
                                 "event_type": "ACC", **events[key[0]], "source_archive": source["name"],
                                 "source_sha256": source["sha256"], "narrative_presence": dict.fromkeys(FIELDS, False)}
        narrative_keys = set()
        for row in _rows_from_mdb(mdb, "narratives", executable):
            if not set(("ev_id", "Aircraft_Key", *FIELDS)).issubset(row):
                raise CohortError("Source narratives are missing required columns.")
            key = row["ev_id"], row["Aircraft_Key"]
            if key in aircraft:
                if key in narrative_keys:
                    raise CohortError("Multiple narrative rows require explicit revision reconciliation.")
                narrative_keys.add(key)
                aircraft[key]["narrative_presence"] = {field: bool(row[field].strip()) for field in FIELDS}
            # No narrative text is retained beyond this reader iteration.
        safe_rows.extend(aircraft.values())
    return {"schema_version": 1, "sources": sources, "rows": sorted(safe_rows, key=lambda row: (row["ev_id"], row["aircraft_key"]))}


def save_preparation(cohort, output_root=None):
    """Write a new immutable metadata-only bundle; never overwrite a split."""
    payload = deepcopy(cohort)
    checksum = payload.pop("cohort_sha256", None)
    if not _hash_string(checksum) or digest(payload) != checksum:
        raise CohortError("Cohort integrity check failed before saving.")
    root = Path(output_root) if output_root else ROOT / "runtime" / "real_data"
    if root.is_symlink():
        raise CohortError("Output root cannot be a symbolic link.")
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    directory = root / uuid.uuid4().hex
    directory.mkdir(mode=0o700)
    bundle = {"created_at": datetime.now(timezone.utc).isoformat(), "status": "metadata_partition_prepared",
              "cohort": cohort, "provider_calls": 0, "narrative_text_saved": False, "evaluation_ready": False}
    target = directory / "cohort.json"
    with target.open("x", encoding="utf-8") as stream:
        os.chmod(target, 0o600)
        json.dump(bundle, stream, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False)
        stream.flush()
        os.fsync(stream.fileno())
    return directory
