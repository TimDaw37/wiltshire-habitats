#!/usr/bin/env python3
"""
Export Farmscapes 2020 Vectorised (Google Earth Engine) for Wiltshire.

Dataset: projects/nature-trace/assets/farmscapes/england_v1_0_vectorised
Licence: CC-BY 4.0 — "This dataset is produced by Google" (Conserva et al., arXiv:2506.13993)

Supports concurrent, resumable quadtree downloads via the Earth Engine High-Volume
endpoint (--mode local) or async Google Drive export (--mode drive).
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import math
import os
import sys
import threading
import time
from pathlib import Path

import ee
from shapely.geometry import box, shape
from shapely.ops import unary_union

ASSET_ID = "projects/nature-trace/assets/farmscapes/england_v1_0_vectorised"
HIGH_VOLUME_URL = "https://earthengine-highvolume.googleapis.com"
ROOT = Path(__file__).resolve().parent.parent
COUNTY_GEOJSON = ROOT / "data" / "wiltshire-county.geojson"
RAW_DIR = ROOT / "data" / "farmscapes" / "raw"

PRESET_BOXES = {
    "bbox": (-2.3799, 50.9360, -1.4712, 51.7121),
    "stonehenge": (-1.90, 51.14, -1.74, 51.23),
    "marlborough": (-1.86, 51.37, -1.62, 51.48),
    "greatridge": (-2.18, 51.09, -2.02, 51.17),
}

MAX_FEATURES_PER_CELL = 3500
MAX_QUADTREE_DEPTH = 4
PRINT_LOCK = threading.Lock()


def load_county_geometry():
    with COUNTY_GEOJSON.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if data.get("type") == "FeatureCollection":
        return unary_union([shape(feat["geometry"]) for feat in data["features"]])
    if data.get("type") == "Feature":
        return shape(data["geometry"])
    return shape(data)


def init_ee(project: str | None, do_auth: bool, high_volume: bool = True) -> None:
    if do_auth:
        print("Launching Google Earth Engine authentication...")
        print("Register a free non-commercial Cloud project first at: https://code.earthengine.google.com/register")
        ee.Authenticate()
        print("Authentication saved.")
        if not project:
            print("\nNext step: re-run with --project YOUR_GCP_PROJECT_ID")
            sys.exit(0)

    proj = project or os.environ.get("EE_PROJECT") or os.environ.get("GOOGLE_CLOUD_PROJECT")
    kwargs = {}
    if proj:
        kwargs["project"] = proj
    if high_volume:
        kwargs["opt_url"] = HIGH_VOLUME_URL
    try:
        ee.Initialize(**kwargs)
    except Exception as exc:
        print(f"Could not initialise Earth Engine: {exc}", file=sys.stderr)
        sys.exit(1)


def call_with_retry(fn, label: str, max_attempts: int = 6):
    delay = 1.5
    for attempt in range(1, max_attempts + 1):
        try:
            return fn()
        except Exception as exc:
            if attempt == max_attempts:
                raise
            with PRINT_LOCK:
                print(f"  [retry {attempt}/{max_attempts}] {label}: {exc} (waiting {delay:.1f}s)", flush=True)
            time.sleep(delay)
            delay = min(delay * 2.0, 25.0)


def write_json_atomic(path: Path, payload: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    tmp.replace(path)


def fetch_cell_recursive(
    fc: ee.FeatureCollection,
    bounds: tuple[float, float, float, float],
    cell_id: str,
    out_dir: Path,
    county_geom=None,
    depth: int = 0,
) -> int:
    """Download a cell via Earth Engine interactive API, subdividing if dense."""
    if county_geom is not None and not county_geom.intersects(box(*bounds)):
        return 0

    out_path = out_dir / f"{cell_id}.geojson"
    done_marker = out_dir / f"{cell_id}.split"
    if out_path.exists():
        with out_path.open("r", encoding="utf-8") as f:
            return len(json.load(f).get("features", []))

    west, south, east, north = bounds
    if done_marker.exists() and depth < MAX_QUADTREE_DEPTH:
        mid_x = (west + east) / 2.0
        mid_y = (south + north) / 2.0
        quads = [
            ((west, south, mid_x, mid_y), f"{cell_id}_sw"),
            ((mid_x, south, east, mid_y), f"{cell_id}_se"),
            ((west, mid_y, mid_x, north), f"{cell_id}_nw"),
            ((mid_x, mid_y, east, north), f"{cell_id}_ne"),
        ]
        return sum(fetch_cell_recursive(fc, qb, qid, out_dir, county_geom, depth + 1) for qb, qid in quads)

    rect = ee.Geometry.Rectangle([west, south, east, north], proj="EPSG:4326", geodesic=False)
    sub = fc.filterBounds(rect)

    count = call_with_retry(lambda: sub.size().getInfo(), f"size({cell_id})")
    if count == 0:
        write_json_atomic(out_path, {"type": "FeatureCollection", "features": []})
        return 0

    if count > MAX_FEATURES_PER_CELL and depth < MAX_QUADTREE_DEPTH:
        done_marker.write_text(str(count), encoding="utf-8")
        mid_x = (west + east) / 2.0
        mid_y = (south + north) / 2.0
        quads = [
            ((west, south, mid_x, mid_y), f"{cell_id}_sw"),
            ((mid_x, south, east, mid_y), f"{cell_id}_se"),
            ((west, mid_y, mid_x, north), f"{cell_id}_nw"),
            ((mid_x, mid_y, east, north), f"{cell_id}_ne"),
        ]
        return sum(fetch_cell_recursive(fc, qb, qid, out_dir, county_geom, depth + 1) for qb, qid in quads)

    data = call_with_retry(lambda: sub.getInfo(), f"getInfo({cell_id}, n={count})")
    features = data.get("features", [])
    slim = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": feat.get("id"),
                "properties": {
                    "feature_name": (feat.get("properties") or {}).get("feature_name", "unknown")
                },
                "geometry": feat.get("geometry"),
            }
            for feat in features
            if feat.get("geometry")
        ],
    }
    write_json_atomic(out_path, slim)
    return len(slim["features"])


def export_local(clip_name: str, step_deg: float, workers: int) -> None:
    county_geom = load_county_geometry() if clip_name == "county" else None
    if clip_name == "county":
        west, south, east, north = county_geom.bounds
        out_dir = RAW_DIR / "county"
    else:
        west, south, east, north = PRESET_BOXES[clip_name]
        out_dir = RAW_DIR / clip_name

    out_dir.mkdir(parents=True, exist_ok=True)
    fc = ee.FeatureCollection(ASSET_ID)

    cols = max(1, math.ceil((east - west) / step_deg))
    rows = max(1, math.ceil((north - south) / step_deg))
    cells: list[tuple[tuple[float, float, float, float], str]] = []
    for r in range(rows):
        y0 = south + r * step_deg
        y1 = min(north, y0 + step_deg)
        for c in range(cols):
            x0 = west + c * step_deg
            x1 = min(east, x0 + step_deg)
            if county_geom is not None and not county_geom.intersects(box(x0, y0, x1, y1)):
                continue
            cells.append(((x0, y0, x1, y1), f"r{r:02d}_c{c:02d}"))

    print(f"Downloading Farmscapes 2020 Vectorised ({clip_name}): {len(cells)} grid cells with {workers} workers -> {out_dir}", flush=True)
    total_feats = 0
    done_cells = 0
    t0 = time.time()

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {
            pool.submit(fetch_cell_recursive, fc, bounds, cid, out_dir, county_geom, 0): cid
            for bounds, cid in cells
        }
        for fut in as_completed(futs):
            cid = futs[fut]
            n = fut.result()
            done_cells += 1
            total_feats += n
            elapsed = time.time() - t0
            if done_cells % 10 == 0 or done_cells == len(cells) or done_cells <= 5:
                with PRINT_LOCK:
                    rate = done_cells / max(elapsed, 0.1)
                    eta = (len(cells) - done_cells) / max(rate, 0.001)
                    print(
                        f"  [{done_cells:3d}/{len(cells)}] {cid}: +{n:5,} | total: {total_feats:7,} | {elapsed:5.0f}s elapsed, ~{eta:4.0f}s left",
                        flush=True,
                    )

    print(f"\nDone! Downloaded {total_feats:,} raw features across {len(cells)} cells in {time.time() - t0:.1f}s -> {out_dir}", flush=True)


def export_drive(clip_name: str, folder: str) -> None:
    if clip_name == "county":
        county_geom = load_county_geometry()
        west, south, east, north = county_geom.bounds
    else:
        west, south, east, north = PRESET_BOXES[clip_name]

    rect = ee.Geometry.Rectangle([west, south, east, north], proj="EPSG:4326", geodesic=False)
    fc = ee.FeatureCollection(ASSET_ID).filterBounds(rect)
    desc = f"farmscapes_wiltshire_{clip_name}_v1_0"
    task = ee.batch.Export.table.toDrive(
        collection=fc,
        description=desc,
        folder=folder,
        fileNamePrefix=desc,
        fileFormat="GeoJSON",
    )
    task.start()
    print(f"Started Google Drive export task: {desc} (task id: {task.id})")


def main() -> None:
    parser = argparse.ArgumentParser(description="Export Farmscapes 2020 Vectorised for Wiltshire from Google Earth Engine.")
    parser.add_argument("--auth", action="store_true", help="Run interactive Google Earth Engine authentication.")
    parser.add_argument("--project", type=str, default=None, help="Google Cloud Project ID registered with Earth Engine.")
    parser.add_argument("--clip", choices=["county", "bbox", "stonehenge", "marlborough", "greatridge"], default="county")
    parser.add_argument("--mode", choices=["local", "drive"], default="local")
    parser.add_argument("--step-deg", type=float, default=0.06, help="Grid cell size in degrees (default: 0.06).")
    parser.add_argument("--workers", type=int, default=8, help="Concurrent Earth Engine requests (default: 8).")
    parser.add_argument("--drive-folder", type=str, default="WiltshireHabitats")
    args = parser.parse_args()

    init_ee(args.project, args.auth, high_volume=(args.mode == "local"))
    if args.mode == "drive":
        export_drive(args.clip, args.drive_folder)
    else:
        export_local(args.clip, args.step_deg, args.workers)


if __name__ == "__main__":
    main()
