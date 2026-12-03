"""The same transactional operations back the CLI and MCP tools."""

import hashlib
import json
import math
import os
import re
import tempfile
from pathlib import Path
from uuid import UUID

from tetragon.config import Settings
from tetragon.engine import build
from tetragon.models import (
    Calibration,
    Drawing,
    DrawingAnnotation,
    Evidence,
    Opening,
    Project,
    Site,
    Slab,
    Storey,
    Wall,
    validate_polygon,
)
from tetragon.providers import DanishData, ProviderError
from tetragon.storage import ConflictError, Workspace, atomic_json, contained

ATTRIBUTION = "Indeholder data fra Styrelsen for Dataforsyning og Infrastruktur / Datafordeler"
DIRECTIONS = ("north", "east", "south", "west", "nadir")
SLAB_MM = 200
# BBR code lists (byg021, byg032, byg033). Unlisted codes are reported as "BBR code N".
BBR_USE = {
    "110": "Stuehus til landbrugsejendom",
    "120": "Fritliggende enfamiliehus",
    "121": "Sammenbygget enfamiliehus",
    "122": "Fritliggende enfamiliehus i tæt-lav bebyggelse",
    "130": "Række-, kæde- eller dobbelthus",
    "131": "Række-, kæde- og klyngehus",
    "132": "Dobbelthus",
    "140": "Etagebolig-bygning, flerfamiliehus eller to-familiehus",
    "150": "Kollegium",
    "160": "Boligbygning til døgninstitution",
    "185": "Anneks i tilknytning til helårsbolig",
    "190": "Anden bygning til helårsbeboelse",
    "321": "Bygning til kontor",
    "322": "Bygning til detailhandel",
    "323": "Bygning til lager",
    "510": "Sommerhus",
    "540": "Kolonihavehus",
    "585": "Anneks i tilknytning til fritids- og sommerhus",
    "910": "Garage",
    "920": "Carport",
    "930": "Udhus",
    "940": "Drivhus",
    "950": "Fritliggende overdækning",
    "960": "Fritliggende udestue",
    "970": "Tiloversbleven landbrugsbygning",
    "990": "Faldefærdig bygning",
    "999": "Ukendt bygning",
}
BBR_WALL = {
    "1": "Mursten (tegl, kalksten, cementsten)",
    "2": "Letbetonsten",
    "3": "Fibercement, herunder asbest",
    "4": "Bindingsværk",
    "5": "Træbeklædning",
    "6": "Betonelementer",
    "8": "Metalplader",
    "10": "Fibercement, uden asbest",
    "11": "PVC",
    "12": "Glas",
    "80": "Ingen",
    "90": "Andet materiale",
}
BBR_ROOF = {
    "1": "Built-up",
    "2": "Tagpap (med taghældning)",
    "3": "Fibercement, herunder asbest",
    "4": "Betontagsten",
    "5": "Tegl",
    "6": "Metal",
    "7": "Stråtag",
    "10": "Fibercement, uden asbest",
    "11": "PVC",
    "12": "Glas",
    "20": "Grønne tage",
    "80": "Ingen",
    "90": "Andet materiale",
}
OUTLINE_NOTE = (
    "Estimated from the GeoDanmark roof outline, which is measured at the roof edge and "
    "includes eaves: exterior wall faces may lie inside it. Storey height and wall thickness "
    "are assumptions. Not surveyed."
)


def _label(table, code):
    if code is None:
        return None
    return f"{table[str(code)]} ({code})" if str(code) in table else f"BBR code {code}"


def _bbr_summary(row):
    return {
        "year_built": row.get("byg026Opfoerelsesaar"),
        "storeys": row.get("byg054AntalEtager"),
        "use": _label(BBR_USE, row.get("byg021BygningensAnvendelse")),
        "built_area_m2": row.get("byg041BebyggetAreal"),
        "total_area_m2": row.get("byg038SamletBygningsareal"),
        "wall_material": _label(BBR_WALL, row.get("byg032YdervaeggensMateriale")),
        "roof_material": _label(BBR_ROOF, row.get("byg033Tagdaekningsmateriale")),
    }


def _roof_height(outline):
    z = outline.get("roof_z") if outline else None
    return sum(z) / len(z) if z else 10.0


def _inside(x, y, ring):
    inside = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1], strict=True):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def _area(points):
    return (
        sum(
            points[i - 1][0] * points[i][1] - points[i][0] * points[i - 1][1]
            for i in range(len(points))
        )
        / 2
    )


def _clean_ring(points, tolerance_mm=5.0):
    """Counter-clockwise ring without repeated or nearly collinear vertices."""
    ring = []
    for point in points:
        if not ring or math.dist(point, ring[-1]) >= 1:
            ring.append(point)
    if len(ring) > 1 and math.dist(ring[0], ring[-1]) < 1:
        ring.pop()
    removed = True
    while removed and len(ring) > 3:
        removed = False
        for i in range(len(ring)):
            a, b, c = ring[i - 1], ring[i], ring[(i + 1) % len(ring)]
            cross = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
            if abs(cross) / max(math.dist(a, c), 1e-9) < tolerance_mm:
                ring.pop(i)
                removed = True
                break
    if len(ring) < 3:
        raise ValueError("Building outline has fewer than three corners")
    return ring if _area(ring) > 0 else ring[::-1]


