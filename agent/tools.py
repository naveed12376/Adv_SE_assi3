"""Agent tools. Every tool returns a short JSON string and never raises."""
import json
import statistics
from datetime import datetime
from typing import Optional

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from langchain_core.tools import tool  # noqa: E402

from agent.config import CHARTS_DIR, DATASETS, ROOT  # noqa: E402
from agent.review import CRITERIA, review_image  # noqa: E402
from agent.store import (  # noqa: E402
    find_files, get_result, load_results, read_prompts, validate_dataset,
)

COLORS = {"default": "#4C78A8", "wcag": "#54A24B", "wcag_fault": "#E45756"}


def _json(obj) -> str:
    return json.dumps(obj, ensure_ascii=False)


# ---------- helpers (also used outside the agent) ----------

def collect(dataset: str) -> list:
    """Sorted list of (prompt_number, review_dict) for a dataset."""
    rows = []
    for entry in load_results().values():
        if entry.get("dataset") == dataset and "review" in entry:
            rows.append((entry["number"], entry["review"]))
    return sorted(rows, key=lambda r: r[0])


def compute_stats(dataset: Optional[str] = None) -> dict:
    names = [dataset] if dataset else list(DATASETS)
    stats, overall_by_num = {}, {}
    for ds in list(DATASETS):          # always load all, for paired comparison
        rows = collect(ds)
        if not rows:
            stats[ds] = {"reviewed": 0}
            continue
        overall = [r["overall"] for _, r in rows]
        stats[ds] = {
            "reviewed": len(rows),
            "mean_overall": round(statistics.mean(overall), 2),
            "std_overall": round(statistics.pstdev(overall), 2),
            "mean_issue_count": round(statistics.mean(r["issue_count"] for _, r in rows), 2),
            "criteria_means": {
                c: round(statistics.mean(r[c] for _, r in rows), 2) for c in CRITERIA
            },
            "lowest_prompts": [
                {"number": n, "overall": r["overall"]}
                for n, r in sorted(rows, key=lambda x: x[1]["overall"])[:2]
            ],
        }
        overall_by_num[ds] = {n: r["overall"] for n, r in rows}
    base = overall_by_num.get("default", {})
    for ds in DATASETS:
        if ds == "default" or ds not in overall_by_num:
            continue
        common = set(base) & set(overall_by_num[ds])
        if common:
            diff = statistics.mean(overall_by_num[ds][n] - base[n] for n in common)
            stats[ds]["mean_diff_vs_default_same_prompts"] = round(diff, 2)
            stats[ds]["paired_prompts"] = len(common)
    return {ds: stats[ds] for ds in names}


def make_chart(metric: str = "overall") -> dict:
    if metric not in ("overall", "issue_count"):
        return {"error": "metric must be 'overall' or 'issue_count'"}
    stats = compute_stats()
    have = [d for d in DATASETS if stats[d].get("reviewed")]
    if not have:
        return {"error": "No reviews stored yet. Review some screenshots first."}

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12, 5))
    for i, ds in enumerate(have):
        vals = [r[metric] for _, r in collect(ds)]
        ax1.bar(i, statistics.mean(vals), yerr=statistics.pstdev(vals), capsize=6,
                color=COLORS[ds], alpha=0.85)
        ax1.scatter([i] * len(vals), vals, color="black", s=14, zorder=3)
    ax1.set_xticks(range(len(have)))
    ax1.set_xticklabels(have)
    label = "Overall score (1-10)" if metric == "overall" else "Issues found per screenshot"
    ax1.set_ylabel(label)
    ax1.set_title(f"Mean {metric.replace('_', ' ')} per dataset (bars: mean, whiskers: std, dots: prompts)",
                  fontsize=9)
    if metric == "overall":
        ax1.set_ylim(0, 10)

    width = 0.8 / len(have)
    for j, ds in enumerate(have):
        ax2.bar([k + j * width for k in range(len(CRITERIA))],
                [stats[ds]["criteria_means"][c] for c in CRITERIA],
                width, label=f"{ds} (n={stats[ds]['reviewed']})", color=COLORS[ds])
    ax2.set_xticks([k + width * (len(have) - 1) / 2 for k in range(len(CRITERIA))])
    ax2.set_xticklabels([c.replace("_", "\n") for c in CRITERIA], fontsize=8)
    ax2.set_ylim(0, 10)
    ax2.set_ylabel("Mean score (1-10)")
    ax2.set_title("Mean score per WCAG criterion", fontsize=9)
    ax2.legend(fontsize=8, loc="upper center", bbox_to_anchor=(0.5, -0.2), ncol=3)
    fig.tight_layout()

    CHARTS_DIR.mkdir(parents=True, exist_ok=True)
    path = CHARTS_DIR / f"{metric}_{datetime.now():%Y%m%d_%H%M%S}.png"
    fig.savefig(path, dpi=200, bbox_inches="tight")
    plt.close(fig)
    return {
        "chart": str(path.relative_to(ROOT)),
        "means": {d: stats[d][f"mean_{metric}"] for d in have},
        "n": {d: stats[d]["reviewed"] for d in have},
    }


