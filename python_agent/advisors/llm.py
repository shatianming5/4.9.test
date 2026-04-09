from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Set
from urllib import request
from urllib.error import HTTPError


_MODEL_CACHE: Dict[str, Optional[str]] = {}
_SUPPORTED_MODEL_CACHE: Dict[str, List[str]] = {}
_MODEL_FALLBACKS: List[str] = [
    "gpt-5.4",
    "gpt-5-mini",
    "gpt-5.2",
    "gpt-5.2-codex",
    "gpt-4.1",
    "claude-sonnet-4.6",
    "claude-opus-4.6",
    "claude-sonnet-4.5",
    "claude-opus-4.5",
    "claude-haiku-4.5",
]
_RETRYABLE_MODEL_ERROR_TOKENS: tuple[str, ...] = (
    "model_not_supported",
    "not supported",
    "model not found",
    "model_not_found",
    "model_not_available",
    "not found",
    "unsupported_model",
    "invalid_request_body",
    "is not supported",
    "unsupported_api_for_model",
    "unsupported model",
    "model not accessible via",
    "not accessible via the /chat/completions endpoint",
    "max_tokens",
    "unsupported parameter",
    "unsupported params",
    "unsupported request",
    "bad request",
    "timeout",
    "timed out",
    "400",
)
_HTTP_REASON_TOKENS: tuple[str, ...] = (
    "response_format",
    "max_tokens",
    "unsupported parameter",
    "unsupported params",
    "json_object",
    "400",
    "429",
    "402",
)


def _decode_body(body: Any) -> str:
    if body is None:
        return ""
    if isinstance(body, (bytes, bytearray)):
        return body.decode("utf-8", errors="ignore").strip()
    return str(body).strip()


def _truncate(value: str, max_len: int = 280) -> str:
    text = (value or "").strip()
    if len(text) <= max_len:
        return text
    return f"{text[:max_len]}..."


def _parse_json_from_text(text: str):
    if not text:
        return None
    raw = text.strip()
    try:
        return json.loads(raw)
    except Exception:
        pass
    m = re.search(r"```json\\s*([\\s\\S]*?)```", raw, re.IGNORECASE)
    if m:
        try:
            return json.loads(m.group(1))
        except Exception:
            pass
    start = raw.find("{")
    if start >= 0:
        try:
            return json.loads(raw[start:])
        except Exception:
            pass
    return None


def _coerce_error_text(payload: str) -> str:
    text = (payload or "").strip()
    if not text:
        return text

    for _ in range(8):
        try:
            data = json.loads(text)
        except Exception:
            break

        if isinstance(data, str):
            if data == text:
                break
            text = data
            continue

        if isinstance(data, dict):
            err = data.get("error")
            if isinstance(err, dict):
                msg = err.get("message")
                code = err.get("code")
                if isinstance(msg, str):
                    t = msg.strip()
                    if t.startswith("{"):
                        text = t
                        continue
                    if code:
                        if isinstance(code, (int, float)):
                            return f"{int(code)}: {msg}"
                        return f"{code}: {msg}" if msg else code
                    return msg
                if code and isinstance(code, (str, int, float)):
                    return f"{code}"
                text = json.dumps(err)
                continue
            if isinstance(err, str):
                if err.startswith("{"):
                    text = err
                    continue
                return err

            msg = data.get("message")
            if isinstance(msg, str):
                t = msg.strip()
                if t.startswith("{"):
                    text = t
                    continue
                return msg
            if isinstance(data.get("error_description"), str):
                return data["error_description"]

        break

    if text.startswith('{"') and text.endswith('"}'):
        # keep best-effort parse of escaped nested strings
        try:
            return _coerce_error_text(json.loads(text))
        except Exception:
            return text

    return text


def _parse_error_for_retry(err_text: str) -> str:
    return (_coerce_error_text(err_text) or "").lower()


