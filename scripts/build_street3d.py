#!/usr/bin/env python3
"""Build the data file for the 3D street view (manvi/public/street3d.html).

Fetches buildings, streets, rail, trees and mapped surveillance devices around
Union Square (Geary St & Stockton St) from OpenStreetMap, projects them to
local metres, and writes manvi/public/street3d-data.json.

It also checks that every policy quote shown on the page appears word for word
in the source document, the same rule build_heatmap.py follows. A quote that
isn't found stops the build.

Usage:
  python3 scripts/build_street3d.py                 # fetch fresh from Overpass
  python3 scripts/build_street3d.py --raw area.json # reuse a saved response
"""
import argparse
import json
import math
import re
import sys
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "manvi" / "public" / "street3d-data.json"

# South, west, north, east. Union Square plus about two blocks on every side (~615 m by ~645 m).
BBOX = (37.7850, -122.4110, 37.7908, -122.4040)
OVERPASS = "https://overpass-api.de/api/interpreter"

# Quotes shown on the page. Each must appear in its source, ignoring line breaks.
QUOTES = [
    {
        "id": "retention",
        "file": "data/sf-surveillance-inventory/sfpd_alpr_stp.txt",
        "label": "SFPD plate reader policy",
        "text": "ALPR data are cleared after 1 year from capture unless associated with a criminal investigation.",
    },
    {
        "id": "map_secret",
        "file": "data/annual-reports/sfpd_alpr_annual_2024.txt",
        "label": "SFPD 2024 annual plate reader report",
        "text": "The department has asserted all privileges available by law to maintain confidentiality as to the compiled ALPR map depicting the location of all installed ALPR cameras.",
    },
    {
        "id": "audits",
        "file": "data/annual-reports/sfpd_alpr_annual_2024.txt",
        "label": "SFPD 2024 annual plate reader report",
        "text": "Has your department conducted any internal audits of the technology? No",
    },
    {
        "id": "count",
        "file": "data/annual-reports/sfpd_alpr_annual_2024.txt",
        "label": "SFPD 2024 annual plate reader report",
        "text": "The department currently has approximately 300 ALPR cameras not including mobile. Total deployment is expected to be 400.",
    },
]

ROAD_WIDTH = {"primary": 16, "secondary": 13, "tertiary": 11, "tertiary_link": 7,
              "residential": 8, "unclassified": 8, "living_street": 6, "service": 5,
              "busway": 7, "pedestrian": 6}


def norm(s):
    return re.sub(r"\s+", " ", s).strip()


def check_quotes():
    out = []
    for q in QUOTES:
        src = norm((ROOT / q["file"]).read_text(encoding="utf-8", errors="ignore"))
        if norm(q["text"]) not in src:
            sys.exit(f"Quote '{q['id']}' not found word for word in {q['file']}. Not publishing.")
        out.append({**q, "verified": True})
    return out


def fetch():
    s, w, n, e = BBOX
    b = f"{s},{w},{n},{e}"
    q = (f"[out:json][timeout:90];(way[building]({b});relation[building]({b});"
         f"way[\"building:part\"]({b});way[highway]({b});way[leisure=park]({b});"
         f"way[railway]({b});node[man_made=surveillance]({b});node[natural=tree]({b});"
         f"node[highway=traffic_signals]({b}););out body;>;out skel qt;")
    req = urllib.request.Request(OVERPASS, data=urllib.parse.urlencode({"data": q}).encode(),
                                 headers={"User-Agent": "watchtheflock-street3d/1.0"})
    with urllib.request.urlopen(req, timeout=150) as r:
        return json.load(r)


