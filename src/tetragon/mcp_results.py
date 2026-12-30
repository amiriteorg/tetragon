"""Typed results for the MCP server's core tools (the MCP audit's C1). A tool annotated with
one of these advertises an outputSchema and returns its result as structuredContent too; the
text content is unchanged. Each names only the fields its tool always returns, and allows the
rest, so the structured content is the whole result. The SDK validates every result against
the schema: a field named here that a tool stops returning becomes an error, which the tests
catch."""

from typing import Any

from pydantic import BaseModel, ConfigDict


class Result(BaseModel):
    model_config = ConfigDict(extra="allow")


class StatusResult(Result):
    """tetragon_status: freecad_python and blender are null where they aren't found."""

    workspace: str
    freecad_python: str | None
    blender: str | None
    providers: dict[str, Any]
    warnings: list[Any]


class InspectResult(Result):
    """inspect_project: detail "full" adds the project, "summary" its counts and ids."""

    warnings: list[Any]
    layout: dict[str, Any]
    build: dict[str, Any] | None


class ElementsPage(Result):
    """get_elements."""

    project_id: str
    revision: int
    total: int
    elements: list[dict[str, Any]]
    next_cursor: str | None
    missing: list[str]
    found: str


class SchedulesResult(Result):
    """list_schedules."""

    project_id: str
    revision: int
    phase: str
    schedules: list[dict[str, Any]]


class SchedulePage(Result):
    """get_schedule: columns and rows, or csv with format "csv"."""

    project_id: str
    revision: int
    phase: str
    kind: str
    title: str
    itemize: bool
    row_count: int
    next_cursor: str | None


class RevisionsPage(Result):
    """list_revisions."""

    project_id: str
    revision: int
    total: int
    revisions: list[dict[str, Any]]
    next_cursor: str | None


class BuildResult(Result):
    """build_project: the build's report. FreeCAD's worker adds valid, element_count,
    invalid_elements, elements, sheets, wall_joins and room_audit beside these."""

    build_id: str
    project_revision: int
    exports: list[str]
    warnings: list[Any]
    directory: str
    is_current_revision: bool


class AuditResult(Result):
    """audit_build_geometry: the first 50 findings; get_audit_findings pages the rest."""

    project_id: str
    build_id: str
    status: str
    pairs_checked: int
    clash_count: int
    findings: list[dict[str, Any]]
    truncated: bool


class AuditFindingsPage(Result):
    """get_audit_findings."""

    project_id: str
    build_id: str
    total: int
    count: int
    findings: list[dict[str, Any]]
    next_cursor: str | None


class RenderResult(Result):
    """render_project: the render's report."""

    directory: str
    image: str
    scene: str | None


class PackageResult(Result):
    """create_proposal_package."""

    project_id: str
    revision: int
    build_id: str
    directory: str
    zip: str
    files: list[str]
    clash_count: int
    warnings: list[Any]


class ViewsResult(Result):
    """list_views: the Project Browser's views, sheets and the views on no sheet."""

    project_id: str
    revision: int
    views: list[dict[str, Any]]
    sheets: list[dict[str, Any]]
    unplaced: list[Any]


class KeynoteTableResult(Result):
    """get_keynote_table."""

    project_id: str
    keynotes: list[dict[str, Any]]
    table_text: str
    used: dict[str, Any]


class GroupsResult(Result):
    """list_model_groups and list_detail_groups."""

    project_id: str
    groups: list[dict[str, Any]]


class DetailFamiliesResult(Result):
    """list_detail_families: the library's components and the project's own families."""

    project_id: str
    revision: int
    library: list[dict[str, Any]]
    families: list[dict[str, Any]]


class RelationsResult(Result):
    """get_element_relations: what an element hosts, joins and is capped or trimmed by."""

    element_id: str
    kind: str


class DiffResult(Result):
    """diff_revisions: what changed between two revisions (tetragon.changes)."""

    project_id: str
    from_revision: int
    to_revision: int
    changes: dict[str, Any]
    fields_changed: list[str]


class LooksResult(Result):
    """list_render_looks."""

    looks: list[dict[str, Any]]
    quality_presets: dict[str, Any]


class BuildingScheduleResult(Result):
    """get_building_schedule: storeys, floors and openings with their source evidence."""

    project_id: str
    revision: int
    units: str
    storeys: list[dict[str, Any]]
    openings: list[dict[str, Any]]
    element_counts: dict[str, Any]


class OpeningScheduleResult(Result):
    """get_opening_schedule."""

    project_id: str
    revision: int
    units: str
    openings: list[dict[str, Any]]


class LintResult(Result):
    """lint_project: errors, warnings and info, and whether there are no errors."""

    project_id: str
    revision: int
    ok: bool
    counts: dict[str, Any]
    errors: list[Any]
    warnings: list[Any]
    info: list[Any]


class JobsPage(Result):
    """list_jobs."""

    total: int
    jobs: list[dict[str, Any]]


class SourceEvidenceResult(Result):
    """inspect_source_evidence: the project's references, registry facts and their issues."""

    project_id: str
    project_revision: int
    references: list[Any]
    issues: list[Any]