def _is_retryable_http_error(err_text: str) -> bool:
    if not err_text:
        return False
    return any(token in err_text for token in _HTTP_REASON_TOKENS)


def _is_retryable_error(err_text: str) -> bool:
    return any(token in err_text for token in _RETRYABLE_MODEL_ERROR_TOKENS)


def _parse_json_from_text_or_bytes(payload: Any):
    if payload is None:
        return None
    if isinstance(payload, (bytes, bytearray)):
        payload = payload.decode("utf-8", errors="ignore")
    return _parse_json_from_text(payload)


def _safe_error_text(payload: Any) -> str:
    if payload is None:
        return ""
    if isinstance(payload, bytes):
        return payload.decode("utf-8", errors="ignore").strip()
    return str(payload).strip()


def _normalize_model_id(model: str) -> str:
    return str(model).strip()


def _extract_model_name_for_request(raw_model: str) -> str:
    model = _normalize_model_id(raw_model)
    if "/" in model:
        model = model.rsplit("/", 1)[-1]
    return model.replace("github-copilot/", "")


def _fetch_chat_supported_models(url: str, timeout_s: int = 8) -> List[str]:
    base = url.rstrip("/")
    if base in _SUPPORTED_MODEL_CACHE:
        return _SUPPORTED_MODEL_CACHE[base]

    models: List[str] = []
    try:
        req = request.Request(base + "/models", headers={"Accept": "application/json, text/event-stream"})
        with request.urlopen(req, timeout=timeout_s) as resp:
            payload = resp.read()
            data = _parse_json_from_text_or_bytes(payload)
            items = data.get("data", []) if isinstance(data, dict) else []
            for item in items:
                if not isinstance(item, dict):
                    continue
                endpoints = item.get("supported_endpoints")
                if not isinstance(endpoints, list) or "/chat/completions" not in endpoints:
                    continue
                model_id = item.get("id")
                if isinstance(model_id, str) and model_id.strip():
                    models.append(model_id.strip())
    except Exception:
        models = []

    _SUPPORTED_MODEL_CACHE[base] = models
    return models


def _build_model_candidates(cfg, requested: str, skip_models: Optional[Set[str]] = None) -> List[str]:
    skip = {_extract_model_name_for_request(x) for x in (skip_models or set()) if x}
    explicit = [_extract_model_name_for_request(requested)]
    if requested:
        explicit.insert(0, _normalize_model_id(requested))
    ordered: List[str] = []
    for model in explicit + _MODEL_FALLBACKS:
        if not model:
            continue
        normalized = _extract_model_name_for_request(model)
        if normalized in skip:
            continue
        if normalized not in ordered:
            ordered.append(normalized)

    # If /models contains explicit supported set, prefer those but keep deterministic fallback
    chat_models = _fetch_chat_supported_models(cfg.llm_url.rstrip("/"))
    if chat_models:
        normalized_supported = {_extract_model_name_for_request(m) for m in chat_models}
        ordered_supported = [m for m in ordered if m in normalized_supported and m not in skip]
        if ordered_supported:
            return ordered_supported
        return ordered

    return ordered


def _resolve_model(cfg, requested: str, skip_models: Optional[Set[str]] = None) -> str:
    base = cfg.llm_url.rstrip("/")
    skip = {_extract_model_name_for_request(x) for x in (skip_models or set()) if x}
    ordered = _build_model_candidates(cfg, requested, skip_models=skip)
    chat_models = _fetch_chat_supported_models(base)

    if chat_models:
        norm_supported = {_extract_model_name_for_request(m) for m in chat_models}
        for model in ordered:
            norm = _extract_model_name_for_request(model)
            if norm in skip or not norm:
                continue
            if norm in norm_supported:
                return norm

        # Fallback to deterministic next model, even if /models endpoint lacks the field.
        for model in ordered:
            norm = _extract_model_name_for_request(model)
            if norm and norm not in skip:
                return norm

    # cache first successful candidate to speed up subsequent calls
    cached = _MODEL_CACHE.get(base)
    if cached:
        cached_norm = _extract_model_name_for_request(cached)
        if cached_norm and cached_norm not in skip:
            return cached_norm

    for model in ordered:
        norm = _extract_model_name_for_request(model)
        if norm and norm not in skip:
            return norm

    return _extract_model_name_for_request(requested) or _MODEL_FALLBACKS[0]


