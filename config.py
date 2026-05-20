"""
GIS Assessment Configuration
Assignment: Skylark Drones – Urban Healthcare Access Analysis
City: Bengaluru, India
"""

from pathlib import Path

# ─── City ─────────────────────────────────────────────────────────────────
CITY_NAME = "Bengaluru, India"
CITY_SHORT = "bengaluru"
COUNTRY_ISO = "IND"

# ─── Road Network ─────────────────────────────────────────────────────────
NETWORK_TYPE = "drive"

# Conservative peak-hour speed assumptions for Bengaluru's congested roads.
# Source: Bengaluru has an average traffic speed of 18–28 km/h (TomTom 2023).
ROAD_SPEEDS_KMH = {
    "motorway": 55,
    "trunk": 40,
    "primary": 30,
    "secondary": 22,
    "tertiary": 18,
    "residential": 15,
    "unclassified": 15,
    "service": 10,
    "living_street": 8,
}
DEFAULT_SPEED_KMH = 18  # fallback for unlabelled edges

# ─── Accessibility Thresholds ─────────────────────────────────────────────
# 5-min "golden window": emergency stabilisation (cardiac/stroke) requires
# contact within ~5 min. Bengaluru has 968 OSM-tagged hospitals, so the
# 15-min WHO threshold gives near-100% coverage and hides real gaps.
# Using 5 min reveals peri-urban areas that lack rapid hospital access.
GOOD_ACCESS_MINUTES = 5
MODERATE_ACCESS_MINUTES = 15
DIJKSTRA_CUTOFF_MINUTES = 45  # keep wide to classify all hexagons

# ─── H3 Analysis Grid ─────────────────────────────────────────────────────
# Resolution 8 ≈ 461 m avg edge, ~0.74 km² per cell.
# Bengaluru BMP area ~800 km² → ~1 100 hexagons (computationally efficient).
H3_RESOLUTION = 8

# ─── Population Data ──────────────────────────────────────────────────────
WORLDPOP_YEAR = 2020
WORLDPOP_URL = (
    "https://data.worldpop.org/GIS/Population/Global_2000_2020/"
    "1km_Aggregated/2020/IND/ind_ppp_2020_1km_Aggregated.tif"
)

# ─── Healthcare OSM Tags ──────────────────────────────────────────────────
HEALTHCARE_OSM_TAGS = {
    "amenity": ["hospital", "clinic", "health_centre", "doctors"],
    "healthcare": ["hospital", "clinic", "centre", "doctor"],
}

# ─── Composite Underserved Score Weights ──────────────────────────────────
# Rationale: travel time is the primary barrier; density captures impact scale;
# facility load captures systemic overloading.
UNDERSERVED_WEIGHTS = {
    "travel_time": 0.50,
    "population_density": 0.30,
    "facility_load": 0.20,
}

# ─── Optimization ─────────────────────────────────────────────────────────
MAX_NEW_FACILITIES = 3
# Objective: maximise population within GOOD_ACCESS_MINUTES of a facility.
# Greedy selection: place each facility at the node yielding the highest
# marginal coverage gain, then re-evaluate.
CANDIDATE_SAMPLE_SIZE = 600  # candidate network nodes per greedy round

# ─── Paths ────────────────────────────────────────────────────────────────
BASE_DIR = Path(__file__).parent
DATA_DIR = BASE_DIR / "data"
RAW_DIR = DATA_DIR / "raw"
PROCESSED_DIR = DATA_DIR / "processed"

for _d in [RAW_DIR, PROCESSED_DIR]:
    _d.mkdir(parents=True, exist_ok=True)
