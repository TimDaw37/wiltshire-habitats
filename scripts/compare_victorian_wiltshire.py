#!/usr/bin/env python3
"""
Compare Victorian/Edwardian OS (1891-1914) woodland and orchard area in Wiltshire
against modern 2020-2026 datasets (NFI 2025, Natural England PHI, AWI, Farmscapes 2020).

Source: Forestry Commission 'Historic Woodlands 1891-1914 (AI predicted) dataset for England' (OGL)
        https://services2.arcgis.com/mHXjwgl3OARRqqD4/arcgis/rest/services/Historic_Woodland_in_England/FeatureServer/0
"""

from __future__ import annotations

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import math
from pathlib import Path
import time
import urllib.parse
import urllib.request

from shapely.geometry import shape
from shapely.ops import unary_union
from shapely.prepared import prep

ROOT = Path(__file__).resolve().parent.parent
COUNTY_GEOJSON = ROOT / "data" / "wiltshire-county.geojson"
OUT_STATS = ROOT / "data" / "victorian_comparison_stats.json"

HIST_URL = "https://services2.arcgis.com/mHXjwgl3OARRqqD4/arcgis/rest/services/Historic_Woodland_in_England/FeatureServer/0"
AWI_URL = "https://services.arcgis.com/JJzESW51TqeY9uat/arcgis/rest/services/Ancient_Woodland_England/FeatureServer/0"


def load_county():
    data = json.loads(COUNTY_GEOJSON.read_text(encoding="utf-8"))
    return unary_union([shape(f["geometry"]) for f in data["features"]])


def approx_area_ha(geom) -> float:
    lat_rad = math.radians(51.35)
    return abs(geom.area) * 111320.0 * (111320.0 * math.cos(lat_rad)) / 10000.0


def fetch_page(base_url: str, bbox, out_fields: str, offset: int, page_size: int = 2000) -> list[dict]:
    params = urllib.parse.urlencode({
        "where": "1=1",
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
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "wiltshire-habitats-compare/1.0"})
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


def fetch_count(base_url: str, bbox) -> int:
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
    with urllib.request.urlopen(f"{base_url}/query?{params}", timeout=30) as resp:
        return int(json.loads(resp.read().decode("utf-8"))["count"])


def fetch_all_parallel(base_url: str, bbox, out_fields: str, page_size: int = 2000, workers: int = 5) -> list[dict]:
    total = fetch_count(base_url, bbox)
    offsets = list(range(0, total, page_size))
    print(f"Fetching {total:,} records ({len(offsets)} pages) from {base_url.split('/')[-3]}...", flush=True)
    all_feats: list[dict] = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(fetch_page, base_url, bbox, out_fields, off, page_size) for off in offsets]
        for fut in as_completed(futs):
            all_feats.extend(fut.result())
    return all_feats


