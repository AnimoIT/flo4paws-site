# quietwalks — data pipeline for the Quiet Walk Finder

Builds the data behind `/walks/quiet-walk-finder/`. Pure Python standard library.
From S369 it runs on the **pipeline server** (zooscape-prod, user `quietwalks`, in
`~/quietwalks/`), not on the web box; only the finished data is pushed to the box.

Each coverage area is a **region**: `regions/<id>.json` holds its centre, radius,
place source (postcodes or communes), crop source, attribution, local data folder,
publish target and freshness limit. `uk` is Bingham + 30 km. Engine commands default
to `--region uk`; `qw_refresh.py` and `qw_freshness.py` have no default and require it.

| Command | What it does |
|---|---|
| `python3 quietwalks.py` | Fetch OSM (Overpass) + crop map (CROME 2024) into `cache/`, score paths, write `out/quietwalks_map.html` (Ian's personal map). |
| `python3 quietwalks.py --offline` | Same, from `cache/` only. |
| `python3 quietwalks.py --offline --export /var/www/quietwalks-data/v1` | Also write the public finder data: trigger values per path in 10 km chunks, start points, `index.json`. No personal ratings are exported. |
| `python3 qw_site_data.py postcodes /var/www/quietwalks-data` | OS Code-Point Open → one JSON per postcode district inside the coverage. |
| `python3 qw_site_data.py placenames /var/www/quietwalks-data` | OS Open Names → `postcodes/_places.json`: towns, villages, hamlets, suburbs and woods at least 600 m across inside the coverage, for the UK place-name search (S387). `all` builds it straight after the postcodes, so the quarterly postcode publish and qw-swap carry it unchanged (qw-swap's postcode count rises by 5, the file's top-level keys). |
| `python3 qw_site_data.py basemap /var/www/quietwalks-data` | Protomaps daily build → `basemap.pmtiles` for the coverage (pmtiles CLI fetched into `bin/`). |

nginx serves `/var/www/quietwalks-data/` at `/walks/finder-data/` (see
`deploy/nginx-flo4paws.conf`). It is outside the rsync'd site tree, so publishing the
site never deletes it.

Data licences: OpenStreetMap (ODbL; the exported path values are a derived database,
available under the ODbL on request), CROME and Code-Point Open (Open Government
Licence), Protomaps basemap (OSM data, ODbL). Attribution is on the finder page.

## Scheduled refresh, publish and alerting

Pipeline server crontab (`quietwalks`):

    17 3 * * 0 [ "$(date +\%d)" -le 07 ] && cd ~/quietwalks && nice -n 19 python3 qw_refresh.py --region uk >> logs/cron-uk.out 2>&1
    41 9 * * 1 cd ~/quietwalks && python3 qw_freshness.py --region uk >> logs/cron-uk.out 2>&1

- **Monthly** (first Sunday): re-download OpenStreetMap into a staged copy of the
  region cache (crop map kept), export to `data/<id>/v1.candidate`, and check it
  against `data/<id>/v1` (the copy of what was last published): paths, start points
  and chunks must not fall by more than 15%.
- **Publish**: rsync the candidate with a write-only `rrsync` key into
  `/var/lib/qwpush/incoming/<id>/` on the box (outside the web root), then call the
  swap key, whose only possible command is `/usr/local/bin/qw-swap <id>`
  (`qw_swap.py`). The swap repeats the checks (index parses, every chunk present,
  15% rule; PMTiles header for the basemap), checks everything before swapping
  anything, and keeps the previous copy as `.prev`. The local copy swaps only after
  the box has.
- **Quarterly** (Jan/Apr/Jul/Oct, regions with `quarterly_site_data`): postcodes and
  basemap, same checks, same publish.
- **Alerting**: `qw_freshness.py` reads the live `index.json` from the public site
  and pings the BetterStack heartbeat only while `built` is at most `max_age_days`
  (40) old. Any break in the chain (build, refusal, push, swap, server, cron, serving)
  shows up as a missed heartbeat. The heartbeat URL lives outside the repo in
  `~/.config/quietwalks/heartbeat-<id>.url` (chmod 600).
- The crop map (CROME) is refreshed by hand once a year: delete `cache/crome_*.json`
  and run a refresh.
- Logs: `logs/refresh-<id>.log`, `logs/freshness-<id>.log`, `logs/cron-<id>.out` on
  the pipeline server; `/var/lib/qwpush/qw-swap.log` on the box. Exit 2 = refused
  by a check, exit 1 = failed; in both cases the live site is unchanged.

Box side (`qwpush` user, `~qwpush/.ssh/authorized_keys`):

    command="/usr/bin/rrsync -wo /var/lib/qwpush/incoming/uk",restrict ssh-ed25519 AAAA... qw-push-uk
    command="/usr/local/bin/qw-swap uk",restrict ssh-ed25519 AAAA... qw-swap-uk

Roll back a bad month on the box: `mv /var/www/quietwalks-data/v1 /var/www/quietwalks-data/v1.bad && mv /var/www/quietwalks-data/v1.prev /var/www/quietwalks-data/v1`,
then do the same in `~/quietwalks/data/uk/` on the pipeline server so its next check
compares against what is live.

## France (`regions/fr.json`), in development

Mâcon + Cluny, 30 km round 46.371 N, 4.744 E. Built on zooscape-prod in
`~quietwalks/quietwalks-fr-dev/` (not published yet; publishing comes with the
French pages, build step B6 of the France spec).

- **Crops:** `crops.source = "rpg"` reads IGN RPG parcels from the Géoplateforme
  WFS (`RPG.LATEST:parcelles_graphiques`), filtered on the server by `code_group`:
  high 5 colza, 6 tournesol, 8 protéagineux, 15 légumineuses à grains; mid 2 maïs.
  Fields are marked along their outline. Licence Ouverte 2.0 ("IGN – RPG").
- **Place search:** `places = "communes"`; `python3 qw_site_data.py --region fr communes OUT`
  writes `communes.json` (name, INSEE, postcodes, centre, population) from
  geo.api.gouv.fr for `communes_depts` 71, 69, 01. Licence Ouverte 2.0.
- **Extra starts:** `extra_starts` adds village centres and `highway=trailhead`
  as starts, after every car park, flagged `noparking`, 1 km from any kept start.
- **First counts (22 Nov 2026):** 28,903 paths, 8,671 km; 640 starts (587 car
  parks + 53 villages; 0 trailheads mapped); 318 communes; RPG 8,599 parcels.
- **UK is unaffected:** with the same cache, the UK `v1/` is byte-identical apart
  from `built` (S370).
- **Seasonal layers (B4, S372):** `layers` in `fr.json` adds four fields after index 8 in
  every path row: `wood` and `vine` (0-100, share of the path's 25 m samples), `dept`
  (INSEE code covering most of the path) and `forest_id` (ONF id covering at least 25%),
  plus `forests.json` (id -> name, forêt domaniale yes/no, dept). Sources: OSM + IGN
  masque forêt 2021-2023; OSM + RPG group 21; IGN Admin Express; ONF forêts publiques.
  RPG permanent grassland goes only to `out/livestock_check.csv` (not exported).
  Regions without `layers` (the UK) get no new query and no new field.
- **Rules:** `regions/fr_rules.json` holds the hunting orders (71, 69, 01), ONF hunt days,
  the lead rule (15 Apr-30 Jun) and the harvest window. `python3 qw_rules.py --check`
  validates it; `qw_rules.py --state 71 2026-12-04` shows a day's state. **Every August or
  September**, enter the new orders and ONF days, or the check fails and the page treats
  every day as a hunting day.
- **Tests:** `python3 test_qw_rules.py`, `python3 test_b4_fields.py` (offline, synthetic).
- **Livestock check:** `python3 qw_livestock_map.py <dir holding out/> map.html` makes the
  map Flo uses to say whether the red livestock paths round Cluny really have stock.

## National build tools (S389–S394), not in the live pipeline yet

Measured on zooscape in `~quietwalks/s389/` to `s394/`; design in
`claude/S389_Quiet_Walks_National_Build_v0_3.md` and its v0.4/v0.5 amendments (ClientFlex project docs).

- **`qw_pbf.py`** writes the engine's Overpass-shaped cache from Geofabrik `.osm.pbf`
  extracts (pyosmium 4.3.2): `header PBF`, `circle PBF[,PBF...] REGION_JSON CACHE_DIR`,
  `tiles PBF[,PBF...] REGION_JSON OUT_DIR [--zoom 9] [--margin 3000] [--bbox s,w,n,e |
  --tiles GRID_JSON [--use core|margin]] [--roads]`, with `--storage sparse_file_array,<file>`
  for the node index. `--tiles` (S392) boxes only a `qw_grid.py` grid's tiles, not every tile
  in the PBFs' bbox (S391-F3: Geofabrik's régions reach over the borders); `--roads` (S392)
  also writes `roads_<i>.json`, the minor roads the walk planner uses as connectors
  (tertiary, unclassified, residential, service without driveways and parking aisles);
  the engine never reads them. Several PBFs (France:
  Geofabrik's old-région files, ruling Q3) must share one timestamp; they are read one
  after another, duplicates kept once, and `type=boundary` relations split between
  files merged member by member. One PBF gives the same bytes as before.
- **`quietwalks_tiles.py`**: the engine plus tile mode (`QW_TILE=<tile.json>`); without
  it the output is byte-identical to `quietwalks.py`.
- **`qw_layers.py`** writes the French layer caches (`rpg_<i>.json`, `wfs_<layer>_<i>.json`)
  from IGN's yearly bulk GeoPackages instead of the WFS, so the engine runs `--offline`:
  `circle REGION_JSON CACHE_DIR --gpkg DIR` or `tiles REGION_JSON TILES_DIR --gpkg DIR`.
  Sources under `--gpkg`: RPG 4.0 `RPG_Parcelles.gpkg` per région (crops by `code_group`,
  vines 21, permanent grassland `pp = 1`), Masque forêt v1 (`masque-foret1.gpkg`),
  Admin Express COG CARTO (`departement`; never the PE file), and a **national WFS
  store** for a layer with no download product (ONF public forests, ruling Q-F2):
  `wfs-store REGION_JSON STORE_DIR [--layers forest]` pulls it once, paged as the
  engine's `fetch_wfs` (5000 a page, same `SORTBY`, EPSG:4326, 5 s between requests),
  into `<layer>.jsonl` + `.meta.json`; kept only if received = `numberMatched`.
  Standard library only (GeoPackage/WKB reader, IGN's Lambert-93 formulas).
- **`qw_grid.py`**: the France tile grid from COG CARTO départements
  (`grid QW_LAYERS_DIR COG_GPKG OUT_DIR`: `grid.json`, `grid.txt` map, `grid.geojson`),
  then `tiles GRID_JSON TILES_DIR --use core|margin` writes each tile's `tile.json` for a
  layers-only job. Ruled: **core** (a tile whose own core box touches France), 244 z9 tiles.
- **`qw_rpg.py FEEDS_DIR LAYERS_DIR SEVENZIP`**: the yearly RPG fetch (ruling Q-F4): for
  each `R<nn>.feed.xml` (IGN download feed) not yet on disk, download the région's 7z,
  check length and md5 against the feed, extract `RPG_Parcelles.gpkg` only, count it,
  delete the 7z. 5 s between downloads.
- **`qw_compare.py A B`** compares two finder exports by OSM way id.
- **Parity (S390):** région files merged = `france-latest` byte for byte (Mâcon/Cluny,
  72/72 cache files); bulk layers = WFS layers, 0 of 28,970 paths differ; 3 Bourgogne
  tiles, 0 differ.
- **Parity and scale (S391):** ONF store cut = the engine's own WFS cache on 20 Bourgogne
  tiles (4,344/4,344 forests identical; 9 WFS-only, all envelope-only); the yearly job over
  all 244 France tiles ran in 44 min (198 MB RSS, 7.9 GB of caches) and reproduced the 20
  Bourgogne tiles' layer files byte for byte (740/740).

### Monthly France run (S392)

Three steps on zooscape, as `quietwalks`, from a copy of this folder (`qw_pbf.py`,
`quietwalks_tiles.py`, `regions/fr.json`, the scripts below). `BASE` is a new run folder;
`QW_GRID` (default `~quietwalks/s391/grid/grid.json`), `QW_YEARLY` (the yearly layer caches,
default `~quietwalks/s391/tiles_fr`) and `QW_PYOSMIUM` (default `~quietwalks/s389/py`) can be
set. Each script logs the shas of what it uses; the launch line checks them first.

1. **`qw_fr_regions.sh BASE`** (read-only, about 2 min): the Geofabrik régions whose outline
   overlaps a core grid tile, and the newest dated snapshot all of them have
   (`BASE/logs/regions.txt`, `regions.log`).
2. **`qw_fr_month.sh BASE YYMMDD`** in its own unit, `MemoryMax=3G`: downloads with md5,
   `qw_pbf.py tiles --tiles --use core --roads` into `BASE/tiles_m`, checks the tiles against
   the grid (81 OSM files each), copies each tile's 38 yearly layer files in (Q-F3: 119 files),
   makes `engine_w1` and `engine_w2`, then touches `logs/month.done`.
3. **`qw_fr_engine.sh BASE w1`** and **`w2`**, each in its own unit, `MemoryMax=2500M`
   (S392-F1): the engine `--offline` on every other tile; a rerun redoes only failed tiles.
   **`qw_fr_engine.sh BASE sum`** lists every tile failing a gate (exit 0, no signal,
   no `missing cache`, no network line, `v1/index.json` present).

**`qw_tile_parity.py NEW_TILES OLD_TILES [OLD_OSM_TILES]`** compares two tile builds: the
engine's 72 OSM cache files, the layer files and every `v1/` file, per tile.

**Measured (S392, 30 Nov 2026, snapshot 261129, before `--roads`):** 22 régions, 5.04 GB
(39 min to download on a slow night); `qw_pbf` 52 min, 2.22 GB RSS, all 244 tiles written,
0 differing border duplicates; layer copy 32 s; `tiles_m` 16 GB. Engine on 2 workers: 61 min,
mean 30 s a tile, largest 1,912 MB (Paris, `9_259_176`), 680.6 MB of finder data, 130,819
starts before the national dedupe, every gate passed. Against S390's 20 Bourgogne tiles
(same snapshot): OSM 1,440/1,440 and path chunks identical, 14/20 tiles byte-identical; the
rest is S391's 9 envelope-only WFS forests and one start gaining its `reserve` flag (S390-F3).
`--roads` on the same 20 tiles: +5% time, +24% cache (about +2 GB nationally), the other
1,440 files unchanged.

### National pass (S394)

**`qw_fr_national.py`** turns one monthly engine run (`BASE/tiles_m`) into a publishable
national tree. Standard library only; run as `quietwalks`, each step in a `MemoryMax=2G` scope.

1. **`dedupe SRC DST`**: the engine's own start rule applied across tile edges only (300 m;
   1,000 m for `noparking` starts, i.e. trailheads and village centres; order: class, more
   paths first, tile, position). Within-tile results stay as the engine made them. `DST` is
   new and built from **hard links** to `SRC` (no extra disk; `SRC` is never written): only
   the `starts.json` of tiles that lose a start is rewritten, in the engine's own JSON format,
   via a temporary file and `os.replace`. `DST/dedupe.json` lists every dropped start and the
   start that beat it.
2. **`index DST`**: `DST/tiles.json`, the index the finder loads in tile mode:
   `{format, zoom, region, built, pbf_timestamp, start_radius_m, dedupe, tiles: {z_x_y:
   {core [S,W,N,E], paths, starts, chunks, bytes, v}}}`; `v` is a 16-hex hash of the tile's
   files: the published tile's folder name (`<z_x_y>/<v>/`, S396) and how a publish finds
   the tiles that changed.
3. **`gate DST GRID_JSON [PREV_TILES_JSON]`**: refuses (exit 3, `DST/gate.json`) unless the
   tiles are exactly the grid's core tiles, `tiles.json` matches the files, every listed chunk
   exists with its listed row count, no path id is in two tiles, start path references
   missing are at most 0.01 % with no start missing all of them, and start totals agree.
   With `PREV_TILES_JSON` (the previous publish) a tile whose paths, starts or chunks drop
   more than 15 % refuses; without it the change check is recorded as "no baseline".

Tests (offline, synthetic): `python3 -I test_national.py`, `python3 -I test_national_gate.py`.

**Measured (S394, 1 Dec 2026, on S392's `tiles_m`):** 387 of 130,819 starts dropped (220 car
parks, 103 big car parks, 64 `noparking`) across 157 tiles; 130,432 starts out; `fr_v1` cost
74 MB of disk; `tiles.json` 37.6 KB for 244 tiles; gate PASS (3,489,711 paths, 0 duplicate
ids, 94 of 17,888,811 start references missing, no start with none found). dedupe 8 s,
index 2 s, gate 20 s (370 MB).

### National page: finder, rules and place data (S396)

- **Published layout:** `<data>/<z_x_y>/<v>/{index,starts,forests}.json` and `chunks/`, with
  `<data>/tiles.json` written last. A version's folder is never rewritten, so a page left open
  across a publish keeps reading one consistent copy of each tile (`finder.js` tile mode puts
  `v` in the path; there is no `?v=` any more). Old versions are removed a week later.
- **Hunting outside the hand-entered départements** (ruling Q6): `fr_rules.json` `generic`,
  month-day windows (stalk 1 Apr-14 Aug, battue 15 Aug-31 Mar, open 13 Sep-28 Feb), marked
  assumed, used by `qw_rules.state_on` and `qwf-rules.js` for every département not in
  `coverage_depts` and for paths with no département. `--check` validates it. Without the
  block those départements get the stale state, as before.
- **`qwf-fr.js` national** when the page sets `QWF_PAGE.tiles`: the hunting banner follows the
  département of the visitor's point (nearest commune); forests come per tile
  (`QWF.tileLoaded`) and are merged; the national `communes.json` loads in the background
  and the first search waits for it (a failed load is retried). Without `tiles` the page is
  exactly as before (`finder_test/test_qwf_fr.js` compares old and new).
- **`qw_site_data.py communes`** with `"communes_scope": "national"` in the region: every
  metropolitan commune from geo.api.gouv.fr (overseas 97x left out, no radius cut; refuses
  fewer than 30,000). 34,836 communes, 1.89 MB, 675 KB gzipped (S396 measurement).
  **`basemap`** takes `basemap_bbox` [W, S, E, N] and `basemap_maxzoom` from the region when
  set (national France); otherwise the coverage circle at zoom 15, as before.

Tests: `python3 test_site_data_fr.py` (offline); `test_qw_rules.py` and `test_qwf_rules_js.py`
cover the generic season; `finder_test/test_tiles.py` and `finder_test/test_qwf_fr.js`.

### Publishing France (S396)

**`qw_fr_publish.py`** (zooscape, as `quietwalks`), after a gated national pass:

    python3 qw_fr_publish.py stage BASE/fr_v1 BASE/pub [--communes FILE] [--basemap FILE]
    python3 qw_fr_publish.py push BASE/pub [--dry-run]

`stage` builds the tree as the web serves it, every file a hard link: `<z_x_y>/<v>/...` from
`fr_v1/<z_x_y>/v1/`, `tiles.json`, and the national `communes.json` / `basemap.pmtiles` when
given. It refuses unless `gate.json` is PASS and every tile's files rehash to its `v`. `push`
rsyncs it with the write-only key into `/var/lib/qwpush/incoming/fr/` (kept between publishes, so
only new tile versions travel) and runs `qw-swap fr` with the swap key (`regions/fr.json`
`publish`). On success the published `tiles.json` is kept as `data/fr/tiles.json`, the next
gate's `PREV_TILES_JSON`.

**`qw-swap fr`** (box, tile mode; `qw-swap uk` unchanged): checks everything first (each new
tile version rehashes to its name and has its index, starts and chunks; no live tile disappears;
no tile's paths, starts or chunks drop more than 15%; communes and basemap as the UK's), then
hard-links only the NEW `<z_x_y>/<v>/` folders into `/var/www/quietwalks-fr-data/tuiles/`,
swaps `communes.json` / `basemap.pmtiles` (hard links; one that is already the same file as the
live copy is left alone, and a publish of only those swaps just them: S396-F2), and writes
`tiles.json` last (previous kept as `tiles.prev.json`). Versions used by neither `tiles.json`
and older than 7 days are pruned (only when `tiles.json` changes).

National basemap (ruled S396): `regions/fr.json` `basemap_bbox` [-5.3, 41.2, 9.7, 51.2] (mainland
and Corsica), `basemap_maxzoom` 14: 4.7 GB from the 30 Nov 2026 Protomaps build (zoom 12 1.2 GB,
13 2.4 GB, 15 9.9 GB). Build: `python3 qw_site_data.py --region fr basemap OUT`.
Exit 0 swapped or nothing to do, 1 failed, 2 refused (live untouched).

Box setup (once): `install -d -o qwpush -g qwpush -m 750 /var/lib/qwpush/incoming/fr`;
`install -d -o qwpush -g qwpush -m 755 /var/www/quietwalks-fr-data/tuiles`; in
`~qwpush/.ssh/authorized_keys`:

    command="/usr/bin/rrsync -wo /var/lib/qwpush/incoming/fr",restrict ssh-ed25519 AAAA... qw-push-fr
    command="/usr/local/bin/qw-swap fr",restrict ssh-ed25519 AAAA... qw-swap-fr

Test: `python3 test_qw_swap.py OLD_QW_SWAP_PY` (UK: old and new give identical results; France:
stage, two publishes, every refusal leaves the live tree untouched, a failure part-way leaves
`tiles.json` alone, pruning).

### Monthly France refresh (S399)

**`qw_fr_refresh.sh [--no-publish]`**: the whole month in one driver: `qw_fr_regions.sh` →
`qw_fr_month.sh` (3G) → `qw_fr_engine.sh` w1 + w2 in parallel (2500M each; one retry pass, then
every tile must pass its gates) → `qw_fr_national.py` dedupe/index/gate against the last published
`tiles.json` (2G) → `qw_fr_publish.py` stage + push. It stops (exit 0) when Geofabrik's newest common
snapshot is the one already published. Clean-up only after a successful publish: this run's
downloads, then every run and pub folder but the newest 2 published runs (ruled S399). Communes and
the basemap stay manual. Exit 0 published or nothing new, 1 failed, 2 refused before starting,
3 national gate refused; live is unchanged in every non-zero case.

Root runs it and only orchestrates: each step runs as `quietwalks` in its own transient unit with a
memory cap (`systemd-run --wait`), the clean-up deletions too, so nothing the pipeline user can edit
runs as root. Install the driver root-owned, not from the clone:
`install -o root -g root -m 755 tools/quietwalks/qw_fr_refresh.sh /usr/local/sbin/qw-fr-refresh`.
Its log is `/var/log/qw-fr/refresh-fr-<stamp>.log` (root); step logs are in `runs/<YYMMDD>/logs/`.

Home on zooscape (ruled S399), `~quietwalks/quietwalks-fr/`: `site/` (a flo4paws-site clone checked
out at a merged commit; the tools are `site/tools/quietwalks/`, the last published `tiles.json` is
`site/tools/quietwalks/data/fr/tiles.json`), `grid/grid.json`, `yearly/` (the yearly layer caches,
`qw_layers.py tiles`), `py/` (pyosmium), `runs/<YYMMDD>/` (each month's BASE), `pub/<YYMMDD>/`.

Schedule (ruled S399): root's crontab, the 2nd Sunday of each month at 04:13 UTC (clear of the UK's
1st Sunday and Monday 09:41); alerting by silence like the UK (quietwalks' crontab):

    13 4 * * 0 [ "$(date +\%d)" -ge 08 ] && [ "$(date +\%d)" -le 14 ] && /usr/local/sbin/qw-fr-refresh >> /var/log/qw-fr/cron.out 2>&1
    47 9 * * 1 cd ~/quietwalks-fr/site/tools/quietwalks && python3 qw_freshness.py --region fr >> ~/quietwalks-fr/cron-fr.out 2>&1

`regions/fr.json` `public_index` is the live national `tiles.json`, `max_age_days` 40; the heartbeat
URL goes in `~/.config/quietwalks/heartbeat-fr.url` (chmod 600).

Test: `python3 -I test_qw_fr_refresh.py` (stand-in tools and a fake systemd-run: a good month, nothing
new, gate refused, engine failing once and for good, push failing, `--no-publish`, retention by
published runs only, an existing run folder, an older snapshot, low disk, the lock, not root).

## England national build (S403)

England is built the France way from one Geofabrik extract, as z9 tiles, for the Calmer Walks app
(`regions/england.json`; the engine `quietwalks_tiles.py` is unchanged). The Bingham circle
(`regions/uk.json`) and the flo4paws.co.uk finder are unchanged.

- **Grid:** `qw_grid.py grid-poly england.poly OUT --name england` (Geofabrik's outline, saved next to
  the PBF), then after the first `qw_pbf.py tiles`, `qw_grid.py prune GRID TILES_M OUT`: core tiles
  without paths (sea inside the outline's coastal strip) become margin-only, so the national gate
  expects exactly the tiles that hold paths. First build: 128 core tiles, 32 empty, 96 kept.
- **Crops, yearly:** `qw_crome.py pull OUT` takes the seven scarer codes from the national collection
  `Crop_Map_of_England_2024` (server filter `prob >= 0.4 OR prob IS NULL`; hexagons seen must equal
  numberMatched; a refused pull leaves nothing). `qw_crome.py tiles OUT GRID YEARLY` writes
  `YEARLY/<z_x_y>/cache/crome_England_<code>.json`, which the engine reads offline as county
  "England". First pull (9 Dec 2026): 1,006,866 hexagons in 43 min.
- **OSM, monthly:** `qw_pbf.py tiles england-latest.osm.pbf regions/england.json TILES_M --zoom 9
  --margin 3000 --tiles GRID --use core --roads` (45 min, peak 2.98 GiB: give it 4G), then copy the
  seven crop files into each tile's cache and run the engine per tile with `--region england
  --offline` (96 tiles in 15.5 min on 2 workers).
- **National pass:** `qw_fr_national.py dedupe`, `index DST --region england`, `gate DST GRID [PREV]`.
- **Publish:** `qw_fr_publish.py stage ENG_V1 PUB [--basemap FILE]`, then
  `qw_fr_publish.py push PUB --region england` (keys `qw_push_england` / `qw_swap_england`); the box
  runs `qw-swap england`, a tile region whose web root is `/var/www/quietwalks-data/tiles`
  (`data.calmerwalks.com/tiles/`). `qw-swap uk` never touches `tiles/`.
- **Postcodes and place names:** `postcodes_scope: "england"` keeps every English postcode (Code-Point
  Open `Country_code` E92000001) and English place name (OS Open Names `COUNTRY`), with no radius cut.
  `QW_REGION=england qw_site_data.py postcodes|placenames OUT`, published through the UK route
  (`postcodes.candidate`, `qw-swap uk`), so the site's finder gets them too.
- **Basemap:** `basemap_bbox` England, `basemap_maxzoom` 14 (ruled S403), published with the tiles.

Tests: `python3 -I test_grid_poly.py`, `test_crome.py`, `test_site_data_england.py`;
`test_qw_swap.py OLD_QW_SWAP_PY` covers the england tile region (needs rsync).
