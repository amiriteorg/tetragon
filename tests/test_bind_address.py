from types import SimpleNamespace

from tetragon.config import Settings
from tetragon.models import Project
from tetragon.service import Tetragon

DAR = "00000000-0000-4000-8000-0000000000da"
DETAIL = {
    "address": {},
    "point": {},
    "provenance": {},
    "site": {
        "address": "A.B.Testers Vej 4, 1961 Frederiksberg C",
        "crs": "EPSG:25832",
        "origin_easting_m": 681989.7,
        "origin_northing_m": 6153303.3,
        "dar_id": DAR,
        "bbr_id": "00000000-0000-4000-8000-0000000000bb",
        "parcel_id": "parcel",
    },
}


def service_for(tmp_path):
    service = Tetragon(Settings(workspace=tmp_path / "ws", credentials_dir=tmp_path / "creds"))
    service.data = SimpleNamespace(address_detail=lambda dar_id: DETAIL)
    return service


def test_binding_keeps_an_existing_georeference_under_modelled_geometry(tmp_path):
    service = service_for(tmp_path)
    project = Project.model_validate(
        {
            "id": "modelled",
            "name": "Modelled",
            "site": {
                "origin_easting_m": 681993.53,
                "origin_northing_m": 6153293.02,
                "north_angle_deg": 71.48,
                "vertical_datum": "DVR90",
                "origin_elevation_m": 6.64,
            },
            "storeys": [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}],
            "elements": [
                {
                    "kind": "wall",
                    "id": "w",
                    "storey": "g",
                    "start": [0, 0],
                    "end": [4000, 0],
                    "height_mm": 3000,
                }
            ],
        }
    )
    service.workspace.save(project)
    site = Project.model_validate(service.bind_address("modelled", DAR, 0)["project"]).site
    # Address identity is recorded; the model's georeference is not moved.
    assert (site.dar_id, site.bbr_id, site.address) == (
        DAR,
        DETAIL["site"]["bbr_id"],
        DETAIL["site"]["address"],
    )
    assert (site.origin_easting_m, site.origin_northing_m, site.north_angle_deg) == (
        681993.53,
        6153293.02,
        71.48,
    )
    assert (site.vertical_datum, site.origin_elevation_m) == ("DVR90", 6.64)


def test_binding_georeferences_a_project_without_an_origin(tmp_path):
    service = service_for(tmp_path)
    service.workspace.save(Project(id="fresh", name="Fresh"))
    site = Project.model_validate(service.bind_address("fresh", DAR, 0)["project"]).site
    assert (site.origin_easting_m, site.origin_northing_m) == (681989.7, 6153303.3)
