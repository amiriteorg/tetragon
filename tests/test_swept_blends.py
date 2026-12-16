"""Revit's Swept Blend (models.Sweep.profile_end): a sweep blending from its profile to an end
profile along one straight segment."""

import pytest
from pydantic import ValidationError

from tetragon.models import Project

STOREY = {"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}
START = [[-200, 0], [200, 0], [200, 400], [-200, 400]]
END = [[-100, 0], [100, 0], [100, 200], [-100, 200]]
BLEND = {"id": "taper", "kind": "sweep", "storey": "g", "path": [[0, 0, 0], [2000, 0, 0]],
         "profile": START, "profile_end": END}  # fmt: skip


def project(*elements):
    return Project.model_validate({"id": "p", "name": "P", "storeys": [STOREY],
                                   "elements": list(elements)})  # fmt: skip


def test_a_swept_blend_takes_an_end_profile_of_as_many_corners():
    saved = project(BLEND).model_dump(mode="json")["elements"][0]
    assert saved["profile_end"] == END
    plain = project({**BLEND, "profile_end": None}).model_dump(mode="json")["elements"][0]
    assert "profile_end" not in plain  # older sweeps serialise as before
    for broken, message in (
        ({"profile_end": END[:3]}, "as many corners"),
        ({"path": [[0, 0, 0], [1000, 0, 0], [1000, 1000, 0]]}, "one straight segment"),
        ({"kind": "cornice"}, "not a cornice"),
        ({"profile_voids": [[[-50, 100], [50, 100], [50, 200]]]}, "no voids"),
    ):
        with pytest.raises(ValidationError, match=message):
            project({**BLEND, **broken})
