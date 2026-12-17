"""Pure, opt-in model/effort proposals for a separately recorded experiment.

This module never constructs a provider, reserves money, reads a credential,
changes production settings, or executes an engine stage. A future adapter must
use the same explicit stage for packing, preview, budget and the sent request.
"""
from copy import deepcopy
import json

from .model_contracts import digest
from .providers import completion_request_body


class StageModelPolicyError(ValueError):
    pass


VARIANTS = ("baseline_v1", "sol_model_only_v1", "selective_effort_only_v1", "mixed_candidate_v1")
ROLES = ("mechanical", "electrical", "avionics", "weather", "aerodynamics",
         "structures", "operations", "airports_atc", "maintenance", "general")
ASTRA_STAGES = ("coordinate", "research_plan", *("specialist:" + r for r in ROLES),
                "synthesize", "explanation_graph", "encode", "decode", "decode_revision")
FABLE_STAGES = ("coordinate", "final_review", "final_review_recheck")
JEV_STAGES = ("score", "binary_probability")
SUPPORTED_BASELINE = {
    "astra": {"provider": "openai", "model_id": "gpt-6.2-astra"},
    "fable": {"provider": "anthropic", "model_id": "claude-fable-5-2"},
    "jev": {"provider": "jev", "model_id": "jev-1.14.0"},
}
SOL = "gpt-6.2-sol"


def _require(ok, message):
    if not ok:
        raise StageModelPolicyError(message)


def _model_map(configuration):
    _require(type(configuration) is dict and type(configuration.get("models")) is dict,
             "Supply the original model configuration.")
    models = configuration["models"]
    _require(set(models) == set(SUPPORTED_BASELINE), "The two coordinators and pinned Jev are required.")
    try:
        selected = {actor: {k: models[actor][k] for k in ("provider", "model_id")}
                    for actor in SUPPORTED_BASELINE}
    except (KeyError, TypeError):
        raise StageModelPolicyError("Every actor needs its provider and model identity.") from None
    _require(selected == SUPPORTED_BASELINE,
             "This experiment only covers the explicitly supported original model identities.")
    return deepcopy(selected)


def stage_model_profile(configuration, variant="baseline_v1"):
    """Create a canonical experiment proposal; no proposal is a live admission."""
    baseline = _model_map(configuration)
    _require(type(variant) is str and variant in VARIANTS, "Unknown stage-model experiment.")
    stages = {}
    for actor, names in (("astra", ASTRA_STAGES), ("fable", FABLE_STAGES), ("jev", JEV_STAGES)):
        for stage in names:
            selection = {**baseline[actor], "reasoning_effort": None if actor == "jev" else "low",
                         "max_output_tokens": None if actor == "jev" else 6000}
            if actor == "astra":
                if variant in {"sol_model_only_v1", "mixed_candidate_v1"}:
                    selection["model_id"] = SOL
                if variant in {"selective_effort_only_v1", "mixed_candidate_v1"}:
                    if stage.startswith("specialist:"):
                        selection["reasoning_effort"] = "medium"
                    elif stage in {"synthesize", "encode", "decode", "decode_revision"}:
                        selection["reasoning_effort"] = "high" if stage == "synthesize" else "medium"
                        if variant == "mixed_candidate_v1":
                            selection["model_id"] = baseline["astra"]["model_id"]
            stages[actor + "/" + stage] = selection
    value = {
        "schema_version": 1, "profile_id": variant, "scope": "offline_development_proposal",
        "baseline_models": baseline, "stages": stages,
        "invariants": {"coordinators": ["fable", "astra"], "general_always_included": True,
                       "forward_all_generated_candidates": True, "jev_pinned": True,
                       "source_rules_unchanged": True, "numerical_admission_unchanged": True,
                       "independent_semantic_evaluator_separate": True},
    }
    value["sha256"] = digest(value)
    return value


def validate_stage_model_profile(profile):
    """Reject changed scope, stage lists, identities or effort, even if resealed."""
    _require(type(profile) is dict and type(profile.get("schema_version")) is int,
             "Supply a canonical stage-model profile.")
    expected = stage_model_profile({"models": profile.get("baseline_models")}, profile.get("profile_id"))
    _require(profile == expected, "The stage-model profile differs from the frozen experiment definition.")
    return deepcopy(expected)


def resolve_stage(profile, actor, stage):
    """Return the explicit selection for a known stage; no hidden fallback."""
    profile = validate_stage_model_profile(profile)
    _require(type(actor) is str and type(stage) is str, "Actor and stage must be explicit strings.")
    key = actor + "/" + stage
    _require(key in profile["stages"], "This actor/stage is outside the experiment scope.")
    return {"actor": actor, "stage": stage, "profile_sha256": profile["sha256"],
            **deepcopy(profile["stages"][key])}


def prepare_stage_request(profile, configuration, actor, stage, task):
    """Build and seal an exact generative envelope, without sending it.

    Historical learning and the semantic evaluator are intentionally outside
    this scope. Jev's own score/parameter builders remain separate and pinned.
    """
    profile = validate_stage_model_profile(profile)
    _require(_model_map(configuration) == profile["baseline_models"],
             "The supplied baseline configuration changed.")
    selection = resolve_stage(profile, actor, stage)
    _require(actor != "jev", "Pinned Jev requests use their existing purpose-specific builders.")
    _require(type(task) is dict, "A complete task object is required.")
    try:
        encoded = json.dumps(task, ensure_ascii=False, allow_nan=False)
        byte_count = len(encoded.encode())
    except (TypeError, ValueError, RecursionError, UnicodeError):
        raise StageModelPolicyError("Task data must be finite JSON.") from None
    _require(byte_count <= 2_000_000, "The task exceeds this offline proposal's capacity.")
    config = deepcopy(configuration)
    config["models"][actor]["model_id"] = selection["model_id"]
    request = completion_request_body(config, actor, deepcopy(task))
    if selection["provider"] == "openai":
        request["reasoning"] = {"effort": selection["reasoning_effort"]}
    else:
        request["output_config"] = {"effort": selection["reasoning_effort"]}
    value = {"schema_version": 1, "selection": selection, "task_sha256": digest(task),
             "request": request, "request_sha256": digest(request),
             "execution_enabled": False}
    value["sha256"] = digest(value)
    return value


def validate_prepared_request(profile, configuration, actor, stage, task, prepared):
    expected = prepare_stage_request(profile, configuration, actor, stage, task)
    _require(prepared == expected, "Prepared request does not match its exact task, stage and profile.")
    return deepcopy(expected)


def verify_response_model(prepared, response_metadata, *, profile, configuration, actor, stage, task):
    """Rebind to trusted inputs before the post-save served-model check.

    A future runner must load these expected inputs from its own verified
    manifest and preserve the raw response/failure itself. A freshly resealed
    arbitrary request is not accepted merely because the server echoed it.
    """
    expected = validate_prepared_request(profile, configuration, actor, stage, task, prepared)
    model = expected["request"]["model"]
    _require(type(response_metadata) is dict and
             response_metadata.get("model") == model,
             "The served model differs from the exact requested model.")
    return True
