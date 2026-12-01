#!/usr/bin/env python3
"""S394 F1: finder tile mode, end to end on made-up tiles.
Tiles -> qw_fr_national.py dedupe/index/gate -> harness fixture -> finder.js in jsdom.
Run from tools/quietwalks/finder_test (jsdom installed as for harness.js):
    python3 -I test_tiles.py [FINDER_JS [NATIONAL_PY [PAGE_HTML]]]
Defaults: the repo's build/walks/finder/finder.js, ../qw_fr_national.py and
build/walks/quiet-walk-finder/index.html. Prints PASS/FAIL per check; exit 0 when all pass."""
import json, os, shutil, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
ARGS = sys.argv[1:] + [None] * 3
FINDER = os.path.abspath(ARGS[0] or os.path.join(ROOT, "build", "walks", "finder", "finder.js"))
TOOL = os.path.abspath(ARGS[1] or os.path.join(HERE, "..", "qw_fr_national.py"))
PAGE = os.path.abspath(ARGS[2] or os.path.join(ROOT, "build", "walks", "quiet-walk-finder", "index.html"))
fails = []


def check(name, ok, info=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else "  " + str(info)[:900]))
    if not ok:
        fails.append(name)


def delta(ids):
    out, prev = [], 0
    for i in sorted(ids):
        out.append(i - prev)
        prev = i
    return out


TILES = {   # key: core [S, W, N, E]
    "9_258_180": [47.0, 1.40625, 47.5, 2.109375],
    "9_259_180": [47.0, 2.109375, 47.5, 2.8125],
    "9_258_181": [46.5, 1.40625, 47.0, 2.109375],
}


def row(i, lon, lat):   # quiet path (all triggers 0), 1,000 m
    return [i, 0, 0, 0, 0, 0, 1000, "footway", [[lon, lat], [round(lon + 0.005, 5), lat]]]


def write(root, key, chunks, starts):
    v1 = os.path.join(root, key, "v1")
    os.makedirs(os.path.join(v1, "chunks"))
    json.dump({"z": 9, "core": TILES[key], "pbf_timestamp": "2026-11-29T21:21:19Z"}, open(os.path.join(root, key, "tile.json"), "w"))
    idx = {"format": 2, "built": "2026-11-30", "start_radius_m": 1500, "chunks": {}}
    base = 0
    for k, rows in chunks.items():
        json.dump(rows, open(os.path.join(v1, "chunks", k + ".json"), "w"))
        lons = [c[0] for r in rows for c in r[8]]
        lats = [c[1] for r in rows for c in r[8]]
        idx["chunks"][k] = {"bbox": [min(lons), min(lats), max(lons), max(lats)], "base": base, "count": len(rows)}
        base += len(rows)
    json.dump(idx, open(os.path.join(v1, "index.json"), "w"))
    json.dump([[la, lo, n, f, delta(ids)] for la, lo, n, f, ids in starts], open(os.path.join(v1, "starts.json"), "w"), separators=(",", ":"))
    json.dump({}, open(os.path.join(v1, "forests.json"), "w"))


