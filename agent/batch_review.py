"""Review many screenshots. Safe to stop and rerun: finished reviews are skipped.

Examples:
  python -m agent.batch_review --dataset all --numbers 1,5,9,13,17,21,25,29
  python -m agent.batch_review --dataset wcag --limit 3
"""
import argparse
import time

from agent.config import DATASETS
from agent.review import review_image
from agent.store import find_files, get_result, read_prompts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", choices=list(DATASETS) + ["all"], default="all")
    ap.add_argument("--numbers", default=None, help="comma list of prompt numbers, e.g. 1,5,9")
    ap.add_argument("--limit", type=int, default=None, help="max NEW reviews this run")
    ap.add_argument("--delay", type=float, default=6.0, help="seconds between calls")
    ap.add_argument("--force", action="store_true", help="redo existing reviews")
    args = ap.parse_args()

    datasets = list(DATASETS) if args.dataset == "all" else [args.dataset]
    chosen = [int(x) for x in args.numbers.split(",")] if args.numbers else None
    new_reviews = 0
    for ds in datasets:
        numbers = chosen or list(range(1, len(read_prompts(ds)) + 1))
        for i in numbers:
            if find_files(ds, i)["image"] is None:
                print(f"{ds:<11} #{i:02d} no screenshot, skipped")
                continue
            existing = get_result(ds, i)
            if not args.force and existing and "review" in existing:
                continue
            if args.limit is not None and new_reviews >= args.limit:
                print("Limit reached for this run.")
                return
            res = review_image(ds, i, force=args.force)
            new_reviews += 1
            if res.get("error") == "quota":
                print(f"QUOTA reached at {ds} #{i:02d}. Wait and rerun the same command; it resumes.")
                return
            if "error" in res:
                print(f"{ds:<11} #{i:02d} FAILED: {res['error']} {res.get('detail', '')}")
            else:
                print(f"{ds:<11} #{i:02d} overall={res['overall']:<5} issues={res['issue_count']}")
            time.sleep(args.delay)
    print("Done.")


if __name__ == "__main__":
    main()