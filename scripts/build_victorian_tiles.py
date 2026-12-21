#!/usr/bin/env python3
"""
Render 100%-coverage Wiltshire zoom 10-13 transparent WebP overview tiles for
Victorian/Edwardian OS (1891-1914) Orchards and Woodlands from the Forestry Commission
'Historic Woodlands 1891-1914 (AI predicted) dataset for England' (OGL v3.0).

Outputs:
  tiles/victorian_orchards/{z}/{x}/{y}.webp  (zoom 10-13)
  tiles/victorian_woods/{z}/{x}/{y}.webp     (zoom 10-13)
"""

from __future__ import annotations

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import math
from pathlib import Path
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
ORCH_TILE_DIR = ROOT / "tiles" / "victorian_orchards"
WOOD_TILE_DIR = ROOT / "tiles" / "victorian_woods"

HIST_URL = "https://services2.arcgis.com/mHXjwgl3OARRqqD4/arcgis/rest/services/Historic_Woodland_in_England/FeatureServer/0"

ORCH_RGBA = (225, 29, 72, 235)          # vivid rose-crimson for Victorian orchards
WOOD_RGBA = {
    "Broadleaf":  (126, 34, 206, 175),  # rich historic plum-violet (distinct from modern green)
    "Mixed Wood": (147, 51, 234, 165),
    "Conifer":    (88, 28, 135, 195),
    "Brushwood":  (192, 132, 252, 155),
    "Bush":       (192, 132, 252, 145),
    "Osiers":     (168, 85, 247, 175),
}


def load_county():
    data = json.loads(COUNTY_GEOJSON.read_text(encoding="utf-8"))
    return unary_union([shape(f["geometry"]) for f in data["features"]])


def lonlat_to_tile_xy(lon: float, lat: float, z: int) -> tuple[float, float]:
    n = 2.0 ** z
    x = (lon + 180.0) / 360.0 * n
    lat_rad = math.radians(max(-85.0511, min(85.0511, lat)))
    y = (1.0 - math.log(math.tan(lat_rad) + 1.0 / math.cos(lat_rad)) / math.pi) / 2.0 * n
    return x, y


def fetch_count(bbox) -> int:
    params = urllib.parse.urlencode({
        "where": "1=1",
        "geometry": f"{bbox[0]},{bbox[1]},{bbox[2]},{bbox[3]}",
        "geometryType": "esriGeometryEnvelope",
        "inSR": "4326",
        "outSR": "4326",
        "spatialRel": "esriSpatialRelIntersects",
        "returnCountOnly": "true",
        "f": "json",
    })
    with urllib.request.urlopen(f"{HIST_URL}/query?{params}", timeout=30) as resp:
        return int(json.loads(resp.read().decode("utf-8"))["count"])


def fetch_page(bbox, offset: int, page_size: int = 2000) -> list[dict]:
    params = urllib.parse.urlencode({
        "where": "1=1",
        "geometry": f"{bbox[0]},{bbox[1]},{bbox[2]},{bbox[3]}",
        "geometryType": "esriGeometryEnvelope",
        "inSR": "4326",
        "outSR": "4326",
        "spatialRel": "esriSpatialRelIntersects",
        "outFields": "Label",
        "returnGeometry": "true",
        "maxAllowableOffset": "0.00006",
        "resultOffset": str(offset),
        "resultRecordCount": str(page_size),
        "f": "geojson",
    })
    url = f"{HIST_URL}/query?{params}"
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "wiltshire-habitats-builder/1.0"})
            with urllib.request.urlopen(req, timeout=60) as resp:
                j = json.loads(resp.read().decode("utf-8"))
            if "error" in j:
                raise RuntimeError(str(j["error"]))
            return j.get("features", [])
        except Exception:
            if attempt == 3:
                raise
            time.sleep(1.5 * (attempt + 1))
    return []


