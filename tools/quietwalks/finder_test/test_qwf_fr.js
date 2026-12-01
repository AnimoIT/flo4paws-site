/* S396: qwf-fr.js (the French region) in jsdom, without the map.
     node test_qwf_fr.js [OLD_QWF_FR_JS]
   (A) circle mode (no QWF_PAGE.tiles): the new qwf-fr.js must give exactly what OLD_QWF_FR_JS gives
       (default: none, part A skipped) for banners, slider values, popup notes, start names, place
       search and the not-covered text, in French and English, on several dates.
   (B) tile mode (QWF_PAGE.tiles set): generic season outside rules.coverage_depts, the banner
       following the visitor's département, forests merged per tile, communes that don't hold up
       the map and are retried after a failure.
   Uses the repo's qwf-rules.js and regions/fr_rules.json. Needs jsdom (as harness.js). Exit 0 = all pass. */
"use strict";
const fs = require("fs");
const path = require("path");
const { JSDOM } = require("jsdom");

const ROOT = path.resolve(__dirname, "..", "..", "..");
const FINDER = path.join(ROOT, "src", "static", "walks", "finder");
const RULES_JS = fs.readFileSync(path.join(FINDER, "qwf-rules.js"), "utf8");
const NEW_FR = fs.readFileSync(path.join(FINDER, "qwf-fr.js"), "utf8");
const OLD_FR = process.argv[2] ? fs.readFileSync(process.argv[2], "utf8") : null;
const RULES = JSON.parse(fs.readFileSync(path.join(ROOT, "tools", "quietwalks", "regions", "fr_rules.json"), "utf8"));

const COMMUNES = { format: 1, communes: [
  ["Cluny", "71137", ["71250"], 46.4342, 4.6594, 4500],
  ["Mâcon", "71270", ["71000"], 46.3069, 4.8287, 34000],
  ["Saint-Martin-Belle-Roche", "71445", ["71118"], 46.3836, 4.8556, 1700],
  ["Le Bourg-Neuf", "71999", ["71990"], 46.40, 4.70, 50],
  ["Villefranche-sur-Saône", "69264", ["69400"], 45.9897, 4.7186, 36000],
  ["Bourg-en-Bresse", "01053", ["01000"], 46.2052, 5.2255, 42000],
  ["Paris", "75056", ["75001", "75002"], 48.8566, 2.3522, 2100000],
  ["Ajaccio", "2A004", ["20000", "20090"], 41.9192, 8.7386, 72000],
  ["Saint-Martin-d'Hères", "38421", ["38400"], 45.1672, 5.7653, 38000],
  ["Saint-Martin-de-Ré", "17369", ["17410"], 46.2031, -1.3675, 2300]
] };
const FORESTS_CIRCLE = { F22134H: ["Forêt domaniale de Cluny", true, "71"] };
const TILE_FORESTS = { "9_259_176": { F09841M: ["Forêt domaniale de Bois D'Arcy", true, "78"] },
                       "9_263_180": { F22134H: ["Forêt domaniale de Cluny", true, "71"], F09841M: ["Forêt domaniale de Bois D'Arcy", true, "78"] } };

let fails = 0, passes = 0;
function check(name, ok, info) {
  if (ok) passes++; else fails++;
  console.log((ok ? "PASS " : "FAIL ") + name + (ok ? "" : "  " + String(JSON.stringify(info)).slice(0, 900)));
}

// One page: the French region's DOM, rules + qwf-fr.js loaded, fetch served from `files`.
async function page(frSrc, pageCfg, files) {
  const dom = new JSDOM('<!DOCTYPE html><div id="qwf-banners"></div><div id="qwf-choices"></div>',
                        { runScripts: "outside-only", url: "https://soutenirmonchien.fr/balades-tranquilles/" });
  const w = dom.window, log = [];
  w.fetch = function (url) {
    log.push(url);
    const has = Object.prototype.hasOwnProperty.call(files, url);
    return Promise.resolve({ ok: has, status: has ? 200 : 404, json: () => Promise.resolve(JSON.parse(JSON.stringify(files[url]))) });
  };
  w.QWF_PAGE = pageCfg;
  w.eval(RULES_JS);
  w.eval(frSrc);
  let readyErr = null;
  await w.QWF.ready.catch(e => { readyErr = String(e); });
  await new Promise(r => setTimeout(r, 0));
  return { w, log, readyErr, banners: () => w.document.getElementById("qwf-banners").innerHTML,
           choices: () => w.document.getElementById("qwf-choices").innerHTML };
}

