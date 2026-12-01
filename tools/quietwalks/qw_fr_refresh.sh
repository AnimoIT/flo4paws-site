#!/bin/bash
# qw_fr_refresh.sh [--no-publish] (S399): the monthly France refresh, end to end, on the pipeline server.
#
# Installed root-owned as /usr/local/sbin/qw-fr-refresh and run by root's cron (2nd Sunday 04:13 UTC,
# ruled S399). Root only orchestrates: every step runs as $QW_USER in its own transient unit with a
# memory cap (systemd-run --wait), so no code the pipeline user can edit ever runs as root, and the
# clean-up deletions run as that user too. The driver's own log is root-owned (/var/log/qw-fr/).
#
#   1. checks: root, lock, the home's tools/grid/yearly/pyosmium, PREV tiles.json, >= QW_MIN_FREE_GB free
#   2. qw_fr_regions.sh into runs/.new-<stamp> (Geofabrik's newest snapshot common to every region)
#   3. nothing new: if that snapshot is the one already published (PREV's pbf_timestamp), stop (exit 0)
#   4. runs/<YYMMDD>: qw_fr_month.sh (MemoryMax 3G)
#   5. qw_fr_engine.sh w1 + w2 in parallel (2500M each, S392-F1), one retry pass if a tile failed,
#      then sum: every tile must pass its gates ("FAILED GATES 0")
#   6. qw_fr_national.py dedupe -> index -> gate against PREV (2G); a gate refusal stops here (exit 3)
#   7. qw_fr_publish.py stage runs/<D>/fr_v1 -> pub/<D>, then push (rsync + qw-swap fr on the web box);
#      on success qw_fr_publish.py keeps the new tiles.json as PREV for next month
#   8. clean-up, only after a successful publish: this run's Geofabrik downloads, then every run and
#      pub folder except the newest QW_KEEP_RUNS published runs (ruled S399: 2)
# --no-publish stops after step 6 (and step 7's stage): nothing is pushed, nothing is deleted.
# Communes and the basemap are not part of the monthly run (S396 ruling): publish them by hand.
#
# Exit codes: 0 published (or nothing new), 1 failed, 2 refused before starting, 3 national gate refused.
# In every non-zero case the live site is unchanged. Alerting is by silence: qw_freshness.py --region fr
# pings the BetterStack heartbeat only while the live tiles.json is fresh.
#
# Settings (environment): QW_FR_HOME (/home/quietwalks/quietwalks-fr), QW_USER (quietwalks),
# QW_FR_TOOLS ($QW_FR_HOME/site/tools/quietwalks), QW_LOG_DIR (/var/log/qw-fr), QW_KEEP_RUNS (2),
# QW_MIN_FREE_GB (30). Tests only: QW_SYSTEMD_RUN (the systemd-run command), QW_TEST_NOT_ROOT=1.
set -u
H=${QW_FR_HOME:-/home/quietwalks/quietwalks-fr}
U=${QW_USER:-quietwalks}
TOOLS=${QW_FR_TOOLS:-$H/site/tools/quietwalks}
LOGD=${QW_LOG_DIR:-/var/log/qw-fr}
KEEP=${QW_KEEP_RUNS:-2}
MINFREE=${QW_MIN_FREE_GB:-30}
SR=${QW_SYSTEMD_RUN:-systemd-run}
PUBLISH=1
case "${1:-}" in
  "") ;;
  --no-publish) PUBLISH=0 ;;
  *) echo "usage: qw_fr_refresh.sh [--no-publish]"; exit 2 ;;
esac
UHOME=$(getent passwd "$U" | cut -d: -f6)
PREV=$TOOLS/data/fr/tiles.json
STAMP=$(date -u +%Y%m%dT%H%M%SZ)

