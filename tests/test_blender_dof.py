"""camera.dof of shot3d.json (issue #79): validation, defaults, the focus distance per frame (spec.focus_at: depth
along the view axis, rack focus keys in diopter/distance space, holds, a moving subject, f-stop in stops, a target
behind the camera), glTF node names for `asset.bone`, the demo shot, the summary line. No Blender: scene.py and
motion_bpy.py only compile here; the real-Blender run is tests/test_blender_motion_real.py."""
import json, math, py_compile, struct, unittest

import helpers

BL = helpers.TOOLS / "blender"
spec = helpers.load("blender/spec.py", "film_blender_spec_dof")


def shot(dof=None, **over):
    d = {"version": 1, "size": [64, 36], "fps": 12, "seconds": 3, "seed": 1,
         "assets": [{"id": "hero", "src": "preset:giot", "at": [0, 0, 0]},
                    {"id": "hills", "src": "preset:mountains", "at": [0, 60, 0]},
                    {"id": "box", "src": "prim:cube", "at": [2, 3, 0.5]}],
         "camera": {"move": "static", "from": [0, -6, 1.5], "target": "hero"}}
    if dof is not None:
        d["camera"]["dof"] = dof
    d.update(over)
    return d


def errs(d, base=None):
    return spec.validate(d, base)


def glb(path, names, joints=()):
    """A minimal GLB whose JSON chunk names nodes (and a skin over `joints`)."""
    nodes = [{"name": n} for n in names]
    doc = {"asset": {"version": "2.0"}, "nodes": nodes, "scenes": [{"nodes": list(range(len(nodes)))}]}
    if joints:
        doc["skins"] = [{"joints": [names.index(j) for j in joints]}]
    js = json.dumps(doc).encode()
    js += b" " * (-len(js) % 4)
    body = struct.pack("<II", len(js), 0x4E4F534A) + js
    path.write_bytes(b"glTF" + struct.pack("<II", 2, 12 + len(body)) + body)