function api() {
  const calls = [];
  return { calls, setPoint: (pt, l, m) => calls.push(["setPoint", pt, l, m]), status: (m, e) => calls.push(["status", m, !!e]) };
}

// expected Chasse value from the repo's own weights (they are tuned: never hardcode them)
const W = RULES.weights;
const ch = (level, wood) => Math.round(100 * (wood / 100 * W.woodland[level] + (1 - wood / 100) * W.open_land[level]));

// rows: [id, pd, lv, bk, bg, tr, len, name, geom, wood, vine, dept, forest]
const ROWS = [];
for (const dept of ["71", "69", "01", ""]) for (const wood of [0, 40, 100]) for (const vine of [0, 70])
  for (const fid of ["", "F22134H"]) ROWS.push([1, 30, 0, 0, 0, 0, 500, "path", [], wood, vine, dept, fid]);
const STARTS = [{ name: "Parking near Le Bourg", lat: 46.40, lon: 4.70 }, { name: "Parking near Les Rousses", lat: 46.3, lon: 4.8 },
                { name: "Le Bourg", lat: 46.4342, lon: 4.6594 }, { name: "Parking", lat: 46.3, lon: 4.8 },
                { name: "Départ de sentier", lat: 46.3, lon: 4.8 }, { name: "Parking near Le Creusot", lat: 46.8, lon: 4.4 }];
const QUERIES = ["", "Cluny", "71250", "macon", "Saint-Martin", "st martin", "bourg", "xyzzy", "ma"];
const DATES = ["2026-05-10", "2026-08-20", "2026-09-25", "2026-12-04", "2027-01-08", "2027-04-10", "2027-07-15"];

async function circleRecord(src) {
  const out = [];
  for (const lang of ["fr", "en"]) for (const today of DATES) {
    const cfg = { lang, today, data: "/d/v1/", rules: "/r.json", communes: "/c.json", basemap: "/b", assets: "/a/" };
    const p = await page(src, cfg, { "/r.json": RULES, "/c.json": COMMUNES, "/d/v1/forests.json": FORESTS_CIRCLE });
    const Q = p.w.QWF, rec = { lang, today, keys: Object.keys(Q).sort(), banners: p.banners(), log: p.log,
                               notCovered: Q.text.notCovered({}), values: [], popups: [], names: [], search: [] };
    for (const r of ROWS) { rec.values.push(["pd", "ch"].map(k => Q.value(k, r))); rec.popups.push(Q.popupExtra(r)); }
    for (const st of STARTS) rec.names.push(Q.startName(st));
    for (const q of QUERIES) { const a = api(); Q.findPlace(q, a); rec.search.push([q, a.calls, p.choices()]); }
    out.push(rec);
  }
  return out;
}

