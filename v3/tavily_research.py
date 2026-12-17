"""Explicit development-only composition. Never creates a spending grant."""
from pathlib import Path

from .broad_research import BroadResearch
from .discovery_cache import DiscoveryCache, safe
from .execution_budget import ExecutionBudget
from .search_budget import SearchCreditBudget
from .search_cache import CachedSearchBackend
from .search_dollar_guard import SearchDollarGuard
from .source_discovery import RawSourceDiscovery
from .tavily_search import TavilySearchBackend


def build_tavily_research(gateway, planner, *, runtime_root, credit_ledger,
                         max_searches=2, max_results=3, max_sources=3,
                         allow_network=False, sender=None, key_loader=None,
                         fetcher=None):
    """Use the app's existing dollar ledger and an already-authorized credit ledger.

    No credits are configured or enabled here. The caller must separately admit
    a versioned development method. Merely building this object makes no calls.
    Injected senders/fetchers are for offline tests and cannot enable networking.
    """
    if '..' in Path(runtime_root).parts or '..' in Path(credit_ledger).parts:
        raise ValueError('Runtime and credit paths must not contain parent traversal.')
    root = safe(Path(runtime_root)).resolve()
    credits_path = safe(Path(credit_ledger)).resolve()
    if not credits_path.is_relative_to(root):
        raise ValueError('Search credits must belong to this application runtime.')
    if sender is not None and allow_network:
        raise ValueError('Injected test transport cannot enable live networking.')
    shared = ExecutionBudget(root / 'execution_budget.json')
    shared.status()  # Validate existing authority; never silently create a budget.
    credits = SearchCreditBudget(credits_path, dollar_guard=SearchDollarGuard(shared))
    credits.status()  # An explicit separate credit grant must already exist.
    transport = TavilySearchBackend(credits, sender=sender, key_loader=key_loader,
                                    allow_network=allow_network)
    cached = CachedSearchBackend(transport, root / 'broad-search' / 'queries',
                                 'tavily-basic-general-v1')
    discovery = RawSourceDiscovery(gateway, cached, 'tavily-basic-general-v1',
                                   max_searches=max_searches, max_results=max_results)
    return BroadResearch(gateway, discovery, planner,
                         DiscoveryCache(root / 'broad-search' / 'sources'),
                         fetcher=fetcher, allow_network=allow_network,
                         max_sources=max_sources)
