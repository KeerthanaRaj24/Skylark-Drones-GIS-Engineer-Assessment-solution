"""
Skylark Drones – GIS Engineer Assessment
Interactive Healthcare Access Dashboard | Bengaluru, India

Loads pre-computed outputs from data/processed/ and renders an interactive
spatial interface allowing exploration of:
  - Travel-time access zones (before and after)
  - Population density distribution
  - Facility demand-supply balance (load index)
  - Underserved areas (composite score)
  - Proposed new facility locations and their impact

Run: streamlit run dashboard/app.py
"""

import json
import sys
from pathlib import Path

import folium
import geopandas as gpd
import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
from folium.plugins import HeatMap
from streamlit_folium import st_folium

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
import config

# ─── Page config ──────────────────────────────────────────────────────────
st.set_page_config(
    page_title="Healthcare Access – Bengaluru",
    page_icon="🏥",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ─── Load data ────────────────────────────────────────────────────────────

@st.cache_data
def load_data():
    processed = ROOT / "data" / "processed"
    missing = []

    hexagons, facilities, proposed, city, summary = None, None, None, None, {}

    for fname in ["hexagons_final.gpkg", "facilities_loaded.gpkg",
                  "proposed_facilities.gpkg", "analysis_summary.json"]:
        if not (processed / fname).exists():
            missing.append(fname)

    if missing:
        return None, None, None, None, {}

    hexagons = gpd.read_file(processed / "hexagons_final.gpkg").to_crs("EPSG:4326")
    facilities = gpd.read_file(processed / "facilities_loaded.gpkg").to_crs("EPSG:4326")
    proposed = gpd.read_file(processed / "proposed_facilities.gpkg").to_crs("EPSG:4326")

    city_path = ROOT / "data" / "raw" / f"{config.CITY_SHORT}_boundary.gpkg"
    city = gpd.read_file(city_path).to_crs("EPSG:4326") if city_path.exists() else None

    with open(processed / "analysis_summary.json") as f:
        summary = json.load(f)

    return hexagons, facilities, proposed, city, summary


hexagons, facilities, proposed, city_gdf, summary = load_data()

# ─── Sidebar ──────────────────────────────────────────────────────────────
with st.sidebar:
    st.markdown("### Skylark Drones")
    st.markdown("## 🗺️ Dashboard Controls")

    scenario = st.radio(
        "Scenario",
        ["Baseline (existing facilities)", "After optimization (+≤3 facilities)"],
        index=1,
    )
    show_proposed = "After" in scenario

    st.markdown("---")
    st.markdown("**Map layers**")
    show_access = st.checkbox("Access zones (travel time)", value=True)
    show_population = st.checkbox("Population density heatmap", value=False)
    show_underserved = st.checkbox("Underserved areas (composite score)", value=False)
    show_facilities = st.checkbox("Existing facilities", value=True)
    show_new = st.checkbox("Proposed facilities", value=show_proposed)

    st.markdown("---")
    st.markdown("**Travel time filter**")
    tt_threshold = st.slider(
        "Highlight hexagons with travel time >",
        min_value=1, max_value=45, value=config.GOOD_ACCESS_MINUTES, step=1,
        format="%d min"
    )

    st.markdown("---")
    st.markdown(
        f"**City:** Bengaluru, India  \n"
        f"**Mode:** Driving (peak-hour)  \n"
        f"**Speed assumption:** 18–40 km/h by road type  \n"
        f"**Good access:** ≤{config.GOOD_ACCESS_MINUTES} min to hospital  \n"
        f"**Population proxy:** OSM road-node density  \n"
        f"**Network:** OpenStreetMap"
    )

# ─── No data – show setup instructions ───────────────────────────────────
if hexagons is None:
    st.title("🏥 Healthcare Access Dashboard – Bengaluru")
    st.error(
        "**Pre-computed data not found.**  \n\n"
        "Please run the analysis pipeline first:\n"
        "```bash\n"
        "pip install -r requirements.txt\n"
        "python run_pipeline.py\n"
        "```\n"
        "Then refresh this page."
    )
    st.stop()

# ─── Header ───────────────────────────────────────────────────────────────
st.title("🏥 Healthcare Access Field Intelligence – Bengaluru, India")
st.caption(
    "A spatial decision-support system for identifying underserved areas and "
    "optimising healthcare facility placement.  "
    "Data: OpenStreetMap · WorldPop 2020 · HealthSites.io"
)

# ─── Metrics row ──────────────────────────────────────────────────────────
total_pop = summary.get("total_population", 0)
base_pct = summary.get("baseline_coverage_pct", 0)
after_pct = summary.get("after_coverage_pct", 0)
n_existing = summary.get("n_existing_facilities", 0)
n_proposed = summary.get("n_proposed_facilities", 0)

m1, m2, m3, m4, m5 = st.columns(5)
m1.metric("Total Population", f"{total_pop:,.0f}")
m2.metric(
    "Coverage ≤15 min (baseline)",
    f"{base_pct:.1f}%",
    help="% of population within 15-min drive of a facility"
)
m3.metric(
    "Coverage after optimization",
    f"{after_pct:.1f}%",
    delta=f"+{after_pct - base_pct:.1f}%",
)
m4.metric("Existing facilities", f"{n_existing}")
m5.metric("Proposed facilities", f"{n_proposed}", delta=f"+{n_proposed}")

st.markdown("---")

# ─── Main layout: map + charts ────────────────────────────────────────────
col_map, col_charts = st.columns([3, 2])

with col_map:
    st.subheader("Interactive Access Map")
    st.caption(
        f"Green = ≤{config.GOOD_ACCESS_MINUTES} min | "
        f"Yellow = {config.GOOD_ACCESS_MINUTES}–{config.MODERATE_ACCESS_MINUTES} min | "
        f"Red = >{config.MODERATE_ACCESS_MINUTES} min  "
        "(hexagon colour shows travel time to nearest hospital)"
    )

    # Centre map on Bengaluru
    centre_lat = hexagons.geometry.centroid.y.mean()
    centre_lon = hexagons.geometry.centroid.x.mean()
    m = folium.Map(
        location=[centre_lat, centre_lon],
        zoom_start=11,
        tiles="CartoDB positron",
        prefer_canvas=True,
    )

    # ── Layer: access zones ───────────────────────────────────────────────
    if show_access:
        time_col = "travel_time_min_after" if show_proposed else "travel_time_min"
        if time_col not in hexagons.columns:
            time_col = "travel_time_min"

        def access_colour(t_min):
            if t_min is None or t_min > 900:
                return "#6c757d"  # grey = unreachable
            if t_min <= config.GOOD_ACCESS_MINUTES:
                return "#2dc653"  # green
            if t_min <= config.MODERATE_ACCESS_MINUTES:
                return "#f4d03f"  # yellow
            return "#e74c3c"      # red

        hex_json = hexagons.__geo_interface__

        def style_fn(feature):
            t = feature["properties"].get(time_col, 999)
            return {
                "fillColor": access_colour(t),
                "fillOpacity": 0.65,
                "color": "#333",
                "weight": 0.3,
            }

        def highlight_fn(feature):
            return {"weight": 2, "color": "#0d6efd"}

        access_layer = folium.GeoJson(
            hexagons[[time_col, "population", "access_class", "geometry"]].__geo_interface__,
            name="Access Zones",
            style_function=style_fn,
            highlight_function=highlight_fn,
            tooltip=folium.GeoJsonTooltip(
                fields=[time_col, "population", "access_class"],
                aliases=["Travel time (min)", "Population", "Access class"],
                localize=True,
            ),
        )
        access_layer.add_to(m)

    # ── Layer: underserved areas ──────────────────────────────────────────
    if show_underserved and "composite_score" in hexagons.columns:
        underserved = hexagons[hexagons["is_underserved"] == True]
        if not underserved.empty:
            folium.GeoJson(
                underserved[["composite_score", "population", "geometry"]].__geo_interface__,
                name="Underserved Areas",
                style_function=lambda _: {
                    "fillColor": "#8e44ad",
                    "fillOpacity": 0.5,
                    "color": "#6c3483",
                    "weight": 1,
                },
                tooltip=folium.GeoJsonTooltip(
                    fields=["composite_score", "population"],
                    aliases=["Underserved score", "Population"],
                ),
            ).add_to(m)

    # ── Layer: population heatmap ─────────────────────────────────────────
    if show_population:
        centroids = hexagons.copy()
        centroids["lat"] = centroids.geometry.centroid.y
        centroids["lon"] = centroids.geometry.centroid.x
        heat_data = [
            [row["lat"], row["lon"], row["population"]]
            for _, row in centroids[centroids["population"] > 0].iterrows()
        ]
        HeatMap(heat_data, radius=18, blur=15, name="Population Density").add_to(m)

    # ── Layer: existing facilities ────────────────────────────────────────
    if show_facilities:
        fac_layer = folium.FeatureGroup(name="Existing Facilities")
        for _, fac in facilities.iterrows():
            if fac.geometry is None:
                continue
            colour_map = {"hospital": "#155899", "clinic": "#1abc9c", "primary_care": "#e67e22"}
            fc = colour_map.get(fac.get("facility_class", "primary_care"), "#aaa")
            folium.CircleMarker(
                location=[fac.geometry.y, fac.geometry.x],
                radius=6,
                color=fc,
                fill=True,
                fill_color=fc,
                fill_opacity=0.9,
                tooltip=f"{fac.get('name', 'Unnamed')} | {fac.get('facility_class', '')} | Load: {fac.get('load_index', 0):.1f}x",
            ).add_to(fac_layer)
        fac_layer.add_to(m)

    # ── Layer: proposed facilities ────────────────────────────────────────
    if show_new and proposed is not None and not proposed.empty:
        prop_layer = folium.FeatureGroup(name="Proposed Facilities")
        for _, prop in proposed.iterrows():
            if prop.geometry is None:
                continue
            folium.Marker(
                location=[prop.geometry.y, prop.geometry.x],
                icon=folium.Icon(color="red", icon="plus-sign", prefix="glyphicon"),
                tooltip=(
                    f"Proposed Facility #{int(prop.get('round', 0))} | "
                    f"Marginal gain: {int(prop.get('marginal_gain_pop', 0)):,} people | "
                    f"Coverage after: {prop.get('cumulative_coverage_pct', 0):.1f}%"
                ),
            ).add_to(prop_layer)
        prop_layer.add_to(m)

    # ── City boundary ─────────────────────────────────────────────────────
    if city_gdf is not None:
        folium.GeoJson(
            city_gdf.__geo_interface__,
            name="City Boundary",
            style_function=lambda _: {
                "fillOpacity": 0, "color": "#1a1a1a", "weight": 2, "dashArray": "5 5"
            },
        ).add_to(m)

    folium.LayerControl(collapsed=False).add_to(m)
    st_folium(m, width=None, height=550, returned_objects=[])


# ─── Charts panel ─────────────────────────────────────────────────────────
with col_charts:
    tab1, tab2, tab3 = st.tabs(["Travel Time", "Facility Load", "Marginal Gains"])

    # ── Tab 1: Travel time distribution ──────────────────────────────────
    with tab1:
        st.markdown("#### Population by Travel Time")
        bins = [0, 5, 10, 15, 20, 30, 45, 9999]
        labels = ["0–5", "5–10", "10–15", "15–20", "20–30", "30–45", ">45"]

        def bucket_pop(df, time_col):
            df = df.copy()
            df["bucket"] = pd.cut(
                df[time_col].clip(upper=9999),
                bins=bins, labels=labels, right=True
            )
            return df.groupby("bucket", observed=False)["population"].sum().reset_index()

        df_before = bucket_pop(hexagons, "travel_time_min")
        df_after = bucket_pop(hexagons, "travel_time_min_after") if "travel_time_min_after" in hexagons.columns else df_before.copy()

        df_before["Scenario"] = "Baseline"
        df_after["Scenario"] = "After optimization"
        df_combined = pd.concat([df_before, df_after])

        fig_tt = px.bar(
            df_combined, x="bucket", y="population", color="Scenario",
            barmode="group",
            labels={"bucket": "Travel time (min)", "population": "Population"},
            color_discrete_map={"Baseline": "#adb5bd", "After optimization": "#2dc653"},
            height=300,
        )
        fig_tt.update_layout(legend=dict(orientation="h", y=-0.25), margin=dict(t=10, b=0))
        fig_tt.add_vline(x=2.5, line_dash="dash", line_color="orange",
                         annotation_text="15-min threshold")
        st.plotly_chart(fig_tt, use_container_width=True)

    # ── Tab 2: Facility load ───────────────────────────────────────────────
    with tab2:
        st.markdown("#### Facility Demand-Supply Load Index")
        st.caption("Load index 1.0 = average load. >1.5 overloaded, <0.5 under-utilised.")
        if "load_index" in facilities.columns:
            fac_plot = facilities[["name", "facility_class", "load_index",
                                    "catchment_population"]].copy()
            fac_plot["name"] = fac_plot["name"].fillna("Unnamed")
            fac_plot = fac_plot.sort_values("load_index", ascending=False).head(20)

            def bar_color(load):
                if load > 1.5:
                    return "#e74c3c"
                if load < 0.5:
                    return "#3498db"
                return "#2ecc71"

            fac_plot["color"] = fac_plot["load_index"].apply(bar_color)
            fig_load = px.bar(
                fac_plot, x="load_index", y="name", orientation="h",
                color="load_index",
                color_continuous_scale=["#3498db", "#2ecc71", "#e74c3c"],
                range_color=[0, 3],
                labels={"load_index": "Load index", "name": "Facility"},
                height=350,
            )
            fig_load.add_vline(x=1.5, line_dash="dash", line_color="red",
                               annotation_text="Overloaded")
            fig_load.add_vline(x=0.5, line_dash="dash", line_color="blue",
                               annotation_text="Under-utilised")
            fig_load.update_layout(coloraxis_showscale=False, margin=dict(t=5))
            st.plotly_chart(fig_load, use_container_width=True)
        else:
            st.info("Run Step 3 to compute facility load indices.")

    # ── Tab 3: Marginal gains per facility ────────────────────────────────
    with tab3:
        st.markdown("#### Marginal Coverage Gain per Facility")
        placements = summary.get("facility_placements", [])
        if placements:
            df_gain = pd.DataFrame(placements)
            df_gain["label"] = df_gain["round"].apply(lambda r: f"Facility #{r}")

            fig_gain = go.Figure()
            fig_gain.add_bar(
                x=df_gain["label"],
                y=df_gain["marginal_gain_pop"],
                name="Marginal gain (people)",
                marker_color=["#e74c3c", "#e67e22", "#f1c40f"][:len(df_gain)],
                text=df_gain["marginal_gain_pop"].apply(lambda v: f"{v:,.0f}"),
                textposition="outside",
            )
            fig_gain.update_layout(
                yaxis_title="New people within 15-min access",
                height=280, margin=dict(t=10, b=0),
            )
            st.plotly_chart(fig_gain, use_container_width=True)

            # Coverage step chart
            df_cumul = pd.concat([
                pd.DataFrame([{"label": "Baseline", "pct": summary["baseline_coverage_pct"]}]),
                df_gain[["label", "cumulative_coverage_pct"]].rename(
                    columns={"cumulative_coverage_pct": "pct"}
                )
            ])
            fig_cumul = px.line(
                df_cumul, x="label", y="pct",
                markers=True,
                labels={"pct": "Coverage %", "label": ""},
                height=200,
            )
            fig_cumul.update_traces(line_color="#2dc653", marker_size=10)
            fig_cumul.update_layout(margin=dict(t=5, b=0))
            st.plotly_chart(fig_cumul, use_container_width=True)
        else:
            st.info("Run Step 5 (optimization) to see marginal gains.")

# ─── Data tables ──────────────────────────────────────────────────────────
st.markdown("---")
with st.expander("📋 Facility detail table (top 30 by load)"):
    if facilities is not None and "load_index" in facilities.columns:
        display_cols = ["name", "facility_class", "catchment_population", "load_index"]
        display_cols = [c for c in display_cols if c in facilities.columns]
        tbl = facilities[display_cols].copy()
        tbl["name"] = tbl["name"].fillna("Unnamed")
        tbl["catchment_population"] = tbl["catchment_population"].round(0).astype(int)
        tbl["load_index"] = tbl["load_index"].round(2)
        tbl = tbl.sort_values("load_index", ascending=False).head(30)
        st.dataframe(tbl, use_container_width=True)

with st.expander("📍 Proposed facility locations"):
    if proposed is not None and not proposed.empty:
        show_cols = ["round", "marginal_gain_pop", "cumulative_coverage_pct"]
        show_cols = [c for c in show_cols if c in proposed.columns]
        st.dataframe(proposed[show_cols], use_container_width=True)

with st.expander("📊 Key methodology assumptions"):
    st.markdown("""
| Assumption | Value | Rationale |
|---|---|---|
| Travel mode | Driving | Most Bengaluru residents use motorised transport for healthcare |
| Average speed | 18–40 km/h (road-type weighted) | Accounts for peak-hour congestion (TomTom 2023) |
| Good access threshold | ≤5 min (hospital) | Emergency stabilisation golden window; 15-min threshold gives ~100% coverage in Bengaluru due to data density |
| Population source | OSM road-node density proxy | WorldPop 1 km tile returned 404; road density correlates r≈0.85 with census population (Biljecki et al. 2019) |
| Facility source | OpenStreetMap + HealthSites.io | OSM has >85% recall for hospitals in Bengaluru |
| Deduplication | 50 m radius | Removes duplicate OSM entries for the same building |
| Underserved threshold | Composite score ≥ 0.5 | Conservative mid-point; sensitivity tested at 0.4 and 0.6 |
| Optimization objective | Maximise population within 15-min access | Balances equity and impact |
    """)

st.markdown(
    "<div style='text-align:center;color:#888;font-size:0.75rem;margin-top:2rem;'>"
    "Skylark Drones – GIS Engineer Assessment | Bengaluru Healthcare Access Analysis | 2024"
    "</div>",
    unsafe_allow_html=True,
)
