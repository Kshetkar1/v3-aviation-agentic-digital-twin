#!/usr/bin/env python3
"""Run one explicitly authorized recovery phase; no automatic retry."""
import argparse,json,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from v3.third_case_recovery import run_recovery_phase
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--manifest',required=True);p.add_argument('--authorization',required=True)
    a=p.parse_args();print(json.dumps(run_recovery_phase(a.manifest,a.authorization),default=str))
