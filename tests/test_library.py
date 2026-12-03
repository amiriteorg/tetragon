import pytest

from tetragon.coordinates import model_to_map, trace_points
from tetragon.library import Family, FamilyLibrary
from tetragon.models import Calibration, Project, Site
from tetragon.storage import ConflictError, Workspace


def test_custom_family_instances_and_revision(tmp_path, project_data):
    library = FamilyLibrary(Workspace(tmp_path))
    definition = Family(
        id="heritage-window",
        name="Heritage window",
        kind="window",
        parameters={"width_mm": 1200, "height_mm": 1500, "frame_mm": 65, "rows": 3, "columns": 2},
    )
    library.save(definition)
    assert "heritage-window" in library.list()["custom"]
    instance = library.instantiate(
        "heritage-window", id="window", storey="ground", host="wall", offset_mm=1000
    )
    project_data["elements"][1] = instance
    assert Project.model_validate(project_data).elements[1].rows == 3
    with pytest.raises(ConflictError):
        library.save(definition)
    assert library.save(definition, 0).revision == 1


@pytest.mark.parametrize(
    "parameters", [{"python": "print('no')"}, {"width_mm": -1}, {"columns": 100}, {"host": "wall"}]
)
def test_invalid_family_defaults(parameters):
    with pytest.raises(ValueError):
        Family(id="family", name="Invalid", kind="window", parameters=parameters)


def test_trace_scale_rotation_and_page_y():
    c = Calibration(start=(0, 0), end=(100, 0), distance_mm=1000)
    assert trace_points(c, [(100, 100)], (0, 0)) == [[1000, -1000]]
    point = trace_points(c, [(100, 0)], (0, 0), 90)[0]
    assert point == pytest.approx([0, 1000])


def test_georeference_metres_not_millimetres():
    site = Site(
        origin_easting_m=729000,
        origin_northing_m=6171888,
        north_angle_deg=90,
        origin_elevation_m=5,
        vertical_datum="DVR90",
    )
    assert model_to_map(site, (1000, 0, 3000)) == pytest.approx([729000, 6171889, 8])


def test_masonry_cornice_corbel_projects_farther_toward_top():
    from tetragon.families import instantiate

    profile = instantiate(
        "masonry-cornice", id="cornice", storey="ground", path=[[0, 0, 0], [1000, 0, 0]]
    )["profile"]

    def reach(height):
        intersections = []
        for a, b in zip(profile, profile[1:] + profile[:1], strict=True):
            if min(a[1], b[1]) < height < max(a[1], b[1]):
                intersections.append(a[0] + (b[0] - a[0]) * (height - a[1]) / (b[1] - a[1]))
        return max(intersections)

    assert reach(130) > reach(20)
