#!/usr/bin/env python3
"""Build the Quiet Walk Finder's non-path data for the website.

  python3 qw_site_data.py postcodes OUT_DIR   # OS Code-Point Open -> OUT_DIR/postcodes/<OUTWARD>.json
  python3 qw_site_data.py basemap OUT_DIR     # Protomaps daily build -> OUT_DIR/basemap.pmtiles
  python3 qw_site_data.py communes OUT_DIR    # geo.api.gouv.fr -> OUT_DIR/communes.json (French regions)
  python3 qw_site_data.py placenames OUT_DIR  # OS Open Names -> OUT_DIR/postcodes/_places.json (UK place search)
  python3 qw_site_data.py all OUT_DIR         # the region's place file(s) + basemap
  python3 qw_site_data.py --region uk all OUT_DIR   # any of the above, for one region (default uk)

Uses the coverage (centre and radius) from quietwalks.py in the same folder.
Pure standard library, plus the pmtiles CLI binary it downloads into ./bin.
Postcodes: Contains OS data (c) Crown copyright and database right; Royal Mail data
(c) Royal Mail copyright and database right; National Statistics data (c) Crown
copyright and database right. Open Government Licence.
Place names: Contains OS data (c) Crown copyright and database right, OS Open Names,
Open Government Licence.
Communes: API Decoupage administratif (geo.api.gouv.fr), Etalab / La Poste / IGN,
Licence Ouverte 2.0.
"""
import csv
import datetime
import io
import json
import math
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
if "--region" in sys.argv:                 # hand the region to quietwalks via the environment
    _i = sys.argv.index("--region")
    os.environ["QW_REGION"] = sys.argv[_i + 1]
    del sys.argv[_i:_i + 2]
import quietwalks as qw  # noqa: E402

UA = {"User-Agent": "quietwalks-site/1.0 (personal/Flo4Paws)"}
CPO_URL = "https://api.os.uk/downloads/v1/products/CodePointOpen/downloads?area=GB&format=CSV&redirect"
OPN_URL = "https://api.os.uk/downloads/v1/products/OpenNames/downloads?area=GB&format=CSV&redirect"
# S387: OS Open Names LOCAL_TYPE -> (kind shown to the visitor, rank for sorting matches)
OPN_KEEP = {
    "City": ("city", 6), "Town": ("town", 5), "Suburban Area": ("suburb", 4), "Village": ("village", 3),
    "Hamlet": ("hamlet", 2), "Other Settlement": ("place", 1),
    "Woodland Or Forest": ("wood", 1),
}
WOOD_MIN_M = 600   # S387 ruling: only woods at least this wide -- walk places, not spinneys. OS pads every
                   # Open Names box to at least 500 m (1,352 of 1,727 woods near Bingham sit exactly on it)
# Column order of the Open Names CSVs (no header row in the data files); used when the zip's
# own header file can't be found.
OPN_COLS = ["ID", "NAMES_URI", "NAME1", "NAME1_LANG", "NAME2", "NAME2_LANG", "TYPE", "LOCAL_TYPE",
            "GEOMETRY_X", "GEOMETRY_Y", "MOST_DETAIL_VIEW_RES", "LEAST_DETAIL_VIEW_RES",
            "MBR_XMIN", "MBR_YMIN", "MBR_XMAX", "MBR_YMAX", "POSTCODE_DISTRICT", "POSTCODE_DISTRICT_URI",
            "POPULATED_PLACE", "POPULATED_PLACE_URI", "POPULATED_PLACE_TYPE", "DISTRICT_BOROUGH",
            "DISTRICT_BOROUGH_URI", "DISTRICT_BOROUGH_TYPE", "COUNTY_UNITARY", "COUNTY_UNITARY_URI",
            "COUNTY_UNITARY_TYPE", "REGION", "REGION_URI", "COUNTRY", "COUNTRY_URI",
            "RELATED_SPATIAL_OBJECT", "SAME_AS_DBPEDIA", "SAME_AS_GEONAMES"]
