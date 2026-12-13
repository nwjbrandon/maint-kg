"""Download the open datasets used by the pilot into data/raw/<source>/.

Idempotent: a file that is already present with the expected size is skipped.
Large LBNL time-series ZIPs are opt-in (--with-timeseries) because the pipeline
only needs the Brick TTL models, the fault inventories and small CSV samples.

    uv run python scripts/download_data.py [--with-timeseries] [--optional]
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
UA = {"User-Agent": "maint-kg-pilot/0.1 (dataset downloader)"}

LBNL = "https://fdddata.lbl.gov/data"
FILES: list[dict] = [
    # 1. LBNL FDD datasets: AHU semantic models, inventory PDFs, small AHU CSVs
    {"src": "lbnl", "name": "SDAHU_ttl.zip", "url": f"{LBNL}/Simulated_LBNL_FDD_Data_Sets_SDAHU/LBNL_FDD_Data_Sets_SDAHU_ttl.zip", "unzip": True},
    {"src": "lbnl", "name": "SDAHU_inventory.pdf", "url": f"{LBNL}/Simulated_LBNL_FDD_Data_Sets_SDAHU/LBNL_FDD_Data_Sets_SDAHU.pdf"},
    {"src": "lbnl", "name": "DDAHU_ttl.zip", "url": f"{LBNL}/Simulated_LBNL_FDD_Data_Sets_DDAHU/LBNL_FDD_Data_Sets_DDAHU_ttl.zip", "unzip": True},
    {"src": "lbnl", "name": "DDAHU_inventory.pdf", "url": f"{LBNL}/Simulated_LBNL_FDD_Data_Sets_DDAHU/LBNL_FDD_Data_Sets_DDAHU.pdf", "required": False},
    {"src": "lbnl", "name": "LBNLDataSynthesisInventory.pdf", "url": "https://ndownloader.figshare.com/files/21403005"},
    {"src": "lbnl", "name": "MZVAV-2-1.csv", "url": "https://ndownloader.figshare.com/files/21403011"},
    {"src": "lbnl", "name": "MZVAV-2-2.csv", "url": "https://ndownloader.figshare.com/files/21403014"},
    {"src": "lbnl", "name": "SZVAV.csv", "url": "https://ndownloader.figshare.com/files/21403023"},
    # 2. Brick schema
    {"src": "brick", "name": "Brick.ttl", "url": "https://github.com/BrickSchema/Brick/releases/download/v1.5.0/Brick.ttl"},
    # 3. MaintIE
    {"src": "maintie", "name": "gold_release.json", "url": "https://raw.githubusercontent.com/nlp-tlp/maintie/main/data/gold_release.json"},
    {"src": "maintie", "name": "scheme.json", "url": "https://raw.githubusercontent.com/nlp-tlp/maintie/main/data/scheme.json"},
    # 4. NASA ASRS. NASA-AIML/ASRS is gated (HTTP 401), so use the public mirror's test split (~33 MB).
    {"src": "asrs", "name": "asrs-aviation-reports-test.jsonl", "url": "https://huggingface.co/datasets/elihoole/asrs-aviation-reports/resolve/main/asrs-aviation-reports-test.jsonl"},
]
TIMESERIES = [
    {"src": "lbnl", "name": "SDAHU_data.zip", "url": f"{LBNL}/Simulated_LBNL_FDD_Data_Sets_SDAHU/LBNL_FDD_Data_Sets_SDAHU.zip"},
]
OPTIONAL = [
    {"src": "maintlog", "name": "zenodo_17815628.json", "url": "https://zenodo.org/api/records/17815628"},
]


def remote_size(url: str) -> int | None:
    try:
        req = urllib.request.Request(url, method="HEAD", headers=UA)
        with urllib.request.urlopen(req, timeout=30) as r:
            n = r.headers.get("Content-Length")
            return int(n) if n else None
    except Exception:
        return None


def fetch(item: dict) -> tuple[str, str, int]:
    dest = RAW / item["src"] / item["name"]
    dest.parent.mkdir(parents=True, exist_ok=True)
    expected = remote_size(item["url"])
    if dest.exists() and dest.stat().st_size > 0 and (expected is None or dest.stat().st_size == expected):
        status = "skip"
    else:
        tmp = dest.with_suffix(dest.suffix + ".part")
        req = urllib.request.Request(item["url"], headers=UA)
        try:
            with urllib.request.urlopen(req, timeout=120) as r, open(tmp, "wb") as f:
                while chunk := r.read(1 << 20):
                    f.write(chunk)
        except Exception as e:  # noqa: BLE001
            tmp.unlink(missing_ok=True)
            return item["name"], f"FAILED ({e})", 0
        if expected is not None and tmp.stat().st_size != expected:
            tmp.unlink(missing_ok=True)
            return item["name"], "FAILED (size mismatch)", 0
        tmp.rename(dest)
        status = "downloaded"
    if item.get("unzip"):
        out = dest.parent / dest.stem
        if not out.exists():
            with zipfile.ZipFile(dest) as z:
                z.extractall(out)
    return item["name"], status, dest.stat().st_size


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--with-timeseries", action="store_true", help="also fetch the ~600 MB SDAHU time-series ZIP")
    ap.add_argument("--optional", action="store_true", help="also fetch optional datasets (5)")
    args = ap.parse_args()
    items = FILES + (TIMESERIES if args.with_timeseries else []) + (OPTIONAL if args.optional else [])
    rows = [(i["src"], *fetch(i)) for i in items]
    w = max(len(r[1]) for r in rows)
    print(f"{'source':9} {'file':{w}} {'status':12} size")
    for src, name, status, size in rows:
        print(f"{src:9} {name:{w}} {status:12} {size/1e6:8.2f} MB")
    req = {i["name"]: i.get("required", True) for i in items}
    failed = [r for r in rows if r[2].startswith("FAILED") and req[r[1]]]
    print(f"\n{len(rows) - len(failed)}/{len(rows)} files present in {RAW}")
    (RAW / "manifest.json").write_text(json.dumps([dict(source=r[0], file=r[1], status=r[2], bytes=r[3]) for r in rows], indent=2))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
