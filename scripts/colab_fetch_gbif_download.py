#!/usr/bin/env python3
"""Fetch a finished GBIF download archive into Google Drive from a Colab VM.

Run on a Colab session with Drive mounted at /content/drive (the archive never touches
the local machine):

    colab exec -s gbif --env GBIF_KEY=<download key> -f scripts/colab_fetch_gbif_download.py

Downloads to the VM's local disk first (fast), checks the size against GBIF's metadata
and the zip's integrity, then copies it to DRIVE_DIR with the download metadata (DOI,
record count, query) beside it.
"""
from __future__ import annotations

import json
import os
import shutil
import time
import urllib.request
import zipfile

KEY = os.environ["GBIF_KEY"].strip()
DRIVE_DIR = os.environ.get("DRIVE_DIR", "/content/drive/MyDrive/Mekong_compounds/gbif")
UA = {"User-Agent": "global-medicinal-plant-atlas (github.com/subhadipban-lgtm/global-medicinal-plant-atlas)"}
API = f"https://api.gbif.org/v1/occurrence/download/{KEY}"


def get_json(url: str) -> dict:
    return json.load(urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=120))


meta = get_json(API)
assert meta["status"] == "SUCCEEDED", f"download not ready: {meta['status']}"
size = int(meta["size"])
print(f"{KEY}: {meta['totalRecords']:,} records, {size / 1e9:.2f} GB, DOI {meta['doi']}", flush=True)

local = f"/content/{KEY}.zip"
if not (os.path.exists(local) and os.path.getsize(local) == size):
    t = time.time()
    req = urllib.request.Request(meta["downloadLink"], headers=UA)
    with urllib.request.urlopen(req, timeout=600) as r, open(local, "wb") as fh:
        done, last = 0, 0.0
        while chunk := r.read(8 << 20):
            fh.write(chunk)
            done += len(chunk)
            if time.time() - last > 60:
                print(f"  {done / 1e9:6.2f} / {size / 1e9:.2f} GB", flush=True)
                last = time.time()
    print(f"downloaded in {(time.time() - t) / 60:.1f} min", flush=True)
assert os.path.getsize(local) == size, f"size {os.path.getsize(local)} != {size}"
with zipfile.ZipFile(local) as z:
    bad = z.testzip()
    assert bad is None, f"corrupt member: {bad}"
    print("zip ok:", ", ".join(f"{i.filename} {i.file_size / 1e9:.1f} GB" for i in z.infolist()), flush=True)

if not os.path.isdir("/content/drive/MyDrive"):
    # Without the mount, DRIVE_DIR would be an ordinary folder on the VM and vanish with it.
    raise SystemExit(f"Drive is not mounted; the archive is at {local}. Mount Drive and run again to copy it.")
os.makedirs(DRIVE_DIR, exist_ok=True)
t = time.time()
shutil.copy(local, f"{DRIVE_DIR}/{KEY}.zip")
with open(f"{DRIVE_DIR}/{KEY}_metadata.json", "w") as fh:
    json.dump(meta, fh, indent=1)
assert os.path.getsize(f"{DRIVE_DIR}/{KEY}.zip") == size
print(f"copied to {DRIVE_DIR} in {(time.time() - t) / 60:.1f} min", flush=True)
