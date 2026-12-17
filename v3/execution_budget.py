"""Durable reservations and receipt-backed usage settlements, never invoices.

Original reservation rows remain an append-only audit. A separate hash-bound
journal replaces a completed call's hold with supported usage-derived cost for
capacity checks; missing or ambiguous usage keeps the complete original hold.
"""
from copy import deepcopy
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
import json
import os
import re
import tempfile
import threading
import time
import fcntl
from contextlib import contextmanager
from .costs import load_pricing, cost_summary

_LOCK = threading.RLock()


class BudgetError(ValueError):
    pass


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                             ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def _price_amount(inputs, output, row):
    try:
        rates = row['rates']
        input_rate, output_rate = Decimal(str(rates['input'])), Decimal(str(rates['output']))
        cache_rates = [Decimal(str(v)) for k, v in rates.items() if k.startswith('cache_write')]
        if any(not x.is_finite() or x < 0 for x in [input_rate, output_rate, *cache_rates]):
            raise ValueError()
        if cache_rates:
            input_rate += max(cache_rates)
        return (Decimal(inputs) * input_rate + Decimal(output) * output_rate) / 1000000
    except Exception:
        raise BudgetError('Invalid configured rates.') from None


def _request_binding(body):
    if type(body) is not dict or type(body.get('model')) is not str:
        raise BudgetError('A concrete provider request is required.')
    output = body.get('max_output_tokens', body.get('max_tokens', 0))
    if type(output) is not int or output < 0:
        raise BudgetError('Provider output limit is invalid.')
    try:
        inputs = len(json.dumps(body, ensure_ascii=False, allow_nan=False).encode())
        fingerprint = _digest(body)
    except (TypeError, ValueError, UnicodeError):
        raise BudgetError('Provider request is not finite JSON.') from None
    return {'model': body['model'], 'input_byte_bound': inputs,
            'output_token_bound': output, 'request_sha256': fingerprint}


