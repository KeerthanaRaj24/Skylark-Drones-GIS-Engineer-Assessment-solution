"""
Step 3 – Demand vs Supply Analysis

For each existing facility, we estimate:
  - Catchment population: sum of population in hexagons for which this facility
    is the nearest (by travel time).
  - Load index: catchment population / mean catchment population across all facilities.
    Load > 1.5 → overloaded; Load < 0.5 → underutilised.

Step 4 – Identifying Underserved Areas

Underserved is defined using a composite score combining three normalised dimensions:
  1. Travel time score  (weight 0.50): 1 – (clipped_time / 30_min) in [0,1]
  2. Population density score  (weight 0.30): normalised population density
  3. Facility load score  (weight 0.20): load of nearest facility, normalised

Rationale for multi-factor approach:
  A hexagon is truly underserved when residents face long travel times AND there
  are many of them AND their nearest facility is already overloaded.
  Single-metric definitions (e.g., only travel time) miss urban density effects or
  capacity constraints that compound real-world access barriers.

Threshold: composite score ≥ 0.5 → "underserved" (requires defensible justification;
see report for sensitivity analysis).
"""

import logging
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import geopandas as gpd

sys.path.insert(0, str(Path(__file__).parent.parent))
import config

log = logging.getLogger(__name__)


def compute_facility_load(hexagons: gpd.GeoDataFrame, facilities: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Compute catchment population and load index for each facility."""
    fac = facilities.copy().reset_index(drop=True)

    # Aggregate population to each facility's Voronoi catchment (nearest-facility assignment)
    catchment = (
        hexagons.groupby("nearest_facility_idx")["population"]
        .sum()
        .rename("catchment_population")
        .reset_index()
        .rename(columns={"nearest_facility_idx": "fac_idx"})
    )

    fac["fac_idx"] = fac.index
    fac = fac.merge(catchment, on="fac_idx", how="left")
    fac["catchment_population"] = fac["catchment_population"].fillna(0)

    mean_catchment = fac["catchment_population"].mean()
    fac["load_index"] = fac["catchment_population"] / (mean_catchment + 1e-9)

    overloaded = (fac["load_index"] > 1.5).sum()
    underutil = (fac["load_index"] < 0.5).sum()
    log.info(f"  Facilities: {len(fac)} total | {overloaded} overloaded | {underutil} under-utilised")

    return fac


def compute_underserved_score(hexagons: gpd.GeoDataFrame, facilities: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """
    Compute composite underserved score for each hexagon.
    All component scores are normalised to [0, 1] before weighting.
    """
    h = hexagons.copy()

    # ── 1. Travel time score (higher = worse access) ──────────────────────
    cap = config.MODERATE_ACCESS_MINUTES  # cap at 30 min; beyond this the score is 1
    h["tt_score"] = (h["travel_time_min"].clip(upper=cap) / cap)
    # hexagons beyond cutoff (inf) get score 1.0
    h.loc[h["travel_time_min"] == float("inf"), "tt_score"] = 1.0

    # ── 2. Population density score ────────────────────────────────────────
    # Use area of each hexagon (all H3 res-8 hexagons have the same area ~0.74 km²)
    hex_area_km2 = 0.7373  # H3 resolution 8 average cell area (km²)
    h["pop_density"] = h["population"] / hex_area_km2
    max_density = h["pop_density"].quantile(0.95)  # cap at 95th pct to reduce outlier influence
    h["density_score"] = (h["pop_density"].clip(upper=max_density) / (max_density + 1e-9))

    # ── 3. Facility load score ─────────────────────────────────────────────
    # Map each hexagon's nearest facility load index → normalised score
    load_map = facilities.set_index("fac_idx")["load_index"].to_dict()
    h["fac_load"] = h["nearest_facility_idx"].map(load_map).fillna(0)
    max_load = h["fac_load"].quantile(0.95)
    h["load_score"] = (h["fac_load"].clip(upper=max_load) / (max_load + 1e-9))

    # ── Composite score ────────────────────────────────────────────────────
    w = config.UNDERSERVED_WEIGHTS
    h["composite_score"] = (
        w["travel_time"] * h["tt_score"]
        + w["population_density"] * h["density_score"]
        + w["facility_load"] * h["load_score"]
    )

    threshold = 0.5
    h["is_underserved"] = h["composite_score"] >= threshold

    underserved_pop = h.loc[h["is_underserved"], "population"].sum()
    total_pop = h["population"].sum()
    log.info(
        f"  Underserved population (composite ≥ {threshold}): "
        f"{underserved_pop:,.0f} ({100*underserved_pop/total_pop:.1f}% of total)"
    )

    return h


def run():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    log.info("═══ Steps 3 & 4: Demand vs Supply + Underserved Areas ═══")

    hexagons = gpd.read_file(config.PROCESSED_DIR / "hexagons_access.gpkg")
    facilities = gpd.read_file(config.PROCESSED_DIR / "facilities_snapped.gpkg")
    facilities["fac_idx"] = facilities.index

    # Step 3: demand vs supply
    facilities = compute_facility_load(hexagons, facilities)

    # Step 4: underserved composite
    hexagons = compute_underserved_score(hexagons, facilities)

    # Save
    hex_out = config.PROCESSED_DIR / "hexagons_scored.gpkg"
    fac_out = config.PROCESSED_DIR / "facilities_loaded.gpkg"
    hexagons.to_file(hex_out, driver="GPKG")
    facilities.to_file(fac_out, driver="GPKG")

    log.info(f"  Saved: {hex_out}")
    log.info(f"  Saved: {fac_out}")
    log.info("Demand-supply analysis complete.")

    return hexagons, facilities


if __name__ == "__main__":
    run()