tmp = tempfile.mkdtemp()
try:
    src = os.path.join(tmp, "tiles_m")
    write(src, "9_258_180",
          {"0_0": [row(101, 2.095, 47.25), row(102, 2.1, 47.252)],
           "1_0": [row(103, 1.50, 47.25), row(104, 1.505, 47.252), row(105, 1.51, 47.254)]},
          [(47.25, 2.10, "Edge start", [], [101, 102, 201, 202]),        # 2 paths here, 2 in the east tile
           (47.25, 1.50, "West start", ["big"], [103, 104, 105])])
    write(src, "9_259_180",
          {"0_0": [row(201, 2.115, 47.25), row(202, 2.12, 47.252), row(203, 2.125, 47.26), row(204, 2.13, 47.262)],
           "5_0": [row(297, 2.74, 47.25), row(298, 2.745, 47.25), row(299, 2.75, 47.25)]},
          [(47.25, 2.75, "Far east start", [], [297, 298, 299]),
           (47.262, 2.13, "B side start", ["reserve"], [202, 203, 204])])
    write(src, "9_258_181", {"0_0": [row(301, 1.75, 46.75), row(302, 1.755, 46.75), row(303, 1.76, 46.75)]},
          [(46.75, 1.75, "South start", [], [301, 302, 303])])
    grid = os.path.join(tmp, "grid.json")
    json.dump({"zoom": 9, "core_count": 3, "tiles": [{"z": 9, "x": int(k.split("_")[1]), "y": int(k.split("_")[2]), "core_depts": ["71"]} for k in TILES]}, open(grid, "w"))
    dst = os.path.join(tmp, "fr_v1")
    for args in (["dedupe", src, dst], ["index", dst], ["gate", dst, grid]):
        r = subprocess.run([sys.executable, "-I", TOOL, *args], capture_output=True, text=True)
        check("tool " + args[0], r.returncode == 0, r.stdout + r.stderr)
    T = json.load(open(os.path.join(dst, "tiles.json")))

    # harness fixture (S396): every file of the national tree as published, /qw/fr/v1/<tile>/<v>/<file>
    files = {"/qw/fr/v1/tiles.json": T}
    for t, e in T["tiles"].items():
        for dp, dn, fn in os.walk(os.path.join(dst, t, "v1")):
            for f in fn:
                rel = os.path.relpath(os.path.join(dp, f), os.path.join(dst, t, "v1")).replace(os.sep, "/")
                files[f"/qw/fr/v1/{t}/{e['v']}/{rel}"] = json.load(open(os.path.join(dp, f)))
    del files["/qw/fr/v1/9_258_181/" + T["tiles"]["9_258_181"]["v"] + "/starts.json"]   # a failing tile
    files["/walks/finder-data/postcodes/AB1.json"] = {"AB11AA": [47.25, 2.09], "AB12BB": [47.25, 1.52],
                                                      "AB13CC": [45.0, 1.0], "AB14DD": [46.75, 1.75],
                                                      "AB15EE": [47.26, 1.98]}
    files["/walks/finder/basemap-style.json"] = {"version": 8, "sources": {"protomaps": {"type": "vector", "url": "x"}}, "layers": []}
    scen = [["search", "AB1 1AA"], ["pathclick", 0], ["search", "AB1 2BB"], ["search", "AB1 3CC"],
            ["search", "AB1 4DD"], ["search", "AB1 4DD"], ["search", "AB1 1AA"]]
    fx = os.path.join(tmp, "fx.json")
    json.dump({"files": files, "scenario": scen, "geo": [47.25, 2.09]}, open(fx, "w"))
    cfg = os.path.join(tmp, "cfg.js")
    open(cfg, "w").write("""window.QWF = { tiles: "/qw/fr/v1/tiles.json", data: "/qw/fr/v1/",
  text: { notCovered: function (d) { return "Not covered: " + Object.keys(d.tiles).length + " tiles"; } },
  tileLoaded: function (t, url, v) { return fetch(url + "forests.json").then(function (r) { return r.ok ? r.json() : {}; }); },
  pointSet: function (pt, label) { fetch("/pointset/" + encodeURIComponent(label)).catch(function () {}); } };""")
    def harness(scenario):
        json.dump({"files": files, "scenario": scenario, "geo": [47.25, 2.09]}, open(fx, "w"))
        r = subprocess.run(["node", os.path.join(HERE, "harness.js"), PAGE, FINDER, fx, cfg],
                           capture_output=True, text=True, cwd=HERE)
        try:
            out = json.loads(r.stdout)
        except ValueError:
            out = []
        check("harness ran (%d steps)" % len(scenario), r.returncode == 0 and len(out) == len(scenario) + 1, r.stderr[-400:])
        return out
    snaps = harness(scen)
    if not snaps:
        print("1+ FAILED: harness produced no record"); sys.exit(1)
    allf = lambda s: [l[1] for l in s["log"] if l[0] == "fetch"]
    fetched = lambda s: [u for u in allf(s) if not u.startswith("/pointset/")]
    v = {t: e["v"] for t, e in T["tiles"].items()}

    s0 = snaps[0]
    check("loads tiles.json only at start", fetched(s0) == ["/qw/fr/v1/tiles.json", "/walks/finder/basemap-style.json"], fetched(s0))
    check("attribution shows built date", "Data updated 2026-11-30." in (s0["attrib"] or ""), s0["attrib"])

    s1 = snaps[1]   # near the A|B edge
    want = {"/walks/finder-data/postcodes/AB1.json",
            "/qw/fr/v1/9_258_180/" + v["9_258_180"] + "/index.json", "/qw/fr/v1/9_258_180/" + v["9_258_180"] + "/starts.json",
            "/qw/fr/v1/9_258_180/" + v["9_258_180"] + "/forests.json",
            "/qw/fr/v1/9_259_180/" + v["9_259_180"] + "/index.json", "/qw/fr/v1/9_259_180/" + v["9_259_180"] + "/starts.json",
            "/qw/fr/v1/9_259_180/" + v["9_259_180"] + "/forests.json",
            "/qw/fr/v1/9_258_180/" + v["9_258_180"] + "/chunks/0_0.json", "/qw/fr/v1/9_259_180/" + v["9_259_180"] + "/chunks/0_0.json"}
    check("edge search loads both tiles, near chunks only, versioned", set(fetched(s1)) == want, sorted(set(fetched(s1)) ^ want))
    check("edge start listed with paths from both tiles (2.5 miles)", "Edge start" in (s1["list"] or "") and "2.5 miles of quieter path" in s1["list"]
          and "West start" not in s1["list"] and "Far east start" not in s1["list"], s1["list"])
    check("status showing", s1["status"][0].startswith("Showing quieter paths"), s1["status"])
    check("pointSet called once for a covered search (S396)", allf(s1).count("/pointset/AB1%201AA") == 1, allf(s1))
    sd = [l for l in s1["log"] if l[0] == "setData"]
    check("paths drawn from both tiles (6)", sd and sd[-1][2] == 6, sd)

    s2 = snaps[2]   # path popup
    pops = [l for l in s2["log"] if l[0] == "popup"]
    check("path popup works with way-id rows", pops and "Score 100" in pops[0][2], pops)

    s3 = snaps[3]   # far west of tile A
    want3 = {"/qw/fr/v1/9_258_180/" + v["9_258_180"] + "/chunks/1_0.json"}
    got3 = set(fetched(s3)) - {"/walks/finder-data/postcodes/AB1.json"}
    check("west search: only the new chunk, no tile refetch", got3 == want3, sorted(got3))
    check("west start listed, big flag shown", "West start" in (s3["list"] or "") and "Large or busy car park" in s3["list"]
          and "Edge start" not in s3["list"], s3["list"])

    s4 = snaps[4]   # outside every tile
    check("not covered off the grid", s4["status"] == ["Not covered: 3 tiles", "qwf-status err"], s4["status"])
    check("not-covered event", any(l[0] == "gtag" and l[2] == "qwf_not_covered" for l in s4["log"]), s4["log"])
    check("pointSet not called off the grid (S396)", not [u for u in allf(s4) if u.startswith("/pointset/")], allf(s4))

    s5, s6 = snaps[5], snaps[6]   # tile with a missing starts.json, twice
    check("failed tile -> data failed", s5["status"][0].startswith("Sorry, the walk data didn't load"), s5["status"])
    st5 = "/qw/fr/v1/9_258_181/" + v["9_258_181"] + "/starts.json"
    check("failed tile retried on the next search", st5 in fetched(s5) and st5 in fetched(s6), [fetched(s5), fetched(s6)])
    check("no chunks fetched for a failed tile", not any("9_258_181/chunks" in u for u in fetched(s5) + fetched(s6)))

    s7 = snaps[7]   # back to the edge: everything cached
    got7 = set(fetched(s7)) - {"/walks/finder-data/postcodes/AB1.json"}
    check("repeat search: no refetch", not got7, sorted(got7))
    check("repeat search: same result", "Edge start" in (s7["list"] or "") and "2.5 miles" in s7["list"], s7["list"])
    every = [u for sn in snaps for u in fetched(sn)]
    check("no ?v= query and no unversioned tile URL (S396)",
          not [u for u in every if "?v=" in u or (u.startswith("/qw/fr/v1/9_") and u.split("/")[5] not in v.values())], every)

    # a fresh visitor 10 km inside tile A: the east tile is beyond COVER_KM but within the search radius
    q = harness([["search", "AB1 5EE"]])
    if q:
        f1 = fetched(q[1])
        check("10 km from the edge: neighbour tile loaded", "/qw/fr/v1/9_259_180/" + v["9_259_180"] + "/starts.json" in f1, f1)
        check("10 km from the edge: neighbour's start listed", "B side start" in (q[1]["list"] or "") and
              "Nature reserve nearby" in q[1]["list"], q[1]["list"])

    # S398: "Search this area"
    a = harness([["pan", 47.25, 2.30, 7], ["pan", 47.25, 2.30, 10], ["area"], ["pan", 47.26, 2.32, 12],
                 ["pan", 47.25, 2.75, 12], ["area"], ["pan", 47.25, 2.75, 8], ["search", "AB1 1AA"],
                 ["pan", 45.0, 1.0, 10], ["area"], ["show", 0], ["area"]])
    if a:
        shown = lambda sn: sn.get("area", ["missing"])[0]
        gt = lambda sn, ev: [l[3] for l in sn["log"] if l[0] == "gtag" and l[2] == ev]
        home = lambda sn: [m[3] for m in sn["markers"] if m[1] == "qwf-home"]
        check("area: button made, hidden at the opening view", a[0].get("area", [None])[:3] == ["hidden", "Search this area", "qwf-mapwrap"], a[0].get("area"))
        check("area: hidden when zoomed out (7)", shown(a[1]) == "hidden", a[1].get("area"))
        check("area: shown after the visitor's own move, no search yet", shown(a[2]) == "shown", a[2].get("area"))
        s3 = a[3]; c3 = s3["area"][4]
        check("area: tap searches the map centre", s3["status"][0] == "Showing quieter paths and start points near this area."
              and "Edge start" in s3["list"] and "B side start" in s3["list"] and "Far east start" not in s3["list"], [s3["status"], s3["list"]])
        check("area: method area, pointSet with the area label", gt(s3, "qwf_search") == [{"method": "area"}]
              and "/pointset/this%20area" in allf(s3), [gt(s3, "qwf_search"), allf(s3)])
        check("area: centre dot titled Search centre", home(s3) == ["Search centre"], home(s3))
        check("area: finder's own fitBounds moved the map >3 km, button stays hidden",
              shown(s3) == "hidden" and abs(c3["lng"] - 2.30) * 75.6 > 3 and any(l[0] == "fitBounds" for l in s3["log"]), s3["area"])
        check("area: small pan (<3 km) keeps it hidden", shown(a[4]) == "hidden", a[4].get("area"))
        check("area: pan >3 km shows it", shown(a[5]) == "shown", a[5].get("area"))
        f6 = fetched(a[6])
        check("area: second area search fetches only its new chunk", f6 == ["/qw/fr/v1/9_259_180/" + v["9_259_180"] + "/chunks/5_0.json"], f6)
        check("area: second area search lists the far east start", "Far east start" in (a[6]["list"] or ""), a[6]["list"])
        check("area: hidden after zooming out below 9", shown(a[7]) == "hidden", a[7].get("area"))
        check("area: typed search puts the dot back to You", home(a[8]) == ["You"] and shown(a[8]) == "hidden", [home(a[8]), a[8].get("area")])
        check("area: shown over the sea", shown(a[9]) == "shown", a[9].get("area"))
        check("area: sea -> not covered, method area", a[10]["status"] == ["Not covered: 3 tiles", "qwf-status err"]
              and gt(a[10], "qwf_not_covered") == [{"method": "area"}] and shown(a[10]) == "hidden", [a[10]["status"], a[10]["log"]])
        check("area: Show on map (flyTo) leaves it hidden", any(l[0] == "flyTo" for l in a[11]["log"]) and shown(a[11]) == "hidden", a[11].get("area"))
        check("area: a hidden button can't be tapped", any(l[0] == "noAreaButton" for l in a[12]["log"])
              and not gt(a[12], "qwf_search"), a[12]["log"])

    # S398: the UK circle page has no button and its record is unchanged
    ukfx = os.path.join(tmp, "uk_fx.json")
    subprocess.run([sys.executable, "-I", os.path.join(HERE, "make_uk_fixture.py"), ukfx], capture_output=True, check=True)
    r = subprocess.run(["node", os.path.join(HERE, "harness.js"), PAGE, FINDER, ukfx], capture_output=True, cwd=HERE)
    want_sha = [l.split()[1] for l in open(os.path.join(HERE, "README.md")) if l.startswith("UK_RECORD_SHA256:")][0]
    import hashlib
    check("UK circle record unchanged (no button)", r.returncode == 0 and hashlib.sha256(r.stdout).hexdigest() == want_sha
          and b'"area"' not in r.stdout, hashlib.sha256(r.stdout).hexdigest())
finally:
    shutil.rmtree(tmp)
print("ALL PASS" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
