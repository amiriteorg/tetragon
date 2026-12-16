import json
import math

import httpx
import pytest
from pydantic import ValidationError
from tiff_builder import make_cog, pyramid, quadrants

from tetragon.config import Settings
from tetragon.models import Calibration
from tetragon.providers import DanishData, ProviderError
from tetragon.service import Tetragon
from tetragon.source_measurements import PhotoPlane, photo_transform
from tetragon.storage import ConflictError


@pytest.fixture
def source_project(tmp_path, project):
    service = Tetragon(Settings(workspace=tmp_path))
    ref = service.workspace.attach_bytes(project, b"test plan", "plan.png", "plan")
    ref.calibration = Calibration(
        start=[0, 0], end=[100, 0], distance_mm=10000, page=7, unit="pixel"
    )
    service.workspace.save(project)
    return service, ref.id


def test_plan_measurement_units_uncertainty_and_nonmutation(source_project):
    service, ref = source_project
    result = service.measure_reference(
        "test",
        ref,
        dict(
            start=[10, 10],
            end=[22, 10],
            page=7,
            unit="pixel",
            scale_uncertainty_mm=10,
            target=dict(id="window", parameter="width_mm"),
        ),
    )
    assert result["distance_mm"] == 1200
    lo, hi = result["assumed_interval_mm"]
    assert lo < 1200 < hi and result["comparison"]["within_assumed_interval"]
    assert service.workspace.load("test").revision == 0 and not result["geometry_changed"]
    for override in [dict(page=1), dict(unit="pdf_point")]:
        with pytest.raises(ValueError, match="page/unit"):
            service.measure_reference("test", ref, {**result["replay"], **override})
    (
        service.workspace.project_dir("test")
        / service.workspace.load("test").references[0].relative_path
    ).write_bytes(b"changed")
    with pytest.raises(ValueError, match="hash"):
        service.measure_reference("test", ref, result["replay"])


def test_projective_photo_recovers_independent_plane_fixture(source_project):
    service, ref = source_project

    # Independently project physical XY through an oblique pinhole mapping.
    def camera(x, y):
        return [
            (2 * x + 0.4 * y + 100) / (1 + 0.001 * x + 0.0005 * y),
            (0.2 * x + 1.8 * y + 80) / (1 + 0.001 * x + 0.0005 * y),
        ]

    plane = dict(
        corners=[camera(0, 0), camera(1000, 0), camera(1000, 2000), camera(0, 2000)],
        width_mm=1000,
        height_mm=2000,
        coplanar=True,
        evidence=dict(status="design", note="Synthetic calibrated rectangle"),
    )
    a, b = camera(200, 300), camera(800, 1300)
    result = service.measure_reference(
        "test", ref, dict(start=a, end=b, page=1, unit="pixel", photo_plane=plane)
    )
    assert result["distance_mm"] == pytest.approx(math.hypot(600, 1000), abs=1e-7)
    assert result["assumed_interval_mm"] is None and result["click_sensitivity_mm"] > 0
    assert result["evidence"]["status"] == "estimated"
    with pytest.raises(ValueError, match="inside"):
        photo_transform(PhotoPlane(**plane))(camera(2000, 300))
    with pytest.raises(ValidationError, match="convex"):
        PhotoPlane(**{**plane, "corners": [[0, 0], [100, 100], [0, 100], [100, 0]]})
    with pytest.raises(ValidationError):
        PhotoPlane(**{**plane, "width_mm": float("nan")})


def test_source_audit_bbr_and_catalogue_coverage(source_project):
    service, _ = source_project
    p = service.workspace.load("test")
    service.workspace.attach_bytes(
        p,
        json.dumps(
            dict(
                results=[dict(id_lokalId="record", byg041BebyggetAreal=421, byg054AntalEtager=3)],
                provenance=dict(provider="Datafordeler", registry="BBR"),
            )
        ).encode(),
        "bbr.json",
        "api",
    )
    service.workspace.attach_bytes(
        p,
        json.dumps(
            dict(
                items=[
                    dict(
                        id="image",
                        properties=dict(
                            direction="south",
                            datetime="2025-04-27T08:30:00Z",
                            gsd=0.1,
                            estimated_accuracy=0.5,
                        ),
                    )
                ],
                has_more=True,
            )
        ).encode(),
        "catalogue.json",
        "api",
    )
    service.workspace.save(p, 0)
    result = service.inspect_sources("test")
    assert not result["issues"] and all(r["integrity"] == "verified" for r in result["references"])
    assert {r["label"]: r["value"] for r in result["registry_facts"]} == dict(
        built_area=421, storey_count=3
    )
    assert (
        result["retained_view_counts"] == {"south": 1}
        and "east" in result["missing_retained_views"]
    )
    assert result["imagery_catalogues"][0]["has_more"]
    # No attempt to turn BBR area into a wall length or silently change the model.
    assert service.workspace.load("test").elements[0].height_mm == 3000


