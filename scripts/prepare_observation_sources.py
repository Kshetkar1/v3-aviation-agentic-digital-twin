#!/usr/bin/env python3
"""Prepare private, unapproved narrative material for an existing study package."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from v3.real_research import RealResearchStore
from v3.observation_review import prepare_review_sources


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--package',type=Path,required=True)
    parser.add_argument('--source-sqlite',type=Path,required=True)
    args=parser.parse_args()
    result=prepare_review_sources(RealResearchStore(args.package),args.source_sqlite)
    print(json.dumps(result,indent=2))


if __name__=='__main__':main()
