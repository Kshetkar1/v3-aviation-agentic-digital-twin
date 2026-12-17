#!/usr/bin/env python3
"""Explicit one-search development probe; never activates study research."""
import argparse
from decimal import Decimal
import json
import math
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from v3.execution_budget import ExecutionBudget, _LOCK
from v3.model_cost_adapter import exclusive_runtime, app_is_listening
from v3.source_gateway import FrozenSourceGateway, _digest
from v3.source_discovery import RawSourceDiscovery
from v3.study_admin import load_source_configuration
from v3.search_budget import SearchCreditBudget
from v3.search_dollar_guard import SearchDollarGuard
from v3.search_cache import CachedSearchBackend
from v3.tavily_search import TavilySearchBackend, TavilySearchError, _send

PROPOSAL_HASH = '610c74ec335bfc616fef7853f3fade5e4b63d23328969b1598f96ce61fcbb348'
AUTHORIZATION_HASH = '4de0595f3d05e57c703793c549cc34c3ea79b9f936cb7024fc23e318ad6c3033'
QUERY = 'aircraft wing aerodynamic stall angle of attack educational reference'
RELATIVE = Path('full_study_prep/tavily-connection-probe-v1')


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_proposal(path, *, expected_hash=None):
    expected_hash = expected_hash or PROPOSAL_HASH
    value = json.loads(path.read_text())
    require(value.get('sha256') == expected_hash and _digest({k: v for k, v in value.items() if k != 'sha256'}) == expected_hash,
            'Approved proposal identity differs.')
    require(value.get('query') == QUERY and value.get('max_search_credits') == 1
            and value.get('maximum_additional_usd') == '0.01' and value.get('max_actual_searches') == 1
            and value.get('max_results') == 3 and value.get('model_calls') == 0,
            'Approved probe limits differ.')
    return value


def read_authorization(path, runtime, *, expected_hash=None, proposal_hash=None):
    expected_hash = expected_hash or AUTHORIZATION_HASH
    proposal_hash = proposal_hash or PROPOSAL_HASH
    value = json.loads(path.read_text())
    require(value.get('sha256') == expected_hash and _digest({k: v for k, v in value.items() if k != 'sha256'}) == expected_hash,
            'Approved authorization identity differs.')
    require(value.get('approved') is True and value.get('proposal_sha256') == proposal_hash
            and value.get('budget_path') == str(runtime / 'execution_budget.json')
            and value.get('max_new_calls') == 1 and value.get('max_search_credits') == 1
            and value.get('incremental_cap_usd') == '0.01' and value.get('model_calls') == 0
            and value.get('automatic_retries') is False, 'Explicit probe authorization required.')
    return value

