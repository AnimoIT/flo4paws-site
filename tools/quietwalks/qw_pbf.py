#!/usr/bin/env python3
"""qw_pbf.py - build Overpass-shaped Quiet Walks caches from a Geofabrik .osm.pbf (S389).

The engine (quietwalks.py) reads cache/<query>_<n>.json files shaped like Overpass
`out tags geom` answers. This writes the same files from an OSM extract, so the
engine runs unchanged with --offline.

  qw_pbf.py header PBF
  qw_pbf.py circle PBF[,PBF...] REGION_JSON CACHE_DIR [--storage S]
        one cache for a region's 30 km circle, split into the engine's 9 fetch
        tiles in Overpass order (the parity test against an Overpass build)
  qw_pbf.py tiles  PBF[,PBF...] REGION_JSON OUT_DIR [--zoom 9] [--margin 3000] [--storage S]
                   [--bbox S,W,N,E | --tiles GRID_JSON [--use core|margin]]
        one cache folder per slippy-map tile (z/x/y) that the extract touches,
        each with a tile.json for quietwalks.py's tile mode (QW_TILE).
        --tiles (S392) boxes only the tiles of a qw_grid.py grid.json (core: tiles whose
        core box touches the country; margin: core or margin), not every tile in the
        PBFs' bbox: Geofabrik's regions reach over the borders (S391-F3)
  --roads (S392, any mode) also writes roads_<n>.json: the minor roads the walk planner
        (qw_planner.py) uses as connectors (tertiary, unclassified, residential, service
        without driveways and parking aisles, ...). The engine never reads them; off by default.

Several PBFs (comma-separated; S390, ruling Q3: France from Geofabrik's region files)
must share one replication timestamp. They are read one after another into the same
spool, each with its own node index (deleted after its read when the storage names a
file), and an element seen in two files is kept once: Geofabrik's region extracts carry
complete ways and multipolygons, so border duplicates are identical (S390 R7: 3,558 of
3,558, and the merged circle byte-identical to france-latest). A duplicate that differs
is counted and logged. Relations that are not multipolygons (type=boundary nature reserves,
routes) are not completed by Geofabrik: each file carries the full member list but only the
member geometries it holds (S390 R9: Parc national de forets, Bourgogne/Champagne). When the
member lists are equal, the copies are merged member by member, which gives the whole
relation; otherwise the copy with more member geometries is kept.

Elements are matched with the same tag rules as the engine's Overpass queries and
kept for a box when a node lies in it, or a way segment (or a relation member
way) crosses it, as Overpass does. Known gaps: relation members that are nodes
get no coordinates, and relations inside relations are not expanded (neither
matters to the engine).

Standard library + pyosmium (pip install --user osmium).
"""
import array
import json
import math
import os
import re
import sys
import time

import osmium

HERE = os.path.dirname(os.path.abspath(__file__))


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


# ---------------------------------------------------------------- tag rules (mirror QUERIES)
R = re.compile
PATH_HW = R(r"^(footway|path|bridleway|track|cycleway|steps|byway)$")
PROW = R(r"public_footpath|public_bridleway|restricted_byway|byway_open_to_all_traffic")
F_LEIS = R(r"^(park|playground|dog_park|picnic_site|pitch|recreation_ground)$")
F_TOUR = R(r"^(attraction|picnic_site|viewpoint|visitor_centre|camp_site|caravan_site)$")
F_AMEN = R(r"^(cafe|pub|school|dog_toilet|animal_boarding|animal_shelter)$")
F_LAND = R(r"^(residential|meadow|farmyard)$")
F_BARR = R(r"^(stile|cattle_grid)$")
F_MAJOR = R(r"^(motorway|trunk|primary|secondary|motorway_link|trunk_link|primary_link)$")
CYCLE_RT = R(r"^(bicycle|mtb)$")
WALK_RT = R(r"^(hiking|foot|walking)$")
B_SPORT = R(r"shooting|clay_pigeon|target_shooting", re.I)
B_LEIS = R(r"^(shooting_ground|shooting_range)$")
B_MIL = R(r"^(range|danger_area)$")
H_HIST = R(r"^(castle|manor|stately_home)$")
H_PARKNAME = R(r"Country Park|Forest Park", re.I)
H_PLACE = R(r"^(town|village|hamlet|suburb)$")
PLANNER_ROADS = R(r"^(tertiary|tertiary_link|unclassified|road|residential|living_street|service|pedestrian)$")
NO_SERVICE = R(r"^(driveway|parking_aisle|drive-through)$")


