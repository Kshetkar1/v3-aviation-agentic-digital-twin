"""Bounded final explanation validation and a separate Fable review.

Astra writes prose; immutable calculations remain authoritative. This review is
an additional model assessment, not independent evidence or proof of accuracy.
"""
from copy import deepcopy
import re


class FinalReviewError(ValueError):
    pass


WRITER_SCHEMA = {
    "status": "same computed/unavailable status as supplied Bayesian result",
    "summary": "plain-English overall interpretation without numbers",
    "diagnosis": {"summary": "what the current evidence supports, with uncertainty",
                  "observations": ["exact current-narrative quotation"],
                  "explanations": [{"candidate_id": "existing candidate id", "reasoning": "why this is plausible or uncertain; no numbers",
                                    "evidence": ["copy an entire string verbatim from this candidate's evidence list; no excerpts, shortening, merging, or reassignment"]}],
                  "limitations": ["missing evidence or model limitation"]},
    "prognosis": {"status": "same computed/unavailable status as supplied prognosis contract",
                  "summary": "future outlook only if modeled, otherwise explicitly unavailable; no numbers",
                  "limitations": ["forecast limitations or why it is unavailable"]}}
REVIEW_SCHEMA = {"verdict": "accept, revise, or reject",
                 "issues": [{"section": "summary, diagnosis, or prognosis", "problem": "specific issue", "correction": "requested correction"}],
                 "checks": {"evidence_supported": True, "contradictions_addressed": True,
                            "uncertainty_preserved": True, "probabilities_unchanged": True, "forecast_supported": True}}
CHECKS = set(REVIEW_SCHEMA["checks"])
NUMERICAL = re.compile(r"\d|%|\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|percent|percentage|half|quarter|double|twice)\b", re.I)
_REPORT_VERB = r"(?:describe[sd]?|identif(?:y|ies|ied)|report(?:s|ed)?|show(?:s|n)?|mention(?:s|ed)?|document(?:s|ed)?|establish(?:es|ed)?|confirm(?:s|ed)?|provide[sd]?|distinguish(?:es|ed)?)"
_ANAPHORIC_OBJECT = re.compile(
    r"\b(?:(?:do|does|did|has|have|had|can|could|would)\s+not\s+|cannot\s+|can't\s+)"
    r"(?:(?:explicitly|clearly|independently|reliably)\s+){0,2}" + _REPORT_VERB +
    r"\s+(?:(?:another|either)\s+)?(?P<one>one)(?=\s*(?:[.!?;,:]|$))", re.I)


_QUALITATIVE_CONTRIBUTORS = re.compile(
    r"\bwhether\s+more\s+than\s+(?P<one>one)"
    r"(?:\s+(?:cause|factor|mechanism))?\s+contributed\b", re.I)


def has_numerical_claim(text):
    """Keep number checks strict without treating referential 'one' as a count.

    Exempt only bounded nounless references such as 'does not describe one.'
    and 'does not distinguish either one', plus the qualitative uncertainty
    'whether more than one [cause/factor/mechanism] contributed'.
    Every other token is checked independently;
    a valid pronoun never masks a later quantity in the same sentence.
    """
    anaphors = {match.span("one") for pattern in (_ANAPHORIC_OBJECT, _QUALITATIVE_CONTRIBUTORS)
                for match in pattern.finditer(text)}
    return any(match.group().lower() != "one" or match.span() not in anaphors
               for match in NUMERICAL.finditer(text))

