#!/usr/bin/env python3
"""Download the artifacts of every load test a batch run started, ready for aggregate_results.py.

Usage (from the repository root; needs the gh CLI, signed in to this repository):

  python scripts/download_batch.py BATCH_RUN_ID [-o OUTPUT] [-R OWNER/REPO]

BATCH_RUN_ID is the run id of an "Immich load batch" workflow run (the number in its
URL). The default OUTPUT is data/results/batch-BATCH_RUN_ID. Run the script again to
resume an interrupted download. Then aggregate the folder:

  python scripts/aggregate_results.py OUTPUT -o results.csv

Reproducing results/results.csv (81 runs of the optimization comparison):
  The optimization-comparison.csv batch ran twice. Download both into one folder, then
  aggregate it. Each batch had rows whose load test failed before k6 started
  (1 in the first, 8 in the second); aggregate_results.py skips those, leaving 81 runs.

  python scripts/download_batch.py 47160481054 -o data/results/optimization-comparison
  python scripts/download_batch.py 47214229534 -o data/results/optimization-comparison
  python scripts/aggregate_results.py data/results/optimization-comparison -o results/results.csv

  GitHub deletes logs and artifacts after the repository's retention period, after
  which these downloads no longer work. The next steps are in analyze_results.py.
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
# Written by the batch's "Run load test" step for each dispatch, retries included.
# Requiring digits skips the step's own echo command, which the log also shows.
DISPATCH_LINE = re.compile(r"Row (\d+) started load test \S*/actions/runs/(\d+)")

EPILOG = """\
The batch's logs list the load test each row started. A row that failed before
k6 started was retried with a new load test, so only the last (highest) run id
per row is downloaded; the earlier attempts have no results.

output layout (what aggregate_results.py expects):
  OUTPUT/<run_id>/immich-load_run=<run_id>_role=client_.../
  OUTPUT/<run_id>/immich-load_run=<run_id>_role=server_.../

A run whose folder already exists is skipped, so an interrupted download can be
resumed by running the script again. The batch must have finished, and its
logs must still exist on GitHub.
"""


def gh(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["gh", *args], capture_output=True, text=True, encoding="utf-8", errors="replace"
    )


def batch_runs(batch_id: str, repo_args: list[str]) -> dict[int, list[str]]:
    """Map each row to the load-test run ids it started, oldest first."""
    result = gh("run", "view", batch_id, "--log", *repo_args)
    if result.returncode != 0:
        raise RuntimeError(f"cannot read the logs of batch run {batch_id}: {result.stderr.strip()}")
    rows: dict[int, set[str]] = {}
    for row, run_id in DISPATCH_LINE.findall(result.stdout):
        rows.setdefault(int(row), set()).add(run_id)
    # Run ids grow over time, and log lines are grouped by job rather than time.
    return {row: sorted(ids, key=int) for row, ids in sorted(rows.items())}


def download(run_id: str, folder: Path, repo_args: list[str]) -> str | None:
    """Download one run's artifacts into folder; return an error message on failure."""
    # Download beside the final folder and rename it, so a partial download is never skipped as done.
    partial = folder.with_name(f"{folder.name}.partial")
    shutil.rmtree(partial, ignore_errors=True)
    result = gh("run", "download", run_id, "--dir", str(partial), *repo_args)
    if result.returncode != 0:
        shutil.rmtree(partial, ignore_errors=True)
        return result.stderr.strip() or f"gh exited with {result.returncode}"
    partial.rename(folder)
    return None


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("batch_id", help="run id of an 'Immich load batch' workflow run")
    parser.add_argument(
        "-o", "--output", type=Path, help="folder to download into (default: data/results/batch-<batch_id>)"
    )
    parser.add_argument("-R", "--repo", help="GitHub repository as OWNER/REPO (default: this checkout's)")
    args = parser.parse_args()
    if not args.batch_id.isdigit():
        parser.error(f"batch id must be a number, not {args.batch_id!r}")
    if shutil.which("gh") is None:
        print("Error: the gh CLI is required.", file=sys.stderr)
        return 1
    repo_args = ["--repo", args.repo] if args.repo else []
    output = args.output or ROOT_DIR / "data" / "results" / f"batch-{args.batch_id}"

    try:
        rows = batch_runs(args.batch_id, repo_args)
    except RuntimeError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    if not rows:
        print(
            f"Error: batch run {args.batch_id} started no load tests. Was it a dry run?",
            file=sys.stderr,
        )
        return 1

    output.mkdir(parents=True, exist_ok=True)
    failures = 0
    for row, run_ids in rows.items():
        run_id = run_ids[-1]
        skipped = f" (skipping {len(run_ids) - 1} earlier attempt(s))" if len(run_ids) > 1 else ""
        folder = output / run_id
        if folder.exists():
            print(f"Row {row}: run {run_id} already downloaded{skipped}")
            continue
        print(f"Row {row}: downloading run {run_id}{skipped}", flush=True)
        error = download(run_id, folder, repo_args)
        if error:
            failures += 1
            print(f"Warning: row {row} run {run_id} was not downloaded: {error}", file=sys.stderr)

    print(f"Downloaded into {output}")
    if failures:
        print(f"Error: {failures} of {len(rows)} run(s) failed to download.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