class TestValidation(unittest.TestCase):
    def test_minimal_and_full(self):
        self.assertEqual(errs(shot({"focus": "hero"})), [])
        self.assertEqual(errs(shot({"focus": 12.5, "fstop": 2, "blades": 7, "rotation": 15, "ratio": 1.5,
                                    "ease": "hold", "space": "distance", "enabled": False})), [])
        self.assertEqual(errs(shot({"fstop": 2, "keys": [{"t": 0, "focus": "hero.body"},
                                                          {"t": 2.5, "focus": [0, 60, 10], "fstop": 4,
                                                           "ease": "out"}]})), [])

    def test_errors_are_path_reason(self):
        cases = [
            ({"focus": "nobody"}, "camera.dof.focus: unknown asset 'nobody' (hero, hills, box)"),
            ({"focus": "hero.tail"}, "camera.dof.focus: preset:giot has no part 'tail' (body, hipL, hipR, "
                                     "shoulderL, shoulderR)"),
            ({"focus": "hills.peak"}, "camera.dof.focus: preset:mountains has no part 'peak' (none)"),
            ({"focus": "box.lid"}, "camera.dof.focus: primitive prim:cube has no parts (focus on 'box')"),
            ({"focus": 0.01}, "camera.dof.focus: distance must be between 0.05 and 100000 metres (got 0.01)"),
            ({"focus": True}, "camera.dof.focus: must be an asset id, <asset>.<bone|object>, metres"),
            ({}, "camera.dof.focus: missing (an asset id"),
            ({"focus": "hero", "fstop": 0}, "camera.dof.fstop: must be between 0.5 and 128 (got 0)"),
            ({"focus": "hero", "blades": 2}, "camera.dof.blades: must be 0 (round) or 3..16"),
            ({"focus": "hero", "blades": 17}, "camera.dof.blades: must be 0 (round) or 3..16"),
            ({"focus": "hero", "ease": "bounce"}, "camera.dof.ease: 'bounce' is not one of linear, in, out, "
                                                  "inout, sine, hold"),
            ({"focus": "hero", "space": "log"}, "camera.dof.space: 'log' is not one of diopter, distance"),
            ({"focus": "hero", "iris": 3}, "camera.dof.iris: unknown key"),
            ({"focus": "hero", "enabled": "yes"}, "camera.dof.enabled: must be true or false"),
            ({"keys": []}, "camera.dof.keys: must be a non-empty list"),
            ({"keys": [{"t": 0}]}, "camera.dof.keys[0].focus: missing"),
            ({"keys": [{"focus": "hero"}]}, "camera.dof.keys[0].t: missing (seconds)"),
            ({"keys": [{"t": 4, "focus": "hero"}]}, "camera.dof.keys[0].t: time 4 is outside the shot (0..3 s)"),
            ({"keys": [{"t": 1, "focus": "hero"}, {"t": 1, "focus": "hills"}]}, "camera.dof.keys[1].t: times must "
                                                                                "increase"),
            ({"keys": [{"t": 0, "focus": "hero", "ease": "snap"}]}, "camera.dof.keys[0].ease: 'snap' is not one of"),
            ({"keys": [{"t": 0, "focus": "hero", "fstop": 500}]}, "camera.dof.keys[0].fstop: must be between"),
            ({"keys": [{"t": 0, "focus": "hero", "zoom": 1}]}, "camera.dof.keys[0].zoom: unknown key"),
            ("f/2", "camera.dof: must be an object"),
        ]
        for dof, want in cases:
            e = errs(shot(dof))
            self.assertTrue(any(x.startswith(want) for x in e), (dof, e))

    def test_turntable_specs_refuse_dof(self):
        d = shot({"focus": "hero"}, turntable={"asset": "hero"})
        self.assertIn("camera.dof: turntable specs do not use depth of field (the camera is framed on the asset)",
                      errs(d))

    def test_glb_bones_are_checked_with_base_dir(self):
        with helpers_tmp() as tmp:
            glb(tmp / "ho-giao.glb", ["Armature", "neck", "head", "hand.L"], joints=("neck", "head", "hand.L"))
            d = shot({"focus": "giao.head"})
            d["assets"].append({"id": "giao", "src": "ho-giao.glb"})
            self.assertEqual(errs(d, str(tmp)), [])
            d["camera"]["dof"] = {"keys": [{"t": 0, "focus": "giao.hand.L"}, {"t": 1, "focus": "giao.jaw"}]}
            self.assertEqual(errs(d, str(tmp)), ["camera.dof.keys[1].focus: bone/node 'jaw' not found in ho-giao.glb "
                                                 "(Armature, neck, head, hand.L)"])
            self.assertEqual(errs(d), [], "no base_dir: the file is not opened")
            self.assertEqual(spec.gltf_names(tmp / "ho-giao.glb"), ["Armature", "neck", "head", "hand.L"])
            (tmp / "doc.gltf").write_text(json.dumps({"nodes": [{"name": "a"}, {"mesh": 0}]}), encoding="utf-8")
            self.assertEqual(spec.gltf_names(tmp / "doc.gltf"), ["a"])

    def test_blend_parts_wait_for_check_deep(self):
        with helpers_tmp() as tmp:
            (tmp / "huy.blend").write_bytes(b"BLENDER")
            d = shot({"focus": "huy.head"})
            d["assets"].append({"id": "huy", "src": "huy.blend#Huy"})
            self.assertEqual(errs(d, str(tmp)), [])
            self.assertIn("(.blend bone/object: checked by check --deep)", spec.summary(spec.normalize(d)))

    def test_parse_focus(self):
        self.assertEqual(spec.parse_focus("ho-giao.hand.L"), ("asset", "ho-giao", "hand.L"))
        self.assertEqual(spec.parse_focus("hero"), ("asset", "hero", None))
        self.assertEqual(spec.parse_focus(12), ("distance", 12.0))
        self.assertEqual(spec.parse_focus([1, 2, 3]), ("point", [1.0, 2.0, 3.0]))
        self.assertIsNone(spec.parse_focus(None))

    def test_demo_rack_focus_is_valid(self):
        p = BL / "demo" / "rack-focus.json"
        data, e = spec.load(str(p))
        self.assertEqual(e, [])
        self.assertEqual(len(data["camera"]["dof"]["keys"]), 2)


