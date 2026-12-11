#!/usr/bin/env python3
"""test_grid_poly.py (S403): qw_grid.py grid-poly and prune on a synthetic .poly. Offline."""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
POLY = """test
1
   -1.5   52.5
   -0.5   52.5
   -0.5   53.3
   -1.5   53.3
END
!2
   -1.1   52.8
   -0.9   52.8
   -0.9   52.9
END
3
   -3.0   50.0
   -2.9   50.0
   -2.9   50.05
END
END
"""
FAILS = []


def check(name, ok):
    print(("PASS " if ok else "FAIL ") + name)
    if not ok:
        FAILS.append(name)


def run(*a):
    return subprocess.run([sys.executable, "-I", os.path.join(HERE, "qw_grid.py"), *a], capture_output=True, text=True)


tmp = tempfile.mkdtemp()
try:
    p = os.path.join(tmp, "t.poly")
    open(p, "w").write(POLY)
    r = run("grid-poly", p, os.path.join(tmp, "g1"))
    g = json.load(open(os.path.join(tmp, "g1", "grid.json")))
    core = sorted(f"9_{t['x']}_{t['y']}" for t in g["tiles"] if t["core_depts"])
    check("grid-poly runs", r.returncode == 0)
    check("core tiles: 6 for the box, 1 for the islet",
          core == ["9_251_173", "9_253_166", "9_253_167", "9_254_166", "9_254_167", "9_255_166", "9_255_167"]
          and g["core_count"] == 7 and g["total"] == 10)
    check("names held", all(t["margin_depts"] == ["england"] for t in g["tiles"]))
    check("existing OUT refused", run("grid-poly", p, os.path.join(tmp, "g1")).returncode != 0)
    tl = os.path.join(tmp, "tl")
    for k in ("9_253_167", "9_254_167"):
        os.makedirs(os.path.join(tl, k))
        open(os.path.join(tl, k, "tile.json"), "w").write("{}")
    r = run("prune", os.path.join(tmp, "g1", "grid.json"), tl, os.path.join(tmp, "g2"))
    g2 = json.load(open(os.path.join(tmp, "g2", "grid.json")))
    core2 = sorted(f"9_{t['x']}_{t['y']}" for t in g2["tiles"] if t["core_depts"])
    check("prune keeps the tiles with paths", r.returncode == 0 and core2 == ["9_253_167", "9_254_167"]
          and g2["core_count"] == 2 and g2["total"] == 10 and len(g2["pruned"]["dropped"]) == 5)
    os.makedirs(os.path.join(tl, "9_253_168"))
    open(os.path.join(tl, "9_253_168", "tile.json"), "w").write("{}")
    check("prune refuses a tile outside the core", run("prune", os.path.join(tmp, "g1", "grid.json"), tl,
                                                       os.path.join(tmp, "g3")).returncode != 0)
    bad = os.path.join(tmp, "bad.poly")
    open(bad, "w").write("x\n!1\n 0 0\n 1 0\n 1 1\nEND\nEND\n")
    check("hole first refused", run("grid-poly", bad, os.path.join(tmp, "g4")).returncode != 0)
finally:
    shutil.rmtree(tmp)
print("ALL PASS" if not FAILS else f"FAILED {len(FAILS)}: {FAILS}")
sys.exit(1 if FAILS else 0)
