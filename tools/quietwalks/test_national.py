#!/usr/bin/env python3
"""Synthetic tests for qw_fr_national.py dedupe (S394). Run: python3 -I test_national.py"""
import json, math, os, shutil, subprocess, sys, tempfile, hashlib

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "qw_fr_national.py")
M_LON = 111195 * math.cos(math.radians(47.0))  # metres per degree lon at 47 N
M_LAT = 111195


def e(m):   # metres east of the edge at lon 2.0
    return round(2.0 + m / M_LON, 5)


def write_tile(root, name, starts, seps=(",", ":")):
    d = os.path.join(root, name, "v1", "chunks")
    os.makedirs(d)
    json.dump({"z": 9, "core": [46.9, 1.5 if name.endswith("a") else 2.0, 47.1, 2.0]},
              open(os.path.join(root, name, "tile.json"), "w"))
    json.dump([[1, 2]], open(os.path.join(d, "0_0.json"), "w"))
    json.dump({"format": 2}, open(os.path.join(root, name, "v1", "index.json"), "w"))
    with open(os.path.join(root, name, "v1", "starts.json"), "w", encoding="utf-8") as f:
        json.dump(starts, f, separators=seps, ensure_ascii=False)
    os.makedirs(os.path.join(root, name, "cache"))
    open(os.path.join(root, name, "cache", "x.json"), "w").write("{}")


def S(lat, lon, name, flags, n):
    return [lat, lon, name, flags, list(range(1, n + 1))]


def run(src, dst):
    return subprocess.run([sys.executable, "-I", TOOL, "dedupe", src, dst], capture_output=True, text=True)