def _m(rx, v):
    return v is not None and rx.search(v) is not None


def make_rules(region, roads=False):
    """{query: fn(kind, tags) -> bool}; kind is 'n', 'w' or 'r'. Mirrors quietwalks.QUERIES
    (plus, with roads=True, the planner's minor roads)."""
    rules = {
        "paths": lambda k, t: k == "w" and (_m(PATH_HW, t.get("highway"))
                                            or ("highway" in t and _m(PROW, t.get("designation")))),
        "features": lambda k, t: (
            t.get("amenity") == "parking" or _m(F_LEIS, t.get("leisure")) or _m(F_TOUR, t.get("tourism"))
            or _m(F_AMEN, t.get("amenity")) or _m(F_LAND, t.get("landuse")) or t.get("leisure") == "horse_riding"
            or t.get("building") == "stable" or (k == "n" and _m(F_BARR, t.get("barrier")))
            or (k == "w" and _m(F_MAJOR, t.get("highway")))),
        "bangs": lambda k, t: (_m(B_SPORT, t.get("sport")) or _m(B_LEIS, t.get("leisure"))
                               or _m(B_MIL, t.get("military")) or t.get("landuse") == "military"),
        "honeypots": lambda k, t: (t.get("leisure") == "nature_reserve" or _m(H_HIST, t.get("historic"))
                                   or (t.get("leisure") == "park" and _m(H_PARKNAME, t.get("name")))
                                   or (k == "n" and _m(H_PLACE, t.get("place")))),
    }
    if (region.get("extra_starts") or {}).get("trailheads"):
        rules["trailheads"] = lambda k, t: t.get("highway") == "trailhead"
    lc = {}
    for cfg in (region.get("layers") or {}).values():
        for key, vals in (cfg.get("osm_tags") or {}).items():
            lc.setdefault(key, set()).update(vals)
    if lc:
        rules["landcover"] = lambda k, t: any(t.get(key) in vals for key, vals in lc.items())
    if roads:
        rules["roads"] = lambda k, t: (k == "w" and _m(PLANNER_ROADS, t.get("highway"))
                                       and not (t.get("highway") == "service" and _m(NO_SERVICE, t.get("service")))
                                       and t.get("area") != "yes")
    return rules


ROUTE_QUERIES = {"cycleroutes": CYCLE_RT, "walkroutes": WALK_RT}
CENTER_QUERIES = {"trailheads"}           # `out tags center` instead of `out tags geom`


# ---------------------------------------------------------------- boxes
def seg_hits_box(a, b, box):
    """Does segment a-b ((lat, lon) pairs) touch box (s, w, n, e)? Liang-Barsky clip."""
    s, w, n, e = box
    (y0, x0), (y1, x1) = a, b
    dx, dy = x1 - x0, y1 - y0
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, x0 - w), (dx, e - x0), (-dy, y0 - s), (dy, n - y0)):
        if p == 0:
            if q < 0:
                return False
        else:
            r = q / p
            if p < 0:
                if r > t1:
                    return False
                t0 = max(t0, r)
            else:
                if r < t0:
                    return False
                t1 = min(t1, r)
    return True


def line_hits_box(pts, box):
    s, w, n, e = box
    for la, lo in pts:
        if s <= la <= n and w <= lo <= e:
            return True
    return any(seg_hits_box(a, b, box) for a, b in zip(pts, pts[1:]))