[ "$(id -u)" = 0 ] || [ "${QW_TEST_NOT_ROOT:-}" = 1 ] || { echo "REFUSED: run as root (it starts each step as $U)"; exit 2; }
mkdir -p "$LOGD" || { echo "REFUSED: cannot create $LOGD"; exit 2; }
LOG=$LOGD/refresh-fr-$STAMP.log
exec >> "$LOG" 2>&1
exec 9> "$LOGD/.lock"
flock -n 9 || { echo "REFUSED $STAMP: another refresh holds $LOGD/.lock"; exit 2; }
echo "== qw_fr_refresh start $STAMP home $H user $U publish $PUBLISH keep $KEEP"

refuse() { echo "REFUSED: $*"; echo "== end $(date -u +%FT%TZ) exit 2"; exit 2; }
fail() { echo "FAILED: $*"; echo "== end $(date -u +%FT%TZ) exit ${2:-1}"; exit "${2:-1}"; }

# one step as $U, in its own unit with a memory cap; waits and returns the step's exit code
step() {
  local name=$1 mem=$2; shift 2
  echo "-- step $name (MemoryMax $mem) $(date -u +%T)"
  "$SR" --wait --collect --quiet --uid="$U" -E HOME="$UHOME" -E QW_GRID="$H/grid/grid.json" \
    -E QW_YEARLY="$H/yearly" -E QW_PYOSMIUM="$H/py" -p MemoryMax="$mem" -p WorkingDirectory="$H" \
    --unit="qw-fr-$STAMP-$name" -- "$@"
  local rc=$?
  echo "-- step $name rc $rc $(date -u +%T)"
  return $rc
}

# ---- 1. checks
for f in qw_fr_regions.sh qw_fr_month.sh qw_fr_engine.sh qw_fr_national.py qw_fr_publish.py regions/fr.json; do
  [ -f "$TOOLS/$f" ] || refuse "no $TOOLS/$f"
done
[ -f "$H/grid/grid.json" ] || refuse "no $H/grid/grid.json"
[ -d "$H/yearly" ] || refuse "no $H/yearly (yearly layer caches)"
[ -d "$H/py" ] || refuse "no $H/py (pyosmium)"
[ -s "$PREV" ] || refuse "no $PREV (the last published tiles.json, the gate's baseline)"
[ -d "$H/runs" ] && [ -d "$H/pub" ] || refuse "no $H/runs or $H/pub"
echo "tools $(runuser -u "$U" -- git -C "$TOOLS" rev-parse HEAD 2>/dev/null || echo '?') ($TOOLS)"   # as $U: root never runs git in the user's repo (S399-F1)
FREE=$(df -P -BG "$H" | awk 'NR == 2 {print int($4)}')
echo "free ${FREE}G (need ${MINFREE}G)"
[ "${FREE:-0}" -ge "$MINFREE" ] || refuse "only ${FREE}G free on $H, need ${MINFREE}G"
PD=$(python3 -c 'import json,sys; t=json.load(open(sys.argv[1]))["pbf_timestamp"]; print(t[2:4]+t[5:7]+t[8:10])' "$PREV") \
  || refuse "cannot read pbf_timestamp from $PREV"
echo "published snapshot $PD ($(sha256sum "$PREV" | cut -c1-16))"

# ---- 2. regions
NEW=$H/runs/.new-$STAMP
step regions 512M bash "$TOOLS/qw_fr_regions.sh" "$NEW" || fail "qw_fr_regions.sh"
D=$(sed -n 's/^common snapshot date: \([0-9]\{6\}\) .*/\1/p' "$NEW/logs/regions.log" | tail -n 1)
[ -n "$D" ] || fail "no common snapshot date in $NEW/logs/regions.log"
echo "Geofabrik snapshot $D"

# ---- 3. nothing new?
if [ "$D" = "$PD" ]; then
  step drop-new 256M rm -rf "$NEW"
  echo "nothing new: snapshot $D is already published"
  echo "== end $(date -u +%FT%TZ) exit 0"; exit 0
fi
[ "$D" \> "$PD" ] || fail "snapshot $D is older than the published $PD"
B=$H/runs/$D
[ -e "$B" ] && fail "$B exists already (an earlier attempt at this snapshot): inspect it, then remove it to retry"
step move-new 256M mv "$NEW" "$B" || fail "mv $NEW $B"

