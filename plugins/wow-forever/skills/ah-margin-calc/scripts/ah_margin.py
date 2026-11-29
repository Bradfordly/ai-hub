#!/usr/bin/env python3
"""Rank crafts by profit: sell on the AH vs disenchant.

Usage: python3 ah_margin.py prices.csv recipes.json [--top 10] [--cut 0.05]
"""
import argparse
import csv
import json


def load_prices(path):
    prices = {}
    with open(path, newline="") as f:
        for row in csv.DictReader(f):
            try:
                prices[row["item"].strip().lower()] = float(row["price"])
            except (KeyError, ValueError, AttributeError):
                continue
    return prices


def value(items, prices, missing, cut=0.0):
    """Sum price * qty over items, net of cut. Returns None if any price is missing."""
    total, ok = 0.0, True
    for item, qty in items.items():
        price = prices.get(item.strip().lower())
        if price is None:
            missing.add(item)
            ok = False
        else:
            total += price * qty * (1 - cut)
    return total if ok else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("prices")
    ap.add_argument("recipes")
    ap.add_argument("--top", type=int, default=10)
    ap.add_argument("--cut", type=float, default=0.05, help="AH cut on sales")
    a = ap.parse_args()

    prices = load_prices(a.prices)
    with open(a.recipes) as f:
        recipes = json.load(f)

    rows, missing = [], set()
    for r in recipes:
        # Evaluate every leg before skipping, so all missing prices get reported.
        cost = value(r["mats"], prices, missing)
        ah = value({r["output"]: r.get("qty", 1)}, prices, missing, a.cut)
        de = value(r["de"], prices, missing, a.cut) if r.get("de") else None
        options = [(v, k) for v, k in ((ah, "sell"), (de, "disenchant")) if v is not None]
        if cost is None or not options:
            continue
        best, route = max(options)
        rows.append((best - cost, r["name"], cost, ah, de, route))

    rows.sort(key=lambda row: row[0], reverse=True)
    fmt = lambda v: "-" if v is None else f"{v:.2f}g"
    print(f"{'Recipe':32} {'Cost':>9} {'AH net':>9} {'DE EV':>9} {'Route':>10} {'Profit':>9} {'Margin':>7}")
    for prof, name, cost, ah, de, route in rows[: a.top]:
        margin = f"{prof / cost * 100:.0f}%" if cost else "-"
        print(f"{name[:32]:32} {fmt(cost):>9} {fmt(ah):>9} {fmt(de):>9} {route:>10} {fmt(prof):>9} {margin:>7}")
    if missing:
        print("\nNo price for: " + ", ".join(sorted(missing)))
    print("Deposits not included (lost only on unsold auctions).")


if __name__ == "__main__":
    main()
