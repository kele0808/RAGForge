"""Synthetic set arithmetic only. These cases are not business gold labels."""

import json
import subprocess
import sys

import pytest

from rag.eval.dataset import EvaluationInputError
from rag.eval.evidence import compare


def label(case, alternatives):
    return {"case_id": case, "scope": "private-revision", "alternatives": alternatives}


def result(case, cited, *, status=None):
    return {
        "case_id": case,
        "scope": "private-revision",
        "expanded": ["rule", "exception", "other", "limit"],
        "packed": ["rule", "exception", "other"],
        "cited": cited,
        "status": status or ("extracted" if cited else "no_evidence"),
    }


def write(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    return path


def test_equal_totals_hide_opposite_movements_and_partial_citations(tmp_path):
    alternatives = [["rule", "exception"], ["other", "limit"]]
    gold = write(
        tmp_path / "labels",
        [label("one", alternatives), label("two", alternatives), label("none", [])],
    )
    before = write(
        tmp_path / "a",
        [
            result("one", ["rule", "other"]),
            result("two", ["rule", "exception"]),
            result("none", []),
        ],
    )
    after = write(
        tmp_path / "b",
        [result("two", []), result("one", ["rule", "exception"]), result("none", [])],
    )
    output = compare(gold, before, after)
    assert output["gained"] == output["lost"] == 1 and output["net"] == 0
    for key in ["baseline", "candidate"]:
        row = output[key]
        assert row["expanded_complete"] == row["packed_complete"] == 2
        assert row["cited_complete"] == 1 and row["complete_rate"] == 0.5
        assert row["correct_refusals"] == 1 and row["false_answer_rate"] == 0
    assert output["candidate"]["false_refusals"] == 1
    assert output["baseline"]["partial_answers"] == 1
    assert "private-revision" not in json.dumps(output)
    assert output["sha256"]["baseline"] != output["sha256"]["candidate"]


def test_invalid_evidence_is_not_a_correct_refusal(tmp_path):
    gold = write(tmp_path / "g", [label("x", [])])
    before = write(tmp_path / "a", [result("x", ["rule"])])
    after = write(tmp_path / "b", [result("x", [], status="invalid_evidence")])
    report = compare(gold, before, after)
    assert report["baseline"]["false_answer_rate"] == 1
    assert report["candidate"]["complete_rate"] is None
    assert report["candidate"]["false_refusal_rate"] is None
    assert report["candidate"]["invalid"] == 1
    assert report["candidate"]["correct_refusals"] == report["gained"] == 0


@pytest.mark.parametrize(
    "patch",
    [
        {"scope": "different"},
        {"case_id": "wrong"},
        {"cited": ["limit"]},
        {"expanded": []},
        {"status": "unverified"},
        {"status": "extracted"},
        {"packed": ["rule", "rule"]},
        {"question": "private"},
        {"status": "invalid_evidence", "cited": ["rule"]},
    ],
)
def test_malformed_and_unpaired_runs_fail_closed(tmp_path, patch):
    gold = write(tmp_path / "g", [label("x", [["rule"]])])
    before = write(tmp_path / "a", [result("x", [])])
    after = write(tmp_path / "b", [result("x", []) | patch])
    with pytest.raises(EvaluationInputError):
        compare(gold, before, after)


@pytest.mark.parametrize(
    "bad",
    [
        "",
        '{"case_id":"private","case_id":"x","scope":"private-revision","alternatives":[]}',
        "duplicate",
        "empty_reason",
    ],
)
def test_cli_failure_never_prints_rows_or_paths(tmp_path, bad):
    gold = write(tmp_path / "private", [label("x", [])] * 2)
    if bad == "empty_reason":
        write(gold, [label("x", [[]])])
    elif bad != "duplicate":
        gold.write_text(bad)
    run = write(tmp_path / "a", [result("x", [])])
    proc = subprocess.run(
        [sys.executable, "scripts/compare_evidence.py", gold, run, run],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 2 and not proc.stdout
    assert "Invalid evaluation input" in proc.stderr and "private" not in proc.stderr


def test_cli_separates_budget_loss_from_selection_loss(tmp_path):
    gold = write(
        tmp_path / "gold", [label("x", [["rule", "exception"], ["other", "limit"]])]
    )
    before = write(tmp_path / "a", [result("x", ["other"]) | {"packed": ["other"]}])
    after = write(
        tmp_path / "b",
        [result("x", ["other", "limit"]) | {"packed": ["limit", "other"]}],
    )
    proc = subprocess.run(
        [sys.executable, "scripts/compare_evidence.py", gold, before, after],
        capture_output=True,
        text=True,
        check=True,
    )
    report = json.loads(proc.stdout)
    assert report["baseline"]["expanded_complete"] == 1
    assert report["baseline"]["packed_complete"] == 0
    assert report["candidate"]["cited_complete"] == report["gained"] == 1
    assert not proc.stderr and "private" not in proc.stdout


def test_refusal_rates_and_negative_regression(tmp_path):
    gold = write(
        tmp_path / "g",
        [label("one", [["rule"]]), label("two", [["rule"]]), label("missing", [])],
    )
    invalid = result("two", [], status="invalid_evidence")
    before = write(tmp_path / "a", [result("one", []), invalid, result("missing", [])])
    after = write(
        tmp_path / "b", [result("one", ["rule"]), invalid, result("missing", ["rule"])]
    )
    output = compare(gold, before, after)
    assert output["baseline"]["false_refusal_rate"] == 0.5
    assert output["candidate"]["false_refusal_rate"] == 0
    assert output["candidate"]["false_answer_rate"] == 1
    assert output["gained"] == output["lost"] == 1
