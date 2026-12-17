"""Conservative lexical topical admission, not a semantic relevance judge.

Only source-body words count. Query boilerplate is ignored and a minimum coverage of
remaining topic terms must occur. This can reject useful paraphrases; it never
asserts that a matched source proves a claim.
"""
import re

METHOD_ID = 'query_topic_body_gate_v1'
_STOP = frozenset('a an and are as at be by can could for from how in into is it of on or that the their this to under use using what when where which with without about find search online web information reference references source sources textbook textbooks manual manuals guide guides general engineering principle principles procedure procedures practice practices best explain understanding relevant overview aviation aircraft airport airports standard standards control position coordination'.split())

def _term(word):
    # 'Holding' (a maneuver/position) must not collapse into cargo 'holds'.
    if word == 'holding':
        return word
    if word.endswith('ies') and len(word) > 5:
        return word[:-3] + 'y'
    if word.endswith('ing') and len(word) > 6:
        return word[:-3]
    if word.endswith('s') and not word.endswith('ss') and len(word) > 4:
        return word[:-1]
    return word

def terms(text):
    text = re.sub(r'\bpush[\s-]+back\b', 'pushback', text.lower())
    return tuple(dict.fromkeys(_term(w) for w in re.findall(r'[a-z]{3,}', text)
                               if w not in _STOP))

def assess(text, query):
    query_terms = terms(query)
    body_terms = set(terms(text))
    matched = [term for term in query_terms if term in body_terms]
    # Require two distinct concepts for longer queries, while permitting
    # short specific queries. More query detail does not raise this threshold. Never score headings/snippets in place of body.
    required = 1 if len(query_terms) <= 2 else 2
    allowed = bool(query_terms and len(matched) >= required)
    return {'method_id': METHOD_ID, 'allowed': allowed,
            'reason': 'query_topic_body_match' if allowed else 'insufficient_query_topic_body_match',
            'query_terms': list(query_terms), 'matched_terms': matched,
            'required_matches': required,
            'limitation': 'Lexical admission only; not semantic relevance or claim verification.'}
