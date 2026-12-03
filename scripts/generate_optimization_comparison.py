#!/usr/bin/env python3
"""Generate the reproducible optimization-comparison batch file.

Three run types, 15 replicates each, at 100 concurrent photo-only uploads:
stock Immich at 1 CPU core, the optimized image at 1 core, and stock Immich at
4 cores. Runs are ordered in blocks of three, one of each type in a seeded
random order, so the batch's three parallel slots usually run one of each type
at the same time and drift affects all three alike.

Writes experiments/optimization-comparison.csv for the Immich load batch workflow.
"""

import argparse
import csv
import random
from pathlib import Path

SEED = 20261203
ROOT = Path(__file__).resolve().parents[1]
BATCH_OUTPUT = ROOT / "experiments" / "optimization-comparison.csv"

REPLICATES = range(1, 16)
# notes label -> (cpu_cores, optimized)
RUN_TYPES = {
    "baseline": ("1", "false"),
    "optimized": ("1", "true"),
    "cores-comparison": ("4", "false"),
}

# Held constant for every run.
CONSTANTS = {
    "workload_composition": "photo_only",
    "duration": "2m",
    "concurrent_uploads": "100",
    "users": "1",
    "think_time_seconds": "0",
    "photo_ratio": "1.0",
    "size_level": "small",
    "resolution": "4k",
    "drain_timeout_seconds": "300",
}

BATCH_COLUMNS = (
    "run_order",
    "replicate",
    "workload_composition",
    "notes",
    "duration",
    "concurrent_uploads",
    "users",
    "think_time_seconds",
    "cpu_cores",
    "photo_ratio",
    "size_level",
    "resolution",
    "drain_timeout_seconds",
    "optimized",
)


def blocked_runs() -> list[dict[str, str]]:
    """Return one block of every run type per replicate, shuffled within each block."""
    rng = random.Random(SEED)
    runs = []
    for replicate in REPLICATES:
        block = list(RUN_TYPES)
        rng.shuffle(block)
        for notes in block:
            cpu_cores, optimized = RUN_TYPES[notes]
            runs.append(
                {
                    **CONSTANTS,
                    "run_order": str(len(runs) + 1),
                    "replicate": str(replicate),
                    "notes": notes,
                    "cpu_cores": cpu_cores,
                    "optimized": optimized,
                }
            )
    return runs


def write_csv(path: Path, columns: tuple[str, ...], runs: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as csv_file:
        writer = csv.writer(csv_file, lineterminator="\n")
        writer.writerow(columns)
        for run in runs:
            writer.writerow(run[column] for column in columns)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output", type=Path, default=BATCH_OUTPUT)
    args = parser.parse_args()
    write_csv(args.output, BATCH_COLUMNS, blocked_runs())


if __name__ == "__main__":
    main()
