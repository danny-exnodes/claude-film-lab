"""Render guard that runs INSIDE the background Blender of an agent's MCP session (#232, tools/blender/mcp_session.py):

    blender --background [file.blend] -P tools/blender/pathguard.py -P tools/blender/mcp_guard.py --online-mode
            --addons bl_ext.user_default.mcp --command blender_mcp --port <9881-9889>

A session is for scene, mesh, UV, rig and node work on the CPU. Rendering belongs to `blender.py render|still|...`
under the GPU lock (tools/gpu_run.py), so the session refuses it. The policy comes from FILM_MCP_RENDER:

  off      (default) every render and every bake is refused
  preview  a Workbench or EEVEE frame of at most 960x540 pixels is allowed (`mcp-session start --allow-render`);
           Cycles and bakes stay refused

A refused render cannot be cancelled from a handler, so the guard prints "film-mcp-session: refused ..." into the
session log and ends Blender at once (exit EXIT): the unsaved scene of the session is lost. mcp_session.py refuses
the usual render calls before they are sent, so this is the backstop for code that reaches a render another way.

The decision function (render_refusal) needs no bpy, so tests run it anywhere.
"""
import os
import sys

EXIT = 6                        # pathguard.py uses 5, gpudevice.py 4
MARK = "film-mcp-session: refused"
POLICIES = ("off", "preview")
PREVIEW_ENGINES = ("BLENDER_WORKBENCH", "BLENDER_EEVEE", "BLENDER_EEVEE_NEXT")
PREVIEW_PIXELS = 960 * 540


def policy(env=None):
    env = os.environ if env is None else env
    p = (env.get("FILM_MCP_RENDER") or "off").strip().lower()
    return p if p in POLICIES else "off"


def render_refusal(pol, engine, width, height, percentage=100, bake=False):
    """None when the session may render this frame, else the reason."""
    if bake:
        return "a bake runs on the render engine: bake with a script under the GPU lock (tools/gpu_run.py)"
    if pol != "preview":
        return ("this MCP session does not render (scene, mesh, UV, rig and node work only): use blender.py "
                "still|render|turntable under the GPU lock")
    if engine not in PREVIEW_ENGINES:
        return f"engine {engine}: an MCP session renders Workbench or EEVEE previews only (Cycles: blender.py render)"
    w = int(width * percentage / 100)
    h = int(height * percentage / 100)
    if w * h > PREVIEW_PIXELS:
        return f"{w}x{h}: an MCP session renders previews of at most 960x540 pixels"
    return None


def _stop(why):
    print(f"{MARK}: {why}", flush=True)
    os._exit(EXIT)


def install():
    import bpy                          # noqa: PLC0415 - only inside Blender

    if getattr(sys, "_film_mcp_guard", False):
        return
    sys._film_mcp_guard = True
    pol = policy()
    persistent = bpy.app.handlers.persistent

    @persistent
    def on_render_init(scene, *_):
        r = scene.render
        why = render_refusal(pol, r.engine, r.resolution_x, r.resolution_y, r.resolution_percentage)
        if why:
            _stop(why)

    @persistent
    def on_bake(*_):
        _stop(render_refusal(pol, "", 0, 0, bake=True))

    bpy.app.handlers.render_init.append(on_render_init)
    hooks = getattr(bpy.app.handlers, "object_bake_pre", None)
    if hooks is not None:
        hooks.append(on_bake)
    print(f"film-mcp-session: guard on (render {pol})", flush=True)


if __name__ == "__main__":
    try:
        import bpy  # noqa: F401
    except ImportError:
        print("mcp_guard.py runs inside Blender (tools/blender/mcp_session.py start)", file=sys.stderr)
        sys.exit(2)
    install()
