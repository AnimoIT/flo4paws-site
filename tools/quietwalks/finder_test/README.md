# Finder identity test (S373)

Proves a change to `src/static/walks/finder/finder.js` leaves the UK finder unchanged.
The harness loads the UK page in jsdom with a stub map and synthetic data, scripts 15 visitor
steps (search, sliders, quiet-only, list, path popup, bad/unknown/uncovered postcodes, location)
and prints a record of everything the page shows. The record must not change.

    cd tools/quietwalks/finder_test
    npm install jsdom@24                      # once, outside the repo is fine
    python3 make_uk_fixture.py /tmp/uk_fx.json
    node harness.js ../../../build/walks/quiet-walk-finder/index.html ../../../build/walks/finder/finder.js /tmp/uk_fx.json > /tmp/rec.json
    sha256sum /tmp/rec.json                   # must equal UK_RECORD_SHA256 below

UK_RECORD_SHA256 was first the record of the pre-S373 finder.js (391fd1c lineage), which the
S373 shared core reproduced byte for byte (f777b246…). S387 (place-name search) changed it on
purpose, in exactly two ways: the page's attribution names OS Open Names, and the `XX1` step
now also tries `postcodes/XX1.json` (a district) and `postcodes/_places.json` (a place) before
showing the same "doesn't look like a UK postcode" message. Every status, list, marker and map
layer is otherwise identical.
UK_RECORD_SHA256: 122ee68e2982b5d8515847feb467f414c95204927a296bb39c5d96a7fc5592b8

## Tile mode test (S394)

`finder.js` has a tile mode, used only when a page sets `QWF.tiles` (the URL of a national
`tiles.json` from `../qw_fr_national.py index`); without it the UK record above is unchanged
(S394 reproduced `122ee68e…`). `test_tiles.py` builds three made-up z9 tiles, runs them
through `qw_fr_national.py` dedupe/index/gate, serves the result to `harness.js` and checks
what a visitor sees: a start whose paths lie in two tiles, a neighbour tile loaded from
10 km away, every tile URL inside the tile's version folder (`<tile>/<v>/`, S396; no `?v=`),
no refetch on a repeat search, "not covered" off the grid, a failing tile reported and
retried, and (S396) `QWF.pointSet` called once for a covered search and never off the grid.

    cd tools/quietwalks/finder_test
    python3 -I test_tiles.py                  # build/ finder and page, ../qw_fr_national.py

## French region test (S396)

`test_qwf_fr.js` loads `qwf-rules.js` and `qwf-fr.js` in jsdom without the map. (A) With an
older `qwf-fr.js` given, circle mode (no `QWF_PAGE.tiles`) must give exactly the same banners,
slider values, popup notes, start names, place search and not-covered text, in French and
English, on seven dates. (B) Tile mode: the generic season outside the hand-entered
départements, the banner following the visitor's département (Paris, Cluny, Ajaccio), forests
merged per tile, communes that don't hold up the map and are retried, national namesakes.
Expected Chasse values are worked out from `fr_rules.json`'s own weights.

    git show a14a6ab:src/static/walks/finder/qwf-fr.js > /tmp/qwf-fr.old.js
    node test_qwf_fr.js /tmp/qwf-fr.old.js

## Search this area (S398)

`finder.js` shows a "Search this area" button over the map in tile mode only (the UK circle page
gets it with its national tiles; its record above is unchanged, `122ee68e…`, and `test_tiles.py`
now checks that itself). The harness's stub map keeps a camera: `["pan", lat, lon, zoom]` is the
visitor's own move (`moveend` with an `originalEvent`, as MapLibre fires for drags, wheel, pinch
and the zoom buttons); `fitBounds` and `flyTo` move it with no `originalEvent`, as the finder's own
moves do. `["area"]` taps the button if it shows. Records gain an `area` field only on pages with
the button. `test_tiles.py` covers: hidden below zoom 9, shown after the visitor's move with no
search yet, a tap searching the map centre (method `area`, label "this area", the dot titled
"Search centre"), hidden after the finder's own `fitBounds`/`flyTo`, a pan under 3 km keeping it
hidden, a second area search fetching only its new chunk, the sea not covered, a typed search
putting the dot back to "You". 10 mutants of the new code, all caught.