class ExecutionBudget:
    def __init__(self, path):
        self.path = Path(path)

    def _settlement_file(self, head):
        if type(head) is not str or re.fullmatch(r'[a-f0-9]{64}', head) is None:
            raise BudgetError('Invalid settlement journal identity.')
        return self.path.with_name(self.path.stem + '.settlements.' + head + '.json')

    @property
    def settlement_path(self):
        # Inspection convenience only; validation happens under the ledger lock.
        try:
            anchor = json.loads(self.path.read_text()).get('settlement_state')
            if isinstance(anchor, dict) and isinstance(anchor.get('head_sha256'), str):
                return self._settlement_file(anchor['head_sha256'])
        except (OSError, ValueError, TypeError):
            pass
        return self.path.with_suffix('.settlements.json')

    @contextmanager
    def _process_lock(self):
        if any(p.is_symlink() for p in (self.path, self.settlement_path, *self.path.parents)):
            raise BudgetError('Budget storage cannot use symbolic links.')
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.path.with_suffix('.lock').is_symlink():
            raise BudgetError('Budget lock cannot use symbolic links.')
        with self.path.with_suffix('.lock').open('a+') as stream:
            os.chmod(stream.name, 0o600)
            fcntl.flock(stream, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(stream, fcntl.LOCK_UN)

    def _read(self):
        if not self.path.is_file() or self.path.is_symlink():
            raise BudgetError('Set an explicit execution budget before paid calls.')
        try:
            value = json.loads(self.path.read_text())
            required = {'max_usd', 'max_calls', 'max_seconds', 'reserved_usd', 'reserved_calls',
                        'reservations', 'started_at', 'meaning'}
            if type(value) is not dict or not required <= set(value) or set(value) - required - {'settlement_state', 'flat_tool_state'}:
                raise ValueError()
            cap, spent = Decimal(value['max_usd']), Decimal(value['reserved_usd'])
            if not cap.is_finite() or not spent.is_finite() or cap <= 0 or spent < 0:
                raise ValueError()
            # A settlement-aware ledger can have cumulative historical holds
            # above the cap; only the verified effective commitment may be used.
            if spent > cap and 'settlement_state' not in value:
                raise ValueError()
            if any(type(value[k]) is not int or value[k] < 0 for k in ('max_calls', 'max_seconds', 'reserved_calls')):
                raise ValueError()
            # Restoring a smaller call cap must not make preserved history
            # unreadable. Admission below still blocks at/above the cap.
            if value['max_calls'] < 1 or value['max_seconds'] < 1:
                raise ValueError()
            if type(value['reservations']) is not list or len(value['reservations']) != value['reserved_calls']:
                raise ValueError()
            amounts = [Decimal(row['usd']) for row in value['reservations']]
            if any(not q.is_finite() or q < 0 for q in amounts) or sum(amounts, Decimal(0)) != spent:
                raise ValueError()
            if value['started_at'] is not None and (type(value['started_at']) not in (int, float)
                    or not Decimal(str(value['started_at'])).is_finite()):
                raise ValueError()
            return value
        except (OSError, ValueError, TypeError, KeyError, ArithmeticError):
            raise BudgetError('The execution budget is unreadable or failed validation.') from None

    def _write_json(self, target, value):
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd, name = tempfile.mkstemp(dir=target.parent, prefix='.budget-')
        try:
            with os.fdopen(fd, 'w') as stream:
                os.fchmod(stream.fileno(), 0o600)
                json.dump(value, stream, allow_nan=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, target)
        finally:
            Path(name).unlink(missing_ok=True)

    def _write(self, value):
        self._write_json(self.path, value)

    def _write_journal_version(self, head, value):
        target = self._settlement_file(head)
        if target.is_symlink():
            raise BudgetError('Settlement journals cannot use symbolic links.')
        if target.exists():
            if json.loads(target.read_text()) != value:
                raise BudgetError('An immutable settlement journal differs.')
            return
        fd, temporary = tempfile.mkstemp(dir=target.parent, prefix='.settlement-')
        try:
            with os.fdopen(fd, 'w') as stream:
                os.fchmod(stream.fileno(), 0o600)
                json.dump(value, stream, allow_nan=False)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                os.link(temporary, target)
            except FileExistsError:
                if target.is_symlink() or json.loads(target.read_text()) != value:
                    raise BudgetError('An immutable settlement journal differs.')
        finally:
            Path(temporary).unlink(missing_ok=True)

    @staticmethod
    def _receipt(budget, index):
        if type(index) is not int or not 0 <= index < len(budget['reservations']):
            raise BudgetError('Unknown reservation index.')
        row = deepcopy(budget['reservations'][index])
        identity = _digest({'reservation_index': index, 'reservation': row,
                            'ledger_started_at': budget['started_at']})
        return {**row, 'reservation_index': index, 'reservation_id': identity}

    def receipt(self, index):
        """Trusted migration helper; does not select a historical match by guess."""
        with _LOCK, self._process_lock():
            budget = self._read()
            self._journal(budget)
            return self._receipt(budget, index)

    @staticmethod
    def _source_identity(source):
        if type(source) is not dict:
            return None
        provider = source.get('provider')
        response_id = source.get('response_id')
        if type(response_id) is str and response_id.strip():
            return ('provider_response', provider, response_id)
        fingerprint = source.get('response_sha256', source.get('sha256'))
        if type(fingerprint) is str and re.fullmatch(r'[a-f0-9]{64}', fingerprint):
            return ('response_file', provider, fingerprint)
        return None

    @staticmethod
    def _cost_record(record):
        source, response, pricing = record['source'], record['response'], record['pricing_row']
        if (type(source) is not dict or source.get('kind') not in
                {'live_provider_response', 'reviewed_legacy_response'}
                or source.get('provider') != pricing.get('provider')
                or ExecutionBudget._source_identity(source) is None
                or len(json.dumps(source, allow_nan=False).encode()) > 5000):
            raise BudgetError('Settlement source provenance is missing or unsupported.')
        if type(response) is not dict or response.get('scripted') is not False:
            raise BudgetError('A real provider usage receipt is required.')
        if response.get('model') != record['request_binding']['model']:
            raise BudgetError('Provider model does not match this reservation.')
        result = cost_summary({'events': [{'id': record['reservation_id'], 'status': 'completed',
            'provider': pricing['provider'], 'request': record['request_billing'], 'response': response}]},
            {'version': 1, 'rates': [pricing]})
        if result['status'] != 'complete' or result['provider_calls'] != 1 or result['estimated_cost_usd'] is None:
            raise BudgetError('Complete supported usage and frozen rates are required.')
        value = Decimal(result['estimated_cost_usd'])
        if not value.is_finite() or value < 0:
            raise BudgetError('Invalid usage-derived cost.')
        return str(value)

    def _journal(self, budget):
        anchor = budget.get('settlement_state')
        if anchor is None and not self.settlement_path.exists():
            return []
        try:
            if (type(anchor) is not dict or set(anchor) != {'schema_version', 'count', 'head_sha256'}
                    or anchor['schema_version'] != 1 or type(anchor['count']) is not int or anchor['count'] < 1):
                raise ValueError()
            value = json.loads(self._settlement_file(anchor['head_sha256']).read_text())
            if type(value) is not dict or set(value) != {'schema_version', 'entries'} or value['schema_version'] != 1:
                raise ValueError()
            entries = value['entries']
            if type(entries) is not list or len(entries) != anchor['count']:
                raise ValueError()
            previous, seen, seen_sources = None, set(), set()
            required = {'schema_version', 'reservation_index', 'reservation_id', 'request_binding',
                        'request_billing', 'response', 'pricing_row', 'source', 'charge_usd',
                        'previous_sha256', 'sha256'}
            for entry in entries:
                if (type(entry) is not dict or set(entry) != required or entry['schema_version'] != 1
                        or entry['previous_sha256'] != previous
                        or entry['sha256'] != _digest({k: v for k, v in entry.items() if k != 'sha256'})):
                    raise ValueError()
                receipt = self._receipt(budget, entry['reservation_index'])
                if entry['reservation_id'] != receipt['reservation_id'] or entry['reservation_id'] in seen:
                    raise ValueError()
                seen.add(entry['reservation_id'])
                proof = self._source_identity(entry['source'])
                if proof is not None:
                    if proof in seen_sources:
                        raise ValueError()
                    seen_sources.add(proof)
                binding = entry['request_binding']
                if type(binding) is not dict or set(binding) != {'model', 'input_byte_bound', 'output_token_bound', 'request_sha256'}:
                    raise ValueError()
                if any(binding[k] != receipt.get(k) for k in ('model', 'input_byte_bound', 'output_token_bound')):
                    raise ValueError()
                if receipt.get('request_sha256') not in (None, binding['request_sha256']):
                    raise ValueError()
                if receipt.get('pricing_row') is not None and receipt['pricing_row'] != entry['pricing_row']:
                    raise ValueError()
                if _price_amount(binding['input_byte_bound'], binding['output_token_bound'], entry['pricing_row']) != Decimal(receipt['usd']):
                    raise ValueError()
                if self._cost_record(entry) != entry['charge_usd']:
                    raise ValueError()
                previous = entry['sha256']
            if previous != anchor['head_sha256']:
                raise ValueError()
            return entries
        except (OSError, ValueError, TypeError, KeyError, ArithmeticError):
            raise BudgetError('Usage-settlement journal failed verification; capacity remains blocked.') from None

    def _accounting(self, budget, entries):
        settled = {e['reservation_index'] for e in entries}
        usage = sum((Decimal(e['charge_usd']) for e in entries), Decimal(0))
        held = sum((Decimal(r['usd']) for i, r in enumerate(budget['reservations']) if i not in settled), Decimal(0))
        flat = self._flat_state(budget)
        for index, value in flat.items():
            held -= Decimal(budget['reservations'][index]['usd'])
            if value['state'] == 'settled':
                usage += Decimal(value['usd'])
            else:
                held += Decimal(value['usd'])
        committed = held + usage
        remaining = max(Decimal(0), Decimal(budget['max_usd']) - committed)
        return {'status': 'verified_usage_and_unsettled_holds', 'committed_usd': str(committed),
                'remaining_usd': str(remaining), 'settled_usage_estimate_usd': str(usage),
                'unsettled_reserved_usd': str(held), 'settled_calls': len(entries) + sum(v['state'] == 'settled' for v in flat.values()),
                'held_calls': len(budget['reservations']) - len(entries) - sum(v['state'] == 'settled' for v in flat.values()),
                'flat_tool_calls': len(flat), 'flat_tool_halted': any(v['state'] == 'held' for v in flat.values()),
                'original_reserved_usd': budget['reserved_usd'],
                'over_cap': committed > Decimal(budget['max_usd']), 'billing_verified': False,
                'basis': 'Complete provider usage at frozen dated rates plus full holds for unresolved calls; not an invoice.'}

    @staticmethod
    def _flat_binding(binding):
        keys = {'provider', 'operation', 'reservation_id', 'request_sha256', 'credits', 'max_usd', 'authorization_id'}
        if type(binding) is not dict or not keys <= set(binding):
            raise BudgetError('Typed flat-tool binding required.')
        result = {key: deepcopy(binding[key]) for key in keys}
        if (result['provider'] != 'tavily' or result['operation'] != 'search'
                or type(result['credits']) is not int or result['credits'] != 1
                or type(result['reservation_id']) is not str or not re.fullmatch(r'[a-f0-9]{32}', result['reservation_id'])
                or type(result['request_sha256']) is not str or not re.fullmatch(r'[a-f0-9]{64}', result['request_sha256'])
                or type(result['authorization_id']) is not str or not 1 <= len(result['authorization_id']) <= 256):
            raise BudgetError('Invalid flat-tool identity.')
        try:
            amount = Decimal(result['max_usd'])
            if type(result['max_usd']) is not str or not amount.is_finite() or not 0 < amount <= 100000:
                raise ValueError()
        except Exception:
            raise BudgetError('Invalid flat-tool dollar amount.') from None
        return result

    def _flat_journal_file(self, head):
        if type(head) is not str or re.fullmatch(r'[a-f0-9]{64}', head) is None:
            raise BudgetError('Invalid flat journal identity.')
        return self.path.with_name(self.path.stem + '.flat.' + head + '.json')

    def _flat_journal(self, budget, *, required):
        anchor = budget.get('flat_tool_state')
        if anchor is None:
            if required:
                raise BudgetError('Missing flat-tool journal anchor.')
            return {'schema_version': 1, 'events': []}
        if (type(anchor) is not dict or set(anchor) != {'schema_version', 'count', 'head_sha256'}
                or anchor['schema_version'] != 1 or type(anchor['count']) is not int or anchor['count'] < 0):
            raise BudgetError('Invalid flat-tool journal anchor.')
        if anchor['count'] == 0:
            if anchor['head_sha256'] is not None:
                raise BudgetError('Invalid empty flat-tool journal.')
            return {'schema_version': 1, 'events': []}
        path = self._flat_journal_file(anchor['head_sha256'])
        if path.is_symlink():
            raise BudgetError('Flat journals cannot use symbolic links.')
        try:
            journal = json.loads(path.read_text())
            if (type(journal) is not dict or set(journal) != {'schema_version', 'events'}
                    or journal['schema_version'] != 1 or type(journal['events']) is not list
                    or len(journal['events']) != anchor['count']
                    or journal['events'][-1].get('sha256') != anchor['head_sha256']):
                raise ValueError()
            return journal
        except (OSError, ValueError, TypeError, KeyError, IndexError):
            raise BudgetError('Flat-tool journal failed verification.') from None

    def _flat_state(self, budget):
        rows = {}
        for index, row in enumerate(budget['reservations']):
            if row.get('kind') == 'flat_tool':
                binding = self._flat_binding(row['binding'])
                if set(row) != {'kind', 'binding', 'usd', 'status'} or row['usd'] != binding['max_usd']:
                    raise BudgetError('Invalid flat-tool reservation.')
                if any(v['binding']['reservation_id'] == binding['reservation_id'] for v in rows.values()):
                    raise BudgetError('Duplicate flat-tool reservation.')
                rows[index] = {'state': 'unrecorded', 'usd': row['usd'], 'binding': binding}
        journal = self._flat_journal(budget, required=bool(rows))
        previous, responses = None, set()
        for event in journal['events']:
            required = {'index', 'binding', 'state', 'usd', 'receipt', 'previous_sha256', 'sha256'}
            if (type(event) is not dict or set(event) != required or event['previous_sha256'] != previous
                    or event['sha256'] != _digest({k: v for k, v in event.items() if k != 'sha256'})
                    or type(event['index']) is not int or event['index'] not in rows):
                raise BudgetError('Flat-tool journal integrity failure.')
            row = rows[event['index']]
            if event['binding'] != row['binding']:
                raise BudgetError('Flat-tool journal binding mismatch.')
            try:
                amount = Decimal(event['usd'])
                if not amount.is_finite() or amount < 0:
                    raise ValueError()
            except Exception:
                raise BudgetError('Invalid flat-tool charge.') from None
            if event['state'] == 'reserved':
                if row['state'] != 'unrecorded' or event['receipt'] is not None or event['usd'] != row['binding']['max_usd']:
                    raise BudgetError('Invalid flat-tool admission event.')
            elif event['state'] == 'settled':
                receipt = event['receipt']
                if (row['state'] != 'reserved' or type(receipt) is not dict
                        or set(receipt) != {'provider', 'operation', 'request_sha256', 'response_id', 'credits'}
                        or receipt['provider'] != 'tavily' or receipt['operation'] != 'search'
                        or receipt['request_sha256'] != row['binding']['request_sha256']
                        or type(receipt['credits']) is not int or receipt['credits'] != 1
                        or type(receipt['response_id']) is not str or not 1 <= len(receipt['response_id']) <= 256
                        or receipt['response_id'] in responses or amount != Decimal(row['binding']['max_usd'])):
                    raise BudgetError('Invalid flat-tool usage receipt.')
                responses.add(receipt['response_id'])
            elif event['state'] == 'held':
                if amount < Decimal(row['usd']) or event['receipt'] is not None:
                    raise BudgetError('Flat-tool holds cannot reduce known exposure.')
            else:
                raise BudgetError('Unknown flat-tool state.')
            row.update(state=event['state'], usd=event['usd'], receipt=event['receipt'])
            previous = event['sha256']
        if any(row['state'] == 'unrecorded' for row in rows.values()):
            raise BudgetError('Missing flat-tool admission history.')
        return rows

    def _flat_find(self, budget, binding):
        clean = self._flat_binding(binding)
        states = self._flat_state(budget)
        matches = [(i, row) for i, row in states.items() if row['binding']['reservation_id'] == clean['reservation_id']]
        if len(matches) != 1 or matches[0][1]['binding'] != clean:
            raise BudgetError('Flat-tool reservation binding mismatch.')
        return matches[0]

    def _flat_event(self, budget, index, row, state, amount, receipt):
        journal = self._flat_journal(budget, required=True)
        event = {'index': index, 'binding': row['binding'], 'state': state, 'usd': str(amount),
                 'receipt': deepcopy(receipt), 'previous_sha256': journal['events'][-1]['sha256'] if journal['events'] else None}
        event['sha256'] = _digest(event)
        journal['events'].append(event)
        target = self._flat_journal_file(event['sha256'])
        if target.is_symlink():
            raise BudgetError('Flat journals cannot use symbolic links.')
        if target.exists():
            if json.loads(target.read_text()) != journal:
                raise BudgetError('Immutable flat journal differs.')
        else:
            self._write_json(target, journal)
        budget['flat_tool_state'] = {'schema_version': 1, 'count': len(journal['events']), 'head_sha256': event['sha256']}
        self._flat_state(budget)
        self._write(budget)

    def _acknowledge_flat_holds(self, budget, acknowledged_holds):
        """Trusted retry admission only; never release or rewrite old exposure."""
        if acknowledged_holds is None:
            acknowledged_holds = []
        if type(acknowledged_holds) not in (list, tuple):
            raise BudgetError('Exact held-charge acknowledgements required.')
        actual = {row['binding']['reservation_id']: row['usd'] for row in self._flat_state(budget).values()
                  if row['state'] == 'held'}
        supplied = {}
        for acknowledgement in acknowledged_holds:
            if (type(acknowledgement) is not dict or set(acknowledgement) != {'reservation_id', 'held_usd'}
                    or type(acknowledgement['reservation_id']) is not str
                    or type(acknowledgement['held_usd']) is not str
                    or acknowledgement['reservation_id'] in supplied):
                raise BudgetError('Invalid held-charge acknowledgement.')
            supplied[acknowledgement['reservation_id']] = acknowledgement['held_usd']
        if supplied != actual:
            raise BudgetError('Every current held charge and exact exposure must be acknowledged.')
        return [{'reservation_id': key, 'held_usd': value} for key, value in sorted(supplied.items())]

    def reserve_flat_tool(self, binding, *, acknowledged_holds=None):
        clean = self._flat_binding(binding)
        with _LOCK, self._process_lock():
            budget = self._read()
            accounting = self._accounting(budget, self._journal(budget))
            self._acknowledge_flat_holds(budget, acknowledged_holds)
            if any(row['binding']['reservation_id'] == clean['reservation_id'] for row in self._flat_state(budget).values()):
                raise BudgetError('Repeated flat-tool admission prohibited.')
            now, started = time.time(), budget['started_at']
            if started is not None and now - started > budget['max_seconds']:
                raise BudgetError('Execution time limit reached.')
            if budget['reserved_calls'] >= budget['max_calls']:
                raise BudgetError('Execution call limit reached.')
            amount = Decimal(clean['max_usd'])
            if Decimal(accounting['committed_usd']) + amount > Decimal(budget['max_usd']):
                raise BudgetError('Flat-tool call exceeds shared dollar cap.')
            if started is None:
                budget['started_at'] = now
            budget.setdefault('flat_tool_state', {'schema_version': 1, 'count': 0, 'head_sha256': None})
            budget['reservations'].append({'kind': 'flat_tool', 'binding': clean, 'usd': clean['max_usd'], 'status': 'reserved_including_unconfirmed_calls'})
            budget['reserved_calls'] += 1
            budget['reserved_usd'] = str(Decimal(budget['reserved_usd']) + amount)
            self._flat_event(budget, len(budget['reservations']) - 1, {'binding': clean}, 'reserved', clean['max_usd'], None)
            return dict(clean, status='reserved')

    def settle_flat_tool(self, binding):
        with _LOCK, self._process_lock():
            budget = self._read()
            self._journal(budget)
            index, row = self._flat_find(budget, binding)
            if binding.get('charged_usd') != row['binding']['max_usd']:
                raise BudgetError('Flat-tool settlement price mismatch.')
            if row['state'] == 'settled':
                if row['receipt'] != binding.get('receipt'):
                    raise BudgetError('Conflicting flat-tool settlement.')
            elif row['state'] == 'reserved':
                self._flat_event(budget, index, row, 'settled', binding['charged_usd'], binding.get('receipt'))
            else:
                raise BudgetError('Uncertain flat-tool charge cannot be auto-settled.')
            return dict(row['binding'], status='settled', charged_usd=binding['charged_usd'])

    def hold_flat_tool(self, binding):
        with _LOCK, self._process_lock():
            budget = self._read()
            self._journal(budget)
            index, row = self._flat_find(budget, binding)
            credits = binding.get('observed_credits')
            if type(credits) is not int or credits < 1:
                raise BudgetError('Conservative observed credits required.')
            expected = Decimal(row['binding']['max_usd']) * credits
            if binding.get('held_usd') != str(expected):
                raise BudgetError('Conservative held dollars mismatch.')
            amount = max(expected, Decimal(row['usd']))
            self._flat_event(budget, index, row, 'held', amount, None)
            return dict(row['binding'], status='held', held_usd=str(amount))

    def configure(self, max_usd, max_calls, max_seconds):
        try:
            amount = Decimal(str(max_usd))
        except Exception:
            raise BudgetError('The dollar cap must be a positive decimal.') from None
        if (not amount.is_finite() or not 0 < amount <= 100000 or type(max_calls) is not int
                or not 1 <= max_calls <= 100000 or type(max_seconds) is not int or not 1 <= max_seconds <= 86400):
            raise BudgetError('Use positive bounded dollar, call and time limits.')
        with _LOCK, self._process_lock():
            existing = self._read() if self.path.exists() else None
            if existing and (existing.get('reserved_calls', 0) > 0 or existing.get('reservations')):
                raise BudgetError('Existing reservations must be retained; create a new budget file for a new authorization.')
            if self.settlement_path.exists():
                raise BudgetError('Existing usage-settlement history must be retained.')
            value = {'max_usd': str(amount), 'max_calls': max_calls, 'max_seconds': max_seconds,
                     'reserved_usd': '0', 'reserved_calls': 0, 'reservations': [], 'started_at': None,
                     'meaning': 'Conservative reservations from configured rates; not actual invoices.'}
            self._write(value)
            return value

    def status(self):
        with _LOCK, self._process_lock():
            budget = self._read()
            return {**budget, 'accounting': self._accounting(budget, self._journal(budget))}

    def reserve(self, body, pricing=None, *, acknowledged_holds=None):
        with _LOCK, self._process_lock():
            budget = self._read()
            entries = self._journal(budget)
            now, started = time.time(), budget.get('started_at')
            if started is not None and now - started > budget['max_seconds']:
                raise BudgetError('Execution time limit reached.')
            if budget['reserved_calls'] >= budget['max_calls']:
                raise BudgetError('Execution call limit reached.')
            if acknowledged_holds is not None:
                self._acknowledge_flat_holds(budget, acknowledged_holds)
            elif self._accounting(budget, entries)['flat_tool_halted']:
                raise BudgetError('Uncertain search charges require reconciliation before further calls.')
            binding = _request_binding(body)
            catalog = pricing if pricing is not None else load_pricing()
            rows = [r for r in catalog.get('rates', []) if r.get('model_id') == binding['model']]
            if len(rows) != 1 or not {'input', 'output'} <= set(rows[0].get('rates', {})):
                raise BudgetError('A unique configured input/output rate is required before paid execution.')
            amount = _price_amount(binding['input_byte_bound'], binding['output_token_bound'], rows[0])
            if Decimal(self._accounting(budget, entries)['committed_usd']) + amount > Decimal(budget['max_usd']):
                raise BudgetError('The next call exceeds the remaining conservative spend allowance.')
            if started is None:
                budget['started_at'] = now
            budget['reserved_usd'] = str(Decimal(budget['reserved_usd']) + amount)
            budget['reserved_calls'] += 1
            budget['reservations'].append({**binding, 'usd': str(amount),
                'status': 'reserved_including_unconfirmed_calls', 'pricing_row': deepcopy(rows[0])})
            self._write(budget)
            return self._receipt(budget, len(budget['reservations']) - 1)

    def settle(self, reservation_receipt, request_body, provider_response, *, pricing=None, source=None):
        """Trusted provider/migration entry point; never exposed as a client refund API.

        Unknown/partial usage leaves its original hold intact. Conflicting receipt
        reuse raises instead of silently replacing accounting evidence.
        """
        with _LOCK, self._process_lock():
            budget = self._read()
            entries = self._journal(budget)
            if type(reservation_receipt) is not dict:
                raise BudgetError('A bound reservation receipt is required.')
            actual = self._receipt(budget, reservation_receipt.get('reservation_index'))
            if reservation_receipt != actual:
                raise BudgetError('Reservation receipt does not match the immutable ledger row.')
            binding = _request_binding(request_body)
            if any(binding[k] != actual.get(k) for k in ('model', 'input_byte_bound', 'output_token_bound')):
                raise BudgetError('Usage receipt belongs to a different provider request.')
            if actual.get('request_sha256') not in (None, binding['request_sha256']):
                raise BudgetError('Usage receipt belongs to a different provider request.')
            pricing_row = actual.get('pricing_row')
            if pricing is not None:
                rows = [r for r in pricing.get('rates', []) if r.get('model_id') == binding['model']]
                if len(rows) != 1:
                    raise BudgetError('A unique frozen price is required for this receipt.')
                if pricing_row is not None and pricing_row != rows[0]:
                    raise BudgetError('Settlement cannot change the reservation pricing.')
                pricing_row = rows[0]
            if pricing_row is None:
                return {'status': 'held', 'reservation_id': actual['reservation_id'],
                        'reason': 'Legacy reservation has no verified frozen price.'}
            if _price_amount(binding['input_byte_bound'], binding['output_token_bound'], pricing_row) != Decimal(actual['usd']):
                raise BudgetError('Settlement pricing does not reproduce the original reservation.')
            response_fields = {'model', 'usage', 'scripted', 'service_tier', 'inference_geo', 'speed'}
            response = {k: deepcopy(v) for k, v in provider_response.items() if k in response_fields} if type(provider_response) is dict else {}
            request_billing = {k: deepcopy(request_body[k]) for k in ('model', 'service_tier', 'inference_geo', 'speed') if k in request_body}
            request_billing['tools'] = bool(request_body.get('tools'))
            entry = {'schema_version': 1, 'reservation_index': actual['reservation_index'],
                     'reservation_id': actual['reservation_id'], 'request_binding': binding,
                     'request_billing': request_billing, 'response': response,
                     'pricing_row': deepcopy(pricing_row), 'source': deepcopy(source),
                     'previous_sha256': entries[-1]['sha256'] if entries else None}
            existing = next((e for e in entries if e['reservation_id'] == actual['reservation_id']), None)
            if existing:
                same = ('request_binding', 'request_billing', 'response', 'pricing_row')
                if any(existing[k] != entry[k] for k in same):
                    raise BudgetError('Conflicting settlement for an already settled reservation.')
                return {'status': 'settled', 'reservation_id': actual['reservation_id'],
                        'settlement_sha256': existing['sha256'], 'charged_estimate_usd': existing['charge_usd'], 'reused': True}
            proof = self._source_identity(entry['source'])
            if proof is not None and any(self._source_identity(e['source']) == proof for e in entries):
                raise BudgetError('One provider response cannot settle multiple reservations.')
            try:
                entry['charge_usd'] = self._cost_record(entry)
            except (ValueError, TypeError, KeyError, ArithmeticError):
                return {'status': 'held', 'reservation_id': actual['reservation_id'],
                        'reason': 'Usage, source provenance or pricing is incomplete or unsupported.'}
            entry['sha256'] = _digest(entry)
            entries.append(entry)
            self._write_journal_version(entry['sha256'], {'schema_version': 1, 'entries': entries})
            budget['settlement_state'] = {'schema_version': 1, 'count': len(entries), 'head_sha256': entry['sha256']}
            self._write(budget)
            return {'status': 'settled', 'reservation_id': actual['reservation_id'],
                    'settlement_sha256': entry['sha256'], 'charged_estimate_usd': entry['charge_usd'], 'reused': False}


def deepcopy_reservation(value):
    return dict(value)
