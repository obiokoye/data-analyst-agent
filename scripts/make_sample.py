"""Generate data/sample_sales.csv: a small, deterministic sales dataset for demos.

Run: python scripts/make_sample.py
"""

from __future__ import annotations

import csv
import random
from datetime import date, timedelta
from pathlib import Path

REGIONS = {"Lagos": 1.6, "Abuja": 1.2, "Port Harcourt": 0.9, "Kano": 0.7, "Enugu": 0.6}
PRODUCTS = {  # name -> (unit price in naira, popularity)
    "Solar Lamp": (18_500, 1.4),
    "Power Bank": (12_000, 1.8),
    "Smart Meter": (65_000, 0.5),
    "Inverter 1kVA": (185_000, 0.25),
    "LED Bulb Pack": (4_500, 2.6),
}
CHANNELS = ["Online", "Retail", "Wholesale"]


def main() -> None:
    rng = random.Random(25)
    start = date(2026, 1, 1)
    rows = []
    for day in range(0, 330, 3):  # every third day, Jan -> late Nov 2026
        d = start + timedelta(days=day)
        season = 1 + 0.35 * (d.month / 12)  # sales grow through the year
        for region, r_weight in REGIONS.items():
            product = rng.choices(list(PRODUCTS), weights=[p[1] for p in PRODUCTS.values()])[0]
            price, popularity = PRODUCTS[product]
            units = max(1, round(rng.gauss(14, 5) * r_weight * popularity * season / 1.4))
            rows.append({
                "date": d.isoformat(),
                "region": region,
                "product": product,
                "channel": rng.choice(CHANNELS),
                "units": units,
                "unit_price": price,
                "revenue": units * price,
            })

    out = Path(__file__).resolve().parent.parent / "data" / "sample_sales.csv"
    with out.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print(f"Wrote {len(rows)} rows to {out}")


if __name__ == "__main__":
    main()