EXTRA_KM = 5            # postcodes this far beyond the path coverage still resolve
GEO_API = "https://geo.api.gouv.fr/departements/{d}/communes?fields=nom,code,codesPostaux,centre,population&format=json"
GEO_ALL = "https://geo.api.gouv.fr/communes?fields=nom,code,codesPostaux,centre,population&format=json"   # S396
NATIONAL_MIN_COMMUNES = 30000   # S396: metropolitan France has about 34,800; refuse anything far short
BASEMAP_EXTRA_KM = 10   # basemap a little wider than the paths
BASEMAP_MAXZOOM = 15


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def fetch(url, timeout=600):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def latlon_to_bng_approx(lat, lon):
    """Rough inverse for the centre only (used to pre-filter by metres)."""
    best, step = None, 2000.0
    E, N = 470000.0, 340000.0
    for _ in range(60):
        la, lo = qw.bng_to_latlon(E, N)
        dE = (lon - lo) * 111320 * math.cos(math.radians(lat))
        dN = (lat - la) * 110540
        E, N = E + dE, N + dN
        if abs(dE) < 0.5 and abs(dN) < 0.5:
            break
    return E, N


def build_postcodes(out_dir):
    if qw.REGION["places"] != "codepoint":
        raise SystemExit(f"postcodes: region {qw.REGION_ID} uses place source {qw.REGION['places']!r}, "
                         "not OS Code-Point Open")
    cache = os.path.join(qw.CACHE, "codepo_gb.zip")
    if not os.path.exists(cache):
        log("downloading Code-Point Open (CSV, about 20 MB)")
        data = fetch(CPO_URL)
        with open(cache + ".tmp", "wb") as f:
            f.write(data)
        os.replace(cache + ".tmp", cache)
    E0, N0 = latlon_to_bng_approx(qw.CENTRE_LAT, qw.CENTRE_LON)
    lim = qw.RADIUS_M + EXTRA_KM * 1000
    eng = england_scope()
    if eng:
        log(f"postcodes_scope england: keeping every postcode with Country_code {ENGLAND_CODE} (no radius cut)")
    else:
        log(f"coverage centre BNG {E0:.0f},{N0:.0f}; keeping postcodes within {lim / 1000:.0f} km")
    books, rows = {}, 0
    with zipfile.ZipFile(cache) as z:
        names = [n for n in z.namelist() if n.lower().endswith(".csv") and "/data/csv/" in "/" + n.lower()]
        if not names:
            raise SystemExit("no Data/CSV files found in the Code-Point Open zip: " + ", ".join(z.namelist()[:10]))
        for name in names:
            with z.open(name) as fh:
                for r in csv.reader(io.TextIOWrapper(fh, encoding="utf-8", errors="replace")):
                    rows += 1
                    if len(r) < 4 or not r[2].strip().isdigit():
                        continue                      # header line or no coordinates
                    E, N = int(r[2]), int(r[3])
                    if E == 0:
                        continue
                    if eng:
                        if len(r) < 5 or r[4].strip() != ENGLAND_CODE:
                            continue
                    elif (E - E0) ** 2 + (N - N0) ** 2 > lim * lim:
                        continue
                    pc = r[0].replace(" ", "").upper()
                    if len(pc) < 5:
                        continue
                    la, lo = qw.bng_to_latlon(E, N)
                    books.setdefault(pc[:-3], {})[pc] = [round(la, 5), round(lo, 5)]
    tmp = os.path.join(out_dir, "postcodes.tmp")
    if os.path.exists(tmp):
        shutil.rmtree(tmp)
    os.makedirs(tmp)
    for outward, book in books.items():
        with open(os.path.join(tmp, outward + ".json"), "w") as f:
            json.dump(book, f, separators=(",", ":"))
    dest = os.path.join(out_dir, "postcodes")
    if os.path.exists(dest):
        shutil.rmtree(dest)
    os.replace(tmp, dest)
    n = sum(len(b) for b in books.values())
    log(f"postcodes: read {rows} rows, wrote {n} postcodes in {len(books)} district files")


ENGLAND_CODE = "E92000001"   # Code-Point Open Country_code for England (ONS)


def england_scope():
    """S403: a region with "postcodes_scope": "england" (the national England tiles) keeps every
    English postcode and place name, with no radius cut; anything else keeps the coverage circle."""
    sc = qw.REGION.get("postcodes_scope")
    if sc not in (None, "circle", "england"):
        raise SystemExit(f"postcodes_scope must be circle or england, got {sc!r}")
    return sc == "england"


def _download_once(url, cache, what):
    if not os.path.exists(cache):
        log(f"downloading {what}")
        data = fetch(url)
        if len(data) < 1_000_000 or data[:2] != b"PK":          # S369-E2: never trust a download blindly
            raise SystemExit(f"{what}: download is {len(data)} bytes and not a zip; nothing written")
        with open(cache + ".tmp", "wb") as f:
            f.write(data)
        os.replace(cache + ".tmp", cache)
    return cache


