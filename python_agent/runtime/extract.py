from __future__ import annotations

import json
from typing import Any


def _to_number(value: Any):
    try:
        if isinstance(value, bool):
            return None
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if num == num and num != float("inf") and num != -float("inf") else None


def _candidate_from_obj(obj: Any):
    if isinstance(obj, (int, float)):
        return _to_number(obj)
    if isinstance(obj, dict):
        return _to_number(
            obj.get("y", obj.get("value", obj.get("output", obj.get("result"))))
        )
    return None


def _extract_from_text_blob(text: str):
    parsed = _to_number(text.strip())
    if parsed is not None:
        return parsed
    try:
        nested = json.loads(text)
    except Exception:
        return None
    return _candidate_from_obj(nested)


def extract_y(result: Any):
    if result is None:
        return None
    if isinstance(result, (int, float)):
        return _to_number(result)

    if isinstance(result, dict):
        if "content" in result and isinstance(result["content"], list):
            for item in result["content"]:
                if not isinstance(item, dict) or item.get("type") != "text":
                    continue
                txt = item.get("text")
                if isinstance(txt, str):
                    parsed = _extract_from_text_blob(txt)
                    if parsed is not None:
                        return parsed

        if "structuredContent" in result:
            candidate = _candidate_from_obj(result["structuredContent"])
            if candidate is not None:
                return candidate

        if "text" in result and isinstance(result["text"], str):
            parsed = _extract_from_text_blob(result["text"])
            if parsed is not None:
                return parsed

    return None
