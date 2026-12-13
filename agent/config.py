"""Central configuration: paths, dataset registry, model settings."""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

DATA = ROOT / "data"
OUT = ROOT / "outputs"
STITCH_DIR = ROOT / "stitch"
CHARTS_DIR = OUT / "charts"
DIAGRAMS_DIR = OUT / "diagrams"
TRANSCRIPTS_DIR = OUT / "transcripts"
RESULTS_FILE = OUT / "results.json"

# dataset key -> prompt file and output folder
DATASETS = {
    "default":    {"excel": DATA / "default_prompts.xlsx",    "out": OUT / "default"},
    "wcag":       {"excel": DATA / "wcag_prompts.xlsx",       "out": OUT / "wcag"},
    "wcag_fault": {"excel": DATA / "wcag_fault_prompts.xlsx", "out": OUT / "wcag_fault"},
}

PROMPT_COLUMN_INDEX = 1          # column B (0-based index)
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")
DEFAULT_DEVICE = "DESKTOP"
VALID_DEVICES = ("DESKTOP", "MOBILE", "TABLET", "AGNOSTIC")

GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
GENERATE_TIMEOUT_S = 1200        # max seconds for one Stitch generation
RECURSION_LIMIT = 25             # max graph steps per query