(async function main() {
  // ---------------------------------------------------------------- (A) circle mode identity
  if (OLD_FR) {
    const a = await circleRecord(OLD_FR), b = await circleRecord(NEW_FR);
    const ja = JSON.stringify(a), jb = JSON.stringify(b);
    let first = null;
    for (let i = 0; i < a.length && !first; i++) for (const k of Object.keys(a[i]))
      if (JSON.stringify(a[i][k]) !== JSON.stringify(b[i][k])) { first = [a[i].lang, a[i].today, k, a[i][k], b[i][k]]; break; }
    check(`circle mode identical to the old qwf-fr.js (${a.length} page loads, ${ja.length} bytes of record)`, ja === jb, first);
    check("circle record is not trivial", a[0].banners.includes("Saône-et-Loire (71)") && a[0].search.some(s => s[1].some(c => c[0] === "setPoint")), a[0].banners);
  } else {
    console.log("SKIP (A): no old qwf-fr.js given");
  }

  // ---------------------------------------------------------------- (B) tile mode
  const files = { "/r.json": RULES, "/c.json": COMMUNES,
                  "/t/9_259_176/ab12/forests.json": TILE_FORESTS["9_259_176"], "/t/9_263_180/cd34/forests.json": TILE_FORESTS["9_263_180"] };
  const tcfg = (today, lang) => ({ lang: lang || "fr", today, data: "/t/", tiles: "/t/tiles.json", centre: [46.6, 2.4], zoom: 5,
                                   rules: "/r.json", communes: "/c.json", basemap: "/b", assets: "/a/" });
  let p = await page(NEW_FR, tcfg("2026-12-04"), files);
  let Q = p.w.QWF;
  check("tile mode: QWF.tiles, tileLoaded, pointSet, centre, zoom set", Q.tiles === "/t/tiles.json" && typeof Q.tileLoaded === "function" &&
        typeof Q.pointSet === "function" && Q.centre[0] === 46.6 && Q.zoom === 5, Object.keys(Q));
  check("tile mode: no circle forests.json fetched", !p.log.includes("/t/forests.json"), p.log);
  check("tile mode: communes fetched in the background, once", p.log.filter(u => u === "/c.json").length === 1, p.log);
  check("before a search: generic 'probablement' banner, no département line", p.banners().includes("Saison de chasse probablement en cours.") &&
        !p.banners().includes("<li>") && p.banners().includes("consultez celui de votre département"), p.banners());

  Q.pointSet([48.86, 2.35], "Paris");
  await new Promise(r => setTimeout(r, 0));
  check("Paris point: 'Paris (75)' generic line, battue in December", p.banners().includes("Paris (75) : battues probablement possibles aujourd'hui"), p.banners());
  check("Paris point: no préfecture link (not hand-entered)", !p.banners().includes("<a "), p.banners());
  Q.pointSet([46.43, 4.66], "Cluny");
  await new Promise(r => setTimeout(r, 0));
  check("Cluny point: 71 line with the préfecture link and the hand-entered level", p.banners().includes("saone-et-loire.gouv.fr") &&
        p.banners().includes("Saône-et-Loire (71)</a> : battues possibles aujourd'hui") && p.banners().includes("Saison de chasse en cours."), p.banners());
  Q.pointSet([41.92, 8.74], "Ajaccio");
  await new Promise(r => setTimeout(r, 0));
  check("Ajaccio point: Corse-du-Sud (2A)", p.banners().includes("Corse-du-Sud (2A) : "), p.banners());
  Q.pointSet([48.86, 2.35], "Paris"); Q.pointSet([46.43, 4.66], "Cluny");   // two quick searches: the last one wins
  await new Promise(r => setTimeout(r, 0));
  check("two quick searches: banner for the last one", p.banners().includes("Saône-et-Loire (71)"), p.banners());

  // values: an empty département is generic in tile mode (stalk in April), 71's stale season in circle mode
  const r = (dept, wood, fid) => [1, 30, 0, 0, 0, 0, 500, "path", [], wood, 0, dept, fid || ""];
  let pa = await page(NEW_FR, tcfg("2026-04-10"), files);
  let pc = await page(NEW_FR, { lang: "fr", today: "2026-04-10", data: "/d/v1/", rules: "/r.json", communes: "/c.json" }, files);
  check("April, no département: tile mode generic stalk, circle mode 71 stale battue",
        pa.w.QWF.value("ch", r("", 100)) === ch("stalk", 100) && pc.w.QWF.value("ch", r("", 100)) === ch("battue", 100) &&
        ch("stalk", 100) !== ch("battue", 100), [pa.w.QWF.value("ch", r("", 100)), pc.w.QWF.value("ch", r("", 100)), ch("stalk", 100), ch("battue", 100)]);
  check("December, 75: generic battue in woodland and on open land", Q.value("ch", r("75", 100)) === ch("battue", 100) &&
        Q.value("ch", r("75", 0)) === ch("battue", 0), [Q.value("ch", r("75", 100)), Q.value("ch", r("75", 0))]);
  let pg = await page(NEW_FR, tcfg("2026-08-10"), files);
  check("10 Aug: 71 uses its own order (battue from 1 Aug), 75 generic (stalk)",
        pg.w.QWF.value("ch", r("71", 100)) === ch("battue", 100) && pg.w.QWF.value("ch", r("75", 100)) === ch("stalk", 100), [pg.w.QWF.value("ch", r("71", 100)), pg.w.QWF.value("ch", r("75", 100))]);
  let pj = await page(NEW_FR, tcfg("2026-07-01"), files);
  check("1 July, 75 generic stalk; 71 its order (stalk)", pj.w.QWF.value("ch", r("75", 100)) === ch("stalk", 100) && pj.w.QWF.value("ch", r("71", 100)) === ch("stalk", 100));
  // S397: harvest banner (Beaujolais dates) only where the hand-entered rules apply
  let ph = await page(NEW_FR, tcfg("2026-09-25"), files);
  check("25 Sep, before a search: no harvest banner", !ph.banners().includes("qwf-banner-harvest"), ph.banners());
  ph.w.QWF.pointSet([48.86, 2.35], "Paris"); await new Promise(r => setTimeout(r, 0));
  check("25 Sep, Paris: no harvest banner (S397)", !ph.banners().includes("qwf-banner-harvest") && ph.banners().includes("Paris (75)"), ph.banners());
  ph.w.QWF.pointSet([46.43, 4.66], "Cluny"); await new Promise(r => setTimeout(r, 0));
  check("25 Sep, Cluny: harvest banner", ph.banners().includes("qwf-banner-harvest") && ph.banners().includes("Vendanges"), ph.banners());
  check("25 Sep, Paris vine row: harvest bump to dogs/people kept", ph.w.QWF.value("pd", [1, 30, 0, 0, 0, 0, 500, "path", [], 0, 70, "75", ""]) > 30);
  let pm = await page(NEW_FR, tcfg("2026-05-10"), files);
  check("May: lead-rule banner nationally", pm.banners().includes("qwf-banner-lead"), pm.banners());

  // forests per tile, merged
  await Q.tileLoaded("9_259_176", "/t/9_259_176/ab12/", "ab12");
  await Q.tileLoaded("9_263_180", "/t/9_263_180/cd34/", "cd34");
  await Q.tileLoaded("9_999_999", "/t/9_999_999/zz/", "zz");   // no forests.json: must not throw
  check("forests merged from two tiles", Q.popupExtra(r("78", 100, "F09841M")).includes("Bois D&#39;Arcy") &&
        Q.popupExtra(r("71", 100, "F22134H")).includes("Forêt domaniale (ONF) : Forêt domaniale de Cluny"));
  check("a tile without forests.json resolves quietly", true);

  // place search waits for communes; a failed communes load is retried
  const nofiles = Object.assign({}, files); delete nofiles["/c.json"];
  let pf = await page(NEW_FR, tcfg("2026-12-04"), nofiles);
  check("map not held up when communes fail (ready resolves)", pf.readyErr === null, pf.readyErr);
  let a1 = api(); pf.w.QWF.findPlace("Cluny", a1); await new Promise(r => setTimeout(r, 0)); await new Promise(r => setTimeout(r, 0));
  check("search with communes missing: 'looking up' then data failed", a1.calls.length === 2 && a1.calls[0][1].startsWith("Recherche de Cluny") &&
        a1.calls[1][2] === true && a1.calls[1][1].startsWith("Désolé, les données"), a1.calls);
  const before = pf.log.filter(u => u === "/c.json").length;
  pf.w.fetch = (function (orig) { return function (u) { if (u === "/c.json") { pf.log.push(u); return Promise.resolve({ ok: true, json: () => Promise.resolve(COMMUNES) }); } return orig(u); }; })(pf.w.fetch);
  let a2 = api(); pf.w.QWF.findPlace("Cluny", a2); for (let i = 0; i < 4; i++) await new Promise(r => setTimeout(r, 0));
  check("next search retries communes and finds the place", pf.log.filter(u => u === "/c.json").length === before + 1 &&
        a2.calls.some(c => c[0] === "setPoint" && c[2] === "Cluny"), [pf.log, a2.calls]);
  let a3 = api(); Q.findPlace("Saint-Martin", a3); await new Promise(r => setTimeout(r, 0));
  check("national namesakes offered as choices", a3.calls.some(c => c[0] === "status" && c[1].startsWith("Plusieurs communes")) &&
        p.choices().includes("(38400)") && p.choices().includes("(17410)"), [a3.calls, p.choices()]);
  let a4 = api(); Q.findPlace("20090", a4); await new Promise(r => setTimeout(r, 0));
  check("Corsican postcode found", a4.calls.some(c => c[0] === "setPoint" && c[2] === "Ajaccio"), a4.calls);
  check("not-covered text names France", Q.text.notCovered({}).includes("France métropolitaine et la Corse"));
  let pe = await page(NEW_FR, tcfg("2026-12-04", "en"), files);
  pe.w.QWF.pointSet([48.86, 2.35], "Paris"); await new Promise(r => setTimeout(r, 0));
  check("English: generic line and advice", pe.banners().includes("Paris (75): drive hunts probably possible today") &&
        pe.banners().includes("The hunting season is probably open.") && pe.banners().includes("(in French)"), pe.banners());

  console.log(fails ? `${fails} FAILED, ${passes} passed` : `ALL PASS (${passes})`);
  process.exit(fails ? 1 : 0);
})();
