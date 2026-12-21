#!/usr/bin/env python3
"""
Process an exported Farmscapes 2020 Vectorised GeoJSON (or raw quadtree directory)
into compact, GitHub-Pages-ready layers for the Wiltshire Habitats Map:

  1. Clips features to data/wiltshire-county.geojson (prepared geometry for speed)
     and deduplicates across tile edges.
  2. Computes county-wide summary counts & area (ha) per feature_name class.
  3. Writes compact clickable vector grid cells in data/farmscapes/grid/{gx}_{gy}.json
     (quantized delta-integer coords, ~4x smaller than GeoJSON) for zoom 14+.
  4. Renders crisp transparent WebP overview tiles in tiles/farmscapes/{z}/{x}/{y}.webp
     (zoom 10-14) so county-wide panning is instant.
  5. Writes data/farmscapes/manifest.json consumed automatically by index.html.

Usage:
  .venv\\Scripts\\python.exe scripts\\tile_farmscapes.py --input data\\farmscapes\\raw\\county
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import time

from PIL import Image, ImageDraw
from shapely.geometry import shape
from shapely.ops import unary_union
from shapely.prepared import prep

ROOT = Path(__file__).resolve().parent.parent
COUNTY_GEOJSON = ROOT / "data" / "wiltshire-county.geojson"
OUT_ROOT = ROOT / "data" / "farmscapes"
GRID_DIR = OUT_ROOT / "grid"
TILE_DIR = ROOT / "tiles" / "farmscapes"

CLASSES = ["woodland", "linear_woodland", "copse", "hedgerow", "stone wall"]
CLASS_TO_IDX = {c: i for i, c in enumerate(CLASSES)}

CLASS_RGBA = {
    "woodland": (21, 128, 61, 200),        # deep woodland green
    "linear_woodland": (5, 150, 105, 210), # emerald-teal
    "copse": (101, 163, 13, 210),          # olive-lime
    "hedgerow": (217, 119, 6, 225),        # warm amber-ochre
    "stone wall": (100, 116, 139, 235),    # slate stone
}

GRID_STEP_DEG = 0.03   # ~2.1 km x 3.3 km cells (~550-650 files across all Wiltshire)
COORD_SCALE = 100000   # 1e-5 deg (~0.7 m lon / 1.1 m lat)
SIMPLIFY_TOL = 0.000015


def load_county_geometry():
    with COUNTY_GEOJSON.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if data.get("type") == "FeatureCollection":
        return unary_union([shape(feat["geometry"]) for feat in data["features"]])
    if data.get("type") == "Feature":
        return shape(data["geometry"])
    return shape(data)


def lonlat_to_tile_xy(lon: float, lat: float, z: int) -> tuple[float, float]:
    n = 2.0 ** z
    x = (lon + 180.0) / 360.0 * n
    lat_rad = math.radians(max(-85.0511, min(85.0511, lat)))
    y = (1.0 - math.log(math.tan(lat_rad) + 1.0 / math.cos(lat_rad)) / math.pi) / 2.0 * n
    return x, y


def approx_area_ha(geom) -> float:
    lat_rad = math.radians(51.35)
    m_per_deg_lat = 111320.0
    m_per_deg_lon = 111320.0 * math.cos(lat_rad)
    return abs(geom.area) * m_per_deg_lat * m_per_deg_lon / 10000.0


def encode_ring(coords) -> list[int]:
    """Encode exterior ring as flat delta-encoded scaled integers [x0,y0,dx1,dy1,...]."""
    pts = list(coords)
    if len(pts) > 1 and pts[0] == pts[-1]:
        pts = pts[:-1]
    out: list[int] = []
    px = py = 0
    for i, (lon, lat) in enumerate(pts):
        qx = int(round(lon * COORD_SCALE))
        qy = int(round(lat * COORD_SCALE))
        if i == 0:
            out.append(qx)
            out.append(qy)
            px, py = qx, qy
        elif qx != px or qy != py:
            out.append(qx - px)
            out.append(qy - py)
            px, py = qx, qy
    return out if len(out) >= 6 else []


def extract_encoded_rings(geom) -> list[list[int]]:
    rings: list[list[int]] = []
    gt = geom.geom_type
    if gt == "Polygon":
        r = encode_ring(geom.exterior.coords)
        if r:
            rings.append(r)
    elif gt == "MultiPolygon":
        for p in geom.geoms:
            r = encode_ring(p.exterior.coords)
            if r:
                rings.append(r)
    elif gt == "GeometryCollection":
        for g in geom.geoms:
            rings.extend(extract_encoded_rings(g))
    return rings


def render_geom_to_tile(draw: ImageDraw.ImageDraw, geom, tx: int, ty: int, z: int, color: tuple[int, int, int, int]) -> None:
    gt = geom.geom_type
    if gt == "Polygon":
        pts = []
        for lon, lat in geom.exterior.coords:
            fx, fy = lonlat_to_tile_xy(lon, lat, z)
            pts.append(((fx - tx) * 256.0, (fy - ty) * 256.0))
        if len(pts) >= 3:
            draw.polygon(pts, fill=color, outline=color)
    elif gt == "MultiPolygon":
        for poly in geom.geoms:
            render_geom_to_tile(draw, poly, tx, ty, z, color)
    elif gt == "GeometryCollection":
        for g in geom.geoms:
            render_geom_to_tile(draw, g, tx, ty, z, color)


def iter_input_features(input_path: Path):
    if not input_path.exists():
        raise FileNotFoundError(f"Input path does not exist: {input_path}")
    files = sorted(input_path.glob("*.geojson")) if input_path.is_dir() else [input_path]
    for fp in files:
        with fp.open("r", encoding="utf-8") as f:
            data = json.load(f)
        for feat in data.get("features", []):
            yield feat


def main() -> None:
    parser = argparse.ArgumentParser(description="Tile and index Farmscapes 2020 Vectorised for Wiltshire Habitats Map.")
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--no-clip-county", action="store_true")
    parser.add_argument("--min-zoom", type=int, default=10)
    parser.add_argument("--max-zoom", type=int, default=14)
    parser.add_argument("--skip-raster", action="store_true")
    args = parser.parse_args()

    t0 = time.time()
    county = None if args.no_clip_county else load_county_geometry()
    county_prep = prep(county) if county is not None else None

    seen_ids: set[str] = set()
    records: list[tuple[int, object, float]] = []  # (cls_idx, geom, ha)
    stats = defaultdict(lambda: {"count": 0, "area_ha": 0.0})

    print(f"Reading and clipping features from {args.input}...", flush=True)
    raw_count = 0
    for feat in iter_input_features(args.input):
        raw_count += 1
        geom_raw = feat.get("geometry")
        if not geom_raw:
            continue
        fid = feat.get("id")
        if fid is not None:
            fid_s = str(fid)
            if fid_s in seen_ids:
                continue
            seen_ids.add(fid_s)

        geom = shape(geom_raw)
        if geom.is_empty:
            continue
        if not geom.is_valid:
            geom = geom.buffer(0)
            if geom.is_empty:
                continue

        if county_prep is not None:
            if not county_prep.intersects(geom):
                continue
            if not county_prep.contains(geom):
                geom = geom.intersection(county)
                if geom.is_empty:
                    continue

        props = feat.get("properties") or {}
        fname = str(props.get("feature_name", "unknown")).strip().lower()
        cidx = CLASS_TO_IDX.get(fname, -1)
        if cidx < 0:
            continue

        ha = approx_area_ha(geom)
        records.append((cidx, geom, ha))
        stats[fname]["count"] += 1
        stats[fname]["area_ha"] += ha

    if not records:
        print("No features found inside clip area.")
        return

    minx = min(g.bounds[0] for _, g, _ in records)
    miny = min(g.bounds[1] for _, g, _ in records)
    maxx = max(g.bounds[2] for _, g, _ in records)
    maxy = max(g.bounds[3] for _, g, _ in records)
    print(f"Kept {len(records):,} unique Wiltshire features (from {raw_count:,} raw) in {time.time() - t0:.1f}s", flush=True)
    for k in CLASSES:
        v = stats[k]
        print(f"  {k:18s}: {v['count']:8,} features | {v['area_ha']:10.1f} ha", flush=True)

    # 1. Compact clickable spatial grid cells
    t1 = time.time()
    GRID_DIR.mkdir(parents=True, exist_ok=True)
    for old in list(GRID_DIR.glob("*.geojson")) + list(GRID_DIR.glob("*.json")):
        old.unlink()

    buckets: dict[str, list] = defaultdict(list)
    for cidx, geom, ha in records:
        cx, cy = geom.centroid.x, geom.centroid.y
        gx = math.floor(cx / GRID_STEP_DEG)
        gy = math.floor(cy / GRID_STEP_DEG)
        simp = geom.simplify(SIMPLIFY_TOL, preserve_topology=True)
        rings = extract_encoded_rings(simp)
        if not rings:
            continue
        buckets[f"{gx}_{gy}"].append([cidx, round(ha, 3), rings])

    grid_bytes = 0
    for key, items in buckets.items():
        txt = json.dumps({"s": COORD_SCALE, "f": items}, separators=(",", ":"))
        (GRID_DIR / f"{key}.json").write_text(txt, encoding="utf-8")
        grid_bytes += len(txt)
    print(f"Wrote {len(buckets):,} compact vector grid cells ({grid_bytes / 1048576:.1f} MB) in {time.time() - t1:.1f}s", flush=True)

    # 2. Transparent WebP overview tiles (zoom 10-14)
    tile_count = 0
    tile_bytes = 0
    if not args.skip_raster:
        t2 = time.time()
        # Clean old tiles
        if TILE_DIR.exists():
            import shutil
            shutil.rmtree(TILE_DIR)
        TILE_DIR.mkdir(parents=True, exist_ok=True)

        # Sort once by class draw order (woodland -> linear_woodland -> copse -> hedgerow -> stone wall)
        records.sort(key=lambda r: r[0])

        for z in range(args.min_zoom, args.max_zoom + 1):
            tile_map: dict[tuple[int, int], list[tuple[int, object]]] = defaultdict(list)
            for cidx, geom, _ in records:
                b = geom.bounds
                tx0, ty1 = lonlat_to_tile_xy(b[0], b[1], z)
                tx1, ty0 = lonlat_to_tile_xy(b[2], b[3], z)
                for tx in range(int(math.floor(tx0)), int(math.floor(tx1)) + 1):
                    for ty in range(int(math.floor(ty0)), int(math.floor(ty1)) + 1):
                        tile_map[(tx, ty)].append((cidx, geom))

            for (tx, ty), items in tile_map.items():
                img = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
                draw = ImageDraw.Draw(img, "RGBA")
                for cidx, geom in items:
                    col = CLASS_RGBA[CLASSES[cidx]]
                    render_geom_to_tile(draw, geom, tx, ty, z, col)
                zdir = TILE_DIR / str(z) / str(tx)
                zdir.mkdir(parents=True, exist_ok=True)
                out_tile = zdir / f"{ty}.webp"
                img.save(out_tile, format="WEBP", lossless=True, method=4)
                tile_bytes += out_tile.stat().st_size
                tile_count += 1
            print(f"  Zoom {z}: rendered {len(tile_map):,} WebP tiles", flush=True)
        print(f"Rendered {tile_count:,} WebP tiles ({tile_bytes / 1048576:.1f} MB) in {time.time() - t2:.1f}s", flush=True)

    # 3. Write manifest.json
    manifest = {
        "ready": True,
        "dataset": "projects/nature-trace/assets/farmscapes/england_v1_0_vectorised",
        "attribution": "Farmscapes 2020 Vectorised (CC-BY 4.0) — This dataset is produced by Google.",
        "generatedUtc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "bounds": [round(minx, 5), round(miny, 5), round(maxx, 5), round(maxy, 5)],
        "totalFeatures": len(records),
        "classNames": CLASSES,
        "classes": {
            k: {"count": stats[k]["count"], "areaHa": round(stats[k]["area_ha"], 2)}
            for k in CLASSES
        },
        "grid": {
            "format": "compact-delta-v1",
            "stepDeg": GRID_STEP_DEG,
            "pathTemplate": "data/farmscapes/grid/{key}.json",
            "keys": sorted(buckets.keys()),
        },
        "tiles": {
            "enabled": not args.skip_raster and tile_count > 0,
            "urlTemplate": "tiles/farmscapes/{z}/{x}/{y}.webp",
            "minZoom": args.min_zoom,
            "maxZoom": args.max_zoom,
            "tileCount": tile_count,
        },
    }
    (OUT_ROOT / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"Updated {OUT_ROOT / 'manifest.json'} (total pipeline: {time.time() - t0:.1f}s)", flush=True)


if __name__ == "__main__":
    main()
