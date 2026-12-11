#!/usr/bin/env python3
"""Quiet Walks France: national pass over one monthly engine run (S394).

    qw_fr_national.py dedupe SRC DST
    qw_fr_national.py index DST [--region fr|england]
    qw_fr_national.py gate DST GRID_JSON [PREV_TILES_JSON]

dedupe: SRC is a monthly tile tree (BASE/tiles_m: <z_x_y>/tile.json and <z_x_y>/v1/...).
DST must not exist. It is built from hard links to SRC (no extra disk), so SRC is
never written. Only the starts.json of tiles that lose a start is rewritten, to a
temporary file swapped in with os.replace (writing into a hard-linked file would
change SRC too).

Rule (S394 D1): the engine's own export rule, applied only between starts in
different tiles. Every start is taken in the engine's order - class (0 car park,
1 big car park, 2 'noparking': trailhead or village centre), then more paths first,
then tile, then position in the file - and is dropped if a start already kept in
ANOTHER tile lies closer than 300 m (1,000 m for class 2). Within-tile results
are the engine's and are kept as they are.

Writes DST/dedupe.json: the rule, counts and every dropped start with the start
that beat it.

index (S394 T1): writes DST/tiles.json, the national index the finder loads:
{format, zoom, region, built, pbf_timestamp, start_radius_m, dedupe, tiles: {key: {core, paths,
starts, chunks, bytes, v}}}. v is a 16-hex hash of the tile's v1 files (names and
contents), so the phone and the publish step can skip unchanged tiles. Refuses if
the tiles do not share one pbf_timestamp.

gate (S394 G1): integrity checks that refuse every time - the tiles are exactly
the grid's core tiles; tiles.json still matches the files; every listed chunk
exists, parses and has its listed row count; no path id in two tiles; start path
references missing <= 0.01 % and no start with none found; start totals agree
with dedupe.json and tiles.json. Then the change check: with PREV_TILES_JSON, a
tile whose paths, starts or chunks drop more than 15 % refuses; without it the
check is recorded as "no baseline" (first publish). Writes DST/gate.json.

Exit codes: 0 ok; 2 refused before writing (bad input); 3 gate refused.
"""
import collections
import hashlib
import json
import math
import os
import re
import sys

R_EARTH = 6371008.8
GAP_M = {0: 300, 1: 300, 2: 1000}
TILE_RE = re.compile(r"^\d+_\d+_\d+$")


def die(msg):
    print("REFUSED: " + msg)
    sys.exit(2)


def sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def dist_m(a, b):
    la = math.radians((a[0] + b[0]) / 2)
    return math.hypot(math.radians(b[1] - a[1]) * R_EARTH * math.cos(la),
                      math.radians(b[0] - a[0]) * R_EARTH)


def start_class(flags):
    if "noparking" in flags:
        return 2
    return 1 if "big" in flags else 0


def dump_like(original_bytes, data):
    """Serialise data the way the original file was written; None if no match."""
    obj = json.loads(original_bytes)
    for seps in ((",", ":"), (", ", ": ")):
        for ascii_ in (False, True):
            for nl in ("", "\n"):
                s = (json.dumps(obj, separators=seps, ensure_ascii=ascii_) + nl).encode("utf-8")
                if s == original_bytes:
                    return (json.dumps(data, separators=seps, ensure_ascii=ascii_) + nl).encode("utf-8")
    return None


def tiles_in(src):
    names = sorted(n for n in os.listdir(src)
                   if TILE_RE.match(n) and os.path.isfile(os.path.join(src, n, "v1", "starts.json")))
    if not names:
        die(f"no <z_x_y>/v1/starts.json under {src}")
    return names