class helpers_tmp:
    def __enter__(self):
        import tempfile
        from pathlib import Path
        self.d = tempfile.mkdtemp(prefix="film-dof-")
        return Path(self.d)

    def __exit__(self, *a):
        import shutil
        shutil.rmtree(self.d, ignore_errors=True)


class TestFocusMath(unittest.TestCase):
    def norm(self, dof, **over):
        return spec.normalize(shot(dof, **over))

    def test_defaults(self):
        n = self.norm({"focus": "hero"})
        dof = n["camera"]["dof"]
        self.assertEqual((dof["enabled"], dof["fstop"], dof["blades"], dof["space"], dof["ease"]),
                         (True, 2.8, 0, "diopter", "inout"))
        n = self.norm({"focus": "hero"}, camera={"move": "static", "from": [0, -6, 1.5], "target": "hero",
                                                  "ease": "sine", "dof": {"focus": "hero"}})
        self.assertEqual(n["camera"]["dof"]["ease"], "sine", "dof.ease defaults to camera.ease")
        self.assertIsNone(spec.focus_at(self.norm(None), 0.0))

    def test_static_focus_is_the_depth_along_the_view_axis(self):
        cam = {"move": "static", "from": [0, -10, 0], "target": [0, 0, 0], "dof": {"focus": [3, 0, 0]}}
        n = spec.normalize(shot(camera=cam))
        f = spec.focus_at(n, 0.0)
        self.assertAlmostEqual(f["distance"], 10.0, 6, "a point 3 m to the side is still 10 m deep")
        cam = {"move": "static", "from": [0, 0, 0], "target": [1, 1, 0], "dof": {"focus": [4, 0, 0]}}
        n = spec.normalize(shot(camera=cam))
        self.assertAlmostEqual(spec.focus_at(n, 1.0)["distance"], 4 / math.sqrt(2), 6)
        n = self.norm({"focus": 7.5, "fstop": 1.4})
        self.assertEqual(spec.focus_at(n, 2.0), {"distance": 7.5, "fstop": 1.4, "target": "7.5 m", "behind": False})

    def test_asset_focus_aims_at_half_its_height(self):
        n = self.norm({"focus": "hero"})
        f = spec.focus_at(n, 0.0)
        cam = spec.camera_at(n, 0.0)
        want = spec.focus_depth(cam, [0, 0, 0.5])
        self.assertAlmostEqual(f["distance"], want, 6)
        self.assertEqual(f["target"], "hero")

    def rack(self, space, ease="linear"):
        cam = {"move": "static", "from": [0, 0, 0], "target": [0, 10, 0], "ease": "linear",
               "dof": {"fstop": 2, "space": space, "keys": [{"t": 1, "focus": [0, 2, 0], "ease": ease},
                                                            {"t": 2, "focus": [0, 10, 0], "fstop": 8}]}}
        return spec.normalize(shot(camera=cam))

    def test_rack_in_diopter_and_distance_space(self):
        d = self.rack("diopter")
        self.assertAlmostEqual(spec.focus_at(d, 1.5)["distance"], 1 / (0.5 / 2 + 0.5 / 10), 6)
        e = self.rack("distance")
        self.assertAlmostEqual(spec.focus_at(e, 1.5)["distance"], 6.0, 6)
        for n in (d, e):
            self.assertAlmostEqual(spec.focus_at(n, 0.0)["distance"], 2.0, 6, "held before the first key")
            self.assertAlmostEqual(spec.focus_at(n, 2.9)["distance"], 10.0, 6, "held after the last key")
        f = spec.focus_at(d, 1.5)
        self.assertAlmostEqual(f["fstop"], 4.0, 6, "f/2 -> f/8 is f/4 half way (in stops)")
        self.assertEqual(spec.focus_at(d, 1.2)["target"], "[0, 2, 0]")
        self.assertEqual(spec.focus_at(d, 1.8)["target"], "[0, 10, 0]")

    def test_rack_eases_and_hold(self):
        lin = self.rack("distance", "linear")
        out = self.rack("distance", "out")
        hold = self.rack("distance", "hold")
        self.assertAlmostEqual(spec.focus_at(lin, 1.25)["distance"], 4.0, 6)
        self.assertGreater(spec.focus_at(out, 1.25)["distance"], 4.0, "ease out moves fast first")
        self.assertAlmostEqual(spec.focus_at(hold, 1.9)["distance"], 2.0, 6, "hold keeps the key to the next")
        self.assertAlmostEqual(spec.focus_at(hold, 2.0)["distance"], 10.0, 6)

    def test_moving_subject_stays_in_focus(self):
        d = shot({"focus": "walker"})
        d["assets"].append({"id": "walker", "src": "prim:sphere", "at": [0, 0, 1.5],
                            "anim": {"path": [[0, [0, 0, 0]], [3, [0, 9, 0]]]}})
        d["camera"]["target"] = [0, 10, 1.5]
        n = spec.normalize(d)
        self.assertAlmostEqual(spec.focus_at(n, 0.0)["distance"], 6.0, 6)
        self.assertAlmostEqual(spec.focus_at(n, 3.0)["distance"], 15.0, 6)

    def test_behind_the_camera_is_clamped(self):
        cam = {"move": "static", "from": [0, 0, 0], "target": [0, 10, 0], "dof": {"focus": [0, -3, 0]}}
        f = spec.focus_at(spec.normalize(shot(camera=cam)), 0.0)
        self.assertEqual((f["distance"], f["behind"]), (spec.MIN_FOCUS, True))

    def test_resolver_is_used_for_assets(self):
        n = self.norm({"focus": "hero.body"})
        calls = []

        def resolve(focus, t):
            calls.append((focus, t))
            return [0, 4, 1.5]
        f = spec.focus_at(n, 1.0, resolve=resolve)
        self.assertEqual(calls, [("hero.body", 1.0)])
        cam = spec.camera_at(n, 1.0)
        self.assertAlmostEqual(f["distance"], spec.focus_depth(cam, [0, 4, 1.5]), 6)

    def test_summary(self):
        self.assertIn(" · dof f/2 rack 2 keys", spec.summary(self.rack("diopter")))
        self.assertIn(" · dof f/2.8 @ hero", spec.summary(self.norm({"focus": "hero"})))
        self.assertIn(" · dof off", spec.summary(self.norm({"focus": "hero", "enabled": False})))
        self.assertNotIn("dof", spec.summary(self.norm(None)))


class TestBlenderSideCompiles(unittest.TestCase):
    def test_compile(self):
        for name in ("scene.py", "motion_bpy.py", "motion_probe.py", "motioncli.py"):
            py_compile.compile(str(BL / name), doraise=True)

    def test_scene_py_flags(self):
        src = (BL / "scene.py").read_text(encoding="utf-8")
        for flag in ("--no-dof", "--allow-rotation-jumps", "--pose-only"):
            self.assertIn(f'"{flag}"', src)
        self.assertIn('p.add_argument("--pose-only", action="store_true", help="build and pose the shot, write '
                      'pose.json, render nothing")', src, "the argparse line shared with scene3d (DECISIONS 2.2)")


if __name__ == "__main__":
    unittest.main()
