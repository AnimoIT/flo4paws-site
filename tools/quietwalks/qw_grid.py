#!/usr/bin/env python3
"""qw_grid.py - slippy-map tile grids: France from Admin Express COG CARTO departements (S391),
England from an Osmosis .poly (S403).

  qw_grid.py grid  QW_LAYERS_DIR COG_GPKG OUT_DIR [--zoom 9] [--margin 3000] [--check TILE_JSON]
        every z tile whose core box, or core + margin, touches a departement polygon
        (mainland + Corsica: COG CARTO FXX). Writes OUT_DIR/grid.json, grid.txt (map),
        grid.geojson. OUT_DIR must not exist.
  qw_grid.py grid-poly POLY OUT_DIR [--zoom 9] [--margin 3000] [--name england]
        the same grid from an Osmosis .poly file (S403: England from Geofabrik's england.poly,
        the outline the England extract is cut to). core_depts / margin_depts hold [--name].
  qw_grid.py prune GRID_JSON TILES_DIR OUT_DIR
        S403: a copy of GRID_JSON in which every core tile without TILES_DIR/<z_x_y>/tile.json
        (qw_pbf.py tiles writes none for a tile with no paths: sea inside the .poly's coastal
        buffer) becomes margin-only. Run once after the first qw_pbf.py tiles; the national gate
        then expects exactly the tiles that hold paths. OUT_DIR must not exist.
  qw_grid.py tiles GRID_JSON TILES_DIR --use core|margin
        TILES_DIR/<z_x_y>/tile.json for each tile, in qw_pbf.py's shape (z, x, y, core,
        centre, margin_m) without OSM counts. TILES_DIR must not exist.

Tile maths are copied from qw_pbf.py v2 (be67d875...); polygon reading, Lambert-93 and the
box test come from qw_layers.py (imported from QW_LAYERS_DIR). Standard library only.
"""
import json
import math
import os
import sys
import time


# ---------------------------------------------------------------- copied verbatim from qw_pbf.py v2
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
# ----------------------------------------------------------------


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def arg(name, default):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def bbox_of(poly):
    las = [p[0] for p in poly[0]]
    los = [p[1] for p in poly[0]]
    return min(las), min(los), max(las), max(los)


def overlaps(a, b):
    return a[0] <= b[2] and a[2] >= b[0] and a[1] <= b[3] and a[3] >= b[1]


def grid(qdir, gpkg, out):
    sys.path.insert(0, qdir)
    import qw_layers as ql
    z = int(arg("--zoom", "9"))
    margin = float(arg("--margin", "3000"))
    if os.path.exists(out):
        raise SystemExit(f"{out} exists")
    t0 = time.time()
    g = ql.Gpkg(gpkg, "departement")
    code, nom = g.col("code_insee"), g.col("nom_officiel")
    depts = []                                   # (code, name, [(bbox, poly)])
    nv = 0
    for geom, c, n in g.db.execute(f'select "{g.geom}", "{code}", "{nom}" from "{g.table}" order by "{code}"'):
        polys = [[[ql.l93_to_ll(x, y) for x, y in ring] for ring in poly] for poly in ql.gpkg_polys(geom)]
        nv += sum(len(r) for p in polys for r in p)
        depts.append((c, n, [(bbox_of(p), p) for p in polys]))
    log(f"{len(depts)} departements, {sum(len(d[2]) for d in depts)} polygons, {nv} vertices "
        f"({time.time() - t0:.0f}s)")
    fb = (min(b[0] for d in depts for b, _ in d[2]), min(b[1] for d in depts for b, _ in d[2]),
          max(b[2] for d in depts for b, _ in d[2]), max(b[3] for d in depts for b, _ in d[2]))
    log(f"France bbox (lat/lon): {[round(v, 5) for v in fb]}")
    # tile range from the bbox grown by the margin (so margin-only tiles are seen too)
    gb = grow(fb, margin + 1000)
    x0, y1 = tile_of(z, gb[0], gb[1])
    x1, y0 = tile_of(z, gb[2], gb[3])
    tiles = []
    for x in range(x0, x1 + 1):
        for y in range(y0, y1 + 1):
            core = tile_bounds(z, x, y)
            marg = grow(core, margin)
            hc, hm = [], []
            for c, n, polys in depts:
                cand = [p for b, p in polys if overlaps(b, marg)]
                if not cand:
                    continue
                if ql.poly_hits_box([p for p in cand if overlaps(bbox_of(p), core)], core):
                    hc.append(c)
                    hm.append(c)
                elif ql.poly_hits_box(cand, marg):
                    hm.append(c)
            if hm:
                tiles.append({"z": z, "x": x, "y": y, "core_depts": hc, "margin_depts": hm})
    nc = sum(1 for t in tiles if t["core_depts"])
    log(f"scanned {(x1 - x0 + 1) * (y1 - y0 + 1)} tiles (x {x0}-{x1}, y {y0}-{y1}): "
        f"core touches France {nc}, core + {margin:.0f} m only {len(tiles) - nc}, total {len(tiles)}")
    chk = arg("--check", "")
    if chk:
        with open(chk) as f:
            tj = json.load(f)
        same = list(tile_bounds(tj["z"], tj["x"], tj["y"])) == tj["core"]
        log(f"check {chk}: core {'identical' if same else 'DIFFERENT'} to qw_pbf's")
    os.makedirs(out)
    with open(os.path.join(out, "grid.json"), "w") as f:
        json.dump({"zoom": z, "margin_m": margin, "source": os.path.basename(gpkg),
                   "france_bbox": fb, "vertices": nv, "core_count": nc, "total": len(tiles),
                   "tiles": tiles}, f, indent=0)
    feats = []
    for t in tiles:
        s, w, n, e = tile_bounds(z, t["x"], t["y"])
        feats.append({"type": "Feature", "properties": {"tile": f"{z}_{t['x']}_{t['y']}",
                      "core": bool(t["core_depts"]), "depts": t["margin_depts"]},
                      "geometry": {"type": "Polygon", "coordinates": [[[w, s], [e, s], [e, n], [w, n], [w, s]]]}})
    with open(os.path.join(out, "grid.geojson"), "w") as f:
        json.dump({"type": "FeatureCollection", "features": feats}, f)
    keyed = {(t["x"], t["y"]): t for t in tiles}
    lines = [f"z{z} tiles: C = core touches France ({nc}), m = margin only ({len(tiles) - nc}); "
             f"columns x {x0}-{x1}, rows y {y0}-{y1} (north at top)"]
    for y in range(y0, y1 + 1):
        row = "".join("C" if keyed.get((x, y), {}).get("core_depts") else "m" if (x, y) in keyed else "."
                      for x in range(x0, x1 + 1))
        lines.append(f"{y:4d} {row}")
    with open(os.path.join(out, "grid.txt"), "w") as f:
        f.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    log(f"done in {time.time() - t0:.0f}s")