def bounds(pts):
    las = [p[0] for p in pts]
    los = [p[1] for p in pts]
    return min(las), min(los), max(las), max(los)


class Boxes:
    """The boxes elements are sorted into, with a coarse index for speed."""
    def __init__(self, boxes):
        self.boxes = boxes                      # [(key, (s, w, n, e))]
        self.cell = 0.25
        self.idx = {}
        for i, (_, (s, w, n, e)) in enumerate(boxes):
            for gy in range(int(math.floor(s / self.cell)), int(math.floor(n / self.cell)) + 1):
                for gx in range(int(math.floor(w / self.cell)), int(math.floor(e / self.cell)) + 1):
                    self.idx.setdefault((gy, gx), []).append(i)

    def candidates(self, bb):
        s, w, n, e = bb
        out = set()
        for gy in range(int(math.floor(s / self.cell)), int(math.floor(n / self.cell)) + 1):
            for gx in range(int(math.floor(w / self.cell)), int(math.floor(e / self.cell)) + 1):
                out.update(self.idx.get((gy, gx), ()))
        res = []
        for i in sorted(out):
            bs, bw, bn, be = self.boxes[i][1]
            if bb[0] <= bn and bb[2] >= bs and bb[1] <= be and bb[3] >= bw:
                res.append(i)
        return res

    def hits_line(self, pts):
        if not pts:
            return []
        return [i for i in self.candidates(bounds(pts)) if line_hits_box(pts, self.boxes[i][1])]

    def hits_point(self, la, lo):
        return [i for i in self.candidates((la, lo, la, lo))]


def circle_boxes(region):
    """The engine's 9 Overpass fetch boxes for a circle region (same rounding as bbox_tiles)."""
    lat0, lon0 = region["centre"]
    kx = 111320.0 * math.cos(math.radians(lat0))
    ky = 110540.0
    rad = region["radius_m"]
    dlat, dlon = (rad + 1500) / ky, (rad + 1500) / kx
    s, n, w, e = lat0 - dlat, lat0 + dlat, lon0 - dlon, lon0 + dlon
    out = []
    for i in range(3):
        for j in range(3):
            ts, tn = s + (n - s) * i / 3, s + (n - s) * (i + 1) / 3
            tw, te = w + (e - w) * j / 3, w + (e - w) * (j + 1) / 3
            out.append((i * 3 + j, (round(ts, 5), round(tw, 5), round(tn, 5), round(te, 5))))
    return out


def tile_bounds(z, x, y):
    n2 = 2 ** z
    w, e = x / n2 * 360 - 180, (x + 1) / n2 * 360 - 180
    nlat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n2))))
    slat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (y + 1) / n2))))
    return slat, w, nlat, e


def tile_of(z, la, lo):
    n2 = 2 ** z
    x = int((lo + 180) / 360 * n2)
    y = int((1 - math.asinh(math.tan(math.radians(la))) / math.pi) / 2 * n2)
    return x, y


def grow(box, m):
    s, w, n, e = box
    dlat = m / 110540.0
    dlon = m / (111320.0 * math.cos(math.radians((s + n) / 2)))
    return s - dlat, w - dlon, n + dlat, e + dlon


# ---------------------------------------------------------------- reading
def header(pbf):
    f = osmium.io.Reader(pbf, osmium.osm.osm_entity_bits.NOTHING)
    h = f.header()
    f.close()
    b = h.box()
    return {"timestamp": h.get("osmosis_replication_timestamp"),
            "seq": h.get("osmosis_replication_sequence_number"),
            "bbox": [b.bottom_left.lat, b.bottom_left.lon, b.top_right.lat, b.top_right.lon] if b.valid() else None}


def tagdict(o):
    return {t.k: t.v for t in o.tags}


