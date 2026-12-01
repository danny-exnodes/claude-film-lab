"""Startup script of `blender.py gui` (issue #112): runs inside the Blender GUI opened with --online-mode, once the UI
is ready (bpy.app.timers). Nothing is saved.

  blender --online-mode FILE.blend --python tools/blender/gui_start.py -- [--frame N] [--camera-view] [--hide-mist]
          [--clip-end 30000]

--frame sets the current frame; --camera-view puts every 3D view into the camera view; --hide-mist hides the mist
volumes in the viewport only (hide_set + bounds display: a big volume box turns the viewport grey; renders keep it);
--clip-end raises the 3D views' clip end (30 km by default, for valley-wide scenes). In background mode (tests) only
the scene parts run.
"""
import importlib.util
import os
import sys

import bpy

HERE = os.path.dirname(os.path.abspath(__file__))


def _args(argv):
    argv = argv[argv.index("--") + 1:] if "--" in argv else []
    out = {"frame": None, "camera_view": False, "hide_mist": False, "clip_end": 30000.0}
    i = 0
    while i < len(argv):
        k = argv[i]
        if k == "--frame":
            out["frame"] = int(argv[i + 1])
            i += 2
        elif k == "--clip-end":
            out["clip_end"] = float(argv[i + 1])
            i += 2
        elif k == "--camera-view":
            out["camera_view"] = True
            i += 1
        elif k == "--hide-mist":
            out["hide_mist"] = True
            i += 1
        else:
            i += 1
    return out


def _mist():
    sp = importlib.util.spec_from_file_location("film_blender_mist", os.path.join(HERE, "mist.py"))
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    return mod


def setup(opts):
    sc = bpy.context.scene
    done = []
    if opts["frame"] is not None:
        sc.frame_set(opts["frame"])
        done.append(f"frame {opts['frame']}")
    if opts["hide_mist"]:
        names = _mist().viewport_bounds(_mist().find_mist(sc))
        done.append(f"mist hidden in the viewport: {', '.join(names) or 'none found'}")
    wm = getattr(bpy.context, "window_manager", None)
    for win in (wm.windows if wm else []):
        for area in win.screen.areas:
            if area.type != "VIEW_3D":
                continue
            for space in area.spaces:
                if space.type == "VIEW_3D":
                    space.clip_end = max(space.clip_end, opts["clip_end"])
                    if opts["camera_view"] and sc.camera is not None:
                        space.region_3d.view_perspective = "CAMERA"
    print("film-blender: gui ready: " + ("; ".join(done) or "file opened"), flush=True)
    return None                         # timers: run once


def main():
    opts = _args(sys.argv)
    if bpy.app.background:
        setup(opts)
    else:
        bpy.app.timers.register(lambda: setup(opts), first_interval=1.0)


if __name__ == "__main__":
    main()