def _normalize(values, cfg):
    out = []
    uniq = set()
    for v in values:
        try:
            x = float(v)
        except Exception:
            continue
        if x != x or x == float("inf") or x == -float("inf"):
            continue
        x = min(cfg.x_max, max(cfg.x_min, x))
        k = f"{x:.12f}"
        if k in uniq:
            continue
        uniq.add(k)
        out.append(x)
        if len(out) >= cfg.llm_top_n:
            break
    return out


def _extract_payload(content):
    if not content or not isinstance(content, dict):
        return []
    candidates = (
        content.get("x_suggestions")
        or content.get("candidates")
        or content.get("x")
        or content.get("points")
    )
    return candidates if isinstance(candidates, list) else []


def _top_text(points_sorted):
    lines = []
    for i, p in enumerate(sorted(points_sorted, key=lambda x: x["y"], reverse=True)[:6], start=1):
        lines.append(f"{i}) x={p['x']}, y={p['y']}")
    return "\n".join(lines)


def _post_json(url: str, payload: Dict[str, Any], cfg) -> tuple[bool, str, str]:
    req = request.Request(
        url,
        method="POST",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream"},
    )
    if cfg.llm_api_key and cfg.llm_api_key != "_":
        req.add_header("Authorization", f"Bearer {cfg.llm_api_key}")

    try:
        with request.urlopen(req, timeout=max(1, cfg.llm_timeout_ms) / 1000) as resp:
            body = _safe_error_text(resp.read())
            return True, body, ""
    except HTTPError as err:
        body = err.read()
        raw = _safe_error_text(body)
        parsed = _coerce_error_text(raw)
        if not parsed:
            parsed = _coerce_error_text(f"{err.code} {err.reason} {raw}".strip())

        status = f"HTTP {err.code} {err.reason}".strip()
        if parsed:
            reason = _truncate(f"{status}: {parsed}", 500)
        elif raw:
            reason = _truncate(f"{status}: body={_truncate(raw, 360)}", 500)
        else:
            reason = status
        return False, raw, reason
    except Exception as err:
        raw = _safe_error_text(str(err))
        return False, raw, _truncate(f"{type(err).__name__}: {err}", 500)


def _should_disable_response_format(err_text: str) -> bool:
    return "response_format" in err_text or "json_object" in err_text


def _should_use_max_completion(err_text: str, use_max_completion_tokens: bool) -> bool:
    return ("max_tokens" in err_text or "unsupported parameter" in err_text) and not use_max_completion_tokens


