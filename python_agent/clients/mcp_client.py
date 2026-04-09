from __future__ import annotations

from urllib import request, parse, error
import json
import time
from typing import Any, Dict, Optional

from python_agent.runtime.extract import extract_y


DEFAULT_PROTOCOL_VERSION = "2024-11-05"
DEFAULT_ACCEPT = "application/json, text/event-stream"
DEFAULT_TIMEOUT_MS = 15000
MAX_HTTP_RETRIES = 8


def _parse_sse_or_json(body_text: str):
    raw = (body_text or "").strip()
    if not raw:
        return None
    if raw.startswith("{"):
        return json.loads(raw)

    blocks = raw.splitlines()
    messages = []
    for line in blocks:
        if not line.startswith("data:"):
            continue
        data = line[len("data:"):].strip()
        if not data or data == "[DONE]":
            continue
        if data.startswith("{"):
            messages.append(json.loads(data))
    if not messages:
        raise ValueError(f"Cannot parse JSON-RPC payload from response: {raw[:200]}")
    return messages[-1]


class McpHttpAdapterClient:
    def __init__(self, *, endpoint: str, session_id_hint: str, timeout_ms: int = DEFAULT_TIMEOUT_MS, client_info: Optional[Dict[str, str]] = None):
        parsed = parse.urlsplit(endpoint)
        q = parse.parse_qs(parsed.query)
        q["sessionId"] = [session_id_hint]
        new_url = parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, parse.urlencode(q, doseq=True), parsed.fragment))
        self.endpoint = new_url
        self.protocol_version = DEFAULT_PROTOCOL_VERSION
        self.timeout_ms = max(500, timeout_ms)
        self.client_info = client_info or {"name": "mcp-http-adapter-python", "version": "1.0.0"}
        self.mcp_session_id = None
        self.rpc_id = 1

    def _next_id(self) -> int:
        nid = self.rpc_id
        self.rpc_id += 1
        return nid

    def _post_json_rpc(
        self, payload: Dict[str, Any], with_mcp_session: bool = True, max_retries: int = MAX_HTTP_RETRIES
    ):
        headers = {
            "Accept": DEFAULT_ACCEPT,
            "Content-Type": "application/json",
        }
        if with_mcp_session and self.mcp_session_id:
            headers["Mcp-Session-Id"] = self.mcp_session_id
        data = json.dumps(payload).encode("utf-8")
        req = request.Request(self.endpoint, method="POST", data=data, headers=headers)
        last_error = None
        for attempt in range(max_retries + 1):
            try:
                with request.urlopen(req, timeout=self.timeout_ms / 1000) as resp:
                    text = resp.read().decode("utf-8")
                    mcp_session = resp.headers.get("Mcp-Session-Id")
                    if mcp_session:
                        self.mcp_session_id = mcp_session
                    parsed = _parse_sse_or_json(text)
                    return {"status": resp.status, "parsed": parsed, "rawText": text}
            except error.HTTPError as e:
                text = e.read().decode("utf-8", errors="ignore")
                if e.code in (429, 500, 502, 503, 504) and attempt < max_retries:
                    wait = min(6.0, 0.5 * (2 ** attempt))
                    last_error = RuntimeError(f"HTTP {e.code} {e.reason}: {text}")
                    time.sleep(wait)
                    continue
                raise RuntimeError(f"HTTP {e.code} {e.reason}: {text}") from e
            except Exception as e:
                last_error = e
                if attempt < max_retries:
                    wait = min(6.0, 0.5 * (2 ** attempt))
                    time.sleep(wait)
                    continue
                raise
        if last_error:
            raise RuntimeError(f"HTTP request failed after retries: {last_error}")

    def initialize(self):
        payload = {
            "jsonrpc": "2.0",
            "id": self._next_id(),
            "method": "initialize",
            "params": {
                "protocolVersion": self.protocol_version,
                "capabilities": {},
                "clientInfo": self.client_info,
            },
        }
        parsed = self._post_json_rpc(payload, with_mcp_session=False)["parsed"]
        if parsed is None:
            raise RuntimeError("initialize: invalid response")
        if parsed.get("error"):
            raise RuntimeError(f"initialize failed: {parsed['error']}")

        self._post_json_rpc(
            {
                "jsonrpc": "2.0",
                "method": "notifications/initialized",
                "params": {},
            },
            with_mcp_session=True,
        )
        return parsed.get("result")

    def list_tools(self):
        parsed = self._post_json_rpc(
            {
                "jsonrpc": "2.0",
                "id": self._next_id(),
                "method": "tools/list",
                "params": {},
            }
        )["parsed"]
        if parsed.get("error"):
            raise RuntimeError(f"tools/list failed: {parsed['error']}")
        return parsed.get("result", {}).get("tools", [])

    def call_tool(self, name: str, args: Optional[Dict[str, Any]] = None):
        parsed = self._post_json_rpc(
            {
                "jsonrpc": "2.0",
                "id": self._next_id(),
                "method": "tools/call",
                "params": {"name": name, "arguments": args or {}},
            }
        )["parsed"]
        if parsed.get("error"):
            raise RuntimeError(f"tools/call failed: {parsed['error']}")
        return parsed.get("result")


class BlackBoxClient:
    def __init__(self, mcp_url: str, mcp_session_hint: str, timeout_ms: int, tool: str):
        self.tool = tool
        self.client = McpHttpAdapterClient(
            endpoint=mcp_url,
            session_id_hint=mcp_session_hint,
            timeout_ms=timeout_ms,
        )

    def init(self):
        self.client.initialize()
        tools = self.client.list_tools()
        names = [t.get("name") for t in tools if isinstance(t, dict)]
        if self.tool not in names:
            raise RuntimeError(f"Tool '{self.tool}' unavailable, got: {','.join(names)}")
        return tools

    def evaluate_at(self, x: float, retries: int = 2, timeout_ms: Optional[int] = None):
        last_err = None
        for attempt in range(retries + 1):
            try:
                started = __import__("time").time()
                result = self.client.call_tool(self.tool, {"x": x})
                y = extract_y(result)
                if y is None:
                    raise RuntimeError("No numeric y parsed from tool output")
                return {
                    "ok": True,
                    "x": x,
                    "y": y,
                    "raw": result,
                    "durationMs": int((__import__("time").time() - started) * 1000),
                }
            except Exception as err:
                last_err = err
                if attempt >= retries:
                    break
                import time
                time.sleep(0.06 * (attempt + 1))
                continue
        return {
            "ok": False,
            "x": x,
            "y": None,
            "raw": None,
            "durationMs": 0,
            "error": str(last_err or "unknown"),
        }
