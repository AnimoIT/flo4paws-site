/* Quiet Walk Finder: the French region (Mâcon–Cluny), FR and EN.
   Load order: the page sets window.QWF_PAGE = {lang, data, rules, communes, basemap, assets},
   then qwf-rules.js, this file, finder.js. This file sets window.QWF for finder.js.
   Adds: commune search, km, a sixth "Chasse" slider worked out from today's rules
   (prefectoral orders + ONF calendars), seasonal banners and popup notes, the harvest
   bump to "dogs and people" in vineyards. Nothing the visitor types leaves the browser;
   there is no analytics on soutenirmonchien.fr.
   National (S396): when QWF_PAGE.tiles is set (the URL of a national tiles.json) the finder runs
   in tile mode over all of metropolitan France. Hand-entered hunting rules apply in
   rules.coverage_depts; every other département gets the generic season (marked "probablement").
   The hunting banner names the département of the visitor's point (nearest commune). forests.json
   comes per tile (QWF.tileLoaded) and is merged; communes.json is national and loads without
   holding up the map. Without QWF_PAGE.tiles everything is exactly as before (one circle).
   S397: in tile mode the grape-harvest banner shows only for 71/69/01 (its dates are the Beaujolais
   ban des vendanges); vineyard popup notes and the harvest bump to "dogs and people" are unchanged.
   S398: texts for finder.js's "Search this area" button (areaButton, areaLabel, searchCentre). */
