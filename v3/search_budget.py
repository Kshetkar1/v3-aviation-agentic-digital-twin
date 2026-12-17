"""Offline-only, fail-closed search admission. No transport or credentials.

The injected dollar guard MUST durably reserve shared project dollars. The token
ExecutionBudget is not an implementation of this protocol. Cache hits bypass us.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import uuid
from decimal import Decimal
from pathlib import Path


class SearchBudgetError(RuntimeError):
    pass


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def request_digest(request):
    if not isinstance(request, dict):
        raise SearchBudgetError("request must be an object")
    def check(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if not isinstance(key, str) or any(x in key.lower() for x in ("secret", "password", "authorization", "api_key", "token")):
                    raise SearchBudgetError("credentials are forbidden in request body")
                check(item)
        elif isinstance(value, list):
            for item in value:
                check(item)
    check(request)
    if (request.get("search_depth") != "basic" or request.get("auto_parameters") is not False
            or request.get("topic") != "general" or request.get("include_usage") is not True):
        raise SearchBudgetError("only explicit basic general searches with usage receipts are admitted")
    if (not isinstance(request.get("query"), str) or not 1 <= len(request["query"].strip()) <= 512
            or any(ord(c) < 32 for c in request["query"])):
        raise SearchBudgetError("invalid query")
    if type(request.get("max_results")) is not int or not 1 <= request["max_results"] <= 5:
        raise SearchBudgetError("invalid result bound")
    try:
        return hashlib.sha256(_json(request).encode()).hexdigest()
    except (TypeError, ValueError) as exc:
        raise SearchBudgetError("request is not JSON") from exc


class SearchCreditBudget:
    """Persistent credit ceiling; possession of a key never enables admission.

    Guard methods accept one JSON object and return acknowledgements containing
    status, reservation_id, request_sha256 and max_usd (reserve), or charged_usd
    (settle). All dollar values are decimal strings. hold must acknowledge status
    'held', the same reservation ID, request hash and conservative held_usd. Exceptions/malformed acknowledgements halt.
    """
    def __init__(self, path, *, dollar_guard=None):
        self.path = Path(path)
        if self.path.is_symlink():
            raise SearchBudgetError("ledger cannot be a symlink")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.guard = dollar_guard
        with self._db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS ledger (id INTEGER PRIMARY KEY CHECK(id=1), data TEXT NOT NULL)")
        self.path.chmod(0o600)

    def _db(self):
        db = sqlite3.connect(self.path, timeout=30, isolation_level="IMMEDIATE")
        db.execute("PRAGMA synchronous=FULL")
        return db

    def _read(self, db):
        row = db.execute("SELECT data FROM ledger WHERE id=1").fetchone()
        if row is None:
            raise SearchBudgetError("budget is not configured")
        return json.loads(row[0])

    def _save(self, db, state):
        db.execute("UPDATE ledger SET data=? WHERE id=1", (_json(state),))

    def configure(self, *, max_credits, usd_per_credit, authorization_id, enabled=False):
        if type(max_credits) is not int or max_credits < 0 or type(enabled) is not bool:
            raise SearchBudgetError("invalid ceiling or enabled flag")
        try:
            rate = Decimal(str(usd_per_credit))
            if not rate.is_finite() or rate <= 0:
                raise ValueError()
        except Exception as exc:
            raise SearchBudgetError("positive explicit dollar rate required") from exc
        if not isinstance(authorization_id, str) or not authorization_id.strip():
            raise SearchBudgetError("authorization required")
        config = dict(max_credits=max_credits, usd_per_credit=str(rate), authorization_id=authorization_id)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT data FROM ledger WHERE id=1").fetchone()
            if row:
                state = json.loads(row[0])
                if state["config"] != config:
                    raise SearchBudgetError("existing ceiling cannot be reset")
                return
            db.execute("INSERT INTO ledger VALUES(1, ?)", (_json(dict(config=config, enabled=enabled, halted=False, reservations={})),))

    def set_enabled(self, enabled, *, authorization_id):
        if type(enabled) is not bool:
            raise SearchBudgetError("invalid enabled flag")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            state = self._read(db)
            if authorization_id != state["config"]["authorization_id"]:
                raise SearchBudgetError("authorization mismatch")
            if enabled and (state["halted"] or any(r["state"] != "settled" for r in state["reservations"].values())):
                raise SearchBudgetError("unresolved reservations require review")
            state["enabled"] = enabled
            self._save(db, state)

    def status(self):
        with self._db() as db:
            state = self._read(db)
        used = sum(r.get("observed_credits", r["credits"]) for r in state["reservations"].values())
        return dict(configured=True, enabled=state["enabled"], halted=state["halted"],
                    max_credits=state["config"]["max_credits"], committed_credits=used,
                    remaining_credits=max(0, state["config"]["max_credits"] - used),
                    unresolved=sum(r["state"] != "settled" for r in state["reservations"].values()))

    def _require_guard(self):
        if self.guard is None or any(not callable(getattr(self.guard, method, None)) for method in ("reserve", "settle", "hold")):
            raise SearchBudgetError("durable shared-dollar guard required")

    def reserve(self, request):
        digest = request_digest(request)
        self._require_guard()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            state = self._read(db)
            rows = state["reservations"].values()
            if not state["enabled"] or state["halted"] or any(r["state"] != "settled" for r in rows):
                raise SearchBudgetError("admission disabled or unresolved")
            if any(r["request_sha256"] == digest for r in rows):
                raise SearchBudgetError("repeat request prohibited")
            if sum(r["credits"] for r in rows) + 1 > state["config"]["max_credits"]:
                raise SearchBudgetError("credit ceiling reached")
            reservation_id = uuid.uuid4().hex
            binding = dict(provider="tavily", operation="search", reservation_id=reservation_id,
                           request_sha256=digest, credits=1, max_usd=state["config"]["usd_per_credit"],
                           authorization_id=state["config"]["authorization_id"])
            state["reservations"][reservation_id] = dict(binding, state="admitting")
            self._save(db, state)  # committed BEFORE touching the external guard
        try:
            ack = self.guard.reserve(dict(binding))
            if not isinstance(ack, dict) or ack.get("status") != "reserved" or any(ack.get(k) != binding[k] for k in ("reservation_id", "request_sha256", "max_usd")):
                raise SearchBudgetError("invalid dollar reservation acknowledgement")
            with self._db() as db:
                db.execute("BEGIN IMMEDIATE")
                state = self._read(db)
                row = state["reservations"][reservation_id]
                if row["state"] != "admitting" or state["halted"]:
                    raise SearchBudgetError("admission state changed during dollar guard")
                row.update(state="reserved", dollar_receipt=json.loads(_json(ack)))
                self._save(db, state)
        except Exception as exc:
            self.hold(binding, reason_code="dollar_admission_uncertain")
            raise SearchBudgetError("shared-dollar admission failed; hold retained") from exc
        return dict(binding)

    def hold(self, reservation, *, reason_code="request_uncertain", observed_credits=None):
        if not isinstance(reason_code, str) or not re.fullmatch(r"[a-z_]{1,64}", reason_code):
            raise SearchBudgetError("use a safe reason code, never raw provider errors")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            state = self._read(db)
            row = self._bound(state, reservation)
            if row["state"] == "settled":
                raise SearchBudgetError("cannot replace settled receipt")
            row.update(state="held", reason_code=reason_code)
            if type(observed_credits) is int and observed_credits >= row["credits"]:
                row["observed_credits"] = max(observed_credits, row.get("observed_credits", row["credits"]))
            state["halted"] = True
            self._save(db, state)
            binding = {k: row[k] for k in ("provider", "operation", "reservation_id", "request_sha256", "credits", "max_usd", "authorization_id")}
        try:
            held_credits = row.get("observed_credits", row["credits"])
            held_usd = str(Decimal(row["max_usd"]) * held_credits)
            ack = self.guard.hold(dict(binding, reason_code=reason_code, observed_credits=held_credits, held_usd=held_usd))
            if not isinstance(ack, dict) or ack.get("status") != "held" or ack.get("request_sha256") != row["request_sha256"] or ack.get("reservation_id") != row["reservation_id"] or ack.get("held_usd") != held_usd:
                raise SearchBudgetError("invalid dollar hold acknowledgement")
        except Exception as exc:
            raise SearchBudgetError("local hold retained; shared-dollar hold needs reconciliation") from exc

    def _bound(self, state, reservation):
        row = state["reservations"].get(reservation.get("reservation_id"))
        keys = ("provider", "operation", "reservation_id", "request_sha256", "credits", "max_usd", "authorization_id")
        if row is None or any(reservation.get(k) != row[k] for k in keys):
            raise SearchBudgetError("reservation binding mismatch")
        return row

    def settle(self, reservation, request, receipt):
        self._require_guard()
        reservation = json.loads(_json(reservation))
        try:
            receipt = json.loads(_json(receipt))
        except (ValueError, TypeError) as exc:
            self.hold(reservation, reason_code="invalid_usage_receipt")
            raise SearchBudgetError("non-JSON receipt; hold retained") from exc
        try:
            digest = request_digest(request)
        except Exception as exc:
            self.hold(reservation, reason_code="invalid_settlement_request")
            raise SearchBudgetError("settlement request rejected; hold retained") from exc
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            state = self._read(db)
            row = self._bound(state, reservation)
            if row["state"] == "settled":
                if row["receipt"] == receipt and digest == row["request_sha256"]:
                    return
                raise SearchBudgetError("settled receipt conflict")
            valid = (row["state"] == "reserved" and digest == row["request_sha256"]
                     and isinstance(receipt, dict) and receipt.get("provider") == "tavily"
                     and receipt.get("operation") == "search" and receipt.get("request_sha256") == row["request_sha256"]
                     and isinstance(receipt.get("response_id"), str) and bool(receipt["response_id"])
                     and type(receipt.get("credits")) is int and receipt["credits"] == 1
                     and not any(r.get("receipt", {}).get("response_id") == receipt["response_id"] for r in state["reservations"].values()))
            if valid:
                row["state"] = "settling"
                self._save(db, state)
        if not valid:
            self.hold(reservation, reason_code="invalid_usage_receipt", observed_credits=receipt.get("credits") if isinstance(receipt, dict) else None)
            raise SearchBudgetError("usage receipt rejected; hold retained")
        try:
            charged = reservation["max_usd"]
            ack = self.guard.settle(dict(reservation, receipt=json.loads(_json(receipt)), charged_usd=charged))
            if not isinstance(ack, dict) or ack.get("status") != "settled" or any(ack.get(k) != reservation[k] for k in ("reservation_id", "request_sha256")) or ack.get("charged_usd") != charged:
                raise SearchBudgetError("invalid dollar settlement acknowledgement")
            with self._db() as db:
                db.execute("BEGIN IMMEDIATE")
                state = self._read(db)
                row = self._bound(state, reservation)
                if row["state"] != "settling" or state["halted"]:
                    raise SearchBudgetError("settlement state changed during dollar guard")
                row.update(state="settled", receipt=json.loads(_json(receipt)))
                self._save(db, state)
        except Exception as exc:
            self.hold(reservation, reason_code="dollar_settlement_uncertain")
            raise SearchBudgetError("settlement uncertain; hold retained") from exc