def _offset_inward(ring, distance):
    """Offset a counter-clockwise ring inward; every edge must keep its direction."""
    lines = []
    for i, a in enumerate(ring):
        b = ring[(i + 1) % len(ring)]
        length = math.dist(a, b)
        ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
        lines.append(((a[0] - uy * distance, a[1] + ux * distance), (ux, uy)))
    result = []
    for i in range(len(ring)):
        (p1, d1), (p2, d2) = lines[i - 1], lines[i]
        denominator = d1[0] * d2[1] - d1[1] * d2[0]
        if abs(denominator) < 1e-9:
            point = p2
        else:
            t = ((p2[0] - p1[0]) * d2[1] - (p2[1] - p1[1]) * d2[0]) / denominator
            point = (p1[0] + t * d1[0], p1[1] + t * d1[1])
        result.append((round(point[0], 1), round(point[1], 1)))
    for i in range(len(ring)):
        a, b = ring[i], ring[(i + 1) % len(ring)]
        c, d = result[i], result[(i + 1) % len(ring)]
        if (b[0] - a[0]) * (d[0] - c[0]) + (b[1] - a[1]) * (d[1] - c[1]) <= 0:
            raise ValueError("Building outline is too narrow for this wall thickness")
    return result


class Tetragon:
    def __init__(self, settings: Settings | None = None):
        self.settings = settings or Settings()
        self.workspace = Workspace(self.settings.workspace, self.settings.source_roots)
        self.data = DanishData(self.settings)

    def create(self, project_id: str, name: str, address: str = "") -> Project:
        return self.workspace.save(Project(id=project_id, name=name, site=Site(address=address)))

    def apply(
        self,
        project_id: str,
        expected_revision: int,
        *,
        storeys=None,
        elements=None,
        drawings=None,
        rooms=None,
        sheets=None,
        grids=None,
        room_separators=None,
        remove_elements=None,
        remove_sheets=None,
        remove_grids=None,
        remove_room_separators=None,
        remove_rooms=None,
        notes=None,
    ) -> Project:
        project = self.workspace.load(project_id)
        data = project.model_dump(mode="json")
        for name, incoming in [
            ("storeys", storeys),
            ("elements", elements),
            ("drawings", drawings),
            ("rooms", rooms),
            ("sheets", sheets),
            ("grids", grids),
            ("room_separators", room_separators),
        ]:
            if incoming is not None:
                indexed = {row["id"]: row for row in data.get(name, [])}
                if len({row["id"] for row in incoming}) != len(incoming):
                    raise ValueError(f"Duplicate {name} IDs in batch")
                indexed.update({row["id"]: row for row in incoming})
                data[name] = list(indexed.values())
        if remove_elements:
            missing = set(remove_elements) - {row["id"] for row in data["elements"]}
            if missing:
                raise ValueError("Cannot remove unknown element IDs")
            data["elements"] = [row for row in data["elements"] if row["id"] not in remove_elements]
        if remove_sheets:
            missing = set(remove_sheets) - {row["id"] for row in data.get("sheets", [])}
            if missing:
                raise ValueError("Cannot remove unknown sheet IDs")
            data["sheets"] = [row for row in data["sheets"] if row["id"] not in remove_sheets]
        if remove_grids:
            missing = set(remove_grids) - {row["id"] for row in data.get("grids", [])}
            if missing:
                raise ValueError("Cannot remove unknown grid IDs")
            data["grids"] = [row for row in data["grids"] if row["id"] not in remove_grids]
        if remove_room_separators:
            rows = data.get("room_separators", [])
            if set(remove_room_separators) - {row["id"] for row in rows}:
                raise ValueError("Cannot remove unknown room separator IDs")
            data["room_separators"] = [r for r in rows if r["id"] not in remove_room_separators]
        if remove_rooms:
            if set(remove_rooms) - {row["id"] for row in data["rooms"]}:
                raise ValueError("Cannot remove unknown room IDs")
            data["rooms"] = [row for row in data["rooms"] if row["id"] not in remove_rooms]
        if notes is not None:
            data["notes"] = notes
        return self.workspace.save(Project.model_validate(data), expected_revision)

    # ---------------------------------------------------------------- the saved family library

    @property
    def families(self):
        from tetragon.library import FamilyLibrary

        return FamilyLibrary(self.workspace)

    def _at_revision(self, project_id, expected_revision) -> dict:
        project = self.workspace.load(project_id)
        if project.revision != expected_revision:
            raise ConflictError("Revision conflict; reload the project before changing it")
        return project.model_dump(mode="json")

    def family_from_element(
        self,
        project_id,
        element_id,
        family_id,
        name,
        extends=None,
        description="",
        tags=(),
        expected_revision=None,
    ) -> dict:
        """Save a project element's type as a library family; the project is not changed."""
        project = self.workspace.load(project_id).model_dump(mode="json")
        element = next((e for e in project["elements"] if e["id"] == element_id), None)
        if element is None:
            raise ValueError(f"Unknown element: {element_id}")
        family = self.families.capture(
            element, family_id, name, extends, description, tags, expected_revision
        )
        return family.model_dump(mode="json")

    def place_family(self, project_id, expected_revision, family_id, instances, replace=False):
        """Place instances of a family in one revision; openings may be centred on a point."""
        project = self._at_revision(project_id, expected_revision)
        elements = self.families.place(project, family_id, instances, replace)
        saved = self.apply(project_id, expected_revision, elements=elements)
        return {
            "revision": saved.revision,
            "placed": [e["id"] for e in elements],
            "elements": elements,
        }

    def link_family(self, project_id, expected_revision, family_id, element_ids):
        """Make existing elements instances of a family; their differences become overrides."""
        project = self._at_revision(project_id, expected_revision)
        changed, report = self.families.link_instances(project, family_id, element_ids)
        saved = self.apply(project_id, expected_revision, elements=changed)
        return {"revision": saved.revision, "family": family_id, "instances": report}

    def update_family_instances(
        self, project_id, expected_revision, family_id, element_ids=None, dry_run=False
    ):
        """Move a family's instances to its current revision, keeping their overrides. A dry
        run also returns the records it would save, as `elements`, for a client to save itself
        (the FreeCAD workbench's Load into Project, through its live session)."""
        project = self._at_revision(project_id, expected_revision)
        changed, report = self.families.update_instances(project, family_id, element_ids)
        revision = expected_revision
        if changed and not dry_run:
            revision = self.apply(project_id, expected_revision, elements=changed).revision
        result = {
            "revision": revision,
            "applied": bool(changed) and not dry_run,
            "family": family_id,
            "instances": report,
        }
        if dry_run:
            result["elements"] = changed
        return result

    def calibrate(
        self, project_id: str, reference_id: str, expected_revision: int, calibration: Calibration
    ):
        project = self.workspace.load(project_id)
        source = next((r for r in project.references if r.id == reference_id), None)
        if not source:
            raise ValueError("Unknown reference")
        source.calibration = calibration
        return self.workspace.save(project, expected_revision)

    def bind_address(self, project_id: str, dar_id: str, expected_revision: int):
        project = self.workspace.load(project_id)
        if project.revision != expected_revision:
            raise ConflictError("Revision conflict; reload before binding an address")
        detail = self.data.address_detail(dar_id)
        # Preserve local north and vertical datum if already surveyed. An existing origin stays
        # too: it anchors modelled geometry, which the address point would shift on the map.
        site = dict(detail["site"])
        if project.site.origin_easting_m is not None:
            site.pop("origin_easting_m")
            site.pop("origin_northing_m")
        project.site = Site.model_validate({**project.site.model_dump(), **site})
        directory = self.workspace.project_dir(project_id)
        source = contained(self.workspace.root, directory / "site-data" / "address.json")
        atomic_json(source, detail)
        project = self.workspace.save(project, expected_revision)
        return {"project": project.model_dump(mode="json"), "address_data": detail}

    def collect_site_context(self, project_id: str, expected_revision: int, radius_m: float = 100):
        project = self.workspace.load(project_id)
        if project.revision != expected_revision:
            raise ConflictError("Revision conflict; reload before collecting site data")
        site = project.site
        if site.origin_easting_m is None:
            raise ValueError("Resolve a site address before collecting data")
        if not 10 <= radius_m <= 1000:
            raise ValueError("Site radius must be 10–1000 metres")
        x, y = site.origin_easting_m, site.origin_northing_m
        bbox = [x - radius_m, y - radius_m, x + radius_m, y + radius_m]
        photos = self.data.skraafoto(bbox)
        map_image = self.data.map_image(bbox)
        records = {"skraafoto.json": photos}
        if site.bbr_id:
            records["bbr.json"] = self.data.building(site.bbr_id)
        for name, data in records.items():
            self.workspace.attach_bytes(
                project,
                json.dumps(data, ensure_ascii=False, indent=2).encode(),
                name,
                "api",
                "Registry/image catalogue snapshot; not surveyed geometry",
            )
        self.workspace.attach_bytes(
            project,
            map_image,
            "site-map.png",
            "image",
            f"Dataforsyningen WMS forvaltning2/basis_kort; EPSG:25832 bbox {bbox}; 1200×1200 px",
        )
        return self.workspace.save(project, expected_revision)

    def _cache(self, name: str, data: bytes) -> str:
        """Write a Studio artefact under <workspace>/.cache/studio/ and return its path."""
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", name):
            raise ValueError("Invalid cache file name")
        path = contained(self.workspace.root, self.workspace.root / ".cache" / "studio" / name)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp = tempfile.mkstemp(prefix=".tetragon-", dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
            os.replace(temp, path)
        finally:
            Path(temp).unlink(missing_ok=True)
        return str(path)

    def _skraafoto_choices(self, easting, northing, height):
        """Per collection and direction, the photo that shows the point nearest its centre."""
        from tetragon.imagery import Camera
        from tetragon.providers import ITEM_ID

        box = [easting - 1, northing - 1, easting + 1, northing + 1]
        best = {}
        for collection in self.data.skraafoto_collections():
            for item in self.data.skraafoto(box, 100, collection)["items"]:
                props = item.get("properties") if isinstance(item, dict) else None
                item_id = item.get("id") if isinstance(item, dict) else None
                if (
                    not isinstance(props, dict)
                    or props.get("direction") not in DIRECTIONS
                    or not isinstance(item_id, str)
                    or not ITEM_ID.fullmatch(item_id)
                ):
                    continue
                try:
                    camera = Camera.from_item(item)
                    col, row = camera.project(easting, northing, height)
                except ValueError:
                    continue
                offset = max(abs(col / camera.columns - 0.5), abs(row / camera.rows - 0.5))
                if offset >= 0.5:
                    continue
                key = (collection, props["direction"])
                gsd = props.get("gsd")
                if key not in best or offset < best[key][0]:
                    best[key] = (
                        offset,
                        {
                            "collection": collection,
                            "item_id": item_id,
                            "direction": props["direction"],
                            "datetime": props.get("datetime"),
                            "gsd": gsd if isinstance(gsd, (int, float)) else None,
                        },
                    )
        photos = sorted(
            (row for _, row in best.values()),
            key=lambda r: (r["collection"], str(r["datetime"] or "")),
            reverse=True,
        )
        newest = {}
        for photo in photos:
            newest.setdefault(photo["direction"], photo)
        first = [newest[d] for d in DIRECTIONS if d in newest]
        rest = sorted(
            (p for p in photos if p not in first),
            key=lambda p: (-int(p["collection"][-4:]), DIRECTIONS.index(p["direction"])),
        )
        return first + rest

    def site(self, dar_id: str, radius_m: float = 60):
        """Address, BBR facts, maps, GeoDanmark outlines and Skråfoto choices for the Studio."""
        if (
            isinstance(radius_m, bool)
            or not isinstance(radius_m, (int, float))
            or not math.isfinite(radius_m)
            or not 10 <= radius_m <= 500
        ):
            raise ValueError("Site radius must be 10–500 metres")
        detail = self.data.address_detail(dar_id)
        row, site = detail["address"], detail["site"]
        easting, northing = site["origin_easting_m"], site["origin_northing_m"]
        bbox = [easting - radius_m, northing - radius_m, easting + radius_m, northing + radius_m]
        geodanmark_id = row.get("geoDanmarkBygning")
        outlines = self.data.building_outlines(bbox, limit=500)["features"]
        own = next((o for o in outlines if geodanmark_id and o["id"] == geodanmark_id), None)
        bbr = None
        if site.get("bbr_id"):
            records = self.data.building(site["bbr_id"])["results"]
            bbr = _bbr_summary(records[0]) if records else None
        stem = f"site-{UUID(dar_id)}-{radius_m:g}m"
        maps = {"basis": self._cache(stem + "-basis.png", self.data.map_image(bbox))}
        try:
            maps["ortho"] = self._cache(
                stem + "-ortho.jpg", self.data.map_image(bbox, layer="ortho")
            )
        except ProviderError:
            pass  # The orthophoto is optional context; the basis map and outlines remain.
        return {
            "address": {
                "text": site["address"],
                "dar_id": site["dar_id"],
                "easting": easting,
                "northing": northing,
                "bbr_id": site["bbr_id"],
                "parcel_id": site["parcel_id"],
                "geodanmark_id": geodanmark_id,
            },
            "bbr": bbr,
            "bbox": bbox,
            "maps": maps,
            "outlines": [
                {
                    "id": o["id"],
                    "ring": o["ring"],
                    "roof_z": o["roof_z"],
                    "is_address_building": o is own,
                }
                for o in outlines
            ],
            "skraafoto": self._skraafoto_choices(easting, northing, _roof_height(own)),
            "attribution": ATTRIBUTION,
        }

    def _height_at(self, easting, northing):
        """Mean GeoDanmark roof height of the building containing the point, else 10 m."""
        box = [easting - 1, northing - 1, easting + 1, northing + 1]
        for outline in self.data.building_outlines(box, limit=20)["features"]:
            if outline["roof_z"] and _inside(easting, northing, outline["ring"]):
                return _roof_height(outline)
        return 10.0

    def skraafoto_view(
        self, collection, item_id, easting, northing, height_m=None, size_m=60, max_px=1280
    ):
        """A Skråfoto crop centred on a ground point, written to the Studio cache."""
        item = self.data.skraafoto_item(collection, item_id)
        if height_m is None:
            height_m = self._height_at(easting, northing)
        view = self.data.skraafoto_view(
            item, easting, northing, height_m, size_m=size_m, max_px=max_px
        )
        key = json.dumps([easting, northing, height_m, size_m, max_px]).encode()
        name = f"skraafoto-{item_id}-{hashlib.sha256(key).hexdigest()[:12]}.jpg"
        return {
            "image": self._cache(name, view["jpeg"]),
            "direction": view["direction"],
            "datetime": view["datetime"],
            "window_px": view["window_px"],
            "overview": view["overview"],
            "note": view["note"],
        }

    def outline_project(
        self,
        dar_id: str,
        project_id: str,
        name: str,
        storeys: int | None = None,
        storey_height_mm: float = 2800,
        wall_mm: float = 360,
    ):
        """Create a new estimated project from the address building's GeoDanmark outline."""
        path = contained(
            self.workspace.root, self.workspace.project_dir(project_id) / "project.json"
        )
        if path.exists():
            raise ValueError("Project already exists; choose another project ID")
        if storeys is not None and (
            isinstance(storeys, bool) or not isinstance(storeys, int) or not 1 <= storeys <= 50
        ):
            raise ValueError("Storeys must be 1–50")
        if not (math.isfinite(storey_height_mm) and 2000 <= storey_height_mm <= 6000):
            raise ValueError("Storey height must be 2000–6000 mm")
        if not (math.isfinite(wall_mm) and 100 <= wall_mm <= 1000):
            raise ValueError("Wall thickness must be 100–1000 mm")
        detail = self.data.address_detail(dar_id)
        site = detail["site"]
        geodanmark_id = detail["address"].get("geoDanmarkBygning")
        if not geodanmark_id:
            raise ValueError("The address has no GeoDanmark building")
        easting, northing = site["origin_easting_m"], site["origin_northing_m"]
        found = self.data.building_outlines(
            [easting - 60, northing - 60, easting + 60, northing + 60], limit=500
        )
        outline = next((o for o in found["features"] if o["id"] == geodanmark_id), None)
        if outline is None:
            raise ValueError("The address building's GeoDanmark outline is not within 60 m")
        bbr = self.data.building(site["bbr_id"]) if site.get("bbr_id") else None
        record = bbr["results"][0] if bbr and bbr["results"] else {}
        count = storeys if storeys is not None else record.get("byg054AntalEtager")
        if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 50:
            raise ValueError("BBR has no usable storey count; pass --storeys")
        # Geometry first, so an unusable outline leaves nothing behind.
        e0 = min(x for x, _ in outline["ring"])
        n0 = min(y for _, y in outline["ring"])
        outer = _clean_ring(
            [(round((x - e0) * 1000), round((y - n0) * 1000)) for x, y in outline["ring"]]
        )
        centre = _offset_inward(outer, wall_mm / 2)
        validate_polygon(outer)
        validate_polygon(centre)
        project = Project(
            id=project_id,
            name=name,
            site=Site(
                address=site["address"],
                origin_easting_m=e0,
                origin_northing_m=n0,
                vertical_datum="local",
                dar_id=site["dar_id"],
                bbr_id=site["bbr_id"],
                parcel_id=site["parcel_id"],
            ),
        )
        record_json = {
            "feature": outline,
            "provenance": found["provenance"],
            "derivation": {
                "origin_easting_m": e0,
                "origin_northing_m": n0,
                "wall_mm": wall_mm,
                "rule": "Exterior wall centre lines are the outline offset inward by half the "
                "wall thickness; the outline is the GeoDanmark roof edge.",
            },
        }
        sources = [
            self.workspace.attach_bytes(
                project,
                json.dumps(record_json, ensure_ascii=False, indent=2).encode(),
                "geodanmark-outline.json",
                "api",
                "GeoDanmark building outline (roof edge, DVR90 roof heights); not surveyed walls",
            ).id
        ]
        if bbr:
            sources.append(
                self.workspace.attach_bytes(
                    project,
                    json.dumps(bbr, ensure_ascii=False, indent=2).encode(),
                    "bbr.json",
                    "api",
                    "Registry snapshot; storey count and areas are not survey dimensions",
                ).id
            )
        half = max(max(x for x, _ in outer), max(y for _, y in outer)) / 2000 + 20
        mid_e, mid_n = e0 + max(x for x, _ in outer) / 2000, n0 + max(y for _, y in outer) / 2000
        map_bbox = [mid_e - half, mid_n - half, mid_e + half, mid_n + half]
        self.workspace.attach_bytes(
            project,
            self.data.map_image(map_bbox),
            "site-map.png",
            "image",
            f"Dataforsyningen WMS forvaltning2/basis_kort; EPSG:25832 bbox {map_bbox}; 1200×1200 px",
        )
        evidence = Evidence(status="estimated", source_ids=sources, note=OUTLINE_NOTE)
        assumed = Evidence(status="estimated", source_ids=sources[1:], note="Assumed storey height")
        levels, elements = [], []
        for index in range(count):
            storey_id = "ground" if index == 0 else f"floor_{index}"
            levels.append(
                Storey(
                    id=storey_id,
                    name="Ground floor" if index == 0 else f"Floor {index}",
                    elevation_mm=index * storey_height_mm,
                    height_mm=storey_height_mm,
                    parameter_evidence={"elevation_mm": assumed, "height_mm": assumed},
                )
            )
            elements.append(
                Slab(
                    id=f"{storey_id}_slab",
                    storey=storey_id,
                    outline=outer,
                    thickness_mm=SLAB_MM,
                    base_mm=-SLAB_MM,
                    evidence=evidence,
                )
            )
            for i, start in enumerate(centre):
                elements.append(
                    Wall(
                        id=f"{storey_id}_wall_{i + 1:02d}",
                        storey=storey_id,
                        start=start,
                        end=centre[(i + 1) % len(centre)],
                        height_mm=storey_height_mm - SLAB_MM,
                        thickness_mm=wall_mm,
                        role="exterior",
                        evidence=evidence,
                    )
                )
        project.storeys, project.elements = levels, elements
        project.notes = (
            f"Created from GeoDanmark building {geodanmark_id}"
            + (f" and BBR building {site['bbr_id']}" if bbr else "")
            + f": {count} storeys ({'given' if storeys is not None else 'BBR byg054AntalEtager'}), "
            f"{storey_height_mm:g} mm storey height, {wall_mm:g} mm exterior walls, "
            f"{SLAB_MM} mm slabs. {OUTLINE_NOTE}"
        )
        project = Project.model_validate(project.model_dump())
        from tetragon.layout import check_layout

        layout = check_layout(project)
        if not layout["valid"]:
            raise ValueError("Generated layout failed its check")
        saved = self.workspace.save(project)
        walls = sum(1 for e in saved.elements if isinstance(e, Wall))
        return {
            "project_id": saved.id,
            "revision": saved.revision,
            "storeys": len(saved.storeys),
            "walls": walls,
        }

    def inspect(self, project_id: str):
        project = self.workspace.load(project_id)
        directory = self.workspace.project_dir(project_id)
        pointer = contained(self.workspace.root, directory / "latest-build.json")
        result = {
            "project": project.model_dump(mode="json"),
            "warnings": project.quality_notes(),
            "build": None,
        }
        from tetragon.layout import check_layout

        result["layout"] = check_layout(project)
        if pointer.exists():
            latest = json.loads(pointer.read_text())
            path = contained(
                self.workspace.root, directory / "builds" / latest["build_id"] / "report.json"
            )
            result["build"] = {
                **json.loads(path.read_text()),
                "is_current_revision": latest["revision"] == project.revision,
            }
        return result

    def build(self, project_id: str, formats=None):
        return build(self.settings, self.workspace, self.workspace.load(project_id), formats)

    def render(self, project_id: str, build_id: str, options=None):
        from tetragon.rendering import render

        return render(self.workspace, project_id, build_id, options)

    def inspect_sources(self, project_id):
        from tetragon.source_review import inspect_sources

        return inspect_sources(self.workspace, self.workspace.load(project_id))

    def measure_reference(self, project_id, reference_id, measurement):
        from tetragon.source_measurements import measure_reference

        return measure_reference(
            self.workspace, self.workspace.load(project_id), reference_id, measurement
        )

    def import_skraafoto_preview(
        self, project_id, expected_revision, catalogue_reference_id, item_id
    ):
        from tetragon.source_review import catalog_item, image_metadata

        project = self.workspace.load(project_id)
        if project.revision != expected_revision:
            raise ConflictError("Revision conflict; reload before importing imagery")
        ref, item = catalog_item(self.workspace, project, catalogue_reference_id, item_id)
        try:
            url = item["assets"]["data"]["href"]
        except (KeyError, TypeError):
            raise ValueError("Catalogue item has no original image asset") from None
        if not isinstance(url, str):
            raise ValueError("Invalid original image asset URL")
        data = self.data.skraafoto_thumbnail(url)
        original = image_metadata(item)
        image = self.workspace.attach_bytes(
            project,
            data,
            "skraafoto-preview.jpg",
            "image",
            f"Skråfoto visual-selection preview; original item {item_id}; {original['direction']}; captured {original['captured_at']}. Not original resolution; original GSD must not be applied to preview pixels.",
        )
        metadata = {
            "kind": "skraafoto_preview",
            "catalogue_reference_id": ref.id,
            "catalogue_sha256": ref.sha256,
            "image_reference_id": image.id,
            "original": original,
            "original_data_url": url,
            "resolution_status": "Downsampled preview; not a full-resolution source",
        }
        self.workspace.attach_bytes(
            project,
            json.dumps(metadata, ensure_ascii=False).encode(),
            "skraafoto-preview-metadata.json",
            "api",
            "Preview provenance and original-image metadata",
        )
        updated = self.workspace.save(project, expected_revision)
        return {
            "project_id": project_id,
            "project_revision": updated.revision,
            "image_reference_id": image.id,
            "provenance": metadata,
        }

    def annotate(self, project_id, expected_revision, drawing_id, annotations, remove_ids=()):
        project = self.workspace.load(project_id)
        drawing = next((d for d in project.drawings if d.id == drawing_id), None)
        if drawing is None:
            raise ValueError("Unknown drawing ID")
        incoming = [DrawingAnnotation.model_validate(a) for a in annotations]
        if len({a.id for a in incoming}) != len(incoming):
            raise ValueError("Duplicate annotation IDs in batch")
        current = {a.id: a for a in drawing.annotations}
        if set(remove_ids) - current.keys():
            raise ValueError("Cannot remove unknown annotation IDs")
        for id in remove_ids:
            del current[id]
        current.update({a.id: a for a in incoming})
        drawing.annotations = list(current.values())
        return self.workspace.save(Project.model_validate(project.model_dump()), expected_revision)

    def create_sheets(
        self, project_id, expected_revision, scale=100, paper="A1", prefix="A", presentation=None
    ):
        from tetragon.documentation import standard_views

        project = self.workspace.load(project_id)
        drawings = [
            Drawing.model_validate(d).model_dump(mode="json")
            for d in standard_views(project, scale, paper, prefix, presentation)
        ]
        collisions = {d["id"] for d in drawings} & {d.id for d in project.drawings}
        if collisions:
            raise ValueError(
                "View IDs already exist; update their definitions with apply_building_changes"
            )
        return self.apply(project_id, expected_revision, drawings=drawings)

    def set_sills(self, project_id, expected_revision, opening_ids, sill_above_floor_mm, evidence):
        import math

        if not math.isfinite(sill_above_floor_mm) or not 0 <= sill_above_floor_mm <= 10000:
            raise ValueError("Sill height must be 0–10000 mm above finished floor")
        project = self.workspace.load(project_id)
        selected = set(opening_ids)
        if not selected or len(selected) != len(opening_ids):
            raise ValueError("Select unique opening IDs")
        elements = {e.id: e for e in project.elements}
        storeys = {s.id: s for s in project.storeys}
        proof = Evidence.model_validate(evidence)
        for id in selected:
            e = elements.get(id)
            if not isinstance(e, Opening):
                raise ValueError("Unknown opening ID")
            e.sill_mm = (
                sill_above_floor_mm
                + storeys[e.storey].finished_floor_offset_mm
                - elements[e.host].base_mm
            )
            e.parameter_evidence["sill_mm"] = proof
        return self.workspace.save(Project.model_validate(project.model_dump()), expected_revision)

    def set_heads(self, project_id, expected_revision, opening_ids, head_above_floor_mm, evidence):
        """Preserve each sill and adjust opening height to a common head above its finished floor."""
        import math

        if not math.isfinite(head_above_floor_mm) or not 0 < head_above_floor_mm <= 10000:
            raise ValueError("Head height must be 0–10000 mm above finished floor")
        project = self.workspace.load(project_id)
        selected = set(opening_ids)
        if not selected or len(selected) != len(opening_ids):
            raise ValueError("Select unique opening IDs")
        elements = {e.id: e for e in project.elements}
        storeys = {s.id: s for s in project.storeys}
        proof = Evidence.model_validate(evidence)
        for id in selected:
            opening = elements.get(id)
            if not isinstance(opening, Opening):
                raise ValueError("Unknown opening ID")
            opening.height_mm = (
                head_above_floor_mm
                + storeys[opening.storey].finished_floor_offset_mm
                - elements[opening.host].base_mm
                - opening.sill_mm
            )
            opening.parameter_evidence["height_mm"] = proof
        return self.workspace.save(Project.model_validate(project.model_dump()), expected_revision)

    def balcony_sheets(self, project_id, expected_revision, balcony_id, scale=20):
        from tetragon.balcony_documentation import detail_views

        project = self.workspace.load(project_id)
        drawings = detail_views(project, balcony_id, scale)
        if {d["id"] for d in drawings} & {d.id for d in project.drawings}:
            raise ValueError(
                "Balcony detail IDs already exist; update their definitions explicitly"
            )
        return self.apply(project_id, expected_revision, drawings=drawings)

    def roof_edge_details(
        self,
        project_id,
        expected_revision,
        roof_id,
        wall_ids,
        projection_mm=180,
        depth_mm=300,
        replace_existing=False,
    ):
        from tetragon.roof_details import eaves_details

        project = self.workspace.load(project_id)
        if project.revision != expected_revision:
            raise ConflictError("Revision conflict; reload before fitting roof details")
        elements = eaves_details(project, roof_id, wall_ids, projection_mm, depth_mm)
        if not replace_existing and {e["id"] for e in elements} & {e.id for e in project.elements}:
            raise ValueError(
                "Roof detail IDs already exist; explicitly request replacement to regenerate"
            )
        return self.apply(project_id, expected_revision, elements=elements)

    def gutter_downpipes(
        self,
        project_id,
        expected_revision,
        gutter_id,
        offsets_mm,
        terrain_mm,
        setback_mm=0,
        bend_drop_mm=300,
        diameter_mm=90,
        wall_mm=2,
        replace_existing=False,
        add_fittings=False,
    ):
        from tetragon.rainwater import downpipe_details, rainwater_fittings

        project = self.workspace.load(project_id)
        if project.revision != expected_revision:
            raise ConflictError("Revision conflict; reload before fitting downpipes")
        elements = downpipe_details(
            project,
            gutter_id,
            offsets_mm,
            terrain_mm,
            setback_mm,
            bend_drop_mm,
            diameter_mm,
            wall_mm,
        )
        if add_fittings:
            elements.extend(rainwater_fittings(elements[0], elements[1:]))
        if not replace_existing and {e["id"] for e in elements[1:]} & {
            e.id for e in project.elements
        }:
            raise ValueError(
                "Downpipe IDs already exist; explicitly request replacement to regenerate"
            )
        return self.apply(project_id, expected_revision, elements=elements)

    def add_facade_mouldings(
        self,
        project_id,
        expected_revision,
        prefix,
        storey,
        z_mm,
        *,
        profile=None,
        profile_name="classical-cornice",
        profile_params=None,
        host_wall_id=None,
        side="left",
        perimeter_xy=None,
        breaks_mm=(),
        trim_start_mm=0.0,
        trim_end_mm=0.0,
        face_offset_mm=0.0,
        material="Rendered classical cornice",
        display_color=None,
        replace_existing=False,
    ):
        from tetragon.facade_details import facade_moulding_runs

        project = self.workspace.load(project_id)
        if project.revision != expected_revision:
            raise ConflictError("Revision conflict; reload before adding mouldings")
        elements = facade_moulding_runs(
            project,
            prefix,
            storey,
            z_mm,
            profile=profile,
            profile_name=profile_name,
            profile_params=profile_params,
            host_wall_id=host_wall_id,
            side=side,
            perimeter_xy=perimeter_xy,
            breaks_mm=breaks_mm,
            trim_start_mm=trim_start_mm,
            trim_end_mm=trim_end_mm,
            face_offset_mm=face_offset_mm,
            material=material,
            display_color=display_color,
        )
        if not replace_existing and {e["id"] for e in elements} & {e.id for e in project.elements}:
            raise ValueError(
                "Moulding IDs already exist; pass replace_existing=true to regenerate"
            )
        return self.apply(project_id, expected_revision, elements=elements)

    def add_window_hoods(
        self,
        project_id,
        expected_revision,
        opening_ids,
        side,
        *,
        prefix="whood",
        height_mm=145.0,
        projection_mm=115.0,
        ear_mm=110.0,
        gap_mm=20.0,
        material="Rendered window hood cornice",
        display_color=None,
        replace_existing=False,
    ):
        from tetragon.facade_details import window_hoods

        project = self.workspace.load(project_id)
        if project.revision != expected_revision:
            raise ConflictError("Revision conflict; reload before adding window hoods")
        elements = window_hoods(
            project,
            opening_ids,
            side,
            prefix=prefix,
            height_mm=height_mm,
            projection_mm=projection_mm,
            ear_mm=ear_mm,
            gap_mm=gap_mm,
            material=material,
            display_color=display_color,
        )
        if not replace_existing and {e["id"] for e in elements} & {e.id for e in project.elements}:
            raise ValueError(
                "Window hood IDs already exist; pass replace_existing=true to regenerate"
            )
        return self.apply(project_id, expected_revision, elements=elements)

    def add_entrance_portals(
        self,
        project_id,
        expected_revision,
        door_ids,
        side,
        *,
        prefix="portal",
        include_pilasters=True,
        step_height_mm=220.0,
        step_depth_mm=380.0,
        step_color="#9a958d",
        portal_color=None,
        replace_existing=False,
    ):
        from tetragon.facade_details import entrance_portals

        project = self.workspace.load(project_id)
        if project.revision != expected_revision:
            raise ConflictError("Revision conflict; reload before adding entrance portals")
        elements, clear_zones = entrance_portals(
            project,
            door_ids,
            side,
            prefix=prefix,
            include_pilasters=include_pilasters,
            step_height_mm=step_height_mm,
            step_depth_mm=step_depth_mm,
            step_color=step_color,
            portal_color=portal_color,
        )
        if not replace_existing and {e["id"] for e in elements} & {e.id for e in project.elements}:
            raise ValueError(
                "Entrance portal IDs already exist; pass replace_existing=true to regenerate"
            )
        saved = self.apply(project_id, expected_revision, elements=elements)
        return {
            "project": saved.model_dump(mode="json"),
            "added": [e["id"] for e in elements],
            "clear_zones": {wid: [list(z) for z in zs] for wid, zs in clear_zones.items()},
        }

    def add_roof_furniture(
        self,
        project_id,
        expected_revision,
        kind,
        params,
        *,
        replace_existing=False,
    ):
        from tetragon.roof_details import eave_gutter_assembly, firewall_parapet, roof_skylight

        project = self.workspace.load(project_id)
        if project.revision != expected_revision:
            raise ConflictError("Revision conflict; reload before adding roof details")
        if kind == "gutter":
            elements = eave_gutter_assembly(**params)
        elif kind == "skylight":
            elements = roof_skylight(**params)
        elif kind == "firewall":
            elements = firewall_parapet(**params)
        else:
            raise ValueError("Roof furniture kind must be 'gutter', 'skylight', or 'firewall'")
        if not replace_existing and {e["id"] for e in elements} & {e.id for e in project.elements}:
            raise ValueError(
                "Roof furniture IDs already exist; pass replace_existing=true to regenerate"
            )
        return self.apply(project_id, expected_revision, elements=elements)

    def audit_build(
        self,
        project_id,
        *,
        build_id=None,
        scan_storey="all",
        reuse_previous=True,
        jobs=4,
        include_rooms=False,
    ):
        """Run native FreeCAD B-Rep clash and optional room-enclosure QA on an immutable build.

        Automatically reuses the newest prior all-storey audit JSON of this project when
        `reuse_previous=True` so repeated checks recompute only changed solids.
        """
        import subprocess
        import time

        directory = self.workspace.project_dir(project_id)
        if not build_id:
            pointer = contained(self.workspace.root, directory / "latest-build.json")
            if not pointer.exists():
                raise ValueError("No build found; run build_project first")
            build_id = json.loads(pointer.read_text())["build_id"]
        build_dir = contained(self.workspace.root, directory / "builds" / build_id)
        if not (build_dir / "building.FCStd").is_file():
            raise ValueError(f"Build {build_id} has no building.FCStd archive")
        freecad = self.settings.find_freecad()
        if not freecad:
            raise RuntimeError("No FreeCAD Python runtime found; configure TETRAGON_FREECAD_PYTHON")
        audit_script = Path(__file__).resolve().parents[2] / "scripts" / "audit_build.py"
        if not audit_script.is_file():
            raise RuntimeError(f"Audit script missing: {audit_script}")

        audits_dir = contained(self.workspace.root, directory / "audits")
        audits_dir.mkdir(parents=True, exist_ok=True)
        reuse_path = None
        if reuse_previous and scan_storey == "all":
            candidates = sorted(
                (
                    p
                    for p in audits_dir.glob("*.json")
                    if p.is_file() and not p.name.startswith(f"{build_id}-")
                ),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            for cand in candidates:
                try:
                    prev = json.loads(cand.read_text())
                    if (
                        prev.get("build_id") != build_id
                        and (prev.get("intersection_scan") or {}).get("storey") == "all"
                    ):
                        reuse_path = cand
                        break
                except (ValueError, OSError):
                    continue

        out_path = audits_dir / f"{build_id}-{int(time.time() * 1000)}.json"
        cmd = [
            str(freecad),
            str(audit_script),
            str(build_dir),
            str(out_path),
            "--scan-storey",
            str(scan_storey),
            "--jobs",
            str(max(1, min(int(jobs), 16))),
        ]
        if include_rooms:
            cmd.append("--rooms")
        if reuse_path is not None:
            cmd += ["--reuse", str(reuse_path)]

        env = dict(os.environ)
        src_dir = str(Path(__file__).resolve().parents[1])
        env["PYTHONPATH"] = (
            f"{src_dir}{os.pathsep}{env['PYTHONPATH']}" if env.get("PYTHONPATH") else src_dir
        )
        env.setdefault("QT_QPA_PLATFORM", "offscreen")
        proc = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)
        if proc.returncode != 0 or not out_path.is_file():
            detail = (proc.stderr or proc.stdout or "").strip()[-800:]
            raise RuntimeError(f"Native geometry audit failed: {detail}")
        report = json.loads(out_path.read_text())
        scan = report.get("intersection_scan") or {}
        findings = scan.get("findings") or []
        return {
            "project_id": project_id,
            "build_id": build_id,
            "audit_path": str(out_path),
            "geometry_validated": report.get("geometry_validated", 0),
            "status": scan.get("status", "unknown"),
            "pairs_checked": scan.get("pairs", 0),
            "clash_count": len(findings),
            "findings": findings[:50],
            "truncated": len(findings) > 50,
            "reuse": report.get("reuse"),
            "room_audit": report.get("room_audit"),
        }

    def prepare_site_reference(self, project_id, *, fetch_live=False):
        """Generate model-aligned orthophoto ground, GeoDanmark 3D context buildings, and
        detected courtyard lawn/tree hints for Option C photoreal rendering."""
        from tetragon.site_reference import build_site_reference

        project_dir = self.workspace.project_dir(project_id)
        project_json = contained(self.workspace.root, project_dir / "project.json")
        if not project_json.is_file():
            raise ValueError(f"Unknown project: {project_id}")
        # Look for cached site directory in workspace cache or project directory.
        site_dir = project_dir / "site"
        if not (site_dir / "site.json").exists():
            alt_case = self.workspace.root / f"case-{project_id}" / "site"
            if (alt_case / "site.json").exists():
                site_dir = alt_case
        out_dir = contained(self.workspace.root, project_dir / "site-reference")
        bundle = build_site_reference(
            project_json, site_dir, out_dir, fetch_live=fetch_live, settings=self.settings
        )
        return {
            "project_id": project_id,
            "bundle_path": str(out_dir / "site_reference.json"),
            "ortho_ground_image": bundle["ortho_ground"]["image"],
            "ortho_ground_extent_m": bundle["ortho_ground"]["extent_m"],
            "context_buildings_count": bundle["context_buildings_count"],
            "detected_greens": bundle["detected_greens"],
        }

    def restore(self, project_id: str, revision: int, expected_revision: int):
        if revision < 0:
            raise ValueError("Revision must be nonnegative")
        path = contained(
            self.workspace.root,
            self.workspace.project_dir(project_id) / "history" / f"{revision}.json",
        )
        project = Project.model_validate_json(path.read_text())
        if project.id != project_id:
            raise ValueError("History project ID mismatch")
        return self.workspace.save(project, expected_revision)
