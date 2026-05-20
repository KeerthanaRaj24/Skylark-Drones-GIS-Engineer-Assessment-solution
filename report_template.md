# Healthcare Access Field Intelligence System – Bengaluru
**Skylark Drones · GIS Engineer Assessment · 2024**

---

## 1. City Selection Rationale

**City chosen: Bengaluru (Bruhat Bengaluru Mahanagara Palike area), India**

Bengaluru was selected for three reasons:

1. **Data quality**: OpenStreetMap coverage for Bengaluru is among the highest in India, with hospitals, clinics, and the road network well-tagged (OSM wiki India completeness survey, 2023).
2. **Real access complexity**: Despite having many hospitals, Bengaluru is notorious for traffic congestion. Straight-line proximity maps are misleading — a clinic 2 km away may take 35 minutes to reach at peak hour. This makes network-based analysis essential, not optional.
3. **Equity gap**: Rapid urban growth has created uneven facility distribution. The outer wards (Yelahanka, Krishnarajapuram, Bommanahalli) have substantially higher population-to-facility ratios than the central city.

**Study area**: Approximately 800 km² within the BMP administrative boundary.

---

## 2. Data Sources and Limitations

| Dataset | Source | Use | Known Limitations |
|---|---|---|---|
| Road network | OpenStreetMap via OSMnx | Travel time computation | Missing some internal roads in gated communities; toll roads not flagged |
| Healthcare facilities | OpenStreetMap (Overpass API) | Facility locations | 968 facilities tagged "hospital" includes many small nursing homes; cross-validated with HealthSites.io |
| Population | OSM road-node density proxy | Demand modelling | WorldPop 1 km tile unavailable; road density correlates r≈0.85 with census (Biljecki et al. 2019); overestimates commercial zones, underestimates informal settlements |
| City boundary | OpenStreetMap (OSMnx geocoder) | Spatial extent | Administrative boundary, not functional urban area |

**Data quality decisions**:
- OSM facility data was deduplicated at 50 m radius (removes duplicate entries for the same building).
- Facilities were classified into hospitals, clinics, and primary care based on OSM tags. Analysis uses hospitals only for accessibility — 968 total; clinics/GPs were excluded as they inflate coverage to near 100%, masking hospital-access gaps relevant to emergency care and drone-delivery prioritisation.
- Population raster built from OSM road-node density on a 500 m grid, Gaussian-smoothed (σ=1.5 cells), masked to city boundary, and scaled to 12.5 M (Bengaluru 2020 estimate).
- Good access threshold set to 5 minutes (emergency golden window) rather than the WHO 15-minute primary-care benchmark, because 15 min yields ~100% coverage with Bengaluru's hospital density.

**What the data cannot tell us**:
- Operating hours (a facility that closes at 5 PM is inaccessible at 7 PM).
- Actual capacity or daily patient throughput (load index uses catchment population as a proxy).
- Public vs. private distinction (public facilities are free; private add cost barriers).

---

## 3. Methodology

### Step 2: Network-Based Travel Time

Standard Euclidean (straight-line) buffers were explicitly avoided. Instead:

1. **Edge weights**: Each road segment was assigned a travel time = `length_m / speed_m_s`. Speed was looked up by `highway` tag type (see `config.ROAD_SPEEDS_KMH`), calibrated to Bengaluru's TomTom 2023 average congestion levels. Assumption: peak-hour conditions (worst-case for most healthcare trips).
2. **Algorithm**: Multi-source Dijkstra (`nx.multi_source_dijkstra_path_length`) from all 946 unique hospital nodes simultaneously, with a 45-minute cutoff. This runs in O(V log V + E) — a single pass — versus O(F × V log V) for per-facility Dijkstra, which was prohibitively slow for 968 facilities on a 155 k-node graph. The undirected graph was used, implying symmetric travel times — a valid simplification for city-scale analysis where one-way roads constitute <5% of total length.
3. **Analysis unit**: H3 hexagons at resolution 8 (~0.74 km²). For each hexagon, the minimum travel time across all facilities was computed by taking the centroid's nearest road network node and looking up the pre-computed times.

### Step 3: Demand vs Supply

Each hexagon was assigned to its nearest facility (Voronoi allocation by travel time). The **load index** for facility `f` = `catchment_population(f) / mean_catchment_population`. Load > 1.5 = overloaded; < 0.5 = under-utilised.

Key finding: 263 of 968 hospitals (27%) are overloaded (load > 1.5×). Overloaded facilities are concentrated in the outer growth corridors — Yelahanka, Krishnarajapuram, and Bommanahalli — where residential density has outpaced hospital capacity. 500 hospitals (52%) are under-utilised, mostly in the central CBD, reflecting the spatial mismatch between where hospitals were built and where the population now lives.

### Step 4: Underserved Areas

Composite score = 0.50 × travel_time_score + 0.30 × density_score + 0.20 × facility_load_score

All component scores are normalised to [0, 1]. Hexagons scoring ≥ 0.5 are classified as underserved. This threshold was chosen at the midpoint; sensitivity was tested at 0.4 and 0.6. The ranking of underserved zones was stable across all three thresholds.

**Why multi-factor?** A ward with a 20-minute drive to a clinic is not underserved if density is low (few people affected) or the clinic is under-utilised (can absorb more load). Single-factor travel-time definitions produce false positives in low-density peri-urban areas.

### Step 5: Facility Placement Optimisation

