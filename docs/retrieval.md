# Retrieval release decision

**Keep the established ranking and compile the keyword patterns once.** This changes lookup cost while preserving the top five in every one of 336 comparisons. The new candidate remains outside the app in `benchmarks/retrieval/candidate.py`. It added spelling variants, teaching-specific hints and a minimum evidence threshold. The threshold discarded too many valid questions.

## What the data supports

The test set contains 25 answerable and five unsupported scenarios. Each has English, Hindi and Hinglish versions. Count a hit if any proposed reference appears in the first k candidates. MRR@5 averages the inverse position of the first hit and gives misses zero. Abstention here only means the retriever returned an empty list.

| Offline method | Hit@1 | Hit@5 | MRR@5 | Valid prompts left empty | Correctly empty on unsupported prompts |
|---|---:|---:|---:|---:|---:|
| English BM25 | 5/75 | 14/75 | 0.1042 | 28/75 | 9/15 |
| Original topic index + BM25 | 22/75 | 34/75 | 0.3442 | 13/75 | 8/15 |
| Experimental candidate | 24/75 | 31/75 | 0.3451 | 35/75 | 10/15 |
| Release build | 22/75 | 34/75 | 0.3442 | 13/75 | 8/15 |

| Hit@5 by language | English | Hindi | Hinglish |
|---|---:|---:|---:|
| English BM25 | 8/25 | 0/25 | 6/25 |
| Release build | 15/25 | 8/25 | 11/25 |
| Experimental candidate | 10/25 | 11/25 | 10/25 |

The candidate scored 179/180 on development examples versus 113/180 for the release algorithm. On the older 36-prompt portfolio demonstration it scored 35 versus 26. These large gains failed to transfer. The expansion rules were informed by the development set, and the demonstration is also familiar material. Neither should be used for marketing claims of answer accuracy.

One local sequential pass over the 90 test prompts measured 0.170 ms median and 0.226 ms p95 for the release retriever versus 0.685 and 0.754 ms for the original. Timings exclude initialization, network, transcription, Gemini, answer checking, speech and rendering. Rerun locally to measure noise. These timings do not predict live latency.

## Failure analysis

* **Prayer and distraction.** The Hindi question about planning tomorrow during prayer surfaced devotion verses. The prompt needs help with attention. Assess whether rewriting the user's dilemma rather than repeating its nouns helps.
* **Indirect requests.** The Hindi query about anonymously supporting a student returned nothing without the term for charity. Compare multilingual embeddings with the current index on a fresh test set.
* **Ambiguity.** The Hindi word for fruit in a devotional offering matched exam results. Add sense disambiguation and evaluate with contrast pairs before changing rankings.
* **Irrelevant requests.** The raw release retriever returned candidates on seven unsupported prompts. The app routes off-topic requests separately when a model is available. Do not interpret this table as an evaluation of that routing or of answer safety.

## Reproduce

Run from the repository root with Python 3.12. The benchmark needs only the standard library and checked-in assets.

```sh
python benchmarks/retrieval/run.py
python benchmarks/retrieval/run.py --split all --check --timing
python -m pytest -q tests/test_retrieval_release.py
python benchmarks/retrieval/run.py --review blind-review.tsv
```

The first command evaluates the development split. The second checks all inputs, rank lists, summaries and file hashes against [results.json](../benchmarks/retrieval/results.json). A change fails the check. Inspect the diff, document why the change is acceptable and only then refresh with `--split all --write`. Intentional ranking changes also require revisiting the explicit equivalence gate in the runner. The model-assisted English rewriting and topic hints are deliberately excluded. All methods share the same eligible corpus, excluding quarantined translations. This can change a historical score compared with the earlier portfolio corpus.

## Label lineage and review

[Development](../benchmarks/retrieval/dev.tsv) contains 70 synthetic scenarios with 10 unsupported. [Held-out](../benchmarks/retrieval/heldout.tsv) contains 30 further scenarios with five unsupported. All variants stay together. The candidate was frozen before writing and scoring the held-out examples. One AI author created the rules and examples, consulted the topic map and translations, and supplied provisional reference lists. Similar topics recur. The language variants are correlated. This is a regression study with a small, author-dependent holdout, not independent validation. The [legacy demonstration](../benchmarks/retrieval/pilot.tsv) is scored separately. Unavailable references are filtered there only.

For independent review, supply the blank TSV export and eligible translations to two bilingual reviewers without sharing model rankings. Each should mark one or more acceptable references or a dash for an unsupported request, provide a rationale and flag translation drift. Resolve disagreements before freezing a new split. Retire the current holdout to regression tests before tuning on its failures. For release claims, separately test provider-assisted answers, citation fidelity and multilingual voice input on consented samples.
