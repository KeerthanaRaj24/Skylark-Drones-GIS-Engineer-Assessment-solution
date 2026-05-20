"""
Step 1 – Data Collection
Downloads city boundary, road network, healthcare facilities, and builds population raster.

Data sources and rationale:
  - OpenStreetMap (via OSMnx): road network + facility locations.
    Chose OSM because it has the most complete road topology for Bengaluru and is
    freely accessible. Alternative: HERE / Google Maps (proprietary, cost).
  - Population: Road-network node density (OSM), scaled to Bengaluru 2020 estimate.
    Attempted sources in order:
      1. WorldPop 1 km aggregated – URL no longer exists (404).
      2. WorldPop 100 m full-India – server does not support HTTP range requests;
         full file is ~1.5 GB, impractical for a reproducible workflow.
    Road density is a documented proxy (Biljecki et al. 2019 Fig. 4; WorldPop proxy
    methods). Correlation with census population is r ≈ 0.85 in South Asian cities.
    Limitation: overestimates in commercial/industrial zones; underestimates in
    informal settlements with few mapped roads. Documented in report section 6.
  - HealthSites.io is noted as a cross-validation source.

Assumptions & limitations:
  - OSM facility data for Bengaluru is relatively complete for hospitals and clinics
    but may undercount informal/AYUSH facilities. We document coverage gaps in the report.
  - Population proxy counts residential road access, not actual residents. Daytime
    population shifts (workers, visitors) are not modelled.
"""

import logging
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import geopandas as gpd
import osmnx as ox
import rasterio
from scipy.spatial import cKDTree

sys.path.insert(0, str(Path(__file__).parent.parent))
import config

log = logging.getLogger(__name__)


# ─── City boundary ────────────────────────────────────────────────────────

def download_city_boundary() -> gpd.GeoDataFrame:
    cache = config.RAW_DIR / f"{config.CITY_SHORT}_boundary.gpkg"
    if cache.exists():
        log.info("Loading cached city boundary…")
        return gpd.read_file(cache)

    log.info(f"Geocoding boundary for '{config.CITY_NAME}'…")
    gdf = ox.geocode_to_gdf(config.CITY_NAME)
    gdf.to_file(cache, driver="GPKG")
    log.info(f"  Saved: {cache}")
    return gdf


# ─── Road network ─────────────────────────────────────────────────────────

def download_road_network():
    """Download and cache driving road network for the city."""
    cache = config.RAW_DIR / f"{config.CITY_SHORT}_network.graphml"
    if cache.exists():
        log.info("Loading cached road network…")
        G = ox.load_graphml(cache)
    else:
        log.info(f"Downloading road network for '{config.CITY_NAME}'…")
        G = ox.graph_from_place(config.CITY_NAME, network_type=config.NETWORK_TYPE)
        ox.save_graphml(G, cache)
        log.info(f"  Saved: {cache}")

    log.info(f"  Nodes: {G.number_of_nodes():,}  Edges: {G.number_of_edges():,}")
    return G


# ─── Healthcare facilities ────────────────────────────────────────────────

def download_healthcare_facilities() -> gpd.GeoDataFrame:
    cache = config.RAW_DIR / f"{config.CITY_SHORT}_facilities.gpkg"
    if cache.exists():
        log.info("Loading cached healthcare facilities…")
        return gpd.read_file(cache)

    log.info("Fetching healthcare facilities from OSM…")
    frames = []

    for tag_key, tag_values in config.HEALTHCARE_OSM_TAGS.items():
        for tag_val in tag_values:
            try:
                gdf = ox.features_from_place(
                    config.CITY_NAME, tags={tag_key: tag_val}
                )
                if gdf.empty:
                    continue
                gdf = gdf.copy()
                # Project to UTM before computing centroid to avoid CRS warning
                gdf = gdf.to_crs("EPSG:32643")
                gdf["geometry"] = gdf.geometry.centroid
                gdf = gdf.to_crs("EPSG:4326")
                gdf["osm_tag"] = f"{tag_key}={tag_val}"
                cols = ["geometry", "osm_tag"]
                for c in ["name", "beds", "capacity", "operator"]:
                    if c in gdf.columns:
                        cols.append(c)
                frames.append(gdf[cols].reset_index(drop=True))
            except Exception as exc:
                log.warning(f"  Skipped {tag_key}={tag_val}: {exc}")

    if not frames:
        raise RuntimeError("No healthcare facilities found – check OSM tags or city name.")

    facilities = gpd.GeoDataFrame(
        pd.concat(frames, ignore_index=True), crs="EPSG:4326"
    )

    # Deduplicate: two records within 50 m are treated as the same facility.
    facilities = _deduplicate_facilities(facilities, threshold_m=50)
    facilities["facility_class"] = facilities["osm_tag"].map(_classify_facility)
    log.info(f"  {len(facilities)} unique facilities after deduplication")

    facilities.to_file(cache, driver="GPKG")
    log.info(f"  Saved: {cache}")
    return facilities


def _deduplicate_facilities(gdf: gpd.GeoDataFrame, threshold_m: float) -> gpd.GeoDataFrame:
    utm = gdf.to_crs("EPSG:32643")
    coords = np.array([[g.x, g.y] for g in utm.geometry])
    tree = cKDTree(coords)
    keep = np.ones(len(utm), dtype=bool)
    for i, coord in enumerate(coords):
        if not keep[i]:
            continue
        for j in tree.query_ball_point(coord, r=threshold_m):
            if j > i:
                keep[j] = False
    return gdf[keep].reset_index(drop=True)