def run_probe(runtime, *, sender=None, key_loader=None, allow_network=False, version=1,
              proposal_hash=None, authorization_hash=None):
    """Injected dependencies support offline tests; production CLI uses none."""
    require(type(version) is int and version in (1, 2), 'Only explicit probe versions are supported.')
    if version == 2:
        require(isinstance(proposal_hash, str) and isinstance(authorization_hash, str),
                'Retry requires explicit independent proposal and authorization hashes.')
    else:
        require(proposal_hash in (None, PROPOSAL_HASH) and authorization_hash in (None, AUTHORIZATION_HASH),
                'Original probe identity cannot change.')
    proposal_hash = proposal_hash or PROPOSAL_HASH
    authorization_hash = authorization_hash or AUTHORIZATION_HASH
    runtime = Path(runtime).resolve()
    directory = runtime / (RELATIVE if version == 1 else Path('full_study_prep/tavily-connection-probe-v2'))
    require(directory.is_dir() and not directory.is_symlink(), 'Prepared probe directory required.')
    proposal = directory / 'proposal.json'
    proposed = read_proposal(proposal, expected_hash=proposal_hash)
    authorization_path = directory / 'authorization.json'
    authorization = read_authorization(authorization_path, runtime, expected_hash=authorization_hash, proposal_hash=proposal_hash)
    acknowledged = authorization.get("acknowledged_holds", [])
    if version == 2:
        require(proposed.get("prior_proposal_sha256") == PROPOSAL_HASH and bool(acknowledged)
                and proposed.get("acknowledged_holds") == acknowledged,
                "Retry must acknowledge its prior attempt and held exposure.")
    else:
        require(not acknowledged, "Original probe cannot bypass existing holds.")
    require(sender is not None or allow_network is True, 'Explicit live probe switch required.')
    marker = directory / 'attempt.json'
    budget = ExecutionBudget(runtime / 'execution_budget.json')
    with exclusive_runtime(runtime, 8763):
        read_proposal(proposal, expected_hash=proposal_hash)
        configuration = load_source_configuration(runtime)
        gateway = FrozenSourceGateway(configuration['policy'], configuration['screening'],
            root=directory / 'screening-receipts', allow_network=False,
            corpus_root=runtime / 'source_screening/full_corpus')
        with _LOCK, budget._process_lock():
            state = budget._read()
            accounting = budget._accounting(state, budget._journal(state))
            budget._acknowledge_flat_holds(state, acknowledged)
            original = {k: state[k] for k in ('max_usd', 'max_calls', 'max_seconds')}
            baseline_calls = state['reserved_calls']
            require(baseline_calls == authorization['baseline_reservation_count'], 'Budget no longer matches approved baseline.')
            require(baseline_calls + 1 <= state['max_calls'] and 'settlement_state' in state,
                    'Existing budget must support safe restoration after one call.')
            original_started = state['started_at']
            baseline_commitment = Decimal(accounting['committed_usd'])
            # Exclusive creation precedes all admissions. Even failed probes cannot retry.
            with marker.open('x') as stream:
                os.chmod(marker, 0o600)
                json.dump(dict(schema_version=1, proposal_sha256=proposal_hash, status='started',
                               original_limits=original, baseline_calls=baseline_calls,
                               baseline_committed_usd=str(baseline_commitment)), stream)
                stream.flush(); os.fsync(stream.fileno())
        result = dict(status='failed', proposal_sha256=proposal_hash, model_calls=0,
                      scope='connection and metadata screening only; no full content or accuracy validation')
        credits = None
        backend = None
        try:
            with _LOCK, budget._process_lock():
                state = budget._read()
                require(state['reserved_calls'] == baseline_calls and state['started_at'] == original_started,
                        'Shared budget changed before probe admission.')
                state['max_usd'] = str(baseline_commitment + Decimal('0.01'))
                state['max_calls'] = baseline_calls + 1
                state['max_seconds'] = max(120, math.ceil(time.time() - original_started) + 120) if original_started is not None else 120
                budget._write(state)
            credits = SearchCreditBudget(directory / 'credits.sqlite', dollar_guard=SearchDollarGuard(budget, acknowledged_holds=acknowledged))
            credits.configure(max_credits=1, usd_per_credit='0.01', authorization_id=proposal_hash, enabled=False)
            credits.set_enabled(True, authorization_id=proposal_hash)
            def checked_sender(body, key):
                try:
                    read_proposal(proposal, expected_hash=proposal_hash)
                    read_authorization(authorization_path, runtime, expected_hash=authorization_hash, proposal_hash=proposal_hash)
                    require(not app_is_listening(8763), 'Local app restarted before search dispatch.')
                    require(budget.status()['reserved_calls'] == baseline_calls + 1, 'Unexpected additional paid reservation.')
                except Exception:
                    raise TavilySearchError(failure_code='local_predispatch', phase='predispatch',
                                            request_sent=False) from None
                return (sender or _send)(body, key)
            backend = TavilySearchBackend(credits, sender=checked_sender, key_loader=key_loader, allow_network=False)
            cached = CachedSearchBackend(backend, directory / 'query-cache', 'tavily-basic-general-v1')
            discovery = RawSourceDiscovery(gateway, cached, 'tavily-basic-general-v1', max_searches=2, max_results=3)
            first = discovery.search('general', QUERY, 'without_history')
            first_cache = dict(cached.last_receipt or {})
            require(first['status'] == 'completed', 'Search or metadata screening failed.')
            read_proposal(proposal, expected_hash=proposal_hash)
            second = discovery.search('general', QUERY, 'without_history')
            second_cache = dict(cached.last_receipt or {})
            require(second['status'] == 'completed' and second_cache.get('cache_hit') is True,
                    'Identical query did not return a verified cache hit.')
            require(credits.status()['committed_credits'] == 1 and credits.status()['unresolved'] == 0,
                    'Search credit receipt was not settled exactly once.')
            with _LOCK, budget._process_lock():
                state = budget._read()
                require(state['reserved_calls'] == baseline_calls + 1, 'Probe exceeded its one-call limit.')
                accounting = budget._accounting(state, budget._journal(state))
                require(Decimal(accounting['committed_usd']) - baseline_commitment <= Decimal('0.01'),
                        'Probe exceeded its dollar allowance.')
            budget._write_json(directory / 'private-results.json', dict(first=first, second=second,
                first_cache_receipt=first_cache, second_cache_receipt=second_cache,
                credit_status=credits.status(), credit_ledger='credits.sqlite'))
            result.update(status='completed', search_calls=1, search_credits=1, cache_hit=True,
                          accepted_metadata_count=len(first['candidates']), conservative_accounted_usd='0.01', provider_invoice_verified=False)
        except Exception:
            # Never print provider responses, secrets, queries, or raw exception strings.
            result.update(status='failed', reason='probe_failed_review_private_records_no_retry')
            if backend is not None:
                result['transport_diagnostics'] = backend.last_receipt
            raise
        finally:
            try:
                if credits is not None:
                    credits.set_enabled(False, authorization_id=proposal_hash)
            finally:
                with _LOCK, budget._process_lock():
                    state = budget._read()
                    state.update(original)
                    budget._write(state)
            result['original_limits_restored'] = True
            budget._write_json(directory / 'result.json', result)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--runtime', required=True)
    parser.add_argument('--approved-proposal-sha256', required=True)
    parser.add_argument('--approved-authorization-sha256')
    parser.add_argument('--version', type=int, choices=(1, 2), default=1)
    args = parser.parse_args()
    require(args.version == 2 or args.approved_proposal_sha256 == PROPOSAL_HASH, 'Explicit approved proposal hash required.')
    try:
        print(json.dumps(run_probe(args.runtime, allow_network=True, version=args.version, proposal_hash=args.approved_proposal_sha256,
                                         authorization_hash=args.approved_authorization_sha256)))
    except Exception:
        print(json.dumps({'status': 'failed', 'reason': 'review_saved_probe_records_no_retry'}))
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
