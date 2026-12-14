"""Offline, zero-key, reproducible multilingual retrieval evaluation."""
import argparse
import csv
import hashlib
import json
import math
import statistics
import sys
import time
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from benchmarks.retrieval.legacy import Retriever as Legacy
from benchmarks.retrieval.candidate import Retriever as Candidate
from parth.kb import KnowledgeBase
from parth.retrieve import Retriever

LANGS = ("en", "hi", "hinglish")
SPLITS = {"dev": (70, 10), "heldout": (30, 5), "pilot": (12, 0)}


class BM25(Legacy):
    def situations_in(self, text):
        return []


def cases(kb):
    seen_ids = set()
    seen_prompts = set()
    for split, (n, negatives) in SPLITS.items():
        with (HERE / f"{split}.tsv").open(encoding="utf8") as f:
            rows = list(csv.DictReader(f, delimiter="\t"))
        if len(rows) != n or sum(row["refs"] == "-" for row in rows) != negatives:
            raise ValueError(f"{split}: wrong split size or abstention count")
        for row in rows:
            topic = row["topic"]
            if not topic or (split != "pilot" and topic in seen_ids) or None in row:
                raise ValueError(f"{split}: duplicate or malformed scenario {topic}")
            seen_ids.add(topic)
            refs = row["refs"].split(",") if row["refs"] != "-" else []
            if len(set(refs)) != len(refs):
                raise ValueError(f"{topic}: duplicate reference")
            for ref in refs:
                if f"BG {ref}" not in kb.verses:
                    raise ValueError(f"{topic}: unknown reference {ref}")
            eligible = [r for r in refs if kb.verses[f"BG {r}"].answerable]
            if refs and not eligible or split != "pilot" and refs != eligible:
                raise ValueError(f"{topic}: unavailable label")
            for lang in LANGS:
                prompt = unicodedata.normalize("NFKC", row[lang]).strip()
                key = " ".join(prompt.casefold().split())
                if not prompt or key in seen_prompts:
                    raise ValueError(f"{topic}: duplicate or missing prompt")
                seen_prompts.add(key)
                yield split, topic, lang, prompt, eligible


def metrics(rows):
    positives = [r for r in rows if r["refs"]]
    negatives = [r for r in rows if not r["refs"]]
    ranks = [r["rank"] for r in positives]
    return dict(answerable=len(positives), hit1=ranks.count(1),
                hit5=sum(bool(r) for r in ranks),
                mrr5=round(statistics.mean(1 / r if r else 0 for r in ranks), 4),
                false_abstentions=sum(not r["top5"] for r in positives),
                unsupported=len(negatives),
                correct_abstentions=sum(not r["top5"] for r in negatives))


def hashes():
    paths = [HERE / f"{name}.tsv" for name in SPLITS]
    paths += [HERE / "candidate.py", HERE / "legacy.py", HERE / "run.py", ROOT / "parth/kb.py", ROOT / "parth/retrieve.py"]
    paths += [ROOT / "kb" / f"{name}.json" for name in
              ("situations", "chapters", "verses", "translations/swarupananda")]
    return {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}


def evaluate(splits, timing=False):
    kb = KnowledgeBase.load()
    prompts = list(cases(kb))
    summary, ranks = {}, []
    for label, model in (("bm25", BM25(kb)), ("legacy", Legacy(kb)), ("candidate", Candidate(kb)), ("production", Retriever(kb))):
        summary[label] = {}
        for subset in splits:
            rows, ms = [], []
            for split, topic, lang, prompt, refs in prompts:
                if split != subset:
                    continue
                start = time.perf_counter_ns()
                result, _ = model.search(prompt, k=5)
                ms.append((time.perf_counter_ns() - start) / 1e6)
                ids = [c.verse.ref for c in result]
                if len(ids) > 5 or len(ids) != len(set(ids)) or not all(c.verse.answerable for c in result):
                    raise RuntimeError("Invalid result list")
                rank = next((i for i, ref in enumerate(ids, 1) if ref in refs), None)
                rows.append(dict(split=split, model=label, topic=topic, lang=lang,
                                 refs=refs, top5=ids, rank=rank))
            ranks.extend(rows)
            summary[label][subset] = {
                lang: metrics([r for r in rows if lang == "all" or lang == r["lang"]])
                for lang in (*LANGS, "all")
            }
            print(label, subset, summary[label][subset]["all"])
            if timing:
                print(f"    local p50={statistics.median(ms):.3f}ms p95={sorted(ms)[math.ceil(.95*len(ms))-1]:.3f}ms")
    if summary["production"] != summary["legacy"]:
        raise RuntimeError("Production optimization changed baseline quality")
    baseline = [(r["topic"], r["lang"], r["top5"]) for r in ranks if r["model"] == "legacy"]
    actual = [(r["topic"], r["lang"], r["top5"]) for r in ranks if r["model"] == "production"]
    if actual != baseline:
        raise RuntimeError("Production ranking diverged from the accepted baseline")
    return dict(sha256=hashes(), summary=summary, ranks=ranks)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=(*SPLITS, "all"), default="dev")
    parser.add_argument("--timing", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true", help="Replace the full deterministic snapshot")
    mode.add_argument("--check", action="store_true", help="Require exact agreement with snapshot")
    parser.add_argument("--review", type=Path, help="Export prompts with blank label fields and exit")
    args = parser.parse_args()
    if args.review:
        with args.review.open("x", encoding="utf8", newline="") as f:
            out = csv.writer(f, delimiter="\t")
            out.writerow(["scenario", "language", "prompt", "refs_or_dash", "rationale"])
            for split, topic, lang, prompt, _ in cases(KnowledgeBase.load()):
                if split != "pilot":
                    out.writerow([topic, lang, prompt, "", ""])
        raise SystemExit(0)
    if (args.write or args.check) and args.split != "all":
        parser.error("Use --split all to write or check the snapshot.")
    report = evaluate(SPLITS if args.split == "all" else [args.split], args.timing)
    target = HERE / "results.json"
    if args.write:
        target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    if args.check and report != json.loads(target.read_text(encoding="utf8")):
        raise SystemExit("Retrieval inputs or outputs changed. Inspect before refreshing results.")
