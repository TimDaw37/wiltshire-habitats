# Wiltshire Habitats

Interactive habitat map of Wiltshire combining live **Natural England** open datasets with the full county **Google Earth Engine Farmscapes 2020 Vectorised** dataset (25 cm aerial-derived woodland, linear woodland, copses, hedgerows, and stone walls).

**Live map:** https://timdaw37.github.io/wiltshire-habitats/

## County-wide Farmscapes 2020 summary (87.7% of Wiltshire)

Clipped to the ONS ceremonial county outline (`data/wiltshire-county.geojson`, 3,487.3 km²):

> **Known source coverage gap (eastern Wiltshire — 416.9 km² / 12.3%):** Two UTM Zone 30U tiles (`raster_30U_75_44_53` and `raster_30U_75_45_53`) are absent from Google's Farmscapes 2020 v1.0 release (`projects/nature-trace/assets/farmscapes/england_v1_0` and `england_v1_0_vectorised`), covering Salisbury Plain East, Tidworth, Ludgershall, Collingbourne, Porton Down, and Boscombe Down. This exact footprint is shaded on the map (`data/farmscapes/source_gap.geojson`), and complete woodland and priority habitat coverage across 100% of Wiltshire is supplied by the **Forestry Commission NFI 2025** and **Natural England PHI** layers below.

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

## 100%-coverage county datasets (Forestry Commission & Natural England, OGL v3.0)

- **County Overview WebP tiles (zoom 10–13, `tiles/habitats_overview/`, 1.08 MB)** + **live clickable FeatureServers (zoom 12+):**
  - **Natural England Priority Habitats Inventory (England):** 20,759 polygons (**59,097.2 ha** across 100% of Wiltshire — including **26,547 ha** lowland calcareous grassland, **21,840 ha** deciduous woodland, **2,256 ha** floodplain grazing marsh, **1,562 ha** lowland meadows, **348 ha** traditional orchards).
  - **Forestry Commission National Forest Inventory (NFI) GB 2025:** 10,165 woodland polygons (**35,106.6 ha** across 100% of Wiltshire — **22,269 ha** broadleaved, **5,374 ha** conifer, **2,250 ha** mixed, **2,010 ha** young trees).
- **Ancient Woodland Inventory (AWI)** — on by default to compare ancient woods against modern woodland.
- **Sites of Special Scientific Interest (SSSI)**
- **National Landscapes (AONB)** — North Wessex Downs, Cranborne Chase, Cotswolds.
- **CRoW Access Land**

Basemaps: **Esri World Imagery**, **Esri Light Gray Canvas**, **OpenTopoMap**, and **Historic OS Six-inch (1888–1913)** (NLS).

## Victorian OS (1891–1914) vs Today (100% of Wiltshire)

Using the Forestry Commission's AI-digitised **Historic Woodlands 1891–1914** dataset (from 2nd Edition OS Six-inch maps, OGL v3.0) clipped to the same 3,487.3 km² Wiltshire county polygon (`scripts/compare_victorian_wiltshire.py` → `data/victorian_comparison_stats.json`):

| Feature | 1891–1914 OS Maps | Today (2025–2026) | Change |
| :--- | ---: | ---: | ---: |
| **Orchards** | 1,824.8 ha *(4,518 sites)* | 347.8 ha *(1,206 PHI traditional orchards)* | **−81%** |
| **Woodland** *(blocks ≥0.5 ha: broadleaf + mixed + conifer)* | 25,720.1 ha | 29,896.8 ha *(NFI 2025 stocked woodland)* | **+16%** |
| **Woodland incl. NFI young trees** | 25,720.1 ha | 31,906.6 ha | **+24%** |
| **Conifer** *(≥0.5 ha)* | 686.0 ha | 5,374.3 ha | **7.8×** |
| **Ancient woodland (AWI)** | — | 12,670.7 ha *(5,773 ha ASNW + 6,898 ha PAWS)* | — |

How the comparison is made, and its limits:

- **Like for like on size.** The NFI maps woodland of 0.5 ha and over, so the Victorian side uses only blocks of 0.5 ha and over (`ge05_ha` in `data/victorian_comparison_stats.json`). All sizes together gave 26,152.2 ha.
- **Like for like on cover.** The modern figure is stocked woodland: NFI broadleaved, conifer, both mixed classes and coppice. Felled (1,218.7 ha), ground preparation (284.5 ha), shrub (342.1 ha), low density (121.4 ha) and assumed woodland (1,233.2 ha) are left out, because the Victorian maps record standing trees. Young trees (2,009.8 ha) are shown both ways. The earlier headline of +34% set the whole NFI total (35,106.6 ha) against Victorian woods of every size.
- **Conifer.** Victorian *Mixed Wood* (7,961.1 ha ≥0.5 ha) is not split into broadleaf and conifer, so the row compares pure conifer only on both sides (NFI *Conifer*, leaving out its two mixed classes).
- **Orchards.** The Victorian figure counts every mapped orchard; the modern one counts only Natural England's Priority Habitat *traditional* orchards, which excludes commercial orchards and is known to be incomplete. The decline is real; the exact percentage is approximate.
- **Source accuracy.** The Victorian layer is the Forestry Commission's AI prediction from the six-inch maps; no error rate for Wiltshire has been published.

Toggle **Victorian orchards (1891–1914)**, **Victorian woodland (1891–1914)**, and **Lost historic woods & orchards** in the sidebar — or click **View on OS 1888–1913** / **Orchards compare** to compare vanished Victorian orchards directly against surviving traditional orchards.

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
- **Forestry Commission** National Forest Inventory GB 2025, Historic Woodlands 1891–1914 (AI predicted), and Lost Historic Woodlands 1891–1914: © Forestry Commission. Open Government Licence v3.0.
- **Natural England** Priority Habitats Inventory, Ancient Woodland, SSSI, CRoW, National Landscapes: © Natural England. Contains OS data © Crown copyright and database right. Open Government Licence v3.0.
- **Wiltshire County Boundary:** ONS / OS OpenData (OGL v3.0).