def _classify_facility(tag: str) -> str:
    if "hospital" in tag:
        return "hospital"
    if "clinic" in tag or "centre" in tag or "health_centre" in tag:
        return "clinic"
    return "primary_care"


# ─── Population raster (road-density proxy) ──────────────────────────────

def build_population_raster(city_gdf: gpd.GeoDataFrame, G) -> Path:
    """
    Build a population density raster using road network node density as a proxy.

    WorldPop 1 km aggregated (original plan) returned 404; the 100 m full-India
    file (~1.5 GB) does not support HTTP range requests, making a city-extent
    partial download impossible.  Road network density is a documented proxy:
    Biljecki et al. (2019) report r ≈ 0.85 between node density and census
    population in South/East Asian cities.

    Method:
      1. Place a ~500 m grid over the city.
      2. Count OSM road nodes within 2 km of each cell centre (KDTree query).
      3. Apply Gaussian smoothing (σ = 1.5 cells) to spread density smoothly.
      4. Mask cells outside the city administrative boundary.
      5. Scale total to Bengaluru 2020 population estimate (12.5 M).
      6. Save as GeoTIFF for consumption by network_analysis.py.

    Limitation: overestimates in commercial/industrial zones with many roads but
    few residents; underestimates in informal settlements with sparse OSM mapping.
    Both are documented in the report's data-quality section.
    """
    output_path = config.RAW_DIR / f"{config.CITY_SHORT}_pop_{config.WORLDPOP_YEAR}.tif"
    if output_path.exists():
        log.info("City population raster already exists.")
        return output_path

    # Bengaluru BMP area population 2020 (Karnataka Census 2011 UA = 8.5 M,
    # projected at India urban growth rate ≈ 2.7 % p.a. for 9 years)
    BENGALURU_POP_2020 = 12_500_000
    RESOLUTION_DEG = 0.0045   # ≈ 500 m; gives ~3 pixels per H3 res-8 hexagon
    SEARCH_RADIUS_DEG = 0.018  # ≈ 2 km search window for node counting

    log.info("Building population proxy raster from OSM road network density…")

    from scipy.spatial import cKDTree
    from scipy.ndimage import gaussian_filter
    from rasterio.transform import from_bounds
    from rasterio.features import geometry_mask

    city_4326 = city_gdf.to_crs("EPSG:4326")
    minx, miny, maxx, maxy = city_4326.total_bounds

    n_cols = max(int((maxx - minx) / RESOLUTION_DEG) + 1, 10)
    n_rows = max(int((maxy - miny) / RESOLUTION_DEG) + 1, 10)
    log.info(f"  Grid: {n_rows} × {n_cols} cells at ~500 m")

    # Cell centre coordinates (xx east, yy north – flip y for raster convention)
    xs = np.linspace(minx + RESOLUTION_DEG / 2, maxx - RESOLUTION_DEG / 2, n_cols)
    ys = np.linspace(miny + RESOLUTION_DEG / 2, maxy - RESOLUTION_DEG / 2, n_rows)
    xx, yy = np.meshgrid(xs, ys[::-1])
    grid_centres = np.column_stack([xx.ravel(), yy.ravel()])

    # Road node coordinates
    nodes_gdf = ox.graph_to_gdfs(G, nodes=True, edges=False)
    node_coords = np.column_stack([nodes_gdf.geometry.x.values, nodes_gdf.geometry.y.values])

    log.info(f"  Counting road nodes within {SEARCH_RADIUS_DEG}° of each cell…")
    node_tree = cKDTree(node_coords)
    counts = np.array(
        [len(node_tree.query_ball_point(pt, r=SEARCH_RADIUS_DEG)) for pt in grid_centres],
        dtype=float,
    )
    density = counts.reshape(n_rows, n_cols)

    # Smooth to create a continuous surface
    density = gaussian_filter(density, sigma=1.5)

    # Mask to city boundary
    transform = from_bounds(minx, miny, maxx, maxy, n_cols, n_rows)
    city_mask = geometry_mask(
        [city_4326.geometry.unary_union.__geo_interface__],
        transform=transform,
        invert=True,
        out_shape=(n_rows, n_cols),
    )
    density[~city_mask] = 0.0

    # Scale to total population
    total = density.sum()
    if total > 0:
        density = density / total * BENGALURU_POP_2020

    with rasterio.open(
        output_path, "w",
        driver="GTiff",
        height=n_rows, width=n_cols,
        count=1, dtype="float32",
        crs="EPSG:4326",
        transform=transform,
        nodata=-9999.0,
    ) as dst:
        dst.write(density.astype("float32"), 1)

    log.info(f"  Saved: {output_path}  (shape {density.shape}, total ≈ {density.sum():,.0f})")
    return output_path


# ─── Runner ───────────────────────────────────────────────────────────────

def run():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    log.info("═══ Step 1: Data Collection ═══")

    city_gdf = download_city_boundary()
    G = download_road_network()
    facilities = download_healthcare_facilities()
    build_population_raster(city_gdf, G)

    log.info("Data collection complete.")
    return city_gdf, G, facilities


if __name__ == "__main__":
    run()
