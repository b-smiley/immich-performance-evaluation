#!/usr/bin/env python3
"""Interactive menu for exploring aggregate_results.py output: tables, comparisons and plots.

Usage (from the repository root; needs SciPy and matplotlib: pip install -r requirements.txt):

  python scripts/explore_results.py RESULTS_CSV

RESULTS_CSV is the per-run CSV from aggregate_results.py (without --group). For the
optimization comparison, that is results/results.csv:

  python scripts/explore_results.py results/results.csv

Pick numbered options: 1 overview, 2 confidence intervals, 3 compare conditions,
4 plots, 5 settings (confidence level, metric set, CPU-flagged runs, filters).
b goes back and q quits. Tables print in the terminal and can be saved as CSV with
s; plots are saved as PNG. Everything is written to an analysis/ folder next to
RESULTS_CSV (results/analysis/ for the command above), and existing files are
never overwritten.

The tables use the same code as analyze_results.py and summarize_analysis.py, so a
comparison saved here matches summarize_analysis.py for the same settings. This
script made none of the CSVs in results/; see those two scripts for their commands.
"""

from __future__ import annotations

import argparse
import csv
import math
import os
import random
import re
import subprocess
import sys
from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.lines import Line2D

from aggregate_results import write_csv
from analyze_results import (
    CI_STATS, KEY_METRICS, comparison_rows, confidence_rows, group_conditions, read_runs, summarize,
    to_number, values_of,
)
from summarize_analysis import fmt, print_table, summarize_rows, summary_columns

# ---------------------------------------------------------------------------
# Chart style: the dataviz reference palette, light mode
# ---------------------------------------------------------------------------
# Categorical slots in fixed order; never cycled.
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
# Marker shapes as a second channel, so identity never rests on colour alone.
MARKERS = ["o", "s", "^", "D", "v", "P", "X", "*"]
INK = "#191919"
INK_SECONDARY = "#666666"
GRID = "#e7e7e7"
AXIS = "#c2c2c2"
# Lines this far apart in x get a log axis.
LOG_SPAN = 100


class Quit(Exception):
    """Raised when the user quits or the input ends."""


# ---------------------------------------------------------------------------
# Terminal input
# ---------------------------------------------------------------------------
def ask(prompt: str) -> str:
    try:
        answer = input(prompt)
    except EOFError:
        print()
        raise Quit from None
    if answer.strip().lower() == "q":
        raise Quit
    return answer.strip()


def menu(title: str, options: list[tuple[str, str]], back: bool = True) -> str:
    """Show numbered options and return the chosen key, or 'b' for back."""
    print(f"\n{title}")
    for index, (_, label) in enumerate(options, start=1):
        print(f"  {index:>2}  {label}")
    print("   b  back    q  quit" if back else "   q  quit")
    keys = [key for key, _ in options]
    while True:
        answer = ask("> ")
        if back and answer.lower() == "b":
            return "b"
        if answer.isdigit() and 1 <= int(answer) <= len(options):
            return keys[int(answer) - 1]
        if answer in keys:
            return answer
        print(f"Enter 1-{len(options)}" + (", b" if back else "") + " or q.")


def pick(title: str, items: list[str]) -> str | None:
    """Choose one item by number or exact name; None means back."""
    if not items:
        return None
    choice = menu(title, [(item, item) for item in items])
    return None if choice == "b" else choice


def print_columns(header: list[str], rows: list[list[str]], left: int = 1) -> None:
    """Print an aligned table; the first `left` columns are left-aligned, the rest right-aligned."""
    widths = [max(len(str(cells[i])) for cells in [header, *rows]) for i in range(len(header))]
    for cells in [header, *rows]:
        print("  ".join(
            str(cell).ljust(width) if i < left else str(cell).rjust(width)
            for i, (cell, width) in enumerate(zip(cells, widths))
        ).rstrip())


