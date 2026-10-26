"""
download_data.py
================
Downloads the Kaggle dataset "200+ Financial Indicators of US Stocks
(2014-2018)" (by cnic92) into data/raw/. It is public, so no Kaggle account
or API key is needed.

    python download_data.py

The five CSV files (~40 MB) are not committed to git; run this once instead.
"""

from __future__ import annotations

import io
import urllib.request
import zipfile
from pathlib import Path

URL = ("https://www.kaggle.com/api/v1/datasets/download/"
       "cnic92/200-financial-indicators-of-us-stocks-20142018")
RAW_DIR = Path(__file__).resolve().parents[2] / "data" / "raw"
EXPECTED = [f"{year}_Financial_Data.csv" for year in range(2014, 2019)]


def main() -> None:
    if all((RAW_DIR / name).exists() for name in EXPECTED):
        print(f"Already downloaded: {RAW_DIR}")
        return
    print(f"Downloading {URL} ...")
    with urllib.request.urlopen(URL) as response:
        archive = zipfile.ZipFile(io.BytesIO(response.read()))
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    for name in EXPECTED:   # extract only the files we expect, nothing else
        (RAW_DIR / name).write_bytes(archive.read(name))
        print(f"  saved {RAW_DIR / name}")


if __name__ == "__main__":
    main()
