#!/usr/bin/env python3
"""Box side of the Quiet Walks publish. Installed as /usr/local/bin/qw-swap and run
ONLY through a forced-command SSH key for the qwpush user:

  command="/usr/local/bin/qw-swap uk",restrict ssh-ed25519 AAAA... qw-swap-uk

The pipeline server has already rsync'd candidates (write-only rrsync key) into
INCOMING/<region>/, outside the web root. This script checks each candidate against
the live copy and swaps it in, keeping the previous copy as <name>.prev:

  v1.candidate/               -> <live>/v1            (index parses, every chunk file
                                                       present, paths/starts/chunks
                                                       down no more than 15%)
  postcodes.candidate/        -> <live>/postcodes     (postcode count down no more than 15%)
  basemap.pmtiles.candidate   -> <live>/basemap.pmtiles (PMTiles header, size down no
                                                       more than 15%)

France (S396) and England (S403) are TILE regions (England: INCOMING/england/, live under the UK
web root at tiles/, so the same data host serves both). France (S396) is a TILE region: INCOMING/fr/ holds the whole national tree as qw_fr_publish.py
staged it (<z_x_y>/<v>/..., tiles.json, optional communes.json and basemap.pmtiles) and stays
there between publishes, so rsync sends only new tile versions. Every check runs before
anything changes: each tile's folder rehashes to its <v>, has index.json, starts.json and every
chunk; no tile present in the live tiles.json disappears; no tile's paths, starts or chunks drop
more than 15%; communes and basemap as above. Then each NEW <z_x_y>/<v>/ is hard-linked into
the web root (an existing version is never rewritten), communes/basemap swapped like the UK's,
and tiles.json written LAST (previous kept as tiles.prev.json). Versions used by neither
tiles.json and older than PRUNE_DAYS are then removed. communes.json and basemap.pmtiles are
hard links too (S396-F2): one that is already the same file as the live one is left alone, and
a publish of only those (tiles.json unchanged) swaps just them.

Whatever the client asks to run is ignored: the region comes from this script's own
argument in authorized_keys. Exit codes: 0 swapped (or nothing to do), 1 failed,
2 a check refused a candidate. A refused candidate stays in INCOMING for inspection;
the live copy is never touched unless its check passed.
"""
import hashlib
import json
import os
import shutil
import sys
import time

INCOMING = "/var/lib/qwpush/incoming"
LIVE = {"uk": "/var/www/quietwalks-data",
        "fr": "/var/www/quietwalks-fr-data/tuiles",   # S396: served at soutenirmonchien.fr/balades/donnees/tuiles/
        "england": "/var/www/quietwalks-data/tiles"}  # S403: served at data.calmerwalks.com/tiles/ (and the
                                                      # site's /walks/finder-data/tiles/); uk never touches tiles/
TILE_REGIONS = ("fr", "england")
MAX_DROP = 0.15
PRUNE_DAYS = 7
LOG = "/var/lib/qwpush/qw-swap.log"


def log(region, msg):
    line = time.strftime("%Y-%m-%d %H:%M:%S ") + f"[{region}] " + msg
    print(line, flush=True)
    try:
        with open(LOG, "a") as f:
            f.write(line + "\n")
    except OSError:
        pass


def too_low(region, label, old, new):
    if old and new < old * (1 - MAX_DROP):
        log(region, f"REFUSED: {label} fell from {old} to {new}")
        return True
    log(region, f"check {label}: {old} -> {new} ok")
    return False


def check_v1(region, cand, live):
    with open(os.path.join(cand, "index.json")) as f:
        new = json.load(f)
    missing = [k for k in new.get("chunks", {}) if not os.path.isfile(os.path.join(cand, "chunks", k + ".json"))]
    if missing or not os.path.isfile(os.path.join(cand, "starts.json")):
        log(region, f"REFUSED: candidate incomplete (missing chunks {missing[:5]} or starts.json)")
        return False
    old = {}
    if os.path.exists(os.path.join(live, "index.json")):
        with open(os.path.join(live, "index.json")) as f:
            old = json.load(f)
    bad = (too_low(region, "paths", old.get("paths"), new.get("paths", 0))
           | too_low(region, "start points", old.get("starts"), new.get("starts", 0))
           | too_low(region, "chunks", len(old.get("chunks", {})), len(new.get("chunks", {}))))
    return not bad


def count_pc(d):
    n = 0
    for fn in os.listdir(d) if os.path.isdir(d) else []:
        with open(os.path.join(d, fn)) as f:
            n += len(json.load(f))
    return n


def check_postcodes(region, cand, live):
    return not too_low(region, "postcodes", count_pc(live), count_pc(cand))