# Negation is evaluated separately for each certainty marker, within a bounded
# clause. Never delete text from 'neither' through a later affirmative clause.
_CLAUSE_BOUNDARY = re.compile(r"[.!?;,:\n]|\b(?:but|however|although|whereas|while|because|therefore|nevertheless|and|so)\b", re.I)
_CLAIM = re.compile(r"\b(?:confirm(?:s|ed)?|proves?|proven|proof|certain|certainly|definite|definitely|guarantee(?:s|d)?)\b", re.I)
_AUX = r"(?:is|are|was|were|be|been|being|has|have|had|can|could|yet|currently|ever|still|fully|independently|reliably|conclusively|definitely)"
_ADJECTIVE = r"(?:independent|verified|supporting|available|direct|current|reviewed|reliable|validated|physical|specific|definitive|actual|underlying|root|future|probable|known|single)"
_SUBJECT = r"(?:causes?|faults?|explanations?|mechanisms?|diagnos(?:is|es)|sources?|conclusions?|outcomes?|forecasts?|possibilit(?:y|ies)|hypothes(?:is|es)|evidence|measurements?|observations?|data|findings?|results?|analysis|tests?|models?)"
_DIRECT_NEGATION = re.compile(r"\b(?:cannot|can't|couldn't|wouldn't|not|never)\s+(?:" + _AUX + r"\s+){0,5}$", re.I)
_NEGATED_ARTICLE = re.compile(r"\bnot\s+(?:a|an|the)\s+(?:(?:fully|independently|reliably|conclusively)\s+){0,3}$", re.I)
_NEGATIVE_SUBJECT = re.compile(r"\bno\s+(?:" + _ADJECTIVE + r"\s+){0,4}" + _SUBJECT + r"\s+(?:" + _AUX + r"\s+){0,5}$", re.I)
_NONE_SUBJECT = re.compile(r"\bnone(?:\s+of\s+(?:the|these|those)\s+(?:" + _ADJECTIVE + r"\s+){0,4}" + _SUBJECT + r")?\s+(?:" + _AUX + r"\s+){0,5}$", re.I)
_NEITHER_SUBJECT = re.compile(r"\bneither\s+(?:[A-Za-z][A-Za-z'-]*\s+){0,18}$", re.I)
_NEGATIVE_ATTRIBUTIVE = re.compile(r"\bno\s+(?:(?:fully|independently|reliably|conclusively)\s+){0,3}$", re.I)


def _negated_marker(clause, match):
    before, after = clause[:match.start()], clause[match.end():]
    direct = _DIRECT_NEGATION.search(before)
    if (direct is None and match.group().lower() in {"definite", "confirmed", "proven", "certain"}
            and re.match(r"\s+" + _SUBJECT + r"\b", after, re.I)):
        # 'Not a confirmed cause' denies an attributive certainty claim. The
        # determiner is allowed only before a certainty adjective + known noun,
        # not across an arbitrary phrase that could hide an affirmative claim.
        direct = _NEGATED_ARTICLE.search(before)
    if direct:
        earlier = before[:direct.start()]
        if (_NEGATIVE_SUBJECT.search(earlier) or _NONE_SUBJECT.search(earlier)
                or _DIRECT_NEGATION.search(earlier)
                or (_NEITHER_SUBJECT.search(earlier) and not _CLAIM.search(earlier))):
            # 'No cause is not confirmed' is not ordinary uncertainty.
            return False
        return True
    if any(pattern.search(before) for pattern in (_NEGATIVE_SUBJECT, _NONE_SUBJECT, _NEGATIVE_ATTRIBUTIVE)):
        return True
    if _NEITHER_SUBJECT.search(before) and not _CLAIM.search(before):
        return True
    # Attributive certainty can itself be explicitly denied by its predicate:
    # 'A definite cause has not been established.' Keep that denial local.
    if match.group().lower() in {"definite", "confirmed", "proven", "certain"}:
        return bool(re.match(r"\s+" + _SUBJECT + r"\s+(?:(?:has|have|had|is|are|was|were)\s+)?(?:not|never)\s+(?:" + _AUX + r"\s+){0,4}(?:established|identified|found|shown|confirmed|proven)\b", after, re.I))
    return False


def has_confirmation_claim(text):
    """Conservative marker check; a model review still checks meaning/evidence."""
    for clause in _CLAUSE_BOUNDARY.split(text):
        if re.search(r"\b(?:not|never)\s+(?:(?:a|an|the)\s+)?(?:(?:yet|currently|entirely)\s+)?(?:unconfirmed|uncertain)\b", clause, re.I):
            return True
        if any(not _negated_marker(clause, match) for match in _CLAIM.finditer(clause)):
            return True
    return False


def has_future_assertion(text):
    """Distinguish an asserted forecast from a bounded inability to forecast."""
    unknown_question = re.compile(
        r"\b(?:(?:cannot|can't|couldn't|not\s+able\s+to|(?:do|does|did)\s+not)\s+(?:reliably\s+)?"
        r"(?:say|tell|predict|determine|know|establish)|(?:unknown|unclear|uncertain))\s+"
        r"(?:exactly\s+)?(?:what|whether|how|when|if)\s+(?:[A-Za-z][A-Za-z'-]*\s+){0,8}$", re.I)
    for clause in _CLAUSE_BOUNDARY.split(text):
        for match in re.finditer(r"\b(?:will|shall|certainly|guaranteed)\b", clause, re.I):
            word = match.group().lower()
            if word in {"guaranteed", "certainly"} and _negated_marker(clause, match):
                continue
            if word in {"will", "shall"} and unknown_question.search(clause[:match.start()]):
                continue
            return True
    return False


def _require(condition, message):
    if not condition:
        raise FinalReviewError(message)