def test_reference_paths_must_stay_in_own_project(source_project, tmp_path):
    service, ref = source_project
    p = service.workspace.load("test")
    original = p.references[0]
    outsider = tmp_path / "other"
    outsider.mkdir()
    (outsider / "plan.png").write_bytes(b"test plan")
    original.relative_path = "../other/plan.png"
    service.workspace.save(p, 0)
    report = service.inspect_sources("test")
    assert report["references"][0]["integrity"] == "unverified"
    with pytest.raises(ValueError, match="escapes"):
        service.measure_reference(
            "test", ref, dict(start=[0, 0], end=[10, 0], page=7, unit="pixel")
        )


def test_skraafoto_preview_fixed_host_and_provenance(source_project, monkeypatch):
    service, _ = source_project
    monkeypatch.setenv("TETRAGON_DATAFORSYNINGEN_TOKEN", "fixture-token-not-real")
    url = "https://skraafoto-cdn.dataforsyningen.dk/skraafoto_server/100mm/2025/example.tif"
    p = service.workspace.load("test")
    catalog = service.workspace.attach_bytes(
        p,
        json.dumps(
            dict(
                items=[
                    dict(
                        id="photo",
                        properties=dict(direction="south"),
                        assets=dict(data=dict(href=url)),
                    )
                ]
            )
        ).encode(),
        "catalogue.json",
        "api",
    )
    service.workspace.save(p, 0)
    seen = []
    cog = make_cog(pyramid(quadrants(2048, 1536), 3))

    def handler(request):
        # The cogtiler thumbnail service is retired: read a low overview from the COG itself.
        seen.append(request)
        assert request.url == url and not request.url.query
        assert request.headers["token"] == "fixture-token-not-real"
        start, end = map(int, request.headers["Range"].removeprefix("bytes=").split("-"))
        body = cog[start : end + 1]
        return httpx.Response(
            206,
            content=body,
            headers={"Content-Range": f"bytes {start}-{start + len(body) - 1}/{len(cog)}"},
        )

    service.data = DanishData(service.settings, httpx.MockTransport(handler))
    # A dry run reads the preview and says what it would attach; nothing is saved.
    dry = service.import_skraafoto_preview("test", 1, catalog.id, "photo", dry_run=True)
    assert dry["dry_run"] and dry["project_revision"] == 1
    assert dry["would_attach"][0]["name"] == "skraafoto-preview.jpg"
    assert service.workspace.load("test").revision == 1
    result = service.import_skraafoto_preview("test", 1, catalog.id, "photo")
    assert result["image_reference_id"] == dry["would_attach"][0]["id"]
    assert result["project_revision"] == 2 and "fixture-token" not in json.dumps(result)
    updated = service.workspace.load("test")
    image = next(r for r in updated.references if r.id == result["image_reference_id"])
    assert image.kind == "image"
    stored = service.workspace.project_dir("test") / image.relative_path
    assert stored.read_bytes()[:3] == b"\xff\xd8\xff"
    with pytest.raises(ConflictError):
        service.import_skraafoto_preview("test", 1, catalog.id, "photo")
    requests = len(seen)
    assert requests >= 2
    for unsafe in [
        "https://evil.test/x.tif",
        url + "?token=secret",
        url.replace("/2025/", "/../"),
        url.replace("https://", "http://"),
    ]:
        with pytest.raises(ValueError, match="official CDN"):
            service.data.skraafoto_thumbnail(unsafe)
    assert len(seen) == requests
    service.data = DanishData(
        service.settings,
        httpx.MockTransport(lambda r: httpx.Response(200, content=b"<html>error</html>")),
    )
    with pytest.raises(ProviderError, match="Skråfoto"):
        service.import_skraafoto_preview("test", 2, catalog.id, "photo")
    assert service.workspace.load("test").revision == 2
