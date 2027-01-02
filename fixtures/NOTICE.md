# XQuAD Chinese subset

`eval.jsonl`, `eval-corpus.jsonl` and `eval-spans.jsonl` are adapted from [XQuAD](https://github.com/google-deepmind/xquad/tree/7d30520c717524000f0d9d2f9c10a069acd9d285) by Mikel Artetxe, Sebastian Ruder and Dani Yogatama, from professionally translated [SQuAD v1.1](https://rajpurkar.github.io/SQuAD-explorer/) material based on English Wikipedia. See [On the Cross-lingual Transferability of Monolingual Representations](https://aclanthology.org/2020.acl-main.421/).

All three JSONL files retain the [CC BY-SA 4.0 license](https://creativecommons.org/licenses/by-sa/4.0/), separate from the project's MIT code license. No endorsement is implied.

Source file [xquad.zh.json](https://raw.githubusercontent.com/google-deepmind/xquad/7d30520c717524000f0d9d2f9c10a069acd9d285/xquad.zh.json) has SHA-256 `691d0b3359bc6b8faa8de931dfdfe21d50a65861ae348e32a0d1a0190b0c8835`.

Changes are deterministic. Flatten data[].paragraphs[] in file order with zero-based index i. Keep each context where i modulo 10 is below 5, assigning ID xquad-zh- followed by i padded to three digits. When i modulo 10 is zero, keep the first question, copy its original QA ID to notes and use its source paragraph as the single positive. Omit answer spans from the questions file. Serialize each record as UTF-8 JSON on one line. Questions and contexts retain the source wording.

For each selected question, `eval-spans.jsonl` stores its QA ID and the half-open Unicode interval of answers[0]. Subtract the context's leading whitespace length from answer_start to align with the dataset loader, then add the length of the annotated answer for the exclusive end. The extraction verified each slice against the original answer text. The context experiment rotates each positive to position i modulo 5 within its group, where i is the zero-based question number. It joins the five trimmed paragraphs with two newlines and shifts the interval accordingly.

## Context holdout

The optional `--xquad-holdout` mode of `scripts/evaluate_context.py` uses the same pinned CC BY-SA 4.0 source file and authors above. Supply that original file locally. The repository does not redistribute the unused half as additional JSONL. Flatten all 240 paragraphs in source order. Keep indices with remainder 5 through 9 modulo 10 and join each consecutive set of five trimmed contexts in order with two newlines. Exclude all questions with repeated trimmed question text in this partition (seven pairs). Use answers[0] for each remaining QA and adjust the original offsets for trimming and joining. The script checks exact overlap of trimmed paragraphs, trimmed questions and QA IDs with the other partition. Topics and articles may still overlap. The aggregate report contains no question or passage text.

The Chinese lexical comparison uses the same unused paragraphs and unique questions. Each original trimmed paragraph remains one retrieval object. Its ID preserves the zero-based upstream paragraph number. The gold label is the QA's source paragraph. Reported one-based row numbers refer to the retained question order. The report's dataset fingerprint combines the SHA-256 digests of normalized question and passage JSONL, in that order.
