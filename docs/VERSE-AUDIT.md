# Parth verse audit · 15 December 2026

## What is covered

All 701 references in the bundled edition resolve exactly, with Sanskrit and transliteration across 18 chapters. This edition includes the opening question at 13.1. The numbering check does not establish textual fidelity across editions.

483 of 701 entries (68.9%) have eligible English translations. Of 487 flagged as checked against scans, four remain excluded for OCR problems (3.27, 6.26, 6.31 and 12.8). The remaining 214 have no approved translation. Exact lookup in Explore shows original text and transliteration when a translation is unavailable. Live search excludes all 218 such entries. The checks use existing verification flags. No independent editorial review was performed.

## How often did a related verse match?

The frozen suite has 336 prompts across development, held-out and pilot sets. On the 75 answerable held-out questions a hit means at least one expected eligible reference was present.

| Language | First three results | First five results |
|---|---:|---:|
| English | 12/25 | 15/25 |
| Hindi | 8/25 | 8/25 |
| Hinglish | 9/25 | 11/25 |
| Combined | 29/75 (38.7%) | 34/75 (45.3%) |

The first result matched on 22/75. Search returned no results on 8/15 unsupported questions, leaving seven potentially misleading matches. The alternative retriever scored 31/75 in the first five and stayed disabled. These figures measure raw queries against a fixed answer key. Other interpretations may be valid. Live can rephrase a question or omit a tool call. Neither spoken answers nor generated explanations receive an accuracy score from this test.

## Recommended release gate

Keep access private. First review the four quarantined passages against scans and complete the remaining translations. Have bilingual reviewers label fresh natural questions, including ambiguous and unrelated ones. Compare multilingual search and reranking against this baseline on unseen examples. Check source support separately for generated explanations and recorded synthetic Live turns.

## Reproduce locally

Run `python -m scripts.audit_verses` for catalog coverage and the Live search function. Run `python benchmarks/retrieval/run.py --split all --check` for the frozen comparisons and `python -m pytest -q tests/test_talk.py` for integration tests.
