#!/usr/bin/env python3
"""test_crome.py (S403): qw_crome.py pull with a fake server, then tiles. Offline, synthetic."""
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import qw_crome as qc  # noqa: E402

FAILS = []


def check(name, ok):
    print(("PASS " if ok else "FAIL ") + name)
    if not ok:
        FAILS.append(name)


def fake_server(per_code, lie=None, ignore_filter=False):
    """pages of 2 features; cromeids near Bingham (E 470000, N 340000) and Cornwall (E 180000, N 50000)."""
    def fetch(url):
        code = next(c for c in qc.CROME_HIGH + qc.CROME_MID if f"%27{c}%27" in url)
        feats = []
        for i in range(per_code.get(code, 0)):
            e, n = (470000 + i * 100, 340000) if i % 2 == 0 else (180000, 50000 + i * 100)
            feats.append({"properties": {"lucode": "XX99" if ignore_filter else code,
                                         "cromeid": f"RPA{e:06d}{n:06d}", "prob": 0.5 if i != 3 else 0.2}})
        start = int(url.split("startIndex=")[1]) if "startIndex=" in url else 0
        page = feats[start:start + 2]
        js = {"numberMatched": (lie if lie is not None else len(feats)), "features": page, "links": []}
        if start + 2 < len(feats):
            js["links"].append({"rel": "next", "href": url.split("&startIndex=")[0] + f"&startIndex={start + 2}"})
        return js
    return fetch


def run_pull(out, fetch):
    try:
        qc.cmd_pull(out, 50, fetch)
        return 0
    except SystemExit as e:
        return e.code


tmp = tempfile.mkdtemp()
try:
    counts = {c: 5 for c in qc.CROME_HIGH + qc.CROME_MID}
    counts["AC67"] = 0
    rc = run_pull(os.path.join(tmp, "p1"), fake_server(counts))
    s = json.load(open(os.path.join(tmp, "p1", "pull.json")))
    check("pull ok", rc == 0 and not os.path.exists(os.path.join(tmp, "p1.tmp")))
    check("seen = matched, low prob dropped", s["codes"]["AC17"]["seen"] == 5 and s["codes"]["AC17"]["kept"] == 4
          and s["codes"]["AC17"]["low_prob"] == 1 and s["codes"]["AC17"]["pages"] == 3)
    check("empty code complete", s["codes"]["AC67"]["seen"] == 0 and s["codes"]["AC67"]["kept"] == 0)
    rc = run_pull(os.path.join(tmp, "p2"), fake_server(counts, lie=9))
    check("numberMatched mismatch refuses, nothing left", rc == 1 and not os.path.exists(os.path.join(tmp, "p2"))
          and not os.path.exists(os.path.join(tmp, "p2.tmp")))
    rc = run_pull(os.path.join(tmp, "p3"), fake_server(counts, ignore_filter=True))
    check("ignored filter refuses", rc == 1 and not os.path.exists(os.path.join(tmp, "p3")))
    rc = run_pull(os.path.join(tmp, "p1"), fake_server(counts))
    check("existing OUT refuses", rc == 1)

    def boom(url):
        raise OSError("down")
    qc.time.sleep = lambda s: None
    rc = run_pull(os.path.join(tmp, "p4"), boom)
    check("failed page refuses", rc == 1 and not os.path.exists(os.path.join(tmp, "p4")))

    la, lo = qc.bng_to_latlon(470000, 340000)
    z = 9
    x = int((lo + 180) / 360 * 2 ** z)
    import math
    y = int((1 - math.asinh(math.tan(math.radians(la))) / math.pi) / 2 * 2 ** z)
    grid = {"zoom": 9, "margin_m": 3000, "tiles": [{"z": 9, "x": x, "y": y, "core_depts": ["england"], "margin_depts": ["england"]},
                                                   {"z": 9, "x": x + 5, "y": y, "core_depts": [], "margin_depts": ["england"]}]}
    gp = os.path.join(tmp, "grid.json")
    json.dump(grid, open(gp, "w"))
    try:
        qc.cmd_tiles(os.path.join(tmp, "p1"), gp, os.path.join(tmp, "y1"))
        rc = 0
    except SystemExit as e:
        rc = e.code
    k = f"9_{x}_{y}"
    files = sorted(os.listdir(os.path.join(tmp, "y1", k, "cache")))
    check("tiles: one core tile, 7 files", rc == 0 and os.listdir(os.path.join(tmp, "y1")) == ["crome_tiles.json", k] or
          sorted(os.listdir(os.path.join(tmp, "y1"))) == sorted(["crome_tiles.json", k]))
    check("tiles: file names the engine reads", files == sorted(f"crome_England_{c}.json" for c in qc.CROME_HIGH + qc.CROME_MID))
    ac17 = json.load(open(os.path.join(tmp, "y1", k, "cache", "crome_England_AC17.json")))
    ct = json.load(open(os.path.join(tmp, "y1", "crome_tiles.json")))
    check("tiles: Bingham points in, Cornwall points out", len(ac17) == 3 and ct["outside_every_tile"]["AC17"] == 1)
    check("tiles: empty code gives an empty file", json.load(open(os.path.join(tmp, "y1", k, "cache", "crome_England_AC67.json"))) == [])
finally:
    shutil.rmtree(tmp)
print("ALL PASS" if not FAILS else f"FAILED {len(FAILS)}: {FAILS}")
sys.exit(1 if FAILS else 0)
