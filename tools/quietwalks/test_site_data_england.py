#!/usr/bin/env python3
"""S403: qw_site_data.py postcodes and placenames with postcodes_scope "england", without the network.

    python3 test_site_data_england.py

England scope keeps every English postcode (Code-Point Open Country_code E92000001) and every English
place name (OS Open Names COUNTRY England), with no radius cut; the circle build (no scope) is unchanged.
Exit 0 = all pass.
"""
import io
import json
import os
import shutil
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["QW_REGION"] = "uk"
sys.argv = sys.argv[:1]
import qw_site_data as sd  # noqa: E402

fails = []


def check(name, ok, info=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else "  " + str(info)[:600]))
    if not ok:
        fails.append(name)


# Code-Point Open rows: postcode, quality, E, N, country, ...
CPO = [("NG13 8AA", 10, 470500, 339500, "E92000001"),     # Bingham: in the circle, England
       ("TR1 1AA", 10, 182000, 44800, "E92000001"),       # Truro: England, far outside the circle
       ("CF10 1AA", 10, 318000, 176000, "W92000004"),     # Cardiff: Wales
       ("EH1 1AA", 10, 325800, 673800, "S92000003"),      # Edinburgh: Scotland
       ("XX1 1XX", 10, 0, 0, "E92000001")]                # no coordinates
cols = sd.OPN_COLS


def opn(name, local, e, n, country):
    r = {c: "" for c in cols}
    r.update(NAME1=name, LOCAL_TYPE=local, GEOMETRY_X=str(e), GEOMETRY_Y=str(n), COUNTY_UNITARY="County",
             MBR_XMIN=str(e - 1000), MBR_YMIN=str(n - 1000), MBR_XMAX=str(e + 1000), MBR_YMAX=str(n + 1000),
             COUNTRY=country)
    return ",".join(r[c] for c in cols)


OPN = [opn("Bingham", "Town", 470500, 339500, "England"), opn("Truro", "City", 182000, 44800, "England"),
       opn("Cardiff", "City", 318000, 176000, "Wales")]
OPN += [opn(f"Village{i}", "Village", 400000 + i * 3000, 300000, "England") for i in range(60)]

tmp = tempfile.mkdtemp()
region0, cache0 = dict(sd.qw.REGION), sd.qw.CACHE
try:
    sd.qw.CACHE = os.path.join(tmp, "cache")
    os.makedirs(sd.qw.CACHE)
    with zipfile.ZipFile(os.path.join(sd.qw.CACHE, "codepo_gb.zip"), "w") as z:
        z.writestr("Data/CSV/all.csv", "\n".join(",".join(map(str, r)) for r in CPO) + "\n")
    with zipfile.ZipFile(os.path.join(sd.qw.CACHE, "opname_csv_gb.zip"), "w") as z:
        z.writestr("Doc/OS_Open_Names_Header.csv", ",".join(cols) + "\n")
        z.writestr("Data/SK00.csv", "\n".join(OPN) + "\n")

    def run(scope):
        sd.qw.REGION = dict(region0)
        if scope:
            sd.qw.REGION["postcodes_scope"] = scope
        out = os.path.join(tmp, f"out_{scope}")
        os.makedirs(out)
        sd.build_postcodes(out)
        pcs = {pc for f in os.listdir(os.path.join(out, "postcodes")) if f.endswith(".json") and not f.startswith("_")
               for pc in json.load(open(os.path.join(out, "postcodes", f)))}
        try:
            sd.build_placenames(out)
            names = {p[0] for p in json.load(open(os.path.join(out, "postcodes", "_places.json")))["places"]}
        except SystemExit as e:
            names = f"exit {e}"
        return pcs, names

    pcs, names = run("england")
    check("england: English postcodes in, wherever they are", pcs == {"NG138AA", "TR11AA"}, pcs)
    check("england: place names in England only, no radius cut", isinstance(names, set) and
          {"Bingham", "Truro"} <= names and "Cardiff" not in names and len(names) == 62, names)
    pcs, names = run(None)
    check("circle (no scope): only Bingham's postcode", pcs == {"NG138AA"}, pcs)
    check("circle (no scope): Truro and Cardiff out", isinstance(names, str) or ("Truro" not in names and "Cardiff" not in names), names)
    sd.qw.REGION = dict(region0, postcodes_scope="wales")
    try:
        sd.england_scope()
        check("a bad scope is refused", False)
    except SystemExit:
        check("a bad scope is refused", True)
finally:
    sd.qw.REGION, sd.qw.CACHE = region0, cache0
    shutil.rmtree(tmp)
print("ALL PASS" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