def way_geom(w):
    out = []
    for nd in w.nodes:
        loc = nd.location
        out.append((loc.lat, loc.lon) if loc.valid() else None)
    return out


NOLOC = -2 ** 31


def pack(geo):
    """Compact store for relation-member ways: flat array of lat/lon in 1e-7 degrees."""
    a = array.array("i")
    for p in geo:
        a.extend((round(p[0] * 1e7), round(p[1] * 1e7)) if p else (NOLOC, NOLOC))
    return a


def unpack(a):
    return [None if a[i] == NOLOC else (a[i] / 1e7, a[i + 1] / 1e7) for i in range(0, len(a), 2)]


def gjson(pts):
    return [{"lat": p[0], "lon": p[1]} if p else None for p in pts]


def scan(pbf, rules, boxes, emit, storage):
    """Three passes: relations (to learn member ways), nodes+ways with locations, relations again."""
    t0 = time.time()
    rel_rules = {q: f for q, f in rules.items() if q not in CENTER_QUERIES or True}
    mp_members, route_members = set(), {q: set() for q in ROUTE_QUERIES}
    n_rel = 0
    for r in osmium.FileProcessor(pbf, osmium.osm.RELATION):
        t = tagdict(r)
        hit = [q for q, f in rel_rules.items() if f("r", t)]
        if hit:
            n_rel += 1
            mp_members.update(m.ref for m in r.members if m.type == "w")
        for q, rx in ROUTE_QUERIES.items():
            if _m(rx, t.get("route")):
                route_members[q].update(m.ref for m in r.members if m.type == "w")
    log(f"pass 1 relations: {n_rel} matched, member ways {len(mp_members)}, route ways "
        + ", ".join(f"{q} {len(v)}" for q, v in route_members.items()) + f" ({time.time() - t0:.0f}s)")

    member_geom = {}
    counts = {"n": 0, "w": 0, "member": 0}
    keyf = osmium.filter.KeyFilter("highway", "amenity", "leisure", "tourism", "landuse", "building", "barrier",
                                   "sport", "military", "historic", "place", "natural")

    def on_way(w, tagged):
        wid = w.id
        need_m = wid in mp_members
        rq = [q for q, s in route_members.items() if wid in s]
        if not (tagged or need_m or rq):
            return
        geo = way_geom(w)
        pts = [p for p in geo if p]
        if need_m:
            member_geom[wid] = pack(geo)
            counts["member"] += 1
        if rq:
            hits = boxes.hits_line(pts)
            for q in rq:
                for i in hits:
                    emit(i, q, ("way", wid), {"type": "way", "id": wid})
        if tagged:
            t = tagdict(w)
            qs = [q for q, f in rules.items() if f("w", t)]
            if qs:
                counts["w"] += 1
                hits = boxes.hits_line(pts)
                if hits:
                    full = {"type": "way", "id": wid, "geometry": gjson(geo), "tags": t}
                    for q in qs:
                        if q in CENTER_QUERIES:
                            s, w_, n, e = bounds(pts)
                            el = {"type": "way", "id": wid, "center": {"lat": (s + n) / 2, "lon": (w_ + e) / 2},
                                  "tags": t}
                        else:
                            el = full
                        for i in hits:
                            emit(i, q, ("way", wid), el)

    class Filtered(osmium.SimpleHandler):
        def way(self, w):           # untagged-for-us ways: relation members only
            on_way(w, False)

    fp = (osmium.FileProcessor(pbf, osmium.osm.NODE | osmium.osm.WAY)
          .with_locations(storage).with_filter(keyf).handler_for_filtered(Filtered()))
    for o in fp:
        if o.is_node():
            t = tagdict(o)
            qs = [q for q, f in rules.items() if f("n", t)]
            if not qs or not o.location.valid():
                continue
            counts["n"] += 1
            la, lo = o.location.lat, o.location.lon
            hits = boxes.hits_point(la, lo)
            for q in qs:
                for i in hits:
                    emit(i, q, ("node", o.id), {"type": "node", "id": o.id, "lat": la, "lon": lo, "tags": t})
        elif o.is_way():
            on_way(o, True)
    log(f"pass 2 nodes+ways: {counts['n']} nodes, {counts['w']} ways matched, "
        f"{counts['member']} member ways kept ({time.time() - t0:.0f}s)")

    n_out = 0
    for r in osmium.FileProcessor(pbf, osmium.osm.RELATION):
        t = tagdict(r)
        qs = [q for q, f in rel_rules.items() if f("r", t)]
        if not qs:
            continue
        members, allpts, wlines = [], [], []
        for m in r.members:
            if m.type == "w":
                geo = member_geom.get(m.ref)
                geo = unpack(geo) if geo is not None else None
                mm = {"type": "way", "ref": m.ref, "role": m.role}
                if geo is not None:
                    mm["geometry"] = gjson(geo)
                    pts = [p for p in geo if p]
                    wlines.append(pts)
                    allpts.extend(pts)
                members.append(mm)
            elif m.type == "n":
                members.append({"type": "node", "ref": m.ref, "role": m.role})
            else:
                members.append({"type": "relation", "ref": m.ref, "role": m.role})
        hits = set()
        for pts in wlines:
            hits.update(boxes.hits_line(pts))
        if not hits:
            continue
        n_out += 1
        for q in qs:
            if q in CENTER_QUERIES:
                s, w_, n, e = bounds(allpts)
                el = {"type": "relation", "id": r.id, "center": {"lat": (s + n) / 2, "lon": (w_ + e) / 2},
                      "members": [], "tags": t}
            else:
                el = {"type": "relation", "id": r.id, "members": members, "tags": t}
            for i in sorted(hits):
                emit(i, q, ("relation", r.id), el)
    log(f"pass 3 relations: {n_out} written ({time.time() - t0:.0f}s)")