def plan(src, names):
    """Return (starts list, drops). Each start: (lat, lon, tile, idx, cls, npaths, name)."""
    A = []
    for t in names:
        rows = json.load(open(os.path.join(src, t, "v1", "starts.json"), encoding="utf-8"))
        if not isinstance(rows, list):
            die(f"{t}: starts.json is not a list")
        for i, s in enumerate(rows):
            if not (isinstance(s, list) and len(s) == 5):
                die(f"{t} start {i}: expected [lat, lon, name, flags, path_ids_delta]")
            A.append((s[0], s[1], t, i, start_class(s[3]), len(s[4]), s[2]))
    # cells >= 1 km in both directions over France's and England's latitudes (41-56 N: 0.02 deg lon >= 1.24 km)
    H = collections.defaultdict(list)
    cell = lambda a: (int(a[0] // 0.01), int(a[1] // 0.02))
    for k, a in enumerate(A):
        H[cell(a)].append(k)
    order = sorted(range(len(A)), key=lambda k: (A[k][4], -A[k][5], A[k][2], A[k][3]))
    kept, drops = set(), []
    for k in order:
        a = A[k]
        gap = GAP_M[a[4]]
        cx, cy = cell(a)
        best = None
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for j in H.get((cx + dx, cy + dy), ()):
                    if j in kept and not A[j][2] == a[2]:
                        d = dist_m(a, A[j])
                        if d < gap and (best is None or d < best[1]):
                            best = (j, d)
        if best:
            drops.append((k, best[0], best[1]))
        else:
            kept.add(k)
    return A, drops


def link_tree(src_tile, dst_tile):
    """Hard-link tile.json and v1/ (recursively) of one tile into DST."""
    os.makedirs(dst_tile)
    os.link(os.path.join(src_tile, "tile.json"), os.path.join(dst_tile, "tile.json"))
    for root, dirs, files in os.walk(os.path.join(src_tile, "v1")):
        rel = os.path.relpath(root, src_tile)
        os.makedirs(os.path.join(dst_tile, rel), exist_ok=True)
        for f in files:
            os.link(os.path.join(root, f), os.path.join(dst_tile, rel, f))


def cmd_dedupe(src, dst):
    src, dst = os.path.abspath(src), os.path.abspath(dst)
    if os.path.exists(dst):
        die(f"{dst} exists")
    if not os.path.isdir(src):
        die(f"{src} is not a directory")
    names = tiles_in(src)
    for t in names:
        if not os.path.isfile(os.path.join(src, t, "tile.json")):
            die(f"{t}: no tile.json")
    before = {t: sha(os.path.join(src, t, "v1", "starts.json")) for t in names}
    A, drops = plan(src, names)
    gone = collections.defaultdict(set)
    for k, j, d in drops:
        gone[A[k][2]].add(A[k][3])
    # check every file we will rewrite can be written in its original format
    new_bytes = {}
    for t, idxs in gone.items():
        p = os.path.join(src, t, "v1", "starts.json")
        raw = open(p, "rb").read()
        rows = json.loads(raw)
        out = dump_like(raw, [r for i, r in enumerate(rows) if i not in idxs])
        if out is None:
            die(f"{t}: cannot reproduce the original starts.json format")
        new_bytes[t] = out
    os.makedirs(dst)
    for t in names:
        link_tree(os.path.join(src, t), os.path.join(dst, t))
    for t, out in new_bytes.items():
        p = os.path.join(dst, t, "v1", "starts.json")
        with open(p + ".tmp", "wb") as f:
            f.write(out)
        os.replace(p + ".tmp", p)
    after = {t: sha(os.path.join(src, t, "v1", "starts.json")) for t in names}
    if before != after:
        die("SRC starts.json changed during the run")
    rec = lambda k: {"tile": A[k][2], "idx": A[k][3], "lat": A[k][0], "lon": A[k][1],
                     "name": A[k][6], "class": A[k][4], "paths": A[k][5]}
    report = {
        "source": src,
        "rule": "engine export rule across tiles only: 300 m (class 0, 1), 1000 m (class 2 'noparking'); "
                "order class, paths desc, tile, idx",
        "tiles": len(names),
        "starts_in": len(A),
        "dropped": len(drops),
        "starts_out": len(A) - len(drops),
        "dropped_by_class": {str(c): n for c, n in sorted(collections.Counter(A[k][4] for k, _, _ in drops).items())},
        "tiles_changed": sorted(gone),
        "drops": [{**rec(k), "by": rec(j), "d_m": round(d, 1)} for k, j, d in drops],
    }
    with open(os.path.join(dst, "dedupe.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    # read back what we wrote
    total = sum(len(json.load(open(os.path.join(dst, t, "v1", "starts.json"), encoding="utf-8"))) for t in names)
    if not total == len(A) - len(drops):
        die(f"read-back {total} starts, expected {len(A) - len(drops)}")
    print(f"dedupe: tiles {len(names)} starts_in {len(A)} dropped {len(drops)} starts_out {total} "
          f"by_class {report['dropped_by_class']} tiles_changed {len(gone)}")
    print(f"dedupe: wrote {dst} (hard links; {len(gone)} starts.json rewritten) and {dst}/dedupe.json")


MAX_DROP = 0.15
MAX_MISSING_REFS = 0.0001


def tile_files(v1):
    """Sorted (relative path, absolute path) of every file under a tile's v1/."""
    out = []
    for root, dirs, files in os.walk(v1):
        for f in files:
            p = os.path.join(root, f)
            out.append((os.path.relpath(p, v1).replace(os.sep, "/"), p))
    return sorted(out)


def tile_version(v1):
    h = hashlib.sha256()
    for rel, p in tile_files(v1):
        h.update(rel.encode("utf-8") + b"\0" + sha(p).encode("ascii") + b"\n")
    return h.hexdigest()[:16]


def tile_entry(dst, t):
    v1 = os.path.join(dst, t, "v1")
    tj = json.load(open(os.path.join(dst, t, "tile.json"), encoding="utf-8"))
    idx = json.load(open(os.path.join(v1, "index.json"), encoding="utf-8"))
    starts = json.load(open(os.path.join(v1, "starts.json"), encoding="utf-8"))
    return tj, idx, {
        "core": tj["core"],
        "paths": sum(c["count"] for c in idx["chunks"].values()),
        "starts": len(starts),
        "chunks": len(idx["chunks"]),
        "bytes": sum(os.path.getsize(p) for _, p in tile_files(v1)),
        "v": tile_version(v1),
    }


def cmd_index(dst, region="fr"):
    dst = os.path.abspath(dst)
    dd = os.path.join(dst, "dedupe.json")
    if not os.path.isfile(dd):
        die(f"{dd} missing: run dedupe first")
    names = tiles_in(dst)
    tiles, stamps, built, fmts, radii = {}, set(), set(), set(), set()
    for t in names:
        tj, idx, e = tile_entry(dst, t)
        stamps.add(tj.get("pbf_timestamp"))
        built.add(idx.get("built"))
        fmts.add(idx.get("format"))
        radii.add(idx.get("start_radius_m"))
        tiles[t] = e
    if not len(stamps) == 1 or None in stamps:
        die(f"tiles do not share one pbf_timestamp: {sorted(map(str, stamps))}")
    if not len(radii) == 1 or None in radii:
        die(f"tiles do not share one start_radius_m: {sorted(map(str, radii))}")
    if not fmts == {2}:
        die(f"expected engine tile format 2, found {sorted(map(str, fmts))}")
    d = json.load(open(dd, encoding="utf-8"))
    out = {
        "format": 1,
        "zoom": 9,
        "region": region,
        "built": max(b for b in built if b),
        "pbf_timestamp": stamps.pop(),
        "start_radius_m": radii.pop(),
        "dedupe": {"starts_in": d["starts_in"], "dropped": d["dropped"], "starts_out": d["starts_out"]},
        "tiles": tiles,
    }
    p = os.path.join(dst, "tiles.json")
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump(out, f, separators=(",", ":"), ensure_ascii=False)
    os.replace(p + ".tmp", p)
    print(f"index: {len(tiles)} tiles, paths {sum(e['paths'] for e in tiles.values())}, "
          f"starts {sum(e['starts'] for e in tiles.values())}, "
          f"bytes {sum(e['bytes'] for e in tiles.values())}, built {out['built']}, "
          f"pbf {out['pbf_timestamp']} -> {p} ({os.path.getsize(p)} bytes)")


def cmd_gate(dst, grid_path, prev_path=None):
    dst = os.path.abspath(dst)
    tp = os.path.join(dst, "tiles.json")
    if not os.path.isfile(tp):
        die(f"{tp} missing: run index first")
    T = json.load(open(tp, encoding="utf-8"))
    grid = json.load(open(grid_path, encoding="utf-8"))
    checks = []

    def check(name, ok, **info):
        checks.append({"check": name, "ok": bool(ok), **info})

    # 1. exactly the grid's core tiles
    core = {f"{g['z']}_{g['x']}_{g['y']}" for g in grid["tiles"] if g.get("core_depts")}
    have = set(T["tiles"])
    on_disk = set(tiles_in(dst))
    check("tiles = grid core tiles", core == have == on_disk and len(core) == grid.get("core_count"),
          grid_core=len(core), grid_core_count=grid.get("core_count"), in_tiles_json=len(have),
          on_disk=len(on_disk), missing=sorted(core - have)[:20], extra=sorted(have - core)[:20])

    # 2. tiles.json still matches the files
    stale = [t for t in sorted(have & on_disk)
             if not tile_version(os.path.join(dst, t, "v1")) == T["tiles"][t]["v"]]
    check("tiles.json matches files", not stale, stale=stale[:20])

    # 3. chunks: listed files exist, parse, row counts; 4. path ids unique
    owner, dup, bad_chunks, unlisted = {}, 0, [], []
    for t in sorted(have & on_disk):
        v1 = os.path.join(dst, t, "v1")
        idx = json.load(open(os.path.join(v1, "index.json"), encoding="utf-8"))
        listed = set(idx["chunks"])
        for f in os.listdir(os.path.join(v1, "chunks")):
            if f.endswith(".json") and f[:-5] not in listed:
                unlisted.append(f"{t}/{f}")
        for k, c in idx["chunks"].items():
            try:
                rows = json.load(open(os.path.join(v1, "chunks", k + ".json"), encoding="utf-8"))
            except (OSError, ValueError) as e:
                bad_chunks.append(f"{t}/{k}: {type(e).__name__}")
                continue
            if not len(rows) == c["count"]:
                bad_chunks.append(f"{t}/{k}: {len(rows)} rows, index says {c['count']}")
            for r in rows:
                if r[0] in owner:
                    dup += 1
                else:
                    owner[r[0]] = t
    check("chunks listed, present, parse, counts", not bad_chunks and not unlisted,
          bad=bad_chunks[:20], unlisted=unlisted[:20])
    check("no path id in two tiles", dup == 0, paths=len(owner), duplicates=dup)

    # 5. start references; 6. start totals
    refs = miss = none_found = n_starts = 0
    per_tile_starts = {}
    for t in sorted(have & on_disk):
        st = json.load(open(os.path.join(dst, t, "v1", "starts.json"), encoding="utf-8"))
        per_tile_starts[t] = len(st)
        for s in st:
            n, m = 0, 0
            for d in s[4]:
                n += d
                m += n not in owner
            refs += len(s[4])
            miss += m
            none_found += (m == len(s[4]))
            n_starts += 1
    check("start path references", refs and miss / refs <= MAX_MISSING_REFS and none_found == 0,
          refs=refs, missing=miss, missing_share=round(miss / refs, 7) if refs else None,
          limit=MAX_MISSING_REFS, starts_with_none_found=none_found)
    dd = json.load(open(os.path.join(dst, "dedupe.json"), encoding="utf-8"))
    check("start totals agree", n_starts == dd["starts_out"] == T["dedupe"]["starts_out"] ==
          sum(e["starts"] for e in T["tiles"].values()),
          on_disk=n_starts, dedupe_json=dd["starts_out"], tiles_json=T["dedupe"]["starts_out"])

    # 7. change check against the previous publish
    if prev_path:
        P = json.load(open(prev_path, encoding="utf-8"))
        drops = []
        for t, e in sorted(T["tiles"].items()):
            o = P["tiles"].get(t)
            if not o:
                continue
            for k in ("paths", "starts", "chunks"):
                if o[k] and (o[k] - e[k]) / o[k] > MAX_DROP:
                    drops.append(f"{t} {k} {o[k]} -> {e[k]}")
        check("no tile drops > 15 % vs previous publish", not drops, previous=prev_path,
              previous_built=P.get("built"), drops=drops[:40], drop_count=len(drops))
    else:
        checks.append({"check": "no tile drops > 15 % vs previous publish", "ok": True,
                       "skipped": "no baseline (first publish)"})

    ok = all(c["ok"] for c in checks)
    rep = {"tiles_json": tp, "built": T["built"], "pbf_timestamp": T["pbf_timestamp"],
           "result": "PASS" if ok else "REFUSED", "checks": checks}
    with open(os.path.join(dst, "gate.json"), "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, indent=1)
    for c in checks:
        extra = {k: v for k, v in c.items() if k not in ("check", "ok") and v not in ([], None)}
        print(("ok   " if c["ok"] else "FAIL ") + c["check"] + "  " + json.dumps(extra, ensure_ascii=False))
    print(f"gate: {rep['result']} -> {dst}/gate.json")
    sys.exit(0 if ok else 3)


def main(argv):
    if len(argv) == 4 and argv[1] == "dedupe":
        cmd_dedupe(argv[2], argv[3])
    elif len(argv) == 3 and argv[1] == "index":
        cmd_index(argv[2])
    elif len(argv) == 5 and argv[1] == "index" and argv[3] == "--region" and re.match(r"^[a-z]+$", argv[4]):
        cmd_index(argv[2], argv[4])     # S403: England is --region england; France stays the default
    elif len(argv) in (4, 5) and argv[1] == "gate":
        cmd_gate(argv[2], argv[3], argv[4] if len(argv) == 5 else None)
    else:
        print(__doc__)
        sys.exit(1)


if __name__ == "__main__":
    main(sys.argv)
