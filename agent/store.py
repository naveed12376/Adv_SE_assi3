"""Prompt reading, file lookup by prompt number, and the results store."""
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Optional

import pandas as pd

from agent.config import DATASETS, IMAGE_EXTS, PROMPT_COLUMN_INDEX, RESULTS_FILE


def validate_dataset(dataset: str) -> str:
    """Return the dataset key or raise ValueError listing valid keys."""
    if dataset not in DATASETS:
        raise ValueError(
            f"Unknown dataset '{dataset}'. Valid datasets: {', '.join(DATASETS)}"
        )
    return dataset


def read_prompts(dataset: str) -> list:
    """Prompts of a dataset as a list. Prompt number N is index N-1."""
    validate_dataset(dataset)
    excel = DATASETS[dataset]["excel"]
    if not Path(excel).exists():
        raise FileNotFoundError(f"Excel file not found: {excel}")
    df = pd.read_excel(excel, header=None)
    if df.shape[1] <= PROMPT_COLUMN_INDEX:
        raise ValueError(f"{Path(excel).name} has no column B")
    prompts = [str(x).strip() for x in df.iloc[:, PROMPT_COLUMN_INDEX].dropna()]
    prompts = [p for p in prompts if p]
    if prompts and re.match(r"^prompts?$", prompts[0], re.I):
        prompts = prompts[1:]
    return prompts


def find_files(dataset: str, number: int) -> dict:
    """Locate image / html / zip for prompt `number` (files are named NN_slug.ext)."""
    validate_dataset(dataset)
    out_dir = Path(DATASETS[dataset]["out"])
    found = {"image": None, "html": None, "zip": None}
    if not out_dir.exists():
        return found
    for f in sorted(out_dir.glob(f"{number:02d}_*")):
        name = f.name.lower()
        if name.endswith(".debug.bin") or name.endswith(".tmp"):
            continue
        if name.endswith("_site.zip"):
            found["zip"] = found["zip"] or f
        elif f.suffix.lower() == ".html":
            found["html"] = found["html"] or f
        elif f.suffix.lower() in IMAGE_EXTS:
            found["image"] = found["image"] or f
    return found


# ---------- results store (outputs/results.json) ----------

def load_results() -> dict:
    if not Path(RESULTS_FILE).exists():
        return {}
    try:
        return json.loads(Path(RESULTS_FILE).read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def save_result(dataset: str, number: int, section: str, data: dict) -> None:
    """Store `data` under results["<dataset>:<NN>"][section] (atomic write)."""
    results = load_results()
    key = f"{dataset}:{number:02d}"
    entry = results.setdefault(key, {"dataset": dataset, "number": number})
    entry[section] = data
    Path(RESULTS_FILE).parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(Path(RESULTS_FILE).parent), suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(results, fh, indent=2)
    os.replace(tmp, RESULTS_FILE)


def get_result(dataset: str, number: int) -> Optional[dict]:
    return load_results().get(f"{dataset}:{number:02d}")


# ---------- quick status check:  python -m agent.store ----------

if __name__ == "__main__":
    from agent.config import GEMINI_MODEL

    print(f"Model: {GEMINI_MODEL}\n")
    for key in DATASETS:
        try:
            prompts = read_prompts(key)
        except Exception as e:
            print(f"{key:<11} ERROR: {e}")
            continue
        n_img = n_html = n_zip = 0
        for i in range(1, len(prompts) + 1):
            f = find_files(key, i)
            n_img += f["image"] is not None
            n_html += f["html"] is not None
            n_zip += f["zip"] is not None
        print(f"{key:<11} prompts={len(prompts):>3}  images={n_img:>3}  "
              f"html={n_html:>3}  zip={n_zip:>3}")
        print(f"   prompt 1 : {prompts[0][:70]}")
        f1 = find_files(key, 1)
        print(f"   file 1   : {f1['image'].name if f1['image'] else '(none)'}")