# ---- 4. month
step month 3G bash "$TOOLS/qw_fr_month.sh" "$B" "$D"
[ -f "$B/logs/month.done" ] || fail "qw_fr_month.sh did not finish (see $B/logs/month.log)"

# ---- 5. engine
engine() {
  step engine-w1-$1 2500M bash "$TOOLS/qw_fr_engine.sh" "$B" w1 &
  local p1=$!
  step engine-w2-$1 2500M bash "$TOOLS/qw_fr_engine.sh" "$B" w2 &
  local p2=$!
  wait $p1; wait $p2
  step engine-sum-$1 1G bash -c "bash '$TOOLS/qw_fr_engine.sh' '$B' sum > '$B/logs/engine_sum.txt' 2>&1"
  tail -n 3 "$B/logs/engine_sum.txt"
  grep -q "^FAILED GATES 0:" "$B/logs/engine_sum.txt"
}
if ! engine 1; then
  echo "some tiles failed their gates: one retry pass (done tiles are skipped)"
  engine 2 || fail "engine: tiles still failing after a retry (see $B/logs/engine_sum.txt)"
fi

# ---- 6. national pass
step national 2G bash -c "cd '$TOOLS' && python3 qw_fr_national.py dedupe '$B/tiles_m' '$B/fr_v1' > '$B/logs/national.log' 2>&1 \
  && python3 qw_fr_national.py index '$B/fr_v1' >> '$B/logs/national.log' 2>&1 \
  && python3 qw_fr_national.py gate '$B/fr_v1' '$H/grid/grid.json' '$PREV' >> '$B/logs/national.log' 2>&1"
RC=$?
tail -n 5 "$B/logs/national.log"
[ $RC -eq 3 ] && fail "national gate refused (see $B/fr_v1/gate.json); nothing published" 3
[ $RC -eq 0 ] || fail "national pass rc $RC (see $B/logs/national.log)"

# ---- 7. publish
P=$H/pub/$D
step stage 1G bash -c "cd '$TOOLS' && python3 qw_fr_publish.py stage '$B/fr_v1' '$P' > '$B/logs/publish.log' 2>&1" \
  || { tail -n 5 "$B/logs/publish.log"; fail "stage failed"; }
tail -n 1 "$B/logs/publish.log"
if [ $PUBLISH = 0 ]; then
  echo "--no-publish: staged in $P; nothing pushed, nothing deleted"
  echo "== end $(date -u +%FT%TZ) exit 0"; exit 0
fi
step push 1G bash -c "cd '$TOOLS' && python3 qw_fr_publish.py push '$P' >> '$B/logs/publish.log' 2>&1"
RC=$?
tail -n 3 "$B/logs/publish.log"
[ $RC -eq 0 ] || fail "push rc $RC; live site unchanged (see $B/logs/publish.log)"
step mark 256M touch "$B/published"
echo "published snapshot $D; PREV now $(sha256sum "$PREV" | cut -c1-16)"

# ---- 8. clean-up (only after a successful publish)
step drop-pbf 256M rm -rf "$B/pbf"
mapfile -t KEPT < <(cd "$H/runs" && ls -d [0-9][0-9][0-9][0-9][0-9][0-9] 2>/dev/null | while read -r r; do [ -f "$r/published" ] && echo "$r"; done | sort | tail -n "$KEEP")
echo "keeping runs: ${KEPT[*]}"
for r in $(cd "$H/runs" && ls -d [0-9][0-9][0-9][0-9][0-9][0-9] 2>/dev/null); do
  case " ${KEPT[*]} " in *" $r "*) continue ;; esac
  [ "$r" = "$D" ] && continue   # never the run just published
  step "drop-run-$r" 256M rm -rf "$H/runs/$r" "$H/pub/$r" && echo "deleted run $r"
done
df -h "$H" | tail -n 1
echo "== end $(date -u +%FT%TZ) exit 0"
