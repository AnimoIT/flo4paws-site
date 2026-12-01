#!/usr/bin/env python3
"""qw_tile_parity.py NEW_TILES OLD_TILES [OLD_OSM_TILES] (S392): read-only comparison of tile builds.

For every tile folder (9_x_y) in OLD_TILES that NEW_TILES also has: the engine's 72 OSM cache files
(the 8 queries the engine reads, boxes 0-8; roads_* is not compared) against OLD_OSM_TILES (default
OLD_TILES), the rpg_/wfs_ layer files against OLD_TILES, and every file of v1/ (the finder data).
For a v1 difference it prints the index.json keys that differ, start counts and the first other file.

S392 R5 (30 Nov 2026): the national monthly run vs S390's 20 Bourgogne tiles, same snapshot: OSM
1,440/1,440 and chunks identical, 14/20 tiles byte-identical; the rest explained by S391's 9 envelope-only
WFS forests (not in the ONF store, Q-F2) and S390-F3 (one start gained its "reserve" flag).
"""
import filecmp
import json
import os
import sys

if len(sys.argv) not in (3, 4):
    raise SystemExit(__doc__)
M, BG = sys.argv[1], sys.argv[2]
BG2 = sys.argv[3] if len(sys.argv) == 4 else BG
OSM = ("paths", "features", "cycleroutes", "walkroutes", "bangs", "honeypots", "trailheads", "landcover")


def files(root):
    out = []
    for a, _, fs in os.walk(root):
        for f in fs:
            out.append(os.path.relpath(os.path.join(a, f), root))
    return sorted(out)


def same(a, b):
    return os.path.exists(a) and os.path.exists(b) and filecmp.cmp(a, b, shallow=False)


tiles = sorted(t for t in os.listdir(BG) if t.startswith("9_"))
print(f"old tiles {len(tiles)}: {' '.join(tiles)}")
tot = {"osm": 0, "lay": 0, "v1": 0, "v1n": 0, "v1tiles": 0, "forest": 0}
for t in tiles:
    m, b, b2 = os.path.join(M, t), os.path.join(BG, t), os.path.join(BG2, t)
    if not os.path.isdir(m):
        print(f"{t}: NOT IN {M}")
        continue
    osm = sum(same(os.path.join(m, "cache", f"{q}_{k}.json"), os.path.join(b2, "cache", f"{q}_{k}.json"))
              for q in OSM for k in range(9))
    lay_names = sorted(f for f in os.listdir(os.path.join(m, "cache")) if f.startswith(("rpg_", "wfs_")))
    lay = sum(same(os.path.join(m, "cache", f), os.path.join(b, "cache", f)) for f in lay_names)
    forest = same(os.path.join(m, "cache", "wfs_forest_0.json"), os.path.join(b, "cache", "wfs_forest_0.json"))
    fm, fb = files(os.path.join(m, "v1")), files(os.path.join(b, "v1"))
    both = [f for f in fm if f in fb]
    v1same = [f for f in both if same(os.path.join(m, "v1", f), os.path.join(b, "v1", f))]
    diff = [f for f in both if f not in v1same]
    only = sorted(set(fm) ^ set(fb))
    tot["osm"] += osm; tot["lay"] += lay; tot["v1"] += len(v1same); tot["v1n"] += len(set(fm) | set(fb))
    tot["forest"] += forest
    line = (f"{t}: OSM {osm}/72, layers {lay}/{len(lay_names)} (forest {'same' if forest else 'DIFF'}), "
            f"v1 {len(v1same)}/{len(set(fm) | set(fb))}")
    if not diff and not only:
        tot["v1tiles"] += 1
        print(line + " IDENTICAL")
        continue
    print(line)
    if only:
        print(f"    only on one side: {' '.join(only[:6])}")
    if "index.json" in diff:
        im = json.load(open(os.path.join(m, "v1", "index.json")))
        ib = json.load(open(os.path.join(b, "v1", "index.json")))
        keys = sorted(k for k in set(im) | set(ib) if im.get(k) != ib.get(k))
        print(f"    index.json keys that differ: {' '.join(keys)}"
              + "".join(f"\n      {k}: {str(ib.get(k))[:80]} -> {str(im.get(k))[:80]}" for k in keys if k != "chunks"))
    if "starts.json" in diff:
        sm = json.load(open(os.path.join(m, "v1", "starts.json")))
        sb = json.load(open(os.path.join(b, "v1", "starts.json")))
        print(f"    starts: old {len(sb)} -> new {len(sm)}")
    other = [f for f in diff if f not in ("index.json", "starts.json")]
    if other:
        print(f"    other files differing: {len(other)}, first {other[0]}")
n = len(tiles)
print(f"TOTAL {n} tiles: OSM caches identical {tot['osm']}/{72 * n}; layer files identical {tot['lay']}/{38 * n} "
      f"(forest same {tot['forest']}/{n}); v1 files identical {tot['v1']}/{tot['v1n']}; tiles fully identical {tot['v1tiles']}/{n}")
