"""Real Blender renders of tools/blender (method: blender): a 64x36, 3-frame shot with every pass, a still twice (same
bytes), keyframes at another size, a Cycles still, a turntable and the lookbook. Free and local; skipped when no Blender
is found ($FILM_BLENDER, PATH, the usual install folders), so it skips in WSL and in cloud sessions.
Also mesh-prep (issue #69) on a box GLB. Run on the Windows PC:  cd tests && python -m unittest test_blender_render -v"""
import json, os, struct, subprocess, sys, textwrap, unittest, zlib
from pathlib import Path

import helpers

bl = helpers.load("blender/blender.py", "film_blender_cli_r")
BLENDER, _WHY = bl.find()
CLI = str(helpers.TOOLS / "blender" / "blender.py")

SHOT = {
    "version": 1, "size": [64, 36], "fps": 12, "seconds": 0.25, "seed": 5, "look": "ink-wash",
    "world": {"mist": 0.6, "mist_range": [4, 60], "sun": [35, 280]},
    "assets": [
        {"id": "ground", "src": "preset:ground", "params": {"width": 60, "depth": 60, "relief": 0.2}, "mask": False},
        {"id": "hills", "src": "preset:mountains", "at": [0, 30, -1], "params": {"width": 40, "depth": 12, "height": 10,
                                                                                  "peaks": 3, "res": 60}},
        {"id": "giot", "src": "preset:giot", "at": [0, 0, 0], "anim": {"action": "walk",
                                                                      "path": [[0, [0, 0, 0]], [0.25, [0.3, 0, 0]]]}}],
    "camera": {"move": "push-in", "from": [0, -4, 1.2], "to": [0, -3, 1.1], "target": "giot"},
    "passes": ["depth", "normal", "line", "mask"], "depth_range": [0.5, 60]}


def png_info(path):
    """(width, height, bit depth, colour type) from the IHDR chunk."""
    with open(path, "rb") as f:
        head = f.read(33)
    assert head[:8] == b"\x89PNG\r\n\x1a\n", path
    w, h, depth, ctype = struct.unpack(">IIBB", head[16:26])
    return w, h, depth, ctype


def gray(path, x, y):
    from PIL import Image
    im = Image.open(path)
    v = im.getpixel((x, y))
    return v if isinstance(v, (int, float)) else v[0]


def uv_sphere(r=1.0, nu=48, nv=24):
    """A closed UV sphere (outward winding, glTF Y up): its voxel remesh trips Blender 5.3 QuadriFlow without #200."""
    import numpy as np
    V = [[0.0, r, 0.0]]
    for i in range(1, nv):
        th = np.pi * i / nv
        for j in range(nu):
            ph = 2 * np.pi * j / nu
            V.append([r * np.sin(th) * np.cos(ph), r * np.cos(th), r * np.sin(th) * np.sin(ph)])
    V.append([0.0, -r, 0.0])
    last = len(V) - 1

    def ring(i, j):
        return 1 + (i - 1) * nu + j % nu
    F = []
    for j in range(nu):
        F.append([0, ring(1, j + 1), ring(1, j)])
        F.append([last, ring(nv - 1, j), ring(nv - 1, j + 1)])
    for i in range(1, nv - 1):
        for j in range(nu):
            a, b, c, d = ring(i, j), ring(i, j + 1), ring(i + 1, j + 1), ring(i + 1, j)
            F += [[a, b, c], [a, c, d]]
    return np.array(V), np.array(F)


