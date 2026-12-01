#!/bin/bash
# qw_fr_engine.sh BASE w1|w2|sum (S392): step 3 of the monthly France run, the tile-mode engine over
# BASE/tiles_m (made by qw_fr_month.sh), two workers (ruling Q-F1).
#   w1 | w2   one worker (run as quietwalks in its own unit, MemoryMax=2500M: S392-F1, Paris used
#                        1,912 MB of 2G): every other tile
#                        of the sorted list (w1 the even places, w2 the odd), engine --offline from its
#                        own copy (engine_w1 / engine_w2), timed with /usr/bin/time -v; 15 min cap per tile.
#                        A tile whose build.log already ends "Exit status: 0" with v1/index.json is skipped,
#                        so a rerun only redoes failed tiles.
#   sum       the summary over all tiles (read-only): time, RSS, output, starts, and the gates:
#                        exit 0, "missing cache" 0, network lines 0, v1/index.json present.
# Writes only under BASE/tiles_m/<t>/ (v1/, build.log) and BASE/logs/. Nothing live.
# Measured S392 (30 Nov 2026): 244 tiles in 61 min, mean 30 s, max 1,912 MB (Paris 9_259_176), 680.6 MB of
# finder data, 130,819 starts before the national dedupe, all gates passed.
set -u
S=${1:?usage: qw_fr_engine.sh BASE w1|w2|sum}
T=$S/tiles_m
W=${2:-}
cd "$S" || exit 1

if [ "$W" = sum ]; then
python3 - "$T" << 'PYIN'
import json, os, re, sys
T = sys.argv[1]
def du(p):
    return sum(os.path.getsize(os.path.join(a, f)) for a, _, fs in os.walk(p) for f in fs)
NET = re.compile(r"^\S+ (fetch \w+ tile|wfs \w+ tile|rpg tile|  wfs \w+ |  rpg |  overpass error|  crop map)", re.M)
rows, bad, tot = [], [], {"secs": 0.0, "v1": 0, "starts": 0, "core": 0, "rss": 0}
tiles = sorted(d for d in os.listdir(T) if d.startswith("9_"))
for k in tiles:
    d = os.path.join(T, k)
    lf = os.path.join(d, "build.log")
    if not os.path.exists(lf):
        bad.append((k, "not run"))
        continue
    log = open(lf, errors="replace").read()
    el = re.search(r"Elapsed \(wall clock\) time \(h:mm:ss or m:ss\): (\S+)", log)
    rss = re.search(r"Maximum resident set size \(kbytes\): (\d+)", log)
    ex = re.search(r"Exit status: (\d+)", log)
    m = re.search(r"tile mode: (\d+) core paths, (\d+) halo", log)
    st = re.search(r"exported .*?: (\d+) chunks, (\d+) start points", log)
    miss = log.count("missing cache")
    net = len(NET.findall(log))
    secs = 0.0
    if el:
        for part in el.group(1).split(":"):
            secs = secs * 60 + float(part)
    r = int(rss.group(1)) // 1024 if rss else 0
    v1 = du(os.path.join(d, "v1")) if os.path.isdir(os.path.join(d, "v1")) else 0
    code = ex.group(1) if ex else "?"
    sig = re.search(r"Command terminated by signal (\d+)", log)
    if sig:
        code = f"signal {sig.group(1)}"
    why = []
    if code != "0": why.append(f"exit {code}")
    if miss: why.append(f"missing cache {miss}")
    if net: why.append(f"network lines {net}")
    if not os.path.exists(os.path.join(d, "v1", "index.json")): why.append("no v1/index.json")
    if why:
        bad.append((k, ", ".join(why)))
    rows.append((k, int(m.group(1)) if m else 0, int(st.group(2)) if st else 0, secs, r, v1))
    tot["secs"] += secs; tot["v1"] += v1; tot["rss"] = max(tot["rss"], r)
    tot["starts"] += int(st.group(2)) if st else 0; tot["core"] += int(m.group(1)) if m else 0
rows.sort(key=lambda x: -x[4])
print("top 10 by RSS:   tile  core_paths starts secs rssMB v1_MB")
for r in rows[:10]:
    print("  %-10s %8d %6d %5.0f %5d %6.2f" % (r[0], r[1], r[2], r[3], r[4], r[5] / 1e6))
rows.sort(key=lambda x: -x[3])
print("top 5 by time:   " + ", ".join(f"{r[0]} {r[3]:.0f}s" for r in rows[:5]))
n = len(rows)
print(f"TOTAL {len(tiles)} tiles, {n} with a build.log: core paths {tot['core']}, starts {tot['starts']}, "
      f"engine {tot['secs']:.0f} s (mean {tot['secs'] / max(1, n):.0f} s), max RSS {tot['rss']} MB, v1 {tot['v1'] / 1e6:.1f} MB")
print(f"FAILED GATES {len(bad)}: " + "; ".join(f"{k} ({w})" for k, w in bad))
PYIN
exit 0
fi

[ "$W" = w1 ] || [ "$W" = w2 ] || { echo "usage: qw_fr_engine.sh BASE w1|w2|sum"; exit 1; }
exec > logs/engine_$W.log 2>&1
echo "start $W $(date -u +%FT%TZ)"
[ -f logs/month.done ] || { echo "qw_fr_month.sh has not finished (no logs/month.done)"; exit 1; }
sha256sum engine_$W/quietwalks.py engine_$W/regions/fr.json || exit 1
mapfile -t ALL < <(ls -d "$T"/9_* | sort)
[ "${#ALL[@]}" -gt 0 ] || { echo "no tiles"; exit 1; }
off=0; [ "$W" = w2 ] && off=1
n=0; ok=0; fail=0; skip=0; t0=$(date +%s)
for ((i = off; i < ${#ALL[@]}; i += 2)); do
  d=${ALL[$i]}; k=${d##*/}; n=$((n + 1))
  if [ -f "$d/build.log" ] && tail -n 3 "$d/build.log" | grep -q "Exit status: 0" && [ -f "$d/v1/index.json" ] \
     && ! grep -q "Command terminated by signal\|missing cache" "$d/build.log"; then
    skip=$((skip + 1)); continue
  fi
  [ "$(ls "$d/cache" | wc -l)" = 119 ] || { echo "$k: cache does not hold 119 files - skipped"; fail=$((fail + 1)); continue; }
  ( cd engine_$W && QW_TILE=$d/tile.json QW_CACHE=$d/cache /usr/bin/time -v timeout 900 nice -n 19 \
      python3 quietwalks.py --region fr --offline --export "$d/v1" ) > "$d/build.log" 2>&1
  rc=$(grep -oP "Exit status: \K\d+" "$d/build.log" | tail -n 1)
  sg=$(grep -oP "Command terminated by signal \K\d+" "$d/build.log" | tail -n 1)
  [ -n "$sg" ] && rc="signal$sg"
  if [ "${rc:-?}" = 0 ]; then ok=$((ok + 1)); else fail=$((fail + 1)); fi
  echo "$(date -u +%T) $k exit ${rc:-?} $(grep -oP 'Elapsed \(wall clock\) time \(h:mm:ss or m:ss\): \K\S+' "$d/build.log") $(( $(grep -oP 'Maximum resident set size \(kbytes\): \K\d+' "$d/build.log") / 1024 )) MB missing-cache $(grep -c 'missing cache' "$d/build.log")"
done
echo "$W: $n tiles, ok $ok, failed $fail, skipped (done before) $skip, $(( $(date +%s) - t0 )) s"
echo "done $W $(date -u +%FT%TZ)"
touch logs/engine_$W.done
