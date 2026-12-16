"""elevation_ink.depth_buffer against the triangle-by-triangle loop it replaced. Needs numpy, so
test_freecad.py runs it in FreeCAD's Python: `python depth_buffer_check.py [--time]`."""

import sys
import time

import numpy as np

from tetragon.elevation_ink import depth_buffer, seen_triangles


def loop_depth(triangles, low, cell, width, height):
    """The depth buffer as elevation_ink built it before depth_buffer, triangle by triangle."""
    depth = np.full((height, width), -np.inf)
    for triangle in triangles:
        xy = (triangle[:, :2] - low) / cell
        lo = np.maximum(np.floor(xy.min(axis=0) - 0.5).astype(int), 0)
        hi = np.minimum(np.ceil(xy.max(axis=0) - 0.5).astype(int), [width - 1, height - 1])
        if np.any(hi < lo):
            continue
        (ax, ay), (bx, by), (cx, cy) = xy
        det = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
        if abs(det) < 1e-9:
            continue
        y, x = np.mgrid[lo[1] : hi[1] + 1, lo[0] : hi[0] + 1] + 0.5
        wa = ((by - cy) * (x - cx) + (cx - bx) * (y - cy)) / det
        wb = ((cy - ay) * (x - cx) + (ax - cx) * (y - cy)) / det
        wc = 1 - wa - wb
        inside = (wa >= -1e-6) & (wb >= -1e-6) & (wc >= -1e-6)
        z = wa * triangle[0, 2] + wb * triangle[1, 2] + wc * triangle[2, 2]
        region = depth[lo[1] : hi[1] + 1, lo[0] : hi[0] + 1]
        np.copyto(region, np.maximum(region, np.where(inside, z, -np.inf)))
    return depth


def triangles(n, seed, extent, sizes, weights=None):
    """n random triangles round centres in [-50, extent], each about one of `sizes` across."""
    rng = np.random.default_rng(seed)
    centres = rng.uniform(-50, extent, (n, 1, 2))
    size = rng.choice(sizes, (n, 1, 1), p=weights)
    xy = centres + rng.uniform(-1, 1, (n, 3, 2)) * size
    out = np.concatenate([xy, rng.uniform(-500, 500, (n, 3, 1))], axis=2)
    out[::97, 2] = out[::97, 1]  # degenerate: two corners on one point
    return out


def check():
    """Tiny, large, off-grid, degenerate and overlapping triangles: the same buffer, exactly."""
    t = triangles(3000, 7, 1050, [0.5, 3.0, 12.0, 80.0, 400.0])
    low, cell, width, height = np.array([0.0, 0.0]), 12.5, 81, 77
    expected = loop_depth(t, low, cell, width, height)
    assert np.isfinite(expected).sum() > 1000
    assert np.array_equal(depth_buffer(t, low, cell, width, height), expected)
    assert np.array_equal(depth_buffer(t, low, cell, width, height, cells=50), expected)
    assert np.array_equal(depth_buffer(t, low, cell, width, height, tiles=(4,)), expected)
    assert np.isinf(depth_buffer(t[:0], low, cell, width, height)).all()
    print("depth buffer: same as the loop")
    seen_check()


def seen_check():
    """seen_triangles: a square in front, one wholly behind it, one half out from behind it,
    and a sliver too thin to cover a cell centre."""

    def square(x0, x1, y0, y1, z):
        return [[(x0, y0, z), (x1, y0, z), (x1, y1, z)], [(x0, y0, z), (x1, y1, z), (x0, y1, z)]]

    t = np.array(square(0, 100, 0, 100, 10) + square(20, 80, 20, 80, 0)
                 + square(50, 150, 0, 100, -5) + [[(120, 110, 0), (180, 110, 0), (150, 110.2, 0)]])  # fmt: skip
    low, cell, width, height = np.array([0.0, 0.0]), 10.0, 20, 12
    depth = depth_buffer(t, low, cell, width, height)
    covers, seen = seen_triangles(t, depth, low, cell, 1.0)
    assert covers[:6].all() and not covers[6], covers
    assert seen[:2].all() and not seen[2:4].any() and seen[4:6].any(), seen
    print("seen triangles: front seen, behind not, the sliver unjudged")


def timing():
    """A facade's worth: 60 000 triangles, most of them window bars a few cells across."""
    t = triangles(60000, 1, 40000, [20, 60, 200, 2000], [0.5, 0.3, 0.15, 0.05])
    low, cell = np.array([0.0, 0.0]), 50 / 4
    size = int(40000 / cell) + 1
    for name, f in (("loop", loop_depth), ("depth_buffer", depth_buffer)):
        start = time.perf_counter()
        f(t, low, cell, size, size)
        print(name, round(time.perf_counter() - start, 2), "s")


if __name__ == "__main__":
    check()
    if "--time" in sys.argv:
        timing()