# ---------- the four agent tools ----------

@tool
def load_prompts(dataset: str, number: Optional[int] = None,
                 keyword: Optional[str] = None) -> str:
    """Read UI-generation prompts from a dataset: 'default', 'wcag' or 'wcag_fault'.
    Give `number` (1-based) for one prompt, or `keyword` to search the prompt text
    (case-insensitive). With neither, returns the count and the first 5 prompts.
    Each item says whether a screenshot exists and whether it was already reviewed."""
    try:
        validate_dataset(dataset)
        prompts = read_prompts(dataset)
    except Exception as e:  # noqa: BLE001
        return _json({"error": str(e)})
    items = []
    for i, text in enumerate(prompts, start=1):
        if number is not None and i != number:
            continue
        if keyword and keyword.lower() not in text.lower():
            continue
        res = get_result(dataset, i)
        items.append({
            "number": i,
            "prompt": text[:200],
            "has_screenshot": find_files(dataset, i)["image"] is not None,
            "reviewed": bool(res and "review" in res),
        })
    if number is not None and not items:
        return _json({"error": f"Prompt {number} not found; dataset has {len(prompts)} prompts"})
    matches = len(items)
    if number is None and not keyword:
        items = items[:5]
    return _json({"dataset": dataset, "total_prompts": len(prompts),
                  "matches": matches, "shown": items[:10]})


@tool
def review_screenshot(dataset: str, number: int) -> str:
    """Accessibility review of the screenshot for prompt `number` (1-based) in `dataset`
    ('default', 'wcag' or 'wcag_fault'). A vision model scores five WCAG criteria
    (contrast, text_size, hierarchy, color_independence, interactive_clarity) from 1 to 10
    and returns an overall score, the issue count, the main visible issues and a summary.
    Returns the stored result when one exists, otherwise calls the vision model."""
    res = review_image(dataset, number)
    if "error" in res:
        return _json(res)
    keep = CRITERIA + ["overall", "issue_count", "issues", "summary", "cached"]
    out = {"dataset": dataset, "number": number}
    out.update({k: res[k] for k in keep if k in res})
    return _json(out)


@tool
def get_statistics(dataset: Optional[str] = None) -> str:
    """Summary statistics of the stored accessibility reviews. Give `dataset`
    ('default', 'wcag' or 'wcag_fault') for one dataset, or leave empty for all three.
    Returns, per dataset: number reviewed, mean and std of the overall score, mean issue
    count, mean score per criterion, the two lowest-scoring prompts, and the mean
    difference versus the default dataset on the same prompt numbers."""
    try:
        if dataset:
            validate_dataset(dataset)
        return _json(compute_stats(dataset))
    except Exception as e:  # noqa: BLE001
        return _json({"error": str(e)})


@tool
def plot_results(metric: str = "overall") -> str:
    """Create and save a comparison chart of the stored review results for the three
    datasets. `metric` is 'overall' (score 1-10) or 'issue_count'. The left panel shows the
    mean per dataset with spread; the right panel shows the mean score per WCAG criterion.
    Returns the chart file path and the means."""
    try:
        return _json(make_chart(metric))
    except Exception as e:  # noqa: BLE001
        return _json({"error": str(e)})


TOOLS = [load_prompts, review_screenshot, get_statistics, plot_results]