"""Vision-based WCAG review of UI screenshots (Gemini free tier)."""
import argparse
import base64
import io
import json
import time

from langchain_core.messages import HumanMessage
from langchain_google_genai import ChatGoogleGenerativeAI
from PIL import Image

from agent.config import GEMINI_MODEL
from agent.store import find_files, get_result, save_result, validate_dataset

CRITERIA = ["contrast", "text_size", "hierarchy", "color_independence", "interactive_clarity"]

RUBRIC = """You are a strict WCAG 2.2 accessibility auditor reviewing a screenshot of a web UI.
Assume the page has accessibility problems and actively look for them: small or light-grey text, low-contrast buttons, missing visible labels, tiny click targets, meaning shown by colour only, weak headings, crowded layout.
Score each criterion from 1 to 10 with these anchors: 10 = no problem at all (rare), 8 = one minor issue, 6 = several minor issues or one clear issue, 4 = clear failures, 2 = severe failures. Never give above 8 unless you checked that criterion carefully and found nothing wrong.

Criteria:
- contrast: text and UI components against their background (WCAG 1.4.3, 1.4.11)
- text_size: body text size, readability and spacing (WCAG 1.4.4, 1.4.12)
- hierarchy: clear headings, grouping and reading order (WCAG 1.3.1, 2.4.6)
- color_independence: meaning not conveyed by colour alone (WCAG 1.4.1)
- interactive_clarity: buttons, links and fields look interactive, have visible labels and adequate size (WCAG 2.5.8, 3.3.2)

issue_count = number of distinct visible problems. issues = up to 5 most important, each naming the specific visible element (for example "grey caption text under pricing cards"), under 15 words. summary = one sentence.

Return ONLY a JSON object in exactly this form:
{"contrast": 0, "text_size": 0, "hierarchy": 0, "color_independence": 0,
 "interactive_clarity": 0, "issue_count": 0, "issues": ["..."], "summary": "..."}"""


_llm = None


def get_llm():
    global _llm
    if _llm is None:
        _llm = ChatGoogleGenerativeAI(model=GEMINI_MODEL, max_retries=2, timeout=120)
    return _llm


def _text(reply) -> str:
    """Reply text, whether content is a plain string or a list of blocks."""
    content = reply.content
    if isinstance(content, str):
        return content
    parts = []
    for block in content:
        if isinstance(block, str):
            parts.append(block)
        elif isinstance(block, dict) and block.get("type") == "text":
            parts.append(block.get("text", ""))
    return "".join(parts)


def _prepare_image(path) -> str:
    img = Image.open(path).convert("RGB")
    img.thumbnail((1400, 3200))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode()


def _parse(text: str) -> dict:
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("no JSON object in reply")
    return json.loads(text[start:end + 1])


def _clean(d: dict) -> dict:
    scores = {k: max(1.0, min(10.0, float(d[k]))) for k in CRITERIA}
    issues = [str(x)[:140] for x in d.get("issues", [])][:5]
    try:
        count = int(d.get("issue_count", len(issues)))
    except (TypeError, ValueError):
        count = len(issues)
    return {
        **scores,
        "overall": round(sum(scores.values()) / len(scores), 2),
        "issue_count": count,
        "issues": issues,
        "summary": str(d.get("summary", ""))[:300],
        "model": GEMINI_MODEL,
    }


def review_image(dataset: str, number: int, force: bool = False) -> dict:
    """Review one screenshot. Uses the cached result unless force=True."""
    try:
        validate_dataset(dataset)
    except ValueError as e:
        return {"error": str(e)}

    existing = get_result(dataset, number)
    if not force and existing and "review" in existing:
        return {**existing["review"], "cached": True}

    img_path = find_files(dataset, number)["image"]
    if img_path is None:
        return {"error": f"No screenshot found for {dataset} prompt {number}"}

    b64 = _prepare_image(img_path)
    msg = HumanMessage(content=[
        {"type": "text", "text": RUBRIC},
        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
    ])

    last_err = ""
    for attempt in range(1, 4):
        try:
            reply = get_llm().invoke([msg])
            data = _clean(_parse(_text(reply)))
            data["file"] = img_path.name
            save_result(dataset, number, "review", data)
            return {**data, "cached": False}
        except Exception as e:  # noqa: BLE001
            last_err = str(e)
            if "429" in last_err or "RESOURCE_EXHAUSTED" in last_err:
                return {"error": "quota", "detail": last_err[:200]}
            time.sleep(2 * attempt)
    return {"error": "review failed", "detail": last_err[:200]}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--number", type=int, required=True)
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    print(json.dumps(review_image(a.dataset, a.number, a.force), indent=2))