# ---------------------------------------------------------------------------
# State: the loaded runs and the current settings
# ---------------------------------------------------------------------------
class State:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.all_runs, self.factors, self.all_metrics = read_runs(path)
        self.key_metrics = [metric for metric in KEY_METRICS if metric in self.all_metrics]
        self.confidence = 0.95
        self.use_all_metrics = not self.key_metrics
        self.exclude_flagged = False
        self.filters: dict[str, str] = {}

    @property
    def runs(self) -> list[dict]:
        runs = [run for run in self.all_runs if all(run[f] == v for f, v in self.filters.items())]
        if self.exclude_flagged:
            runs = [run for run in runs if run.get("cpu_model_flag", "").strip() != "1"]
        return runs

    @property
    def metrics(self) -> list[str]:
        return self.all_metrics if self.use_all_metrics else self.key_metrics

    @property
    def conditions(self) -> dict[tuple, list[dict]]:
        return dict(sorted(group_conditions(self.runs, self.factors).items(), key=lambda i: sort_key(i[0])))

    def varying(self, runs: list[dict] | None = None) -> list[str]:
        """Factors with more than one value among the runs."""
        runs = self.runs if runs is None else runs
        return [factor for factor in self.factors if len({run[factor] for run in runs}) > 1]

    def label(self, key: tuple) -> str:
        """A condition named by the factors that vary between conditions."""
        parts = [f"{factor}={key[self.factors.index(factor)]}" for factor in self.varying()]
        return ", ".join(parts) or "all runs"

    def status(self) -> str:
        metrics = "all metrics" if self.use_all_metrics else "key metrics"
        parts = [
            f"{self.path.name}: {len(self.runs)} of {len(self.all_runs)} runs, {len(self.conditions)} conditions",
            f"{self.confidence * 100:g}% CI", f"{metrics} ({len(self.metrics)})",
        ]
        if self.filters:
            parts.append("filter " + ", ".join(f"{f}={v}" for f, v in self.filters.items()))
        if self.exclude_flagged:
            parts.append("CPU-flagged runs excluded")
        return " | ".join(parts)

    def save_path(self, stem: str, suffix: str) -> Path:
        """A new file in analysis/ next to the input; never overwrites."""
        if self.filters:
            stem += "_" + "_".join(f"{f}-{v}" for f, v in self.filters.items())
        if self.exclude_flagged:
            stem += "_unflagged"
        stem = re.sub(r"[^A-Za-z0-9._-]+", "-", stem)
        folder = self.path.parent / "analysis"
        folder.mkdir(exist_ok=True)
        path = folder / f"{stem}{suffix}"
        counter = 2
        while path.exists():
            path = folder / f"{stem}-{counter}{suffix}"
            counter += 1
        return path


def sort_key(key: tuple) -> tuple:
    """Order conditions numerically where factor values are numbers."""
    return tuple((0, number, "") if (number := to_number(value)) is not None else (1, 0.0, value) for value in key)


def conf_tag(state: State) -> str:
    return f"{state.confidence * 100:g}"


def offer_save(state: State, rows: list[dict], columns: list[str], stem: str) -> None:
    if ask("\n[s] save as CSV, Enter to go back: ").lower() == "s":
        path = state.save_path(stem, ".csv")
        write_csv(rows, columns, path)
        print(f"Saved {path}")


# ---------------------------------------------------------------------------
# Tables
# ---------------------------------------------------------------------------
def overview(state: State) -> None:
    print(f"\n{state.status()}")
    constants = [f"{f}={state.runs[0][f]}" for f in state.factors if f not in state.varying()] if state.runs else []
    if constants:
        print("Same in every run: " + ", ".join(constants))
    def run_ids(runs: list[dict]) -> str:
        ids = [run["run_id"] for run in runs]
        return " ".join(ids) if len(ids) <= 3 else f"{ids[0]} {ids[1]} ... {ids[-1]}"

    rows = [[state.label(key), str(len(runs)), run_ids(runs)] for key, runs in state.conditions.items()]
    print()
    print_columns(["condition", "runs", "run ids"], rows, left=1)
    print("\nMetrics: " + ", ".join(state.metrics))