def sha(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


fails = []
def check(name, ok, info=""):
    print(("PASS " if ok else "FAIL ") + name + (" " + str(info) if info and not ok else ""))
    if not ok:
        fails.append(name)


tmp = tempfile.mkdtemp()
try:
    src = os.path.join(tmp, "tiles_m")
    # West tile 9_1_1 (lon < 2.0), east tile 9_2_1 (lon >= 2.0); third tile untouched 9_3_1
    west = [
        S(47.00, e(-50), "W park A (100 m from E1)", [], 10),        # loses to E1 (more paths)
        S(47.01, e(-200), "W park B (350 m from E2)", [], 10),       # kept: 350 m
        S(47.02, e(-40), "W park C same-tile 50 m from D", [], 5),   # kept: same tile
        S(47.02, e(-90), "W park D", [], 5),                         # kept: same tile
        S(47.03, e(-400), "W village (800 m from E3)", ["noparking"], 20),  # dropped: class 2, 1000 m
        S(47.04, e(-100), "W big (200 m from E4 small)", ["big"], 99),      # dropped: class 1 after class 0
        S(47.05, e(-100), "W tie (200 m, same paths)", [], 7),       # tie: tile name 9_1_1 < 9_2_1 wins
        S(47.06, e(-10), "Bé café parking", ["reserve"], 3),         # unicode name, kept (no neighbour)
    ]
    east = [
        S(47.00, e(50), "E1", [], 12),
        S(47.01 + 0 / M_LAT, e(150), "E2", [], 10),
        S(47.03, e(400), "E3", [], 2),
        S(47.04, e(100), "E4 small", [], 1),
        S(47.05, e(100), "E tie", [], 7),
        S(47.07, e(800), "E village 800 m from W village2", ["noparking"], 1),
    ]
    write_tile(src, "9_1_1", west)
    write_tile(src, "9_2_1", east, seps=(", ", ": "))   # other format: must be reproduced
    write_tile(src, "9_3_1", [S(45.0, 5.0, "far away", [], 4)])
    # second village pair: W village2 at 47.07, 800 m apart -> later class-2 loses
    before = {t: sha(os.path.join(src, t, "v1", "starts.json")) for t in ("9_1_1", "9_2_1", "9_3_1")}
    ino = os.stat(os.path.join(src, "9_1_1", "v1", "starts.json")).st_ino

    dst = os.path.join(tmp, "fr_v1")
    r = run(src, dst)
    print(r.stdout.strip())
    check("exit 0", r.returncode == 0, r.stdout + r.stderr)
    rep = json.load(open(os.path.join(dst, "dedupe.json"), encoding="utf-8"))
    dropped = {(d["tile"], d["name"]) for d in rep["drops"]}
    expect = {("9_1_1", "W park A (100 m from E1)"), ("9_1_1", "W village (800 m from E3)"),
              ("9_1_1", "W big (200 m from E4 small)"), ("9_2_1", "E tie")}
    check("dropped set", dropped == expect, sorted(dropped))
    check("counts", rep["starts_in"] == 15 and rep["dropped"] == 4 and rep["starts_out"] == 11, rep)
    check("tiles_changed", rep["tiles_changed"] == ["9_1_1", "9_2_1"], rep["tiles_changed"])
    w = json.load(open(os.path.join(dst, "9_1_1", "v1", "starts.json"), encoding="utf-8"))
    check("same-tile pair kept", sum(1 for s in w if s[2] in ("W park C same-tile 50 m from D", "W park D")) == 2)
    check("order kept in rewritten file", [s[2] for s in w] == [s[2] for s in west if ("9_1_1", s[2]) not in expect])
    check("SRC untouched (sha)", before == {t: sha(os.path.join(src, t, "v1", "starts.json")) for t in before})
    check("SRC inode same", os.stat(os.path.join(src, "9_1_1", "v1", "starts.json")).st_ino == ino)
    check("changed file is a new inode", not os.stat(os.path.join(dst, "9_1_1", "v1", "starts.json")).st_ino == ino)
    check("unchanged tile hard-linked", os.stat(os.path.join(dst, "9_3_1", "v1", "starts.json")).st_ino ==
          os.stat(os.path.join(src, "9_3_1", "v1", "starts.json")).st_ino)
    check("chunks hard-linked", os.path.samefile(os.path.join(dst, "9_1_1", "v1", "chunks", "0_0.json"),
                                                os.path.join(src, "9_1_1", "v1", "chunks", "0_0.json")))
    check("tile.json linked, cache not copied", os.path.isfile(os.path.join(dst, "9_1_1", "tile.json")) and
          not os.path.exists(os.path.join(dst, "9_1_1", "cache")))
    raw = open(os.path.join(dst, "9_2_1", "v1", "starts.json"), "rb").read()
    check("format reproduced (', ' seps)", raw.startswith(b"[[47.0, "), raw[:40])
    raw1 = open(os.path.join(dst, "9_1_1", "v1", "starts.json"), "rb").read()
    check("unicode kept unescaped", "Bé café".encode("utf-8") in raw1)
    by = {d["name"]: d["by"]["name"] for d in rep["drops"]}
    check("big loses to small car park", by.get("W big (200 m from E4 small)") == "E4 small", by)
    check("tie: lower tile wins", by.get("E tie") == "W tie (200 m, same paths)", by)
    check("d_m about right", all(abs(d["d_m"] - x) < 3 for d, x in
          zip(sorted(rep["drops"], key=lambda d: d["name"]), [200, 200, 100, 800])),
          [(d["name"], d["d_m"]) for d in sorted(rep["drops"], key=lambda d: d["name"])])

    # refusals
    r2 = run(src, dst)
    check("refuses existing DST", r2.returncode == 2 and "exists" in r2.stdout, r2.stdout)
    bad = os.path.join(tmp, "bad")
    write_tile(bad, "9_1_1", [[1, 2, 3]])
    r3 = run(bad, os.path.join(tmp, "o3"))
    check("refuses malformed start", r3.returncode == 2 and not os.path.exists(os.path.join(tmp, "o3")), r3.stdout)
    odd = os.path.join(tmp, "odd")
    write_tile(odd, "9_1_1", [S(47.0, e(-50), "x", [], 1)])
    write_tile(odd, "9_2_1", [S(47.0, e(50), "y", [], 2)])
    p = os.path.join(odd, "9_1_1", "v1", "starts.json")
    data = json.load(open(p))
    open(p, "w").write(json.dumps(data, indent=2))
    r4 = run(odd, os.path.join(tmp, "o4"))
    check("refuses unknown format before writing", r4.returncode == 2 and not os.path.exists(os.path.join(tmp, "o4")), r4.stdout)
    r5 = run(os.path.join(tmp, "nothing"), os.path.join(tmp, "o5"))
    check("refuses missing SRC", r5.returncode == 2, r5.stdout)
finally:
    shutil.rmtree(tmp)
print("ALL PASS" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
