"""Print a paired offline evidence comparison without per-question diagnostics."""

import json
import sys
from pathlib import Path

from rag.eval.dataset import EvaluationInputError
from rag.eval.evidence import compare


def main() -> int:
    if len(sys.argv) != 4:
        print("Usage: compare_evidence.py GOLD BASELINE CANDIDATE", file=sys.stderr)
        return 2
    try:
        report = compare(*(Path(arg) for arg in sys.argv[1:]))
    except EvaluationInputError:
        print("Invalid evaluation input", file=sys.stderr)
        return 2
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