# ---------------------------------------------------------------- writing
QUERY_NAMES = ["paths", "features", "cycleroutes", "walkroutes", "bangs", "honeypots", "trailheads", "landcover",
               "roads"]
TYPE_ORDER = {"node": 0, "way": 1, "relation": 2}


class Spool:
    """Per box, per query: elements spooled to JSONL on disk, then sorted into the cache files."""
    def __init__(self, root, names):
        self.root, self.names, self.fh, self.n = root, names, {}, 0
        self.dup_same = self.dup_diff = self.dup_merged = 0
        os.makedirs(root, exist_ok=True)

    def emit(self, i, q, key, el):
        f = self.fh.get(i)
        if f is None:
            f = self.fh[i] = open(os.path.join(self.root, f"spool_{i}.jsonl"), "a", encoding="utf-8")
        f.write(json.dumps([q, TYPE_ORDER[key[0]], key[1], el], separators=(",", ":"), ensure_ascii=False))
        f.write("\n")
        self.n += 1

    def close(self):
        for f in self.fh.values():
            f.close()

    def collect(self, i, queries):
        """{query: [elements sorted like Overpass: nodes, ways, relations, each by id]}."""
        out = {q: {} for q in queries}
        fn = os.path.join(self.root, f"spool_{i}.jsonl")
        if os.path.exists(fn):
            with open(fn, encoding="utf-8") as f:
                for line in f:
                    q, to, oid, el = json.loads(line)
                    if q not in out:
                        continue
                    old = out[q].get((to, oid))
                    if old is None:
                        out[q][(to, oid)] = el
                    elif old == el:
                        self.dup_same += 1
                    elif _mergeable(old, el):
                        self.dup_merged += 1
                        out[q][(to, oid)] = _merge_members(old, el)
                    else:
                        self.dup_diff += 1
                        if _nmem(el) > _nmem(old):
                            out[q][(to, oid)] = el
            os.remove(fn)
        return {q: [d[k] for k in sorted(d)] for q, d in out.items()}


