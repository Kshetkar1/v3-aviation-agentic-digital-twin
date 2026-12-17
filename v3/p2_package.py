"""Prepare the approved P2 candidate inventory from its read-only SQLite source.

Narratives stay in private runtime storage. Test causes are written only to the
evaluator store; screening uses a separate private fingerprint index. Exposure
flags remain pending and the package is explicitly not final-study ready.
"""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from datetime import date, datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import uuid

from .chronological_cohort import load_audited_candidate
from .real_cohort import digest, _file_hash
from .real_research import prepare_package
from .source_gateway import _normal


class P2PackageError(ValueError):
    pass


def _require(test, message):
    if not test:
        raise P2PackageError(message)


def _safe(path):
    path = Path(path).absolute()
    _require(not any(p.is_symlink() for p in (path, *path.parents)), "P2 source and output paths cannot contain symbolic links.")
    return path


def _write(path, value, replace=False):
    path = _safe(path); path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, indent=2).encode()
    temporary = None
    try:
        fd, temporary = tempfile.mkstemp(prefix=".p2-", dir=path.parent)
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600); stream.write(raw); stream.flush(); os.fsync(stream.fileno())
        if replace: os.replace(temporary, path)
        else: os.link(temporary, path)
    finally:
        if temporary is not None: Path(temporary).unlink(missing_ok=True)


def _fingerprints(texts, limit=100):
    """Bounded matching aids, explicitly not exhaustive semantic screening."""
    result, seen = [], set()
    for text in texts:
        words = _normal(text).split()
        if len(words) < 3: continue
        width = min(8, len(words))
        for i in range(len(words)-width+1):
            fingerprint = sha256(" ".join(words[i:i+width]).encode()).hexdigest()
            if (width, fingerprint) in seen: continue
            seen.add((width, fingerprint)); result.append({"tokens": width, "sha256": fingerprint})
            if len(result) >= limit: return result
    return result


