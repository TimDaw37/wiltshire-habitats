#!/usr/bin/env python3
"""
Build a 100%-coverage Wiltshire county overview tile layer (zoom 10-13 WebP)
from open UK national datasets (OGL v3.0):

  1. Forestry Commission National Forest Inventory (NFI) GB 2025 (Woodland)
  2. Natural England Priority Habitats Inventory (PHI) England

This ensures the entire county — including the 416.9 km2 eastern Wiltshire UTM 30U
block absent from Google's Farmscapes 2020 v1.0 — displays complete woodland and
priority habitat coverage at county overview scale (zoom 10-13), while live
FeatureServer queries provide full clickable polygon detail at zoom 12+.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import shutil
import time
import urllib.parse
import urllib.request

from PIL import Image, ImageDraw
from shapely.geometry import shape
from shapely.ops import unary_union
from shapely.prepared import prep

ROOT = Path(__file__).resolve().parent.parent
COUNTY_GEOJSON = ROOT / "data" / "wiltshire-county.geojson"
TILE_DIR = ROOT / "tiles" / "habitats_overview"
STATS_OUT = ROOT / "data" / "habitats_overview_stats.json"

NFI_URL = "https://services2.arcgis.com/mHXjwgl3OARRqqD4/arcgis/rest/services/National_Forest_Inventory_GB_2025/FeatureServer/0"
PHI_URL = "https://services.arcgis.com/JJzESW51TqeY9uat/arcgis/rest/services/Priority_Habitats_Inventory_England/FeatureServer/0"

PHI_RULES = [
    ("Lowland calcareous grassland", re.compile(r"calcareous grassland", re.I), (132, 204, 22, 185)),
    ("Deciduous woodland",           re.compile(r"deciduous woodland", re.I),   (21, 128, 61, 175)),
    ("Floodplain grazing marsh",     re.compile(r"grazing marsh", re.I),        (14, 165, 233, 185)),
    ("Lowland meadows",              re.compile(r"lowland meadows", re.I),      (234, 179, 8, 190)),
    ("Good quality semi-improved",   re.compile(r"semi.?improved", re.I),       (163, 230, 53, 175)),
    ("Lowland fens & reedbeds",      re.compile(r"fen|reedbed", re.I),          (2, 132, 199, 190)),
    ("Lowland heath & acid grass",   re.compile(r"heathland|acid grassland", re.I), (168, 85, 247, 185)),
    ("Traditional orchard",          re.compile(r"orchard", re.I),              (249, 115, 22, 195)),
    ("Purple moor & rush pastures",  re.compile(r"purple moor|rush", re.I),     (124, 58, 237, 185)),
    ("Ponds & other habitats",       re.compile(r".*", re.I),                   (20, 184, 166, 175)),
]

NFI_CONIFER_RGBA = (15, 118, 110, 185)  # deep pine-teal for conifer plantations
NFI_BROAD_RGBA = (22, 101, 52, 175)     # deep forest green for broadleaved / mixed / other woodland


def load_county_geometry():
    data = json.loads(COUNTY_GEOJSON.read_text(encoding="utf-8"))
    return unary_union([shape(f["geometry"]) for f in data["features"]])


def lonlat_to_tile_xy(lon: float, lat: float, z: int) -> tuple[float, float]:
    n = 2.0 ** z
    x = (lon + 180.0) / 360.0 * n
    lat_rad = math.radians(max(-85.0511, min(85.0511, lat)))
    y = (1.0 - math.log(math.tan(lat_rad) + 1.0 / math.cos(lat_rad)) / math.pi) / 2.0 * n
    return x, y


def approx_area_ha(geom) -> float:
    lat_rad = math.radians(51.35)
    return abs(geom.area) * 111320.0 * (111320.0 * math.cos(lat_rad)) / 10000.0


def fetch_arcgis_all(base_url: str, bbox: tuple[float, float, float, float], out_fields: str, where: str = "1=1", page_size: int = 1500) -> list[dict]:
    feats: list[dict] = []
    offset = 0
    while True:
        params = urllib.parse.urlencode({
            "where": where,
            "geometry": f"{bbox[0]},{bbox[1]},{bbox[2]},{bbox[3]}",
            "geometryType": "esriGeometryEnvelope",
            "inSR": "4326",
            "outSR": "4326",
            "spatialRel": "esriSpatialRelIntersects",
            "outFields": out_fields,
            "returnGeometry": "true",
            "maxAllowableOffset": "0.00006",
            "resultOffset": str(offset),
            "resultRecordCount": str(page_size),
            "f": "geojson",
        })
        url = f"{base_url}/query?{params}"
        req = urllib.request.Request(url, headers={"User-Agent": "wiltshire-habitats-builder/1.0"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            j = json.loads(resp.read().decode("utf-8"))
        if "error" in j:
            raise RuntimeError(f"ArcGIS error: {j['error']}")
        batch = j.get("features", [])
        feats.extend(batch)
        print(f"  fetched offset {offset}: +{len(batch)} (total {len(feats)})", flush=True)
        exceeded = j.get("exceededTransferLimit") or (j.get("properties") or {}).get("exceededTransferLimit")
        if not batch or (len(batch) < page_size and not exceeded):
            break
        offset += len(batch)
    return feats


def render_geom(draw: ImageDraw.ImageDraw, geom, tx: int, ty: int, z: int, color: tuple[int, int, int, int]) -> None:
    gt = geom.geom_type
    if gt == "Polygon":
        pts = [((lonlat_to_tile_xy(lon, lat, z)[0] - tx) * 256.0, (lonlat_to_tile_xy(lon, lat, z)[1] - ty) * 256.0) for lon, lat in geom.exterior.coords]
        if len(pts) >= 3:
            draw.polygon(pts, fill=color, outline=color)
    elif gt == "MultiPolygon":
        for p in geom.geoms:
            render_geom(draw, p, tx, ty, z, color)
    elif gt == "GeometryCollection":
        for g in geom.geoms:
            render_geom(draw, g, tx, ty, z, color)


def classify_phi(main_habs: str) -> tuple[str, tuple[int, int, int, int]]:
    s = str(main_habs or "")
    for label, rx, rgba in PHI_RULES:
        if rx.search(s):
            return label, rgba
    return PHI_RULES[-1][0], PHI_RULES[-1][2]


def main() -> None:
    t0 = time.time()
    county = load_county_geometry()
    county_prep = prep(county)
    bbox = county.bounds

    print("1/3 Downloading Forestry Commission NFI GB 2025 (Woodland) for Wiltshire...", flush=True)
    nfi_raw = fetch_arcgis_all(NFI_URL, bbox, out_fields="CATEGORY,IFT_IOA,Area_Ha", where="CATEGORY='Woodland'")
    print("2/3 Downloading Natural England Priority Habitats Inventory (England) for Wiltshire...", flush=True)
    phi_raw = fetch_arcgis_all(PHI_URL, bbox, out_fields="MainHabs,AreaHa")

    draw_items: list[tuple[int, tuple[int, int, int, int], object]] = []  # (z_order, rgba, geom)
    nfi_stats = defaultdict(lambda: {"count": 0, "area_ha": 0.0})
    phi_stats = defaultdict(lambda: {"count": 0, "area_ha": 0.0})

    for feat in nfi_raw:
        if not feat.get("geometry"):
            continue
        g = shape(feat["geometry"])
        if g.is_empty:
            continue
        if not g.is_valid:
            g = g.buffer(0)
        if not county_prep.intersects(g):
            continue
        if not county_prep.contains(g):
            g = g.intersection(county)
            if g.is_empty:
                continue
        ift = str((feat.get("properties") or {}).get("IFT_IOA") or "Woodland")
        ha = approx_area_ha(g)
        nfi_stats[ift]["count"] += 1
        nfi_stats[ift]["area_ha"] += ha
        rgba = NFI_CONIFER_RGBA if re.search(r"conifer", ift, re.I) else NFI_BROAD_RGBA
        draw_items.append((0, rgba, g))

    for feat in phi_raw:
        if not feat.get("geometry"):
            continue
        g = shape(feat["geometry"])
        if g.is_empty:
            continue
        if not g.is_valid:
            g = g.buffer(0)
        if not county_prep.intersects(g):
            continue
        if not county_prep.contains(g):
            g = g.intersection(county)
            if g.is_empty:
                continue
        label, rgba = classify_phi((feat.get("properties") or {}).get("MainHabs", ""))
        ha = approx_area_ha(g)
        phi_stats[label]["count"] += 1
        phi_stats[label]["area_ha"] += ha
        # Draw non-woodland priority habitats (chalk grassland, marsh, meadows, etc.) cleanly on top of woodland
        order = 1 if label == "Deciduous woodland" else 2
        draw_items.append((order, rgba, g))

    draw_items.sort(key=lambda x: x[0])
    print(f"Kept {sum(v['count'] for v in nfi_stats.values()):,} NFI woodland polygons & {sum(v['count'] for v in phi_stats.values()):,} PHI polygons in Wiltshire", flush=True)

    print("3/3 Rendering 100%-coverage Wiltshire overview WebP tiles (zoom 10-13)...", flush=True)
    if TILE_DIR.exists():
        shutil.rmtree(TILE_DIR)
    TILE_DIR.mkdir(parents=True, exist_ok=True)

    tile_count = 0
    tile_bytes = 0
    for z in range(10, 14):
        tile_map: dict[tuple[int, int], list[tuple[tuple[int, int, int, int], object]]] = defaultdict(list)
        for _, rgba, g in draw_items:
            b = g.bounds
            tx0, ty1 = lonlat_to_tile_xy(b[0], b[1], z)
            tx1, ty0 = lonlat_to_tile_xy(b[2], b[3], z)
            for tx in range(int(math.floor(tx0)), int(math.floor(tx1)) + 1):
                for ty in range(int(math.floor(ty0)), int(math.floor(ty1)) + 1):
                    tile_map[(tx, ty)].append((rgba, g))
        for (tx, ty), items in tile_map.items():
            img = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
            draw = ImageDraw.Draw(img, "RGBA")
            for rgba, g in items:
                render_geom(draw, g, tx, ty, z, rgba)
            zdir = TILE_DIR / str(z) / str(tx)
            zdir.mkdir(parents=True, exist_ok=True)
            out_p = zdir / f"{ty}.webp"
            img.save(out_p, format="WEBP", lossless=True, method=4)
            tile_bytes += out_p.stat().st_size
            tile_count += 1
        print(f"  Zoom {z}: rendered {len(tile_map):,} WebP tiles", flush=True)

    stats = {
        "generatedUtc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "tiles": {
            "urlTemplate": "tiles/habitats_overview/{z}/{x}/{y}.webp",
            "minZoom": 10,
            "maxZoom": 13,
            "tileCount": tile_count,
        },
        "nfi2025": {
            "totalCount": sum(v["count"] for v in nfi_stats.values()),
            "totalAreaHa": round(sum(v["area_ha"] for v in nfi_stats.values()), 1),
            "byType": {k: {"count": v["count"], "areaHa": round(v["area_ha"], 1)} for k, v in sorted(nfi_stats.items())},
        },
        "phi": {
            "totalCount": sum(v["count"] for v in phi_stats.values()),
            "totalAreaHa": round(sum(v["area_ha"] for v in phi_stats.values()), 1),
            "byHabitat": {k: {"count": v["count"], "areaHa": round(v["area_ha"], 1)} for k, v in sorted(phi_stats.items())},
        },
    }
    STATS_OUT.write_text(json.dumps(stats, indent=2), encoding="utf-8")
    print(f"Done! {tile_count:,} tiles ({tile_bytes / 1048576:.2f} MB) + {STATS_OUT.name} in {time.time() - t0:.1f}s", flush=True)


if __name__ == "__main__":
    main()
