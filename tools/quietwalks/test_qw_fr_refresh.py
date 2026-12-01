#!/usr/bin/env python3
"""S399: qw_fr_refresh.sh (the monthly France driver) on a fake home, with stand-in tools and a fake
systemd-run that runs each step directly and records its unit name and memory cap.

    python3 -I test_qw_fr_refresh.py [DRIVER]      # default: qw_fr_refresh.sh next to this file

Scenarios: a good month (every step in order with its cap, published, PREV updated, downloads gone,
only the newest 2 published runs kept); nothing new (same snapshot as PREV: nothing built); the national
gate refusing (exit 3, nothing pushed or deleted); an engine tile failing once (retry, then published)
and for good (exit 1); the push failing (exit 1, nothing deleted, PREV unchanged); --no-publish; a run
folder that already exists; low disk; a second driver while one holds the lock; a missing tool.
Exit 0 when every check passes."""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
DRIVER = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "qw_fr_refresh.sh"))
fails = []


def check(name, ok, info=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else "  " + str(info)[:900]))
    if not ok:
        fails.append(name)


STUBS = {
    "qw_fr_regions.sh": r"""#!/bin/bash
mkdir -p "$1/logs"; echo "common snapshot date: $FAKE_D (22 regions)" > "$1/logs/regions.log"
[ "${FAKE_REGIONS:-}" = fail ] && exit 1; exit 0
""",
    "qw_fr_month.sh": r"""#!/bin/bash
cd "$1" || exit 1; mkdir -p pbf tiles_m logs; echo pbf > pbf/a.osm.pbf; echo "month $2" > logs/month.log
[ "${FAKE_MONTH:-}" = fail ] && exit 1; touch logs/month.done
""",
    "qw_fr_engine.sh": r"""#!/bin/bash
cd "$1" || exit 1
if [ "$2" = sum ]; then
  n=$(cat logs/sum_count 2>/dev/null || echo 0); n=$((n + 1)); echo $n > logs/sum_count
  if [ "${FAKE_ENGINE:-}" = always ] || { [ "${FAKE_ENGINE:-}" = once ] && [ $n = 1 ]; }; then
    echo "FAILED GATES 1: 9_259_176 (exit signal9)"; else echo "FAILED GATES 0: "; fi
  exit 0
fi
echo "$2 ran" >> logs/engine_runs.txt; touch logs/engine_$2.done
""",
    "qw_fr_national.py": r"""import json, os, sys
a = sys.argv
if a[1] == "dedupe": os.makedirs(a[3]); print("dedupe ok")
elif a[1] == "index": json.dump({"pbf_timestamp": os.environ["FAKE_TS"]}, open(os.path.join(a[2], "tiles.json"), "w")); print("index ok")
elif a[1] == "gate":
    assert len(a) == 5, "gate without PREV"
    open(os.path.join(os.path.dirname(a[2]), "logs", "gate_prev.txt"), "w").write(a[4])
    if os.environ.get("FAKE_GATE") == "refuse": print("gate REFUSED"); sys.exit(3)
    json.dump({"result": "PASS"}, open(os.path.join(a[2], "gate.json"), "w")); print("gate PASS")
""",
    "qw_fr_publish.py": r"""import json, os, shutil, sys
a = sys.argv
if a[1] == "stage":
    if os.path.exists(a[3]): print("REFUSED: exists"); sys.exit(2)
    os.makedirs(a[3]); shutil.copy(os.path.join(a[2], "tiles.json"), a[3]); print("staged 244 tiles")
elif a[1] == "push":
    if os.environ.get("FAKE_PUSH") == "fail": print("FAILED: rsync"); sys.exit(1)
    shutil.copy(os.path.join(a[2], "tiles.json"), os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "fr", "tiles.json"))
    open(os.path.join(os.environ["FAKE_CALLS"] + ".push"), "a").write(a[2] + "\n"); print("published")
""",
}
FAKE_SR = r"""#!/bin/bash
unit=""; mem=""
while [ $# -gt 0 ] && [ "$1" != "--" ]; do
  case "$1" in --unit=*) unit=${1#--unit=} ;; MemoryMax=*) mem=${1#MemoryMax=} ;; esac; shift
done
shift
echo "$unit $mem" >> "$FAKE_CALLS"
"$@"
"""


