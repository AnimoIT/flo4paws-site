#!/usr/bin/env python3
"""Quiet Walks loop planner, prototype (S388). Pure standard library.

Builds a walking network from the quietwalks caches and plans circular walks from a
start point that keep to the paths the visitor's own trigger settings score as quietest.

  python3 qw_planner.py build ROOT GRAPH.pkl
      ROOT holds quietwalks/cache/paths_*.json, s388/cache/roads_*.json and
      quietwalks/data/uk/v1/{index.json,chunks/,starts.json} (the zooscape layout).
  python3 qw_planner.py plan GRAPH.pkl LAT LON MILES [pd lv bk bg tr] > loops.geojson
      Levels 0-3 per trigger, as the finder's sliders (default 3 2 2 2 1).

How it works
- Nodes are the points where ways meet. OSM node ids are not in the cache, but ways that
  share a node come back with identical coordinates (S387 P0 recon: 81,814 UK junctions),
  so junctions are found by matching coordinates.
- Paths carry the finder's five trigger values (0-100) from the published chunks. Quiet
  lanes carry fixed values by road class: they are connectors, never the point of a walk.
- The score of a way uses exactly the finder's formula, so "quiet" means the same thing
  on the map and in a planned walk.
- Edge cost = length x (1 + RISK_W x risk^2), risk = 1 - score/100; roads x ROAD_W more.
- A loop is start -> A -> B -> start, with A and B about a third of the distance out in
  different directions. Each leg is a cheapest path; edges already used cost REUSE_W more,
  so the walk comes back a different way where it can.
"""
import glob
import heapq
import json
import math
import os
import pickle
import sys

SEV = [0, 0.35, 0.7, 1.0]
KEYS = ["pd", "lv", "bk", "bg", "tr"]
RISK_W = 6.0        # how strongly a low score lengthens a path's cost
ROAD_W = 1.6        # extra cost on any road, on top of its score
REUSE_W = 4.0       # extra cost on an edge already walked in this loop
SNAP_M = 400        # how far from the start a network point may be
TOL = 0.2           # a loop may be this much longer or shorter than asked
# Fixed trigger values (0-100) for road connectors, by class: [pd, lv, bk, bg, tr]
ROAD_VALUES = {
    "tertiary": [60, 10, 40, 10, 95], "unclassified": [40, 20, 30, 10, 70],
    "road": [40, 20, 30, 10, 70], "residential": [80, 5, 30, 5, 60],
    "living_street": [80, 5, 20, 5, 40], "service": [50, 15, 20, 10, 40], "pedestrian": [90, 0, 30, 5, 30],
    # S388: A and B roads, only so the network joins up (Trent bridges); never walked by choice
    "secondary": [60, 10, 50, 10, 100], "secondary_link": [60, 10, 50, 10, 100],
    "primary": [70, 10, 50, 10, 100], "primary_link": [70, 10, 50, 10, 100],
    "trunk": [70, 10, 50, 10, 100], "trunk_link": [70, 10, 50, 10, 100],
}
MAJOR_W = 4.0       # extra cost on A/B roads, on top of ROAD_W
LINK_M = 8          # join a dead end to another way's point this close (mapping slop)
STUB_VALUES = [40, 20, 20, 10, 30]   # S388: path stubs under 20 m the finder doesn't score (19,978 in the UK)
REUSE_Q = 100       # quality points lost per 100% of the loop walked twice
SHOOT_FADE_M = 300  # S388: a known shoot's bangs fade to nothing this far beyond its ring


def in_season(when, day):
    """UK game season, roughly: 1 Sep (partridge) to 1 Feb (pheasant ends). day = datetime.date."""
    if when == "year":
        return True
    return day.month >= 9 or day.month == 1 or (day.month == 2 and day.day == 1)
KX = 111320 * math.cos(math.radians(52.95))
KY = 110540


def key(lat, lon):
    return (round(lat, 7), round(lon, 7))


def dist_m(a, b):
    dx = (a[1] - b[1]) * KX
    dy = (a[0] - b[0]) * KY
    return math.hypot(dx, dy)