def _nmem(el):
    return sum(1 for m in el.get("members", []) if m.get("geometry"))


def _mergeable(a, b):
    """Two copies of one relation from different region files: same tags, same member list."""
    if a.get("type") != "relation" or b.get("type") != "relation" or a.get("tags") != b.get("tags"):
        return False
    ma, mb = a.get("members", []), b.get("members", [])
    return len(ma) == len(mb) and all((x["type"], x["ref"], x["role"]) == (y["type"], y["ref"], y["role"]) for x, y in zip(ma, mb))


def _merge_members(a, b):
    """Member by member: take each member's geometry from whichever copy has it."""
    members = [x if x.get("geometry") else (y if y.get("geometry") else x) for x, y in zip(a["members"], b["members"])]
    return {**a, "members": members}


def scan_all(pbfs, rules, boxes, emit, storage):
    """scan() each PBF in turn into the same spool; one node index per file."""
    if len(pbfs) == 1:
        scan(pbfs[0], rules, boxes, emit, storage)
        return
    kind, _, path = storage.partition(",")
    for n, pbf in enumerate(pbfs):
        log(f"file {n + 1}/{len(pbfs)}: {pbf}")
        st = f"{kind},{path}.{n}" if path else storage
        scan(pbf, rules, boxes, emit, st)
        if path and os.path.exists(f"{path}.{n}"):
            log(f"  node index {os.path.getsize(f'{path}.{n}') / 1e6:.0f} MB, deleted")
            os.remove(f"{path}.{n}")


def headers(pbfs):
    """One header for several PBFs: they must share a timestamp; bbox is their union."""
    hs = [header(p) for p in pbfs]
    ts = {h["timestamp"] for h in hs}
    if len(ts) != 1:
        raise SystemExit("PBFs from different snapshots: " + ", ".join(f"{p} {h['timestamp']}" for p, h in zip(pbfs, hs)))
    if len(hs) == 1:
        return hs[0]
    bbs = [h["bbox"] for h in hs if h["bbox"]]
    bb = [min(b[0] for b in bbs), min(b[1] for b in bbs), max(b[2] for b in bbs), max(b[3] for b in bbs)] if bbs else None
    return {"timestamp": hs[0]["timestamp"], "seq": [h["seq"] for h in hs], "bbox": bb}


def write_cache(cache_dir, n, elements_by_q, queries):
    os.makedirs(cache_dir, exist_ok=True)
    for q in queries:
        with open(os.path.join(cache_dir, f"{q}_{n}.json"), "w", encoding="utf-8") as f:
            json.dump({"elements": elements_by_q.get(q, [])}, f, separators=(",", ":"), ensure_ascii=False)


def arg(name, default):
    if name in sys.argv:
        return sys.argv[sys.argv.index(name) + 1]
    return default