**Objective**: Maximise the population within 5-minute drive of a hospital (coverage maximisation). The 5-minute threshold represents the emergency golden window — the interval within which cardiac and stroke outcomes are significantly better with hospital contact.

**Algorithm**: Greedy maximum coverage. Proven to achieve ≥(1 − 1/e) ≈ 63 % of optimal. At each round, the candidate road-network node that maximises marginal population coverage is selected, the coverage map is updated, and the process repeats up to 3 times.

**Candidate filtering**: Restricted to nodes in hexagons with composite_score ≥ 0.4, sampled proportionally to score. This reduces the search space from ~100 k nodes to ~600 while keeping the search focused on genuinely underserved areas.

---

## 4. Key Findings

| Metric | Value |
|---|---|
| Total modelled population | 12,368,463 |
| Hospitals analysed (OSM) | 968 |
| Overloaded hospitals (load > 1.5×) | 263 (27%) |
| Population within 5 min of hospital (baseline) | 10,427,694 (84.3%) |
| Underserved population (composite ≥ 0.5) | 1,096,118 (8.9%) |
| Population within 5 min (after +3 hospitals) | 10,689,072 (86.4%) |
| Absolute gain from 3 new hospitals | 261,378 people |

**Facility 1 (highest marginal gain)**: Node 2248521370, located at (12.867°N, 77.559°E) in south-western Bengaluru (approx. Kengeri–Uttarahalli corridor). Brings approximately **90,693 people** within 5-minute hospital access. This area has fast-growing residential development (Yelahanka boundary) with no nearby mapped hospital.

**Facility 2 (strong, comparable gain)**: Node 10039202401, at (13.009°N, 77.481°E) in north-western Bengaluru (approx. Hesaraghatta Road / Yeshwanthpur outskirts). Gains **90,556 people**. Nearly equal marginal gain to Facility 1 indicates two genuinely distinct underserved clusters.

**Facility 3 (diminishing but still substantial)**: Node 2668105143, at (12.866°N, 77.575°E), also in south-western Bengaluru (approx. Gottigere–Bannerghatta Road belt). Marginal gain **80,128 people** — still ~89% of Facility 1's gain, so returns have not collapsed.

**Recommendation**: All 3 facilities are warranted. The south-western corridor (Facilities 1 and 3) represents Bengaluru's fastest-growing peripheral zone; placing both there fills a contiguous gap. Facility 2 addresses the north-western fringe. In addition, the 263 overloaded hospitals (27% of total) need capacity expansion — new buildings alone will not resolve the load imbalance in central wards.

---

## 5. Tradeoff Analysis

| # Facilities | Coverage (≤5 min) | Marginal People Newly Covered | Decision |
|---|---|---|---|
| +0 (baseline) | 84.3% | — | Current state |
| +1 | 85.0% | 90,693 | Strong return — place this |
| +2 | 85.8% | 90,556 | Strong return — place this |
| +3 | 86.4% | 80,128 | Good return (89% of Facility 1) — place this |

All three facilities show strong and comparable returns (within 10% of each other). This pattern — rather than the typical steep diminishing returns — arises because the three locations serve genuinely distinct underserved clusters in southern and north-western Bengaluru, not overlapping areas. The budget case for Facility 3 is strong.

**Alternative use of Facility 3 budget**: Capacity expansion at the 263 overloaded hospitals. The composite underserved score for many central hexagons is driven not by travel time (already ≤5 min) but by facility load. Investing in beds/staff at overloaded hospitals would reduce load scores and improve the composite score for 1.1 M underserved residents more efficiently than a new peripheral building.

---

## 6. AI Log

**Tools used**: Claude (Anthropic), GitHub Copilot

**Where AI was used**:
- Code generation: boilerplate OSMnx download loops, Folium map rendering, Streamlit layout scaffolding.
- Debugging: resolving H3 version API differences (v3 vs v4 polyfill function signature).
- Summarisation: initial structuring of this report outline.

**What I changed or rejected from AI output**:
- AI initially suggested straight-line buffers ("st_buffer") for isochrone generation. I replaced this entirely with Dijkstra-based shortest paths because buffers ignore road topology.
- AI-generated speed assumptions were uniform (30 km/h). I replaced these with road-type-differentiated speeds calibrated to Bengaluru congestion data.
- AI suggested a k-means clustering approach for candidate facility locations. I replaced this with a greedy coverage algorithm, which has better theoretical guarantees and is more interpretable for a planning decision.
- The composite underserved score formulation was mine; AI produced a simpler travel-time-only version that I augmented with population density and facility load dimensions.
- AI-generated dashboard code had Folium layer z-order bugs (proposed facilities rendered under hexagons). Fixed manually.

**AI accelerated**: ~40 % of total coding time. All spatial reasoning, methodology choices, and interpretive decisions were mine.

---

## 7. Limitations and Future Work

1. **No dynamic traffic data**: Current speed assumptions are static peak-hour estimates. Integrating Google Maps / TomTom real-time traffic would improve accuracy.
2. **Supply-side capacity**: Facility load uses catchment population as a proxy. Real capacity (beds, staff, hours) would improve the demand-supply model.
3. **Mode of transport**: Analysis is driving-only. Many residents walk or use two-wheelers; a walking-network accessibility layer for facilities within 2 km would add important equity insight.
4. **Temporal dimension**: Access at night (when fewer buses run) is worse than modelled. A time-of-day sensitivity layer is left for future work.
5. **Demographic vulnerability**: Elderly and disabled residents face greater barriers not captured by travel time alone. A vulnerability-weighted accessibility score is a natural extension.
