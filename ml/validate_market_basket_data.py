"""Validate that two basket CSV encodings contain the same transactions."""
import argparse
import csv
import json
from collections import Counter
from pathlib import Path


def read_raw_baskets(path: Path) -> list[list[str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as source:
        baskets = [
            [cell.strip() for cell in row if cell and cell.strip()]
            for row in csv.reader(source)
        ]
    if not baskets or any(not basket for basket in baskets):
        raise ValueError("Raw basket file contains no transactions or an empty transaction")
    return baskets


def read_expanded_baskets(path: Path) -> list[list[str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        headers = reader.fieldnames or []
        if "Item(s)" not in headers:
            raise ValueError("Expanded file must contain an Item(s) column")
        item_columns = [name for name in headers if name.startswith("Item ") and name != "Item(s)"]
        baskets = []
        for line_number, row in enumerate(reader, start=2):
            items = [(row.get(name) or "").strip() for name in item_columns]
            items = [item for item in items if item]
            try:
                declared_count = int(row["Item(s)"])
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Line {line_number}: Item(s) is not an integer") from exc
            if declared_count != len(items):
                raise ValueError(f"Line {line_number}: Item(s) does not match populated item slots")
            if not items:
                raise ValueError(f"Line {line_number}: transaction has no items")
            baskets.append(items)
    return baskets


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-csv", required=True, type=Path)
    parser.add_argument("--expanded-csv", required=True, type=Path)
    args = parser.parse_args()
    raw = read_raw_baskets(args.raw_csv)
    expanded = read_expanded_baskets(args.expanded_csv)
    if len(raw) != len(expanded):
        raise ValueError(f"Transaction counts differ: raw={len(raw)}, expanded={len(expanded)}")
    matching_rows = sum(left == right for left, right in zip(raw, expanded))
    if matching_rows != len(raw):
        raise ValueError(f"Files differ in {len(raw) - matching_rows} transaction rows")
    sizes = Counter(map(len, raw))
    item_names = {item for basket in raw for item in basket}
    print(json.dumps({
        "valid": True,
        "transactions": len(raw),
        "row_for_row_match": True,
        "distinct_item_names": len(item_names),
        "item_occurrences": sum(sizes[size] * size for size in sizes),
        "basket_size_min": min(sizes),
        "basket_size_max": max(sizes),
        "basket_size_counts": dict(sorted(sizes.items())),
        "demand_forecasting_ready": False,
        "missing_dimensions": ["date", "quantity", "price", "SKU/product_id", "inventory_balance", "stockout_flag"],
    }, indent=2))


if __name__ == "__main__":
    main()