(function () {
  "use strict";
  var P = window.QWF_PAGE || {};
  var LANG = P.lang === "en" ? "en" : "fr";
  var R = window.QWFRules;
  var TILES = P.tiles || null;   // S396: national tile mode
  var DEPT_NAMES = {   // metropolitan France and Corsica (S396)
    "01": "Ain", "02": "Aisne", "03": "Allier", "04": "Alpes-de-Haute-Provence", "05": "Hautes-Alpes",
    "06": "Alpes-Maritimes", "07": "Ardèche", "08": "Ardennes", "09": "Ariège", "10": "Aube", "11": "Aude",
    "12": "Aveyron", "13": "Bouches-du-Rhône", "14": "Calvados", "15": "Cantal", "16": "Charente",
    "17": "Charente-Maritime", "18": "Cher", "19": "Corrèze", "2A": "Corse-du-Sud", "2B": "Haute-Corse",
    "21": "Côte-d'Or", "22": "Côtes-d'Armor", "23": "Creuse", "24": "Dordogne", "25": "Doubs", "26": "Drôme",
    "27": "Eure", "28": "Eure-et-Loir", "29": "Finistère", "30": "Gard", "31": "Haute-Garonne", "32": "Gers",
    "33": "Gironde", "34": "Hérault", "35": "Ille-et-Vilaine", "36": "Indre", "37": "Indre-et-Loire",
    "38": "Isère", "39": "Jura", "40": "Landes", "41": "Loir-et-Cher", "42": "Loire", "43": "Haute-Loire",
    "44": "Loire-Atlantique", "45": "Loiret", "46": "Lot", "47": "Lot-et-Garonne", "48": "Lozère",
    "49": "Maine-et-Loire", "50": "Manche", "51": "Marne", "52": "Haute-Marne", "53": "Mayenne",
    "54": "Meurthe-et-Moselle", "55": "Meuse", "56": "Morbihan", "57": "Moselle", "58": "Nièvre", "59": "Nord",
    "60": "Oise", "61": "Orne", "62": "Pas-de-Calais", "63": "Puy-de-Dôme", "64": "Pyrénées-Atlantiques",
    "65": "Hautes-Pyrénées", "66": "Pyrénées-Orientales", "67": "Bas-Rhin", "68": "Haut-Rhin", "69": "Rhône",
    "70": "Haute-Saône", "71": "Saône-et-Loire", "72": "Sarthe", "73": "Savoie", "74": "Haute-Savoie",
    "75": "Paris", "76": "Seine-Maritime", "77": "Seine-et-Marne", "78": "Yvelines", "79": "Deux-Sèvres",
    "80": "Somme", "81": "Tarn", "82": "Tarn-et-Garonne", "83": "Var", "84": "Vaucluse", "85": "Vendée",
    "86": "Vienne", "87": "Haute-Vienne", "88": "Vosges", "89": "Yonne", "90": "Territoire de Belfort",
    "91": "Essonne", "92": "Hauts-de-Seine", "93": "Seine-Saint-Denis", "94": "Val-de-Marne", "95": "Val-d'Oise"
  };
  // Each préfecture's hunting page: the yearly orders are posted there, same address
  // every season. Linked from the hunting banner (S376).
  var HUNT_URLS = {
    "71": "https://www.saone-et-loire.gouv.fr/Actions-de-l-Etat/Environnement-risques-naturels-et-technologiques/Chasse-et-gestion-de-la-faune-sauvage-chassable/Gestion-de-la-faune-sauvage-chassable",
    "69": "https://www.rhone.gouv.fr/Actions-de-l-Etat/Environnement-transition-ecologique-risques-naturels-et-technologiques/Chasse-peche/Chasse/Arretes-prefectoraux/Ouverture-et-fermeture-de-la-chasse",
    "01": "https://www.ain.gouv.fr/Actions-de-l-Etat/Environnement-risques-naturels-et-technologiques/Chasse-Faune-sauvage"
  };

  function pad(n) { return (n < 10 ? "0" : "") + n; }
  var now = new Date();
  var TODAY = P.today || (now.getFullYear() + "-" + pad(now.getMonth() + 1) + "-" + pad(now.getDate()));

  function num(x, d) { var s = x.toFixed(d); return LANG === "fr" ? s.replace(".", ",") : s; }
  function dmy(iso) {   // "2026-09-20" -> "20 sept. 2026" / "20 Sep 2026"
    var p = iso.split("-"), m = +p[1] - 1;
    var M = LANG === "fr" ? ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."]
                          : ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
    return (+p[2]) + " " + M[m] + " " + p[0];
  }
  function esc(s) {
    return String(s).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; });
  }

  var TXT = {
    fr: {
      levels: ["Pas gêné", "Un peu", "Inquiet", "Très inquiet"],
      triggers: { pd: "Autres chiens et promeneurs", lv: "Bétail (vaches, moutons, chevaux)", bk: "Vélos",
                  bg: "Détonations (tir, effaroucheurs)", tr: "Bruit de la circulation", ch: "Chasse" },
      short: { pd: "Chiens/gens", lv: "Bétail", bk: "Vélos", bg: "Détonations", tr: "Circulation", ch: "Chasse" },
      flags: { big: "Grand parking ou très fréquenté", reserve: "Réserve naturelle à proximité : vérifiez les règles pour les chiens",
               noparking: "Pas de parking cartographié" },
      pathWords: /^(footway|path|track|bridleway|cycleway|steps|chemin|sentier)$/i,
      path: "Chemin", you: "Vous",
      lookingUp: function (s) { return "Recherche de " + s + "…"; },
      notCovered: function () {
        return TILES ? "Désolé, l'outil ne couvre pas ce secteur. Il couvre la France métropolitaine et la Corse."
                     : "Désolé, l'outil ne couvre pas encore ce secteur. Il couvre environ 30 km autour de Mâcon et Cluny.";
      },
      noGeo: "Votre navigateur ne peut pas partager votre position. Saisissez une commune ou un code postal.",
      finding: "Recherche de votre position…", yourLocation: "votre position",
      geoRefused: "Position non partagée. Saisissez plutôt une commune ou un code postal.",
      loadingNear: function (l) { return "Chargement des chemins près de " + l + "…"; },
      dataFailed: "Désolé, les données n'ont pas pu être chargées. Réessayez dans un instant.",
      showing: function (l) { return "Chemins plus calmes et points de départ près de " + l + "."; },
      noneNear: function (k, l) { return "Aucun point de départ avec assez de chemins calmes à moins de " + k + " km de " + l + ". Essayez d'assouplir un curseur."; },
      listLine: function (d, q, m) { return num(d, 1) + " km · " + num(q, 1) + " km de chemins plus calmes à moins de 1,5 km · note moyenne " + Math.round(m); },
      showOnMap: "Voir sur la carte", directions: "Itinéraire",
      quietNearby: function (q) { return num(q, 1) + " km de chemins plus calmes à proximité"; },
      popupLine: function (s, len) { return "Note " + s + " · " + num(len / 1000, 2) + " km"; },
      noMap: "La carte ne peut pas s'afficher dans ce navigateur.",
      unavailable: "Désolé, l'outil n'est pas disponible pour le moment. Réessayez plus tard.",
      updated: function (b) { return " Données mises à jour le " + dmy(b) + "."; },
      areaButton: "Rechercher dans cette zone", areaLabel: "cette zone", searchCentre: "Centre de la recherche",   // S398
      // France only
      notFound: "Je ne trouve pas cette commune. Vérifiez l'orthographe ou essayez le code postal.",
      choose: "Plusieurs communes correspondent : choisissez la vôtre.",
      empty: "Saisissez une commune ou un code postal.",
      parkingNear: "Parking près de ", parking: "Parking",
      seasonOpen: "Saison de chasse en cours.",
      seasonLikely: "Saison de chasse probablement en cours.",
      genericLines: function (n, st) {   // S396: départements without hand-entered rules
        var lv = { battue: "battues probablement possibles aujourd'hui", open: "chasse probablement ouverte aujourd'hui",
                   stalk: "affût ou approche possibles (dates habituelles)", closed: "en principe pas de chasse à cette date" }[st.level];
        return n + " : " + lv;
      },
      genericAdvice: "Les dates exactes dépendent de l'arrêté de chaque préfecture : consultez celui de votre département.",
      seasonLines: function (n, st) {
        if (st.stale) return n + " : règles de chasse non mises à jour pour cette saison, prudence tous les jours";
        var lv = { battue: "battues possibles aujourd'hui", open: "chasse ouverte aujourd'hui", stalk: "chasse à l'affût ou à l'approche seulement",
                   suspended: "chasse à tir suspendue aujourd'hui (sauf exceptions)", closed: "pas de chasse aujourd'hui" }[st.level];
        return n + " : " + lv;
      },
      seasonAdvice: "En forêt et en lisière, cherchez les panneaux jaunes « Chasse en cours » ou « Battue en cours » et changez d'itinéraire.",
      rulesHint: "Cliquez sur un département pour lire les règles de chasse de la préfecture.",
      leadBanner: "Du 15 avril au 30 juin, en bois et forêts, les chiens doivent être tenus en laisse en dehors des allées forestières (arrêté du 16 mars 1955).",
      harvestBanner: "Vendanges : plus de monde, de machines et de tracteurs dans les vignes.",
      forest: function (name, dom) { return (dom ? "Forêt domaniale (ONF)" : "Forêt publique (ONF)") + " : " + esc(name); },
      onfToday: "Chasse prévue aujourd'hui dans cette forêt (calendrier ONF).",
      onfNot: "Pas de chasse ONF prévue aujourd'hui ici, mais prudence en lisière.",
      leadNote: "Laisse obligatoire hors des allées forestières jusqu'au 30 juin.",
      sprayNote: "Traitements possibles dans les vignes : évitez que votre chien broute l'herbe des rangs.",
      harvestNote: "Vendanges en cours dans les vignes proches."
    },
    en: {
      levels: ["Not bothered", "A little", "Worried", "Very worried"],
      triggers: { pd: "Other dogs and people", lv: "Livestock (cattle, sheep, horses)", bk: "Bikes",
                  bg: "Bangs (shooting, bird scarers)", tr: "Traffic noise", ch: "Hunting" },
      short: { pd: "Dogs/people", lv: "Livestock", bk: "Bikes", bg: "Bangs", tr: "Traffic", ch: "Hunting" },
      flags: { big: "Large or busy car park", reserve: "Nature reserve nearby: check the dog rules",
               noparking: "No mapped car park" },
      pathWords: /^(footway|path|track|bridleway|cycleway|steps|chemin|sentier)$/i,
      path: "Path", you: "You",
      lookingUp: function (s) { return "Looking up " + s + "…"; },
      notCovered: function () {
        return TILES ? "Sorry, the finder doesn't cover that area. It covers mainland France and Corsica."
                     : "Sorry, the finder doesn't cover that area yet. It covers about 30 km around Mâcon and Cluny.";
      },
      noGeo: "Your browser can't share a location. Please enter a town or postcode.",
      finding: "Finding your location…", yourLocation: "your location",
      geoRefused: "Location wasn't shared. Please enter a town or postcode instead.",
      loadingNear: function (l) { return "Loading paths near " + l + "…"; },
      dataFailed: "Sorry, the walk data didn't load. Please try again in a moment.",
      showing: function (l) { return "Showing quieter paths and start points near " + l + "."; },
      noneNear: function (k, l) { return "No start points with enough quieter path within " + k + " km of " + l + ". Try easing a slider."; },
      listLine: function (d, q, m) { return num(d, 1) + " km away · " + num(q, 1) + " km of quieter path within 1.5 km · average score " + Math.round(m); },
      showOnMap: "Show on map", directions: "Directions",
      quietNearby: function (q) { return num(q, 1) + " km of quieter path nearby"; },
      popupLine: function (s, len) { return "Score " + s + " · " + num(len / 1000, 2) + " km"; },
      noMap: "The map couldn't load in this browser.",
      unavailable: "Sorry, the walk finder isn't available right now. Please try again later.",
      updated: function (b) { return " Data updated " + dmy(b) + "."; },
      areaButton: "Search this area", areaLabel: "this area", searchCentre: "Search centre",   // S398
      notFound: "I can't find that town. Check the spelling or try the postcode.",
      choose: "Several towns match: pick yours.",
      empty: "Please enter a town or a postcode.",
      parkingNear: "Parking near ", parking: "Parking",
      seasonOpen: "Hunting season is open.",
      seasonLikely: "The hunting season is probably open.",
      genericLines: function (n, st) {   // S396: départements without hand-entered rules
        var lv = { battue: "drive hunts probably possible today", open: "hunting probably open today",
                   stalk: "stalking from hides possible (usual dates)", closed: "normally no hunting on this date" }[st.level];
        return n + ": " + lv;
      },
      genericAdvice: "Exact dates depend on each préfecture's order: check the one for your département (in French).",
      seasonLines: function (n, st) {
        if (st.stale) return n + ": hunting rules not updated for this season, take care every day";
        var lv = { battue: "drive hunts possible today", open: "hunting open today", stalk: "stalking from hides only",
                   suspended: "shooting suspended today (with exceptions)", closed: "no hunting today" }[st.level];
        return n + ": " + lv;
      },
      seasonAdvice: "In and near woods, look out for yellow \"Chasse en cours\" or \"Battue en cours\" signs and change your route.",
      rulesHint: "Click a département to read the préfecture's hunting rules (in French).",
      leadBanner: "From 15 April to 30 June, dogs in woods and forests must be on a lead away from forest tracks (French law, 1955).",
      harvestBanner: "Grape harvest: more people, machines and tractors in the vineyards.",
      forest: function (name, dom) { return (dom ? "State forest (ONF)" : "Public forest (ONF)") + ": " + esc(name); },
      onfToday: "A hunt is planned in this forest today (ONF calendar).",
      onfNot: "No ONF hunt planned here today, but take care near the edges.",
      leadNote: "Dogs on a lead off the forest tracks until 30 June.",
      sprayNote: "Vines may have been sprayed: don't let your dog graze the grass between the rows.",
      harvestNote: "Grape harvest under way in nearby vineyards."
    }
  }[LANG];

  var rules = null, forests = {}, communes = [], states = {}, harvest = false;
  var communesP = null, pointDept = null;   // S396 tile mode

  function stateFor(dept, forestId) {
    var k = dept + "|" + (forestId || "");
    if (!(k in states)) states[k] = R.stateOn(rules, TILES ? (dept || "") : (dept || "71"), TODAY, forestId || null);
    return states[k];
  }

  function chasse(row) {   // 0-100
    var st = stateFor(row[11], row[12]);
    return R.chasseValue(rules, st, row[9] || 0, row[12] || null);
  }

  // ---------------------------------------------------------------- places
  function norm(s) {
    return String(s).normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase()
      .replace(/\bst(e?)\b\.?/g, "saint$1").replace(/[-'’]/g, " ").replace(/\s+/g, " ").trim();
  }

  function findPlace(raw, api) {
    var q = String(raw || "").trim(), box = document.getElementById("qwf-choices");
    box.innerHTML = "";
    if (!q) { api.status(TXT.empty, true); return; }
    var hits;
    if (/^\d{5}$/.test(q)) {
      hits = communes.filter(function (c) { return c[2].indexOf(q) >= 0; });
    } else {
      var n = norm(q);
      hits = communes.filter(function (c) { return c.n === n; });
      if (!hits.length) hits = communes.filter(function (c) { return c.n.indexOf(n) === 0; });
      if (!hits.length && n.length >= 3) hits = communes.filter(function (c) { return c.n.indexOf(n) >= 0; });
    }
    hits.sort(function (a, b) { return b[5] - a[5]; });
    if (!hits.length) { api.status(TXT.notFound, true); return; }
    if (hits.length === 1) { go(hits[0], api); return; }
    api.status(TXT.choose);
    hits.slice(0, 8).forEach(function (c) {
      var b = document.createElement("button");
      b.type = "button"; b.className = "qwf-choice";
      b.textContent = c[0] + " (" + c[2][0] + ")";
      b.addEventListener("click", function () { box.innerHTML = ""; go(c, api); });
      box.appendChild(b);
    });
  }

  function useCommunes(doc) {
    communes = doc.communes.map(function (c) { c.n = norm(c[0]); return c; });
    return communes;
  }

  function loadCommunes() {   // S396 tile mode: national file, fetched once, retried after a failure
    if (!communesP) {
      communesP = fetch(P.communes, { credentials: "omit" }).then(function (r) {
        if (!r.ok) throw new Error("communes");
        return r.json();
      }).then(useCommunes);
      communesP.catch(function () { communesP = null; });
    }
    return communesP;
  }

  function findPlaceTiles(raw, api) {
    if (communes.length) { findPlace(raw, api); return; }
    api.status(TXT.lookingUp(String(raw || "").trim()));
    loadCommunes().then(function () { findPlace(raw, api); }, function () { api.status(TXT.dataFailed, true); });
  }

  function pointSet(pt) {   // S396: the hunting banner follows the visitor's département
    loadCommunes().then(function () {   // callbacks on one promise run in order: the last search wins
      var c = nearestCommune(pt[0], pt[1], 15);
      pointDept = c ? c[1].slice(0, 2) : "";   // INSEE code: "71270", "2A004"
      banners();
    }, function () {});
  }

  function tileLoaded(t, url) {   // S396: per-tile forests.json; ids repeat across tiles with equal values
    return fetch(url + "forests.json", { credentials: "omit" }).then(function (r) {
      return r.ok ? r.json() : {};
    }).then(function (f) {
      Object.keys(f).forEach(function (k) { forests[k] = f[k]; });
    }, function () { /* no forest names for this tile; the paths still show */ });
  }

  function go(c, api) {
    api.setPoint([c[3], c[4]], c[0], "commune");   // setPoint reports the search itself
  }

  function nearestCommune(lat, lon, maxKm) {
    var best = null, bd = maxKm * maxKm;
    communes.forEach(function (c) {
      var dy = (c[3] - lat) * 110.54, dx = (c[4] - lon) * 76.8, d = dx * dx + dy * dy;
      if (d < bd) { bd = d; best = c; }
    });
    return best;
  }

  function near(place) {   // "Parking près de" + place, with French de + le/les -> du/des
    if (LANG === "fr") {
      if (/^Le /.test(place)) return "Parking près du " + place.slice(3);
      if (/^Les /.test(place)) return "Parking près des " + place.slice(4);
    }
    return TXT.parkingNear + place;
  }

  function startName(st) {
    var nm = st.name || "";
    var m = /^Parking near (.+)$/.exec(nm);
    var place = m ? m[1] : null;
    if (place && /^(le )?bourg$/i.test(place) || /^(le )?bourg$/i.test(nm)) {   // "Le Bourg" says nothing
      var c = nearestCommune(st.lat, st.lon, 3);
      if (c) { if (place) place = c[0]; else nm = c[0]; }
    }
    if (place) return near(place);
    return nm === "Parking" ? TXT.parking : nm;
  }

  // ---------------------------------------------------------------- notes
  function popupExtra(r) {
    var out = [];
    if (r[12] && forests[r[12]]) {
      var f = forests[r[12]];
      out.push(TXT.forest(f[0], f[1]));
      var st = stateFor(r[11], r[12]);
      if ("onf_listed_day" in st) out.push(st.onf_listed_day ? TXT.onfToday : TXT.onfNot);
    }
    var lr = stateFor(r[11], null);
    if (lr.lead_rule && r[9] > 0) out.push(TXT.leadNote);
    if (r[10] > 0) {
      var sp = rules.vineyards.spraying;
      var md = TODAY.slice(5);
      if (sp && sp.from <= md && md <= sp.to) out.push(TXT.sprayNote);
      if (harvest) out.push(TXT.harvestNote);
    }
    return out.length ? '<p class="qwf-notes">' + out.join("<br>") + "</p>" : "";
  }

  function value(key, row) {
    if (key === "ch") return chasse(row);
    if (key === "pd") {   // grape harvest: vine x 0.6 adds to people (spec §4.3)
      var v = row[1] + (harvest ? rules.vineyards.harvest_people_weight * (row[10] || 0) : 0);
      return Math.min(100, v);
    }
    return 0;
  }

  // ---------------------------------------------------------------- banners
  function deptLink(d) {   // new tab, so the visitor keeps their map and sliders
    return '<a href="' + esc(HUNT_URLS[d]) + '" target="_blank" rel="noopener noreferrer">' +
      esc(DEPT_NAMES[d] + " (" + d + ")") + "</a>";
  }

  function bannersTiles(box) {   // S396: one line, for the visitor's département
    var html = [], d = pointDept, st = stateFor(d || "", null);
    var covered = !!d && rules.coverage_depts.indexOf(d) >= 0;
    if (st.stale || st.level !== "closed") {
      var line = !d ? "" : covered ? deptLink(d) + esc(TXT.seasonLines("", st))
                                   : esc((DEPT_NAMES[d] || d) + " (" + d + ")" + TXT.genericLines("", st));
      html.push('<div class="qwf-banner qwf-banner-hunt"><b>' + (st.generic ? TXT.seasonLikely : TXT.seasonOpen) + "</b>" +
        (line ? "<ul><li>" + line + "</li></ul>" : "") +
        "<p>" + esc(TXT.seasonAdvice) + "</p><p>" + esc(covered ? TXT.rulesHint : TXT.genericAdvice) + "</p></div>");
    }
    if (st.lead_rule) html.push('<div class="qwf-banner qwf-banner-lead">' + esc(TXT.leadBanner) + "</div>");
    if (harvest && covered) html.push('<div class="qwf-banner qwf-banner-harvest">' + esc(TXT.harvestBanner) + "</div>");   // S397
    box.innerHTML = html.join("");
  }

  function banners() {
    var box = document.getElementById("qwf-banners");
    if (!box) return;
    if (TILES) { bannersTiles(box); return; }
    var html = [];
    var lines = ["71", "69", "01"].map(function (d) { return [d, stateFor(d, null)]; });
    var hunting = lines.some(function (x) { return x[1].stale || x[1].level !== "closed"; });
    if (hunting) {
      html.push('<div class="qwf-banner qwf-banner-hunt"><b>' + TXT.seasonOpen + "</b><ul>" +
        lines.map(function (x) {   // seasonLines("") gives just the separator and the level
          return "<li>" + deptLink(x[0]) + esc(TXT.seasonLines("", x[1])) + "</li>";
        }).join("") +
        "</ul><p>" + esc(TXT.seasonAdvice) + "</p><p>" + esc(TXT.rulesHint) + "</p></div>");
    }
    if (lines[0][1].lead_rule) html.push('<div class="qwf-banner qwf-banner-lead">' + esc(TXT.leadBanner) + "</div>");
    if (harvest) html.push('<div class="qwf-banner qwf-banner-harvest">' + esc(TXT.harvestBanner) + "</div>");
    box.innerHTML = html.join("");
  }

  // ---------------------------------------------------------------- config
  var ready = TILES ? fetch(P.rules, { credentials: "omit" }).then(function (r) {
    if (!r.ok) throw new Error("rules");
    return r.json();
  }).then(function (res) {
    rules = res;
    harvest = stateFor("", null).harvest;
    banners();
    loadCommunes().catch(function () { /* retried by the first search */ });
  }) : Promise.all([
    fetch(P.rules, { credentials: "omit" }).then(function (r) { if (!r.ok) throw new Error("rules"); return r.json(); }),
    fetch(P.communes, { credentials: "omit" }).then(function (r) { if (!r.ok) throw new Error("communes"); return r.json(); }),
    fetch(P.data + "forests.json", { credentials: "omit" }).then(function (r) { return r.ok ? r.json() : {}; })
  ]).then(function (res) {
    rules = res[0];
    useCommunes(res[1]);
    forests = res[2] || {};
    harvest = stateFor("71", null).harvest;
    banners();
  });

  window.QWF = {
    data: P.data, basemap: P.basemap, assets: P.assets, storagePrefix: "qwf-fr-",
    searchInput: "qwf-place",
    text: TXT,
    triggers: [{ key: "pd", def: 3 }, { key: "lv", def: 2 }, { key: "bk", def: 2 }, { key: "bg", def: 2 },
               { key: "tr", def: 1 }, { key: "ch", def: 3 }],
    own: { pd: true },
    value: value,
    findPlace: TILES ? findPlaceTiles : findPlace,
    startName: startName,
    popupExtra: popupExtra,
    ready: ready
  };
  if (TILES) {   // S396
    window.QWF.tiles = TILES;
    window.QWF.tileLoaded = tileLoaded;
    window.QWF.pointSet = pointSet;
    if (P.centre) window.QWF.centre = P.centre;
    if (P.zoom) window.QWF.zoom = P.zoom;
  }
})();
