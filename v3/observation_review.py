"""Private full-narrative review material; importing never approves observations.

Only the two narrative columns are copied. The cause column is never queried.
Reviewers must still choose source-exact spans and affirm the leakage/cutoff checks.
"""
from .input_limits import MAX_NARRATIVE_CHARACTERS
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
import json
import sqlite3
import uuid

from .real_cohort import digest, _file_hash
from .real_research import RealResearchError, _read, _write, _valid_id

FIELDS = ("narr_accp", "narr_accf")
CHECKS = ("cause_leakage_checked", "outcome_leakage_checked", "timing_checked")


def _require(value, message):
    if not value:
        raise RealResearchError(message)


def _safe(path):
    path = Path(path).absolute()
    _require(not any(p.is_symlink() for p in (path, *path.parents)), "Review storage cannot use symbolic links.")
    return path


def _sealed(value):
    return {**value, "sha256": digest(value)}


def _verified(value):
    _require(type(value) is dict and value.get("sha256") == digest({k:v for k,v in value.items() if k != "sha256"}),
             "Review source integrity check failed.")
    return value


def _save(path, value):
    path = _safe(path)
    if path.exists():
        _require(_read(path) == value, "A saved review source cannot be replaced.")
    else:
        _write(path, value)


def prepare_review_sources(store, source_sqlite):
    """Trusted local import of unapproved material, with a stable SQLite snapshot."""
    source_sqlite = _safe(source_sqlite)
    _require(source_sqlite.is_file() and not Path(str(source_sqlite)+"-wal").exists(),
             "Review import requires a stable SQLite snapshot.")
    source_sha = _file_hash(source_sqlite)
    material = []
    connection = sqlite3.connect(source_sqlite.as_uri()+"?mode=ro", uri=True)
    try:
        connection.execute("PRAGMA query_only=ON")
        connection.execute("BEGIN")
        for task in store._source("tasks.json"):
            candidate = store.review_task(task["task_id"])
            source = candidate["source"]
            _require(source["source_sha256"] == source_sha and source["source_archive"].startswith("sqlite:"),
                     "The SQLite source does not match the frozen package.")
            rows = connection.execute(
                "SELECT narrative__narr_accp,narrative__narr_accf FROM part121_aircraft_narratives "
                "WHERE ev_id=? AND CAST(Aircraft_Key AS TEXT)=?",
                (source["ev_id"], str(source["aircraft_key"]))).fetchall()
            _require(len(rows) == 1, "A review source must resolve to exactly one aircraft record.")
            fields = dict(zip(FIELDS, (v if v is not None else "" for v in rows[0])))
            _require(all(type(v) is str for v in fields.values()), "Narrative fields must be text.")
            material.append(_sealed({"schema_version":1,"package_id":store.manifest["package_id"],
                "package_manifest_sha256":store.manifest["manifest_sha256"],"task_id":task["task_id"],
                "source":deepcopy(source),"fields":fields,"field_sha256":{k:digest(v) for k,v in fields.items()},
                "approval_status":"unreviewed","predictor_access":False}))
    finally:
        connection.close()
    _require(_file_hash(source_sqlite) == source_sha and not Path(str(source_sqlite)+"-wal").exists(),
             "The source changed during review-material import.")
    inventory = _sealed({"schema_version":1,"package_id":store.manifest["package_id"],
        "package_manifest_sha256":store.manifest["manifest_sha256"],"source_sha256":source_sha,
        "tasks":{row["task_id"]:row["sha256"] for row in material},"approval_status":"unreviewed",
        "cause_column_read":False,"predictor_access":False})
    for row in material:
        _save(store.directory/"review_sources"/"material"/row["task_id"]/(row["sha256"]+".json"),row)
    _save(store.directory/"review_sources"/"inventories"/(inventory["sha256"]+".json"),inventory)
    # Fixed pointer is only discovery metadata; old reviews bind immutable material IDs.
    pointer = store.directory/"review_sources"/"current.json"
    from .source_gateway import _write as atomic_write
    _safe(pointer)
    atomic_write(pointer,{"inventory_sha256":inventory["sha256"]})
    return {"inventory_sha256":inventory["sha256"],"task_count":len(material),
            "tasks_with_any_narrative":sum(any(v.strip() for v in x["fields"].values()) for x in material),
            "approval_status":"unreviewed","cause_column_read":False,"predictor_access":False}


