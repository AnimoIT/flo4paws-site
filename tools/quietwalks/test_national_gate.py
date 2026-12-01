#!/usr/bin/env python3
"""Synthetic tests for qw_fr_national.py index and gate (S394). Run: python3 -I test_national_gate.py"""
import json, os, shutil, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "qw_fr_national.py")
fails = []


def check(name, ok, info=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else "  " + str(info)[:600]))
    if not ok:
        fails.append(name)


def run(*a):
    return subprocess.run([sys.executable, "-I", TOOL, *a], capture_output=True, text=True)


def delta(ids):
    out, prev = [], 0
    for i in sorted(ids):
        out.append(i - prev)
        prev = i
    return out


def tile(root, key, lon0, chunks, starts, ts="2026-11-29T21:21:19Z", built="2026-11-30"):
    """chunks: {name: [path ids]}; starts: [(name, flags, [path ids])]"""
    v1 = os.path.join(root, key, "v1")
    os.makedirs(os.path.join(v1, "chunks"))
    json.dump({"z": 9, "core": [47.0, lon0, 47.5, lon0 + 0.7], "pbf_timestamp": ts},
              open(os.path.join(root, key, "tile.json"), "w"))
    idx = {"format": 2, "built": built, "start_radius_m": 1500, "chunks": {}}
    base = 0
    for k, ids in chunks.items():
        rows = [[i, 1, 2, 3, 4, 5, 100, "p%d" % i, [[lon0, 47.1], [lon0 + 0.01, 47.1]], "", "", "71", ""] for i in ids]
        json.dump(rows, open(os.path.join(v1, "chunks", k + ".json"), "w"), separators=(",", ":"))
        idx["chunks"][k] = {"bbox": [lon0, 47.0, lon0 + 0.1, 47.2], "base": base, "count": len(rows)}
        base += len(rows)
    json.dump(idx, open(os.path.join(v1, "index.json"), "w"))
    json.dump([[47.2, lon0 + 0.3, n, f, delta(ids)] for n, f, ids in starts],
              open(os.path.join(v1, "starts.json"), "w"), separators=(",", ":"), ensure_ascii=False)
    json.dump({}, open(os.path.join(v1, "forests.json"), "w"))


def grid(path, keys, margin=()):
    tiles = [{"z": 9, "x": int(k.split("_")[1]), "y": int(k.split("_")[2]), "core_depts": ["71"], "margin_depts": ["71"]} for k in keys]
    tiles += [{"z": 9, "x": int(k.split("_")[1]), "y": int(k.split("_")[2]), "core_depts": [], "margin_depts": ["71"]} for k in margin]
    json.dump({"zoom": 9, "core_count": len(keys), "total": len(tiles), "tiles": tiles}, open(path, "w"))


def build(tmp, name, mutate=None):
    src = os.path.join(tmp, name + "_src")
    tile(src, "9_1_1", 1.0, {"0_0": [10, 11, 12], "0_1": [13, 14]},
         [("A", [], [10, 11, 12, 20]), ("B", ["big"], [13, 14])])         # 20 lives in tile 9_2_1
    tile(src, "9_2_1", 2.0, {"0_0": [20, 21, 22]},
         [("C", ["noparking"], [20, 21, 22, 10])])                        # 10 lives in tile 9_1_1
    if mutate:
        mutate(src)
    dst = os.path.join(tmp, name)
    r = run("dedupe", src, dst)
    assert r.returncode == 0, r.stdout + r.stderr
    return src, dst


