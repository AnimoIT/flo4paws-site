#!/usr/bin/env python3
"""qw_crome.py - England's crop map (CROME 2024) for the national build, pulled once a year (S403, ruling Q5).

    qw_crome.py pull OUT_DIR [--max-pages 4000]
    qw_crome.py tiles PULL_DIR GRID_JSON YEARLY_DIR

pull: every hexagon of the seven scarer-prone crop codes (the engine's CROME_HIGH + CROME_MID)
      from the national collection Crop_Map_of_England_2024, one code at a time (filter
      lucode = code AND (prob >= 0.4 OR prob IS NULL)), following the OGC API "next" links. Keeps the engine's rule (lucode matches, prob >= 0.4 when present) and
      its centroid (from the cromeid's National Grid reference). Completeness check per code: the
      hexagons seen must equal the server's numberMatched when it gives one, and the last page
      must have no "next" link; any failed page refuses the whole pull. OUT_DIR must not exist;
      it is written as OUT_DIR.tmp, renamed only when every code is complete, removed on refusal. Writes
      OUT_DIR/crome_<code>.json ([[lat, lon], ...]) and OUT_DIR/pull.json (counts per code).

tiles: for every core tile of GRID_JSON, YEARLY_DIR/<z_x_y>/cache/crome_England_<code>.json for all
      seven codes (an empty list when the tile has none): the points inside the tile's core grown
      by its margin plus 1 km (the engine's raster reaches the margin; a scarer counts 500 m out).
      With region "crops": {"source": "crome", "counties": ["England"]} the tile engine reads them
      offline unchanged (fetch_crome's cache name crome_<county>_<code>.json). YEARLY_DIR must not
      exist.

Standard library only. Exit codes: 0 ok; 1 refused (incomplete pull, bad input).
"""
import json
import math
import os
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = "https://environment.data.gov.uk/spatialdata/crop-map-of-england-2024/ogc/features/v1"
COLLECTION = "Crop_Map_of_England_2024"
CROME_HIGH = ("AC67", "LG03", "LG07", "LG11", "LG14", "LG20")  # as quietwalks_tiles.py: winter OSR + legumes
CROME_MID = ("AC17",)                                            # maize
CROME_MIN_PROB = 0.4
COUNTY = "England"
PAGE = 5000


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def refuse(msg):
    print("REFUSED: " + msg, flush=True)
    sys.exit(1)


# ------------------------------------------------ copied verbatim from quietwalks_tiles.py
def bng_to_latlon(E, N):
    """OSGB36 National Grid -> lat/lon (Airy 1830, no datum shift; ~100 m error, fine here)."""
    a, b = 6377563.396, 6356256.909
    F0, lat0, lon0 = 0.9996012717, math.radians(49), math.radians(-2)
    N0, E0 = -100000, 400000
    e2 = 1 - (b * b) / (a * a)
    n = (a - b) / (a + b)
    lat, M = lat0, 0
    while N - N0 - M >= 0.00001:
        lat = (N - N0 - M) / (a * F0) + lat
        Ma = (1 + n + 1.25 * n ** 2 + 1.25 * n ** 3) * (lat - lat0)
        Mb = (3 * n + 3 * n ** 2 + 2.625 * n ** 3) * math.sin(lat - lat0) * math.cos(lat + lat0)
        Mc = (1.875 * n ** 2 + 1.875 * n ** 3) * math.sin(2 * (lat - lat0)) * math.cos(2 * (lat + lat0))
        Md = (35 / 24) * n ** 3 * math.sin(3 * (lat - lat0)) * math.cos(3 * (lat + lat0))
        M = b * F0 * (Ma - Mb + Mc - Md)
    c, sn, t = math.cos(lat), math.sin(lat), math.tan(lat)
    nu = a * F0 / math.sqrt(1 - e2 * sn * sn)
    rho = a * F0 * (1 - e2) * (1 - e2 * sn * sn) ** -1.5
    eta2 = nu / rho - 1
    VII = t / (2 * rho * nu)
    VIII = t / (24 * rho * nu ** 3) * (5 + 3 * t * t + eta2 - 9 * t * t * eta2)
    IX = t / (720 * rho * nu ** 5) * (61 + 90 * t * t + 45 * t ** 4)
    X = 1 / (c * nu)
    XI = 1 / (c * 6 * nu ** 3) * (nu / rho + 2 * t * t)
    XII = 1 / (c * 120 * nu ** 5) * (5 + 28 * t * t + 24 * t ** 4)
    XIIA = 1 / (c * 5040 * nu ** 7) * (61 + 662 * t * t + 1320 * t ** 4 + 720 * t ** 6)
    dE = E - E0
    la = lat - VII * dE ** 2 + VIII * dE ** 4 - IX * dE ** 6
    lo = lon0 + X * dE - XI * dE ** 3 + XII * dE ** 5 - XIIA * dE ** 7
    return math.degrees(la), math.degrees(lo)


