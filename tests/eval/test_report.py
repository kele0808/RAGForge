import csv

import pytest

from rag.eval.report import FIELDS, append_report


def test_append_once_per_run_and_reject_schema_drift(tmp_path):
    path = tmp_path / "reports" / "metrics.csv"
    row = dict.fromkeys(FIELDS, "1")
    append_report(path, row)
    append_report(path, row)
    assert list(csv.DictReader(path.read_text().splitlines())) == [row, row]
    for broken in ("old,schema\n", ",".join(FIELDS) + "\npartial"):
        path.write_text(broken)
        with pytest.raises(ValueError):
            append_report(path, row)
        assert path.read_text() == broken


def test_preflight_rejects_old_report_before_paid_run(tmp_path):
    from rag.eval.report import check_report

    path = tmp_path / "old.csv"
    path.write_text("old,schema\n")
    with pytest.raises(ValueError):
        check_report(path)


def test_reject_formula_in_configurable_model_name(tmp_path):
    path = tmp_path / "eval.csv"
    row = dict.fromkeys(FIELDS, "1")
    row["rerank_model"] = " =1+1"
    with pytest.raises(ValueError):
        append_report(path, row)
    assert not path.exists()


def test_pre_step15_csv_is_preserved_with_actionable_diagnostic(tmp_path):
    from rag.eval.report import check_report

    old = tmp_path / "old.csv"
    previous = (
        ",".join(field for field in FIELDS if field != "han_bigram_enabled") + "\n"
    )
    old.write_text(previous)
    for operation in (
        lambda: check_report(old),
        lambda: append_report(old, dict.fromkeys(FIELDS, "1")),
    ):
        with pytest.raises(ValueError, match="new --out"):
            operation()
        assert old.read_text() == previous