def confidence_table(state: State) -> None:
    rows = confidence_rows(state.conditions, state.factors, state.metrics, state.confidence)
    labels = {key: state.label(key) for key in state.conditions}
    for metric in state.metrics:
        metric_rows = [row for row in rows if row["metric"] == metric]
        if not metric_rows:
            continue
        print(f"\n{metric}    ({conf_tag(state)}% CI of the mean)")
        print_columns(
            ["condition", "n", "mean", "std", "CI low", "CI high"],
            [
                [labels[tuple(row[f] for f in state.factors)], str(row["n"]), fmt(row["mean"]),
                 fmt(row.get("std")), fmt(row.get("ci_low")), fmt(row.get("ci_high"))]
                for row in metric_rows
            ],
        )
    metrics = "all-metrics" if state.use_all_metrics else "key-metrics"
    offer_save(state, rows, [*state.factors, "metric", *CI_STATS], f"ci_{metrics}_{conf_tag(state)}")


def compare(state: State) -> None:
    varying = state.varying()
    if not varying:
        print("\nOnly one condition matches the current filters, so there is nothing to compare.")
        return
    factor = pick("Compare conditions that differ only in:", varying)
    if factor is None:
        return
    rows, untested = comparison_rows(state.conditions, state.factors, state.metrics, factor, state.confidence)
    if not rows:
        print(f"\nNo conditions differ only in {factor}, so there is nothing to compare.")
        return
    summary, confidences = summarize_rows(rows, state.factors, varying=varying)
    print_table(summary, confidences)
    if untested:
        print(f"{untested} comparison(s) had fewer than 2 runs on a side or no variance, so were not tested.")
    offer_save(state, summary, summary_columns(state.factors), f"compare_{factor}_{conf_tag(state)}")


# ---------------------------------------------------------------------------
# Plots
# ---------------------------------------------------------------------------
def style_plots() -> None:
    """Draw to files only (no window), in the house style."""
    plt.switch_backend("Agg")
    plt.rcParams.update({
        "font.family": "sans-serif",
        "font.sans-serif": ["Segoe UI", "Helvetica", "Arial", "DejaVu Sans"],
        "font.size": 10,
        "text.color": INK,
        "axes.labelcolor": INK_SECONDARY,
        "axes.edgecolor": AXIS,
        "axes.linewidth": 0.8,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.grid": True,
        "grid.color": GRID,
        "grid.linewidth": 0.8,
        "xtick.color": INK_SECONDARY,
        "ytick.color": INK_SECONDARY,
        "xtick.labelcolor": INK_SECONDARY,
        "ytick.labelcolor": INK_SECONDARY,
        "legend.frameon": False,
        "legend.labelcolor": INK,
        "figure.facecolor": "white",
        "axes.facecolor": "white",
        "savefig.dpi": 150,
    })


def unit(metric: str) -> str:
    if metric.endswith("_ms"):
        return "ms"
    if metric.endswith("_pct"):
        return "% of one core" if "cpu" in metric else "%"
    if metric.endswith("_per_s"):
        return "per second"
    if metric.endswith("_mb"):
        return "MB"
    if metric.endswith("_s"):
        return "seconds"
    return ""


def axis_label(metric: str) -> str:
    return f"{metric} ({unit(metric)})" if unit(metric) else metric


def titles(state: State, ax, title: str, subtitle: str) -> None:
    """Title and subtitle; the subtitle also names any filter, so a saved chart says what it shows."""
    notes = [f"{f}={v}" for f, v in state.filters.items()]
    if state.exclude_flagged:
        notes.append("CPU-flagged runs excluded")
    if notes:
        subtitle += " | " + ", ".join(notes)
    ax.set_title(title, loc="left", pad=24, fontsize=12, color=INK, fontweight="semibold")
    ax.annotate(subtitle, xy=(0, 1), xycoords="axes fraction", xytext=(0, 6), textcoords="offset points",
                fontsize=9, color=INK_SECONDARY, va="bottom")


