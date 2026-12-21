# Wiltshire Habitats

Interactive habitat map of Wiltshire combining live **Natural England** open datasets with the full county **Google Earth Engine Farmscapes 2020 Vectorised** dataset (25 cm aerial-derived woodland, linear woodland, copses, hedgerows, and stone walls).

**Live map:** https://timdaw37.github.io/wiltshire-habitats/

## County-wide Farmscapes 2020 summary (Ceremonial Wiltshire + Swindon)

Clipped to the ONS ceremonial county outline (`data/wiltshire-county.geojson`):

| Class | Polygons | Area |
| :--- | ---: | ---: |
| `woodland` | 6,639 | 23,769.6 ha |
| `linear_woodland` | 102,129 | 13,456.6 ha |
| `copse` | 408,184 | 3,369.3 ha |
| `hedgerow` | 112,338 | 1,442.6 ha |
| `stone wall` | 5,514 | 9.1 ha |
| **Total** | **634,804** | **42,047.2 ha** |

- **Zoom 10–14:** 1,942 transparent lossless WebP overview tiles (`tiles/farmscapes/{z}/{x}/{y}.webp`, 6.5 MB total).
- **Zoom 15+:** 491 compact delta-encoded vector grid cells (`data/farmscapes/grid/{gx}_{gy}.json`, 40.2 MB total) with clickable polygons and per-class toggles.

## Live Natural England layers (fetched on demand, OGL v3.0)

- **Priority Habitats Inventory (England)** — colour-coded by Wiltshire habitat type (lowland calcareous grassland, deciduous woodland, floodplain grazing marsh, lowland meadows, semi-improved grassland, fens, reedbeds, heathland, traditional orchards, ponds) with interactive class filters and live hectare totals in view.
- **Ancient Woodland Inventory (AWI)** — on by default to compare ancient woods against modern Farmscapes woodland.
- **Sites of Special Scientific Interest (SSSI)**
- **National Landscapes (AONB)** — North Wessex Downs, Cranborne Chase, Cotswolds.
- **CRoW Access Land**

Basemaps: **Esri World Imagery**, **CartoDB Light**, **OpenTopoMap**, and **Historic OS Six-inch (1888–1913)** (NLS).

## Reproducing the Earth Engine build

```powershell
# 1. Authenticate with Google Earth Engine (once)
.venv\Scripts\python.exe scripts\export_farmscapes_wiltshire.py --auth

# 2. Download all Wiltshire cells via the Earth Engine High-Volume endpoint
.venv\Scripts\python.exe scripts\export_farmscapes_wiltshire.py --project YOUR_PROJECT_ID --clip county --mode local --workers 8

# 3. Clip to Wiltshire, build compact vector grid cells + WebP overview tiles, and update manifest.json
.venv\Scripts\python.exe scripts\tile_farmscapes.py --input data\farmscapes\raw\county
```

## Licences & Attribution

- **Farmscapes 2020 Vectorised:** CC-BY 4.0. *This dataset is produced by Google.* (Conserva et al., *Mapping Farmed Landscapes from Remote Sensing*, `arXiv:2506.13993`; GEE asset `projects/nature-trace/assets/farmscapes/england_v1_0_vectorised`).
- **Natural England** Priority Habitats Inventory, Ancient Woodland, SSSI, CRoW, National Landscapes: © Natural England. Contains OS data © Crown copyright and database right. Open Government Licence v3.0.
- **Wiltshire County Boundary:** ONS / OS OpenData (OGL v3.0).
