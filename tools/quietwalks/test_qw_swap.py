#!/usr/bin/env python3
"""S396: qw_swap.py (box side of the publish) and qw_fr_publish.py stage, offline.

    python3 test_qw_swap.py [OLD_QW_SWAP_PY]

UK: with OLD_QW_SWAP_PY (e.g. git show a83405d:tools/quietwalks/qw_swap.py), the same UK
scenarios through the old and the new qw_swap.py must give the same exit codes, the same trees
and the same log lines (timestamps removed). France: stage refusals; a first publish; a second
with one tile changed (only the new version linked, the old one kept, tiles.json last); every
refusal leaves the live tree byte-identical; a failure part-way leaves tiles.json untouched;
pruning after PRUNE_DAYS. The "push" is a local rsync (or a copy) into a fake INCOMING.
Exit 0 = all pass.
"""
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
fails = []


def check(name, ok, info=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else "  " + str(info)[:700]))
    if not ok:
        fails.append(name)


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def tree(root):   # {relative path: sha256} for every file under root
    out = {}
    for dp, dn, fn in os.walk(root):
        for f in fn:
            p = os.path.join(dp, f)
            with open(p, "rb") as fh:
                out[os.path.relpath(p, root)] = hashlib.sha256(fh.read()).hexdigest()[:12]
    return out


