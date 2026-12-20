"""
Scans benchmarkResults/<model>/<run>/summary_data.json across every model and
aggregates all-time benchmark volume: run count, executed cases, model
requests and iterations, wall-clock duration, and comparison cost. Prints
overall totals plus a per-model breakdown and writes ProjectMetadata.md.
Rerun any time after new runs; numbers come from the current log folders.

Usage:
    python -m utilityScripts.generateProjectMetadata
"""
import json
from collections import defaultdict
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
LOGS_DIR = PROJECT_ROOT / "benchmarkResults"
OUTPUT_FILE = PROJECT_ROOT / "ProjectMetadata.md"


# Format accumulated seconds for the project metadata table.
#
# @param seconds Elapsed time in seconds.
# @return value - Format accumulated seconds for the project metadata table.
def FormatDuration(seconds):
    total = int(round(seconds))
    days, total = divmod(total, 86400)
    hours, total = divmod(total, 3600)
    minutes = total // 60
    if days:
        return f"{days}d {hours}h {minutes}m"
    if hours:
        return f"{hours}h {minutes}m"
    return f"{minutes}m {total % 60}s"
# FormatDuration


# Read completed benchmark summaries from the output tree.
#
# @return iterator - Parsed JSON summaries used in aggregation.
def IterSummaries():
    if not LOGS_DIR.exists():
        return
    for modelDir in sorted(LOGS_DIR.iterdir()):
        if not modelDir.is_dir():
            continue
        for runDirectory in sorted(modelDir.iterdir()):
            if not runDirectory.is_dir():
                continue
            path = runDirectory / "summary_data.json"
            if not path.exists():
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            yield modelDir.name, runDirectory.name, data
# IterSummaries


# Initialize the counters used to aggregate benchmark runs.
#
# @return value - Initialize the counters used to aggregate benchmark runs.
def EmptyTotals():
    return {
        "runs": 0,
        "cases": 0,
        "requests": 0,
        "iterations": 0,
        "seconds": 0.0,
        "cost": 0.0,
        "runs_no_cost": 0,
    }
# EmptyTotals


# Aggregate saved runs and write the project metadata table.
def Main():
    perModel = defaultdict(EmptyTotals)
    overall = EmptyTotals()
    noSummaryFolders = 0

    if LOGS_DIR.exists():
        for modelDir in sorted(LOGS_DIR.iterdir()):
            if not modelDir.is_dir():
                continue
            for runDirectory in sorted(modelDir.iterdir()):
                if runDirectory.is_dir() and not (runDirectory / "summary_data.json").exists():
                    noSummaryFolders += 1

    for modelName, runName, data in IterSummaries():
        totals = data.get("totals") or {}
        runMeta = data.get("run") or {}
        for bucket in (overall, perModel[modelName]):
            bucket["runs"] += 1
            bucket["cases"] += int(totals.get("cases") or 0)
            bucket["requests"] += int(totals.get("model_requests") or 0)
            bucket["iterations"] += int(totals.get("model_iterations") or 0)
            bucket["seconds"] += float(runMeta.get("duration_seconds") or 0)
            cost = totals.get("comparison_cost_usd")
            if cost is None:
                bucket["runs_no_cost"] += 1
            else:
                bucket["cost"] += float(cost)

    lines = []
    lines.append("# All-Time Test Run Summary")
    lines.append("")
    lines.append(
        f"Aggregated from `{LOGS_DIR.name}/<model>/<run>/summary_data.json`. "
        "Runs are folders with a readable configuration name such as "
        "`Tools-True__DND-True__P21__ST10__JS1__DNDV1`. Cases are individual scenario "
        "executions across all runs. Model requests count every provider attempt; "
        "iterations count successful responses. Duration is summed wall-clock run time, "
        "excluding inter-case cooldown gaps between separate process invocations."
    )
    lines.append("")
    lines.append("## Overall (all models combined)")
    lines.append("")
    lines.append("| Runs | Cases | Model requests | Model iterations | Total time | Total cost | Runs without cost data |")
    lines.append("| ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    lines.append(
        f"| {overall['runs']} | {overall['cases']} | {overall['requests']} | "
        f"{overall['iterations']} | {FormatDuration(overall['seconds'])} | "
        f"${overall['cost']:.6f} | {overall['runs_no_cost']} |"
    )
    lines.append("")
    lines.append("## Per Model")
    lines.append("")
    lines.append("| Model | Runs | Cases | Model requests | Model iterations | Total time | Total cost | Runs without cost data |")
    lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for modelName in sorted(perModel, key=lambda m: -perModel[m]["cost"]):
        row = perModel[modelName]
        lines.append(
            f"| `{modelName}` | {row['runs']} | {row['cases']} | {row['requests']} | "
            f"{row['iterations']} | {FormatDuration(row['seconds'])} | "
            f"${row['cost']:.6f} | {row['runs_no_cost']} |"
        )
    lines.append("")
    if noSummaryFolders:
        lines.append(
            f"_{noSummaryFolders} additional run folders have no `summary_data.json` "
            "(crashed or interrupted before a summary was written) and are excluded "
            "from every count above._"
        )
        lines.append("")

    OUTPUT_FILE.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    print(f"Wrote summary to {OUTPUT_FILE}")
# Main


if __name__ == "__main__":
    Main()
