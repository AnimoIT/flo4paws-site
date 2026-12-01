#!/bin/bash
# qw_fr_month.sh BASE YYMMDD (S392): step 2 of the monthly France run, the OSM half. Run as quietwalks
# in a detached systemd unit with MemoryMax=3G (qw_pbf peaked at 2.22 GB nationally, S392).
#  0. the two engine copies for qw_fr_engine.sh (BASE/engine_w1, engine_w2: quietwalks_tiles.py as
#     quietwalks.py + regions/fr.json, from this folder); shas of everything used go to the log
#  1. Geofabrik's regions (BASE/logs/regions.txt from qw_fr_regions.sh) at snapshot YYMMDD, md5 + header
#  2. qw_pbf.py tiles --tiles QW_GRID --use core --roads: only the grid tiles (S391-F3), with the
#     planner's minor roads (S392 ruling): 81 OSM cache files per tile
#  3. written tiles vs the grid; 81 OSM files per tile
#  4. each tile's yearly layer files (QW_YEARLY/<t>/cache/rpg_*, wfs_*: 38, from qw_layers.py tiles)
#     copied into its monthly cache (ruling Q-F3): 119 files per tile
# Writes only under BASE (pbf/, tiles_m/, engine_w*/, logs/); QW_YEARLY is only read.
# Measured S392 (30 Nov 2026, no roads): downloads 39 min (Geofabrik slow; 9 min at S390's rate), qw_pbf
# 52 min / 2.22 GB, 244 tiles, copy 32 s; R6: --roads adds +5% time and about +24% cache (+2 GB).
set -u
HERE=$(dirname "$(readlink -f "$0")")
S=${1:?usage: qw_fr_month.sh BASE YYMMDD}
D=${2:-}
G=${QW_GRID:-/home/quietwalks/s391/grid/grid.json}
Y=${QW_YEARLY:-/home/quietwalks/s391/tiles_fr}
PY=${QW_PYOSMIUM:-/home/quietwalks/s389/py}
T=$S/tiles_m
cd "$S" || exit 1
mkdir -p logs
exec > logs/month.log 2>&1
echo "start $(date -u +%FT%TZ) snapshot ${D:-?}"
[[ "$D" =~ ^[0-9]{6}$ ]] || { echo "usage: qw_fr_month.sh BASE YYMMDD"; exit 1; }
[ -s logs/regions.txt ] || { echo "no logs/regions.txt: run qw_fr_regions.sh first"; exit 1; }
NREG=$(wc -l < logs/regions.txt)

echo "== 0. files used, engine copies"
sha256sum "$HERE/qw_pbf.py" "$HERE/quietwalks_tiles.py" "$HERE/regions/fr.json" "$G" || exit 1
echo "regions: $NREG; yearly tiles: $(ls -d "$Y"/9_* | wc -l) in $Y"
[ -e "$T" ] && { echo "$T exists already - not overwriting"; exit 1; }
for w in engine_w1 engine_w2; do
  mkdir -p $w/regions $w/out
  cp "$HERE/quietwalks_tiles.py" $w/quietwalks.py
  cp "$HERE/regions/fr.json" $w/regions/fr.json
done

echo "== 1. downloads ($D)"
mkdir -p pbf
LIST=""
t0=$(date +%s)
while read -r id url; do
  f=pbf/$id-$D.osm.pbf
  sleep 2
  curl -fL -sS --retry 3 -o "$f" "${url%/*}/$id-$D.osm.pbf" && curl -fL -sS --retry 3 -o "$f.md5" "${url%/*}/$id-$D.osm.pbf.md5" || { echo "download failed $id"; exit 1; }
  [ "$(cut -d' ' -f1 "$f.md5")" = "$(md5sum "$f" | cut -d' ' -f1)" ] || { echo "md5 MISMATCH $id"; exit 1; }
  echo "$id: $(stat -c %s "$f") bytes, md5 OK, $(PYTHONPATH=$PY python3 "$HERE/qw_pbf.py" header "$f")"
  LIST="$LIST,$S/$f"