@unittest.skipUnless(BLENDER, f"Blender not found ({_WHY})")
class TestBlenderRender(helpers.TmpDirCase, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.spec = self.tmp / "shot.json"
        self.spec.write_text(json.dumps(SHOT), encoding="utf-8")

    def cli(self, *args, timeout=1800):
        r = subprocess.run([sys.executable, CLI, *map(str, args)], capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace")
        return r

    def test_render_every_pass(self):
        out = self.tmp / "r"
        r = self.cli("render", self.spec, "--out", out)
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-3000:])
        for f in ("0001", "0002", "0003"):
            self.assertEqual(png_info(out / "beauty" / f"{f}.png")[:3], (64, 36, 8))
            self.assertEqual(png_info(out / "depth" / f"{f}.png"), (64, 36, 16, 0))
            self.assertEqual(png_info(out / "normal" / f"{f}.png"), (64, 36, 16, 2))
            self.assertEqual(png_info(out / "line" / f"{f}.png")[:2], (64, 36))
            self.assertTrue((out / "mask" / "giot" / f"{f}.png").is_file())
            self.assertTrue((out / "mask" / "hills" / f"{f}.png").is_file())
        self.assertFalse((out / "mask" / "ground").exists(), "mask: false")
        self.assertTrue((out / "beauty.mp4").is_file() and (out / "beauty.mp4").stat().st_size > 0)
        info = json.loads((out / "render.json").read_text(encoding="utf-8"))
        self.assertTrue(info["blender"].startswith("5."), info["blender"])
        self.assertIn(info["engine"], ("BLENDER_EEVEE", "CYCLES"))
        self.assertEqual(len(info["seconds_per_frame"]), 3)
        self.assertEqual(info["size"], [64, 36])
        self.assertEqual(info["depth_range"], [0.5, 60])
        print(f"\n  real render: {info['engine']} on {info['device']}, {info['mean_seconds_per_frame']} s/frame")
        try:
            import PIL  # noqa: F401
        except ImportError:
            return
        d = out / "depth" / "0002.png"
        from PIL import Image
        self.assertEqual(Image.open(d).getextrema()[0], 0, "the sky is black (far)")
        self.assertGreater(gray(d, 32, 30), 40000, "giot / the ground near the camera is near white")
        m = out / "mask" / "giot" / "0002.png"
        self.assertEqual(gray(m, 1, 1), 0)
        self.assertGreater(gray(m, 32, 22), 200, "giot is in the middle of the frame")

    def test_still_twice_same_bytes_and_cycles(self):
        a, b = self.tmp / "a.png", self.tmp / "b.png"
        for p in (a, b):
            r = self.cli("still", self.spec, "--frame", "2", "--out", p)
            self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-3000:])
        self.assertEqual(a.read_bytes(), b.read_bytes(), "same frame, same bytes")
        c = self.tmp / "c.png"
        r = self.cli("still", self.spec, "--frame", "2", "--out", c, "--engine", "cycles", "--look", "clay")
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-3000:])
        info = json.loads((self.tmp / "c.render.json").read_text(encoding="utf-8"))
        self.assertEqual(info["engine"], "CYCLES")
        self.assertRegex(info["device"], r"^(OPTIX|CUDA): ", "Cycles on the GPU, never the CPU (#115)")
        self.assertIs(info["denoising_use_gpu"], True, "OIDN on the GPU by default (#185)")

    def test_mp4_of_the_same_frames_is_the_same_bytes(self):
        """#180: scene.py encode_mp4 writes no stamp metadata (the ©day date tag), so two encodes of the same PNGs are
        the same bytes. Blender's FFmpeg on the CPU: no GPU work."""
        from PIL import Image
        frames = self.tmp / "frames"
        frames.mkdir()
        for f in range(1, 4):
            Image.new("RGB", (64, 36), (40 * f, 90, 200 - 30 * f)).save(frames / f"{f:04d}.png")
        script = self.tmp / "enc.py"
        script.write_text(textwrap.dedent(f"""
            import importlib.util, sys
            out = sys.argv[sys.argv.index("--") + 1]
            sys.argv = [sys.argv[0]]
            sp = importlib.util.spec_from_file_location("film_blender_scene", {str(helpers.TOOLS / "blender" / "scene.py")!r})
            m = importlib.util.module_from_spec(sp); sys.modules[sp.name] = m; sp.loader.exec_module(m)
            m.encode_mp4({str(frames)!r}, [1, 2, 3], 12, (64, 36), out)
        """), encoding="utf-8")
        got = []
        for name in ("a.mp4", "b.mp4"):
            r = subprocess.run([BLENDER, "-b", "--factory-startup", "--python-exit-code", "1", "-P", str(script), "--",
                                str(self.tmp / name)], capture_output=True, text=True, timeout=300, encoding="utf-8",
                               errors="replace")
            self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
            got.append((self.tmp / name).read_bytes())
        self.assertGreater(len(got[0]), 0)
        self.assertNotIn(b"\xa9day", got[0], "no date tag in the mp4")
        self.assertEqual(got[0], got[1], "same frames, same mp4 bytes")

    def test_keyframes_other_size(self):
        out = self.tmp / "kf"
        r = self.cli("keyframes", self.spec, "--out", out, "--size", "96x54")
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-3000:])
        self.assertEqual(png_info(out / "first.png")[:2], (96, 54))
        self.assertEqual(png_info(out / "last.png")[:2], (96, 54))
        kf = json.loads((out / "keyframes.json").read_text(encoding="utf-8"))
        self.assertEqual(kf["frames"], [1, 3])
        self.assertNotEqual((out / "first.png").read_bytes(), (out / "last.png").read_bytes(), "the camera moved")

    def make_blend(self, path):
        """A .blend (scene 24 fps) with a cube that slides x -3 -> 3 m over frames 1..25 (action 'slide', linear)."""
        script = textwrap.dedent(f"""
            import bpy
            sc = bpy.context.scene
            sc.render.fps, sc.render.fps_base = 24, 1.0
            for o in list(bpy.data.objects):
                bpy.data.objects.remove(o, do_unlink=True)
            bpy.context.preferences.edit.keyframe_new_interpolation_type = 'LINEAR'
            me = bpy.data.meshes.new('slider')
            s = 0.4
            me.from_pydata([(x, y, z) for x in (-s, s) for y in (-s, s) for z in (0, 2 * s)], [],
                           [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)])
            ob = bpy.data.objects.new('slider', me)
            sc.collection.objects.link(ob)
            ob.location = (-3, 0, 0)
            ob.keyframe_insert('location', frame=1)
            ob.location = (3, 0, 0)
            ob.keyframe_insert('location', frame=25)
            ob.animation_data.action.name = 'slide'
            bpy.ops.wm.save_as_mainfile(filepath={str(path)!r})
            """)
        r = subprocess.run([BLENDER, "-b", "--factory-startup", "--python-exit-code", "1", "--python-expr", script],
                           capture_output=True, text=True, timeout=600, encoding="utf-8", errors="replace")
        self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])

    def test_blend_action_keeps_its_timing_in_preview(self):
        """Issue #55: a 24 fps .blend action rendered with --preview (12 fps) is where the final render has it."""
        blend = self.tmp / "slide.blend"
        self.make_blend(blend)
        shot = {"version": 1, "size": [64, 36], "fps": 24, "seconds": 1, "seed": 1, "look": "clay",
                "assets": [{"id": "slider", "src": "slide.blend", "anim": {"action": "slide"}, "color": "#C03020"}],
                "camera": {"move": "static", "from": [0, -9, 0.4], "target": [0, 0, 0.4], "lens": 35},
                "passes": ["mask"], "depth_range": [0.5, 60]}
        sp = self.tmp / "slide.json"
        sp.write_text(json.dumps(shot), encoding="utf-8")
        final, prev = self.tmp / "final", self.tmp / "prev"
        for out, extra in ((final, ["--frames", "7"]), (prev, ["--preview", "--frames", "4"])):   # both t = 0.25 s
            r = self.cli("render", sp, "--out", out, "--no-mp4", *extra)
            self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-3000:])
        fi = json.loads((final / "render.json").read_text(encoding="utf-8"))["actions"]["slider"]
        pi = json.loads((prev / "render.json").read_text(encoding="utf-8"))["actions"]["slider"]
        self.assertEqual((fi["fps"], fi["fps_from"], fi["start"]), (24.0, "blend scene", 1.0))
        self.assertEqual((fi["scale"], pi["scale"]), (1.0, 0.5))
        try:
            from PIL import Image
        except ImportError:
            return

        def centre_x(png):
            im = Image.open(png).convert("L")
            w, h = im.size
            xs = [x for y in range(h) for x in range(w) if im.getpixel((x, y)) > 127]
            self.assertTrue(xs, f"{png}: the cube is not in the mask")
            return sum(xs) / len(xs) / w
        a = centre_x(final / "mask" / "slider" / "0007.png")
        b = centre_x(prev / "mask" / "slider" / "0004.png")
        print(f"\n  action timing: final x {a:.3f}, preview x {b:.3f} (of the frame width)")
        self.assertAlmostEqual(a, b, delta=0.025)      # the old frame mapping is ~0.09 apart (0.75 m)

    def test_turntable_realistic_blend_collection_with_head_bone(self):
        """Issue #56: the G2 turntable of a .blend#Collection (armature with a head bone), look realistic, tiny."""
        blend = self.tmp / "creature.blend"
        script = textwrap.dedent(f"""
            import bpy
            sc = bpy.context.scene
            for o in list(bpy.data.objects):
                bpy.data.objects.remove(o, do_unlink=True)
            coll = bpy.data.collections.new('Creature')
            sc.collection.children.link(coll)
            me = bpy.data.meshes.new('body')
            me.from_pydata([(x, y, z) for x in (-0.3, 0.3) for y in (-0.2, 0.2) for z in (0, 1.2)], [],
                           [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)])
            body = bpy.data.objects.new('body', me)
            coll.objects.link(body)
            arm = bpy.data.armatures.new('rig')
            rig = bpy.data.objects.new('rig', arm)
            coll.objects.link(rig)
            bpy.context.view_layer.objects.active = rig
            bpy.ops.object.mode_set(mode='EDIT')
            b = arm.edit_bones.new('spine')
            b.head, b.tail = (0, 0, 0.2), (0, 0, 1.0)
            h = arm.edit_bones.new('head')
            h.head, h.tail, h.parent = (0, -0.1, 1.0), (0, -0.1, 1.25), b
            bpy.ops.object.mode_set(mode='OBJECT')
            other = bpy.data.objects.new('stray', None)
            sc.collection.objects.link(other)
            bpy.ops.wm.save_as_mainfile(filepath={str(blend)!r})
            """)
        r = subprocess.run([BLENDER, "-b", "--factory-startup", "--python-exit-code", "1", "--python-expr", script],
                           capture_output=True, text=True, timeout=600, encoding="utf-8", errors="replace")
        self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
        out = self.tmp / "g2"
        r = self.cli("turntable", f"{blend}#Creature", "--out", out, "--look", "realistic", "--frames", "4",
                     "--samples", "4", "--size", "64x36", "--front", "180")
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-3000:])
        info = json.loads((out / "render.json").read_text(encoding="utf-8"))
        self.assertEqual((info["engine"], info["frame_count"], info["samples"]), ("CYCLES", 4, 4))
        tt = info["turntable"]
        self.assertEqual(tt["stills"]["head"]["head"], "bone head")
        self.assertTrue(tt["studio"])
        self.assertAlmostEqual(tt["height_m"], 1.2, places=2)                   # own size (no --fit)
        self.assertTrue((out / "beauty.mp4").is_file())
        for v in ("front", "34", "side", "head"):
            self.assertEqual(png_info(out / f"still_{v}.png")[:2], (64, 36), v)

    def test_turntable_and_lookbook(self):
        out = self.tmp / "tt"
        r = self.cli("turntable", "preset:rocks", "--out", out, "--seconds", "0.25", "--size", "64x36", "--preview")
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-3000:])
        self.assertEqual(len(list((out / "beauty").glob("*.png"))), 3)
        for v in ("front", "34", "side", "head"):                        # issue #56: the review stills
            self.assertEqual(png_info(out / f"still_{v}.png")[:2], (64, 36), v)
        tt = json.loads((out / "render.json").read_text(encoding="utf-8"))["turntable"]
        self.assertEqual((tt["backdrop"], tt["fill"]), ("cyc", 0.7))
        self.assertEqual(tt["stills"]["head"]["head"], "top of the bounding box")   # rocks have no head bone
        self.assertGreater(tt["camera_distance_m"], tt["turn_radius_m"])
        self.assertNotEqual((out / "still_front.png").read_bytes(), (out / "still_side.png").read_bytes())
        lb = self.tmp / "lb"
        r = self.cli("lookbook", "--out", lb, "--spec", self.spec, "--size", "64x36")
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-3000:])
        book = json.loads((lb / "lookbook.json").read_text(encoding="utf-8"))
        for look in ("grey-layout", "clay", "toon-ink", "ink-wash"):
            self.assertEqual(png_info(lb / f"{look}.png")[:2], (64, 36))
            self.assertIn(look, book["looks"])

    def test_mesh_prep_box_with_debris_and_a_hole(self):
        # issue #69: meshprep.py in a real Blender (voxel remesh, loose parts, QuadriFlow, GLB export) + turntable
        from test_blender_mesh import box, concept_png, tetra, write_glb
        V, F = box()
        tV, tF = tetra(at=(3, 0, 0), s=0.05)
        raw = write_glb(self.tmp / "box_raw_v01.glb", [(V, F[1:]), (tV, tF)])
        out = self.tmp / "prep"
        r = self.cli("mesh-prep", raw, "--out", out, "--concept", concept_png(self.tmp / "c.png"), "--quad-faces", "500",
                     "--frames", "4", "--preview", "--stills", "front")
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-3000:])
        rep = json.loads((out / "mesh_report.json").read_text(encoding="utf-8"))
        self.assertEqual(rep["raw"]["stats"]["boundary_edges"], 3)
        self.assertTrue(rep["prep"]["stats"]["watertight"], rep["prep"]["stats"])
        self.assertTrue(rep["prep"]["blender"]["blender"].startswith("5."))
        self.assertGreater(rep["silhouette"]["prep"]["iou"], 0.85)
        # issue #189: the hole is capped before the voxel remesh (an open box came back empty: only the debris was
        # left and kept as the model, IoU 0.38), so the box survives and the tetrahedron is what gets dropped
        prep = rep["prep"]["blender"]
        self.assertEqual(prep["holes"], {"boundary_edges_before": 3, "faces_added": 1, "boundary_edges_after": 0})
        self.assertEqual((prep["stages"]["islands"]["kept"], prep["stages"]["islands"]["removed"]), (1, 1))
        self.assertAlmostEqual(max(prep["stages"]["final"]["dims"]), 2.0, delta=0.05)
        for name in ("box_v01_prep.glb", "box_v01_prep.blend", "compare.png", "turntable/still_front.png"):
            self.assertTrue((out / name).is_file(), name)
        print(f"\n  real mesh-prep: {rep['prep']['blender']['retopo']} {rep['prep']['blender']['seconds']}")

    def test_mesh_prep_open_box_with_split_vertices(self):
        # issue #189: a flat-shaded GLB (vertices split per face: every edge is a boundary) with a missing face, at
        # voxel sizes on and off the box's grid: welded first, one cap, and the box comes back whole each time
        from test_blender_mesh import split_box, write_glb
        V, F = split_box()
        raw = write_glb(self.tmp / "sbox_raw_v01.glb", [(V, F[2:])])
        for i, voxel in enumerate(("auto", "0.0135", "0.021")):
            out = self.tmp / f"prep{i}"
            r = self.cli("mesh-prep", raw, "--out", out, "--voxel", voxel, "--quad-faces", "0", "--no-turntable")
            self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-3000:])
            prep = json.loads((out / "prep.json").read_text(encoding="utf-8"))
            self.assertEqual(prep["holes"]["boundary_edges_after"], 0, prep["holes"])
            self.assertLess(prep["holes"]["faces_added"], 4, prep["holes"])
            dims = sorted(prep["stages"]["final"]["dims"])
            for got, want in zip(dims, (0.5, 1.0, 2.0)):
                self.assertAlmostEqual(got, want, delta=0.03, msg=f"voxel {voxel}: {dims}")
            self.assertGreater(prep["stages"]["final"]["faces"], 5000, voxel)

    def test_mesh_prep_quadriflow_runs_after_the_voxel_remesh(self):
        # issue #200: Blender 5.3 QuadriFlow refused every voxel-remeshed mesh ("needs to be manifold"; really two
        # linked vertices within 1e-4 per axis); meshprep.py merges them in a size-normalised frame: QuadriFlow runs
        from test_blender_mesh import write_glb
        raw = write_glb(self.tmp / "ball_raw_v01.glb", [uv_sphere(r=1.3)])
        out = self.tmp / "prep"
        r = self.cli("mesh-prep", raw, "--out", out, "--quad-faces", "800", "--no-turntable")
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-3000:])
        prep = json.loads((out / "prep.json").read_text(encoding="utf-8"))
        self.assertEqual(prep["retopo"]["method"], "quadriflow", prep["notes"])
        self.assertEqual(prep["quadriflow_prep"]["close_pairs_left"], 0, prep["quadriflow_prep"])
        final = prep["stages"]["final"]
        self.assertGreater(final["quads"], 0.95 * final["faces"])
        self.assertTrue(300 < final["faces"] < 3000, final)
        self.assertAlmostEqual(max(final["dims"]), 2.6, delta=0.1)     # scaled back to the input size


