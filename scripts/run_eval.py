"""Run the evaluation suite from the command line and write a JSON report.

    py scripts/run_eval.py [num_questions]
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend import evaluation  # noqa: E402

n = int(sys.argv[1]) if len(sys.argv) > 1 else None
report = evaluation.run_eval(n)
out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "eval_report.json")
with open(out, "w", encoding="utf-8") as fh:
    json.dump(report, fh, indent=2)
print(json.dumps({"retrieval": report["retrieval"], "responsible_ai": report["responsible_ai"]}, indent=2))
for b in report["baselines"]:
    print(f"{b['system']:<16} acc={b['answer_accuracy']} faith={b['faithfulness']} p95={b['latency_p95_ms']}ms")
print("Full report:", out)