def main() -> None:
    t0 = time.time()
    county = load_county()
    county_prep = prep(county)
    bbox = county.bounds

    # 1. Historic Woodlands 1891-1914 (AI predicted from OS 2nd Edition 6-inch)
    hist_feats = fetch_all_parallel(
        HIST_URL, bbox,
        out_fields="Label,Broadleaf,Brushwood,Bush,Conifer,Mixed_Wood,Orchard,Osiers,area_ha",
        page_size=2000, workers=6,
    )

    by_label = defaultdict(lambda: {"count": 0, "area_ha": 0.0, "ge05_count": 0, "ge05_ha": 0.0, "ge07_count": 0, "ge07_ha": 0.0})
    score_col = {
        "Broadleaf": "Broadleaf",
        "Brushwood": "Brushwood",
        "Bush": "Bush",
        "Conifer": "Conifer",
        "Mixed Wood": "Mixed_Wood",
        "Orchard": "Orchard",
        "Osiers": "Osiers",
    }

    for feat in hist_feats:
        if not feat.get("geometry"):
            continue
        g = shape(feat["geometry"])
        if g.is_empty:
            continue
        if not g.is_valid:
            g = g.buffer(0)
        if not county_prep.intersects(g):
            continue
        clipped = g if county_prep.contains(g) else g.intersection(county)
        if clipped.is_empty:
            continue
        props = feat.get("properties") or {}
        label = str(props.get("Label") or "Unknown")
        # Use exact reported OSGB area_ha scaled by clipped fraction when partially clipped
        raw_ha = float(props.get("area_ha") or approx_area_ha(g))
        frac = (clipped.area / g.area) if g.area > 0 else 1.0
        ha = raw_ha * max(0.0, min(1.0, frac))

        sc_key = score_col.get(label)
        sc = float(props.get(sc_key) or 0.0) if sc_key else 0.0

        rec = by_label[label]
        rec["count"] += 1
        rec["area_ha"] += ha
        if sc >= 0.5:
            rec["ge05_count"] += 1
            rec["ge05_ha"] += ha
        if sc >= 0.7:
            rec["ge07_count"] += 1
            rec["ge07_ha"] += ha

    # 2. Ancient Woodland Inventory (Natural England) for Wiltshire
    awi_feats = fetch_all_parallel(AWI_URL, bbox, out_fields="THEMNAME,AREA", page_size=2000, workers=4)
    awi_stats = defaultdict(lambda: {"count": 0, "area_ha": 0.0})
    for feat in awi_feats:
        if not feat.get("geometry"):
            continue
        g = shape(feat["geometry"])
        if g.is_empty:
            continue
        if not g.is_valid:
            g = g.buffer(0)
        if not county_prep.intersects(g):
            continue
        clipped = g if county_prep.contains(g) else g.intersection(county)
        if clipped.is_empty:
            continue
        theme = str((feat.get("properties") or {}).get("THEMNAME") or "Ancient woodland")
        ha = approx_area_ha(clipped)
        awi_stats[theme]["count"] += 1
        awi_stats[theme]["area_ha"] += ha

    out = {
        "wiltshire_area_ha": 348730.0,
        "historic_1891_1914": {
            k: {
                "count": v["count"],
                "area_ha": round(v["area_ha"], 1),
                "ge05_count": v["ge05_count"],
                "ge05_ha": round(v["ge05_ha"], 1),
                "ge07_count": v["ge07_count"],
                "ge07_ha": round(v["ge07_ha"], 1),
            }
            for k, v in sorted(by_label.items())
        },
        "ancient_woodland_awi": {
            k: {"count": v["count"], "area_ha": round(v["area_ha"], 1)}
            for k, v in sorted(awi_stats.items())
        },
    }
    OUT_STATS.write_text(json.dumps(out, indent=2), encoding="utf-8")

    print(f"\n=== WILTSHIRE 1891-1914 OS (Forestry Commission AI-digitised) [{time.time()-t0:.1f}s] ===")
    for k, v in out["historic_1891_1914"].items():
        print(f"  {k:14s}: {v['count']:6,} polys | {v['area_ha']:8.1f} ha  (conf>=0.5: {v['ge05_ha']:8.1f} ha | conf>=0.7: {v['ge07_ha']:8.1f} ha)")
    core_woods = sum(out["historic_1891_1914"].get(k, {}).get("area_ha", 0) for k in ["Broadleaf", "Mixed Wood", "Conifer"])
    all_woods = core_woods + sum(out["historic_1891_1914"].get(k, {}).get("area_ha", 0) for k in ["Brushwood", "Bush", "Osiers"])
    print(f"  --> Core woodland (Broadleaf+Mixed+Conifer): {core_woods:,.1f} ha ({100*core_woods/348730:.2f}% of Wiltshire)")
    print(f"  --> All woody excl. orchard (+Brushwood/Bush/Osiers): {all_woods:,.1f} ha ({100*all_woods/348730:.2f}% of Wiltshire)")
    print("\n=== WILTSHIRE ANCIENT WOODLAND INVENTORY (Natural England) ===")
    for k, v in out["ancient_woodland_awi"].items():
        print(f"  {k:45s}: {v['count']:5,} polys | {v['area_ha']:8.1f} ha")
    print(f"  --> Total AWI: {sum(v['area_ha'] for v in out['ancient_woodland_awi'].values()):,.1f} ha")


if __name__ == "__main__":
    main()