def _text(value, name, limit=2000, prose=True):
    _require(type(value) is str and bool(value.strip()) and len(value) <= limit, name + " must be bounded nonempty text.")
    if prose:
        _require(not has_numerical_claim(value), "The final writer added a numerical statement. Calculated values must remain unchanged.")
    return value


def _texts(value, name, maximum=12, prose=True):
    _require(type(value) is list and len(value) <= maximum, name + " must be a bounded list.")
    for item in value:
        _text(item, name, prose=prose)


def validate_writer(draft, context, validate_summary):
    _require(type(draft) is dict and set(draft) == set(WRITER_SCHEMA), "The final writer returned unknown or missing fields.")
    expected = context["bayesian_result"]["status"]
    validated_summary = validate_summary({"status": draft["status"], "summary": draft["summary"]}, expected)
    diagnosis, prognosis = draft["diagnosis"], draft["prognosis"]
    _require(type(diagnosis) is dict and set(diagnosis) == set(WRITER_SCHEMA["diagnosis"]), "The final diagnosis explanation has unknown or missing fields.")
    _require(type(prognosis) is dict and set(prognosis) == set(WRITER_SCHEMA["prognosis"]), "The final prognosis explanation has unknown or missing fields.")
    _text(diagnosis["summary"], "Diagnosis summary")
    if expected == "unavailable":
        _require(not has_confirmation_claim(diagnosis["summary"]), "An unavailable diagnosis cannot claim confirmation.")
    _texts(diagnosis["observations"], "Reported observations", prose=False)
    _require(all(quote in context["current_narrative"] for quote in diagnosis["observations"]), "Final diagnosis observations must quote the current narrative exactly.")
    _texts(diagnosis["limitations"], "Diagnosis limitations")
    _require(bool(diagnosis["limitations"]), "The final diagnosis must retain limitations.")
    explanations = diagnosis["explanations"]
    _require(type(explanations) is list and len(explanations) <= 12, "Final explanations must be bounded.")
    candidates = {item["id"]: item for item in context["candidate_statements"]}
    _require(bool(explanations) or not candidates, "The final writer must explain at least a supplied candidate, not only format the result.")
    seen = set()
    for explanation in explanations:
        _require(type(explanation) is dict and set(explanation) == {"candidate_id", "reasoning", "evidence"}, "Final explanation fields are invalid.")
        identifier = explanation["candidate_id"]
        _require(type(identifier) is str and identifier in candidates and identifier not in seen, "A final explanation must name an existing, unique candidate.")
        seen.add(identifier)
        _text(explanation["reasoning"], "Candidate reasoning")
        if expected == "unavailable":
            _require(not has_confirmation_claim(explanation["reasoning"]), "An unavailable candidate explanation cannot claim confirmation.")
        _texts(explanation["evidence"], "Candidate evidence", prose=False)
        _require(all(quote in context["current_narrative"] and quote in candidates[identifier]["evidence"] for quote in explanation["evidence"]), "Final explanation evidence must remain bound to its original candidate and narrative.")
    expected_forecast = context["outcomes_contract"]["prognosis"]["status"]
    _require(prognosis["status"] == expected_forecast, "The final writer changed whether a future forecast was computed.")
    _text(prognosis["summary"], "Prognosis summary")
    _texts(prognosis["limitations"], "Prognosis limitations")
    _require(bool(prognosis["limitations"]), "The final prognosis must retain limitations.")
    if expected_forecast != "computed":
        _require(any(word in prognosis["summary"].lower() for word in ("unavailable", "not calculated", "not modeled")), "The final writer must explicitly retain unavailable prognosis.")
        _require(not has_confirmation_claim(prognosis["summary"]) and not has_future_assertion(prognosis["summary"]), "An unavailable prognosis cannot state a future outcome as certain.")
    result = deepcopy(draft)
    result["summary"] = validated_summary
    return result


def validate_review(review):
    _require(type(review) is dict and set(review) == set(REVIEW_SCHEMA), "The final reviewer returned unknown or missing fields.")
    _require(review["verdict"] in ("accept", "revise", "reject"), "The final review verdict is invalid.")
    checks, issues = review["checks"], review["issues"]
    _require(type(checks) is dict and set(checks) == CHECKS and all(type(v) is bool for v in checks.values()), "The final review checks must all be explicit booleans.")
    _require(type(issues) is list and len(issues) <= 12, "The final review issues must be bounded.")
    for issue in issues:
        _require(type(issue) is dict and set(issue) == {"section", "problem", "correction"}
                 and issue["section"] in ("summary", "diagnosis", "prognosis"), "A final review issue is malformed.")
        _text(issue["problem"], "Review issue", prose=False)
        _text(issue["correction"], "Review correction", prose=False)
    if review["verdict"] == "accept":
        _require(not issues and all(checks.values()), "A final review cannot accept unresolved issues or failed checks.")
    elif review["verdict"] == "revise":
        _require(bool(issues), "A revision must state what needs correction.")
    return deepcopy(review)


