"""Prepare the same isolated, self-contained input for each model-host combination."""
import argparse
import shutil
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"examples"))
from run_examples import run  # noqa: E402

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument("--source-replay",type=Path,required=True)
parser.add_argument("--out",type=Path,required=True)
args=parser.parse_args()
args.out.mkdir(parents=True,exist_ok=False)
if not (args.source_replay/"inputs/stm-optimized.csv").is_file():
    run(args.source_replay)
shutil.copytree(ROOT/"acquisition-verify",args.out/".agents/skills/acquisition-verify",
                ignore=shutil.ignore_patterns("__pycache__","*.pyc"))
(args.out/"inputs").mkdir()
families=["stm-base","stm-optimized","rp-fault","ads-model"]
for k in families:
    for suffix in (".json",".csv"):
        shutil.copy2(args.source_replay/"inputs"/(k+suffix),args.out/"inputs"/(k+suffix))
shutil.copy2(ROOT/"examples/design/front-end.enet",args.out/"front-end.enet")
shutil.copy2(ROOT/"evals/prompt.txt",args.out/"task.txt")
