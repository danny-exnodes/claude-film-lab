"""#196, #191: tools/comfy/sheet_split.py on synthetic sheets (numpy/Pillow/scipy, no ComfyUI, no GPU): cells from the
gutters of a 2x2 and a 1x3 sheet, a dark sheet from --panels, the white / brightness / dark masks, one height and one
feet line, --scale common, --mirror, --rgba, the white cap, the seed flags (different scales, a copied side view, an
asymmetric back), a colour part, versions that only go up, and `check`: per view against its own clay, never across
views. The numbers of the real sheets are in out/_v2-lab/w4/sheet/NOTES.md (not in the repo)."""
import json, unittest

import numpy as np
from PIL import Image, ImageDraw

import helpers

ss = helpers.load("comfy/sheet_split.py", "film_sheet_split")
RED = (170, 40, 30)


def load_px(path):
    with Image.open(path) as im:
        return np.asarray(im).copy()


def creature(d, x, y, s=1.0, side=None, colour=RED, tail_up=False):
    """A crude standing creature with its feet at y: front/back (side None) or a side view facing 'l' or 'r'."""
    def r(x0, y0, x1, y1, c=colour):
        d.rectangle((x + x0 * s, y + y0 * s, x + x1 * s, y + y1 * s), fill=c)
    if side is None:
        r(-40, -200, 40, -40)                 # body
        r(-30, -260, 30, -200)                # head
        r(-40, -40, -20, 0)                   # legs
        r(20, -40, 40, 0)
        if tail_up:
            r(40, -120, 150, -100)            # a tail swept to one side: not symmetric
    else:
        k = -1 if side == "l" else 1
        r(-150, -140, 150, -60)               # long body
        x0, x1 = sorted((k * 110, k * 190))
        d.rectangle((x + x0 * s, y - 260 * s, x + x1 * s, y - 130 * s), fill=colour)       # head at one end
        r(-140, -60, -110, 0)
        r(110, -60, 140, 0)


def sheet_2x2(path, sides=("l", "r"), scales=(1, 1, 1, 1), back_tail=False, bg=(255, 255, 255), colour=RED):
    im = Image.new("RGB", (1200, 1000), bg)
    d = ImageDraw.Draw(im)
    creature(d, 300, 420, scales[0], colour=colour)
    creature(d, 900, 420, scales[1], side=sides[0], colour=colour)
    creature(d, 300, 920, scales[2], tail_up=back_tail, colour=colour)
    creature(d, 900, 920, scales[3], side=sides[1], colour=colour)
    im.save(path)
    return str(path)


class Case(helpers.TmpDirCase, unittest.TestCase):
    def split(self, sheet, name="cells", **kw):
        return ss.split(sheet, str(self.tmp / name), "thu", **kw)

    def cli(self, *argv):
        return helpers.run_main(ss.main, list(argv))


