"""
Step 2 – Network-Based Accessibility Analysis

Measures real access via travel-time-weighted shortest paths rather than
straight-line (Euclidean) buffers.

Methodology:
  1. Assign per-edge travel time = length_m / speed_m_s, where speed is
     looked up from the road's 'highway' tag (see config.ROAD_SPEEDS_KMH).
  2. Build an undirected copy of the graph.
     Assumption: we model travel TO a facility (patient going to care).
     Using the undirected graph is equivalent to assuming symmetric travel times,
     which is a standard simplification for city-scale accessibility studies.
     Limitation: one-way streets may add ~5–10 % error in fringe cases.
  3. Run multi-source Dijkstra from ALL facility nodes simultaneously (cutoff 45 min).
     Complexity: O(V log V + E) — one pass regardless of facility count.
  4. For each H3 hexagon centroid, assign the minimum travel time across all facilities.
  5. Classify hexagons: ≤15 min = good, 15–30 min = moderate, >30 min = poor.

Population per hexagon is extracted from the clipped WorldPop 1 km raster by
summing all raster pixels whose centre falls within the hexagon polygon.
"""

import logging
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import geopandas as gpd
import networkx as nx
import osmnx as ox
import rasterio
import h3
from shapely.geometry import Polygon, Point
from scipy.spatial import cKDTree
from tqdm import tqdm

sys.path.insert(0, str(Path(__file__).parent.parent))
import config

log = logging.getLogger(__name__)


# ─── Travel-time edge weights ─────────────────────────────────────────────

def add_travel_time_weights(G):
    """Add 'travel_time' (seconds) to every edge based on highway type."""
    for u, v, data in G.edges(data=True):
        highway = data.get("highway", "unclassified")
        if isinstance(highway, list):
            highway = highway[0]
        speed_kmh = config.ROAD_SPEEDS_KMH.get(highway, config.DEFAULT_SPEED_KMH)
        speed_ms = speed_kmh * 1000 / 3600
        length_m = data.get("length", 100)
        data["travel_time"] = length_m / speed_ms
    return G


# ─── H3 hexagon grid ─────────────────────────────────────────────────────

