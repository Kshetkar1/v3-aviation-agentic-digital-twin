"""Explicit, development-only identity for screened broader research."""
from copy import deepcopy
from .model_contracts import digest

FIELDS = {'schema_version', 'method_id', 'source_policy_sha256', 'screening_sha256',
          'backend_id', 'max_searches', 'max_results', 'max_sources', 'passage_limit',
          'query_policy_id', 'planner_models_sha256', 'formal_evaluation_eligible', 'sha256'}


def validate_broad_method(value):
    if type(value) is not dict or set(value) != FIELDS:
        raise ValueError('Complete broad research method identity required.')
    if (value['schema_version'] != 1 or value['method_id'] != 'screened_broad_research_v1'
            or value['backend_id'] != 'tavily-basic-general-v1'
            or value['query_policy_id'] != 'shared_generic_role_query_v1'
            or value['formal_evaluation_eligible'] is not False):
        raise ValueError('Unsupported development research method.')
    for key in ('source_policy_sha256', 'screening_sha256', 'planner_models_sha256'):
        if type(value[key]) is not str or len(value[key]) != 64 or any(c not in '0123456789abcdef' for c in value[key]):
            raise ValueError('Invalid research method fingerprint.')
    for key, maximum in [('max_searches',100), ('max_results',5), ('max_sources',5), ('passage_limit',50000)]:
        if type(value[key]) is not int or not 1 <= value[key] <= maximum:
            raise ValueError('Invalid research method bound.')
    if value['sha256'] != digest({k:v for k,v in value.items() if k != 'sha256'}):
        raise ValueError('Research method fingerprint differs.')
    return deepcopy(value)


def method_record(research):
    value = {'schema_version':1, 'method_id':'screened_broad_research_v1',
             'source_policy_sha256':research.gateway.policy_sha256,
             'screening_sha256':research.gateway.index_sha256,
             'backend_id':research.discovery.backend_id,
             'max_searches':research.discovery.max_searches,
             'max_results':research.discovery.max_results,
             'max_sources':research.max_sources, 'passage_limit':research.passage_limit,
             'query_policy_id':research.planner.method_id,
             'planner_models_sha256':research.planner.models_sha256,
             'formal_evaluation_eligible':research.formal_evaluation_eligible}
    value['sha256']=digest(value)
    return validate_broad_method(value)