def first_mapped(node_id):
    """Date a volunteer first added this device to OpenStreetMap, or None if offline."""
    try:
        req = urllib.request.Request(f"https://api.openstreetmap.org/api/0.6/node/{node_id}/history.json",
                                     headers={"User-Agent": "watchtheflock-street3d/1.0"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.load(r)["elements"][0]["timestamp"][:10]
    except Exception:
        return None


def num(v, default=None):
    if v is None:
        return default
    m = re.match(r"[-+]?\d*\.?\d+", str(v).replace(",", "."))
    if not m:
        return default
    x = float(m.group())
    if "ft" in str(v) or "'" in str(v):
        x *= 0.3048
    return x


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw")
    args = ap.parse_args()
    quotes = check_quotes()
    raw = json.load(open(args.raw)) if args.raw else fetch()
    els = raw["elements"]
    nodes = {e["id"]: (e["lat"], e["lon"]) for e in els if e["type"] == "node"}
    ways = {e["id"]: e for e in els if e["type"] == "way"}

    # Origin: the node Geary Street and Stockton Street share.
    def street_nodes(name):
        return {nid for w in ways.values() if w.get("tags", {}).get("name") == name
                and w["tags"].get("highway") for nid in w["nodes"]}
    shared = street_nodes("Geary Street") & street_nodes("Stockton Street")
    if shared:
        o = nodes[sorted(shared)[0]]
    else:
        o = (37.78775, -122.40750)
    lat0, lon0 = o
    kx = 111320 * math.cos(math.radians(lat0))
    ky = 110574

    def xy(nid):
        la, lo = nodes[nid]
        return [round((lo - lon0) * kx, 2), round(-(la - lat0) * ky, 2)]  # x east, z south

    def pts(w):
        return [xy(n) for n in w["nodes"] if n in nodes]

    def height(t):
        h = num(t.get("height"))
        if h is None and t.get("building:levels"):
            h = num(t["building:levels"], 3) * 3.4 + 1
        return h

    buildings = []
    part_centroids = []
    for w in ways.values():
        t = w.get("tags", {})
        if "building:part" in t:
            p = pts(w)
            if len(p) < 4:
                continue
            h = height(t) or 10
            buildings.append({"pts": p, "h": round(h, 1), "min": round(num(t.get("min_height"), 0), 1),
                              "name": t.get("name"), "part": True})
            part_centroids.append((sum(a for a, _ in p) / len(p), sum(b for _, b in p) / len(p)))

    def contains(poly, x, z):
        inside = False
        j = len(poly) - 1
        for i in range(len(poly)):
            xi, zi = poly[i]
            xj, zj = poly[j]
            if (zi > z) != (zj > z) and x < (xj - xi) * (z - zi) / (zj - zi + 1e-12) + xi:
                inside = not inside
            j = i
        return inside

    def underground(t):
        # OSM often draws underground subway stations as building outlines; they aren't above ground.
        return (t.get("building") == "train_station" or t.get("location") == "underground"
                or str(t.get("layer", "0")).startswith("-"))

    def add_building(p, t):
        if len(p) < 4 or underground(t):
            return
        if t.get("building") == "roof":  # canopy: a thin slab, not a solid block
            top = height(t) or 4
            buildings.append({"pts": p, "h": round(top, 1), "min": round(top - 0.4, 1), "name": t.get("name"), "kind": "roof"})
            return
        # Skip an outline that has building:parts inside it; the parts carry the shape.
        if any(contains(p, cx, cz) for cx, cz in part_centroids):
            return
        h = height(t) or 10
        buildings.append({"pts": p, "h": round(h, 1), "min": round(num(t.get("min_height"), 0), 1),
                          "name": t.get("name") or t.get("brand"), "kind": t.get("building")})

    for w in ways.values():
        t = w.get("tags", {})
        if "building" in t and "building:part" not in t:
            add_building(pts(w), t)

    for r in (e for e in els if e["type"] == "relation"):
        t = r.get("tags", {})
        if "building" not in t:
            continue
        segs = [ways[m["ref"]]["nodes"] for m in r.get("members", [])
                if m["type"] == "way" and m.get("role") == "outer" and m["ref"] in ways]
        rings = []
        while segs:
            ring = list(segs.pop(0))
            changed = True
            while changed and ring[0] != ring[-1]:
                changed = False
                for i, s in enumerate(segs):
                    if s[0] == ring[-1]:
                        ring += s[1:]
                    elif s[-1] == ring[-1]:
                        ring += s[::-1][1:]
                    elif s[-1] == ring[0]:
                        ring = s[:-1] + ring
                    elif s[0] == ring[0]:
                        ring = s[::-1][:-1] + ring
                    else:
                        continue
                    segs.pop(i)
                    changed = True
                    break
            rings.append(ring)
        for ring in rings:
            add_building([xy(n) for n in ring if n in nodes], t)

    roads, crossings, rails, parks = [], [], [], []
    for w in ways.values():
        t = w.get("tags", {})
        hw = t.get("highway")
        if hw in ROAD_WIDTH:
            lanes = num(t.get("lanes"))
            width = num(t.get("width")) or (lanes * 3.3 + 2 if lanes else ROAD_WIDTH[hw])
            covered = t.get("tunnel") in ("yes", "building_passage") or str(t.get("layer", "0")).startswith("-")
            roads.append({"pts": pts(w), "w": round(width, 1), "kind": hw, "name": t.get("name"),
                          "service": t.get("service"), "oneway": t.get("oneway") == "yes",
                          "drive": hw not in ("pedestrian", "busway", "service") and t.get("access") != "no" and not covered})
        elif hw == "footway" and t.get("footway") == "crossing":
            crossings.append({"pts": pts(w)})
        if t.get("railway") in ("tram", "light_rail") and t.get("level", "0") == "0" and t.get("tunnel") != "yes":
            rails.append({"pts": pts(w), "kind": "cable" if t.get("cable_tram") else "tram",
                          "name": t.get("name") or ("Powell cable car" if t.get("cable_tram") else None)})
        if t.get("leisure") == "park":
            parks.append({"pts": pts(w), "name": t.get("name")})

    trees, signals, devices = [], [], []
    for e in els:
        if e["type"] != "node" or "tags" not in e:
            continue
        t = e["tags"]
        p = xy(e["id"])
        if t.get("natural") == "tree":
            trees.append(p)
        elif t.get("highway") == "traffic_signals":
            signals.append(p)
        elif t.get("man_made") == "surveillance":
            d = t.get("direction") or t.get("camera:direction")
            devices.append({
                "id": e["id"], "x": p[0], "z": p[1],
                "kind": "alpr" if t.get("surveillance:type") == "ALPR" else "camera",
                "operator": t.get("operator"), "manufacturer": t.get("manufacturer"),
                "camType": t.get("camera:type"), "mount": t.get("camera:mount"),
                "zone": t.get("surveillance:zone"), "scope": t.get("surveillance"),
                "dir": num(d.split(";")[0]) if d else None,
                "height": num(t.get("height")),
            })

    # Name each device by its nearest named street pair.
    named = [r for r in roads if r["name"] and r["drive"]]

    def nearest_streets(x, z):
        best = {}
        for r in named:
            for (ax, az), (bx, bz) in zip(r["pts"], r["pts"][1:]):
                dx, dz = bx - ax, bz - az
                L = dx * dx + dz * dz or 1
                u = max(0, min(1, ((x - ax) * dx + (z - az) * dz) / L))
                dd = math.hypot(ax + u * dx - x, az + u * dz - z)
                if dd < best.get(r["name"], 1e9):
                    best[r["name"]] = dd
        top = sorted(best.items(), key=lambda kv: kv[1])[:2]
        short = [n.replace(" Street", " St").replace(" Avenue", " Ave") for n, _ in top]
        return " near ".join(short)

    driveways = [r for r in roads if r.get("service") == "driveway"]

    def dist_to(r, x, z):
        best = 1e9
        for (ax, az), (bx, bz) in zip(r["pts"], r["pts"][1:]):
            dx, dz = bx - ax, bz - az
            L = dx * dx + dz * dz or 1
            u = max(0, min(1, ((x - ax) * dx + (z - az) * dz) / L))
            best = min(best, math.hypot(ax + u * dx - x, az + u * dz - z))
        return best

    for d in devices:
        d["near"] = nearest_streets(d["x"], d["z"])
        d["atDriveway"] = any(dist_to(r, d["x"], d["z"]) < 12 for r in driveways)
        if d["kind"] == "alpr":
            d["firstMapped"] = first_mapped(d["id"])

    data = {
        "place": "Union Square, San Francisco (Geary St & Stockton St)",
        "origin": {"lat": lat0, "lon": lon0},
        "bbox": BBOX,
        "fetched": date.today().isoformat(),
        "source": "OpenStreetMap contributors, ODbL. Fetched through the Overpass API.",
        "buildings": buildings, "roads": roads, "crossings": crossings, "rails": rails,
        "parks": parks, "trees": trees, "signals": signals, "devices": devices,
        "quotes": quotes,
    }
    OUT.write_text(json.dumps(data, separators=(",", ":")))
    a = [d for d in devices if d["kind"] == "alpr"]
    print(f"Wrote {OUT.relative_to(ROOT)}: {len(buildings)} buildings, {len(roads)} roads, "
          f"{len(devices)} devices ({len(a)} plate readers, "
          f"{sum(1 for d in a if d['operator'] == 'San Francisco Police Department')} SFPD), "
          f"{len(trees)} trees, {len(quotes)} quotes verified. "
          f"{OUT.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
