"""Fake `blender-mcp` stdio server for tests/test_mcp_session.py (newline-delimited JSON-RPC). tools/call answers
with one text item: {"status": "ok", "port": BLENDER_MCP_PORT, "tool": ..., "code": ...}; code containing SLEEP
never answers, code containing RAISE answers {"status": "error"}."""
import json
import os
import sys
import time

for line in sys.stdin:
    try:
        msg = json.loads(line)
    except ValueError:
        continue
    if "id" not in msg:
        continue
    if msg["method"] == "initialize":
        res = {"protocolVersion": "2025-06-18", "capabilities": {}, "serverInfo": {"name": "fake", "version": "1"}}
    elif msg["method"] == "tools/list":
        res = {"tools": [{"name": "execute_blender_code", "description": "run code"}]}
    else:
        p = msg["params"]
        code = (p.get("arguments") or {}).get("code") or ""
        if "SLEEP" in code:
            time.sleep(600)
        body = {"status": "error" if "RAISE" in code else "ok", "port": os.environ.get("BLENDER_MCP_PORT"),
                "tool": p["name"], "code": code}
        res = {"content": [{"type": "text", "text": json.dumps(body)}]}
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": res}) + "\n")
    sys.stdout.flush()
