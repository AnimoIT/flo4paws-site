#!/usr/bin/env python3
"""qw_layers.py - French layer caches from yearly bulk GeoPackages instead of per-box WFS (S390).

The engine (quietwalks.py) reads its French layers from cache/rpg_<i>.json and
cache/wfs_<layer>_<i>.json, which it normally fills from the Geoplateforme WFS, box by
box. This writes the same files from IGN's bulk downloads, so the engine runs
unchanged with --offline (the same idea as qw_pbf.py for OSM).

  qw_layers.py circle REGION_JSON CACHE_DIR --gpkg DIR [--layers rpg,vine,grass,wood,dept]
        the region's 30 km circle, in the engine's 9 fetch boxes (the parity test
        against a WFS build)
  qw_layers.py tiles  REGION_JSON TILES_DIR --gpkg DIR [--layers ...]
        every TILES_DIR/<z_x_y>/tile.json written by qw_pbf.py tiles: all features in
        box 0 (the engine's whole fetch area round the tile centre), boxes 1-8 empty
  qw_layers.py wfs-store REGION_JSON STORE_DIR [--layers forest]
        one national pull of each region WFS layer that has no bulk download (ONF public
        forests, S391 ruling Q-F2), paged exactly as the engine's fetch_wfs (5000 a page,
        same SORTBY, EPSG:4326, no BBOX), into STORE_DIR/<layer>.jsonl, one feature a line
        in the engine's cache form. Put STORE_DIR under --gpkg and circle/tiles cut it

Bulk sources (found by file name anywhere under --gpkg):
  RPG_Parcelles.gpkg (RPG 4.0, one per region; several allowed)  -> crops (rpg_*),
      RPG.LATEST:parcelles_graphiques layers (code_group filter), prairies permanentes (pp = 1)
  *masque*foret*.gpkg (any case)                                -> IGNF_MASQUE-FORET layers
  *cog-carto*.gpkg, not PE/PLUS (Admin Express COG CARTO, table departement) -> ADMINEXPRESS ... departement
  <layer>.jsonl written by wfs-store (layer name with ':' as '__')  -> that WFS layer
A layer with neither (no store yet) is left alone: its WFS cache is used as before. GeoPackage geometry is read in pure Python; Lambert-93 is converted
with IGN's own formulas (GRS80; RGF93 is WGS84 to well under a metre).

Standard library only.
"""
import fnmatch
import glob
import json
import math
import os
import re
import sqlite3
import struct
import sys
import time
import urllib.parse
import urllib.request

# ---------------------------------------------------------------- Lambert-93 (IGN NTG_71, ALG0001-0004)
E = 0.0818191910428158          # GRS80 first eccentricity
N93 = 0.7256077650532670
C93 = 11754255.4261
XS, YS = 700000.0, 12655612.0499
LON0 = math.radians(3.0)


def l93_to_ll(x, y):
    dx, dy = x - XS, YS - y
    r = math.hypot(dx, dy)
    lon = LON0 + math.atan2(dx, dy) / N93
    lat_iso = -math.log(r / C93) / N93
    phi = 2 * math.atan(math.exp(lat_iso)) - math.pi / 2
    for _ in range(20):
        es = E * math.sin(phi)
        nxt = 2 * math.atan(((1 + es) / (1 - es)) ** (E / 2) * math.exp(lat_iso)) - math.pi / 2
        if abs(nxt - phi) < 1e-12:
            phi = nxt
            break
        phi = nxt
    return math.degrees(phi), math.degrees(lon)


def ll_to_l93(lat, lon):
    phi = math.radians(lat)
    es = E * math.sin(phi)
    lat_iso = math.log(math.tan(math.pi / 4 + phi / 2) * ((1 - es) / (1 + es)) ** (E / 2))
    r = C93 * math.exp(-N93 * lat_iso)
    g = N93 * (math.radians(lon) - LON0)
    return XS + r * math.sin(g), YS - r * math.cos(g)


# ---------------------------------------------------------------- GeoPackage geometry
def gpkg_polys(blob):
    """GeoPackage geometry blob -> list of polygons, each a list of rings of (x, y). Polygon/MultiPolygon only."""
    if not blob or blob[:2] != b"GP":
        return []
    flags = blob[3]
    env = {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}[(flags >> 1) & 7]
    w = memoryview(blob)[8 + env:]
    polys, _ = _wkb(w, 0)
    return polys