tmp = tempfile.mkdtemp()
try:
    g = os.path.join(tmp, "grid.json")
    grid(g, ["9_1_1", "9_2_1"], margin=["9_3_1"])

    # --- a clean build passes, first publish has no baseline
    src, dst = build(tmp, "ok")
    r = run("index", dst)
    check("index exit 0", r.returncode == 0, r.stdout + r.stderr)
    T = json.load(open(os.path.join(dst, "tiles.json")))
    check("tiles.json header", T["format"] == 1 and T["zoom"] == 9 and T["region"] == "fr" and
          T["built"] == "2026-11-30" and T["pbf_timestamp"] == "2026-11-29T21:21:19Z" and T["start_radius_m"] == 1500 and
          T["dedupe"] == {"starts_in": 3, "dropped": 0, "starts_out": 3}, T)
    e = T["tiles"]["9_1_1"]
    check("tile entry", e["paths"] == 5 and e["starts"] == 2 and e["chunks"] == 2 and e["core"] == [47.0, 1.0, 47.5, 1.7]
          and len(e["v"]) == 16 and e["bytes"] > 0, e)
    check("v differs between tiles", not T["tiles"]["9_1_1"]["v"] == T["tiles"]["9_2_1"]["v"])
    r = run("gate", dst, g)
    check("gate PASS exit 0", r.returncode == 0 and "gate: PASS" in r.stdout, r.stdout + r.stderr)
    G = json.load(open(os.path.join(dst, "gate.json")))
    check("first publish: change check skipped", any(c.get("skipped") for c in G["checks"]), G["checks"])
    check("refs counted", next(c for c in G["checks"] if c["check"] == "start path references")["refs"] == 10, G["checks"])

    # --- v changes when a file changes; the gate catches a stale tiles.json
    p = os.path.join(dst, "9_2_1", "v1", "forests.json")
    os.remove(p)                       # hard link: remove, don't write through it
    json.dump({"x": 1}, open(p, "w"))
    r = run("gate", dst, g)
    check("stale tiles.json refused (exit 3)", r.returncode == 3 and "FAIL tiles.json matches files" in r.stdout, r.stdout)
    r = run("index", dst)
    check("re-index changes v for that tile only", json.load(open(os.path.join(dst, "tiles.json")))["tiles"]["9_2_1"]["v"] != T["tiles"]["9_2_1"]["v"]
          and json.load(open(os.path.join(dst, "tiles.json")))["tiles"]["9_1_1"]["v"] == T["tiles"]["9_1_1"]["v"])
    check("source untouched by that edit", json.load(open(os.path.join(src, "9_2_1", "v1", "forests.json"))) == {})

    # --- change check against a previous publish
    prev = os.path.join(tmp, "prev_tiles.json")
    P = json.load(open(os.path.join(dst, "tiles.json")))
    P["tiles"]["9_1_1"]["paths"] = 6          # 5 now: drop 16.7 % -> refuse
    P["tiles"]["9_2_1"]["paths"] = 3          # same
    json.dump(P, open(prev, "w"))
    r = run("gate", dst, g, prev)
    check("drop > 15 % refused", r.returncode == 3 and "9_1_1 paths 6 -> 5" in r.stdout, r.stdout)
    P["tiles"]["9_1_1"]["paths"] = 5
    P["tiles"]["9_1_1"]["starts"] = 2
    json.dump(P, open(prev, "w"))
    r = run("gate", dst, g, prev)
    check("no drop: PASS with baseline", r.returncode == 0, r.stdout)

    # --- grid mismatch
    g2 = os.path.join(tmp, "grid2.json")
    grid(g2, ["9_1_1", "9_2_1", "9_4_1"])
    r = run("gate", dst, g2)
    check("missing grid tile refused", r.returncode == 3 and "9_4_1" in r.stdout, r.stdout)

    # --- duplicate path id across tiles
    def dup(src):
        p = os.path.join(src, "9_2_1", "v1", "chunks", "0_0.json")
        rows = json.load(open(p)); rows[0][0] = 11; json.dump(rows, open(p, "w"))
    _, d2 = build(tmp, "dup", dup)
    run("index", d2)
    r = run("gate", d2, g)
    check("duplicate path id refused", r.returncode == 3 and "FAIL no path id in two tiles" in r.stdout, r.stdout)

    # --- chunk count wrong / missing chunk file / unlisted chunk
    def badcount(src):
        p = os.path.join(src, "9_1_1", "v1", "index.json")
        i = json.load(open(p)); i["chunks"]["0_1"]["count"] = 9; json.dump(i, open(p, "w"))
        json.dump([], open(os.path.join(src, "9_2_1", "v1", "chunks", "9_9.json"), "w"))
    _, d3 = build(tmp, "badcount", badcount)
    run("index", d3)
    r = run("gate", d3, g)
    check("bad chunk count and unlisted chunk refused", r.returncode == 3 and "0_1: 2 rows, index says 9" in r.stdout
          and "9_2_1/9_9.json" in r.stdout, r.stdout)

    # --- a start with none of its paths found
    def orphan(src):
        p = os.path.join(src, "9_1_1", "v1", "starts.json")
        s = json.load(open(p)); s.append([47.3, 1.2, "Lost", [], delta([999, 1000])]); json.dump(s, open(p, "w"))
    _, d4 = build(tmp, "orphan", orphan)
    run("index", d4)
    r = run("gate", d4, g)
    check("start with no paths found refused", r.returncode == 3 and '"starts_with_none_found": 1' in r.stdout, r.stdout)

    # --- the same, with so many references that 2 missing stay under the 0.01 % share
    def orphan_big(src):
        p = os.path.join(src, "9_1_1", "v1", "chunks", "0_2.json")
        ids = list(range(100000, 125000))
        json.dump([[i, 1, 2, 3, 4, 5, 100, "", [[1.0, 47.1], [1.01, 47.1]], "", "", "71", ""] for i in ids], open(p, "w"))
        q = os.path.join(src, "9_1_1", "v1", "index.json")
        i = json.load(open(q)); i["chunks"]["0_2"] = {"bbox": [1, 47, 1.1, 47.2], "base": 5, "count": len(ids)}; json.dump(i, open(q, "w"))
        s = json.load(open(os.path.join(src, "9_1_1", "v1", "starts.json")))
        s.append([47.4, 1.5, "Big", [], delta(ids)])
        s.append([47.3, 1.2, "Lost", [], delta([999, 1000])])
        json.dump(s, open(os.path.join(src, "9_1_1", "v1", "starts.json"), "w"))
    _, d4b = build(tmp, "orphan_big", orphan_big)
    run("index", d4b)
    r = run("gate", d4b, g)
    G = json.load(open(os.path.join(d4b, "gate.json")))
    c = next(c for c in G["checks"] if c["check"] == "start path references")
    check("none-found refused even under the share limit", r.returncode == 3 and c["missing_share"] <= 0.0001
          and c["starts_with_none_found"] == 1, c)

    # --- tiles with different start radii
    def radius(src):
        p = os.path.join(src, "9_2_1", "v1", "index.json")
        i = json.load(open(p)); i["start_radius_m"] = 2000; json.dump(i, open(p, "w"))
    _, d7 = build(tmp, "radius", radius)
    r = run("index", d7)
    check("index refuses mixed start radii", r.returncode == 2 and "start_radius_m" in r.stdout, r.stdout)

    # --- index refusals
    def mixed(src):
        p = os.path.join(src, "9_2_1", "tile.json")
        t = json.load(open(p)); t["pbf_timestamp"] = "2026-12-27T21:00:00Z"; json.dump(t, open(p, "w"))
    _, d5 = build(tmp, "mixed", mixed)
    r = run("index", d5)
    check("index refuses mixed snapshots", r.returncode == 2 and "pbf_timestamp" in r.stdout
          and not os.path.exists(os.path.join(d5, "tiles.json")), r.stdout)
    os.makedirs(os.path.join(tmp, "nodedupe", "9_1_1", "v1"))
    r = run("index", os.path.join(tmp, "nodedupe"))
    check("index refuses without dedupe.json", r.returncode == 2 and "dedupe" in r.stdout, r.stdout)
    r = run("gate", os.path.join(tmp, "nodedupe"), g)
    check("gate refuses without tiles.json", r.returncode == 2 and "index first" in r.stdout, r.stdout)

    # --- start totals: dedupe.json disagrees with the files
    _, d6 = build(tmp, "totals")
    run("index", d6)
    p = os.path.join(d6, "dedupe.json")
    j = json.load(open(p)); j["starts_out"] = 99; os.remove(p); json.dump(j, open(p, "w"))
    r = run("gate", d6, g)
    check("start totals disagreement refused", r.returncode == 3 and "FAIL start totals agree" in r.stdout, r.stdout)
finally:
    shutil.rmtree(tmp)
print("ALL PASS" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