class TestSplit(Case):
    def test_grid_cells_heights_and_feet(self):
        rep = self.split(sheet_2x2(self.tmp / "s.png", scales=(1, 0.9, 1, 0.9)))
        self.assertEqual(rep["layout"], "2x2")
        self.assertEqual(rep["mask"], "colour")
        xs = {c[0] for c in rep["cells"]} | {c[2] for c in rep["cells"]}
        self.assertEqual(len(rep["cells"]), 4)
        self.assertTrue(any(500 < x < 700 for x in xs), rep["cells"])           # the column gutter, not a hard half cut
        self.assertEqual(sorted(rep["views"]), ["back", "front", "left", "right"])
        self.assertLessEqual(rep["height_spread"], 0.01)
        self.assertEqual(rep["feet_spread_px"], 0)
        for v, r in rep["views"].items():
            with Image.open(r["path"]) as im:
                self.assertEqual((im.size, im.mode), ((1536, 1536), "RGB"))
            self.assertGreaterEqual(min(r["margins"]), 0.059, v)
            self.assertEqual(r["border2_clear"], 1.0)
            self.assertEqual(r["white_on_subject_px"], 0)
        self.assertEqual(rep["flags"], [])
        self.assertTrue(rep["seed_ok"])
        self.assertLess(rep["top_third_x"]["left"], 0.5)
        self.assertGreater(rep["top_third_x"]["right"], 0.5)
        saved = json.loads((self.tmp / "cells" / "thu_split_v01.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["flip_iou"], rep["flip_iou"])
        self.assertGreater(rep["flip_iou"]["left_vs_flip_right"], 0.95)

    def test_flags_scales_copied_side_and_swept_back(self):
        rep = self.split(sheet_2x2(self.tmp / "a.png", scales=(1.5, 0.8, 1.5, 0.8)), "a")
        self.assertGreater(rep["raw_height_spread"], 0.10)
        self.assertTrue(any("different scales" in f for f in rep["flags"]), rep["flags"])
        self.assertLessEqual(rep["height_spread"], 0.01)                        # still equalised
        rep = self.split(sheet_2x2(self.tmp / "b.png", sides=("l", "l")), "b")
        self.assertTrue(any("copy of left" in f for f in rep["flags"]), rep["flags"])
        self.assertTrue(any("same side" in f for f in rep["flags"]), rep["flags"])
        rep = self.split(sheet_2x2(self.tmp / "c.png", back_tail=True), "c")
        self.assertTrue(any(f.startswith("back is not symmetric") for f in rep["flags"]), rep["flags"])
        self.assertFalse(rep["seed_ok"])

    def test_row_common_scale_and_mirror(self):
        im = Image.new("RGB", (1500, 500), (255, 255, 255))
        d = ImageDraw.Draw(im)
        creature(d, 200, 450)
        creature(d, 750, 450, side="l")
        creature(d, 1300, 450)
        p = str(self.tmp / "row.png")
        im.save(p)
        rep = self.split(p, layout="1x3", order=["front", "left", "back"], scale="common", mirror={"right": "left"})
        self.assertEqual(len({r["scale"] for r in rep["views"].values()}), 1)
        self.assertEqual(rep["views"]["right"]["mirrored_from"], "left")
        self.assertEqual(rep["flip_iou"]["left_vs_flip_right"], 1.0)
        self.assertEqual(rep["flags"], [])                                      # a mirrored pair is not judged
        a, b = (load_px(rep["views"][v]["path"]) for v in ("left", "right"))
        self.assertTrue((a[:, ::-1] == b).all())

    def test_grey_subject_uses_the_brightness_mask(self):
        rep = self.split(sheet_2x2(self.tmp / "clay.png", colour=(92, 92, 92)))
        self.assertEqual((rep["mask"], rep["bg_thr"]), ("bright", 228))
        self.assertGreater(rep["views"]["front"]["subject_px"], 50000)          # not eaten as "grey background"
        self.assertEqual(rep["flags"], [])

    def test_white_cap_and_rgba(self):
        p = self.tmp / "hot.png"
        im = Image.open(sheet_2x2(p)).copy()
        ImageDraw.Draw(im).rectangle((290, 250, 310, 300), fill=(250, 240, 236))    # a white-hot spot inside the body
        im.save(p)
        rep = self.split(str(p), "white")
        self.assertGreater(rep["views"]["front"]["capped_px"], 0)
        self.assertEqual(rep["views"]["front"]["white_on_subject_px"], 0)
        rep = self.split(str(p), "rgba", rgba=True)
        a = load_px(rep["views"]["front"]["path"])
        self.assertEqual(a.shape[2], 4)
        self.assertEqual(int(a[0, 0, 3]), 0)
        self.assertEqual(rep["views"]["front"]["capped_px"], 0)                 # colours untouched: the alpha is the mask
        self.assertGreater(rep["views"]["front"]["white_on_subject_px"], 0)
        self.assertEqual(rep["views"]["front"]["border2_clear"], 1.0)

    def test_dark_sheet_needs_panels(self):
        p = sheet_2x2(self.tmp / "dark.png", bg=(24, 24, 26))
        with self.assertRaises(ss.Refused) as e:
            self.split(p)
        self.assertIn("--panels", str(e.exception))
        rep = self.split(p, panels="0,0,600,500;600,0,1200,500;0,500,600,1000;600,500,1200,1000")
        self.assertEqual((rep["bg"], rep["mask"], rep["gutters"]), ("dark", "dark", "given"))
        self.assertEqual(rep["flags"], [])
        self.assertEqual(rep["views"]["left"]["border2_clear"], 1.0)

    def test_part_colour(self):
        p = self.tmp / "pearl.png"
        im = Image.open(sheet_2x2(p)).copy()
        ImageDraw.Draw(im).ellipse((285, 180, 315, 210), fill=(240, 200, 40))    # a pearl on the front view only
        im.save(p)
        rep = self.split(str(p), parts=[ss.parse_part("pearl=#F0C828:30")], part_views=["front", "left"])
        self.assertGreater(rep["parts"]["pearl"]["views"]["front"]["largest_blob_px"], 500)
        self.assertEqual(rep["parts"]["pearl"]["missing"], ["left"])
        self.assertIn("part pearl not found in left", rep["flags"])

    def test_refusals_and_versions(self):
        p = sheet_2x2(self.tmp / "s.png")
        self.split(p)
        with self.assertRaises(ss.Refused) as e:
            self.split(p)
        self.assertIn("versions only go up", str(e.exception))
        self.split(p, version=2)
        self.assertTrue((self.tmp / "cells" / "thu_front_v02.png").exists())
        for kw, word in (({"layout": "3x3"}, "cells"), ({"layout": "1x4"}, "gutter"), ({"order": ["front", "front", "back", "left"]}, "at most once"),
                         ({"layout": "abc"}, "ROWSxCOLS"), ({"mirror": {"right": "top"}}, "--mirror"),
                         ({"order": ["front", "left"]}, "cells"), ({"scale": "x"}, "--scale")):
            with self.assertRaises(ss.Refused, msg=kw) as e:
                self.split(p, "r", **kw)
            self.assertIn(word, str(e.exception))
        self.assertFalse((self.tmp / "r").exists())                             # nothing written by a refusal
        blank = self.tmp / "blank.png"
        Image.new("RGB", (400, 400), (255, 255, 255)).save(blank)
        with self.assertRaises(ss.Refused):
            self.split(str(blank), "blank")

    def test_cli(self):
        p = sheet_2x2(self.tmp / "s.png", sides=("l", "l"))
        out = str(self.tmp / "o")
        code, so, se = self.cli("split", p, "--out", out, "--slug", "thu")
        self.assertEqual(code, 0, se)
        self.assertIn("FLAG: right looks like a copy of left", so)
        self.assertIn("sheet_split.py check --dir", so)
        code, so, se = self.cli("split", p, "--out", out, "--slug", "thu", "--version", "2", "--strict")
        self.assertEqual(code, 1)
        code, so, se = self.cli("split", p, "--out", out, "--slug", "thu")
        self.assertEqual(code, 2)
        self.assertIn("refusing:", se)
        code, so, se = self.cli("split", str(self.tmp / "none.png"), "--out", out, "--slug", "thu", "--version", "3")
        self.assertEqual(code, 2)
        code, so, se = self.cli("split", p, "--out", out, "--slug", "Thu X", "--version", "3")
        self.assertEqual(code, 2)


class TestCheck(Case):
    """#191: a long body seen through a perspective rig is taller from the front than from the side."""

    def views(self, name="v", front_h=600, side_h=500, shift=0, hole=False, slug="thu"):
        d = self.tmp / name
        d.mkdir(exist_ok=True)
        boxes = {"front": (668, 468 + (600 - front_h), 868, 1068), "back": (668, 468 + (600 - front_h), 868, 1068),
                 "left": (268, 1068 - side_h, 1268, 1068), "right": (268, 1068 - side_h, 1268, 1068)}
        for v, (x0, y0, x1, y1) in boxes.items():
            im = Image.new("RGB", (1536, 1536), (255, 255, 255))
            dr = ImageDraw.Draw(im)
            dr.rectangle((x0 + shift, y0, x1 + shift, y1), fill=RED)
            if hole and v == "front":
                dr.rectangle((740, 800, 790, 850), fill=(255, 255, 255))
            im.save(d / f"{slug}_{v}_v01.png")
        return str(d), boxes

    def clay(self, boxes, name="clay", kind="mask", slug="thu"):
        d = self.tmp / name
        d.mkdir(exist_ok=True)
        for v, box in boxes.items():
            im = Image.new("RGB", (1536, 1536), (0, 0, 0) if kind == "mask" else (255, 255, 255))
            ImageDraw.Draw(im).rectangle(box, fill=(255, 255, 255) if kind == "mask" else (92, 92, 92))
            im.save(d / f"{slug}_{kind}_{v}_v01.png")
        return str(d)

    def test_per_view_against_its_clay_not_across_views(self):
        d, boxes = self.views()
        rep = ss.check_views(ss.find_views(d, "thu", 1, ss.VIEWS), ss.find_clay(self.clay(boxes), "thu", 1, ss.VIEWS))
        self.assertTrue(rep["ok"], rep["failed"])
        self.assertGreater(rep["across_views"]["height_spread"], 0.13)          # 600 vs 500 px: the old 2 % rule fails
        self.assertGreater(rep["across_views"]["clay_height_spread"], 0.13)     # ... on the clay itself too
        for r in rep["views"].values():
            self.assertGreaterEqual(r["iou_clay"], 0.99)
            self.assertLessEqual(r["height_vs_clay"], 0.01)
            self.assertTrue(all(r["pass"].values()))
        self.assertEqual(rep["clay"], ["back", "front", "left", "right"])

    def test_a_view_off_its_clay_fails(self):
        d, boxes = self.views(front_h=540)                                      # front and back 10 % shorter than clay
        ref = dict(boxes, front=(668, 468, 868, 1068), back=(668, 468, 868, 1068))
        rep = ss.check_views(ss.find_views(d, "thu", 1, ss.VIEWS), ss.find_clay(self.clay(ref), "thu", 1, ss.VIEWS))
        self.assertFalse(rep["ok"])
        self.assertIn("front: height_vs_clay", rep["failed"])
        self.assertNotIn("left: height_vs_clay", rep["failed"])
        d2, _ = self.views("w", shift=120)                                      # painted beside its clay
        rep = ss.check_views(ss.find_views(d2, "thu", 1, ss.VIEWS), ss.find_clay(self.clay(boxes, "c2"), "thu", 1,
                                                                                ss.VIEWS))
        self.assertIn("front: iou_clay", rep["failed"])

    def test_clay_render_is_read_like_a_mask(self):
        d, boxes = self.views()
        rep = ss.check_views(ss.find_views(d, "thu", 1, ss.VIEWS),
                             ss.find_clay(self.clay(boxes, kind="clay"), "thu", 1, ss.VIEWS))
        self.assertTrue(rep["ok"], rep["failed"])
        self.assertGreaterEqual(rep["views"]["left"]["iou_clay"], 0.99)

    def test_without_clay_only_the_image_checks(self):
        d, _ = self.views(hole=True)
        rep = ss.check_views(ss.find_views(d, "thu", 1, ss.VIEWS))
        self.assertEqual(rep["failed"], ["front: no_white_holes"])
        self.assertIn("no clay reference", rep["note"])
        self.assertNotIn("iou_clay", rep["views"]["left"])
        self.assertIn("height_spread", rep["across_views"])                     # measured, not failed

    def test_mirror_pair_only_against_its_clay_pair(self):
        d = self.tmp / "m"
        c = self.tmp / "mc"
        d.mkdir()
        c.mkdir()
        for v, x0 in (("left", 268), ("right", 268)):                           # clay: a mirrored pair; painted: copies
            for folder, kind, flip in ((d, None, False), (c, "mask", v == "right")):
                im = Image.new("RGB", (1536, 1536), (0, 0, 0) if kind else (255, 255, 255))
                dr = ImageDraw.Draw(im)
                fill = (255, 255, 255) if kind else RED
                dr.rectangle((268, 868, 1268, 1068), fill=fill)
                hx = 1068 if flip else 268
                dr.rectangle((hx, 568, hx + 200, 868), fill=fill)
                im.save(folder / (f"thu_mask_{v}_v01.png" if kind else f"thu_{v}_v01.png"))
        rep = ss.check_views(ss.find_views(str(d), "thu", 1, ss.VIEWS), ss.find_clay(str(c), "thu", 1, ss.VIEWS))
        self.assertFalse(rep["across_views"]["iou_left_rightmirror_vs_clay_ok"])
        self.assertTrue(any("mirrors worse than its clay pair" in f for f in rep["failed"]), rep["failed"])

    def test_cli(self):
        d, boxes = self.views()
        clay = self.clay(boxes)
        out = str(self.tmp / "rep" / "check_v01.json")
        code, so, se = self.cli("check", "--dir", d, "--slug", "thu", "--clay-dir", clay, "--out", out)
        self.assertEqual(code, 0, so + se)
        self.assertIn("check passed", so)
        with open(out, encoding="utf-8") as f:
            self.assertTrue(json.load(f)["ok"])
        code, so, se = self.cli("check", "--dir", d, "--slug", "thu", "--clay-dir", clay, "--out", out)
        self.assertEqual(code, 2)                                               # the report is never replaced
        d2, _ = self.views("h", hole=True)
        code, so, se = self.cli("check", "--dir", d2, "--slug", "thu")
        self.assertEqual(code, 1)
        self.assertIn("check FAILED", so)
        code, so, se = self.cli("check", "--dir", d, "--slug", "nobody")
        self.assertEqual(code, 2)
        code, so, se = self.cli("check", "--dir", d, "--slug", "thu", "--clay-dir", str(self.tmp))
        self.assertEqual(code, 2)

    def test_rgba_views(self):
        p = sheet_2x2(self.tmp / "s.png")
        ss.split(p, str(self.tmp / "r"), "thu", rgba=True)
        rep = ss.check_views(ss.find_views(str(self.tmp / "r"), "thu", 1, ss.VIEWS))
        self.assertTrue(rep["ok"], rep["failed"])
        self.assertTrue(rep["views"]["front"]["alpha"])
        self.assertIsNone(rep["views"]["front"]["white_holes_px"])


if __name__ == "__main__":
    unittest.main()