def load_review_source(store, task_id, material_id=None):
    _valid_id(task_id,"task")
    if material_id is None:
        pointer = _read(_safe(store.directory/"review_sources"/"current.json"))
        iid = pointer.get("inventory_sha256")
        _require(type(iid) is str and len(iid)==64 and all(c in "0123456789abcdef" for c in iid), "Invalid inventory ID.")
        inventory = _verified(_read(_safe(store.directory/"review_sources"/"inventories"/(iid+".json"))))
        _require(inventory["package_manifest_sha256"]==store.manifest["manifest_sha256"], "Review inventory belongs to another package.")
        material_id = inventory["tasks"].get(task_id)
    _require(type(material_id) is str and len(material_id)==64 and all(c in "0123456789abcdef" for c in material_id), "Invalid review source ID.")
    row = _verified(_read(_safe(store.directory/"review_sources"/"material"/task_id/(material_id+".json"))))
    candidate = store.review_task(task_id)
    _require(row["sha256"]==material_id and row["task_id"]==task_id
             and row["package_id"]==store.manifest["package_id"]
             and row["package_manifest_sha256"]==store.manifest["manifest_sha256"]
             and row["source"]==candidate["source"] and type(row["fields"]) is dict
             and set(row["fields"])==set(FIELDS) and all(type(v) is str for v in row["fields"].values())
             and row["field_sha256"]=={k:digest(v) for k,v in row["fields"].items()}, "Review source binding failed.")
    return row


def _selection(material, field, spans):
    _require(field in FIELDS,"Only narrative columns can supply observation text.")
    text = material["fields"][field]
    _require(type(spans) is list and 1<=len(spans)<=12,"Select one through twelve source spans.")
    parts=[];last=-1
    for span in spans:
        _require(type(span) is dict and set(span)=={"start","end"},"Each span needs start and end.")
        a,b=span["start"],span["end"]
        _require(type(a) is int and type(b) is int and 0<=a<b<=len(text) and a>=last and text[a:b].strip(),
                 "Review spans must be ordered, nonoverlapping, nonempty source text.")
        parts.append(text[a:b]);last=b
    result="\n\n".join(parts)
    _require(len(result)<=MAX_NARRATIVE_CHARACTERS,"Approved observations exceed the bounded input size.")
    return result


def approve_review_source(store,task_id,review):
    required={"source_material_id","source_field","spans","reviewer","timing_basis",*CHECKS}
    _require(type(review) is dict and set(review)==required,"Review requires a source, spans and all explicit checks.")
    _require(all(review[k] is True for k in CHECKS)
             and all(type(review[k]) is str and review[k].strip() and len(review[k])<=10000 for k in ("reviewer","timing_basis")),
             "Source, outcome and timing review must be explicitly affirmed.")
    material=load_review_source(store,task_id,review["source_material_id"])
    candidate=store.review_task(task_id)
    text=_selection(material,review["source_field"],review["spans"])
    record={"schema_version":2,"review_id":uuid.uuid4().hex,"task_id":task_id,
        "created_at":datetime.now(timezone.utc).isoformat(),"review":deepcopy(review),
        "candidate_sha256":candidate["candidate_sha256"],"source":deepcopy(material["source"]),
        "source_material_sha256":material["sha256"],"source_field":review["source_field"],
        "source_field_sha256":material["field_sha256"][review["source_field"]],"observation_text":text,
        "approved":True,"limitation":"Source-exact selection verifies provenance, not semantic review quality."}
    record["review_sha256"]=digest(record)
    _save(store.directory/"reviews"/task_id/(record["review_id"]+".json"),record)
    return record


def validate_review_source(store,record):
    _require(type(record.get("review")) is dict and record.get("source_field") in FIELDS,
             "Invalid saved source review.")
    material=load_review_source(store,record["task_id"],record["source_material_sha256"])
    review=record["review"]
    required={"source_material_id","source_field","spans","reviewer","timing_basis",*CHECKS}
    _require(set(review)==required and all(type(review[k]) is str and review[k].strip() and len(review[k])<=10000
             for k in ("reviewer","timing_basis")),"Invalid saved review declaration.")
    _require(record["source"]==material["source"] and record["source_field"]==review["source_field"]
             and record["source_material_sha256"]==review["source_material_id"]
             and record["source_field_sha256"]==material["field_sha256"][record["source_field"]]
             and all(review[k] is True for k in CHECKS)
             and record["observation_text"]==_selection(material,record["source_field"],review["spans"]),
             "The approved observations no longer match the reviewed source spans.")
    return record
