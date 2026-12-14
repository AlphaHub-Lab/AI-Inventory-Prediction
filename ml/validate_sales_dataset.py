"""Validate catalog and daily SKU sales CSVs without importing them."""
import argparse
import json
from pathlib import Path

import pandas as pd

from sales_data_quality import prepare_daily_sales_dataset


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sales-csv", required=True, type=Path)
    parser.add_argument("--catalog-csv", required=True, type=Path)
    args = parser.parse_args()
    _, _, summary = prepare_daily_sales_dataset(
        pd.read_csv(args.sales_csv, dtype={"SKU": str}),
        pd.read_csv(args.catalog_csv, dtype={"Product_ID": str}),
    )
    print(json.dumps({"valid": True, **summary}, indent=2))


if __name__ == "__main__":
    main()
