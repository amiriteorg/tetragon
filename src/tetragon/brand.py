"""Tetragon's mark for print and vector output: the stepped glass pyramid of the app icon
(assets/mark.png), drawn flat as four square tiers seen from above and in front, pale tops and
two shaded sides on a rounded graphite square. Coordinates are on a 1024 grid, y down."""

GRAPHITE = "#23272c"  # the square and the wordmark
CORNER = 230  # the square's corner radius on the 1024 grid
COLOURS = {"top": "#f1f5f7", "left": "#b9c4cb", "right": "#7f8c96"}
# Each tier's front-left side, front-right side and top, bottom tier first (painter's order).
FACES = (
    ("left", ((192, 580), (512, 765), (512, 702), (192, 518))),
    ("right", ((832, 580), (512, 765), (512, 702), (832, 518))),
    ("top", ((512, 333), (832, 518), (512, 702), (192, 518))),
    ("left", ((275, 518), (512, 654), (512, 591), (275, 455))),
    ("right", ((749, 518), (512, 654), (512, 591), (749, 455))),
    ("top", ((512, 318), (749, 455), (512, 591), (275, 455))),
    ("left", ((352, 455), (512, 547), (512, 484), (352, 392))),
    ("right", ((672, 455), (512, 547), (512, 484), (672, 392))),
    ("top", ((512, 300), (672, 392), (512, 484), (352, 392))),
    ("left", ((429, 392), (512, 440), (512, 355), (429, 307))),
    ("right", ((595, 392), (512, 440), (512, 355), (595, 307))),
    ("top", ((512, 259), (595, 307), (512, 355), (429, 307))),
)


def svg_paths():
    """The faces as SVG paths on the 1024 grid."""
    return "".join(
        f'<path fill="{COLOURS[face]}" d="M{" L".join(f"{x} {y}" for x, y in points)}Z"/>'
        for face, points in FACES
    )