def crome_centroid(feat):
    """Centre of a crop hexagon: from its cromeid (RPA + 6-digit easting + 6-digit northing)."""
    cid = (feat.get("properties") or {}).get("cromeid", "")
    if len(cid) == 15 and cid[3:].isdigit():
        return bng_to_latlon(int(cid[3:9]), int(cid[9:15]))
    g = feat.get("geometry") or {}
    ring = (g.get("coordinates") or [[]])[0]
    if ring and abs(ring[0][0]) < 180:
        return (sum(p[1] for p in ring) / len(ring), sum(p[0] for p in ring) / len(ring))
    return None
# ------------------------------------------------


def http_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "quietwalks/1.0 (personal)",
                                               "Accept": "application/geo+json, application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.loads(r.read().decode("utf-8"))


def get(url, fetch):
    last = None
    for attempt in range(5):
        try:
            return fetch(url)
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code}"
            if e.code in (400, 404):
                break
        except Exception as e:  # noqa: BLE001
            last = str(e)
        log(f"  error {last}; retry {attempt + 1}")
        time.sleep(10 * (attempt + 1))
    refuse(f"page failed after retries ({last}): {url}")


def pull_code(code, max_pages, fetch):
    # prob filtered on the server too (S403: AC17 1,691,748 hexagons -> 465,969); the client check stays
    flt = urllib.parse.quote(f"lucode='{code}' AND (prob >= {CROME_MIN_PROB} OR prob IS NULL)")
    url = f"{BASE}/collections/{COLLECTION}/items?f=json&limit={PAGE}&filter={flt}&filter-lang=cql2-text"
    pts, seen, other, lowp, nocentre, pages, matched = [], 0, 0, 0, 0, 0, None
    while url:
        if pages >= max_pages:
            refuse(f"{code}: more than {max_pages} pages")
        js = get(url, fetch)
        if pages == 0:
            matched = js.get("numberMatched")
        for ft in js.get("features", []):
            seen += 1
            p = ft.get("properties") or {}
            if p.get("lucode") != code:
                other += 1          # guard: the server ignored the filter
                continue
            pr = p.get("prob")
            if pr is not None and pr < CROME_MIN_PROB:
                lowp += 1
                continue
            c = crome_centroid(ft)
            if not c:
                nocentre += 1
                continue
            pts.append([round(c[0], 5), round(c[1], 5)])
        pages += 1
        url = next((l["href"] for l in js.get("links", []) if l.get("rel") == "next"), None)
        if pages % 20 == 0:
            log(f"  {code}: {pages} pages, {seen} seen")
    if other:
        refuse(f"{code}: {other} features with another lucode: the filter was ignored")
    if matched is not None and matched != seen:
        refuse(f"{code}: saw {seen} hexagons, server numberMatched {matched}")
    return pts, {"matched": matched, "seen": seen, "kept": len(pts), "low_prob": lowp,
                 "no_centre": nocentre, "pages": pages}


def cmd_pull(out, max_pages=4000, fetch=http_json):
    if os.path.exists(out) or os.path.exists(out + ".tmp"):
        refuse(f"{out} or {out}.tmp exists")
    os.makedirs(out + ".tmp")
    try:
        _pull(out, max_pages, fetch)
    except SystemExit:
        shutil.rmtree(out + ".tmp", ignore_errors=True)   # a refused pull leaves nothing behind
        raise


