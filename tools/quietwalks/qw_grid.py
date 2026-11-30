#!/usr/bin/env python3
"""qw_grid.py - France's slippy-map tile grid from Admin Express COG CARTO departements (S391).

  qw_grid.py grid  QW_LAYERS_DIR COG_GPKG OUT_DIR [--zoom 9] [--margin 3000] [--check TILE_JSON]
        every z tile whose core box, or core + margin, touches a departement polygon
        (mainland + Corsica: COG CARTO FXX). Writes OUT_DIR/grid.json, grid.txt (map),
        grid.geojson. OUT_DIR must not exist.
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


def main():
    if len(sys.argv) >= 5 and sys.argv[1] == "grid":
        grid(sys.argv[2], sys.argv[3], sys.argv[4])
    elif len(sys.argv) >= 4 and sys.argv[1] == "tiles":
        tiles(sys.argv[2], sys.argv[3])
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