def width_for(labels: list[str]) -> float:
    """Figure width in inches with room for the longest condition label beside the plot."""
    return max(8.0, 5.0 + 0.075 * max(len(label) for label in labels))


def finish(state: State, fig, stem: str) -> None:
    fig.tight_layout()
    path = state.save_path(stem, ".png")
    fig.savefig(path, bbox_inches="tight", pad_inches=0.2)
    plt.close(fig)
    print(f"\nSaved {path}")
    if ask("Open it? [y/N]: ").lower() == "y":
        open_file(path)


def open_file(path: Path) -> None:
    try:
        if sys.platform == "win32":
            os.startfile(path)
        else:
            subprocess.run(["open" if sys.platform == "darwin" else "xdg-open", str(path)], check=False)
    except OSError as error:
        print(f"Could not open it: {error}")


def plot_means(state: State) -> None:
    metric = pick("Metric to plot:", state.metrics)
    if metric is None:
        return
    points = []
    for key, runs in state.conditions.items():
        values = values_of(runs, metric)
        if values:
            points.append((state.label(key), summarize(values, state.confidence)))
    if not points:
        print(f"\nNo runs have a value for {metric}.")
        return
    names = [f"{label}  (n={stats['n']})" for label, stats in points]
    fig, ax = plt.subplots(figsize=(width_for(names), 1.6 + 0.55 * len(points)))
    for y, (_, stats) in enumerate(points):
        if "ci_low" in stats:
            ax.plot([stats["ci_low"], stats["ci_high"]], [y, y], color=SERIES[0], linewidth=2, solid_capstyle="round")
        ax.plot(stats["mean"], y, "o", color=SERIES[0], markersize=8, markeredgecolor="white", markeredgewidth=1.5)
        if len(points) <= 6:
            ax.annotate(fmt(stats["mean"]), (stats["mean"], y), xytext=(0, 9), textcoords="offset points",
                        ha="center", fontsize=9, color=INK)
    ax.set_yticks(range(len(points)), names)
    ax.set_ylim(-0.6, len(points) - 0.4)
    ax.invert_yaxis()
    ax.grid(axis="y", visible=False)
    ax.tick_params(axis="y", length=0, labelcolor=INK)
    ax.set_xlabel(axis_label(metric))
    titles(state, ax, metric, f"Mean and {conf_tag(state)}% confidence interval per condition, {len(state.runs)} runs")
    finish(state, fig, f"means_{metric}_{conf_tag(state)}")


def plot_runs(state: State) -> None:
    metric = pick("Metric to plot:", state.metrics)
    if metric is None:
        return
    groups = [(state.label(key), values_of(runs, metric)) for key, runs in state.conditions.items()]
    groups = [(label, values) for label, values in groups if values]
    if not groups:
        print(f"\nNo runs have a value for {metric}.")
        return
    jitter = random.Random(533)
    names = [f"{label}  (n={len(values)})" for label, values in groups]
    fig, ax = plt.subplots(figsize=(width_for(names) + 1, 1.6 + 0.6 * len(groups)))
    for y, (_, values) in enumerate(groups):
        ys = [y + jitter.uniform(-0.18, 0.18) for _ in values]
        ax.scatter(values, ys, s=42, color=SERIES[0], alpha=0.75, edgecolors="white", linewidths=1,
                   label="one run" if y == 0 else None, zorder=2)
        mean = sum(values) / len(values)
        ax.plot([mean, mean], [y - 0.3, y + 0.3], color=INK, linewidth=2, solid_capstyle="round",
                label="mean" if y == 0 else None, zorder=3)
    ax.set_yticks(range(len(groups)), names)
    ax.set_ylim(-0.6, len(groups) - 0.4)
    ax.invert_yaxis()
    ax.grid(axis="y", visible=False)
    ax.tick_params(axis="y", length=0, labelcolor=INK)
    ax.set_xlabel(axis_label(metric))
    ax.legend(loc="upper left", bbox_to_anchor=(1, 1), fontsize=9)
    titles(state, ax, metric, f"Every run's value per condition, {sum(len(v) for _, v in groups)} runs")
    finish(state, fig, f"runs_{metric}")


