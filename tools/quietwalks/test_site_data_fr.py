#!/usr/bin/env python3
"""S396: qw_site_data.py for national France, without the network.

    python3 test_site_data_fr.py

National communes from a cached geo.api.gouv.fr answer (overseas 97x and communes without a
centre left out, no radius cut, refused when far too few); the circle build unchanged; the
basemap box from basemap_bbox/basemap_maxzoom, or the circle's when unset. Exit 0 = all pass.
"""
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["QW_REGION"] = "fr"
sys.argv = sys.argv[:1]
import qw_site_data as sd  # noqa: E402

fails = []


def check(name, ok, info=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else "  " + str(info)[:600]))
    if not ok:
        fails.append(name)


def commune(name, code, lat, lon, pcs=("00000",), pop=100, centre=True):
    c = {"nom": name, "code": code, "codesPostaux": list(pcs), "population": pop}
    if centre:
        c["centre"] = {"type": "Point", "coordinates": [lon, lat]}
    return c


tmp = tempfile.mkdtemp()
region0, cache0 = dict(sd.qw.REGION), sd.qw.CACHE
try:
    sd.qw.CACHE = os.path.join(tmp, "cache")
    os.makedirs(sd.qw.CACHE)
    allc = [commune("Paris", "75056", 48.8566, 2.3522, ("75002", "75001"), 2100000),
            commune("Ajaccio", "2A004", 41.9192, 8.7386, ("20000",)),
            commune("Brest", "29019", 48.39, -4.49),
            commune("Basse-Terre", "97105", 15.99, -61.72),           # overseas: out
            commune("Sans centre", "01999", 0, 0, centre=False)]       # no centre: out
    allc += [commune(f"C{i}", f"{10 + i % 80:02d}{i % 1000:03d}", 46 + i % 5 / 10, 2 + i % 7 / 10) for i in range(30000)]
    json.dump(allc, open(os.path.join(sd.qw.CACHE, "communes_all.json"), "w"))
    sd.qw.REGION["communes_scope"] = "national"
    out = os.path.join(tmp, "out")
    os.makedirs(out)
    sd.build_communes(out)
    doc = json.load(open(os.path.join(out, "communes.json"), encoding="utf-8"))
    codes = {r[1] for r in doc["communes"]}
    check("national: kept 30,003 (overseas and centre-less left out)", len(doc["communes"]) == 30003, len(doc["communes"]))
    check("national: Paris, Ajaccio, Brest in; 97105 and 01999 out", {"75056", "2A004", "29019"} <= codes and
          not {"97105", "01999"} & codes)
    paris = [r for r in doc["communes"] if r[1] == "75056"][0]
    check("row format [name, insee, sorted postcodes, lat, lon, pop]", paris == ["Paris", "75056", ["75001", "75002"], 48.8566, 2.3522, 2100000], paris)
    check("fields and source as before", doc["fields"] == ["name", "insee", "postcodes", "lat", "lon", "pop"] and
          "Licence Ouverte" in doc["source"])
    check("no network used (cache only)", os.listdir(sd.qw.CACHE) == ["communes_all.json"], os.listdir(sd.qw.CACHE))

    json.dump(allc[:100], open(os.path.join(sd.qw.CACHE, "communes_all.json"), "w"))
    before = open(os.path.join(out, "communes.json"), "rb").read()
    try:
        sd.build_communes(out)
        refused = False
    except SystemExit as e:
        refused = "nothing written" in str(e)
    check("national: far too few communes refused", refused)
    check("national: refused run leaves the old file", open(os.path.join(out, "communes.json"), "rb").read() == before)

    # circle build unchanged when communes_scope is not set
    sd.qw.REGION.pop("communes_scope")
    per = {"71": [commune("Cluny", "71137", 46.4342, 4.6594, ("71250",))], "69": [commune("Lyon", "69123", 45.764, 4.8357)]}
    for d in sd.qw.REGION["communes_depts"]:
        json.dump(per.get(d, []), open(os.path.join(sd.qw.CACHE, f"communes_{d}.json"), "w"))
    sd.build_communes(out)
    doc = json.load(open(os.path.join(out, "communes.json"), encoding="utf-8"))
    check("circle: radius cut still applied (Cluny in, Lyon out)", [r[1] for r in doc["communes"]] == ["71137"],
          [r[1] for r in doc["communes"]])

    # basemap box (the real fr.json sets national values since S396; test the default without them)
    real_box = (sd.qw.REGION.pop("basemap_bbox", None), sd.qw.REGION.pop("basemap_maxzoom", None))
    check("fr.json (S396): national box at zoom 14", real_box == ([-5.3, 41.2, 9.7, 51.2], 14), real_box)
    check("basemap: circle box and zoom 15 when unset", sd.basemap_box() == ("4.2232,46.0091,5.2648,46.7329", 15), sd.basemap_box())
    sd.qw.REGION["basemap_bbox"] = [-5.3, 41.2, 9.7, 51.2]
    sd.qw.REGION["basemap_maxzoom"] = 13
    check("basemap: national box and zoom from the region", sd.basemap_box() == ("-5.3000,41.2000,9.7000,51.2000", 13), sd.basemap_box())
    sd.qw.REGION["basemap_bbox"] = [9.7, 41.2, -5.3, 51.2]
    try:
        sd.basemap_box()
        bad = False
    except SystemExit:
        bad = True
    check("basemap: a reversed box is refused", bad)
finally:
    sd.qw.REGION.clear()
    sd.qw.REGION.update(region0)
    sd.qw.CACHE = cache0
    shutil.rmtree(tmp)
print("ALL PASS" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