def ts(d):   # YYMMDD -> an ISO pbf_timestamp
    return f"20{d[:2]}-{d[2:4]}-{d[4:6]}T21:21:19Z"


def home(prev_d="261129", runs=()):
    t = tempfile.mkdtemp()
    h = os.path.join(t, "qwfr")
    tools = os.path.join(h, "site", "tools", "quietwalks")
    os.makedirs(os.path.join(tools, "regions"))
    os.makedirs(os.path.join(tools, "data", "fr"))
    for k, v in STUBS.items():
        open(os.path.join(tools, k), "w").write(v)
    json.dump({"id": "fr"}, open(os.path.join(tools, "regions", "fr.json"), "w"))
    json.dump({"pbf_timestamp": ts(prev_d)}, open(os.path.join(tools, "data", "fr", "tiles.json"), "w"))
    for d in ("grid", "yearly", "py", "runs", "pub"):
        os.makedirs(os.path.join(h, d))
    open(os.path.join(h, "grid", "grid.json"), "w").write("{}")
    g = ["git", "-C", tools, "-c", "user.name=t", "-c", "user.email=t@t"]   # the tools are a git checkout, as on zooscape
    subprocess.run(g[:3] + ["init", "-q"], check=True)
    subprocess.run(g + ["add", "-A"], check=True)
    subprocess.run(g + ["commit", "-q", "-m", "tools"], check=True)
    for r, published in runs:
        os.makedirs(os.path.join(h, "runs", r, "pbf"))
        os.makedirs(os.path.join(h, "pub", r))
        if published:
            open(os.path.join(h, "runs", r, "published"), "w").close()
    sr = os.path.join(t, "systemd-run")
    open(sr, "w").write(FAKE_SR)
    os.chmod(sr, 0o755)
    return t, h, tools, sr


def run(t, h, sr, d, extra_env=None, args=(), minfree="0", user=None):
    env = dict(os.environ, QW_FR_HOME=h, QW_USER=user or os.environ.get("USER") or "root", QW_LOG_DIR=os.path.join(t, "log"),
               QW_SYSTEMD_RUN=sr, QW_TEST_NOT_ROOT="1", QW_MIN_FREE_GB=minfree, FAKE_D=d, FAKE_TS=ts(d),
               FAKE_CALLS=os.path.join(t, "calls"))
    env.update(extra_env or {})
    r = subprocess.run(["bash", DRIVER, *args], env=env, capture_output=True, text=True, timeout=120)
    logs = sorted(os.listdir(os.path.join(t, "log"))) if os.path.isdir(os.path.join(t, "log")) else []
    log = "".join(open(os.path.join(t, "log", f)).read() for f in logs if f.startswith("refresh-"))
    calls = open(os.path.join(t, "calls")).read().split("\n") if os.path.exists(os.path.join(t, "calls")) else []
    return r.returncode, log, [c for c in calls if c]


def prev_ts(tools):
    return json.load(open(os.path.join(tools, "data", "fr", "tiles.json")))["pbf_timestamp"]


def ls(p):
    return sorted(os.listdir(p)) if os.path.isdir(p) else []


def steps(calls):
    return [c.split()[0].split("-", 2)[2] if c.count("-") >= 2 else c for c in calls]


# 1. a good month, with three older runs (two published, one failed) to clean up
t, h, tools, sr = home(runs=[("261011", True), ("261108", False), ("261129", True)])
user = None
if os.getuid() == 0:   # as on zooscape: the tools belong to the pipeline user, not root (S399-F1)
    os.chmod(t, 0o755)
    subprocess.run(["chown", "-R", "nobody", tools], check=True)
    user = "nobody"
rc, log, calls = run(t, h, sr, "261206", user=user)
st = [c.split()[0] for c in calls]
names = [s.split("-", 4)[-1] if s.startswith("qw-fr-") else s for s in st]
mem = dict((c.split()[0].split("Z-", 1)[1], c.split()[1]) for c in calls)
check("good month: exit 0", rc == 0, log[-1500:])
order = ["regions", "move-new", "month", "engine-sum-1", "national", "stage", "push", "mark", "drop-pbf"]
seen = [n for n in (k.split("Z-", 1)[1] for k in st) if n in order]
check("good month: steps in order", seen == order, seen)
check("good month: both engine workers ran in their own units", {"engine-w1-1", "engine-w2-1"} <= set(mem), sorted(mem))
check("good month: memory caps (month 3G, engine 2500M each, national 2G)",
      mem.get("month") == "3G" and mem.get("engine-w1-1") == "2500M" and mem.get("engine-w2-1") == "2500M"
      and mem.get("national") == "2G", mem)
