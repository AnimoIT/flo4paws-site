#!/usr/bin/env python3
"""qw_rpg.py - fetch the RPG 2025 regions not yet on disk, keep RPG_Parcelles.gpkg only (S391).

  qw_rpg.py FEEDS_DIR LAYERS_DIR SEVENZIP

FEEDS_DIR holds R<nn>.feed.xml (IGN download feed, one entry each). A region is skipped when
LAYERS_DIR/r<nn>_2025/**/RPG_Parcelles.gpkg already exists. For the others, one at a time:
download the .7z named in the feed into LAYERS_DIR, check its length and md5 against the feed,
extract */RPG_Parcelles.gpkg into LAYERS_DIR/r<nn>_2025 (the S390 layout), open the GPKG and
count its rows, then delete the .7z. 5 s between downloads (S390-F2). Stops at the first error.
"""
import glob
import hashlib
import os
import re
import sqlite3
import subprocess
import sys
import time


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def feed_entry(path):
    x = open(path, encoding="utf-8").read()
    tot = re.search(r'gpf_dl:totalentries="(\d+)"', x)
    ents = re.findall(r"<entry>(.*?)</entry>", x, re.S)
    if not tot or tot.group(1) != "1" or len(ents) != 1:
        raise SystemExit(f"{path}: expected exactly one entry (totalentries {tot and tot.group(1)}, {len(ents)} parsed)")
    e = ents[0]
    link = re.search(r'<link href="([^"]+\.7z)"[^>]*gpf_dl:length="(\d+)"', e)
    md5 = re.search(r"<content>([0-9a-f]{32})</content>", e)
    if not link or not md5:
        raise SystemExit(f"{path}: no .7z link/length/md5 in the entry")
    return link.group(1), int(link.group(2)), md5.group(1)


def main():
    if len(sys.argv) != 4:
        raise SystemExit(__doc__)
    feeds, layers, sz = sys.argv[1:]
    t00 = time.time()
    todo = []
    for fp in sorted(glob.glob(os.path.join(feeds, "R*.feed.xml"))):
        r = re.search(r"R(\d+)\.feed\.xml$", fp).group(1)
        have = glob.glob(os.path.join(layers, f"r{r}_2025", "**", "RPG_Parcelles.gpkg"), recursive=True)
        url, length, md5 = feed_entry(fp)
        if have:
            log(f"R{r}: have {have[0]} ({os.path.getsize(have[0])} bytes) - skipped")
            continue
        todo.append((r, url, length, md5))
    log(f"to fetch: {' '.join('R' + t[0] for t in todo)}; {sum(t[2] for t in todo) / 1e9:.2f} GB")
    for k, (r, url, length, md5) in enumerate(todo):
        if k:
            time.sleep(5)
        arc = os.path.join(layers, os.path.basename(url))
        t0 = time.time()
        subprocess.run(["curl", "-sS", "--fail", "-m", "3600", "-o", arc, url], check=True)
        got = os.path.getsize(arc)
        h = hashlib.md5()
        with open(arc, "rb") as f:
            for b in iter(lambda: f.read(1 << 22), b""):
                h.update(b)
        dt = time.time() - t0
        if got != length or h.hexdigest() != md5:
            raise SystemExit(f"R{r}: length {got} vs {length}, md5 {h.hexdigest()} vs {md5} - stopped")
        log(f"R{r}: {got} bytes in {dt:.0f}s ({got / 1e6 / max(dt, 0.1):.0f} MB/s incl. md5), md5 ok")
        dest = os.path.join(layers, f"r{r}_2025")
        t1 = time.time()
        subprocess.run([sz, "x", "-y", f"-o{dest}", arc, "*/RPG_Parcelles.gpkg", "-r"], check=True,
                       stdout=subprocess.DEVNULL)
        gp = glob.glob(os.path.join(dest, "**", "RPG_Parcelles.gpkg"), recursive=True)
        if len(gp) != 1:
            raise SystemExit(f"R{r}: {len(gp)} RPG_Parcelles.gpkg after extraction - stopped")
        db = sqlite3.connect(f"file:{gp[0]}?mode=ro", uri=True)
        n = db.execute('select count(*) from "RPG_Parcelles"').fetchone()[0]
        npp = db.execute('select count(*) from "RPG_Parcelles" where pp = 1').fetchone()[0]
        db.close()
        log(f"R{r}: extracted {gp[0]} ({os.path.getsize(gp[0])} bytes) in {time.time() - t1:.0f}s; "
            f"{n} parcels, pp=1 {npp}")
        os.remove(arc)
        log(f"R{r}: deleted {os.path.basename(arc)}")
    log(f"done in {time.time() - t00:.0f}s")


if __name__ == "__main__":
    main()
