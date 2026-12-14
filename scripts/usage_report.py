"""Summarize provider smoke receipts. Optional USD prices per million tokens, keyed by exact model."""
import argparse
from collections import defaultdict
from decimal import Decimal
import json
from pathlib import Path


def summarize(rows, rates):
    totals = defaultdict(lambda: {"attempts":0, "metered":0, "input":0, "output":0})
    for row in rows:
        entry = totals[row["model"]]
        entry["attempts"] += 1
        usage = row.get("usage", {})
        if "promptTokenCount" in usage and "candidatesTokenCount" in usage:
            entry["metered"] += 1
            entry["input"] += usage["promptTokenCount"]
            entry["output"] += usage["candidatesTokenCount"] + usage.get("thoughtsTokenCount",0)
    for name, entry in totals.items():
        if name in rates and entry["metered"]:
            cost = sum(Decimal(str(rates[name][key])) * entry[key] for key in ("input", "output"))
            entry["estimated_metered_usd"] = str(cost / 1000000)
    return dict(totals)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("ledger",type=Path)
    cli.add_argument("--rates",type=Path,help='JSON in USD per million, e.g. {"model-id":{"input":1,"output":2}}')
    args = cli.parse_args()
    print(json.dumps(summarize(json.loads(args.ledger.read_text()),
                               json.loads(args.rates.read_text()) if args.rates else {}),indent=2))