def main():
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    mode, pbf = sys.argv[1], sys.argv[2]
    if mode == "header":
        print(json.dumps(header(pbf)))
        return
    pbfs = pbf.split(",")
    with open(sys.argv[3], encoding="utf-8") as f:
        region = json.load(f)
    out = sys.argv[4]
    storage = arg("--storage", "flex_mem")
    rules = make_rules(region, roads="--roads" in sys.argv)
    queries = [q for q in QUERY_NAMES if q in rules or q in ROUTE_QUERIES]
    t0 = time.time()
    hdr = headers(pbfs)
    log(f"qw_pbf {mode}: {pbf} timestamp {hdr['timestamp']}, queries {queries}, storage {storage}")
    if mode == "circle":
        boxes = circle_boxes(region)
        spool = Spool(out, queries)
        scan_all(pbfs, rules, Boxes([(k, b) for k, b in boxes]), spool.emit, storage)
        spool.close()
        for i, (k, _) in enumerate(boxes):
            write_cache(out, k, spool.collect(i, queries), queries)
        src = os.path.abspath(pbf) if len(pbfs) == 1 else [os.path.abspath(p) for p in pbfs]
        with open(os.path.join(out, "pbf_source.json"), "w") as f:
            json.dump({"pbf": src, **hdr}, f)
        if len(pbfs) > 1:
            log(f"border duplicates: identical {spool.dup_same}, relations merged {spool.dup_merged}, different {spool.dup_diff}")
    elif mode == "tiles":
        z = int(arg("--zoom", "9"))
        margin = float(arg("--margin", "3000"))
        if "--tiles" in sys.argv:
            if "--bbox" in sys.argv:
                raise SystemExit("--tiles and --bbox exclude each other")
            gpath = arg("--tiles", "")
            use = arg("--use", "core")
            if use not in ("core", "margin"):
                raise SystemExit("--use core|margin")
            with open(gpath, encoding="utf-8") as f:
                grid = json.load(f)
            if grid.get("zoom") != z:
                raise SystemExit(f"{gpath} is a z{grid.get('zoom')} grid, not z{z}")
            keys = sorted({(t["x"], t["y"]) for t in grid["tiles"] if t["z"] == z
                           and (t["core_depts"] or (use == "margin" and t["margin_depts"]))})
            if not keys:
                raise SystemExit(f"no {use} tiles in {gpath}")
            log(f"{len(keys)} z{z} tiles from {gpath} (--use {use}), x {keys[0][0]}-{keys[-1][0]}, "
                f"y {min(k[1] for k in keys)}-{max(k[1] for k in keys)}, margin {margin:.0f} m")
        else:
            bb = hdr["bbox"]
            if "--bbox" in sys.argv:
                bb = [float(v) for v in arg("--bbox", "").split(",")]
            x0, y1 = tile_of(z, bb[0], bb[1])
            x1, y0 = tile_of(z, bb[2], bb[3])
            keys = [(x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)]
            log(f"{len(keys)} z{z} tiles x {x0}-{x1}, y {y0}-{y1}, margin {margin:.0f} m")
        boxes = [((x, y), grow(tile_bounds(z, x, y), margin)) for x, y in keys]
        spool_root = os.path.join(out, "_spool")
        spool = Spool(spool_root, queries)
        scan_all(pbfs, rules, Boxes(boxes), spool.emit, storage)
        spool.close()
        written, nopaths = 0, []
        for i, (x, y) in enumerate(keys):
            els = spool.collect(i, queries)
            if not els.get("paths"):
                nopaths.append(f"{z}_{x}_{y}")
                continue
            d = os.path.join(out, f"{z}_{x}_{y}")
            write_cache(os.path.join(d, "cache"), 0, els, queries)
            for k in range(1, 9):                      # the engine reads 9 fetch tiles; keep 1-8 empty
                write_cache(os.path.join(d, "cache"), k, {}, queries)
            s, w, n, e = tile_bounds(z, x, y)
            with open(os.path.join(d, "tile.json"), "w") as f:
                json.dump({"z": z, "x": x, "y": y, "core": [s, w, n, e], "centre": [(s + n) / 2, (w + e) / 2],
                           "margin_m": margin, "pbf_timestamp": hdr["timestamp"],
                           "counts": {q: len(v) for q, v in els.items()}}, f)
            written += 1
        os.rmdir(spool_root) if not os.listdir(spool_root) else None
        log(f"wrote {written} tile caches (tiles with paths)")
        if "--tiles" in sys.argv and nopaths:
            log(f"grid tiles without paths, not written: {len(nopaths)}: {' '.join(nopaths)}")
        if len(pbfs) > 1:
            log(f"border duplicates: identical {spool.dup_same}, relations merged {spool.dup_merged}, different {spool.dup_diff}")
    else:
        raise SystemExit(__doc__)
    log(f"done in {time.time() - t0:.0f}s, {spool.n} element copies spooled")


if __name__ == "__main__":
    main()