class LayoutCheckResult(Result):
    """check_building_layout."""

    valid: bool
    issues: list[Any]


class FamiliesResult(Result):
    """list_families: the built-in and the library's custom families by kind."""

    builtins: dict[str, Any]
    custom: dict[str, Any]


class FamilySchemaResult(Result):
    """get_family_schema: a kind's type fields."""

    kind: str
    fields: list[dict[str, Any]]


class InstanceCheckResult(Result):
    """check_family_instance."""

    valid: bool
    errors: list[Any]


class SweepProfileResult(Result):
    """generate_sweep_profile: the profile's points (mm, x out from the face, y up) and metrics."""

    name: str
    profile: list[Any]
    metrics: dict[str, Any]


class RepeatedElementsResult(Result):
    """find_repeated_elements: groups of identical elements a family could replace."""

    groups: list[dict[str, Any]]
    group_count: int
    ignored: list[Any]


class FamilyUsageResult(Result):
    """get_family_usage: per family, its instances per project by revision state."""

    families: dict[str, Any]


class RoomBoundariesResult(Result):
    """inspect_room_boundaries: the latest build's room audit, null without a build."""

    project_revision: int
    build_id: str | None
    is_current_revision: bool
    room_audit: dict[str, Any] | None


class RegistryPage(Result):
    """search_addresses and fetch_building_record: a page of Datafordeler records and where
    they came from."""

    results: list[dict[str, Any]]
    has_more: bool
    next_cursor: str | None
    provenance: dict[str, Any]


class SkraafotoPage(Result):
    """search_skraafoto: the oblique images' metadata and where they came from."""

    items: list[dict[str, Any]]
    has_more: bool
    provenance: dict[str, Any]


class ParcelsResult(Result):
    """site_parcels: Matriklen's parcels round an address or site, the address's own first."""

    parcels: list[dict[str, Any]]
    address_parcel: str | None
    provenance: dict[str, Any]
    attribution: str


class ElementsAtResult(Result):
    """find_elements_at: nearest first."""

    project_id: str
    point_mm: list[float]
    radius_mm: float
    count: int
    elements: list[dict[str, Any]]


class CoordinatesResult(Result):
    """convert_coordinates: the points in the other frame, with the site's origin used."""

    project_id: str
    from_frame: str
    to_frame: str
    origin: dict[str, Any]
    points: list[Any]


class FamilyResult(Result):
    """get_family: a custom family adds its record, a deprecated one its replacement."""

    id: str
    kind: str
    source: str
    parameters: dict[str, Any]
    lineage: list[Any]
    children: list[Any]
    usage: dict[str, Any]


class JobRecord(Result):
    """get_job: result and error stay null until the job finishes."""

    job_id: str
    kind: str
    status: str
    stage: str | None
    stages: list[Any]
    result: Any
    error: Any


class GraphicalScheduleResult(Result):
    """graphical_schedule: the sheets written, at the project's revision."""

    kind: str
    types: int
    sheets: list[str]
    revision: int


class StairFlightProposal(Result):
    """propose_closed_stair_flight: element records to review, nothing saved."""

    elements: list[dict[str, Any]]
    status: str


class TracedPoints(Result):
    """trace_plan_points: the points in local mm and the evidence to record with them."""

    points_mm: list[Any]
    evidence: dict[str, Any]


class ReferenceMeasurement(Result):
    """measure_reference_distance: the distance and how far to trust it; nothing changes."""

    project_id: str
    project_revision: int
    reference_id: str
    reference_sha256: str
    method: str
    distance_mm: float
    comparison: Any
    evidence: dict[str, Any]
    geometry_changed: bool


class ShotPlan(Result):
    """plan_render_shots: build_id is null where no build is named and none is found; shots by
    name."""

    project_id: str
    build_id: str | None
    shots: dict[str, Any]
    facades: list[Any]
    cover: dict[str, Any]
    warnings: list[Any]


class LookCheckResult(Result):
    """check_render_look: the stored metrics evaluated in report mode; an error instead where
    the render has none."""

    render_id: str
    mode: str


class PreviewResult(Result):
    """preview_image: the JPEG preview written and the sizes either side."""

    project_id: str
    source: str
    preview_path: str
    original_size: list[int]
    preview_size: list[int]
    bytes: int


class PhotoComparison(Result):
    """compare_render_to_photo: contact_image is null where none was written."""

    render_id: str
    photo: str
    render_metrics: dict[str, Any]
    photo_metrics: dict[str, Any]
    deltas: dict[str, Any]
    diagnostics: list[Any]
    contact_image: str | None


class GeocodeResult(Result):
    """geocode_address: matches anywhere, with EPSG:25832 easting/northing inside Denmark."""

    results: list[dict[str, Any]]
    provenance: dict[str, Any]


class StreetViewResult(Result):
    """view_street_view: a cached view of the target and the panorama it came from; date and
    copyright are as the provider gives them."""

    image: str
    pano_id: str
    camera: dict[str, Any]
    distance_m: float
    heading_deg: float
    pitch_deg: float
    source: str
    terms: str


