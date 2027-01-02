"""Small artificial fixtures verify offsets and partitioning, not model quality."""

import pytest

from rag.eval.dataset import EvaluationInputError
from rag.eval.xquad import load_holdout, partition


def paragraphs():
    return [
        {
            "context": f"  段{i}📝证据  ",
            "qas": [
                {
                    "id": str(i),
                    "question": f"第{i}段？",
                    "answers": [{"answer_start": len(f"  段{i}📝"), "text": "证据"}],
                }
            ],
        }
        for i in range(20)
    ]


def test_partition_excludes_all_ambiguous_questions_and_maps_unicode():
    data = paragraphs()
    data[7]["qas"][0]["question"] = " 第6段？"
    docs, cases = partition(data)
    assert len(docs) == 2 and len(cases) == 8
    assert docs[0].startswith("段5📝证据\n\n段6")
    assert cases[-1][1].source == "1"
    for question, span in cases:
        assert question != "第6段？"
        assert docs[int(span.source)][span.start : span.end] == "证据"


@pytest.mark.parametrize("corruption", ["context", "id", "question", "span"])
def test_leakage_and_misaligned_annotations_stop_evaluation(corruption):
    data = paragraphs()
    if corruption == "context":
        data[5]["context"] = data[0]["context"]
    elif corruption == "span":
        data[5]["qas"][0]["answers"][0]["answer_start"] -= 1
    else:
        data[5]["qas"][0][corruption] = data[0]["qas"][0][corruption]
    with pytest.raises(EvaluationInputError):
        partition(data)


def test_wrong_revision_fails_before_json_or_database(tmp_path):
    path = tmp_path / "sensitive"
    path.write_bytes(b"not-json")
    with pytest.raises(EvaluationInputError, match="digest") as exc:
        load_holdout(path)
    assert "sensitive" not in str(exc.value)