check("good month: published, PREV updated to the new snapshot", prev_ts(tools) == ts("261206") and "published snapshot 261206" in log, prev_ts(tools))
check("good month: gate compared against PREV", open(os.path.join(h, "runs", "261206", "logs", "gate_prev.txt")).read()
      == os.path.join(tools, "data", "fr", "tiles.json"))
check("good month: this run's downloads deleted", not os.path.exists(os.path.join(h, "runs", "261206", "pbf")))
check("good month: keeps the newest 2 published runs, drops older and failed ones",
      ls(os.path.join(h, "runs")) == ["261129", "261206"] and ls(os.path.join(h, "pub")) == ["261129", "261206"], [ls(os.path.join(h, "runs")), ls(os.path.join(h, "pub"))])
check("good month: kept run 261129 keeps its downloads (only this run's are dropped)", os.path.isdir(os.path.join(h, "runs", "261129", "pbf")))
check("good month: no .new-* folder left", not [d for d in ls(os.path.join(h, "runs")) if d.startswith(".")])
head = subprocess.run(["git", "-c", "safe.directory=" + tools, "-C", tools, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
check("good month: log names the tools commit (read as the pipeline user, S399-F1)", f"tools {head} (" in log, log[:300])
check("good month: log is root-side (QW_LOG_DIR), not in the user's home", os.listdir(os.path.join(t, "log")) and not os.path.exists(os.path.join(h, "logs")))
shutil.rmtree(t)

# 1b. a failed run newer than the last good one: retention counts published runs only
t, h, tools, sr = home(runs=[("261011", True), ("261108", True), ("261129", False)])
rc, log, calls = run(t, h, sr, "261206")
check("retention: keeps the newest 2 PUBLISHED runs (261108, 261206), drops the failed 261129 and 261011",
      rc == 0 and ls(os.path.join(h, "runs")) == ["261108", "261206"], [rc, ls(os.path.join(h, "runs"))])
shutil.rmtree(t)

# 2. nothing new
t, h, tools, sr = home(prev_d="261129")
rc, log, calls = run(t, h, sr, "261129")
check("same snapshot: exit 0, nothing built or pushed", rc == 0 and "nothing new" in log and not ls(os.path.join(h, "runs"))
      and not any("month" in c for c in calls) and not os.path.exists(os.path.join(t, "calls.push")), [rc, log[-400:], calls])
shutil.rmtree(t)

# 3. gate refuses
t, h, tools, sr = home(runs=[("261011", True), ("261108", True)])
rc, log, calls = run(t, h, sr, "261206", {"FAKE_GATE": "refuse"})
check("gate refused: exit 3", rc == 3, log[-600:])
check("gate refused: nothing staged or pushed, PREV unchanged, nothing deleted",
      not any("stage" in c or "push" in c for c in calls) and prev_ts(tools) == ts("261129")
      and ls(os.path.join(h, "runs")) == ["261011", "261108", "261206"] and os.path.isdir(os.path.join(h, "runs", "261206", "pbf")), [calls, ls(os.path.join(h, "runs"))])
shutil.rmtree(t)

# 4. engine fails once (retry) and for good
t, h, tools, sr = home()
rc, log, calls = run(t, h, sr, "261206", {"FAKE_ENGINE": "once"})
check("engine fails once: retried, then published", rc == 0 and any("engine-sum-2" in c for c in calls) and prev_ts(tools) == ts("261206"), [rc, log[-600:]])
check("engine fails once: the retry ran both workers again", sum(1 for c in calls if "engine-w" in c) == 4, calls)
shutil.rmtree(t)
t, h, tools, sr = home()
rc, log, calls = run(t, h, sr, "261206", {"FAKE_ENGINE": "always"})
check("engine fails twice: exit 1, nothing published", rc == 1 and not any("national" in c for c in calls) and prev_ts(tools) == ts("261129"), [rc, log[-600:]])
shutil.rmtree(t)

# 5. month fails
t, h, tools, sr = home()
rc, log, calls = run(t, h, sr, "261206", {"FAKE_MONTH": "fail"})
check("month fails: exit 1 before the engine", rc == 1 and not any("engine" in c for c in calls), [rc, calls])
shutil.rmtree(t)

# 6. push fails
t, h, tools, sr = home(runs=[("261011", True), ("261108", True)])
rc, log, calls = run(t, h, sr, "261206", {"FAKE_PUSH": "fail"})
check("push fails: exit 1, PREV unchanged, nothing deleted, not marked published",
      rc == 1 and prev_ts(tools) == ts("261129") and ls(os.path.join(h, "runs")) == ["261011", "261108", "261206"]
      and not os.path.exists(os.path.join(h, "runs", "261206", "published")) and os.path.isdir(os.path.join(h, "runs", "261206", "pbf")),
      [rc, ls(os.path.join(h, "runs")), log[-500:]])
shutil.rmtree(t)

# 7. --no-publish
t, h, tools, sr = home(runs=[("261011", True), ("261108", True)])
rc, log, calls = run(t, h, sr, "261206", args=["--no-publish"])
check("--no-publish: exit 0, staged, not pushed, nothing deleted, PREV unchanged",
      rc == 0 and os.path.isdir(os.path.join(h, "pub", "261206")) and not any("push" in c for c in calls)
      and prev_ts(tools) == ts("261129") and ls(os.path.join(h, "runs")) == ["261011", "261108", "261206"], [rc, calls, log[-400:]])
shutil.rmtree(t)

# 8. run folder exists already
t, h, tools, sr = home(runs=[("261206", False)])
rc, log, calls = run(t, h, sr, "261206")
check("run folder exists: exit 1, not touched", rc == 1 and "exists already" in log and not any("month" in c for c in calls), [rc, log[-400:]])
shutil.rmtree(t)

# 9. snapshot older than published
t, h, tools, sr = home(prev_d="261206")
rc, log, calls = run(t, h, sr, "261129")
check("older snapshot than published: exit 1", rc == 1 and "older than the published" in log, [rc, log[-300:]])
shutil.rmtree(t)

# 10. low disk, missing tool, the lock
t, h, tools, sr = home()
rc, log, calls = run(t, h, sr, "261206", minfree="999999")
check("low disk: refused (2) before any step", rc == 2 and not calls and "free" in log, [rc, calls, log[-300:]])
os.remove(os.path.join(tools, "qw_fr_engine.sh"))
rc, log, calls = run(t, h, sr, "261206")
check("missing tool: refused (2)", rc == 2 and "qw_fr_engine.sh" in log, [rc, log[-300:]])
shutil.rmtree(t)
t, h, tools, sr = home()
os.makedirs(os.path.join(t, "log"))
holder = subprocess.Popen(["flock", os.path.join(t, "log", ".lock"), "sleep", "5"])
import time
time.sleep(0.5)
rc, log, calls = run(t, h, sr, "261206")
holder.kill()
check("lock held: refused (2), nothing run", rc == 2 and not calls and "lock" in log, [rc, calls, log[-300:]])
shutil.rmtree(t)

# 11. not root
t, h, tools, sr = home()
env = dict(os.environ, QW_FR_HOME=h, QW_LOG_DIR=os.path.join(t, "log"), QW_SYSTEMD_RUN=sr)
env.pop("QW_TEST_NOT_ROOT", None)
cmd = ["bash", DRIVER]
if os.getuid() == 0 and shutil.which("runuser"):   # root here: drop to nobody for this check
    cmd = ["runuser", "-u", "nobody", "--"] + cmd
r = subprocess.run(cmd, env=env, capture_output=True, text=True)
check("not root: refused (2), nothing run", r.returncode == 2 and "run as root" in r.stdout
      and not os.path.exists(os.path.join(t, "log")), [r.returncode, r.stdout])
shutil.rmtree(t)

# 12. the real regions/fr.json carries what qw_freshness.py --region fr needs (S399)
fr = json.load(open(os.path.join(HERE, "regions", "fr.json"), encoding="utf-8"))
check("fr.json: public_index is the live national tiles.json, max_age_days 40",
      fr.get("public_index") == "https://soutenirmonchien.fr/balades/donnees/tuiles/tiles.json" and fr.get("max_age_days") == 40, fr.get("public_index"))

print("ALL PASS" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