def jdump(obj, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(obj, f)


def run_quiet(fn, *a):
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = fn(*a)
    return rc, buf.getvalue()


def sync(src, dst):   # push's own rsync runs (qw_fr_publish.rsync_cmds) into the fake staging folder
    if shutil.which("rsync"):
        os.makedirs(dst, exist_ok=True)
        for cmd in pub.rsync_cmds(src, dst + "/"):
            subprocess.run(cmd, check=True, capture_output=True)
    else:
        print("NOTE: no rsync here; copying instead (the quick-check case is not exercised)")
        if os.path.exists(dst):
            shutil.rmtree(dst)
        shutil.copytree(src, dst)


tmp = tempfile.mkdtemp()
try:
    new = load(os.path.join(HERE, "qw_swap.py"), "qw_swap_new")
    pub = load(os.path.join(HERE, "qw_fr_publish.py"), "qw_fr_publish")

    # ------------------------------------------------------------------ UK identity
    def uk_scenarios(mod, base):
        mod.INCOMING = os.path.join(base, "incoming")
        mod.LIVE = dict(mod.LIVE, uk=os.path.join(base, "live"))
        mod.LOG = os.path.join(base, "swap.log")
        inc, live = os.path.join(mod.INCOMING, "uk"), mod.LIVE["uk"]
        os.makedirs(inc)
        os.makedirs(live)                                  # the web root exists on the box
        out = []

        def v1(d, paths, starts, chunks, drop_chunk=False):
            idx = {"paths": paths, "starts": starts, "chunks": {f"c{i}": {} for i in range(chunks)}}
            jdump(idx, os.path.join(d, "index.json"))
            for i in range(chunks):
                if not (drop_chunk and i == 0):
                    jdump([[i]], os.path.join(d, "chunks", f"c{i}.json"))
            jdump([], os.path.join(d, "starts.json"))

        def step(label):
            sys.argv = ["qw-swap", "uk"]
            rc, _ = run_quiet(mod.main)
            t = tree(base)
            t.pop("swap.log", None)          # has timestamps; compared below without them
            out.append([label, rc, t])

        step("empty")
        v1(os.path.join(inc, "v1.candidate"), 1000, 100, 10)
        step("first v1")
        v1(os.path.join(inc, "v1.candidate"), 800, 100, 10)
        step("paths -20%")
        shutil.rmtree(os.path.join(inc, "v1.candidate"), ignore_errors=True)
        v1(os.path.join(inc, "v1.candidate"), 1100, 100, 10, drop_chunk=True)
        step("missing chunk")
        shutil.rmtree(os.path.join(inc, "v1.candidate"), ignore_errors=True)
        v1(os.path.join(inc, "v1.candidate"), 1100, 95, 10)
        jdump({"NG1": [1, 2]}, os.path.join(inc, "postcodes.candidate", "NG1.json"))
        with open(os.path.join(inc, "basemap.pmtiles.candidate"), "wb") as f:
            f.write(b"PMTiles" + b"x" * 100)
        step("v1 + postcodes + basemap")
        with open(os.path.join(inc, "basemap.pmtiles.candidate"), "wb") as f:
            f.write(b"NOTPMTI" + b"x" * 100)
        step("bad basemap")
        sys.argv = ["qw-swap", "xx"]
        out.append(["unknown region", run_quiet(mod.main)[0]])
        with open(mod.LOG) as f:
            out.append(["log", [re.sub(r"^\S+ \S+ ", "", ln) for ln in f.read().splitlines()]])
        return out

    if len(sys.argv) > 1:
        old = load(sys.argv[1], "qw_swap_old")
        a = uk_scenarios(old, os.path.join(tmp, "uk_old"))
        b = uk_scenarios(new, os.path.join(tmp, "uk_new"))
        check(f"UK: old and new qw_swap.py identical over {len(a)} steps", a == b,
              [x for x, y in zip(a, b) if x != y][:2])
        check("UK record not trivial (a swap, a refusal, the log)", a[1][1] == 0 and a[2][1] == 2 and len(a[-1][1]) > 10, a[:3])
    else:
        print("SKIP UK identity: no old qw_swap.py given")

    # ------------------------------------------------------------------ France
    def fr_v1(root, tiles, gate="PASS"):
        """tiles: {key: (paths, starts, chunk_keys, salt)} -> a gated national tree like qw_fr_national's."""
        if os.path.exists(root):
            shutil.rmtree(root)
        T = {"format": 1, "zoom": 9, "region": "fr", "built": "2026-12-01", "tiles": {}}
        for t, (paths, starts, ck, salt) in tiles.items():
            v1 = os.path.join(root, t, "v1")
            idx = {"format": 2, "chunks": {k: {"bbox": [0, 0, 1, 1], "base": 0, "count": paths // len(ck)} for k in ck}}
            jdump(idx, os.path.join(v1, "index.json"))
            for k in ck:
                jdump([[k, salt]], os.path.join(v1, "chunks", k + ".json"))
            jdump([[46, 4, "s", [], [1]]] * starts, os.path.join(v1, "starts.json"))
            jdump({"F1": ["Forêt", True, "71"]}, os.path.join(v1, "forests.json"))
            T["tiles"][t] = {"core": [0, 0, 1, 1], "paths": paths, "starts": starts, "chunks": len(ck),
                             "bytes": 0, "v": pub.tile_version(v1)}
        jdump(T, os.path.join(root, "tiles.json"))
        jdump({"result": gate}, os.path.join(root, "gate.json"))
        return T

    def stage_rc(*a):
        try:
            with redirect_stdout(io.StringIO()):
                pub.cmd_stage(*a)
            return 0
        except SystemExit as e:
            return e.code

    def communes_file(path, n):
        jdump({"communes": [["c", str(i), [], 46, 4, 1] for i in range(n)]}, path)
        return path

    base = os.path.join(tmp, "fr")
    new.INCOMING = os.path.join(base, "incoming")
    new.LIVE = dict(new.LIVE, fr=os.path.join(base, "www", "tuiles"))
    new.LOG = os.path.join(base, "swap.log")
    INC, LIVE = os.path.join(new.INCOMING, "fr"), new.LIVE["fr"]
    os.makedirs(INC)
    swap = lambda now=None: run_quiet(new.swap_tiles, "fr", now)

    A, B, C = "9_258_180", "9_259_180", "9_258_181"
    t1 = {A: (100, 10, ["0_0", "1_0"], "a1"), B: (60, 6, ["0_0"], "b1"), C: (40, 4, ["0_0"], "c1")}
    T1 = fr_v1(os.path.join(base, "fr_v1"), t1)
    check("qw_fr_publish.tile_version equals qw_fr_national's", T1["tiles"][A]["v"] ==
          load(os.path.join(HERE, "qw_fr_national.py"), "nat").tile_version(os.path.join(base, "fr_v1", A, "v1")))
    check("qw_swap.tile_version equals qw_fr_publish's", new.tile_version(os.path.join(base, "fr_v1", A, "v1")) == T1["tiles"][A]["v"])

    # stage refusals
    fr_v1(os.path.join(base, "gfail"), t1, gate="REFUSED")
    check("stage refuses a tree whose gate did not PASS", stage_rc(os.path.join(base, "gfail"), os.path.join(base, "p0")) == 2)
    bad = os.path.join(base, "vbad")
    fr_v1(bad, t1)
    jdump([[0, "edited"]], os.path.join(bad, B, "v1", "chunks", "0_0.json"))
    check("stage refuses a tile whose files no longer match v", stage_rc(bad, os.path.join(base, "p0")) == 2)
    check("stage refuses a communes file far short of national",
          stage_rc(os.path.join(base, "fr_v1"), os.path.join(base, "p0"), communes_file(os.path.join(base, "c_small.json"), 300)) == 2)
    check("refused stages left nothing behind", not os.path.exists(os.path.join(base, "p0")))

    # stage 1 + first publish
    P1 = os.path.join(base, "pub1")
    cfile = communes_file(os.path.join(base, "communes1.json"), 34836)
    check("stage 1", stage_rc(os.path.join(base, "fr_v1"), P1, cfile) == 0)
    check("stage reuses no folder", stage_rc(os.path.join(base, "fr_v1"), P1) == 2)
    st = os.stat(os.path.join(P1, A, T1["tiles"][A]["v"], "chunks", "0_0.json"))
    check("staged files are hard links to fr_v1", st.st_ino == os.stat(os.path.join(base, "fr_v1", A, "v1", "chunks", "0_0.json")).st_ino)
    check("staged layout <tile>/<v>/ with tiles.json and communes.json",
          sorted(os.listdir(P1)) == sorted([A, B, C, "tiles.json", "communes.json"]) and
          os.listdir(os.path.join(P1, B)) == [T1["tiles"][B]["v"]])
    rc, out = swap()
    check("nothing to swap before anything arrives", rc == 0 and "nothing to swap" in out, out)
    sync(P1, INC)
    rc, out = swap()
    check("first publish: swapped, 3 new versions", rc == 0 and "3 new tile versions" in out and "communes.json" in out, out)
    live1 = tree(LIVE)
    check("live has every tile version, tiles.json, communes.json; no tiles.prev.json yet",
          all(os.path.isdir(os.path.join(LIVE, t, e["v"])) for t, e in T1["tiles"].items()) and
          open(os.path.join(LIVE, "tiles.json"), "rb").read() == open(os.path.join(P1, "tiles.json"), "rb").read() and
          os.path.isfile(os.path.join(LIVE, "communes.json")) and not os.path.exists(os.path.join(LIVE, "tiles.prev.json")), sorted(live1)[:8])
    rc, out = swap()
    check("same candidate again: nothing to swap", rc == 0 and "already live" in out and tree(LIVE) == live1, out)

    # S396-F2: a basemap published on its own (tiles.json unchanged) is swapped; then nothing to do
    bm = os.path.join(base, "basemap1.pmtiles")
    with open(bm, "wb") as f:
        f.write(b"PMTiles" + b"z" * 2000)
    P1b = os.path.join(base, "pub1b")
    stage_rc(os.path.join(base, "fr_v1"), P1b, cfile, bm)
    sync(P1b, INC)
    tj1 = open(os.path.join(LIVE, "tiles.json"), "rb").read()
    rc, out = swap()
    check("F2: basemap alone is swapped, tiles.json untouched, no tiles.prev.json",
          rc == 0 and "SWAPPED basemap.pmtiles (tiles.json unchanged)" in out and
          open(os.path.join(LIVE, "tiles.json"), "rb").read() == tj1 and
          not os.path.exists(os.path.join(LIVE, "tiles.prev.json")) and
          os.path.samefile(os.path.join(LIVE, "basemap.pmtiles"), os.path.join(INC, "basemap.pmtiles")), out)
    rc, out = swap()
    check("F2: same basemap again: nothing to swap", rc == 0 and "already live" in out, out)
    with open(os.path.join(base, "basemap_bad.pmtiles"), "wb") as f:
        f.write(b"PMTiles" + b"z" * 100)       # a 95% smaller basemap
    P1c = os.path.join(base, "pub1c")
    stage_rc(os.path.join(base, "fr_v1"), P1c, cfile, os.path.join(base, "basemap_bad.pmtiles"))
    before = tree(LIVE)
    sync(P1c, INC)
    rc, out = swap()
    check("F2: a shrunken basemap alone is refused, live untouched", rc == 2 and "basemap bytes fell" in out and tree(LIVE) == before, out)
    sync(P1b, INC)                              # back to the good candidate

    # second publish: tile A changed
    t2 = dict(t1, **{A: (104, 10, ["0_0", "1_0"], "a2")})
    T2 = fr_v1(os.path.join(base, "fr_v1"), t2)
    P2 = os.path.join(base, "pub2")
    stage_rc(os.path.join(base, "fr_v1"), P2, cfile)
    sync(P2, INC)
    oldA = os.path.join(LIVE, A, T1["tiles"][A]["v"])
    oldA_tree = tree(oldA)
    rc, out = swap()
    check("second publish: exactly 1 new version linked", rc == 0 and "1 new tile versions" in out, out)
    check("the old version of A is still served, unchanged", tree(oldA) == oldA_tree and os.path.isdir(os.path.join(LIVE, A, T2["tiles"][A]["v"])))
    check("tiles.prev.json is the first publish's tiles.json",
          open(os.path.join(LIVE, "tiles.prev.json"), "rb").read() == open(os.path.join(P1, "tiles.json"), "rb").read())
    check("live files are hard links of the staging copy (no second copy on disk)",
          os.stat(os.path.join(LIVE, A, T2["tiles"][A]["v"], "starts.json")).st_ino ==
          os.stat(os.path.join(INC, A, T2["tiles"][A]["v"], "starts.json")).st_ino)

    # refusals: each must leave the live tree byte-identical
    def refused(label, mutate, expect):
        before = tree(LIVE)
        inc_keep = os.path.join(base, "inc_keep")
        if os.path.exists(inc_keep):
            shutil.rmtree(inc_keep)
        shutil.copytree(INC, inc_keep)
        mutate()
        rc, out = swap()
        check(f"refused: {label}", rc == 2 and expect in out and "live data untouched" in out and tree(LIVE) == before, out[-400:])
        shutil.rmtree(INC)
        shutil.copytree(inc_keep, INC)

    def new_version(tiles, salt):
        T = fr_v1(os.path.join(base, "fr_vx"), tiles)
        P = os.path.join(base, "pub_" + salt)
        if os.path.exists(P):
            shutil.rmtree(P)
        stage_rc(os.path.join(base, "fr_vx"), P, cfile)
        sync(P, INC)
        return T

    refused("a live tile missing", lambda: new_version({A: t2[A], B: (60, 6, ["0_0"], "b9")}, "m"), "live tiles missing")
    refused("paths down 20% in one tile", lambda: new_version(dict(t2, **{B: (48, 6, ["0_0"], "b3")}), "d"), "paths fell from 60 to 48")

    def corrupt():
        Tx = new_version(dict(t2, **{C: (40, 4, ["0_0"], "c7")}), "c")
        with open(os.path.join(INC, C, Tx["tiles"][C]["v"], "starts.json"), "a") as f:
            f.write(" ")
    refused("a tile whose files do not hash to its v", corrupt, "do not hash to")

    def no_chunk():   # v recomputed after the chunk went: the hash matches, the index does not
        tiles = dict(t2, **{C: (40, 4, ["0_0", "9_9"], "c8")})
        Tx = fr_v1(os.path.join(base, "fr_vy"), tiles)
        os.remove(os.path.join(base, "fr_vy", C, "v1", "chunks", "9_9.json"))
        Tx["tiles"][C]["v"] = pub.tile_version(os.path.join(base, "fr_vy", C, "v1"))
        jdump(Tx, os.path.join(base, "fr_vy", "tiles.json"))
        P = os.path.join(base, "pub_y")
        stage_rc(os.path.join(base, "fr_vy"), P, cfile)
        sync(P, INC)
    refused("a chunk listed in index.json missing", no_chunk, "incomplete")

    def few_communes():
        new_version(dict(t2, **{C: (40, 4, ["0_0"], "c9")}), "k")
        communes_file(os.path.join(INC, "communes.json"), 20000)
    refused("communes down 43%", few_communes, "communes fell from 34836 to 20000")

    def bad_basemap():
        new_version(dict(t2, **{C: (40, 4, ["0_0"], "c10")}), "b")
        with open(os.path.join(INC, "basemap.pmtiles"), "wb") as f:
            f.write(b"NOTPMTI")
    refused("basemap without a PMTiles header", bad_basemap, "no PMTiles header")

    # a failure part-way: links fail for one tile -> exit 1, tiles.json not replaced
    new_version(dict(t2, **{B: (61, 6, ["0_0"], "b4"), C: (41, 4, ["0_0"], "c4")}), "f")
    tj_before = open(os.path.join(LIVE, "tiles.json"), "rb").read()
    real_link, calls = os.link, []

    def flaky(a, b, *k, **kw):
        calls.append(b)
        if len(calls) > 3:
            raise OSError(28, "No space left on device")
        return real_link(a, b, *k, **kw)
    new.os.link = flaky
    try:
        rc, out = swap()
    finally:
        new.os.link = real_link
    check("failure part-way: exit 1, tiles.json not replaced", rc == 1 and "FAILED" in out and
          open(os.path.join(LIVE, "tiles.json"), "rb").read() == tj_before, out[-300:])
    rc, out = swap()
    check("the same candidate then publishes cleanly (half-made .tmp cleared)", rc == 0 and "2 new tile versions" in out and
          not [p for p in tree(LIVE) if ".tmp" in p], out)

    # pruning: A's first version is used by neither tiles.json now? (prev = publish 2 -> A2; current A2)
    T3 = new_version(dict(t2, **{A: (106, 10, ["0_0", "1_0"], "a3"), B: (61, 6, ["0_0"], "b4"), C: (41, 4, ["0_0"], "c4")}), "p")
    rc, out = swap(time.time() + 86400)
    check("prune waits PRUNE_DAYS: A's first version kept after 1 day", rc == 0 and os.path.isdir(oldA), out)
    T4 = new_version(dict(t2, **{A: (107, 10, ["0_0", "1_0"], "a4"), B: (61, 6, ["0_0"], "b4"), C: (41, 4, ["0_0"], "c4")}), "q")
    rc, out = swap(time.time() + 8 * 86400)
    cur = json.load(open(os.path.join(LIVE, "tiles.json")))
    prev = json.load(open(os.path.join(LIVE, "tiles.prev.json")))
    keep = {(t, e["v"]) for t, e in cur["tiles"].items()} | {(t, e["v"]) for t, e in prev["tiles"].items()}
    have = {(t, v) for t in (A, B, C) for v in os.listdir(os.path.join(LIVE, t))}
    check("prune after 8 days: exactly the current and previous versions remain", rc == 0 and have == keep and "pruned" in out,
          [sorted(have - keep), sorted(keep - have), out[-200:]])

    sys.argv = ["qw-swap", "fr"]
    rc, out = run_quiet(new.main)
    check("main() dispatches fr to the tile swap", rc == 0 and "already live" in out, out)

    # S403: England is a tile region under the UK web root (tiles/); the UK's own files stay as they are
    ukroot = os.path.join(tmp, "eng", "www", "quietwalks-data")
    os.makedirs(os.path.join(ukroot, "v1"))
    jdump({"marker": "uk"}, os.path.join(ukroot, "v1", "index.json"))
    uk_before = tree(ukroot)
    new.LIVE = dict(new.LIVE, england=os.path.join(ukroot, "tiles"), uk=ukroot)
    os.makedirs(os.path.join(new.INCOMING, "england"))
    sync(P1, os.path.join(new.INCOMING, "england"))
    os.remove(os.path.join(new.INCOMING, "england", "communes.json"))
    check("england is a tile region", "england" in new.TILE_REGIONS and new.LIVE["england"].endswith("/tiles"))
    sys.argv = ["qw-swap", "england"]
    rc, out = run_quiet(new.main)
    check("england: first publish swapped under tiles/", rc == 0 and "3 new tile versions" in out
          and os.path.isfile(os.path.join(ukroot, "tiles", "tiles.json")), out)
    after = tree(ukroot)
    check("england: the UK web root's own files unchanged", {k: v for k, v in after.items() if not k.startswith("tiles/")} == uk_before)
    sys.argv = ["qw-swap", "uk"]
    rc, out = run_quiet(new.main)
    check("uk with no candidates: nothing to swap, tiles/ untouched", rc == 0 and "nothing to swap" in out and tree(ukroot) == after, out)
finally:
    shutil.rmtree(tmp)
print("ALL PASS" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
