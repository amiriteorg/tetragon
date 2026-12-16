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


def test_a_dry_run_fetches_the_address_and_writes_nothing(tmp_path):
    """bind_address(dry_run=True): the register's answer and the site's change previewed, the
    project's revision and site unchanged and no address.json kept."""
    service = service_for(tmp_path)
    service.workspace.save(Project(id="fresh", name="Fresh"))
    preview = service.bind_address("fresh", DAR, 0, dry_run=True)
    assert preview["dry_run"] and preview["valid"] and preview["revision"] == 0
    assert preview["fields_changed"] == ["site"] and preview["address_data"] == DETAIL
    project = service.workspace.load("fresh")
    assert project.revision == 0 and project.site.dar_id is None
    assert not (service.workspace.project_dir("fresh") / "site-data" / "address.json").exists()


def test_a_site_context_dry_run_lists_what_it_would_attach(tmp_path):
    """collect_site_context(dry_run=True): the catalogue, building record and map fetched and
    listed with their sizes and hashes; nothing attached, no revision."""
    service = service_for(tmp_path)
    service.data = SimpleNamespace(
        address_detail=lambda dar_id: DETAIL,
        skraafoto=lambda bbox: {"items": [{"id": "photo"}], "has_more": False},
        map_image=lambda bbox: b"\x89PNG fixture",
        building=lambda bbr_id: {"results": [{"id_lokalId": bbr_id}]},
    )  # fmt: skip
    service.workspace.save(Project(id="fresh", name="Fresh"))
    service.bind_address("fresh", DAR, 0)
    preview = service.collect_site_context("fresh", 1, 50, dry_run=True)
    assert preview["dry_run"] and preview["revision"] == 1
    names = [f["name"] for f in preview["would_attach"]]
    assert names == ["skraafoto.json", "bbr.json", "site-map.png"]
    assert all(
        f["sha256"] and f["bytes"] > 0 and not f["duplicate"] for f in preview["would_attach"]
    )
    project = service.workspace.load("fresh")
    assert project.revision == 1 and project.references == []
    assert not (service.workspace.project_dir("fresh") / "references").exists()
    saved = service.collect_site_context("fresh", 1, 50)
    again = service.collect_site_context("fresh", 2, 50, dry_run=True)
    assert saved.revision == 2 and all(f["duplicate"] for f in again["would_attach"])