MAKE_SCENE = textwrap.dedent('''
    import bpy, sys
    out = sys.argv[sys.argv.index("--") + 1]
    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o, do_unlink=True)
    sc = bpy.context.scene
    w = bpy.data.worlds.new("SfWorld")
    w.use_nodes = True
    sc.world = w
    sun = bpy.data.objects.new("SfSun", bpy.data.lights.new("SfSun", "SUN"))
    sc.collection.objects.link(sun)
    cam = bpy.data.objects.new("CamA", bpy.data.cameras.new("CamA"))
    cam.location = (0, -9, 2)
    sc.collection.objects.link(cam)
    sc.render.engine = "BLENDER_EEVEE"
    sc.eevee.taa_render_samples = 7
    sc.frame_start, sc.frame_end = 10, 40
    bpy.ops.wm.save_as_mainfile(filepath=out)
''')


@unittest.skipUnless(BLENDER, f"Blender not found ({_WHY})")
class TestSceneModeBlender(helpers.TmpDirCase, unittest.TestCase):
    """Issue #95: `blender -b --factory-startup FILE.blend -P scene.py -- ... --scene-mode` keeps the .blend's world and
    sun, adds the shot's assets and uses its camera. Background, --pose-only: nothing is rendered (no GPU work)."""

    def setUp(self):
        super().setUp()
        self.blend = self.tmp / "sf.blend"
        script = self.tmp / "make_scene.py"
        script.write_text(MAKE_SCENE, encoding="utf-8")
        r = subprocess.run([BLENDER, "-b", "--factory-startup", "--python-exit-code", "1", "-P", str(script), "--",
                            str(self.blend)], capture_output=True, text=True, timeout=120, encoding="utf-8",
                           errors="replace")
        self.assertEqual(r.returncode, 0, r.stdout[-2000:] + r.stderr[-2000:])
        self.spec = self.tmp / "s21.json"
        shot = dict(SHOT, assets=[{"id": "giot", "src": "preset:giot", "at": [0, 0, 0]}])
        self.spec.write_text(json.dumps(shot), encoding="utf-8")

    def pose(self, scene, name):
        out = self.tmp / name
        cmd = bl.command(BLENDER, str(self.spec), str(out), ["--pose-only", "--keep-engine", "--engine", "eevee"],
                         scene=scene)
        self.assertEqual(cmd[3], str(self.blend.resolve()))
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=120, encoding="utf-8", errors="replace")
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-3000:])
        self.assertIn("film-blender: scene built", r.stdout)
        self.assertFalse((out / "beauty").exists(), "pose-only renders nothing")
        return json.loads((out / "pose.json").read_text(encoding="utf-8"))

    def test_scene_mode_keeps_world_and_sun_and_uses_the_named_camera(self):
        p = self.pose(f"{self.blend}#CamA", "a")
        self.assertEqual(p["version"], 1)
        self.assertEqual(p["world"], "SfWorld")
        self.assertIn("SfSun", p["objects"])
        self.assertIn("giot", p["objects"])
        self.assertEqual(p["camera"], "CamA")
        self.assertEqual(p["scene"]["camera"], "CamA")
        self.assertTrue(p["scene"]["file"].endswith("sf.blend"))
        self.assertNotIn("film_camera", p["objects"])
        p = self.pose(str(self.blend), "b")                            # no #Camera: the shot3d camera
        self.assertEqual((p["camera"], p["world"]), ("film_camera", "SfWorld"))
        self.assertIn("CamA", p["objects"])


if __name__ == "__main__":
    unittest.main()
