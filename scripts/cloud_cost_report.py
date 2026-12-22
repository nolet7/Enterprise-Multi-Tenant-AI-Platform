"""Summarize normalized USD invoice lines; never import model estimates into this report."""
import argparse
import csv
import json
from collections import defaultdict
from decimal import Decimal, InvalidOperation

def report(rows, month):
    totals = defaultdict(Decimal)
    ownership = defaultdict(Decimal)
    seen = set()
    for row in rows:
        if row["month"] != month:
            continue
        if row["currency"] != "USD" or row["category"] not in {"infrastructure", "model", "observability", "other"}:
            raise ValueError("Expected USD and a recognized category")
        key = (row["provider"], row["line_id"])
        if not all(key) or key in seen or not row["service"]:
            raise ValueError("Missing or repeated invoice line")
        seen.add(key)
        try:
            amount = Decimal(row["net_cost_usd"])
        except InvalidOperation as exc:
            raise ValueError("Invalid cost") from exc
        if not amount.is_finite():
            raise ValueError("Nonfinite cost")
        tenant, app = row["tenant"].strip(), row["app"].strip()
        if app and not tenant:
            raise ValueError("Application ownership requires tenant ownership")
        totals[(row["provider"], row["category"], row["service"])] += amount
        ownership[(tenant or "UNALLOCATED", app or "UNALLOCATED")] += amount
    return {"month": month, "currency": "USD", "invoice_total": str(sum(totals.values(), Decimal(0))),
            "by_service": [{"provider": p, "category": c, "service": s, "net_cost_usd": str(v)} for (p,c,s),v in sorted(totals.items())],
            "by_ownership": [{"tenant": t, "app": a, "net_cost_usd": str(v)} for (t,a),v in sorted(ownership.items())]}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv_file")
    parser.add_argument("--month", required=True)
    args = parser.parse_args()
    with open(args.csv_file, newline="", encoding="utf-8-sig") as file:
        result = report(csv.DictReader(file), args.month)
    print(json.dumps(result, indent=2))

if __name__ == "__main__":
    main()
