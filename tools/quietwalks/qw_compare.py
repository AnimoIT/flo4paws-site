#!/usr/bin/env python3
"""qw_compare.py - compare two Quiet Walks finder exports (S389 parity check).

  qw_compare.py A_V1_DIR B_V1_DIR [B_V1_DIR ...]

A is the reference (one export). B is one export, or several tile exports that
are merged. Paths are matched by OSM way id; only ids in A are judged, so a
tile build that covers more ground is compared on A's ground. Starts are
compared by position (to 1 m) and by the set of way ids they list.
"""
import glob
import json
import math
import os
import sys

FIELDS = ["people_dogs", "livestock", "bikes", "bangs", "traffic", "len_m", "name", "geometry"]


def load(v1):
    idx = json.load(open(os.path.join(v1, "index.json"), encoding="utf-8"))
    rows, order = {}, []
    for key in sorted(idx["chunks"]):
        for r in json.load(open(os.path.join(v1, "chunks", key + ".json"), encoding="utf-8")):
            rows[r[0]] = r
            order.append(r[0])
    starts = []
    for s in json.load(open(os.path.join(v1, "starts.json"), encoding="utf-8")):
        acc, nums = 0, []
        for d in s[4]:
            acc += d
            nums.append(acc)
        ids = nums if idx["format"] == 2 else [order[n] for n in nums]
        starts.append((round(s[0], 5), round(s[1], 5), s[2], tuple(s[3]), frozenset(ids)))
    return idx, rows, starts


def main():
    a_dir, b_dirs = sys.argv[1], [d for p in sys.argv[2:] for d in sorted(glob.glob(p))]
    ia, A, SA = load(a_dir)
    B, SB, dup = {}, [], 0
    for d in b_dirs:
        _, rows, st = load(d)
        for k, r in rows.items():
            if k in B:
                dup += 1
            B[k] = r
        SB.extend(st)
    print(f"A {a_dir}: {len(A)} paths, {len(SA)} starts")
    print(f"B {len(b_dirs)} export(s): {len(B)} paths ({dup} in two tiles), {len(SB)} starts")
    only_a = [k for k in A if k not in B]
    same = diff = 0
    per = {f: 0 for f in FIELDS}
    big = {f: 0 for f in FIELDS[:5]}
    deltas = {f: [] for f in FIELDS[:5]}
    for k, ra in A.items():
        rb = B.get(k)
        if rb is None:
            continue
        if ra[:9] == rb[:9]:
            same += 1
            continue
        diff += 1
        for i, f in enumerate(FIELDS, 1):
            if ra[i] != rb[i]:
                per[f] += 1
                if i <= 5:
                    d = abs(ra[i] - rb[i])
                    deltas[f].append(d)
                    if d > 5:
                        big[f] += 1
    print(f"paths in A: identical {same}, differ {diff}, missing from B {len(only_a)}")
    print("  fields that differ: " + ", ".join(f"{f} {n}" for f, n in per.items() if n))
    for f, ds in deltas.items():
        if ds:
            ds.sort()
            print(f"  {f}: median |diff| {ds[len(ds) // 2]}, max {ds[-1]}, over 5 points {big[f]}")
    if only_a[:10]:
        print("  first missing ids:", only_a[:10])
    # starts
    kb = {(s[0], s[1]): s for s in SB}
    s_same = s_moved = s_ids = 0
    lost = []
    for s in SA:
        t = kb.get((s[0], s[1]))
        if t is None:
            near = min(SB, key=lambda q: (q[0] - s[0]) ** 2 + (q[1] - s[1]) ** 2, default=None)
            dm = math.hypot((near[0] - s[0]) * 110540, (near[1] - s[1]) * 67000) if near else 1e9
            if dm < 300:
                s_moved += 1
            else:
                lost.append((s[2], s[0], s[1], round(dm)))
            continue
        if t[2:4] == s[2:4] and t[4] == s[4]:
            s_same += 1
        else:
            s_ids += 1
    print(f"starts in A: identical {s_same}, same place but other name/flags/paths {s_ids}, "
          f"within 300 m {s_moved}, lost {len(lost)}")
    for x in lost[:15]:
        print("  lost:", x)
    if ia["format"] == 1 and len(b_dirs) == 1:
        a_bytes = {f: open(os.path.join(a_dir, "chunks", f), "rb").read() for f in os.listdir(os.path.join(a_dir, "chunks"))}
        b_bytes = {f: open(os.path.join(b_dirs[0], "chunks", f), "rb").read()
                   for f in os.listdir(os.path.join(b_dirs[0], "chunks"))}
        print("chunks byte-identical:", a_bytes == b_bytes,
              "| starts byte-identical:", open(os.path.join(a_dir, "starts.json"), "rb").read()
              == open(os.path.join(b_dirs[0], "starts.json"), "rb").read())


if __name__ == "__main__":
    main()