def load_elements(pattern):
    ways = {}
    for fn in sorted(glob.glob(pattern)):
        with open(fn) as f:
            for el in json.load(f).get("elements", []):
                if el.get("type") == "way" and el.get("geometry"):
                    ways[el["id"]] = el
    return ways


def build(root, out):
    v1 = os.path.join(root, "quietwalks", "data", "uk", "v1")
    vals, names = {}, {}
    for fn in glob.glob(os.path.join(v1, "chunks", "*.json")):
        with open(fn) as f:
            for r in json.load(f):
                vals[r[0]] = r[1:6]
                names[r[0]] = r[7]
    paths = load_elements(os.path.join(root, "quietwalks", "cache", "paths_*.json"))
    roads = load_elements(os.path.join(root, "s388", "cache", "roads_*.json"))
    for wid, el in load_elements(os.path.join(root, "quietwalks", "cache", "features_*.json")).items():
        if el.get("tags", {}).get("highway") in ("secondary", "secondary_link", "primary", "primary_link",
                                                  "trunk", "trunk_link"):
            roads[wid] = el                              # motorways never
    ways = []          # (way_id, kind, values, name, coords)
    stubs = side = 0
    for wid, el in paths.items():
        t = el.get("tags", {})
        if wid in vals:                                  # scored, inside the coverage
            ways.append((wid, "path", vals[wid], names.get(wid, ""), el["geometry"]))
        elif t.get("access") in ("private", "no") or t.get("foot") in ("no", "private") or t.get("dog") == "no":
            continue
        elif t.get("footway") in ("sidewalk", "crossing"):  # beside or across traffic: a connector, like a lane
            ways.append((wid, "road", ROAD_VALUES["residential"], "pavement" if t.get("footway") == "sidewalk"
                         else "road crossing", el["geometry"]))
            side += 1
        else:                                            # short stubs and paths just outside: join things up
            ways.append((wid, "path", STUB_VALUES, t.get("name") or t.get("highway", "path"), el["geometry"]))
            stubs += 1
    skipped = 0
    for wid, el in roads.items():
        t = el.get("tags", {})
        if wid in vals or t.get("access") in ("private", "no") or t.get("foot") in ("no", "private"):
            skipped += 1
            continue
        hw = t.get("highway", "")
        if t.get("highway") in ("motorway", "motorway_link") or t.get("area") == "yes":
            skipped += 1
            continue
        ways.append((wid, "major" if hw in ("secondary", "secondary_link", "primary", "primary_link", "trunk",
                                            "trunk_link") else "road", ROAD_VALUES.get(hw, ROAD_VALUES["unclassified"]),
                     t.get("name") or hw.replace("_", " "), el["geometry"]))
    use = {}
    for _, _, _, _, g in ways:
        pts = [key(p["lat"], p["lon"]) for p in g if p]
        for c in set(pts):
            use[c] = use.get(c, 0) + 1
        for c in (pts[0], pts[-1]):
            use[c] = use.get(c, 0) + 1                   # ends are always nodes
    node_id, coords = {}, []
    edges = []        # (u, v, length_m, way_index, geometry)
    winfo = []        # per way: (way_id, kind, values, name)
    for wid, kind, v, nm, g in ways:
        wi = len(winfo)
        winfo.append((wid, kind, v, nm))
        pts = [(p["lat"], p["lon"]) for p in g if p]
        seg, length, last = [pts[0]], 0.0, None
        for i, p in enumerate(pts):
            if i:
                length += dist_m(pts[i - 1], p)
                seg.append(p)
            k = key(*p)
            if use.get(k, 0) > 1 or i == len(pts) - 1:
                if k not in node_id:
                    node_id[k] = len(coords)
                    coords.append(p)
                n = node_id[k]
                if last is not None and length > 0:
                    edges.append((last, n, round(length, 1), wi, tuple((round(a, 5), round(b, 5)) for a, b in seg)))
                last, seg, length = n, [p], 0.0
    # join dead ends to a point of another way within LINK_M (paths drawn just short of a lane)
    links = 0
    deg = [0] * len(coords)
    for u, v, _, _, _ in edges:
        deg[u] += 1
        deg[v] += 1
    cell = {}
    for i, c in enumerate(coords):
        cell.setdefault((int(c[0] * 5000), int(c[1] * 3000)), []).append(i)
    edge_way = {}
    for u, v, _, wi, _ in edges:
        edge_way.setdefault(u, set()).add(wi)
        edge_way.setdefault(v, set()).add(wi)
    link_wi = len(winfo)
    winfo.append((0, "link", [20, 10, 10, 5, 20], "link"))
    for i, c in enumerate(coords):
        if deg[i] != 1:
            continue
        gx, gy = int(c[0] * 5000), int(c[1] * 3000)
        best, bd = None, LINK_M
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for j in cell.get((gx + dx, gy + dy), ()):
                    if j == i or edge_way.get(j, set()) & edge_way.get(i, set()):
                        continue
                    d = dist_m(c, coords[j])
                    if d < bd:
                        best, bd = j, d
        if best is not None:
            edges.append((i, best, round(max(bd, 1.0), 1), link_wi, (tuple(round(x, 5) for x in c),
                                                                       tuple(round(x, 5) for x in coords[best]))))
            deg[i] += 1
            links += 1
    adj = [[] for _ in coords]
    for ei, (u, v, _, _, _) in enumerate(edges):
        adj[u].append((v, ei))
        adj[v].append((u, ei))
    # keep the largest connected piece: loops can't use islands
    comp = [-1] * len(coords)
    best, best_c = 0, -1
    for s in range(len(coords)):
        if comp[s] >= 0:
            continue
        stack, n = [s], 0
        comp[s] = s
        while stack:
            x = stack.pop()
            n += 1
            for y, _ in adj[x]:
                if comp[y] < 0:
                    comp[y] = s
                    stack.append(y)
        if n > best:
            best, best_c = n, s
    g = {"coords": coords, "edges": edges, "adj": adj, "ways": winfo,
         "main": [c == best_c for c in comp]}
    with open(out, "wb") as f:
        pickle.dump(g, f, protocol=pickle.HIGHEST_PROTOCOL)
    print(f"ways: {sum(1 for w in winfo if w[1] == 'path')} paths, {sum(1 for w in winfo if w[1] == 'road')} lanes, "
          f"{sum(1 for w in winfo if w[1] == 'major')} A/B roads ({skipped} skipped); {stubs} stubs, {side} pavements; {links} gap links; nodes {len(coords)}; edges {len(edges)}; largest piece {best} nodes "
          f"({100 * best / max(1, len(coords)):.0f}%)", file=sys.stderr)