def render_geom(draw: ImageDraw.ImageDraw, geom, tx: int, ty: int, z: int, color: tuple[int, int, int, int], pad_tiny: bool = False) -> None:
    gt = geom.geom_type
    if gt == "Polygon":
        pts = [((lonlat_to_tile_xy(lon, lat, z)[0] - tx) * 256.0, (lonlat_to_tile_xy(lon, lat, z)[1] - ty) * 256.0) for lon, lat in geom.exterior.coords]
        if len(pts) >= 3:
            draw.polygon(pts, fill=color, outline=color)
            if pad_tiny and z <= 11:
                xs = [p[0] for p in pts]
                ys = [p[1] for p in pts]
                if max(xs) - min(xs) < 2.0 and max(ys) - min(ys) < 2.0:
                    cx, cy = (min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0
                    draw.rectangle([cx - 1, cy - 1, cx + 1, cy + 1], fill=color)
    elif gt == "MultiPolygon":
        for p in geom.geoms:
            render_geom(draw, p, tx, ty, z, color, pad_tiny=pad_tiny)
    elif gt == "GeometryCollection":
        for g in geom.geoms:
            render_geom(draw, g, tx, ty, z, color, pad_tiny=pad_tiny)


def render_pyramid(items: list[tuple[tuple[int, int, int, int], object]], out_dir: Path, label: str, pad_tiny: bool = False) -> tuple[int, int]:
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    tile_count = 0
    tile_bytes = 0
    for z in range(10, 14):
        tile_map: dict[tuple[int, int], list[tuple[tuple[int, int, int, int], object]]] = defaultdict(list)
        for rgba, g in items:
            b = g.bounds
            tx0, ty1 = lonlat_to_tile_xy(b[0], b[1], z)
            tx1, ty0 = lonlat_to_tile_xy(b[2], b[3], z)
            for tx in range(int(math.floor(tx0)), int(math.floor(tx1)) + 1):
                for ty in range(int(math.floor(ty0)), int(math.floor(ty1)) + 1):
                    tile_map[(tx, ty)].append((rgba, g))
        for (tx, ty), bucket in tile_map.items():
            img = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
            draw = ImageDraw.Draw(img, "RGBA")
            for rgba, g in bucket:
                render_geom(draw, g, tx, ty, z, rgba, pad_tiny=pad_tiny)
            zdir = out_dir / str(z) / str(tx)
            zdir.mkdir(parents=True, exist_ok=True)
            p = zdir / f"{ty}.webp"
            img.save(p, format="WEBP", lossless=True, method=4)
            tile_bytes += p.stat().st_size
            tile_count += 1
        print(f"  [{label}] Zoom {z}: {len(tile_map):,} tiles", flush=True)
    return tile_count, tile_bytes


def main() -> None:
    t0 = time.time()
    county = load_county()
    county_prep = prep(county)
    bbox = county.bounds

    total = fetch_count(bbox)
    offsets = list(range(0, total, 2000))
    print(f"Downloading {total:,} 1891-1914 OS features ({len(offsets)} pages)...", flush=True)
    raw: list[dict] = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        futs = [pool.submit(fetch_page, bbox, off, 2000) for off in offsets]
        for fut in as_completed(futs):
            raw.extend(fut.result())

    orchards: list[tuple[tuple[int, int, int, int], object]] = []
    woods: list[tuple[tuple[int, int, int, int], object]] = []
    for feat in raw:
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
        lbl = str((feat.get("properties") or {}).get("Label") or "")
        if lbl == "Orchard":
            orchards.append((ORCH_RGBA, g))
        else:
            woods.append((WOOD_RGBA.get(lbl, (126, 34, 206, 170)), g))

    print(f"Clipped to Wiltshire: {len(orchards):,} Victorian orchards & {len(woods):,} Victorian wood/scrub polygons", flush=True)
    oc, ob = render_pyramid(orchards, ORCH_TILE_DIR, "orchards", pad_tiny=True)
    wc, wb = render_pyramid(woods, WOOD_TILE_DIR, "woods", pad_tiny=False)
    print(f"Done in {time.time() - t0:.1f}s! Orchards: {oc} tiles ({ob/1048576:.2f} MB) | Woods: {wc} tiles ({wb/1048576:.2f} MB)", flush=True)


if __name__ == "__main__":
    main()