def prepare_p2_package(source_sqlite, audit_directory, *, package_root, cohort_root, screening_root):
    """Explicit local preparation; no providers, source edits, or flag clearance."""
    source_sqlite = _safe(source_sqlite)
    candidate = load_audited_candidate(_safe(audit_directory))
    expected = {(e["event_id"], key): e for e in candidate["events"] for key in e["aircraft_keys"]}
    source_sha = _file_hash(source_sqlite)
    _require(not Path(str(source_sqlite) + "-wal").exists(), "Use a stable SQLite snapshot without an active WAL.")
    connection = sqlite3.connect(source_sqlite.as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    where = "(length(trim(coalesce(narrative__narr_accp,'')))>0 OR length(trim(coalesce(narrative__narr_accf,'')))>0) AND length(trim(coalesce(narrative__narr_cause,'')))>0"
    metadata = []
    aliases = {}
    try:
        connection.execute("PRAGMA query_only=ON")
        connection.execute("BEGIN")
        query = ("SELECT ev_id,Aircraft_Key,event__ev_date,event__ev_type,far_part,ntsb_no,regis_no,narrative_source,"
                 "length(trim(coalesce(narrative__narr_accp,'')))>0 AS accp,"
                 "length(trim(coalesce(narrative__narr_accf,'')))>0 AS accf,"
                 "length(trim(coalesce(narrative__narr_cause,'')))>0 AS cause "
                 "FROM part121_aircraft_narratives WHERE " + where)
        seen = set()
        for row in connection.execute(query):
            key = str(row["ev_id"]), str(row["Aircraft_Key"])
            _require(key in expected and key not in seen, "The P2 source membership differs from the approved candidate inventory.")
            seen.add(key)
            event_date = str(row["event__ev_date"])[:10]
            _require(date.fromisoformat(event_date).isoformat() == expected[key]["event_date"]
                     and str(row["far_part"]).strip() == "121", "P2 event dates or operating rules differ from the source audit.")
            source_label = "sqlite:" + source_sqlite.name + ":" + str(row["narrative_source"])
            metadata.append({"ev_id": key[0], "aircraft_key": key[1], "event_date": event_date,
                             "event_year": int(event_date[:4]), "far_part": "121", "event_type": str(row["event__ev_type"]),
                             "source_archive": source_label, "source_sha256": source_sha,
                             "narrative_presence": {"narr_accp": bool(row["accp"]), "narr_accf": bool(row["accf"]), "narr_cause": bool(row["cause"])}})
            aliases[key] = [str(row[name]).strip() for name in ("ntsb_no", "regis_no") if row[name] is not None and len(str(row[name]).strip()) >= 3]
        _require(seen == set(expected), "Some approved P2 candidate records are missing from the source.")
        metadata.sort(key=lambda row: (row["ev_id"], row["aircraft_key"]))
        by_key = {(r["ev_id"],r["aircraft_key"]):r for r in metadata}
        partitions = {"historical_learning":[], "shared_test":[]}
        for event in candidate["events"]:
            group = {"ev_id": event["event_id"], "event_date": event["event_date"], "event_year": int(event["event_date"][:4]),
                     "aircraft": [{k:by_key[(event["event_id"],key)][k] for k in ("aircraft_key","source_archive","source_sha256","narrative_presence")} for key in event["aircraft_keys"]]}
            partitions["historical_learning" if event["group"] == "learning" else "shared_test"].append(group)
        sources = [{"archive": name, "sha256": source_sha, "container_format":"sqlite", "container_bytes":source_sqlite.stat().st_size,
                    "view":"part121_aircraft_narratives"} for name in sorted({r["source_archive"] for r in metadata})]
        types = Counter(r["event_type"] for r in metadata)
        count = candidate["counts"]
        cohort = {"schema_version":1, "algorithm":"whole_event_chronological_70_30_five_stages_v1",
                  "selector":{"far_part":"121","event_type":"candidate inventory unchanged including ACC and INC",
                              "input_policy":"at_least_one_nonblank","reference_policy":"nonblank"},
                  "sources":sources,"eligible_rows":metadata,"partitions":partitions,"training_only_event_ids":[],
                  "counts":{"candidate_aircraft_records":len(metadata),"eligible_aircraft_records":len(metadata),"eligible_events":count["eligible_events"],
                            "training_events":count["learning_events"],"test_events":count["test_events"],
                            "training_aircraft_records":sum(len(e["aircraft"]) for e in partitions["historical_learning"]),
                            "test_aircraft_records":sum(len(e["aircraft"]) for e in partitions["shared_test"])},
                  "evaluation_ready":False,"candidate_membership_sha256":candidate["manifest_sha256"],
                  "stages":candidate["stages"],"limitations":candidate["limitations"] +
                  ["This P2 candidate inventory includes accidents and incidents; it is not the older accident-only subset.",
                   "Thirteen flagged test events, when present in the source audit, remain pending; no disposition is inferred.",
                   "Generated source-screening fingerprints are bounded and require coverage review before final testing."]}
        cohort["cohort_sha256"] = digest(cohort)
        index = {"schema_version":1,"coverage_status":"incomplete","held_out":[],"assigned_history":[],"ambiguous_patterns":[]}
        def reports():
            sql = "SELECT ev_id,Aircraft_Key,narrative__narr_accp,narrative__narr_accf,narrative__narr_cause FROM part121_aircraft_narratives WHERE " + where
            emitted = set()
            for row in connection.execute(sql):
                key = str(row["ev_id"]), str(row["Aircraft_Key"])
                _require(key in by_key and key not in emitted, "Narrative source identities changed during P2 preparation.")
                emitted.add(key)
                texts = [row["narrative__" + f] or "" for f in ("narr_accp","narr_accf","narr_cause")]
                entry = {"identifiers":[key[0]],"aliases":aliases[key],"urls":[],"text_fragments":[],
                         "text_fingerprints":_fingerprints([texts[2],texts[1],texts[0]])}
                bucket = "assigned_history" if expected[key]["group"] == "learning" else "held_out"
                index[bucket].append(entry)
                meta = by_key[key]
                yield {"ev_id":key[0],"aircraft_key":key[1],"source_archive":meta["source_archive"],"source_sha256":source_sha,
                       **dict(zip(("narr_accp","narr_accf","narr_cause"),texts))}
            _require(emitted == set(by_key), "Narrative extraction did not preserve all candidate records.")
        package = prepare_package(cohort, reports(), _safe(package_root))
    finally:
        connection.close()
    if _file_hash(source_sqlite) != source_sha or Path(str(source_sqlite) + "-wal").exists():
        manifest_path = package / "manifest.json"
        manifest = json.loads(manifest_path.read_text()); manifest.pop("manifest_sha256")
        manifest["status"] = "preparation_failed_source_changed"
        manifest["manifest_sha256"] = digest(manifest)
        _write(manifest_path, manifest, replace=True)
        raise P2PackageError("The read-only source changed during preparation; package is not ready.")
    cohort_dir = _safe(cohort_root) / uuid.uuid4().hex
    _write(cohort_dir / "cohort.json", {"cohort":cohort,"source_read_only":True})
    _write(package / "membership_candidate.json", candidate)
    manifest_path = package / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["files"]["membership_candidate.json"] = _file_hash(package / "membership_candidate.json")
    manifest.update(membership_status="candidate_not_frozen",final_study_ready=False,
                    pending_test_exposures=count["pending_test_exposures"],event_type_aircraft_counts=dict(types),
                    preparation_method="p2_read_only_sqlite_candidate_adapter_v1")
    manifest.pop("manifest_sha256")
    manifest["manifest_sha256"] = digest(manifest)
    _write(manifest_path, manifest, replace=True)
    screening_dir = _safe(screening_root) / package.name
    _write(screening_dir / "screening_index.json", index)
    _write(screening_dir / "manifest.json", {"package_id":package.name,"index_sha256":digest(index),"coverage_status":"incomplete",
           "fingerprint_limit_per_aircraft":100,"pending_test_exposures":count["pending_test_exposures"],
           "source_sha256":source_sha,"predictor_access":False,
           "limitations":["IDs and aliases are exact metadata matches; bounded text hashes are not exhaustive semantic coverage.",
                          "No exposure flag was cleared. This private checker store is not a predictor knowledge library."]})
    return {"package_id":package.name,"package_path":str(package),"cohort_path":str(cohort_dir / "cohort.json"),
            "screening_path":str(screening_dir / "screening_index.json"),"counts":manifest["counts"],
            "pending_test_exposures":count["pending_test_exposures"],"event_type_aircraft_counts":dict(types),
            "membership_frozen":False,"final_study_ready":False,"provider_calls":0}