TARGET_FIDELITY_INSTRUCTION = (
    "Preserve the exact declared target, reference event and time boundary supplied in the task and model_target. "
    "Do not replace that target with a different or narrower time interval. Label any narrower mechanism as a hypothesis, "
    "not as the model target or the meaning of its probability. "
    "Treat unmeasured size, magnitude and detectability as unknown unless supplied reviewed evidence provides relevant "
    "measurements or detection limits. Do not infer small, large, substantial, detectable or undetectable from missing evidence, "
    "and do not claim comparative physical support from those unsupported qualifiers. Do not invent dimensions or physical behavior. ")

WRITER_INSTRUCTION = (TARGET_FIDELITY_INSTRUCTION +
    "Write the final structured diagnosis and prognosis explanation from the supplied evidence and calculations. "
    "Explain how observations support alternative candidate mechanisms, what conflicts, and what remains unknown. "
    "A highly scored reported fact is not automatically a cause. Jev estimates are not Bayesian posterior probabilities. "
    "Do not add candidates, evidence, causal certainty, numerical statements, or future events. Quote observations exactly. "
    "Use only existing candidate IDs. For each diagnosis.explanations[].evidence item, copy one entire string "
    "verbatim from that same candidate's evidence list. Do not shorten, excerpt, paraphrase, merge, or reassign "
    "evidence between candidates, even when a shorter phrase occurs in the narrative. If space is limited, "
    "select fewer complete evidence entries instead of abbreviating an entry. "
    "Keep the Bayesian status and prognosis status exactly as supplied. When a future event and horizon are not modeled, explicitly say prognosis is unavailable. "
    "Use no digits, percentages or number words in prose; the application appends immutable numeric results. "
    "For an invented model, explicitly say invented or toy and retain that applicability limitation.")
REVIEW_INSTRUCTION = (TARGET_FIDELITY_INSTRUCTION +
    "Independently review Astra's final explanation against the supplied current narrative, candidates and immutable model results. "
    "Check exact evidence support, contradictions, missing observations, uncertainty, numerical fidelity and forecast support. "
    "Flag target-time narrowing and unsupported size or detectability claims; request concrete corrections rather than accepting them. "
    "Do not mistake a Jev-scored reported fact for a diagnosis. Do not equate model probabilities with verified aircraft causes. "
    "If prognosis is unavailable, any asserted future event is an issue. This is a model review, not independent validation. "
    "Accept only if every check passes and there are no issues. Request revision with concrete corrections for fixable issues; reject unsupported conclusions that cannot be accepted.")


def review_final_explanation(draft, context, call, validate_summary, state):
    """Review once, optionally revise once and re-review once; no unbounded loop.

    ``call`` is the engine's existing logged provider-call helper. ``state`` is
    attached to the run before invocation so failures retain their exact stage.
    """
    state.update({"status": "running", "revision_limit": 1, "revision_count": 0,
                  "reviews": [], "writer": "astra", "reviewer": "fable",
                  "limitation": "A second model reviews the explanation; this is not independent scientific validation."})
    try:
        current = validate_writer(draft, context, validate_summary)
        state["initial_draft"] = deepcopy(current)
        for iteration in (0, 1):
            review = call("fable", "final_review" if iteration == 0 else "final_review_recheck",
                          REVIEW_INSTRUCTION, {"evidence_context": deepcopy(context), "draft": deepcopy(current)}, REVIEW_SCHEMA)
            reviewed = validate_review(review)
            state["reviews"].append(reviewed)
            if reviewed["verdict"] == "accept":
                state["status"] = "accepted"
                state["accepted_draft"] = deepcopy(current)
                return current
            if reviewed["verdict"] == "reject" or iteration == 1:
                state["status"] = "rejected"
                raise FinalReviewError("The final explanation was not accepted by Fable; the saved calculation remains unchanged.")
            state["revision_count"] = 1
            revision = call("astra", "decode_revision", WRITER_INSTRUCTION + " Correct the explicit review issues while preserving the evidence and numerical result.",
                            {"evidence_context": deepcopy(context), "draft": deepcopy(current), "review": deepcopy(reviewed)}, WRITER_SCHEMA)
            state["revised_draft"] = deepcopy(revision)
            current = validate_writer(revision, context, validate_summary)
    except Exception:
        if state["status"] != "rejected":
            state["status"] = "failed"
        raise
