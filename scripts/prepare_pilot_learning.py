"""Prepare a bounded real development-pilot learning version.

Default is a source-only plan; --execute explicitly calls the saved Astra
connection. All historical content and response receipts stay in runtime/.
"""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from v3.engine import ROLES
from v3.real_cohort import digest
from v3.real_pilot import RealPilotStore
from v3.real_research import RealResearchStore
from v3.real_learning import learn_reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True)
    parser.add_argument("--stage", default="initial")
    parser.add_argument("--history-query", required=True)
    parser.add_argument("--history-limit", type=int, default=2)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    pilot = RealPilotStore()
    case = pilot.get_case(args.case)
    packet = pilot.stage_input(args.case, args.stage)
    sources = RealResearchStore(Path("runtime/real_research") / packet["provenance"]["package_id"])
    retrieval = sources.retrieve(args.history_query, args.history_limit,
                                 exclude_event_ids=packet["excluded_history_event_ids"],
                                 before_event_date=case["event_date"])
    reports = [sources.learning_report(item["report_id"]) for item in retrieval["receipts"]]
    planned_roles = [role["id"] for role in ROLES if any(role["id"] in report["recipients"] for report in reports)]
    plan = {"case_id": args.case, "stage_id": args.stage, "observation_sha256": digest(packet["narrative"]),
            "contract_sha256": packet["provenance"]["contract_sha256"],
            "history_query": args.history_query, "history_query_basis": "Terms selected from admitted current observations, before any predictions; this is a development selection policy.",
            "retrieval": {key: value for key, value in retrieval.items() if key != "historical_reports"},
            "planned_roles": planned_roles,
            "date_policy_limit": "Earlier accident dates, not independently verified report publication dates.",
            "execute": args.execute}
    if not args.execute:
        print(json.dumps({"status": "planned_only", "reports": len(reports), "maximum_calls": len(planned_roles),
                          "candidate_counts": retrieval["candidate_counts"], "provider_calls": 0}, indent=2))
        return
    from v3.providers import LiveProviders, model_configuration
    provider = LiveProviders()
    provider.preflight()
    model = model_configuration()["models"]["astra"]
    version = learn_reports(reports, retrieval["receipts"], ROLES, provider.complete,
                            {"actor": "astra", "provider": model["provider"], "model_id": model["model_id"]},
                            excluded_event_ids=packet["excluded_history_event_ids"], before_date=case["event_date"])
    plan.update(version_id=version["version_id"], execution=version["execution"])
    destination = Path("runtime/real_pilot/learning") / args.case
    destination.mkdir(parents=True, exist_ok=True)
    path = destination / (version["version_id"] + ".json")
    with path.open("x") as file:
        import os
        os.chmod(path, 0o600)
        json.dump(plan, file, ensure_ascii=False, indent=2)
    print(json.dumps({"status": "completed", "version_id": version["version_id"],
                      "calls_attempted": version["execution"]["calls_attempted"],
                      "roles_with_notes": sum(bool(state["after"]["notes"]) for state in version["role_states"].values()),
                      "plan_saved": str(path)}, indent=2))


if __name__ == "__main__":
    main()