def check_basemap(region, cand, live):
    with open(cand, "rb") as f:
        if f.read(7) != b"PMTiles":
            log(region, "REFUSED: basemap candidate has no PMTiles header")
            return False
    old = os.path.getsize(live) if os.path.exists(live) else 0
    return not too_low(region, "basemap bytes", old, os.path.getsize(cand))


def swap_in(cand, live):
    prev = live + ".prev"
    if os.path.isdir(prev) and not os.path.islink(prev):
        shutil.rmtree(prev)
    elif os.path.exists(prev):
        os.remove(prev)
    if os.path.exists(live):
        os.rename(live, prev)
    os.rename(cand, live)


# ---------------------------------------------------------------- tile regions (S396)
def _files(root):
    out = []
    for dp, dn, fn in os.walk(root):
        for f in fn:
            p = os.path.join(dp, f)
            out.append((os.path.relpath(p, root).replace(os.sep, "/"), p))
    return sorted(out)


def tile_version(root):   # the hash qw_fr_national.py writes as v
    h = hashlib.sha256()
    for rel, p in _files(root):
        with open(p, "rb") as f:
            h.update(rel.encode("utf-8") + b"\0" + hashlib.sha256(f.read()).hexdigest().encode("ascii") + b"\n")
    return h.hexdigest()[:16]


def check_tile(region, t, e, inc):
    d = os.path.join(inc, t, e["v"])
    if not os.path.isdir(d):
        log(region, f"REFUSED: {t}/{e['v']} not in the candidate")
        return False
    if tile_version(d) != e["v"]:
        log(region, f"REFUSED: {t}/{e['v']} files do not hash to {e['v']}")
        return False
    with open(os.path.join(d, "index.json")) as f:
        idx = json.load(f)
    missing = [k for k in idx.get("chunks", {}) if not os.path.isfile(os.path.join(d, "chunks", k + ".json"))]
    if missing or not os.path.isfile(os.path.join(d, "starts.json")):
        log(region, f"REFUSED: {t}/{e['v']} incomplete (missing chunks {missing[:5]} or starts.json)")
        return False
    return True


def tile_drop(region, t, old, new):
    for k in ("paths", "starts", "chunks"):
        if old.get(k) and new.get(k, 0) < old[k] * (1 - MAX_DROP):
            log(region, f"REFUSED: {t} {k} fell from {old[k]} to {new.get(k, 0)}")
            return True
    return False


def link_new(src, dst):
    tmp = dst + ".tmp"
    if os.path.exists(tmp):
        shutil.rmtree(tmp)
    os.makedirs(tmp)
    for rel, p in _files(src):
        q = os.path.join(tmp, rel)
        os.makedirs(os.path.dirname(q), exist_ok=True)
        os.link(p, q)
    os.rename(tmp, dst)


def replace_copy(src, dst):
    shutil.copyfile(src, dst + ".tmp")
    os.chmod(dst + ".tmp", 0o644)
    os.replace(dst + ".tmp", dst)


def prune(region, live, keep, now):
    gone = 0
    for t in sorted(os.listdir(live)):
        td = os.path.join(live, t)
        if not os.path.isdir(td):
            continue
        for v in sorted(os.listdir(td)):
            vd = os.path.join(td, v)
            if (t, v) in keep or not os.path.isdir(vd) or now - os.path.getmtime(vd) < PRUNE_DAYS * 86400:
                continue
            shutil.rmtree(vd)
            gone += 1
    if gone:
        log(region, f"pruned {gone} old tile versions")


def same_file(a, b):
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def replace_link(src, dst):   # S396-F2: extras are hard links too, so "already live" is "same file"
    tmp = dst + ".tmp"
    if os.path.lexists(tmp):
        os.remove(tmp)
    os.link(src, tmp)
    os.replace(tmp, dst)


EXTRAS = ("communes.json", "basemap.pmtiles")


