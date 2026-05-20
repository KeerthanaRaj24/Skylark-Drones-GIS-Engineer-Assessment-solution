"""
Step 5 – Optimal Facility Placement Under Constraints

Objective: maximise the population within 15-minute drive of a healthcare facility.

Algorithm: Greedy maximum coverage (a well-known approximation to the NP-hard
Maximum Coverage problem).  At each round:
  1. Identify all hexagons currently with travel_time > 15 min ('uncovered').
  2. Build a lookup: for each network node, sum the population of uncovered hexagons
     whose nearest network node is that node.
  3. For each candidate location (sampled from road-network nodes in or near
     underserved areas), run Dijkstra with a 15-min cutoff.
  4. Count how much uncovered population becomes reachable within 15 min.
  5. Place the facility at the candidate with the highest marginal gain.
  6. Update the coverage map and repeat up to MAX_NEW_FACILITIES times.

Why greedy?
  - Guarantees a (1 – 1/e) ≈ 63 % approximation ratio of the optimal.
  - Interpretable: each placement decision is explained by its marginal gain.
  - Tractable: O(ROUNDS × CANDIDATES × (V + E)) for a city-scale network.

Candidate filtering:
  Candidates are restricted to road-network nodes in hexagons with composite_score ≥ 0.4
  (near-underserved), sampled proportionally to composite_score.  This reduces the
  search space from ~100k nodes to ~600 while keeping the search focused.

Constraints honoured:
  - Max 3 new facilities (one budget unit each).
  - Marginal gain of each successive facility is reported; the planner decides
    where to stop if returns diminish.
"""

import json
import logging
import sys
from pathlib import Path

import numpy as np
import geopandas as gpd
import networkx as nx
import osmnx as ox
from shapely.geometry import Point
from tqdm import tqdm

sys.path.insert(0, str(Path(__file__).parent.parent))
import config

log = logging.getLogger(__name__)

GOOD_SECONDS = config.GOOD_ACCESS_MINUTES * 60
CUTOFF_SECONDS = GOOD_SECONDS  # search only within 15-min radius from candidates


def _build_node_uncovered_population(hexagons: gpd.GeoDataFrame) -> dict:
    """
    For each road-network node, sum the population of hexagons assigned to it
    that are currently uncovered (travel_time_min > GOOD_ACCESS_MINUTES).
    """
    uncovered = hexagons[hexagons["travel_time_min"] > config.GOOD_ACCESS_MINUTES]
    node_pop = uncovered.groupby("network_node")["population"].sum().to_dict()
    return node_pop


