#!/usr/bin/env python3
"""Quiet Walks France: publish a national tree to the web box (S396). Standard library only.

    python3 qw_fr_publish.py stage FR_V1 PUB [--communes FILE] [--basemap FILE]
    python3 qw_fr_publish.py push PUB [--dry-run] [--region fr|england]

stage: build PUB, the tree as the web serves it, from a gated national tree (qw_fr_national.py
       FR_V1 with tiles.json and gate.json PASS). Every file is a HARD LINK (no copy, no disk):
         PUB/<z_x_y>/<v>/{index,starts,forests}.json, chunks/<k>.json   (from FR_V1/<z_x_y>/v1/)
         PUB/tiles.json                                                  (FR_V1's, unchanged)
         PUB/communes.json, PUB/basemap.pmtiles                          (when given)
       <v> is the tile's version in tiles.json; stage recomputes it from the files and refuses
       on any mismatch, so a folder name always matches its content. PUB is new (refuses to
       reuse a folder), FR_V1 is never written.
push:  rsync PUB into the box's staging folder with the write-only key (regions/fr.json
       "publish": ssh, push_key, swap_key), then run the box's swap (qw-swap fr), which checks
       again and links only NEW tile versions into the web root, tiles.json last. Old versions
       stay until the box prunes them (unused by the current and previous tiles.json and older
       than 7 days), so a page open across a publish keeps working. On success the published
       tiles.json is kept as data/fr/tiles.json: the PREV_TILES_JSON of the next gate.

Exit codes: 0 ok, 1 failed, 2 refused before anything was written or pushed. The live site
changes only when the box swap succeeds.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TILE_FILES = ("index.json", "starts.json", "forests.json")


def die(msg, code=2):
    print("REFUSED: " + msg if code == 2 else "FAILED: " + msg, file=sys.stderr)
    sys.exit(code)


def sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def tile_files(root):
    out = []
    for dp, dn, fn in os.walk(root):
        for f in fn:
            p = os.path.join(dp, f)
            out.append((os.path.relpath(p, root).replace(os.sep, "/"), p))
    return sorted(out)


def tile_version(root):   # the same hash as qw_fr_national.py tile_version (S394 T1)
    h = hashlib.sha256()
    for rel, p in tile_files(root):
        h.update(rel.encode("utf-8") + b"\0" + sha(p).encode("ascii") + b"\n")
    return h.hexdigest()[:16]


def link_tree(src, dst):
    os.makedirs(dst)
    for rel, p in tile_files(src):
        q = os.path.join(dst, rel)
        os.makedirs(os.path.dirname(q), exist_ok=True)
        os.link(p, q)


def cmd_stage(fr_v1, pub, communes=None, basemap=None):
    fr_v1, pub = os.path.abspath(fr_v1), os.path.abspath(pub)
    if os.path.exists(pub):
        die(f"{pub} exists: stage into a new folder")
    tj = os.path.join(fr_v1, "tiles.json")
    gj = os.path.join(fr_v1, "gate.json")
    if not os.path.isfile(tj) or not os.path.isfile(gj):
        die(f"{fr_v1} has no tiles.json or gate.json: run qw_fr_national.py index and gate first")
    gate = json.load(open(gj, encoding="utf-8"))
    if gate.get("result") != "PASS":
        die(f"gate.json result is {gate.get('result')!r}, not PASS")
    T = json.load(open(tj, encoding="utf-8"))
    for t, e in sorted(T["tiles"].items()):
        v1 = os.path.join(fr_v1, t, "v1")
        if not os.path.isdir(v1):
            die(f"{t}: no v1 folder")
        got = tile_version(v1)
        if got != e["v"]:
            die(f"{t}: files hash to {got}, tiles.json says {e['v']} (re-run index and gate)")
    if communes:
        doc = json.load(open(communes, encoding="utf-8"))
        if len(doc.get("communes", [])) < 30000:
            die(f"{communes}: {len(doc.get('communes', []))} communes, expected the national file")
    if basemap:
        with open(basemap, "rb") as f:
            if f.read(7) != b"PMTiles":
                die(f"{basemap}: no PMTiles header")
    tmp = pub + ".tmp"
    if os.path.exists(tmp):
        shutil.rmtree(tmp)
    os.makedirs(tmp)
    try:
        for t, e in sorted(T["tiles"].items()):
            link_tree(os.path.join(fr_v1, t, "v1"), os.path.join(tmp, t, e["v"]))
        os.link(tj, os.path.join(tmp, "tiles.json"))
        if communes:
            os.link(communes, os.path.join(tmp, "communes.json"))
        if basemap:
            os.link(basemap, os.path.join(tmp, "basemap.pmtiles"))
    except OSError as e:
        shutil.rmtree(tmp)
        die(f"linking failed ({e}); nothing staged", 1)
    os.rename(tmp, pub)
    n = sum(len(tile_files(os.path.join(pub, t))) for t in T["tiles"])
    print(f"staged {len(T['tiles'])} tiles ({n} files, hard links) in {pub}"
          + (", communes.json" if communes else "") + (", basemap.pmtiles" if basemap else ""))


def ssh_opts(key):
    return ["ssh", "-i", os.path.expanduser(key), "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes",
            "-o", "ConnectTimeout=30"]


def rsync_cmds(pub, dest, rsh=None, dry_run=False):
    """The two rsync runs of a push (S396). 1: the whole tree with --delete; tile folders are
    named by version, so rsync's quick check (size + mtime) is safe for them. 2: the small control
    files again with --checksum: a new tiles.json can match the old one's size and mtime second
    (found by test_qw_swap.py with real rsync, S396 C5), and the quick check would skip it."""
    base = ["rsync", "-rt", "--chmod=D755,F644"] + (["-e", rsh] if rsh else []) + \
        (["--dry-run", "--itemize-changes"] if dry_run else [])
    ctrl = [os.path.join(pub, f) for f in ("tiles.json", "communes.json") if os.path.isfile(os.path.join(pub, f))]
    return [base + ["--delete", pub.rstrip("/") + "/", dest], base + ["--checksum"] + ctrl + [dest]]


def cmd_push(pub, dry_run=False, region_id="fr"):
    pub = os.path.abspath(pub)
    region = json.load(open(os.path.join(HERE, "regions", region_id + ".json"), encoding="utf-8"))
    P = region.get("publish")
    if not P or not all(P.get(k) for k in ("ssh", "push_key", "swap_key")):
        die(f"regions/{region_id}.json has no publish block (ssh, push_key, swap_key)")
    if not os.path.isfile(os.path.join(pub, "tiles.json")):
        die(f"{pub}/tiles.json missing: stage first")
    for cmd in rsync_cmds(pub, P["ssh"] + ":", " ".join(ssh_opts(P["push_key"])), dry_run):
        r = subprocess.run(cmd, capture_output=True, text=True)
        print((r.stdout + r.stderr).strip()[-4000:])
        if r.returncode != 0:
            die(f"rsync exited {r.returncode}; live site untouched", 1)
    if dry_run:
        print("dry run: nothing sent, no swap")
        return
    r = subprocess.run(ssh_opts(P["swap_key"]) + [P["ssh"], "swap"], capture_output=True, text=True)
    print((r.stdout + r.stderr).strip()[-4000:])
    if r.returncode != 0:
        die(f"box swap exited {r.returncode} (2 = its own check refused); live site unchanged", r.returncode)
    keep = os.path.join(HERE, region["local_data"])
    os.makedirs(keep, exist_ok=True)
    shutil.copyfile(os.path.join(pub, "tiles.json"), os.path.join(keep, "tiles.json.tmp"))
    os.replace(os.path.join(keep, "tiles.json.tmp"), os.path.join(keep, "tiles.json"))
    print(f"published; {os.path.join(keep, 'tiles.json')} is the next gate's PREV_TILES_JSON")


def main(argv):
    def opt(flag):
        if flag in argv:
            i = argv.index(flag)
            v = argv[i + 1]
            del argv[i:i + 2]
            return v
        return None
    communes, basemap = opt("--communes"), opt("--basemap")
    region_id = opt("--region") or "fr"          # S403: England is --region england
    if region_id not in ("fr", "england"):
        raise SystemExit(f"--region fr|england, got {region_id!r}")
    dry = "--dry-run" in argv
    argv = [a for a in argv if a != "--dry-run"]
    if len(argv) == 3 and argv[0] == "stage":
        cmd_stage(argv[1], argv[2], communes, basemap)
    elif len(argv) == 2 and argv[0] == "push":
        cmd_push(argv[1], dry, region_id)
    else:
        raise SystemExit(__doc__)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
