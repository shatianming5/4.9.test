from __future__ import annotations

import os
import sys
from pathlib import Path


if __package__ is None:
    repo_root = Path(__file__).resolve().parent.parent
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))

from python_agent.cli import parse_args
from python_agent.clients.mcp_client import BlackBoxClient
from python_agent.orchestrator.runner import run_with_resume


def main():
    cfg = parse_args()
    client = BlackBoxClient(
        mcp_url=cfg.mcp_url,
        mcp_session_hint=cfg.mcp_session_hint,
        timeout_ms=cfg.timeout_ms,
        tool=cfg.tool,
    )
    client.init()
    return run_with_resume(cfg, client)


if __name__ == "__main__":
    main()