def plot_vs_factor(state: State) -> None:
    numeric = [f for f in state.varying() if all(to_number(run[f]) is not None for run in state.runs)]
    if not numeric:
        print("\nNo numeric factor varies between the current runs.")
        return
    factor = pick("Factor for the x axis:", numeric)
    if factor is None:
        return
    metric = pick("Metric to plot:", state.metrics)
    if metric is None:
        return
    others = [f for f in state.varying() if f != factor]
    lines: dict[str, list[tuple[float, dict]]] = {}
    for key, runs in state.conditions.items():
        values = values_of(runs, metric)
        if not values:
            continue
        name = ", ".join(f"{f}={key[state.factors.index(f)]}" for f in others) or "all runs"
        lines.setdefault(name, []).append((float(key[state.factors.index(factor)]), summarize(values, state.confidence)))
    if not lines:
        print(f"\nNo runs have a value for {metric}.")
        return
    if len(lines) > len(SERIES):
        print(f"\n{len(lines)} lines is more than the {len(SERIES)} colours available; add a filter in Settings first.")
        return
    fig, ax = plt.subplots(figsize=(8, 5))
    xs = sorted({x for points in lines.values() for x, _ in points})
    log = xs[0] > 0 and xs[-1] / xs[0] >= LOG_SPAN

    def dodge(x: float, index: int) -> float:
        """Shift each series a little along x so error bars at the same level don't overlap."""
        step = (index - (len(lines) - 1) / 2) * 0.015
        if log:
            return x * 10 ** (step * (math.log10(xs[-1]) - math.log10(xs[0])))
        return x + step * ((xs[-1] - xs[0]) or 1)

    handles, ends = [], []
    for index, (name, points) in enumerate(lines.items()):
        points.sort(key=lambda point: point[0])
        x = [dodge(point, index) for point, _ in points]
        y = [stats["mean"] for _, stats in points]
        low = [stats["mean"] - stats.get("ci_low", stats["mean"]) for _, stats in points]
        high = [stats.get("ci_high", stats["mean"]) - stats["mean"] for _, stats in points]
        style = dict(color=SERIES[index], marker=MARKERS[index], markersize=8, markeredgecolor="white",
                     markeredgewidth=1.2, linewidth=2)
        ax.errorbar(x, y, yerr=[low, high], elinewidth=1.2, capsize=0, zorder=2 + index, **style)
        handles.append(Line2D([], [], label=name, **style))
        ends.append((x[-1], y[-1], name))
    if log:
        ax.set_xscale("log")
    ax.set_xticks(xs, [f"{x:g}" for x in xs])
    ax.minorticks_off()
    ax.set_xlabel(factor)
    ax.set_ylabel(axis_label(metric))
    ax.grid(axis="x", visible=False)
    # Direct labels instead of a legend for up to 4 lines, unless two line ends are close enough to collide.
    low_y, high_y = ax.get_ylim()
    gap = 0.05 * (high_y - low_y)
    by_y = sorted(ends, key=lambda end: end[1])
    direct_labels = 1 < len(ends) <= 4 and all(b[1] - a[1] > gap for a, b in zip(by_y, by_y[1:]))
    if direct_labels:
        low_x, high_x = ax.get_xlim()
        if log:
            ax.set_xlim(right=high_x * (high_x / low_x) ** 0.12)
        else:
            ax.set_xlim(right=high_x + 0.12 * ((high_x - low_x) or 1))
        for x, y, name in ends:
            ax.annotate(name, (x, y), xytext=(8, 0), textcoords="offset points", va="center", fontsize=9, color=INK)
    elif len(lines) > 1:
        ax.legend(handles=handles, loc="upper left", bbox_to_anchor=(1.02, 1), fontsize=9)
    titles(state, ax, f"{metric} by {factor}", f"Mean and {conf_tag(state)}% confidence interval per condition")
    finish(state, fig, f"vs_{factor}_{metric}_{conf_tag(state)}")


