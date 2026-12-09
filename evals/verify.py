"""Check artifacts from a real Agent execution against separately generated results."""
import argparse
import json
from pathlib import Path

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument("--workspace",type=Path,required=True)
parser.add_argument("--reference-replay",type=Path,required=True)
args=parser.parse_args()

statuses=[]
for task,reference in (("stm","03-stm-ab"),("rp","04-rp-fault"),("ads","06-ads-model")):
    path=args.workspace/"evidence"/task
    try:
        actual=json.loads((path/"report.json").read_text(encoding="utf-8"))
        expected=json.loads((args.reference_replay/reference/"report.json").read_text(encoding="utf-8"))
        same=actual==expected and (path/"report.html").stat().st_size>200
        statuses.append({"scenario":task,"matched":same,"verdict":actual.get("verdict")})
    except (OSError, ValueError) as exc:
        statuses.append({"scenario":task,"matched":False,"error":str(exc)})
passed=all(r["matched"] for r in statuses)
print(json.dumps({"matched":passed,"scenarios":statuses},ensure_ascii=False))
raise SystemExit(0 if passed else 1)