done < logs/regions.txt
LIST=${LIST#,}
echo "downloads: $(( $(date +%s) - t0 )) s, $(du -cm pbf/*.osm.pbf | tail -n 1 | cut -f1) MiB, $(ls pbf/*.osm.pbf | wc -l) files"

echo "== 2. qw_pbf tiles --tiles (core) --roads"
rm -rf idx; mkdir -p idx
/usr/bin/time -v nice -n 19 env PYTHONPATH=$PY python3 "$HERE/qw_pbf.py" tiles "$LIST" engine_w1/regions/fr.json "$T" \
  --zoom 9 --margin 3000 --tiles "$G" --use core --roads --storage sparse_file_array,$S/idx/month.nodes > logs/month_pbf.log 2>&1
RC=$?
grep -E "qw_pbf|tiles from|file |node index|pass [123]|duplicates|wrote|without paths|done in|Elapsed|Maximum resident|Exit status" logs/month_pbf.log
rm -rf idx
[ $RC -eq 0 ] || { echo "qw_pbf failed (rc $RC)"; exit 1; }
du -sh "$T"

echo "== 3. written tiles vs the grid"
python3 - "$G" "$T" "$Y" << 'PYIN' || { echo "tile check failed"; exit 1; }
import json, os, sys
g = json.load(open(sys.argv[1]))
core = {f"9_{t['x']}_{t['y']}" for t in g["tiles"] if t["z"] == 9 and t["core_depts"]}
got = {d for d in os.listdir(sys.argv[2]) if d.startswith("9_")}
yearly = {d for d in os.listdir(sys.argv[3]) if d.startswith("9_")}
osm = ("paths", "features", "cycleroutes", "walkroutes", "bangs", "honeypots", "trailheads", "landcover", "roads")
bad = [d for d in sorted(got) if sorted(os.listdir(os.path.join(sys.argv[2], d, "cache")))
       != sorted(f"{q}_{k}.json" for q in osm for k in range(9))]
print(f"grid core {len(core)}, written {len(got)}, yearly folders {len(yearly)}; "
      f"not written {len(core - got)}: {' '.join(sorted(core - got))}; outside the grid {len(got - core)}: {' '.join(sorted(got - core))}; "
      f"written without a yearly folder {len(got - yearly)}; tiles without the 81 OSM files {len(bad)}: {' '.join(bad[:10])}")
sys.exit(1 if (got - core or got - yearly or bad or not got) else 0)
PYIN

echo "== 4. yearly layer files into each monthly cache"
t0=$(date +%s); n=0
for d in "$T"/9_*; do
  k=${d##*/}
  [ "$(ls "$Y/$k/cache" | grep -cE '^(rpg|wfs)_.*\.json$')" = 38 ] || { echo "$k: yearly cache does not hold 38 layer files"; exit 1; }
  ls "$d/cache" | grep -qE '^(rpg|wfs)_' && { echo "$k: monthly cache already holds layer files"; exit 1; }
  cp -p "$Y/$k/cache"/rpg_*.json "$Y/$k/cache"/wfs_*.json "$d/cache/" || { echo "$k: copy failed"; exit 1; }
  [ "$(ls "$d/cache" | wc -l)" = 119 ] || { echo "$k: $(ls "$d/cache" | wc -l) cache files, not 119"; exit 1; }
  a=$(cd "$Y/$k/cache" && ls -l rpg_*.json wfs_*.json | awk '{print $5, $9}' | sha256sum)
  b=$(cd "$d/cache" && ls -l rpg_*.json wfs_*.json | awk '{print $5, $9}' | sha256sum)
  [ "$a" = "$b" ] || { echo "$k: copied layer files differ from the yearly ones in name or size"; exit 1; }
  n=$((n + 1))
done
echo "layer files copied into $n tiles in $(( $(date +%s) - t0 )) s"
du -sh "$T" pbf
df -h / | tail -n 1
echo "done $(date -u +%FT%TZ)"
touch logs/month.done