def plots(state: State) -> None:
    while True:
        choice = menu("Plots (saved as PNG):", [
            ("means", "Means with confidence intervals"),
            ("runs", "Per-run values"),
            ("factor", "Metric vs a numeric factor"),
        ])
        if choice == "b":
            return
        {"means": plot_means, "runs": plot_runs, "factor": plot_vs_factor}[choice](state)


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------
def settings(state: State) -> None:
    while True:
        options = [
            ("confidence", f"Confidence level (now {conf_tag(state)}%)"),
            ("metrics", "Metric set (now " + ("all metrics" if state.use_all_metrics else "key metrics") + ")"),
        ]
        if any("cpu_model_flag" in run for run in state.all_runs):
            options.append(("flagged", "Exclude CPU-flagged runs (now " + ("on" if state.exclude_flagged else "off") + ")"))
        remaining_filters = [f for f in state.varying(state.all_runs) if f not in state.filters]
        if remaining_filters:
            options.append(("filter", "Add a filter (keep runs with factor = value)"))
        if state.filters:
            options.append(("clear", "Clear filters (" + ", ".join(f"{f}={v}" for f, v in state.filters.items()) + ")"))
        choice = menu(f"Settings | {state.status()}", options)
        if choice == "b":
            return
        if choice == "confidence":
            answer = ask("Confidence level, e.g. 0.95 or 95: ")
            value = to_number(answer)
            if value is not None and 1 < value < 100:
                value /= 100
            if value is None or not 0 < value < 1:
                print("Enter a number between 0 and 1, or a percentage between 1 and 100.")
            else:
                state.confidence = value
        elif choice == "metrics":
            if not state.key_metrics:
                print("This file has none of the key metrics, so all metrics are used.")
            else:
                state.use_all_metrics = not state.use_all_metrics
        elif choice == "flagged":
            state.exclude_flagged = not state.exclude_flagged
            if not state.runs:
                print("That leaves no runs, so it was turned off again.")
                state.exclude_flagged = False
        elif choice == "filter":
            factor = pick("Filter on factor:", remaining_filters)
            if factor:
                values = sorted({run[factor] for run in state.runs}, key=lambda v: sort_key((v,)))
                value = pick(f"Keep runs where {factor} is:", values)
                if value is not None:
                    state.filters[factor] = value
        elif choice == "clear":
            state.filters.clear()


# ---------------------------------------------------------------------------
# Main menu
# ---------------------------------------------------------------------------
def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("results_csv", type=Path, help="per-run CSV written by aggregate_results.py")
    args = parser.parse_args()
    style_plots()
    try:
        state = State(args.results_csv)
    except (OSError, UnicodeDecodeError, csv.Error, ValueError) as error:
        print(f"Error: cannot read {args.results_csv}: {error}", file=sys.stderr)
        return 1
    if not state.all_runs:
        print(f"Error: {args.results_csv} has no runs.", file=sys.stderr)
        return 1
    if not state.key_metrics:
        print("This file has none of the key metrics, so all metrics are used.")

    actions = {"overview": overview, "ci": confidence_table, "compare": compare, "plots": plots, "settings": settings}
    try:
        while True:
            choice = menu(state.status(), [
                ("overview", "Overview of conditions"),
                ("ci", "Confidence intervals"),
                ("compare", "Compare conditions"),
                ("plots", "Plots"),
                ("settings", "Settings"),
            ], back=False)
            actions[choice](state)
    except Quit:
        pass
    except KeyboardInterrupt:
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
