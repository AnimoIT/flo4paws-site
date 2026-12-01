#!/bin/bash
# qw_fr_regions.sh BASE (S392): step 1 of the monthly France run (read-only, about 2 min).
# Which of Geofabrik's France regions overlap the core grid tiles (QW_GRID, from qw_grid.py; ruling
# Q-F6), the dated snapshots each region's folder lists, the newest snapshot ALL of them have, and
# that snapshot's file sizes (HEAD requests, 2 s apart). Downloads only Geofabrik's index.
# Writes BASE/logs/regions.txt (id url per line, for qw_fr_month.sh) and BASE/logs/regions.log.
# Measured S392 (30 Nov 2026): 27 France children, 22 selected, 244/244 tiles covered, snapshot 261129.
set -u
S=${1:?usage: qw_fr_regions.sh BASE}
G=${QW_GRID:-/home/quietwalks/s391/grid/grid.json}
mkdir -p "$S/logs" && cd "$S" || exit 1
exec > logs/regions.log 2>&1
echo "grid $G ($(sha256sum "$G" | cut -c1-16))"
echo "start $(date -u +%FT%TZ)"

echo "== 1. index"
curl -fsS https://download.geofabrik.de/index-v1.json -o logs/geofabrik_index_geom.json || { echo "index download failed"; exit 1; }
ls -l logs/geofabrik_index_geom.json

echo "== 2. France children whose outline box overlaps a core grid tile (+5 km)"
python3 - "$G" logs/geofabrik_index_geom.json > logs/regions.txt 2> logs/regions_select.txt << 'PYIN'
import json, math, sys
grid = json.load(open(sys.argv[1]))
tiles = sorted((t["x"], t["y"]) for t in grid["tiles"] if t["z"] == 9 and t["core_depts"])
def tb(x, y, z=9):
    n2 = 2 ** z
    w, e = x / n2 * 360 - 180, (x + 1) / n2 * 360 - 180
    n = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n2))))
    s = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (y + 1) / n2))))
    return s, w, n, e
pad = 5000                                      # 3 km raster margin + slack, as S390 R8
boxes = []
for x, y in tiles:
    s, w, n, e = tb(x, y)
    dlat, dlon = pad / 110540.0, pad / (111320.0 * math.cos(math.radians((s + n) / 2)))
    boxes.append((s - dlat, w - dlon, n + dlat, e + dlon))
def coords(g):
    if g["type"] == "Polygon":
        for r in g["coordinates"]:
            yield from r
    elif g["type"] == "MultiPolygon":
        for p in g["coordinates"]:
            for r in p:
                yield from r
idx = json.load(open(sys.argv[2]))
kids = sorted((f for f in idx["features"] if f["properties"].get("parent") == "france"),
              key=lambda f: f["properties"]["id"])
covered, sel = set(), 0
for f in kids:
    p = f["properties"]
    if not f.get("geometry"):
        print(f"{p['id']}: no geometry - not selected", file=sys.stderr)
        continue
    pts = list(coords(f["geometry"]))
    lo = [c[0] for c in pts]; la = [c[1] for c in pts]
    s, w, n, e = min(la), min(lo), max(la), max(lo)
    hit = [i for i, b in enumerate(boxes) if s <= b[2] and n >= b[0] and w <= b[3] and e >= b[1]]
    print(f"{p['id']:28s} box {s:7.2f},{w:7.2f},{n:7.2f},{e:7.2f}  grid tiles {len(hit):3d}  {p['urls']['pbf']}",
          file=sys.stderr)
    if hit:
        sel += 1
        covered.update(hit)
        print(p["id"], p["urls"]["pbf"])
print(f"france children {len(kids)}, selected {sel}, core grid tiles covered {len(covered)} of {len(tiles)}",
      file=sys.stderr)
if len(covered) != len(tiles):
    print("UNCOVERED: " + " ".join(f"9_{tiles[i][0]}_{tiles[i][1]}" for i in range(len(tiles)) if i not in covered),
          file=sys.stderr)
    sys.exit(1)
PYIN
RC=$?
cat logs/regions_select.txt
[ $RC -eq 0 ] && [ -s logs/regions.txt ] || { echo "selection failed (rc $RC)"; exit 1; }
NREG=$(wc -l < logs/regions.txt)

echo "== 3. dated snapshots per region folder (2 s apart)"
: > logs/regions_dates.txt
while read -r id url; do
  sleep 2
  L=$(curl -fsS "${url%/*}/") || { echo "listing failed: $id ${url%/*}/"; continue; }
  echo "$L" | grep -oE "${id}-[0-9]{6}\.osm\.pbf" | sed -E "s/.*-([0-9]{6})\.osm\.pbf/\1/" | sort -u | sed "s/^/$id /" >> logs/regions_dates.txt
  echo "$id (${url%/*}/): $(grep -c "^$id " logs/regions_dates.txt) dated files, newest $(grep "^$id " logs/regions_dates.txt | awk '{print $2}' | sort | tail -n 1)"
done < logs/regions.txt
echo "dates seen (count of regions having each):"
awk '{print $2}' logs/regions_dates.txt | sort | uniq -c
D=$(awk '{print $2}' logs/regions_dates.txt | sort | uniq -c | awk -v n=$NREG '$1 == n {print $2}' | sort | tail -n 1)
[ -n "$D" ] || { echo "no dated snapshot common to all $NREG regions"; exit 1; }
echo "common snapshot date: $D ($NREG regions)"

echo "== 4. sizes of the $D files (HEAD, 2 s apart)"
TOT=0
while read -r id url; do
  sleep 2
  B=$(curl -fsSI "${url%/*}/$id-$D.osm.pbf" | tr -d '\r' | awk 'tolower($1) == "content-length:" {print $2}' | tail -n 1)
  echo "$id-$D.osm.pbf ${B:-?} bytes"
  TOT=$(( TOT + ${B:-0} ))
done < logs/regions.txt
echo "total $TOT bytes ($(( TOT / 1000000 )) MB)"
df -h / | tail -n 1
echo "done $(date -u +%FT%TZ)"
