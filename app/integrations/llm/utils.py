import json
import re
from typing import Any, Dict
from urllib.parse import urlsplit, urlunsplit


def clean_json_text(text: str) -> str:
    """Strips markdown code blocks if the LLM output wrapped the JSON."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


def parse_structured_json(text: str) -> Dict[str, Any]:
    """Parses LLM text into a JSON dictionary, handling markdown fences and surrounding prose."""
    cleaned = clean_json_text(text)

    # First attempt: direct parse
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        # Second attempt: extract fenced ```json ... ``` block anywhere in text
        fenced_match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", text)
        if fenced_match:
            try:
                parsed = json.loads(fenced_match.group(1).strip())
            except json.JSONDecodeError:
                parsed = _extract_first_json_value(text)
        else:
            parsed = _extract_first_json_value(text)

    if isinstance(parsed, list):
        parsed = {"evaluations": parsed}
    if not isinstance(parsed, dict):
        raise ValueError("Parsed JSON is not an object/dictionary or list")
    return parsed


def _extract_first_json_value(text: str) -> Any:
    """Finds and decodes the first JSON object or array embedded in prose."""
    decoder = json.JSONDecoder()
    obj_idx = text.find("{")
    arr_idx = text.find("[")
    candidates = [idx for idx in (obj_idx, arr_idx) if idx != -1]
    if not candidates:
        raise json.JSONDecodeError("No JSON object or array found in text", text, 0)

    start_idx = min(candidates)
    parsed, _ = decoder.raw_decode(text, start_idx)
    return parsed


def normalize_openai_base_url(base_url: str) -> str:
    """Normalizes an OpenAI-compatible base URL, appending /v1 when no path is given."""
    raw = (base_url or "").strip()
    if not raw:
        return "http://localhost:11434/v1"

    parts = urlsplit(raw)
    path = parts.path.rstrip("/")
    if not path:
        path = "/v1"

    return urlunsplit((parts.scheme, parts.netloc, path, parts.query, parts.fragment))