def build_placenames(out_dir):
    """UK place search (S387): towns, villages, hamlets, suburbs and larger woods inside the
    coverage, from OS Open Names, written as postcodes/_places.json so the quarterly postcode
    publish and swap carry it with no change to qw-swap. Format:
      {"format": 1, "source": ..., "fields": [...], "places": [[name, area, lat, lon, kind, rank], ...]}
    """
    if qw.REGION["places"] != "codepoint":
        raise SystemExit(f"placenames: region {qw.REGION_ID} uses place source {qw.REGION['places']!r}")
    cache = _download_once(OPN_URL, os.path.join(qw.CACHE, "opname_csv_gb.zip"), "OS Open Names (CSV, about 100 MB)")
    E0, N0 = latlon_to_bng_approx(qw.CENTRE_LAT, qw.CENTRE_LON)
    lim = qw.RADIUS_M + EXTRA_KM * 1000
    eng = england_scope()
    seen, kept = 0, {}
    with zipfile.ZipFile(cache) as z:
        cols = OPN_COLS
        hdr = [n for n in z.namelist() if n.lower().endswith("header.csv")]
        if hdr:
            with z.open(hdr[0]) as fh:
                first = next(csv.reader(io.TextIOWrapper(fh, encoding="utf-8-sig", errors="replace")), None)
            if first and "NAME1" in first and "LOCAL_TYPE" in first:
                cols = [c.strip() for c in first]
        ix = {c: i for i, c in enumerate(cols)}
        need = ["NAME1", "LOCAL_TYPE", "GEOMETRY_X", "GEOMETRY_Y", "COUNTY_UNITARY", "DISTRICT_BOROUGH",
                "POPULATED_PLACE", "MBR_XMIN", "MBR_YMIN", "MBR_XMAX", "MBR_YMAX"] + (["COUNTRY"] if eng else [])
        missing = [c for c in need if c not in ix]
        if missing:
            raise SystemExit("placenames: header lacks " + ", ".join(missing))
        names = [n for n in z.namelist() if n.lower().endswith(".csv") and "/data/" in "/" + n.lower()]
        if not names:
            raise SystemExit("no DATA/*.csv files in the Open Names zip: " + ", ".join(z.namelist()[:10]))
        width = max(ix[c] for c in need) + 1
        for name in names:
            with z.open(name) as fh:
                for r in csv.reader(io.TextIOWrapper(fh, encoding="utf-8", errors="replace")):
                    seen += 1
                    if len(r) < width:
                        continue
                    keep = OPN_KEEP.get(r[ix["LOCAL_TYPE"]])
                    if not keep:
                        continue
                    try:
                        E, N = float(r[ix["GEOMETRY_X"]]), float(r[ix["GEOMETRY_Y"]])
                    except ValueError:
                        continue
                    if eng:
                        if r[ix["COUNTRY"]].strip() != "England":
                            continue
                    elif (E - E0) ** 2 + (N - N0) ** 2 > lim * lim:
                        continue
                    nm = r[ix["NAME1"]].strip()
                    if not nm:
                        continue
                    kind, rank = keep
                    if kind == "wood":
                        try:
                            span = max(float(r[ix["MBR_XMAX"]]) - float(r[ix["MBR_XMIN"]]),
                                       float(r[ix["MBR_YMAX"]]) - float(r[ix["MBR_YMIN"]]))
                        except ValueError:
                            continue
                        if span < WOOD_MIN_M:
                            continue
                    # what to show after the name: the town a suburb or wood belongs to, else the county
                    area = r[ix["COUNTY_UNITARY"]].strip() or r[ix["DISTRICT_BOROUGH"]].strip()
                    pp = r[ix["POPULATED_PLACE"]].strip()
                    if kind in ("suburb", "wood", "hill") and pp and pp != nm:
                        area = pp
                    near = kept.setdefault((nm.lower(), kind), [])   # same name and kind within 2 km: one entry
                    if any((E - e) ** 2 + (N - n) ** 2 < 2000 ** 2 for e, n, _ in near):
                        continue
                    la, lo = qw.bng_to_latlon(E, N)
                    near.append((E, N, [nm, area, round(la, 5), round(lo, 5), kind, rank]))
    rows = sorted((p for near in kept.values() for _, _, p in near), key=lambda p: (-p[5], p[0]))
    if len(rows) < 50:
        raise SystemExit(f"placenames: only {len(rows)} places inside the coverage; nothing written")
    doc = {"format": 1, "region": qw.REGION_ID,
           "source": "Contains OS data (c) Crown copyright and database right. OS Open Names, Open Government Licence.",
           "fields": ["name", "area", "lat", "lon", "kind", "rank"], "places": rows}
    dest_dir = os.path.join(out_dir, "postcodes")
    os.makedirs(dest_dir, exist_ok=True)
    tmp = os.path.join(dest_dir, "_places.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, separators=(",", ":"), ensure_ascii=False)
    os.replace(tmp, os.path.join(dest_dir, "_places.json"))
    by = {}
    for p in rows:
        by[p[4]] = by.get(p[4], 0) + 1
    log(f"placenames: read {seen} rows, kept {len(rows)} " + ("in England" if eng else f"within {lim / 1000:.0f} km") + ": "
        + ", ".join(f"{k} {v}" for k, v in sorted(by.items())))


def _write_communes(out_dir, rows):
    rows.sort(key=lambda r: r[1])
    doc = {"format": 1, "region": qw.REGION_ID, "fields": ["name", "insee", "postcodes", "lat", "lon", "pop"],
           "source": "geo.api.gouv.fr (Etalab, La Poste, IGN), Licence Ouverte 2.0", "communes": rows}
    tmp = os.path.join(out_dir, "communes.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, os.path.join(out_dir, "communes.json"))


def build_communes_national(out_dir):
    """S396: every metropolitan commune (Corsica included, overseas 97x left out), no radius cut."""
    os.makedirs(qw.CACHE, exist_ok=True)
    cache = os.path.join(qw.CACHE, "communes_all.json")
    if not os.path.exists(cache):
        log("downloading all communes (about 5 MB)")
        data = fetch(GEO_ALL, timeout=300)
        json.loads(data)                          # refuse to cache anything that isn't JSON
        with open(cache + ".tmp", "wb") as f:
            f.write(data)
        os.replace(cache + ".tmp", cache)
    with open(cache, encoding="utf-8") as f:
        allc = json.load(f)
    rows = [[c["nom"], c["code"], sorted(c.get("codesPostaux") or []),
             round(c["centre"]["coordinates"][1], 5), round(c["centre"]["coordinates"][0], 5), c.get("population") or 0]
            for c in allc if not c["code"].startswith("97") and c.get("centre")]
    if len(rows) < NATIONAL_MIN_COMMUNES:
        raise SystemExit(f"communes: only {len(rows)} metropolitan communes (expected over "
                         f"{NATIONAL_MIN_COMMUNES}); nothing written")
    _write_communes(out_dir, rows)
    log(f"communes (national): read {len(allc)}, kept {len(rows)} metropolitan")


def build_communes(out_dir):
    """French place search: one communes.json of [name, insee, [postcodes], lat, lon, population]."""
    if qw.REGION["places"] != "communes":
        raise SystemExit(f"communes: region {qw.REGION_ID} uses place source {qw.REGION['places']!r}")
    if qw.REGION.get("communes_scope") == "national":
        build_communes_national(out_dir)
        return
    depts = qw.REGION["communes_depts"]
    lim = qw.RADIUS_M + EXTRA_KM * 1000
    os.makedirs(qw.CACHE, exist_ok=True)
    rows, seen = [], 0
    for d in depts:
        cache = os.path.join(qw.CACHE, f"communes_{d}.json")
        if not os.path.exists(cache):
            log(f"downloading communes for departement {d}")
            data = fetch(GEO_API.format(d=d), timeout=120)
            json.loads(data)                      # refuse to cache anything that isn't JSON
            with open(cache + ".tmp", "wb") as f:
                f.write(data)
            os.replace(cache + ".tmp", cache)
        with open(cache, encoding="utf-8") as f:
            for c in json.load(f):
                seen += 1
                lon, lat = c["centre"]["coordinates"]
                x, y = qw.to_xy(lat, lon)
                if x * x + y * y > lim * lim:
                    continue
                rows.append([c["nom"], c["code"], sorted(c.get("codesPostaux") or []),
                             round(lat, 5), round(lon, 5), c.get("population") or 0])
    if not rows:
        raise SystemExit("communes: none inside the coverage; check centre and communes_depts")
    _write_communes(out_dir, rows)
    log(f"communes: read {seen} in {len(depts)} departements, kept {len(rows)} within {lim / 1000:.0f} km")


def build_places(out_dir):
    if qw.REGION["places"] == "communes":
        build_communes(out_dir)
    else:
        build_postcodes(out_dir)
        build_placenames(out_dir)      # after postcodes: build_postcodes replaces the postcodes folder


def pmtiles_bin():
    bindir = os.path.join(HERE, "bin")
    exe = os.path.join(bindir, "pmtiles")
    if os.path.exists(exe):
        return exe
    os.makedirs(bindir, exist_ok=True)
    rel = json.loads(fetch("https://api.github.com/repos/protomaps/go-pmtiles/releases/latest"))
    ver = rel["tag_name"].lstrip("v")
    arch = {"x86_64": "x86_64", "aarch64": "arm64"}.get(platform.machine(), platform.machine())
    want = f"go-pmtiles_{ver}_Linux_{arch}.tar.gz"
    asset = next((a for a in rel["assets"] if a["name"] == want), None)
    if not asset:
        raise SystemExit(f"pmtiles release asset {want} not found")
    log(f"downloading pmtiles CLI {ver}")
    with tarfile.open(fileobj=io.BytesIO(fetch(asset["browser_download_url"])), mode="r:gz") as t:
        member = next(m for m in t.getmembers() if os.path.basename(m.name) == "pmtiles" and m.isfile())
        with t.extractfile(member) as src, open(exe, "wb") as dst:
            shutil.copyfileobj(src, dst)
    os.chmod(exe, 0o755)
    return exe


def latest_build():
    today = datetime.datetime.now(datetime.timezone.utc).date()
    for i in range(10):
        d = (today - datetime.timedelta(days=i)).strftime("%Y%m%d")
        url = f"https://build.protomaps.com/{d}.pmtiles"
        try:
            req = urllib.request.Request(url, method="HEAD", headers=UA)
            with urllib.request.urlopen(req, timeout=30) as r:
                if r.status == 200:
                    return url
        except Exception:  # noqa: BLE001
            continue
    raise SystemExit("no Protomaps daily build found in the last 10 days")


def basemap_box():
    """(bbox string, maxzoom). S396: a region may set basemap_bbox [W, S, E, N] and basemap_maxzoom
    (national France); otherwise the coverage circle plus BASEMAP_EXTRA_KM at BASEMAP_MAXZOOM."""
    zoom = int(qw.REGION.get("basemap_maxzoom") or BASEMAP_MAXZOOM)
    b = qw.REGION.get("basemap_bbox")
    if b:
        if len(b) != 4 or not (b[0] < b[2] and b[1] < b[3]):
            raise SystemExit(f"basemap_bbox must be [west, south, east, north], got {b!r}")
        return ",".join(f"{x:.4f}" for x in b), zoom
    r = qw.RADIUS_M + BASEMAP_EXTRA_KM * 1000
    dlat, dlon = r / qw.KY, r / qw.KX
    return (f"{qw.CENTRE_LON - dlon:.4f},{qw.CENTRE_LAT - dlat:.4f},"
            f"{qw.CENTRE_LON + dlon:.4f},{qw.CENTRE_LAT + dlat:.4f}"), zoom


def build_basemap(out_dir):
    exe = pmtiles_bin()
    src = latest_build()
    bbox, zoom = basemap_box()
    tmp = os.path.join(out_dir, "basemap.pmtiles.tmp")
    log(f"extracting {src} bbox {bbox} maxzoom {zoom}")
    subprocess.run([exe, "extract", src, tmp, f"--bbox={bbox}", f"--maxzoom={zoom}",
                    "--download-threads=4"], check=True)
    subprocess.run([exe, "verify", tmp], check=True)
    os.replace(tmp, os.path.join(out_dir, "basemap.pmtiles"))
    log(f"basemap: {os.path.getsize(os.path.join(out_dir, 'basemap.pmtiles')) / 1e6:.1f} MB from {src}")


def main():
    if len(sys.argv) != 3 or sys.argv[1] not in ("postcodes", "placenames", "communes", "basemap", "all"):
        raise SystemExit(__doc__)
    what, out_dir = sys.argv[1], sys.argv[2]
    os.makedirs(out_dir, exist_ok=True)
    if what == "postcodes":
        build_postcodes(out_dir)
    if what == "placenames":
        build_placenames(out_dir)
    if what == "communes":
        build_communes(out_dir)
    if what == "all":
        build_places(out_dir)
    if what in ("basemap", "all"):
        build_basemap(out_dir)
    log("SITE DATA DONE")


if __name__ == "__main__":
    main()
