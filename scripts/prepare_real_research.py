"""Prepare real-source report memory and review tasks; no model calls."""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from v3.real_research import RealResearchStore, iter_source_reports, load_cohort, prepare_package


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cohort", required=True, type=Path)
    parser.add_argument("--source-manifest", required=True, type=Path)
    parser.add_argument("--staging-root", required=True, type=Path)
    parser.add_argument("--output-root", type=Path)
    args = parser.parse_args()
    cohort = load_cohort(args.cohort)
    directory = prepare_package(cohort, iter_source_reports(cohort, args.source_manifest, args.staging_root), args.output_root)
    summary = RealResearchStore(directory).summary()
    print(json.dumps({"saved_directory": str(directory), "counts": summary["counts"],
                      "evaluation_ready": summary["evaluation_ready"], "provider_calls": 0}, indent=2))


if __name__ == "__main__":
    main()
