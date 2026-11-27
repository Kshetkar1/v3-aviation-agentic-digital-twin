"""Prepare metadata only. Never print or save source narrative contents."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from v3.real_cohort import prepare, scan_source_manifest, save_preparation


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-manifest", type=Path, required=True)
    parser.add_argument("--staging-root", type=Path, required=True)
    parser.add_argument("--seed", required=True)
    parser.add_argument("--training-only-event", action="append", default=[])
    parser.add_argument("--output-root", type=Path)
    parser.add_argument("--inspect-only", action="store_true")
    args = parser.parse_args()
    metadata = scan_source_manifest(args.source_manifest, args.staging_root)
    cohort = prepare(metadata, args.seed, args.training_only_event)
    summary = {"counts": cohort["counts"], "evaluation_ready": False,
               "narrative_text_saved": False, "cohort_sha256": cohort["cohort_sha256"]}
    if not args.inspect_only:
        summary["saved_directory"] = str(save_preparation(cohort, args.output_root))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