def build_hexagon_grid(city_gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Create H3 hexagons that cover the city boundary."""
    boundary = city_gdf.geometry.unary_union
    geojson = {
        "type": "Polygon",
        "coordinates": [list(boundary.convex_hull.exterior.coords)],
    }
    # h3 v4 API: geo_to_cells replaces polyfill_geojson
    hex_ids = h3.geo_to_cells(geojson, config.H3_RESOLUTION)

    records = []
    for hid in hex_ids:
        # cell_to_boundary returns [(lat, lng), ...]; swap to (lng, lat) for shapely
        boundary_latlon = h3.cell_to_boundary(hid)
        poly = Polygon([(lng, lat) for lat, lng in boundary_latlon])
        lat, lng = h3.cell_to_latlng(hid)
        records.append({"h3_id": hid, "geometry": poly, "centroid_lat": lat, "centroid_lon": lng})

    gdf = gpd.GeoDataFrame(records, crs="EPSG:4326")

    # Keep only hexagons whose centroid is inside city boundary.
    # Use the h3-computed centroid coords (already in the records) rather than
    # gdf.geometry.centroid, which would trigger a geographic-CRS warning.
    city_geom = city_gdf.to_crs("EPSG:4326").geometry.unary_union
    centroid_pts = gpd.GeoSeries(
        [Point(row["centroid_lon"], row["centroid_lat"]) for row in records],
        crs="EPSG:4326",
    )
    inside = centroid_pts.within(city_geom)
    gdf = gdf[inside].reset_index(drop=True)

    log.info(f"  {len(gdf)} hexagons covering {config.CITY_NAME}")
    return gdf


# ─── Population extraction ────────────────────────────────────────────────

def extract_population(hexagons: gpd.GeoDataFrame, raster_path: Path) -> pd.Series:
    """Sum WorldPop population pixels within each hexagon."""
    log.info("  Extracting population from WorldPop raster…")
    hex_utm = hexagons.to_crs("EPSG:32643")
    populations = np.zeros(len(hex_utm))

    with rasterio.open(raster_path) as src:
        # Read entire clipped raster into memory (small after clip)
        data = src.read(1).astype(float)
        nodata = src.nodata if src.nodata is not None else -99999
        data[data == nodata] = 0
        data[data < 0] = 0

        transform = src.transform
        # Pixel centre coordinates
        rows, cols = np.mgrid[0:src.height, 0:src.width]
        xs = transform.c + cols * transform.a + 0.5 * transform.a
        ys = transform.f + rows * transform.e + 0.5 * transform.e

        # Convert pixel centres to UTM
        from pyproj import Transformer
        t = Transformer.from_crs(src.crs.to_epsg(), 32643, always_xy=True)
        xs_utm, ys_utm = t.transform(xs.ravel(), ys.ravel())
        pop_values = data.ravel()

    from scipy.spatial import cKDTree
    pixel_coords = np.column_stack([xs_utm, ys_utm])
    pixel_tree = cKDTree(pixel_coords)

    for i, (_, row) in enumerate(hex_utm.iterrows()):
        # Find pixel centres inside this hexagon
        minx, miny, maxx, maxy = row.geometry.bounds
        candidates = pixel_tree.query_ball_point(
            [(minx + maxx) / 2, (miny + maxy) / 2],
            r=max(maxx - minx, maxy - miny)
        )
        inside_pop = 0
        for idx in candidates:
            pt = Point(pixel_coords[idx])
            if row.geometry.contains(pt):
                inside_pop += pop_values[idx]
        populations[i] = inside_pop

    return pd.Series(populations, name="population")


# ─── Accessibility computation ────────────────────────────────────────────

def compute_accessibility(G_undirected, facility_nodes: list) -> dict:
    """
    Compute minimum travel time (seconds) from any facility to every reachable node
    using a single multi-source Dijkstra pass — O(V log V + E) regardless of
    how many facilities there are, versus the old O(F × V log V) per-facility loop.
    Returns a partial dict: only nodes reachable within the cutoff are included.
    """
    cutoff_s = config.DIJKSTRA_CUTOFF_MINUTES * 60
    sources = list(set(facility_nodes))  # deduplicate in case facilities share a node
    log.info(
        f"  Multi-source Dijkstra: {len(sources)} unique facility nodes, "
        f"cutoff={config.DIJKSTRA_CUTOFF_MINUTES} min…"
    )
    return dict(nx.multi_source_dijkstra_path_length(
        G_undirected, sources=sources, cutoff=cutoff_s, weight="travel_time"
    ))


# ─── Main runner ──────────────────────────────────────────────────────────

def run():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    log.info("═══ Step 2: Network-Based Accessibility Analysis ═══")

    # Load inputs
    city_gdf = gpd.read_file(config.RAW_DIR / f"{config.CITY_SHORT}_boundary.gpkg")
    facilities = gpd.read_file(config.RAW_DIR / f"{config.CITY_SHORT}_facilities.gpkg")
    G = ox.load_graphml(config.RAW_DIR / f"{config.CITY_SHORT}_network.graphml")
    pop_raster = config.RAW_DIR / f"{config.CITY_SHORT}_pop_{config.WORLDPOP_YEAR}.tif"

    # Add travel time weights
    log.info("Adding travel time weights to road network…")
    G = add_travel_time_weights(G)

    # Undirected for bidirectional accessibility (osmnx 2.x API)
    G_und = ox.convert.to_undirected(G)

    # Build H3 hexagon grid
    log.info("Building H3 hexagon grid…")
    hexagons = build_hexagon_grid(city_gdf)

    # Population per hexagon
    hexagons["population"] = extract_population(hexagons, pop_raster)
    log.info(f"  Total modelled population: {hexagons['population'].sum():,.0f}")

    # Restrict to hospitals only for accessibility analysis.
    # Bengaluru OSM has ~1 800 "clinic"-tagged points (diagnostic labs, dental
    # practices, physiotherapy centres) that collectively give near-100% coverage
    # and mask real gaps in hospital-level care — the metric most relevant for
    # drone-delivery of emergency medical supplies.
    if "facility_class" in facilities.columns:
        before = len(facilities)
        facilities = facilities[
            facilities["facility_class"] == "hospital"
        ].reset_index(drop=True)
        log.info(
            f"  Filtered to {len(facilities)} hospitals "
            f"(dropped {before - len(facilities)} clinics/GP practices)"
        )

    # Snap facilities to nearest network nodes
    log.info("Snapping facilities to road network nodes…")
    fac_lons = facilities.geometry.x.values
    fac_lats = facilities.geometry.y.values
    facility_nodes = ox.distance.nearest_nodes(G, X=fac_lons, Y=fac_lats)
    facilities = facilities.copy()
    facilities["network_node"] = facility_nodes

    # Snap hexagon centroids to nearest nodes
    log.info("Snapping hexagon centroids to road network nodes…")
    hex_lons = hexagons["centroid_lon"].values
    hex_lats = hexagons["centroid_lat"].values
    hex_nodes = ox.distance.nearest_nodes(G, X=hex_lons, Y=hex_lats)
    hexagons["network_node"] = hex_nodes

    # Compute accessibility via single multi-source Dijkstra pass
    log.info("Computing travel times via multi-source Dijkstra…")
    min_times_raw = compute_accessibility(G_und, list(facility_nodes))

    hexagons["travel_time_min"] = [
        min_times_raw.get(n, float("inf")) / 60 for n in hexagons["network_node"]
    ]

    # Assign nearest facility by geographic proximity (KD-tree on facility node coords).
    # Geographic nearest ≈ travel-time nearest in a dense urban network; used only for
    # the load-index computation (Step 3), not for the primary travel-time metric.
    fac_xy = np.array([[G_und.nodes[n]["x"], G_und.nodes[n]["y"]] for n in facility_nodes])
    hex_xy = np.column_stack([hexagons["centroid_lon"].values, hexagons["centroid_lat"].values])
    _, nn_idx = cKDTree(fac_xy).query(hex_xy)
    hexagons["nearest_facility_idx"] = nn_idx.astype(int)

    # Build full node-times dict for the JSON export (reachable nodes only; -1 = unreachable)
    all_nodes = list(G_und.nodes)
    min_times = {n: min_times_raw.get(n, float("inf")) for n in all_nodes}

    # Classify access
    def classify_access(t):
        if t <= config.GOOD_ACCESS_MINUTES:
            return "good"
        if t <= config.MODERATE_ACCESS_MINUTES:
            return "moderate"
        return "poor"

    hexagons["access_class"] = hexagons["travel_time_min"].apply(classify_access)

    # Summary
    total_pop = hexagons["population"].sum()
    good_pop = hexagons.loc[hexagons["access_class"] == "good", "population"].sum()
    mod_pop = hexagons.loc[hexagons["access_class"] == "moderate", "population"].sum()
    poor_pop = hexagons.loc[hexagons["access_class"] == "poor", "population"].sum()

    log.info("  Access summary (baseline):")
    log.info(f"    <={config.GOOD_ACCESS_MINUTES} min (good): {good_pop:>12,.0f}  ({100*good_pop/total_pop:.1f}%)")
    log.info(f"    {config.GOOD_ACCESS_MINUTES}-{config.MODERATE_ACCESS_MINUTES} min (mod):  {mod_pop:>12,.0f}  ({100*mod_pop/total_pop:.1f}%)")
    log.info(f"    >{config.MODERATE_ACCESS_MINUTES} min (poor):  {poor_pop:>12,.0f}  ({100*poor_pop/total_pop:.1f}%)")

    # Save outputs
    hex_out = config.PROCESSED_DIR / "hexagons_access.gpkg"
    fac_out = config.PROCESSED_DIR / "facilities_snapped.gpkg"
    hexagons.to_file(hex_out, driver="GPKG")
    facilities.to_file(fac_out, driver="GPKG")

    # Save node accessibility dict for optimization step
    import json
    node_times_path = config.PROCESSED_DIR / "node_travel_times.json"
    serialisable = {str(k): (v if v != float("inf") else -1) for k, v in min_times.items()}
    with open(node_times_path, "w") as f:
        json.dump(serialisable, f)

    log.info(f"  Saved hexagons: {hex_out}")
    log.info(f"  Saved facilities: {fac_out}")
    log.info("Network analysis complete.")

    return hexagons, facilities, G_und, min_times


if __name__ == "__main__":
    run()
