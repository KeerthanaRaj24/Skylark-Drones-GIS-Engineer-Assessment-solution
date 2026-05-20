# Skylark Drones – GIS Engineer Assessment
## Healthcare Access Field Intelligence System | Bengaluru, India

### Quick start

```bash
# 1. Install dependencies
pip install -r requirements.txt

# 2. Run the full analysis pipeline (20–60 min, downloads ~30–100 MB data)
python run_pipeline.py

# 3. Launch the interactive dashboard
streamlit run dashboard/app.py
```

### Project structure

```
├── config.py                  # All parameters (city, speeds, thresholds, weights)
├── requirements.txt
├── run_pipeline.py            # Master runner – chains all 5 steps
├── src/
│   ├── data_collection.py     # Step 1 – OSM + WorldPop download
│   ├── network_analysis.py    # Step 2 – Dijkstra travel-time computation
│   ├── demand_supply.py       # Steps 3 & 4 – Load index + underserved score
│   └── optimization.py        # Step 5 – Greedy facility placement
├── dashboard/
│   └── app.py                 # Streamlit interactive dashboard
├── data/
│   ├── raw/                   # Downloaded data (cached; not in git)
│   └── processed/             # Analysis outputs (committed to git for dashboard)
└── report_template.md         # Fill-in report template (deliverable 2)
```

### Re-running individual steps

```bash
python run_pipeline.py --from-step 2   # skip data download, re-run from Step 2
python run_pipeline.py --from-step 5   # re-run only the optimization
```

### Deploying the dashboard

**Streamlit Community Cloud (free)**:
1. Push this repo (including `data/processed/`) to GitHub.
2. Go to share.streamlit.io → "New app" → select `dashboard/app.py`.
3. Submit – your live URL will be ready in ~2 minutes.

**Alternatively**: Railway, Render, or any server with `streamlit run dashboard/app.py --server.port 8080`.

### Key design decisions

| Decision | Chosen approach | Why |
|---|---|---|
| Travel time model | Dijkstra on weighted road graph | Buffers ignore road topology and traffic; not defensible |
| Speed assumption | Road-type differentiated (18–40 km/h) | Bengaluru congestion varies strongly by road class |
| Analysis unit | H3 hexagons, resolution 8 (~0.74 km²) | Uniform area units remove shape bias; ~1 100 cells is efficient |
| Underserved definition | 3-factor composite score | Single-metric (travel time only) produces false positives in low-density areas |
| Optimisation | Greedy maximum coverage | Proven ≥63 % of optimal; each step is explainable to a planner |
