"""Which of an element's fields are its type and which its own: standard library only.

The saved family library (tetragon.library) and the FreeCAD workbench's Select All Instances
share these rules; FreeCAD's Python has no Pydantic.
"""

# Where an instance sits and what it is joined to: never part of its family's type.
INSTANCE_FIELDS = {
    "wall": {"start", "end", "base_mm", "trim_by", "cap_by", "base_by", "grid_angle_deg", "party_wall",
             "adjacent_property", "start_join", "end_join", "arc_mm", "top_storey",
             "top_offset_mm", "cuts", "reveals"},
    "window": {"host", "offset_mm", "sill_mm"},
    "door": {"host", "offset_mm", "sill_mm"},
    "balcony": {"origin", "rotation_deg", "base_mm", "railing_openings", "trim_by"},
    "roof": {"origin", "rotation_deg", "eaves_mm", "length_mm", "width_mm", "trim_by",
             "outline", "gable_edges", "rafter_cut", "fascia_depth_mm", "openings"},
    "slab": {"outline", "base_mm", "openings", "trim_by"},
    "sweep": {"path", "trim_by", "gutter_outlets", "gutter_eaves"},
    "stair": {"runs", "landings", "riser_mm", "trim_by", "stacked_from"},
    "dormer": {"host", "edge", "offset_mm", "setback_mm"},
    "column": {"position", "rotation_deg", "base_mm", "height_mm", "trim_by"},
    "railing": {"path", "stacked_from"},
    "ceiling": {"outline", "openings", "height_mm", "trim_by"},
    "fixture": {"position", "rotation_deg", "base_mm"},
    "model_text": {"position", "rotation_deg", "base_mm", "text"},
    "form": {
        "outline",
        "base_mm",
        "height_mm",
        "trim_by",
        "top_outline",
        "axis",
        "profile",
        "placement",
    },
    "toposurface": {"points"},
    "paint": {"host", "face", "region_mm", "outline_mm"},
    "curtain_system": {"host", "faces"},
}  # fmt: skip
INSTANCE_FIELDS["cornice"] = INSTANCE_FIELDS["gutter"] = INSTANCE_FIELDS["sweep"]
# Revit's Phase Created, Phase Demolished, Design Option, Pin and Model Group membership: an
# instance's own, never its type's.
PHASE_FIELDS = {"phase_created", "phase_demolished"}
for _fields in INSTANCE_FIELDS.values():
    _fields |= PHASE_FIELDS | {"design_option", "pinned", "group"}
IDENTITY = {"id", "name", "kind", "storey", "family", "family_revision", "evidence", "by_face",
            "parameter_evidence"}  # fmt: skip


def norm(value):
    """Comparable JSON: numbers to 0.001 (mm), so 1200 and 1200.0004 are the same value."""
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, int | float):
        return round(float(value), 3) + 0.0
    if isinstance(value, dict):
        return {k: norm(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [norm(v) for v in value]
    return value


def same_type(a: dict, b: dict) -> bool:
    """Whether two complete element records (validated dumps) have the same type: the same
    kind and the same values in every field but identity, provenance, placement and joins."""
    if a["kind"] != b["kind"]:
        return False
    skip = IDENTITY | INSTANCE_FIELDS[a["kind"]]
    keys = (set(a) | set(b)) - skip
    return all(norm(a.get(k)) == norm(b.get(k)) for k in keys)