def tiles(grid_json, tdir):
    use = arg("--use", "")
    if use not in ("core", "margin"):
        raise SystemExit("--use core|margin")
    if os.path.exists(tdir):
        raise SystemExit(f"{tdir} exists")
    with open(grid_json) as f:
        gj = json.load(f)
    n = 0
    for t in gj["tiles"]:
        if use == "core" and not t["core_depts"]:
            continue
        z, x, y = t["z"], t["x"], t["y"]
        s, w, nn, e = tile_bounds(z, x, y)
        d = os.path.join(tdir, f"{z}_{x}_{y}")
        os.makedirs(d)
        with open(os.path.join(d, "tile.json"), "w") as f:
            json.dump({"z": z, "x": x, "y": y, "core": [s, w, nn, e], "centre": [(s + nn) / 2, (w + e) / 2],
                       "margin_m": gj["margin_m"], "grid": gj["source"], "depts": t["margin_depts"]}, f)
        n += 1
    log(f"wrote {n} tile.json files under {tdir} (--use {use})")


def read_poly(path):
    """Osmosis .poly: a name line, then sections (an id line, 'lon lat' lines, END); a section
    whose id starts with '!' is a hole in the polygon before it. Returns [[outer, hole...], ...]
    with rings as [(lat, lon)]."""
    lines = [ln.strip() for ln in open(path, encoding="utf-8")]
    polys, i = [], 1
    while i < len(lines):
        ident = lines[i]
        i += 1
        if ident == "END" or not ident:
            if ident == "END":
                break
            continue
        ring = []
        while i < len(lines) and lines[i] != "END":
            lo, la = (float(v) for v in lines[i].split()[:2])
            ring.append((la, lo))
            i += 1
        i += 1
        if len(ring) < 3:
            raise SystemExit(f"{path}: section {ident} has {len(ring)} points")
        if ring[0] != ring[-1]:
            ring.append(ring[0])
        if ident.startswith("!"):
            if not polys:
                raise SystemExit(f"{path}: hole {ident} before any outer ring")
            polys[-1].append(ring)
        else:
            polys.append([ring])
    if not polys:
        raise SystemExit(f"{path}: no polygon")
    return polys


def write_grid(out, z, margin, source, bbox, nv, tiles, x0, x1, y0, y1, extra=None):
    nc = sum(1 for t in tiles if t["core_depts"])
    os.makedirs(out)
    with open(os.path.join(out, "grid.json"), "w") as f:
        json.dump({"zoom": z, "margin_m": margin, "source": source, "bbox": bbox, "vertices": nv,
                   "core_count": nc, "total": len(tiles), **(extra or {}), "tiles": tiles}, f, indent=0)
    feats = []
    for t in tiles:
        s, w, n, e = tile_bounds(z, t["x"], t["y"])
        feats.append({"type": "Feature", "properties": {"tile": f"{z}_{t['x']}_{t['y']}",
                      "core": bool(t["core_depts"]), "depts": t["margin_depts"]},
                      "geometry": {"type": "Polygon", "coordinates": [[[w, s], [e, s], [e, n], [w, n], [w, s]]]}})
    with open(os.path.join(out, "grid.geojson"), "w") as f:
        json.dump({"type": "FeatureCollection", "features": feats}, f)
    keyed = {(t["x"], t["y"]): t for t in tiles}
    lines = [f"z{z} tiles: C = core ({nc}), m = margin only ({len(tiles) - nc}); "
             f"columns x {x0}-{x1}, rows y {y0}-{y1} (north at top)"]
    for y in range(y0, y1 + 1):
        row = "".join("C" if keyed.get((x, y), {}).get("core_depts") else "m" if (x, y) in keyed else "."
                      for x in range(x0, x1 + 1))
        lines.append(f"{y:4d} {row}")
    with open(os.path.join(out, "grid.txt"), "w") as f:
        f.write("\n".join(lines) + "\n")
    print("\n".join(lines))


