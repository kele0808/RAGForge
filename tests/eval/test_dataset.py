import json

import pytest

from rag.eval.dataset import load_dataset

QUESTION = {"question": "q", "expected_chunk_ids": ["a"]}
PASSAGE = {"chunk_id": "a", "content": "Alpha"}


def dataset(tmp_path, questions, passages):
    files = []
    for name, rows in (("questions", questions), ("passages", passages)):
        path = tmp_path / name
        path.write_text("".join(json.dumps(row) + "\n" for row in rows))
        files.append(path)
    return load_dataset(*files)


@pytest.mark.parametrize(
    ("questions", "passages"),
    [
        ([], [PASSAGE]),
        ([QUESTION], []),
        ([QUESTION, QUESTION], [PASSAGE]),
        ([QUESTION], [PASSAGE, PASSAGE]),
        ([QUESTION], [dict(PASSAGE, chunk_id="b")]),
        ([QUESTION], [dict(PASSAGE, content=" ")]),
        ([dict(QUESTION, question=" ")], [PASSAGE]),
        ([dict(QUESTION, expected_chunk_ids=[])], [PASSAGE]),
        ([dict(QUESTION, expected_chunk_ids=["a", "a"])], [PASSAGE]),
        ([dict(QUESTION, question="sensitive", typo="oops")], [PASSAGE]),
    ],
)
def test_invalid_annotation_fails_without_disclosing_data(
    tmp_path, questions, passages
):
    with pytest.raises(ValueError) as error:
        dataset(tmp_path, questions, passages)
    assert "sensitive" not in str(error.value)


def test_digest_binds_both_inputs(tmp_path):
    original = dataset(tmp_path, [QUESTION], [PASSAGE])
    assert original == dataset(tmp_path, [QUESTION], [PASSAGE])
    assert (
        original.digest
        != dataset(tmp_path, [QUESTION], [dict(PASSAGE, content="new")]).digest
    )
    assert (
        original.digest
        != dataset(tmp_path, [dict(QUESTION, question="new")], [PASSAGE]).digest
    )
