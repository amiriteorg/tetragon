"""Kitchen and bathroom fixtures' types (tetragon.models.Fixture), as Revit's casework and
plumbing fixture families: standard library only, so the FreeCAD workbench's Type Selector
(tetragon.placing) lists them as the model validates them."""

# A fixture's standard Danish size by its type: (width, depth, height, base) in mm, and the
# least width, depth and height it builds at (freecad_native.fixture_shape); and its material.
FIXTURE_SIZES = {
    "counter": ((600, 600, 900, 0), (100, 300, 300)),
    "tall_unit": ((600, 600, 2100, 0), (100, 300, 300)),
    "sink": ((600, 600, 900, 0), (400, 450, 400)),
    "hob": ((590, 520, 6, 900), (300, 300, 4)),
    "wc": ((360, 540, 1000, 0), (300, 450, 450)),
    "basin": ((500, 400, 150, 700), (300, 250, 60)),
    "bath": ((1700, 700, 560, 0), (1000, 500, 300)),
    "shower": ((900, 900, 2000, 0), (600, 600, 200)),
}
FIXTURE_MATERIALS = {
    "counter": "Kitchen units", "tall_unit": "Kitchen units", "sink": "Kitchen units",
    "hob": "Ceramic hob", "wc": "Vitreous china", "basin": "Vitreous china", "bath": "Acrylic",
    "shower": "Acrylic shower tray",
}  # fmt: skip
FIXTURE_FIELDS = ("width_mm", "depth_mm", "height_mm", "base_mm")

# A fixture type's name, as its family's in Revit's library.
FIXTURE_NAMES = {
    "counter": "Counter", "tall_unit": "Tall Unit", "sink": "Sink Unit", "hob": "Hob",
    "wc": "WC Wall-Hung", "basin": "Basin Wall-Hung", "bath": "Bath", "shower": "Shower",
}  # fmt: skip