def call_llm_advisor(cfg, state, points_sorted):
    best = state.get("best")
    best_text = f"best_so_far: x={best['x']}, y={best['y']}" if best else "best_so_far: none"
    base = cfg.llm_url.rstrip("/")

    requested_model = cfg.llm_model
    model = _resolve_model(cfg, requested_model)

    per_model_response_format: Dict[str, bool] = {model: True}
    per_model_max_completion: Dict[str, bool] = {model: False}
    failed_models: Set[str] = set()
    attempts = 0
    max_attempts = 16
    last_error = ""

    system_prompt = (
        "You are an optimizer assistant. "
        "Respond in strict json format. "
        "Return only JSON object with one key: x_suggestions (number list). "
        "The response must include the literal word json and only json content."
    )
    user_prompt = (
        f"Goal: maximize calc(x) on [{cfg.x_min}, {cfg.x_max}]. "
        f"{best_text}. evalsUsed={state['evalsUsed']}. "
        f"deterministic_top={_top_text(points_sorted)}. "
        "Return only JSON object with x suggestions."
    )
    url = base + "/chat/completions"

    template = {
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": max(0.0, min(1.0, cfg.llm_temperature)),
    }

    while attempts < max_attempts:
        attempts += 1

        use_response_format = per_model_response_format.setdefault(model, True)
        use_max_completion_tokens = per_model_max_completion.setdefault(model, False)

        payload = dict(template)
        payload["model"] = model
        payload["temperature"] = max(0.0, min(1.0, cfg.llm_temperature))

        if use_response_format:
            payload["response_format"] = {"type": "json_object"}
        if use_max_completion_tokens:
            payload["max_completion_tokens"] = 1200

        ok, body, reason = _post_json(url, payload, cfg)
        if not ok:
            err = _parse_error_for_retry(reason)
            err = (err or "").lower()
            last_error = reason

            if not use_response_format and _is_retryable_http_error(err):
                # after response_format fail, try max_completion_tokens before model switch.
                if not use_max_completion_tokens:
                    per_model_max_completion[model] = True
                    continue

            if _should_disable_response_format(err) and use_response_format:
                per_model_response_format[model] = False
                continue

            if _should_use_max_completion(err, use_max_completion_tokens):
                per_model_max_completion[model] = True
                continue

            # If the current model is not stable, mark it and try next one.
            if _is_retryable_error(err):
                failed_models.add(model)
                # keep toggles learned for that model
                next_model = _resolve_model(cfg, requested_model, skip_models=failed_models)
                if next_model == model:
                    # fallback safety when requested/fallback collapsed to one model
                    failed = set(failed_models)
                    if model in failed:
                        failed.remove(model)
                    if len(failed) > 0:
                        next_model = _resolve_model(cfg, requested_model, skip_models=failed)
                    if next_model == model:
                        return {
                            "ok": False,
                            "reason": last_error,
                            "model": model,
                            "xs": [],
                        }
                model = next_model
                continue

            return {
                "ok": False,
                "reason": last_error,
                "model": model,
                "xs": [],
            }

        parsed = _parse_json_from_text(body)
        if not parsed:
            return {
                "ok": False,
                "reason": f"invalid json payload: {body[:200]}",
                "model": model,
                "xs": [],
            }

        raw = (
            parsed.get("choices", [{}])[0].get("message", {}).get("content")
            or parsed.get("choices", [{}])[0].get("text")
            or parsed.get("content", "")
            or body
        )
        extracted = _extract_json_from_text(raw) if isinstance(raw, str) else raw
        candidates = _extract_payload(extracted) if isinstance(extracted, dict) else []
        xs = _normalize(candidates, cfg)
        if xs:
            _MODEL_CACHE[base] = model
            return {
                "ok": True,
                "xs": xs,
                "raw": parsed,
                "model": model,
                "reason": f"model={model} format={'json_object' if use_response_format else 'plain'}",
            }

        return {
            "ok": False,
            "reason": f"empty suggestion from model={model}: {str(raw)[:200]}",
            "model": model,
            "xs": [],
        }

    return {
        "ok": False,
        "reason": last_error or "advisor_retry_exhausted",
        "model": model if "model" in locals() else "",
        "xs": [],
    }


def _extract_json_from_text(content: str):
    if not isinstance(content, str):
        return content

    trimmed = content.strip()
    if trimmed.startswith("{"):
        try:
            return json.loads(trimmed)
        except Exception:
            pass

    m = re.search(r"```json\\s*([\\s\\S]*?)```", trimmed, re.IGNORECASE)
    if m:
        try:
            return json.loads(m.group(1))
        except Exception:
            pass

    start = trimmed.find("{")
    if start >= 0:
        try:
            return json.loads(trimmed[start:])
        except Exception:
            pass
    return trimmed
