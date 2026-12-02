"""Fake `blender --background ... --command blender_mcp --port N` for tests/test_mcp_session.py: listens on
127.0.0.1:N like the MCP add-on. FAKE_BLENDER_MODE: ok (default) | exit (leave with 3 at once) | silent (never
listen) | slow (listen after 1.5 s)."""
import os
import socket
import sys
import time

mode = os.environ.get("FAKE_BLENDER_MODE", "ok")
port = int(sys.argv[sys.argv.index("--port") + 1])
print("fake blender", mode, port, "render", os.environ.get("FILM_MCP_RENDER"), flush=True)
if mode == "exit":
    print("film-mcp-session: refused: fake start failure", flush=True)
    sys.exit(3)
if mode == "silent":
    time.sleep(600)
if mode == "slow":
    time.sleep(1.5)
srv = socket.socket()
srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
srv.bind(("127.0.0.1", port))
srv.listen(8)
while True:
    c, _ = srv.accept()
    c.close()