def _pull(out, max_pages, fetch):
    t0 = time.time()
    summary = {"collection": COLLECTION, "base": BASE, "min_prob": CROME_MIN_PROB,
               "high": list(CROME_HIGH), "mid": list(CROME_MID), "codes": {}}
    for code in CROME_HIGH + CROME_MID:
        t1 = time.time()
        pts, info = pull_code(code, max_pages, fetch)
        info["secs"] = round(time.time() - t1)
        with open(os.path.join(out + ".tmp", f"crome_{code}.json"), "w") as f:
            json.dump(pts, f)
        summary["codes"][code] = info
        log(f"{code}: {info}")
    summary["pulled"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    summary["secs"] = round(time.time() - t0)
    with open(os.path.join(out + ".tmp", "pull.json"), "w") as f:
        json.dump(summary, f, indent=1)
    os.rename(out + ".tmp", out)
    log(f"pull complete: {sum(c['kept'] for c in summary['codes'].values())} points kept, {summary['secs']} s")


def tile_bounds(z, x, y):   # as qw_pbf.py
    n2 = 2 ** z
    w, e = x / n2 * 360 - 180, (x + 1) / n2 * 360 - 180
    nlat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n2))))
    slat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (y + 1) / n2))))
    return slat, w, nlat, e


def grow(box, m):           # as qw_pbf.py
    s, w, n, e = box
    dlat = m / 110540.0
    dlon = m / (111320.0 * math.cos(math.radians((s + n) / 2)))
    return s - dlat, w - dlon, n + dlat, e + dlon


def cmd_tiles(pull, grid_json, yearly):
    if os.path.exists(yearly):
        refuse(f"{yearly} exists")
    summ = json.load(open(os.path.join(pull, "pull.json")))
    codes = list(CROME_HIGH + CROME_MID)
    if sorted(summ["codes"]) != sorted(codes):
        refuse(f"{pull}/pull.json holds codes {sorted(summ['codes'])}, expected {sorted(codes)}")
    gj = json.load(open(grid_json))
    core = [t for t in gj["tiles"] if t["core_depts"]]
    if not core:
        refuse(f"no core tiles in {grid_json}")
    m = gj["margin_m"] + 1000
    boxes = [(f"{t['z']}_{t['x']}_{t['y']}", grow(tile_bounds(t["z"], t["x"], t["y"]), m)) for t in core]
    os.makedirs(yearly + ".tmp")
    per = {k: {c: [] for c in codes} for k, _ in boxes}
    outside = {}
    for c in codes:
        pts = json.load(open(os.path.join(pull, f"crome_{c}.json")))
        if len(pts) != summ["codes"][c]["kept"]:
            refuse(f"crome_{c}.json holds {len(pts)} points, pull.json says {summ['codes'][c]['kept']}")
        n_out = 0
        for la, lo in pts:
            hit = False
            for k, (s, w, n, e) in boxes:
                if s <= la <= n and w <= lo <= e:
                    per[k][c].append([la, lo])
                    hit = True
            n_out += not hit
        outside[c] = n_out
    for k, _ in boxes:
        d = os.path.join(yearly + ".tmp", k, "cache")
        os.makedirs(d)
        for c in codes:
            with open(os.path.join(d, f"crome_{COUNTY}_{c}.json"), "w") as f:
                json.dump(per[k][c], f)
    with open(os.path.join(yearly + ".tmp", "crome_tiles.json"), "w") as f:
        json.dump({"pull": os.path.abspath(pull), "pulled": summ.get("pulled"), "grid": os.path.abspath(grid_json),
                   "tiles": len(boxes), "reach_m": m, "outside_every_tile": outside,
                   "per_tile": {k: {c: len(v) for c, v in per[k].items()} for k in per}}, f, indent=0)
    os.rename(yearly + ".tmp", yearly)
    log(f"{len(boxes)} tiles x {len(codes)} files under {yearly}; points outside every tile: {outside}")


def main(argv):
    if len(argv) >= 2 and argv[0] == "pull":
        mp = int(argv[argv.index("--max-pages") + 1]) if "--max-pages" in argv else 4000
        cmd_pull(argv[1], mp)
    elif len(argv) == 4 and argv[0] == "tiles":
        cmd_tiles(argv[1], argv[2], argv[3])
    else:
        raise SystemExit(__doc__)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