def way_score(values, levels):
    wsum = mean = worst = 0.0
    for k, f in zip(KEYS, values):
        s = SEV[levels[k]]
        wsum += s
        mean += s * f / 100
        worst = max(worst, s * f / 100)
    if wsum == 0:
        return 100
    return round(100 * (1 - (0.5 * worst + 0.5 * mean / wsum)))


class Planner:
    def __init__(self, g, levels, shoots=(), day=None):
        """shoots: [{lat, lon, radius_m, when, name}] marked by hand (the map doesn't know private game
        shoots); those in season raise the bangs value of every edge near them."""
        import datetime
        self.g = g
        self.score = [way_score(w[2], levels) for w in g["ways"]]
        day = day or datetime.date.today()
        self.shoots = [sh for sh in shoots if in_season(sh.get("when", "season"), day)]
        self.escore = []                                 # per edge: the way's score, or lower near a shoot
        self.eshoot = []                                 # per edge: (shoot index, metres inside its ring) or None
        for (u, v, ln, wi, geo) in g["edges"]:
            sc, hit = self.score[wi], None
            for k, sh in enumerate(self.shoots):
                d = min(dist_m(pt, (sh["lat"], sh["lon"])) for pt in geo)
                if d < sh["radius_m"] + SHOOT_FADE_M:
                    bang = 100 if d <= sh["radius_m"] else round(100 * (1 - (d - sh["radius_m"]) / SHOOT_FADE_M))
                    vals = list(g["ways"][wi][2])
                    vals[3] = max(vals[3], bang)
                    sc = min(sc, way_score(vals, levels))
                    if d <= sh["radius_m"]:
                        inside = sum(dist_m(a, b) for a, b in zip(geo, geo[1:])
                                     if dist_m(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2), (sh["lat"], sh["lon"])) <= sh["radius_m"])
                        hit = (k, inside)
            self.escore.append(sc)
            self.eshoot.append(hit)
        self.cost = []
        for ei, (u, v, ln, wi, _) in enumerate(g["edges"]):
            risk = 1 - self.escore[ei] / 100
            c = ln * (1 + RISK_W * risk * risk)
            kind = g["ways"][wi][1]
            if kind == "road":
                c *= ROAD_W
            elif kind == "major":
                c *= ROAD_W * MAJOR_W
            self.cost.append(c)

    def snap(self, lat, lon):
        best, bd = None, SNAP_M
        for i, c in enumerate(self.g["coords"]):
            if not self.g["main"][i] or abs(c[0] - lat) > 0.005 or abs(c[1] - lon) > 0.008:
                continue
            d = dist_m(c, (lat, lon))
            if d < bd:
                best, bd = i, d
        return best, bd

    def dijkstra(self, src, max_len, used=None, target=None):
        """Cheapest paths from src, out to max_len metres walked. Returns (cost, prev, walked)."""
        cost = {src: 0.0}
        walked = {src: 0.0}
        prev = {}
        pq = [(0.0, src)]
        edges, adj = self.g["edges"], self.g["adj"]
        while pq:
            c, x = heapq.heappop(pq)
            if c > cost[x]:
                continue
            if x == target:
                break
            for y, ei in adj[x]:
                w = walked[x] + edges[ei][2]
                if w > max_len:
                    continue
                nc = c + self.cost[ei] * (REUSE_W if used and ei in used else 1.0)
                if nc < cost.get(y, 1e18):
                    cost[y], walked[y], prev[y] = nc, w, (x, ei)
                    heapq.heappush(pq, (nc, y))
        return cost, prev, walked

    @staticmethod
    def trace(prev, src, dst):
        out, x = [], dst
        while x != src:
            if x not in prev:
                return None
            x, ei = prev[x][0], prev[x][1]
            out.append(ei)
        return out[::-1]

    def loops(self, lat, lon, miles, want=3):
        start, snap_m = self.snap(lat, lon)
        if start is None:
            return {"error": "no path within %d m of that point" % SNAP_M}
        D = miles * 1609.34
        coords = self.g["coords"]
        cost0, prev0, walked0 = self.dijkstra(start, D * 0.55)
        # turnaround candidates: about a third of the way round, best value per direction
        sectors = {}
        for n, w in walked0.items():
            if 0.18 * D <= w <= 0.36 * D and len(self.g["adj"][n]) >= 3:
                c = coords[n]
                bearing = math.degrees(math.atan2((c[1] - coords[start][1]) * KX, (c[0] - coords[start][0]) * KY)) % 360
                sec = int(bearing // 30)
                ratio = cost0[n] / max(w, 1)
                if sec not in sectors or ratio < sectors[sec][0]:
                    sectors[sec] = (ratio, n, bearing)
        cands = sorted(sectors.values())[:10]
        found = []
        for i, (_, a, ba) in enumerate(cands):
            leg1 = self.trace(prev0, start, a)
            if not leg1:
                continue
            used1 = set(leg1)
            costA, prevA, walkedA = self.dijkstra(a, D * 0.6, used1)
            for (_, b, bb) in cands:
                gap = abs((bb - ba + 180) % 360 - 180)
                if b == a or not 50 <= gap <= 160 or b not in prevA:
                    continue
                leg2 = self.trace(prevA, a, b)
                if not leg2:
                    continue
                used2 = used1 | set(leg2)
                so_far = sum(self.g["edges"][e][2] for e in leg1 + leg2)
                if so_far >= D * (1 + TOL):
                    continue
                # generous cap: the cheapest way home may be longer than the straight line;
                # the final length check below decides
                costB, prevB, _ = self.dijkstra(b, D, used2, target=start)
                leg3 = self.trace(prevB, b, start)
                if not leg3:
                    continue
                found.append(self.describe(leg1 + leg2 + leg3, start, D))
        for f in found:                                   # prefer loops near the asked length
            f["quality"] = round(f["quality"] - 30 * abs(f["length_m"] - D) / D, 1)
        close = [f for f in found if abs(f["length_m"] - D) <= TOL * D]
        note = None
        if not close:                                     # e.g. a start inside a busy village: best effort
            close = [f for f in found if abs(f["length_m"] - D) <= 2 * TOL * D]
            note = "longer or shorter than asked: no quiet loop of that length starts here"
        found = sorted(close, key=lambda f: -f["quality"])
        picked = []
        for f in found:
            s = set(f["edges"])
            if all(len(s & set(p["edges"])) / len(s | set(p["edges"])) < 0.5 for p in picked):
                picked.append(f)
            if len(picked) == want:
                break
        return {"start": coords[start], "snap_m": round(snap_m), "asked_m": round(D),
                "candidates": len(found), "note": note, "loops": picked}

    def describe(self, route, start, D):
        edges, ways = self.g["edges"], self.g["ways"]
        length = sum(edges[e][2] for e in route)
        seen, reused = set(), 0.0
        for e in route:
            if e in seen:
                reused += edges[e][2]
            seen.add(e)
        avg = sum(self.escore[e] * edges[e][2] for e in route) / length
        road = sum(edges[e][2] for e in route if ways[edges[e][3]][1] in ("road", "major"))
        worst = min(route, key=lambda e: self.escore[e])
        # orient each edge's geometry along the route
        line, node = [], start
        for e in route:
            u, v, _, _, geo = edges[e]
            pts = list(geo) if u == node else list(reversed(geo))
            node = v if u == node else u
            line.extend(pts if not line else pts[1:])
        stretches = []                                   # named road and low-score stretches, merged
        for e in route:
            wi = edges[e][3]
            kind, nm, sc = ways[wi][1], ways[wi][3], self.escore[e]
            if kind in ("road", "major") or (kind == "path" and sc < 55):
                tag = ({"road": "lane", "major": "main road"}.get(kind, "busier path"), nm, sc)
                if stretches and stretches[-1][0] == tag:
                    stretches[-1][1] += edges[e][2]
                else:
                    stretches.append([tag, edges[e][2]])
        warn = [f"{round(m)} m on {t[1] or t[0]} ({t[0]}, score {t[2]})" for t, m in stretches if m >= 40]
        shot = {}
        for e in route:
            if self.eshoot[e]:
                k, m = self.eshoot[e]
                shot[k] = shot.get(k, 0) + m
        warn = [f"Passes a known shoot{(' (' + self.shoots[k].get('name') + ')') if self.shoots[k].get('name') else ''} "
                f"for {round(m)} m: in the shooting season" for k, m in shot.items()] + warn
        quality = avg - REUSE_Q * reused / length - 15 * road / length
        return {"edges": route, "length_m": round(length), "avg_score": round(avg, 1),
                "worst_score": self.escore[worst], "road_m": round(road), "reused_m": round(reused),
                "shoot_m": round(sum(shot.values())),
                "quality": round(quality, 1), "warnings": warn[:8], "line": line}


def main():
    if len(sys.argv) >= 4 and sys.argv[1] == "build":
        build(sys.argv[2], sys.argv[3])
        return
    if len(sys.argv) >= 6 and sys.argv[1] == "plan":
        with open(sys.argv[2], "rb") as f:
            g = pickle.load(f)
        lv = [int(x) for x in sys.argv[6:11]] or [3, 2, 2, 2, 1]
        p = Planner(g, dict(zip(KEYS, lv)))
        res = p.loops(float(sys.argv[3]), float(sys.argv[4]), float(sys.argv[5]))
        feats = []
        for i, lp in enumerate(res.get("loops", [])):
            props = {k: v for k, v in lp.items() if k not in ("line", "edges")}
            props["rank"] = i + 1
            feats.append({"type": "Feature", "properties": props,
                          "geometry": {"type": "LineString", "coordinates": [[b, a] for a, b in lp["line"]]}})
        meta = {k: v for k, v in res.items() if k != "loops"}
        json.dump({"type": "FeatureCollection", "meta": meta, "features": feats}, sys.stdout)
        return
    raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