class SkraafotoView(Result):
    """view_skraafoto: a cached crop of one oblique or nadir image round the point."""

    image: str
    direction: str
    datetime: Any
    window_px: list[Any]
    overview: Any
    note: str


class SiteOverview(Result):
    """site_overview: bbr is null where the address has no BBR building; maps.basis and
    maps.ortho are left out where they can't be fetched, and units where BBR has none."""

    address: dict[str, Any]
    bbr: dict[str, Any] | None
    bbox: list[float]
    maps: dict[str, Any]
    outlines: list[dict[str, Any]]
    skraafoto: Any
    attribution: Any


class ElementPhotos(Result):
    """photos_of_element: photos is empty where no oblique sees the face."""

    element_id: str
    wall_id: str
    point_map: list[float]
    facing_deg: float
    photos: list[dict[str, Any]]


class SitePlanning(Result):
    """site_planning: either list is empty where no adopted plan contains the point."""

    local_plans: list[dict[str, Any]]
    municipal_frameworks: list[dict[str, Any]]
    provenance: dict[str, Any]


class BuildingHeights(Result):
    """building_heights: eave_z, ridge_z, roof_top_z, pitch_deg and roof_suggestion are null
    where the scan gives no roof; read warnings."""

    geodanmark_id: str
    ring: list[list[float]]
    ground_z: float
    party_edges: list[Any]
    eave_z: float | None
    ridge_z: float | None
    roof_top_z: float | None
    pitch_deg: float | None
    roof_form: str
    roof_suggestion: dict[str, Any] | None
    warnings: list[Any]
    profile: dict[str, Any]
    files: dict[str, str]
    provenance: dict[str, Any]


class DhmTower(Result):
    """tower_from_dhm: ground_z and height_m are null where the terrain has no cell under the
    top; with project_id, model gives the bands in the project's millimetres."""

    top_z: float
    seed: list[float]
    bands: list[dict[str, Any]]
    base_z: float
    stopped: str
    ground_z: float | None
    height_m: float | None
    provenance: dict[str, Any]
    attribution: Any
    note: str


class DhmCourtyards(Result):
    """courtyard_from_dhm: courtyards is empty where none is open to the ground; with
    project_id, model gives them in the project's millimetres."""

    geodanmark_id: str
    courtyards: list[dict[str, Any]]
    provenance: dict[str, Any]
    attribution: Any


class DhmWingRoofs(Result):
    """wing_roofs_from_dhm: per wing, building_heights' fields (the roof heights null where
    the scan finds no roof) and, with project_id, model in millimetres."""

    wings: list[dict[str, Any]]
    provenance: dict[str, Any]
    attribution: Any


class InventoryStatusResult(Result):
    """inventory_status: regional run status, snapshot timestamps, counts and missing-field audit."""

    run_id: str | None
    preset_id: str
    state: str
    complete: bool
    status_banner: str
    total_unique_buildings: int
    address_complete_buildings: int
    unresolved_buildings: int


class InventorySearchResult(Result):
    """inventory_search: bounded paginated building rows with linked entrances and warnings."""

    run_id: str | None
    complete: bool
    total: int
    buildings: list[dict[str, Any]]
    next_cursor: str | None
    warnings: list[Any]


class ArchiveCandidatesResult(Result):
    """archive_candidates: bounded paginated local archive candidates without PDF bytes or secrets."""

    total: int
    candidates: list[dict[str, Any]]
    next_cursor: str | None
    warnings: list[Any]


class ArchivePagesResult(Result):
    """archive_pages: bounded paginated reviewed drawing pages (correspondence hidden by default)."""

    acquisition_id: str
    sha256: str
    review_status: str
    total: int
    pages: list[dict[str, Any]]
    next_cursor: str | None
    warnings: list[Any]


class ArchiveAttachResult(Result):
    """archive_attach: reviewed archive PDF or selected drawing page attached to a project."""

    dry_run: bool
    valid: bool
    candidate_id: str
    acquisition_id: str
    project_id: str
    revision: int
    reference_id: str | None
    sha256: str | None
    page_index: int | None
    derivative_id: str | None
    duplicate: bool
    warnings: list[Any]


class CloudRemotesResult(Result):
    """cloud_list_remotes: configured Dropbox, Google Drive, S3 and Nextcloud remotes (no secrets)."""

    providers: list[dict[str, Any]]
    remotes: list[dict[str, Any]]


class CloudBrowseResult(Result):
    """cloud_browse: one bounded folder listing from a configured cloud remote."""

    remote: str
    provider: str
    path: str
    entries: list[dict[str, Any]]
    next_cursor: str | None


class CloudPullResult(Result):
    """cloud_pull_reference: cloud file downloaded, SHA-256 verified and attached as a reference."""

    dry_run: bool
    valid: bool
    project_id: str
    revision: int
    remote: str
    provider: str
    remote_path: str
    reference_id: str | None
    sha256: str
    size: int
    note: str
    duplicate: bool


class CloudPushResult(Result):
    """cloud_push_project: project JSON, latest build or proposal package uploaded to cloud storage."""

    dry_run: bool
    project_id: str
    revision: int
    remote: str
    include: str
    warnings: list[str]
    uploads: list[dict[str, Any]]