def _wkb(w, o):
    bo = "<" if w[o] == 1 else ">"
    t = struct.unpack_from(bo + "I", w, o + 1)[0]
    o += 5
    base, dims = t % 1000, 2 + (1 if (t // 1000) in (1, 2) else 0) + (1 if (t // 1000) == 3 else 0)
    if t & 0x80000000 or t & 0x40000000:          # EWKB-style Z/M flags
        base = t & 0xFFFF
        dims = 2 + bool(t & 0x80000000) + bool(t & 0x40000000)
    if base == 3:
        rings, o = _poly(w, o, bo, dims)
        return [rings], o
    if base == 6:
        n = struct.unpack_from(bo + "I", w, o)[0]
        o += 4
        out = []
        for _ in range(n):
            ps, o = _wkb(w, o)
            out.extend(ps)
        return out, o
    raise ValueError(f"unsupported WKB type {t}")


def _poly(w, o, bo, dims):
    nr = struct.unpack_from(bo + "I", w, o)[0]
    o += 4
    rings = []
    step = 8 * dims
    for _ in range(nr):
        n = struct.unpack_from(bo + "I", w, o)[0]
        o += 4
        flat = struct.unpack_from(bo + "d" * (dims * n), w, o)
        o += step * n
        rings.append([(flat[i], flat[i + 1]) for i in range(0, dims * n, dims)])
    return rings, o


# ---------------------------------------------------------------- boxes (the engine's own)
def fetch_boxes(lat0, lon0, radius_m, n=3):
    """quietwalks.bbox_tiles() for a centre: n x n boxes (s, w, n, e), same rounding."""
    kx = 111320.0 * math.cos(math.radians(lat0))
    ky = 110540.0
    dlat, dlon = (radius_m + 1500) / ky, (radius_m + 1500) / kx
    s, nn, w, e = lat0 - dlat, lat0 + dlat, lon0 - dlon, lon0 + dlon
    out = []
    for i in range(n):
        for j in range(n):
            ts, tn = s + (nn - s) * i / n, s + (nn - s) * (i + 1) / n
            tw, te = w + (e - w) * j / n, w + (e - w) * (j + 1) / n
            out.append((round(ts, 5), round(tw, 5), round(tn, 5), round(te, 5)))
    return out


def merged(boxes):
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def l93_env(box, pad=100.0):
    """Lambert-93 envelope of a lat/lon box (edges sampled: meridians converge in Lambert)."""
    s, w, n, e = box
    xs, ys = [], []
    for k in range(21):
        f = k / 20
        for la, lo in ((s, w + (e - w) * f), (n, w + (e - w) * f), (s + (n - s) * f, w), (s + (n - s) * f, e)):
            x, y = ll_to_l93(la, lo)
            xs.append(x)
            ys.append(y)
    return min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad


def _seg_hits(a, b, box):
    s, w, n, e = box
    (y0, x0), (y1, x1) = a, b
    t0, t1, dx, dy = 0.0, 1.0, x1 - x0, y1 - y0
    for p, q in ((-dx, x0 - w), (dx, e - x0), (-dy, y0 - s), (dy, n - y0)):
        if p == 0:
            if q < 0:
                return False
        else:
            t = q / p
            if p < 0:
                t0 = max(t0, t)
            else:
                t1 = min(t1, t)
            if t0 > t1:
                return False
    return True


def _inside(pt, ring):
    y, x = pt
    c = False
    for i in range(len(ring)):
        (ya, xa), (yb, xb) = ring[i - 1], ring[i]
        if (ya > y) != (yb > y) and x < (xb - xa) * (y - ya) / (yb - ya) + xa:
            c = not c
    return c


def poly_hits_box(polys, box):
    """Does a (multi)polygon in (lat, lon) intersect box (s, w, n, e)? (the WFS BBOX test)"""
    s, w, n, e = box
    for poly in polys:
        for ring in poly:
            for la, lo in ring:
                if s <= la <= n and w <= lo <= e:
                    return True
            for i in range(1, len(ring)):
                if _seg_hits(ring[i - 1], ring[i], box):
                    return True
        if poly and _inside(((s + n) / 2, (w + e) / 2), poly[0]):
            return True
    return False


# ---------------------------------------------------------------- sources
RENAME = {"num_parcel": "id_parcel"}           # RPG 4.0 renamed the parcel id


def source_for(layer):
    """Bulk source for a WFS layer name, or None (keep WFS)."""
    if layer.startswith("RPG.LATEST:parcelles_graphiques"):
        return {"files": "RPG_Parcelles.gpkg", "table": "RPG_Parcelles", "where": ""}
    if layer.startswith("IGNF_RPG_PRAIRIES-PERMANENTES"):
        return {"files": "RPG_Parcelles.gpkg", "table": "RPG_Parcelles", "where": "pp = 1"}
    if layer.startswith("IGNF_MASQUE-FORET"):
        return {"files": "*masque*foret*.gpkg", "table": None, "where": "", "single": True}
    if layer.startswith("ADMINEXPRESS") and layer.endswith(":departement"):
        # COG CARTO itself (what the WFS layer serves), never the small-scale PE or CARTO PLUS files
        return {"files": "*cog-carto*.gpkg", "exclude": ["*cog-carto-pe*", "*cartoplus*", "*carto-plus*"],
                "table": "departement", "where": "", "single": True}
    return None


def cql_to_sql(cql):
    """The region's simple CQL (col='v' [AND ...]) -> (sql, params)."""
    if not cql:
        return "", []
    parts, params = [], []
    for col, val in re.findall(r"(\w+)\s*=\s*'([^']*)'", cql):
        parts.append(f'"{col}" = ?')
        params.append(int(val) if val.isdigit() else val)
    if not parts:
        raise SystemExit(f"cannot translate CQL {cql!r}")
    return " AND ".join(parts), params


class Gpkg:
    def __init__(self, path, table):
        self.path = path
        self.db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        if table is None:
            rows = self.db.execute("select table_name from gpkg_contents where data_type = 'features'").fetchall()
            if len(rows) != 1:
                raise SystemExit(f"{path}: {len(rows)} feature tables; name one")
            table = rows[0][0]
        self.table = table
        self.geom, srs = self.db.execute(
            "select column_name, srs_id from gpkg_geometry_columns where table_name = ?", (table,)).fetchone()
        if srs != 2154:
            raise SystemExit(f"{path}: srs {srs}, expected 2154 (Lambert-93)")
        self.cols = [r[1] for r in self.db.execute(f'pragma table_info("{table}")')]
        self.pk = next((r[1] for r in self.db.execute(f'pragma table_info("{table}")') if r[5]), "fid")
        self.rtree = f"rtree_{table}_{self.geom}"
        self._lc = {c.lower(): c for c in self.cols}
        if not self.db.execute("select 1 from sqlite_master where name = ?", (self.rtree,)).fetchone():
            raise SystemExit(f"{path}: no spatial index {self.rtree}")

    def col(self, name):
        """The table's own spelling of a column (IGN uses ID, the WFS id), or None."""
        return self._lc.get(name.lower())

    def query(self, env, where, params, cols):
        x0, y0, x1, y1 = env
        sel = ", ".join(f't."{c}"' for c in cols)
        sql = (f'select t."{self.geom}"{", " + sel if sel else ""} from "{self.table}" t '
               f'join "{self.rtree}" r on r.id = t."{self.pk}" '
               f"where r.maxx >= ? and r.minx <= ? and r.maxy >= ? and r.miny <= ?")
        if where:
            sql += " and " + where
        yield from self.db.execute(sql, [x0, x1, y0, y1] + list(params))


def open_sources(gdir, src):
    """GeoPackages under gdir whose file name matches src["files"], ignoring case (IGN mixes cases)."""
    files = sorted(f for f in glob.glob(os.path.join(gdir, "**", "*.gpkg"), recursive=True)
                   if fnmatch.fnmatch(os.path.basename(f).lower(), src["files"].lower())
                   and not any(fnmatch.fnmatch(os.path.basename(f).lower(), x) for x in src.get("exclude", [])))
    if src.get("single") and len(files) > 1:
        raise SystemExit(f"{src['files']}: {len(files)} files match, expected one: {files}")
    if not files:
        return []
    return [Gpkg(f, src["table"]) for f in files]


def features(gpkgs, box, where, params, idcol, props):
    """(fid, props, polys in (lat, lon)) for every feature intersecting box, once per fid."""
    env = l93_env(box)
    seen = set()
    for g in gpkgs:
        idc = g.col(RENAME.get(idcol, idcol)) or g.pk
        keep = [p for p in props if g.col(p)]
        for row in g.query(env, where, params, [idc] + [g.col(p) for p in keep]):
            fid = str(row[1])
            if fid in seen:
                continue
            polys = [[[l93_to_ll(x, y) for x, y in ring] for ring in poly] for poly in gpkg_polys(row[0])]
            if not poly_hits_box(polys, box):
                continue
            seen.add(fid)
            yield fid, {p: (row[2 + keep.index(p)] if p in keep else None) for p in props}, polys


# ---------------------------------------------------------------- national WFS store (S391, Q-F2)
WFS_URL = "https://data.geopf.fr/wfs/ows"        # quietwalks.RPG_WFS
WFS_PAGE = 5000                                  # quietwalks.WFS_PAGE
WFS_GAP = 5.0                                    # seconds between requests (S390-F2)


def store_name(layer):
    return layer.replace(":", "__") + ".jsonl"


def _geo_polys(g):
    """quietwalks._geo_polys, verbatim: GeoJSON (Multi)Polygon -> polygons of rings of (lat, lon)."""
    if not g:
        return []
    cs = g.get("coordinates") or []
    polys = [cs] if g.get("type") == "Polygon" else cs if g.get("type") == "MultiPolygon" else []
    return [[[(round(la, 5), round(lo, 5)) for lo, la, *_ in ring] for ring in poly] for poly in polys]


def _get(url, as_json=True):
    req = urllib.request.Request(url, headers={"User-Agent": "quietwalks/1.0 (personal)",
                                               "Accept": "application/geo+json, application/json"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                b = r.read().decode("utf-8")
            return json.loads(b) if as_json else b
        except Exception as e:  # noqa: BLE001
            log(f"  {e}; retry {attempt + 1}")
            time.sleep(10 * (attempt + 1))
    raise SystemExit(f"failed 4 times: {url}")


def wfs_store(region, sdir, want):
    os.makedirs(sdir, exist_ok=True)
    for name, cfg in (region.get("layers") or {}).items():
        if name not in want:
            continue
        for src in cfg.get("wfs") or []:
            if source_for(src["layer"]) is not None:
                continue
            idf, keep = src.get("id", src["sortby"]), src.get("props", [])
            base = {"SERVICE": "WFS", "VERSION": "2.0.0", "REQUEST": "GetFeature", "TYPENAMES": src["layer"]}
            if src.get("cql"):
                base["CQL_FILTER"] = src["cql"]
            hits = _get(WFS_URL + "?" + urllib.parse.urlencode({**base, "RESULTTYPE": "hits"}), as_json=False)
            m = re.search(r'numberMatched="(\d+)"', hits)
            ts = re.search(r'timeStamp="([^"]+)"', hits)
            if not m:
                raise SystemExit(f"{src['layer']}: no numberMatched in {hits[:300]!r}")
            matched = int(m.group(1))
            log(f"{name}: {src['layer']} numberMatched {matched} ({ts and ts.group(1)})")
            path = os.path.join(sdir, store_name(src["layer"]))
            seen, got, start, pages, nv = set(), 0, 0, 0, 0
            t0 = time.time()
            with open(path + ".part", "w") as f:
                while True:
                    time.sleep(WFS_GAP)
                    q = {**base, "OUTPUTFORMAT": "application/json", "SRSNAME": "EPSG:4326",
                         "COUNT": str(WFS_PAGE), "STARTINDEX": str(start), "SORTBY": src["sortby"]}
                    js = _get(WFS_URL + "?" + urllib.parse.urlencode(q))
                    feats = js.get("features", [])
                    pages += 1
                    for ft in feats:
                        pr = ft.get("properties") or {}
                        fid = str(pr.get(idf))
                        got += 1
                        if fid in seen:
                            continue
                        seen.add(fid)
                        polys = _geo_polys(ft.get("geometry"))
                        pts = [p for poly in polys for ring in poly for p in ring]
                        nv += len(pts)
                        bb = [min(p[0] for p in pts), min(p[1] for p in pts),
                              max(p[0] for p in pts), max(p[1] for p in pts)] if pts else None
                        f.write(json.dumps([fid, {k: pr.get(k) for k in keep}, polys, bb],
                                           separators=(",", ":"), ensure_ascii=False) + "\n")
                    log(f"  page {pages}: start {start}, {len(feats)} features ({time.time() - t0:.0f}s)")
                    start += len(feats)
                    if len(feats) < WFS_PAGE:
                        break
            if got != matched:
                raise SystemExit(f"{name}: received {got}, numberMatched {matched} - store not written")
            os.replace(path + ".part", path)
            meta = {"layer": src["layer"], "url": WFS_URL, "sortby": src["sortby"], "id": idf, "props": keep,
                    "numberMatched": matched, "received": got, "unique_ids": len(seen), "vertices": nv,
                    "pages": pages, "wfs_timeStamp": ts and ts.group(1),
                    "pulled": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "bytes": os.path.getsize(path)}
            with open(path[:-len(".jsonl")] + ".meta.json", "w") as f:
                json.dump(meta, f, indent=1)
            log(f"{name}: {len(seen)} unique of {got} received, {nv} vertices, {meta['bytes']} bytes -> {path}")


class Store:
    """A wfs-store .jsonl: an in-memory (bbox, offset) index; features read back line by line."""
    def __init__(self, path):
        self.path = path
        self.idx = []
        with open(path, "rb") as f:
            off = 0
            for line in f:
                bb = json.loads(line)[3]
                if bb:
                    self.idx.append((bb, off))
                off += len(line)

    def features(self, box):
        s, w, n, e = box
        with open(self.path, "rb") as f:
            for bb, off in self.idx:
                if bb[0] > n or bb[2] < s or bb[1] > e or bb[3] < w:
                    continue
                f.seek(off)
                fid, props, polys, _ = json.loads(f.readline())
                polys = [[[tuple(p) for p in ring] for ring in poly] for poly in polys]
                if poly_hits_box(polys, box):
                    yield fid, props, polys


def write_store(path, store, box):
    n = 0
    with open(path, "w") as f:
        f.write("{")
        for fid, props, polys in store.features(box):
            rp = [[[list(p) for p in ring] for ring in poly] for poly in polys]
            f.write(("," if n else "") + json.dumps(fid) + ":"
                    + json.dumps({"props": props, "polys": rp}, separators=(",", ":"), ensure_ascii=False))
            n += 1
        f.write("}")
    return n


# ---------------------------------------------------------------- writers (the engine's cache shapes)
def write_rpg(path, gpkgs, box, crops):
    groups = {int(g): "high" for g in crops["high_groups"]}
    groups.update({int(g): "mid" for g in crops["mid_groups"]})
    where = "code_group in (" + ",".join("?" * len(groups)) + ")"
    got, n = {"high": set(), "mid": set()}, 0
    env = l93_env(box)
    seen = set()
    for g in gpkgs:
        for geom, cg, pid in g.query(env, where, sorted(groups), ["code_group", "id_parcel"]):
            if pid in seen:
                continue
            polys = [[[l93_to_ll(x, y) for x, y in ring] for ring in poly] for poly in gpkg_polys(geom)]
            if not poly_hits_box(polys, box):
                continue
            seen.add(pid)
            n += 1
            for poly in polys:                       # quietwalks.rpg_points: outer rings, ~10 m
                for la, lo in (poly[0] if poly else []):
                    got[groups[int(cg)]].add((round(la, 4), round(lo, 4)))
    out = {k: sorted([list(p) for p in v]) for k, v in got.items()}
    with open(path, "w") as f:
        json.dump(out, f)
    return n, len(out["high"]), len(out["mid"])


def write_wfs(path, gpkgs, box, src, where, params):
    """{fid: {"props": {...}, "polys": [[ring, ...], ...]}}, rings of (lat, lon) at 1e-5, streamed."""
    idcol = src.get("id", src["sortby"])
    n = 0
    with open(path, "w") as f:
        f.write("{")
        for fid, props, polys in features(gpkgs, box, where, params, idcol, src.get("props", [])):
            rp = [[[[round(la, 5), round(lo, 5)] for la, lo in ring] for ring in poly] for poly in polys]
            f.write(("," if n else "") + json.dumps(fid) + ":"
                    + json.dumps({"props": props, "polys": rp}, separators=(",", ":"), ensure_ascii=False))
            n += 1
        f.write("}")
    return n


def empty(path, kind):
    with open(path, "w") as f:
        json.dump({"high": [], "mid": []} if kind == "rpg" else {}, f)


# ---------------------------------------------------------------- jobs
def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def plan(region, want, gdir=""):
    """[(cache_name, kind, src_cfg, bulk_src, tiles_flag)] for the region's layers we can serve."""
    jobs = []
    crops = region.get("crops") or {}
    if crops.get("source") == "rpg" and "rpg" in want:
        jobs.append(("rpg", "rpg", crops, {"files": "RPG_Parcelles.gpkg", "table": "RPG_Parcelles"}, True))
    for name, cfg in (region.get("layers") or {}).items():
        if name not in want:
            continue
        for k, src in enumerate(cfg.get("wfs") or []):
            bulk = source_for(src["layer"])
            cname = f"wfs_{name}{k}" if k else f"wfs_{name}"
            if bulk is None:
                st = sorted(glob.glob(os.path.join(gdir, "**", store_name(src["layer"])), recursive=True))
                if len(st) > 1:
                    raise SystemExit(f"{store_name(src['layer'])}: {len(st)} stores under {gdir}: {st}")
                if st:
                    jobs.append((cname, "store", src, {"files": st[0]}, src.get("tiles", True)))
                    continue
                log(f"{cname}: {src['layer']} has no bulk source or store here - left to WFS")
                continue
            jobs.append((cname, "wfs", src, bulk, src.get("tiles", True)))
    return jobs


def run(region, gdir, want, targets):
    """targets: [(cache_dir, boxes, all_in_box0)]."""
    for cname, kind, src, bulk, tiled in plan(region, want, gdir):
        gp = [Store(bulk["files"])] if kind == "store" else open_sources(gdir, bulk)
        if not gp:
            log(f"{cname}: no {bulk['files']} under {gdir} - skipped")
            continue
        where, params = ("", []) if kind in ("rpg", "store") else cql_to_sql(src.get("cql", ""))
        if bulk.get("where"):
            where = f"({where}) and {bulk['where']}" if where else bulk["where"]
        t0 = time.time()
        tot = 0
        for cache, boxes, all0 in targets:
            os.makedirs(cache, exist_ok=True)
            use = [merged(boxes)] if (all0 or not tiled) else boxes
            for i, box in enumerate(use):
                fn = os.path.join(cache, f"{cname}_{i}.json")
                if kind == "rpg":
                    n, h, m = write_rpg(fn, gp, box, src)
                    tot += n
                    log(f"  {os.path.basename(os.path.dirname(cache)) or cache} {cname}_{i}: {n} parcels, high {h} mid {m}")
                elif kind == "store":
                    n = write_store(fn, gp[0], box)
                    tot += n
                    log(f"  {os.path.basename(os.path.dirname(cache)) or cache} {cname}_{i}: {n} features (store)")
                else:
                    n = write_wfs(fn, gp, box, src, where, params)
                    tot += n
                    log(f"  {os.path.basename(os.path.dirname(cache)) or cache} {cname}_{i}: {n} features")
            if all0 and tiled:
                for i in range(1, len(boxes)):
                    empty(os.path.join(cache, f"{cname}_{i}.json"), kind)
        log(f"{cname}: {tot} features from {len(gp)} file(s) in {time.time() - t0:.0f}s")


def arg(name, default):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def main():
    if len(sys.argv) < 4 or ("--gpkg" not in sys.argv and sys.argv[1] != "wfs-store"):
        raise SystemExit(__doc__)
    mode = sys.argv[1]
    with open(sys.argv[2], encoding="utf-8") as f:
        region = json.load(f)
    out = sys.argv[3]
    if mode == "wfs-store":
        t0 = time.time()
        wfs_store(region, out, set(arg("--layers", "forest").split(",")))
        log(f"qw_layers wfs-store done in {time.time() - t0:.0f}s")
        return
    gdir = arg("--gpkg", "")
    want = set(arg("--layers", "rpg,vine,grass,wood,dept,forest").split(","))
    t0 = time.time()
    if mode == "circle":
        lat0, lon0 = region["centre"]
        targets = [(out, fetch_boxes(lat0, lon0, region["radius_m"]), False)]
    elif mode == "tiles":
        targets = []
        for tj in sorted(glob.glob(os.path.join(out, "*", "tile.json"))):
            with open(tj) as f:
                t = json.load(f)
            targets.append((os.path.join(os.path.dirname(tj), "cache"),
                            fetch_boxes(t["centre"][0], t["centre"][1], region["radius_m"]), True))
        log(f"{len(targets)} tiles under {out}")
    else:
        raise SystemExit(__doc__)
    run(region, gdir, want, targets)
    log(f"qw_layers {mode} done in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