def grid_poly(poly_path, out):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import qw_layers as ql
    z = int(arg("--zoom", "9"))
    margin = float(arg("--margin", "3000"))
    name = arg("--name", "england")
    if os.path.exists(out):
        raise SystemExit(f"{out} exists")
    t0 = time.time()
    polys = read_poly(poly_path)
    nv = sum(len(r) for p in polys for r in p)
    boxes = [(bbox_of(p), p) for p in polys]
    fb = (min(b[0] for b, _ in boxes), min(b[1] for b, _ in boxes),
          max(b[2] for b, _ in boxes), max(b[3] for b, _ in boxes))
    log(f"{poly_path}: {len(polys)} polygons, {nv} vertices, bbox {[round(v, 5) for v in fb]}")
    gb = grow(fb, margin + 1000)
    x0, y1 = tile_of(z, gb[0], gb[1])
    x1, y0 = tile_of(z, gb[2], gb[3])
    tiles = []
    for x in range(x0, x1 + 1):
        for y in range(y0, y1 + 1):
            core = tile_bounds(z, x, y)
            marg = grow(core, margin)
            cand = [p for b, p in boxes if overlaps(b, marg)]
            if not cand:
                continue
            if ql.poly_hits_box([p for p in cand if overlaps(bbox_of(p), core)], core):
                tiles.append({"z": z, "x": x, "y": y, "core_depts": [name], "margin_depts": [name]})
            elif ql.poly_hits_box(cand, marg):
                tiles.append({"z": z, "x": x, "y": y, "core_depts": [], "margin_depts": [name]})
    write_grid(out, z, margin, os.path.basename(poly_path), fb, nv, tiles, x0, x1, y0, y1)
    log(f"scanned {(x1 - x0 + 1) * (y1 - y0 + 1)} tiles; core {sum(1 for t in tiles if t['core_depts'])}, "
        f"total {len(tiles)}; done in {time.time() - t0:.0f}s")


def prune(grid_json, tdir, out):
    if os.path.exists(out):
        raise SystemExit(f"{out} exists")
    with open(grid_json) as f:
        gj = json.load(f)
    z = gj["zoom"]
    dropped = []
    for t in gj["tiles"]:
        k = f"{t['z']}_{t['x']}_{t['y']}"
        if t["core_depts"] and not os.path.isfile(os.path.join(tdir, k, "tile.json")):
            dropped.append(k)
            t["core_depts"] = []
    have = {d for d in os.listdir(tdir) if os.path.isfile(os.path.join(tdir, d, "tile.json"))}
    core = {f"{t['z']}_{t['x']}_{t['y']}" for t in gj["tiles"] if t["core_depts"]}
    if have - core:
        raise SystemExit(f"{len(have - core)} tiles in {tdir} are not grid core tiles: {' '.join(sorted(have - core)[:10])}")
    xs = [t["x"] for t in gj["tiles"]]
    ys = [t["y"] for t in gj["tiles"]]
    extra = {k: v for k, v in gj.items() if k not in ("zoom", "margin_m", "source", "bbox", "vertices",
                                                      "core_count", "total", "tiles")}
    extra["pruned"] = {"from": os.path.basename(os.path.dirname(os.path.abspath(grid_json))),
                       "tiles_dir": os.path.abspath(tdir), "dropped": sorted(dropped)}
    write_grid(out, z, gj["margin_m"], gj["source"], gj.get("bbox") or gj.get("france_bbox"),
               gj.get("vertices"), gj["tiles"], min(xs), max(xs), min(ys), max(ys), extra)
    log(f"pruned {len(dropped)} core tiles without paths: {' '.join(sorted(dropped))}; core now {len(core)}")


def main():
    if len(sys.argv) >= 5 and sys.argv[1] == "grid":
        grid(sys.argv[2], sys.argv[3], sys.argv[4])
    elif len(sys.argv) >= 4 and sys.argv[1] == "grid-poly":
        grid_poly(sys.argv[2], sys.argv[3])
    elif len(sys.argv) >= 5 and sys.argv[1] == "prune":
        prune(sys.argv[2], sys.argv[3], sys.argv[4])
    elif len(sys.argv) >= 4 and sys.argv[1] == "tiles":
        tiles(sys.argv[2], sys.argv[3])
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