def _sample_candidates(hexagons: gpd.GeoDataFrame, n: int) -> list:
    """
    Sample candidate nodes for new facility placement.
    Prefer nodes in high-composite-score hexagons (underserved areas).
    """
    # Hexagons above threshold, weighted by composite score
    cands = hexagons[hexagons["composite_score"] >= 0.4].copy()
    if cands.empty:
        cands = hexagons.copy()

    total_weight = cands["composite_score"].sum()
    cands["prob"] = cands["composite_score"] / total_weight

    selected_hex = cands.sample(
        n=min(n, len(cands)), replace=False, weights="prob", random_state=42
    )
    # Use the road-network node associated with each selected hexagon
    candidate_nodes = selected_hex["network_node"].unique().tolist()

    # Add random nodes from uncovered hexagons for diversity
    uncovered = hexagons[hexagons["travel_time_min"] > config.GOOD_ACCESS_MINUTES]
    extra = uncovered["network_node"].sample(
        n=min(n // 4, len(uncovered)), replace=False, random_state=99
    ).tolist()
    candidate_nodes = list(set(candidate_nodes + extra))

    return candidate_nodes


def greedy_optimize(
    G_und,
    hexagons: gpd.GeoDataFrame,
    existing_facility_nodes: list,
    max_facilities: int = config.MAX_NEW_FACILITIES,
    n_candidates: int = config.CANDIDATE_SAMPLE_SIZE,
) -> list:
    """
    Greedy facility placement.
    Returns a list of dicts, one per placed facility, with keys:
      node, lon, lat, marginal_gain_pop, cumulative_covered_pop,
      cumulative_coverage_pct
    """
    total_pop = hexagons["population"].sum()
    current_facilities = list(existing_facility_nodes)
    results = []

    # Initialise current travel times (from Step 2 outputs)
    current_times = hexagons["travel_time_min"].copy()

    for round_num in range(1, max_facilities + 1):
        log.info(f"  Greedy round {round_num}/{max_facilities}…")

        node_uncov_pop = _build_node_uncovered_population(
            hexagons.assign(travel_time_min=current_times)
        )
        if not node_uncov_pop:
            log.info("  No more uncovered population to serve.")
            break

        candidates = _sample_candidates(hexagons.assign(travel_time_min=current_times), n_candidates)
        log.info(f"    Evaluating {len(candidates)} candidate locations…")

        best_gain = 0
        best_node = None

        for cand_node in tqdm(candidates, desc=f"    Round {round_num}"):
            if cand_node not in G_und.nodes:
                continue
            # Dijkstra from candidate (15-min cutoff)
            reachable = nx.single_source_dijkstra_path_length(
                G_und, cand_node, cutoff=CUTOFF_SECONDS, weight="travel_time"
            )
            # Count population newly covered
            gain = sum(
                node_uncov_pop.get(n, 0) for n in reachable
            )
            if gain > best_gain:
                best_gain = gain
                best_node = cand_node

        if best_node is None or best_gain < 1:
            log.info("  Marginal gain < 1 person; stopping early.")
            break

        # Update travel times: any hexagon node reachable from best_node in <15 min
        best_reachable = nx.single_source_dijkstra_path_length(
            G_und, best_node, cutoff=CUTOFF_SECONDS, weight="travel_time"
        )
        reachable_set = set(best_reachable.keys())
        mask = hexagons["network_node"].isin(reachable_set)
        new_times_for_reachable = hexagons.loc[mask, "network_node"].map(
            lambda n: best_reachable.get(n, CUTOFF_SECONDS) / 60
        )
        current_times = current_times.copy()
        current_times[mask] = np.minimum(
            current_times[mask].values,
            new_times_for_reachable.values
        )

        # Coverage after this facility
        covered_pop = hexagons.loc[current_times <= config.GOOD_ACCESS_MINUTES, "population"].sum()
        coverage_pct = 100 * covered_pop / total_pop

        node_data = G_und.nodes[best_node]
        result = {
            "round": round_num,
            "node": best_node,
            "lon": node_data.get("x", None),
            "lat": node_data.get("y", None),
            "marginal_gain_pop": round(best_gain),
            "cumulative_covered_pop": round(covered_pop),
            "cumulative_coverage_pct": round(coverage_pct, 2),
        }
        results.append(result)
        current_facilities.append(best_node)

        log.info(
            f"    Facility {round_num} placed: node {best_node} | "
            f"marginal gain {best_gain:,.0f} people | "
            f"total coverage {coverage_pct:.1f}%"
        )

    return results, current_times


def run():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    log.info("═══ Step 5: Optimal Facility Placement ═══")

    hexagons = gpd.read_file(config.PROCESSED_DIR / "hexagons_scored.gpkg")
    facilities = gpd.read_file(config.PROCESSED_DIR / "facilities_loaded.gpkg")
    G = ox.load_graphml(config.RAW_DIR / f"{config.CITY_SHORT}_network.graphml")

    # Rebuild undirected graph with travel time weights
    from src.network_analysis import add_travel_time_weights
    G = add_travel_time_weights(G)
    G_und = ox.convert.to_undirected(G)

    existing_nodes = facilities["network_node"].dropna().astype(int).tolist()

    baseline_covered = hexagons.loc[
        hexagons["travel_time_min"] <= config.GOOD_ACCESS_MINUTES, "population"
    ].sum()
    total_pop = hexagons["population"].sum()
    log.info(
        f"  Baseline coverage (<={config.GOOD_ACCESS_MINUTES} min): "
        f"{baseline_covered:,.0f} ({100*baseline_covered/total_pop:.1f}%)"
    )

    results, final_times = greedy_optimize(G_und, hexagons, existing_nodes)

    # Build GeoDataFrame of proposed facilities
    proposed_records = [
        {
            "round": r["round"],
            "marginal_gain_pop": r["marginal_gain_pop"],
            "cumulative_coverage_pct": r["cumulative_coverage_pct"],
            "geometry": Point(r["lon"], r["lat"]) if r["lon"] else None,
        }
        for r in results
    ]

    if proposed_records:
        proposed_gdf = gpd.GeoDataFrame(proposed_records, geometry="geometry", crs="EPSG:4326")
    else:
        proposed_gdf = gpd.GeoDataFrame(
            columns=["round", "marginal_gain_pop", "cumulative_coverage_pct", "geometry"],
            geometry="geometry", crs="EPSG:4326",
        )

    # Update hexagons with post-optimization travel times
    hexagons = hexagons.copy()
    hexagons["travel_time_min_after"] = final_times.values
    hexagons["access_class_after"] = hexagons["travel_time_min_after"].apply(
        lambda t: "good" if t <= config.GOOD_ACCESS_MINUTES
        else ("moderate" if t <= config.MODERATE_ACCESS_MINUTES else "poor")
    )

    # Build summary JSON
    after_covered = hexagons.loc[
        hexagons["travel_time_min_after"] <= config.GOOD_ACCESS_MINUTES, "population"
    ].sum()

    summary = {
        "city": config.CITY_NAME,
        "total_population": round(total_pop),
        "baseline_covered_pop": round(baseline_covered),
        "baseline_coverage_pct": round(100 * baseline_covered / total_pop, 2),
        "after_covered_pop": round(after_covered),
        "after_coverage_pct": round(100 * after_covered / total_pop, 2),
        "n_existing_facilities": len(facilities),
        "n_proposed_facilities": len(results),
        "facility_placements": results,
        "good_access_threshold_min": config.GOOD_ACCESS_MINUTES,
        "speed_assumption_kmh": config.DEFAULT_SPEED_KMH,
    }

    import json
    with open(config.PROCESSED_DIR / "analysis_summary.json", "w") as f:
        json.dump(summary, f, indent=2)

    hexagons.to_file(config.PROCESSED_DIR / "hexagons_final.gpkg", driver="GPKG")
    proposed_gdf.to_file(config.PROCESSED_DIR / "proposed_facilities.gpkg", driver="GPKG")

    log.info(f"  Before: {baseline_covered:,.0f} ({100*baseline_covered/total_pop:.1f}%)")
    log.info(f"  After:  {after_covered:,.0f} ({100*after_covered/total_pop:.1f}%)")
    log.info(f"  Gain:   {after_covered - baseline_covered:,.0f} people")
    log.info("Optimization complete.")

    return results, proposed_gdf


if __name__ == "__main__":
    run()