def swap_tiles(region, now=None):
    inc, live = os.path.join(INCOMING, region), LIVE[region]
    tj = os.path.join(inc, "tiles.json")
    if not os.path.isfile(tj):
        log(region, "nothing to swap")
        return 0
    with open(tj, "rb") as f:
        raw = f.read()
    live_tj = os.path.join(live, "tiles.json")
    tiles_new = True
    if os.path.isfile(live_tj):
        with open(live_tj, "rb") as f:
            tiles_new = f.read() != raw
    todo = [n for n in EXTRAS if os.path.isfile(os.path.join(inc, n))
            and not same_file(os.path.join(inc, n), os.path.join(live, n))]
    if not tiles_new and not todo:
        log(region, "nothing to swap (tiles.json already live)")
        return 0
    try:
        new = json.loads(raw)
        old = {}
        if os.path.isfile(live_tj):
            with open(live_tj) as f:
                old = json.load(f)
        fresh = []
        if tiles_new:
            gone = sorted(set(old.get("tiles", {})) - set(new["tiles"]))
            if gone:
                log(region, f"REFUSED: {len(gone)} live tiles missing from the candidate, e.g. {gone[:5]}")
                log(region, "live data untouched")
                return 2
            for t, e in sorted(new["tiles"].items()):
                if os.path.isdir(os.path.join(live, t, e["v"])):
                    continue                                   # this version is already live
                if not check_tile(region, t, e, inc) or tile_drop(region, t, old.get("tiles", {}).get(t, {}), e):
                    log(region, "live data untouched")
                    return 2
                fresh.append((t, e["v"]))
        extras = []
        if "communes.json" in todo:
            with open(os.path.join(inc, "communes.json")) as f:
                n_new = len(json.load(f).get("communes", []))
            n_old = 0
            if os.path.isfile(os.path.join(live, "communes.json")):
                with open(os.path.join(live, "communes.json")) as f:
                    n_old = len(json.load(f).get("communes", []))
            if too_low(region, "communes", n_old, n_new):
                log(region, "live data untouched")
                return 2
            extras.append("communes.json")
        if "basemap.pmtiles" in todo:
            if not check_basemap(region, os.path.join(inc, "basemap.pmtiles"), os.path.join(live, "basemap.pmtiles")):
                log(region, "live data untouched")
                return 2
            extras.append("basemap.pmtiles")
    except Exception as e:  # noqa: BLE001
        log(region, f"FAILED: check raised {e!r}")
        return 1
    if tiles_new:
        log(region, f"check {len(new['tiles'])} tiles: {len(fresh)} new versions, the rest already live")
    try:
        os.makedirs(live, exist_ok=True)
        for t, v in fresh:
            os.makedirs(os.path.join(live, t), exist_ok=True)
            link_new(os.path.join(inc, t, v), os.path.join(live, t, v))
        for name in extras:
            replace_link(os.path.join(inc, name), os.path.join(live, name))
        if tiles_new:
            if os.path.isfile(live_tj):
                replace_copy(live_tj, os.path.join(live, "tiles.prev.json"))
            replace_copy(tj, live_tj)                         # last: visitors now get the new versions
    except OSError as e:
        log(region, f"FAILED: swap: {e!r}")
        return 1
    if not tiles_new:   # S396-F2: communes or basemap alone; tiles.json, tiles.prev.json and pruning untouched
        log(region, "SWAPPED " + ", ".join(extras) + " (tiles.json unchanged)")
        return 0
    log(region, f"SWAPPED tiles.json ({len(fresh)} new tile versions"
        + (", " + ", ".join(extras) if extras else "") + "; previous kept as tiles.prev.json)")
    keep = {(t, e["v"]) for t, e in new["tiles"].items()}
    keep |= {(t, e["v"]) for t, e in old.get("tiles", {}).items()}
    try:
        prune(region, live, keep, now or time.time())
    except OSError as e:
        log(region, f"prune skipped: {e!r}")
    return 0


def main():
    region = sys.argv[1] if len(sys.argv) == 2 else ""
    if region not in LIVE:
        print(f"qw-swap: unknown region {region!r}", file=sys.stderr)
        return 1
    if region in TILE_REGIONS:
        return swap_tiles(region)
    inc, live = os.path.join(INCOMING, region), LIVE[region]
    plan = [("v1.candidate", "v1", check_v1),
            ("postcodes.candidate", "postcodes", check_postcodes),
            ("basemap.pmtiles.candidate", "basemap.pmtiles", check_basemap)]
    todo = [(os.path.join(inc, c), os.path.join(live, n), n, chk) for c, n, chk in plan
            if os.path.exists(os.path.join(inc, c))]
    if not todo:
        log(region, "nothing to swap")
        return 0
    for cand, dest, name, chk in todo:          # check everything before swapping anything
        try:
            ok = chk(region, cand, dest)
        except Exception as e:  # noqa: BLE001
            log(region, f"FAILED: check of {name} raised {e!r}")
            return 1
        if not ok:
            log(region, "live data untouched")
            return 2
    for cand, dest, name, _ in todo:
        try:
            swap_in(cand, dest)
        except OSError as e:
            log(region, f"FAILED: swap of {name}: {e!r}")
            return 1
        log(region, f"SWAPPED {name} (previous kept as {name}.prev)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
