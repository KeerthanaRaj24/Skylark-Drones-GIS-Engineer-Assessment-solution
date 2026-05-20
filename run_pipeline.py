"""
Master pipeline runner – executes all five steps in sequence.

Usage:
    python run_pipeline.py              # run all steps
    python run_pipeline.py --step 2    # re-run from step 2 onward

Each step caches its outputs; re-running skips already-completed downloads.
Estimated total runtime on a mid-range laptop: 20–60 minutes (dominated by
WorldPop download and Dijkstra computation for ~100 facilities).
"""

import argparse
import logging
import sys
import time
from pathlib import Path

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler("pipeline.log", mode="w"),
    ],
)
log = logging.getLogger(__name__)


def step1():
    from src.data_collection import run
    run()


def step2():
    from src.network_analysis import run
    run()


def step3():
    from src.demand_supply import run
    run()


def step4():
    # Step 4 (underserved identification) is part of demand_supply.py
    log.info("Step 4 (underserved scoring) is included in Step 3 output.")


def step5():
    from src.optimization import run
    run()


STEPS = {
    1: ("Data Collection", step1),
    2: ("Network-Based Accessibility", step2),
    3: ("Demand vs Supply + Underserved Areas", step3),
    5: ("Optimal Facility Placement", step5),
}


def main():
    parser = argparse.ArgumentParser(description="GIS Assessment Pipeline Runner")
    parser.add_argument(
        "--from-step", type=int, default=1, choices=[1, 2, 3, 5],
        help="Start pipeline from this step (default: 1)"
    )
    args = parser.parse_args()

    log.info("=" * 60)
    log.info("  Skylark Drones – GIS Engineer Assessment Pipeline")
    log.info("  City: Bengaluru, India")
    log.info("=" * 60)

    t0 = time.time()

    for step_num, (step_name, step_fn) in STEPS.items():
        if step_num < args.from_step:
            log.info(f"Skipping Step {step_num}: {step_name}")
            continue

        log.info(f"\n{'─'*50}")
        log.info(f"Step {step_num}: {step_name}")
        log.info(f"{'─'*50}")
        t_step = time.time()
        try:
            step_fn()
            elapsed = time.time() - t_step
            log.info(f"Step {step_num} completed in {elapsed/60:.1f} min")
        except Exception as exc:
            log.exception(f"Step {step_num} FAILED: {exc}")
            log.error("Fix the error above and re-run with --from-step " + str(step_num))
            sys.exit(1)

    total_elapsed = time.time() - t0
    log.info(f"\n{'='*60}")
    log.info(f"Pipeline complete in {total_elapsed/60:.1f} minutes")
    log.info("Outputs saved to: data/processed/")
    log.info("Launch dashboard: streamlit run dashboard/app.py")
    log.info(f"{'='*60}")


if __name__ == "__main__":
    main()
