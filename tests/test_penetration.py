"""Issue #216: penetration measured on a solid voxelisation of the (deformed) collider or with the winding number,
on a SELF-INTERSECTING fixture where even/odd ray counting and nearest-face normals are both wrong."""
import unittest

import numpy as np

import helpers

P = helpers.load("blender/phoi.py", "film_phoi_pen")


def box(lo, hi):
    lo, hi = np.asarray(lo, float), np.asarray(hi, float)
    V = np.array([[x, y, z] for x in (0, 1) for y in (0, 1) for z in (0, 1)], float) * (hi - lo) + lo
    Q = [[0, 1, 3, 2], [4, 6, 7, 5], [0, 4, 5, 1], [2, 3, 7, 6], [0, 2, 6, 4], [1, 5, 7, 3]]
    F = np.array([t for q in Q for t in ([q[0], q[1], q[2]], [q[0], q[2], q[3]])])
    return V, F


def two_boxes():
    """Two closed boxes that overlap in x 0.6..1.0: an image-to-3D style self-intersecting 'solid' (union 0..1.6)."""
    V1, F1 = box((0, 0, 0), (1.0, 1, 1))
    V2, F2 = box((0.6, 0, 0), (1.6, 1, 1))
    return np.vstack([V1, V2]), np.vstack([F1, F2 + len(V1)])


def ray_parity(p, V, F, d=(0.9713, 0.2127, 0.1061)):
    """Even/odd crossings of a ray from p (Moller-Trumbore): the method #216 replaces."""
    d = np.asarray(d, float)
    A, B, C = V[F[:, 0]], V[F[:, 1]], V[F[:, 2]]
    e1, e2 = B - A, C - A
    h = np.cross(d, e2)
    a = np.einsum("ij,ij->i", e1, h)
    ok = np.abs(a) > 1e-12
    f = 1.0 / np.where(ok, a, 1.0)
    s = p - A
    u = f * np.einsum("ij,ij->i", s, h)
    q = np.cross(s, e1)
    v = f * (q @ d)
    t = f * np.einsum("ij,ij->i", e2, q)
    return int((ok & (u >= 0) & (v >= 0) & (u + v <= 1) & (t > 1e-9)).sum()) % 2 == 1


def nearest_face_normal_depth(p, V, F):
    """Signed distance by the normal of the nearest triangle (centroid): the other method #216 found wrong."""
    A, B, C = V[F[:, 0]], V[F[:, 1]], V[F[:, 2]]
    cen = (A + B + C) / 3
    n = np.cross(B - A, C - A)
    n /= np.linalg.norm(n, axis=1, keepdims=True)
    i = int(np.argmin(np.linalg.norm(cen - p, axis=1)))
    return float(-(p - cen[i]) @ n[i])          # > 0 = "inside"


class TestPenetration(unittest.TestCase):
    def setUp(self):
        self.V, self.F = two_boxes()
        self.inside_overlap = np.array([0.8, 0.5, 0.5])     # inside BOTH boxes, 0.5 from the union's surface
        self.near_inner_wall = np.array([0.95, 0.5, 0.5])   # just left of box 1's buried right wall (x = 1.0)
        self.outside = np.array([1.9, 0.5, 0.5])
        self.single = np.array([0.3, 0.5, 0.5])             # inside box 1 only, 0.3 from x = 0

    def test_the_old_methods_fail_on_this_fixture(self):
        self.assertTrue(ray_parity(self.single, self.V, self.F))
        self.assertFalse(ray_parity(self.inside_overlap, self.V, self.F),
                         "even/odd counts the overlap of two shells as outside: the bug of #216")
        wrong = nearest_face_normal_depth(np.array([1.05, 0.5, 0.5]), self.V, self.F)
        self.assertLess(wrong, 0, "a point 0.45 deep in the union reads as outside by the buried wall's normal")

    def test_winding_number(self):
        pts = np.array([self.inside_overlap, self.near_inner_wall, self.outside, self.single, [1.05, 0.5, 0.5]])
        w = P.winding_number(pts, self.V, self.F)
        np.testing.assert_allclose(w, [2.0, 2.0, 0.0, 1.0, 1.0], atol=1e-6)
        rep = P.penetration_report(pts, self.V, self.F, method="winding")
        self.assertEqual((rep["points"], rep["inside"]), (5, 4))
        self.assertIsNone(rep["depth_max"])

    def test_solid_depth_is_the_distance_to_the_union_surface(self):
        field = P.solid_field(self.V, self.F, voxel=0.02)
        pts = np.array([self.inside_overlap, self.near_inner_wall, self.outside, self.single, [1.05, 0.5, 0.5]])
        d = P.solid_depth(field, pts)
        # union box 0..1.6 x 0..1 x 0..1: depth = distance to its nearest face (y/z walls at 0.5 limit it)
        np.testing.assert_allclose(d[[0, 1, 3, 4]], [0.5, 0.5, 0.3, 0.5], atol=0.045)
        self.assertLess(d[2], -0.25)
        self.assertEqual(P.solid_depth(field, np.array([[50.0, 0, 0]]))[0], -np.inf)

    def test_report_with_a_deformed_collider(self):
        hair = np.array([[x, 0.5, 0.5] for x in np.linspace(-0.4, 1.9, 24)])
        rep = P.penetration_report(hair, self.V, self.F, voxel=0.02, threshold=0.05)
        inside_true = (hair[:, 0] > 0) & (hair[:, 0] < 1.6)
        deep_true = (hair[:, 0] > 0.05) & (hair[:, 0] < 1.55)
        self.assertLessEqual(abs(rep["inside"] - int(inside_true.sum())), 1)
        self.assertLessEqual(abs(rep["deep"] - int(deep_true.sum())), 1)
        self.assertAlmostEqual(rep["depth_max"], 0.5, delta=0.045)
        self.assertEqual(rep["notes"], [])
        moved = self.V + (3.0, 0, 0)                          # the collider as posed NOW: the hair is clear of it
        rep2 = P.penetration_report(hair, moved, self.F, voxel=0.02, threshold=0.05)
        self.assertEqual((rep2["inside"], rep2["deep"], rep2["depth_max"]), (0, 0, 0.0))
        rep3 = P.penetration_report(hair, self.V, self.F, voxel=0.1, threshold=0.05)
        self.assertTrue(any("voxel" in n for n in rep3["notes"]))
        with self.assertRaises(ValueError):
            P.penetration_report(hair, self.V, self.F, method="rays")

    def test_methods_agree_on_random_points(self):
        rng = np.random.default_rng(5)
        pts = rng.uniform((-0.3, -0.3, -0.3), (1.9, 1.3, 1.3), (400, 3))
        w = np.abs(P.winding_number(pts, self.V, self.F)) >= 0.5
        d = P.solid_depth(P.solid_field(self.V, self.F, voxel=0.02), pts)
        clear = np.abs(d) > 0.04                              # away from the surface by more than the voxel error
        self.assertGreater(clear.sum(), 300)
        np.testing.assert_array_equal(w[clear], d[clear] > 0)


if __name__ == "__main__":
    unittest.main()
