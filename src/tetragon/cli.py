"""Tetragon command line. stdout is machine-readable JSON; errors go to stderr."""

import argparse
import getpass
import json
import os
import stat
import sys
import tempfile
from pathlib import Path

from tetragon.config import Settings
from tetragon.models import Project
from tetragon.service import Tetragon


def parser():
    p = argparse.ArgumentParser(
        prog="tetragon", description="Precise FreeCAD BIM and Danish site data"
    )
    p.add_argument("--workspace", type=Path)
    p.add_argument("--source-root", type=Path, action="append", default=[])
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("doctor", help="Check runtime and key presence")
    sub.add_parser("serve", help="Run the MCP stdio server")
    sub.add_parser("schema", help="Print the v1 project JSON schema")
    c = sub.add_parser("families", help="List parametric family presets")
    c.add_argument(
        "--all", action="store_true", help="Built-in presets and the workspace's custom families"
    )
    c = sub.add_parser(
        "family-schema",
        help="Form field specs for an element kind's parameters (all kinds if none)",
    )
    c.add_argument("kind", nargs="?")
    c = sub.add_parser("save-family", help="Save a custom family; updating requires --revision")
    c.add_argument("file", type=Path, help="Family JSON: id, name, kind, parameters")
    c.add_argument("--revision", type=int)
    c = sub.add_parser("instantiate-family", help="Expand a family into an element record")
    c.add_argument("family_id")
    c.add_argument("--parameters", type=Path, help="JSON object of instance parameters")
    c.add_argument(
        "--validate",
        action="store_true",
        help="Also return {valid, errors[loc, msg]}; missing placement gets neutral stand-ins",
    )
    c = sub.add_parser("family", help="One family: resolved parameters, lineage, children, usage")
    c.add_argument("family_id")
    c = sub.add_parser("family-history", help="Every revision of a custom family, newest first")
    c.add_argument("family_id")
    c = sub.add_parser("restore-family", help="Save an earlier family revision as the newest")
    c.add_argument("family_id")
    c.add_argument("from_revision", type=int)
    c.add_argument("--revision", type=int, required=True, help="The family's current revision")
    c = sub.add_parser("family-usage", help="Family instances across the workspace's projects")
    c.add_argument("--family")
    c.add_argument("--project")
    c = sub.add_parser(
        "repeated-elements", help="Elements sharing one type: candidates for a saved family"
    )
    c.add_argument("--project")
    c.add_argument("--kind", action="append")
    c.add_argument("--min-count", type=int, default=2)
    c.add_argument("--ignore", action="append", default=[], help="Leave a parameter per instance")
    c.add_argument("--limit", type=int, default=20)
    c = sub.add_parser(
        "family-from-element", help="Save a project element's type as a library family"
    )
    c.add_argument("id")
    c.add_argument("element_id")
    c.add_argument("family_id")
    c.add_argument("--name", required=True)
    c.add_argument("--extends")
    c.add_argument("--description", default="")
    c.add_argument("--tag", action="append", default=[])
    c.add_argument("--revision", type=int, help="Updating a saved family needs its revision")
    c = sub.add_parser("place-family", help="Place family instances in one revision-checked batch")
    c.add_argument("id")
    c.add_argument("family_id")
    c.add_argument("file", type=Path, help="JSON list of instances: id, storey and placement")
    c.add_argument("--revision", type=int, required=True)
    c.add_argument("--replace", action="store_true")
    c = sub.add_parser("link-family", help="Make existing elements instances of a family")
    c.add_argument("id")
    c.add_argument("family_id")
    c.add_argument("element_ids", nargs="+")
    c.add_argument("--revision", type=int, required=True)
    c = sub.add_parser(
        "roof-over-walls", help="Revit's Roof by Footprint with Pick Walls: a roof over walls"
    )
    c.add_argument("id")
    c.add_argument("wall_ids", nargs="+")
    c.add_argument("--revision", type=int, required=True)
    c.add_argument("--pitch", type=float, default=35.0, help="Degrees; 0 for a flat roof")
    c.add_argument("--overhang", type=float, default=400.0, help="mm past the walls' faces")
    c.add_argument("--rafter-cut", choices=("plumb", "two_cut_plumb"), default="two_cut_plumb")
    c.add_argument("--fascia-depth", type=float, default=20.0)
    c.add_argument("--thickness", type=float, default=200.0)
    c.add_argument("--gable", action="append", default=[], help="A wall under a gable end")
    c.add_argument("--roof-id")
    c.add_argument("--no-attach", action="store_true", help="Leave the walls' tops as they are")
    c = sub.add_parser(
        "sweep-along-walls", help="Revit's Wall Sweep: a cornice or sweep along walls' faces"
    )
    c.add_argument("id")
    c.add_argument("wall_ids", nargs="+")
    c.add_argument("--revision", type=int, required=True)
    c.add_argument("--height", type=float, help="mm above the walls' level: its base")
    c.add_argument("--under-roof", help="Its top at this roof's eave foot, instead of --height")
    c.add_argument("--family", help="A sweep or cornice family, e.g. masonry-cornice")
    c.add_argument("--profile", type=json.loads, help="JSON [[x, y], ...], x out from the face")
    c.add_argument("--kind", choices=("cornice", "sweep"), default="cornice")
    c.add_argument("--sweep-id")
    c = sub.add_parser(
        "attach-walls", help="Revit's Attach Top/Base: walls capped by a roof, floor or sweep"
    )
    c.add_argument("id")
    c.add_argument("target_id")
    c.add_argument("wall_ids", nargs="+")
    c.add_argument("--revision", type=int, required=True)
    c.add_argument("--detach", action="store_true", help="Detach Top/Base instead")
    c.add_argument("--base", action="store_true", help="Attach (or detach) the walls' bases")
    c = sub.add_parser("add-dormers", help="Dormers on a roof, their fronts at plan points")
    c.add_argument("id")
    c.add_argument("roof_id")
    c.add_argument("points", type=json.loads, help="JSON [[x, y], ...] in mm")
    c.add_argument("--revision", type=int, required=True)
    c.add_argument("--width", type=float)
    c.add_argument("--front-height", type=float)
    c.add_argument("--roof-type", choices=("gable", "hip", "shed", "flat"))
    c.add_argument("--no-window", action="store_true")
    c.add_argument("--window-width", type=float)
    c.add_argument("--window-height", type=float)
    c = sub.add_parser(
        "set-phase", help="Revit's Phase Created / Demolished: existing or new work, demolished"
    )
    c.add_argument("id")
    c.add_argument("element_ids", nargs="+")
    c.add_argument("--revision", type=int, required=True)
    c.add_argument("--created", choices=("existing", "new"))
    c.add_argument("--demolished", choices=("none", "new"))
    c = sub.add_parser(
        "demolish", help="Revit's Demolish: existing elements demolished, with what they host"
    )
    c.add_argument("id")
    c.add_argument("element_ids", nargs="+")
    c.add_argument("--revision", type=int, required=True)
    c = sub.add_parser("revision", help="Revit's Sheet Issues/Revisions: add or change one")
    c.add_argument("id")
    c.add_argument("revision_id")
    c.add_argument("number", help="as it reads on sheets: P01, A")
    c.add_argument("--date", default="")
    c.add_argument("--description", default="")
    c.add_argument("--issued", action="store_true")
    c.add_argument("--revision", type=int, required=True)
    c = sub.add_parser(
        "option-set", help="Revit's design options: add or change an option set (id:name ...)"
    )
    c.add_argument("id")
    c.add_argument("set_id")
    c.add_argument("name")
    c.add_argument("options", nargs="+", help="each option as id:name")
    c.add_argument("--primary")
    c.add_argument("--revision", type=int, required=True)
    c = sub.add_parser(
        "design-option", help="Revit's Add to Set: elements into a design option (--main: back)"
    )
    c.add_argument("id")
    c.add_argument("element_ids", nargs="+")
    c.add_argument("--option")
    c.add_argument("--main", action="store_true")
    c.add_argument("--revision", type=int, required=True)
    for name, target, what in (
        ("make-primary", "option_id", "Revit's Make Primary: the option its set's primary"),
        ("accept-primary", "set_id", "Revit's Accept Primary: the primary joins the main model"),
        ("delete-option", "option_id", "Revit's Delete: a design option and its elements"),
    ):
        c = sub.add_parser(name, help=what)
        c.add_argument("id")
        c.add_argument(target)
        c.add_argument("--revision", type=int, required=True)
    c = sub.add_parser("wall-join", help="Revit's Wall Joins at a corner of two walls")
    c.add_argument("id")
    c.add_argument("wall_id")
    c.add_argument("other_wall_id")
    c.add_argument("join", choices=("miter", "butt", "none", "auto"))
    c.add_argument("--revision", type=int, required=True)
    c.add_argument("--butting", help="With butt: the wall that stops at the other's face")
    c = sub.add_parser(
        "update-family-instances", help="Move instances to their family's current revision"
    )
    c.add_argument("id")
    c.add_argument("family_id")
    c.add_argument("--element", action="append", help="Only these instances")
    c.add_argument("--revision", type=int, required=True)
    c.add_argument("--dry-run", action="store_true")
    sub.add_parser("list", help="List workspace projects")
    c = sub.add_parser("create")
    c.add_argument("id")
    c.add_argument("--name", required=True)
    c.add_argument("--address", default="")
    c = sub.add_parser("inspect")
    c.add_argument("id")
    c = sub.add_parser("lint", help="Fast pure-Python pre-build health check (MCP lint_project)")
    c.add_argument("id")
    c.add_argument(
        "--check",
        dest="checks",
        action="append",
        help="Run only named checks (layout, evidence, openings, rainwater, families, sheets, build, audit)",
    )
    c = sub.add_parser(
        "elements", help="Element records matching filters, a page at a time (MCP get_elements)"
    )
    c.add_argument("id")
    c.add_argument("--ids", nargs="+")
    c.add_argument("--kind", dest="kinds", action="append")
    c.add_argument("--storey")
    c.add_argument("--host")
    c.add_argument("--family")
    c.add_argument("--phase", choices=["existing", "new", "demolished"])
    c.add_argument("--design-option", help='An option id, or "" for the main model')
    c.add_argument("--same-type-as")
    c.add_argument(
        "--within", type=float, nargs=4, metavar=("MIN_X", "MIN_Y", "MAX_X", "MAX_Y"),
        help="Plan box in local mm",
    )  # fmt: skip
    c.add_argument("--fields", nargs="+")
    c.add_argument("--cursor")
    c.add_argument("--limit", type=int, default=100)
    c = sub.add_parser(
        "project", help="Print a validated project exactly as the FreeCAD worker receives it"
    )
    c.add_argument("id")
    c = sub.add_parser(
        "sources",
        help="Audit hashed references, calibration and retained registry/imagery coverage",
    )
    c.add_argument("id")
    c = sub.add_parser(
        "measure-reference",
        help="Measure a calibrated plan or explicit photo plane; input is Measurement JSON",
    )
    c.add_argument("id")
    c.add_argument("reference_id")
    c.add_argument("file", type=Path)
    c = sub.add_parser(
        "import-skraafoto-preview", help="Import a catalogue-selected preview and provenance"
    )
    c.add_argument("id")
    c.add_argument("catalogue_reference_id")
    c.add_argument("item_id")
    c.add_argument("--revision", type=int, required=True)
    c = sub.add_parser("schedules", help="The schedules a project has (MCP list_schedules)")
    c.add_argument("id")
    c.add_argument("--phase", choices=["new", "existing"], default="new")
    c.add_argument("--option", action="append", default=[], metavar="SET=OPTION")
    c = sub.add_parser(
        "schedule", help="One schedule as a table, or CSV with --csv (MCP get_schedule)"
    )
    c.add_argument("id")
    c.add_argument("kind")
    c.add_argument("--types", action="store_true", help="A row per type (Itemize off)")
    c.add_argument("--csv", action="store_true", help="Print the CSV itself")
    c.add_argument("--phase", choices=["new", "existing"], default="new")
    c.add_argument("--option", action="append", default=[], metavar="SET=OPTION")
    c.add_argument("--cursor")
    c.add_argument("--limit", type=int, default=1000)
    c = sub.add_parser("validate")
    c.add_argument("file", type=Path)
    c = sub.add_parser("load", help="Import a project JSON; updating requires --revision")
    c.add_argument("file", type=Path)
    c.add_argument("--revision", type=int)
    c = sub.add_parser(
        "validate-element", help="Check one element record: {valid, errors[loc, msg]}"
    )
    c.add_argument("file", type=Path, help="Element JSON; missing placement gets stand-ins")
    c = sub.add_parser(
        "apply",
        help="Atomically upsert elements (wall, window, door, slab, roof, sweep, cornice, gutter, "
        "balcony, stair, dormer), storeys and drawings, remove elements, drawings and sheets, "
        "set notes; needs --revision",
    )
    c.add_argument("id")
    c.add_argument(
        "file", type=Path, help="Batch JSON: elements, remove_elements, remove_drawings, notes"
    )
    c.add_argument("--revision", type=int, required=True)
    c = sub.add_parser(
        "annotate",
        help="Upsert a view's annotations (notes, dimensions, levels, party lines, ...) and "
        "remove others, as MCP's apply_drawing_annotations; needs --revision",
    )
    c.add_argument("id")
    c.add_argument("drawing_id")
    c.add_argument(
        "file", type=Path, nargs="?", help="JSON list of annotation records (none: only removes)"
    )
    c.add_argument("--revision", type=int, required=True)
    c.add_argument("--remove", action="append", default=[], help="An annotation ID to remove")
    c = sub.add_parser(
        "restore", help="Save an earlier revision of a project as its newest; needs --revision"
    )
    c.add_argument("id")
    c.add_argument("from_revision", type=int)
    c.add_argument("--revision", type=int, required=True, help="The project's current revision")
    c = sub.add_parser("revisions", help="A project's revisions, newest first (MCP list_revisions)")
    c.add_argument("id")
    c.add_argument("--cursor")
    c.add_argument("--limit", type=int, default=20)
    c = sub.add_parser(
        "diff", help="What changed between two revisions; TO defaults to the current one"
    )
    c.add_argument("id")
    c.add_argument("from_revision", type=int)
    c.add_argument("to_revision", type=int, nargs="?")
    c.add_argument("--records", action="store_true", help="Each changed field before and after")
    c = sub.add_parser(
        "rainwater",
        help="A roof's gutter runs, outlets and downpipes to the ground (add_roof_rainwater)",
    )
    c.add_argument("id")
    c.add_argument("roof_id")
    c.add_argument("--revision", type=int, required=True)
    c.add_argument("--eaves", nargs="+", help="Hang gutters along these eaves only")
    c.add_argument(
        "--outlet",
        action="append",
        default=[],
        metavar="EAVE=OFFSET[,OFFSET...]",
        help="The outlets of the run along EAVE, in mm along it (repeatable)",
    )
    c.add_argument("--family", help="The runs' gutter family; default half-round-gutter")
    c.add_argument("--no-downpipes", action="store_true", help="Hang the gutter runs alone")
    c.add_argument("--diameter-mm", type=float, default=90)
    c.add_argument("--wall-mm", type=float, default=2)
    c.add_argument("--terrain-mm", type=float, help="Absolute local terrain; default wall foot")
    c.add_argument("--drain-mm", type=float, default=12000)
    c.add_argument("--replace", action="store_true", help="Regenerate the roof's rainwater")
    c = sub.add_parser("build")
    c.add_argument("id")
    c.add_argument(
        "--formats",
        nargs="+",
        choices=["fcstd", "step", "svg", "ifc", "pdf", "dxf", "mesh"],
        default=["fcstd", "step", "svg"],
    )
    c.add_argument(
        "--option", action="append", default=[], metavar="SET=OPTION",
        help="build this design option of a set instead of its primary (repeatable)",
    )  # fmt: skip
    c = sub.add_parser("render", help="Render an immutable mesh build using Blender Cycles")
    c.add_argument("id")
    c.add_argument("build_id")
    c.add_argument(
        "--view", choices=["garden", "street", "detail", "axonometric"], default="garden"
    )
    c.add_argument(
        "--context", choices=["studio", "garden", "street", "courtyard"], default="studio"
    )
    c.add_argument("--width", type=int, default=1600)
    c.add_argument("--height", type=int, default=1000)
    c.add_argument("--samples", type=int, default=64)
    c.add_argument("--asset-pack")
    c.add_argument("--environment-rotation-deg", type=float, default=0)
    c.add_argument("--environment-strength", type=float, default=1)
    c.add_argument("--exposure", type=float)
    c.add_argument("--tone-mapping", choices=["agx", "neutral"], default="agx")
    c.add_argument("--terrain-elevation-m", type=float)
    c.add_argument("--balcony-staging", action="store_true")
    c.add_argument("--photoreal", action="store_true")
    c.add_argument(
        "--site-reference",
        action="store_true",
        help="Orthophoto ground and neighbours from prepare_site_reference's bundle",
    )
    c.add_argument("--film-grain", type=float, default=0.0)
    c.add_argument("--aerial-haze", type=float, default=0.0)
    c.add_argument("--white-balance-kelvin", type=float)
    c.add_argument("--camera-azimuth-deg", type=float)
    c.add_argument("--camera-height-m", type=float)
    c = sub.add_parser("audit", help="Run native FreeCAD B-Rep clash & geometry QA on a build")
    c.add_argument("id")
    c.add_argument("--build-id")
    c.add_argument("--storey", default="all")
    c.add_argument("--jobs", type=int, default=4)
    c.add_argument("--no-reuse", action="store_true")
    c.add_argument("--rooms", action="store_true")
    c = sub.add_parser(
        "package",
        help="A proposal package: model, IFC, drawing set, schedules and a manifest, zipped",
    )
    c.add_argument("id")
    c.add_argument("--no-sheets", action="store_true", help="don't add the standard views")
    c.add_argument("--scale", type=int, help="the views' scale (default: the smallest that fits)")
    c.add_argument("--paper", choices=["A4", "A3", "A2", "A1"], default="A3")
    c.add_argument("--render", action="store_true", help="also render in Blender Cycles")
    c.add_argument(
        "--option", action="append", default=[], metavar="SET=OPTION",
        help="package this design option of a set instead of its primary (repeatable)",
    )  # fmt: skip
    c = sub.add_parser(
        "site-reference",
        help="Build model-aligned orthophoto ground and GeoDanmark 3D neighbours for photoreal renders",
    )
    c.add_argument("id")
    c.add_argument("--fetch-live", action="store_true")
    c.add_argument(
        "--context-radius", type=float, metavar="M",
        help="neighbours out to this many metres (30-600), fetched live in tiles; default 130",
    )  # fmt: skip
    sub.add_parser("looks", help="List the named render looks (render option look)")
    c = sub.add_parser(
        "shots", help="Plan facade camera shots, solved sun and cover recommendation"
    )
    c.add_argument("id")
    c.add_argument("--build", dest="build_id", help="Plan against this build's snapshot and mesh")
    c.add_argument("--look", default="summer-golden", help="Named look to solve the sun for")
    c.add_argument("--facade", help="Wall ID of the facade to frame")
    c.add_argument(
        "--shot",
        dest="shots",
        action="append",
        choices=["street_eye", "elevation", "aerial_oblique"],
        help="Shot(s) to solve (default: all three)",
    )
    c = sub.add_parser(
        "render-look", help="Render a mesh build with a named look, solved shot and quality preset"
    )
    c.add_argument("id")
    c.add_argument("build_id")
    c.add_argument("--look", required=True, help="Named look (e.g. summer-golden, blue-hour)")
    c.add_argument(
        "--shot",
        choices=["street_eye", "elevation", "aerial_oblique"],
        default="street_eye",
    )
    c.add_argument("--facade", help="Wall ID of the facade to frame")
    c.add_argument("--quality", choices=["preview", "final", "hero"], default="preview")
    c.add_argument(
        "--site-reference",
        action="store_true",
        help="Orthophoto ground and neighbours from prepare_site_reference's bundle",
    )
    c.add_argument("--gates", choices=["report", "off"], default="report")
    c.add_argument("--overrides", type=Path, help="Optional JSON file of RenderOptions overrides")
    c = sub.add_parser("render-series", help="Render several shots of one scene in one Blender run")
    c.add_argument("id")
    c.add_argument("build_id")
    c.add_argument("--options", type=Path, help="RenderOptions JSON file: the scene")
    c.add_argument(
        "--shots", type=Path, required=True,
        help="JSON list of shots: each the camera, light and tone options it changes",
    )  # fmt: skip
    c.add_argument("--exposure-lock", choices=["none", "series"], default="none")
    c.add_argument("--video-fps", type=int)
    c = sub.add_parser(
        "render-timelapse", help="Render a timelapse of the sun from one camera, with its video"
    )
    c.add_argument("id")
    c.add_argument("build_id")
    c.add_argument("--options", type=Path, help="RenderOptions JSON file: scene and camera")
    c.add_argument("--from", dest="start", required=True, help="ISO time with its UTC offset")
    c.add_argument("--to", dest="end", required=True, help="ISO time with its UTC offset")
    c.add_argument("--step", type=int, default=10, help="minutes between frames")
    c.add_argument("--fps", type=int, default=12)
    c = sub.add_parser(
        "render-gates", help="Check a render's measured look against a look-gate profile"
    )
    c.add_argument("id")
    c.add_argument("render_id")
    c.add_argument(
        "--profile",
        choices=["daylight_street", "aerial_oblique", "overcast", "blue_hour", "interior"],
    )
    c = sub.add_parser("import-render-assets", help="Import an immutable local HDRI/PBR asset pack")
    c.add_argument("file", type=Path, help="AssetPack JSON; source files must be in allowed roots")
    c = sub.add_parser("reference")
    c.add_argument("--note", default="")
    c.add_argument("id")
    c.add_argument("file", type=Path)
    c.add_argument("--kind", choices=["plan", "image", "regulation", "survey"], required=True)
    c.add_argument("--revision", type=int, required=True)
    c = sub.add_parser("address")
    c.add_argument("prefix")
    c.add_argument("--limit", type=int, default=20)
    c = sub.add_parser("bind-address")
    c.add_argument("id")
    c.add_argument("dar_id")
    c.add_argument("--revision", type=int, required=True)
    c = sub.add_parser("bbr")
    c.add_argument("bbr_id")
    c = sub.add_parser("skraafoto")
    c.add_argument("bbox", type=float, nargs=4)
    c.add_argument("--collection")
    c.add_argument("--limit", type=int, default=20)
    c = sub.add_parser(
        "site", help="Address, BBR facts, maps, GeoDanmark outlines and Skråfoto photo choices"
    )
    c.add_argument("dar_id")
    c.add_argument("--radius", type=float, default=60, help="Half-width of the map in metres")
    c = sub.add_parser(
        "skraafoto-view", help="Skråfoto crop centred on a ground point; JPEG in the cache"
    )
    c.add_argument("collection")
    c.add_argument("item_id")
    c.add_argument("--easting", type=float, required=True)
    c.add_argument("--northing", type=float, required=True)
    c.add_argument("--height", type=float, help="DVR90 metres; default roof height or 10")
    c.add_argument("--size-m", type=float, default=60)
    c.add_argument("--max-px", type=int, default=1280)
    c = sub.add_parser(
        "outline-project", help="Create an estimated project from the address building outline"
    )
    c.add_argument("dar_id")
    c.add_argument("project_id")
    c.add_argument("--name", required=True)
    c.add_argument(
        "--storeys",
        type=int,
        help="Default: BBR byg054AntalEtager; where BBR has none, with --heights, "
        "the DHM eave at about 3 m a storey",
    )
    c.add_argument(
        "--storey-height-mm",
        type=float,
        help="Default: the DHM eave height over the storeys with --heights, else 2800",
    )
    c.add_argument("--wall-mm", type=float, default=360)
    c.add_argument(
        "--heights",
        action="store_true",
        help="Measure the building in Danmarks Højdemodel: DVR90 ground, storey height, "
        "party walls",
    )
    c.add_argument(
        "--grid-axes",
        action="store_true",
        help="Keep the local axes on the map grid; by default they run square to the main "
        "walls (Revit's Project North), so plans stand square and elevations face the facades",
    )
    c.add_argument(
        "--party-lines",
        action="store_true",
        help="Wall in provisional party lines (lejlighedsskel) by the units' areas in BBR, for a "
        "building with one wing; estimates, to replace from a floor plan",
    )
    c = sub.add_parser(
        "parcels", help="Cadastral parcels (matrikel) around an address or a project's site"
    )
    c.add_argument("dar_id", nargs="?", help="DAR address ID; default the project's address")
    c.add_argument("--project", help="Also give the rings in this project's local mm")
    c.add_argument("--radius", type=float, default=60)
    c = sub.add_parser(
        "planning", help="The local plans and municipal plan areas at an address (Plandata.dk)"
    )
    c.add_argument("dar_id", nargs="?", help="DAR address ID; default the project's address")
    c.add_argument("--project", help="Use this project's address")
    c = sub.add_parser(
        "street-view",
        help="Google Street View toward a point (reference only; needs a google_maps key)",
    )
    c.add_argument("--easting", type=float, required=True, help="Target, EPSG:25832")
    c.add_argument("--northing", type=float, required=True)
    c.add_argument("--height", type=float, default=6.0, help="Target metres above the street")
    c.add_argument("--from-easting", type=float, help="Look for a panorama here instead")
    c.add_argument("--from-northing", type=float)
    c.add_argument("--radius", type=int, default=50, help="Panorama search radius in metres")
    c.add_argument("--fov", type=float, default=60.0)
    c.add_argument("--size-px", type=int, default=640)
    c = sub.add_parser("geocode", help="Google geocoding, for places DAR doesn't cover")
    c.add_argument("address")
    c.add_argument("--region", help="Two-letter country code bias")
    c = sub.add_parser(
        "heights",
        help="DHM ground, eave and ridge heights, roof pitch and party walls of a building",
    )
    c.add_argument("dar_id", nargs="?", help="DAR address ID; or give --easting and --northing")
    c.add_argument("--easting", type=float)
    c.add_argument("--northing", type=float)
    c = sub.add_parser(
        "configure-key", help="Secure terminal prompt; keys saved outside workspace with mode 0600"
    )
    c.add_argument("provider", choices=["datafordeler", "dataforsyningen", "google_maps"])
    c.add_argument("--from-file", type=Path)
    c = sub.add_parser("inventory", help="Regional Danish building inventory (BBR + DAR)")
    inv_sub = c.add_subparsers(dest="inventory_command", required=True)
    ic = inv_sub.add_parser("sync", help="Run or resume a snapshot-pinned regional inventory")
    ic.add_argument("--preset", default="greater-copenhagen-1850-1970")
    ic.add_argument("--run-id")
    ic.add_argument("--snapshot-utc")
    ic.add_argument("--municipalities", help="Comma-separated 4-digit municipality codes")
    ic.add_argument("--extract-dir", type=Path, help="Offline BBR/DAR bulk extract directory")
    ic.add_argument(
        "--page-size", type=int, default=1000, help="Rows per request, 1-1000 (default: 1000)"
    )
    ic = inv_sub.add_parser("status", help="Inspect counts, audit and partition status of a run")
    ic.add_argument("run_id", nargs="?")
    ic = inv_sub.add_parser("export", help="Export inventory tables as CSV + run.json or XLSX")
    ic.add_argument("run_id")
    ic.add_argument("--format", choices=["csv", "xlsx"], default="csv")
    ic.add_argument("--output", type=Path)

    c = sub.add_parser("archive", help="Municipal building drawing archives and page review")
    arc_sub = c.add_subparsers(dest="archive_command", required=True)
    ac = arc_sub.add_parser("plan", help="Resolve municipal archive route, entrances and status")
    ac.add_argument("--building-id", required=True)
    ac.add_argument("--municipality")
    ac.add_argument("--address")
    ac.add_argument("--parcel-id")
    ac = arc_sub.add_parser(
        "open", help="Show verified search instructions and optionally open official portal locally"
    )
    ac.add_argument("--building-id", required=True)
    ac.add_argument("--municipality")
    ac.add_argument("--address")
    ac.add_argument("--no-browser", action="store_true")
    ac = arc_sub.add_parser(
        "intake", help="Stage a locally downloaded municipal PDF under an allowed source root"
    )
    ac.add_argument("file", type=Path)
    ac.add_argument("--building-id", required=True)
    ac.add_argument("--municipality", required=True)
    ac.add_argument("--case-id", default="")
    ac.add_argument("--case-title", default="")
    ac.add_argument("--document-title", default="")
    ac.add_argument("--document-date")
    ac.add_argument("--landing-url")
    ac.add_argument("--cadastral-id")
    ac.add_argument("--address", default="")
    ac.add_argument("--dry-run", action="store_true")
    ac = arc_sub.add_parser("review", help="Classify pages of a staged archive job or acquisition")
    ac.add_argument("job_id")
    ac.add_argument("--file", type=Path)
    ac.add_argument("--no-previews", action="store_true")
    ac.add_argument("--ocr", action="store_true")
    ac = arc_sub.add_parser("pages", help="List reviewed drawing pages for an acquisition")
    ac.add_argument("acquisition_id")
    ac.add_argument("--category")
    ac.add_argument("--include-correspondence", action="store_true")
    ac = arc_sub.add_parser("attach", help="Attach a reviewed archive job/acquisition or page")
    ac.add_argument("job_id")
    ac.add_argument("--project", required=True)
    ac.add_argument("--expected-revision", type=int, required=True)
    ac.add_argument("--page", type=int)
    ac.add_argument("--rotation", type=int, choices=[0, 90, 180, 270], default=0)
    ac.add_argument("--note", default="")
    ac.add_argument("--dry-run", action="store_true")
    arc_sub.add_parser(
        "coverage", help="Print the municipal manual/assisted/batch permission matrix"
    )

    c = sub.add_parser("cloud", help="Cloud storage remotes (Dropbox, Google Drive, S3, Nextcloud)")
    cld_sub = c.add_subparsers(dest="cloud_command", required=True)
    cld_sub.add_parser("providers", help="List supported cloud providers and their config fields")
    cld_sub.add_parser("list", help="List configured cloud remotes (non-secret)")
    cc = cld_sub.add_parser(
        "add", help="Configure a Dropbox, Google Drive, S3 or Nextcloud remote (0600 credentials)"
    )
    cc.add_argument("name", help="Remote name (lowercase letters, digits, _ or -)")
    cc.add_argument("--provider", required=True, choices=["dropbox", "gdrive", "s3", "nextcloud"])
    cc.add_argument("--root-path", help="Dropbox or Nextcloud base folder")
    cc.add_argument("--folder-id", help="Google Drive root folder ID (default: root)")
    cc.add_argument("--drive-id", help="Google Drive Shared Drive ID (optional)")
    cc.add_argument("--bucket", help="S3 bucket name")
    cc.add_argument(
        "--region",
        default=None,
        help="S3 region, e.g. eu-north-1 (needed for AWS; left out with --endpoint)",
    )
    cc.add_argument("--endpoint", help="Custom HTTPS S3 endpoint (R2, MinIO, B2, Hetzner, Wasabi)")
    cc.add_argument("--prefix", help="S3 key prefix")
    cc.add_argument("--path-style", action="store_true", help="Force path-style S3 URLs")
    cc.add_argument("--url", help="Nextcloud HTTPS server URL")
    cc.add_argument(
        "--secret-file",
        type=Path,
        help="Private 0600 JSON file containing provider credentials",
    )
    cc.add_argument(
        "--secret-stdin",
        action="store_true",
        help="Read credential JSON from stdin (never pass secrets in argv)",
    )
    cc = cld_sub.add_parser("remove", help="Remove a configured cloud remote and its credentials")
    cc.add_argument("name")
    cc = cld_sub.add_parser("test", help="Test connectivity and auth for a cloud remote")
    cc.add_argument("name")
    cc = cld_sub.add_parser("ls", help="List folders and files in a cloud remote")
    cc.add_argument("remote")
    cc.add_argument("path", nargs="?", default="")
    cc.add_argument("--limit", type=int, default=100)
    cc.add_argument("--cursor")
    cc = cld_sub.add_parser(
        "pull", help="Download a cloud file into a project reference or workspace folder"
    )
    cc.add_argument("remote")
    cc.add_argument("remote_path")
    cc.add_argument("--project", help="Attach directly as a hashed project reference")
    cc.add_argument("--expected-revision", type=int)
    cc.add_argument(
        "--kind", choices=["auto", "plan", "image", "regulation", "survey"], default="auto"
    )
    cc.add_argument("--note", default="")
    cc.add_argument("--to", type=Path, help="Workspace directory to save the file into")
    cc.add_argument("--dry-run", action="store_true")
    cc = cld_sub.add_parser(
        "push", help="Upload a project file, latest build, or proposal package to a cloud remote"
    )
    cc.add_argument("project_id")
    cc.add_argument("remote")
    cc.add_argument("--prefix", default="")
    cc.add_argument("--include", choices=["project", "latest-build", "package"], default="package")
    cc.add_argument("--dry-run", action="store_true")

    c = sub.add_parser("mcp-config", help="Print a client configuration without keys")
    c = sub.add_parser("tools", help="The MCP tools by toolset; run any of them with call")
    c.add_argument("--toolset", help="Only this toolset's tools")
    c = sub.add_parser(
        "call", help="Run any MCP tool: call TOOL '{\"argument\": value}' (- reads stdin)"
    )
    c.add_argument("tool")
    c.add_argument("arguments", nargs="?", default="{}", help="A JSON object, or - for stdin")
    return p


# Tools that start a background job: from the CLI, `call` waits for it (tetragon.jobs).
JOB_TOOLS = ("start_job", "run_address_to_package")
JOB_POLL_S = 0.5


class ToolCallError(Exception):
    """A tool call that failed, with the error the MCP server gives: {code, message, hint,
    details}."""

    def __init__(self, info: dict):
        super().__init__(info.get("message", "The tool failed"))
        self.info = info


def call_tool(service, tool: str, text: str):
    """Any MCP tool, run in this process through the MCP server itself (every toolset loaded),
    so the CLI has every tool the server has, with the same validation and errors. Returns the
    tool's result: its JSON, its text, or its content blocks (an image's are base64)."""
    import asyncio

    from mcp.types import CallToolResult, TextContent

    from tetragon.server import create_server

    arguments = json.loads(sys.stdin.read() if text == "-" else text)
    if not isinstance(arguments, dict):
        raise ValueError("A tool's arguments are a JSON object")
    server = create_server(service, toolsets="all")

    def value(result):
        if isinstance(result, CallToolResult):
            if result.isError:
                raise ToolCallError(result.structuredContent or {"message": result.content[0].text})
            content = result.content
        else:
            content = result[0] if isinstance(result, tuple) else result
        content = list(content)
        if len(content) == 1 and isinstance(content[0], TextContent):
            try:
                return json.loads(content[0].text)
            except ValueError:
                return content[0].text
        return [block.model_dump(mode="json", exclude_none=True) for block in content]

    async def run():
        result = value(await server.call_tool(tool, arguments))
        if tool not in JOB_TOOLS or not isinstance(result, dict) or "job_id" not in result:
            return result
        # A job runs in this process, which ends when the command does: wait for it, saying
        # each stage on stderr as it starts, and give its finished record.
        said = 0
        while True:
            record = value(await server.call_tool("get_job", {"job_id": result["job_id"]}))
            for stage in record["stages"][said:]:
                print(f"{record['kind']}: {stage}", file=sys.stderr, flush=True)
            said = len(record["stages"])
            if record["status"] not in ("queued", "running"):
                return record
            await asyncio.sleep(JOB_POLL_S)

    return asyncio.run(run())


def design_choice(options):
    """`--option SET=OPTION` arguments as a design: {set id: option id}, or None."""
    design = {}
    for text in options:
        set_id, sep, option_id = text.partition("=")
        if not sep or not set_id or not option_id:
            raise ValueError(f"--option takes SET=OPTION, not {text!r}")
        design[set_id] = option_id
    return design or None


def _prompt_cloud_secrets(provider: str) -> dict[str, str]:
    """Prompt interactively with getpass so cloud credentials never appear in shell history."""
    if provider == "dropbox":
        token = getpass.getpass("Dropbox access token (leave blank to use refresh token): ").strip()
        if token:
            return {"access_token": token}
        return {
            "refresh_token": getpass.getpass("Dropbox refresh token: ").strip(),
            "app_key": getpass.getpass("Dropbox app key: ").strip(),
            "app_secret": getpass.getpass("Dropbox app secret: ").strip(),
        }
    if provider == "gdrive":
        token = getpass.getpass(
            "Google Drive access token (leave blank to use OAuth refresh token): "
        ).strip()
        if token:
            return {"access_token": token}
        return {
            "refresh_token": getpass.getpass("Google Drive refresh token: ").strip(),
            "client_id": getpass.getpass("Google OAuth client ID: ").strip(),
            "client_secret": getpass.getpass("Google OAuth client secret: ").strip(),
        }
    if provider == "s3":
        key_id = getpass.getpass("S3 access key ID: ").strip()
        secret = getpass.getpass("S3 secret access key: ").strip()
        session = getpass.getpass("S3 session token (optional): ").strip()
        data = {"access_key_id": key_id, "secret_access_key": secret}
        if session:
            data["session_token"] = session
        return data
    if provider == "nextcloud":
        user = input("Nextcloud username: ").strip()
        pwd = getpass.getpass("Nextcloud App Password: ").strip()
        return {"username": user, "password": pwd}
    raise ValueError(f"Unsupported cloud provider: {provider}")


def apply_batch(service, project_id, revision, batch):
    """The CLI form of MCP apply_building_changes, limited to elements, storeys, drawings,
    rooms, sheets, grids, room separators, site trees and plantings and notes, and removals of
    elements, drawings, sheets, grids, room separators, rooms, trees and plantings."""
    from pydantic import TypeAdapter

    from tetragon.models import (
        Drawing,
        Element,
        Grid,
        ModelLine,
        Room,
        RoomSeparator,
        ScopeBox,
        Sheet,
        SitePlanting,
        SiteTree,
        Storey,
        ViewFilter,
    )

    if not isinstance(batch, dict):
        raise ValueError("A batch must be a JSON object")
    known = {
        "elements",
        "storeys",
        "drawings",
        "rooms",
        "sheets",
        "grids",
        "room_separators",
        "remove_elements",
        "remove_drawings",
        "remove_sheets",
        "remove_grids",
        "remove_room_separators",
        "remove_rooms",
        "trees",
        "plantings",
        "view_filters",
        "scope_boxes",
        "remove_scope_boxes",
        "model_lines",
        "remove_model_lines",
        "detail_families",
        "remove_trees",
        "remove_plantings",
    }
    unknown = set(batch) - known - {"notes"}
    if unknown:
        raise ValueError(f"Unknown batch keys: {', '.join(sorted(unknown))}")
    elements = batch.get("elements")
    if elements is not None:
        elements = [
            e.model_dump(mode="json") for e in TypeAdapter(list[Element]).validate_python(elements)
        ]
    storeys = batch.get("storeys")
    if storeys is not None:
        storeys = [
            s.model_dump(mode="json") for s in TypeAdapter(list[Storey]).validate_python(storeys)
        ]
    drawings = batch.get("drawings")
    if drawings is not None:
        drawings = [
            d.model_dump(mode="json") for d in TypeAdapter(list[Drawing]).validate_python(drawings)
        ]
    rooms = batch.get("rooms")
    if rooms is not None:
        rooms = [r.model_dump(mode="json") for r in TypeAdapter(list[Room]).validate_python(rooms)]
    sheets = batch.get("sheets")
    if sheets is not None:
        sheets = [
            s.model_dump(mode="json") for s in TypeAdapter(list[Sheet]).validate_python(sheets)
        ]
    grids = batch.get("grids")
    if grids is not None:
        grids = [g.model_dump(mode="json") for g in TypeAdapter(list[Grid]).validate_python(grids)]
    remove_grids = batch.get("remove_grids")
    if remove_grids is not None and not (
        isinstance(remove_grids, list) and all(isinstance(i, str) for i in remove_grids)
    ):
        raise ValueError("remove_grids must be a list of grid IDs")
    separators = batch.get("room_separators")
    if separators is not None:
        separators = [
            r.model_dump(mode="json")
            for r in TypeAdapter(list[RoomSeparator]).validate_python(separators)
        ]
    remove_separators = batch.get("remove_room_separators")
    if remove_separators is not None and not (
        isinstance(remove_separators, list) and all(isinstance(i, str) for i in remove_separators)
    ):
        raise ValueError("remove_room_separators must be a list of room separator IDs")
    remove_rooms = batch.get("remove_rooms")
    if remove_rooms is not None and not (
        isinstance(remove_rooms, list) and all(isinstance(i, str) for i in remove_rooms)
    ):
        raise ValueError("remove_rooms must be a list of room IDs")
    remove_drawings = batch.get("remove_drawings")
    if remove_drawings is not None and not (
        isinstance(remove_drawings, list) and all(isinstance(i, str) for i in remove_drawings)
    ):
        raise ValueError("remove_drawings must be a list of drawing IDs")
    remove_sheets = batch.get("remove_sheets")
    if remove_sheets is not None and not (
        isinstance(remove_sheets, list) and all(isinstance(i, str) for i in remove_sheets)
    ):
        raise ValueError("remove_sheets must be a list of sheet IDs")
    remove = batch.get("remove_elements")
    if remove is not None and not (
        isinstance(remove, list) and all(isinstance(i, str) for i in remove)
    ):
        raise ValueError("remove_elements must be a list of element IDs")
    site = {}
    if batch.get("view_filters") is not None:
        site["view_filters"] = [f.model_dump(mode="json") for f in
                                TypeAdapter(list[ViewFilter]).validate_python(batch["view_filters"])]  # fmt: skip
    if batch.get("model_lines") is not None:
        site["model_lines"] = [m.model_dump(mode="json") for m in
                               TypeAdapter(list[ModelLine]).validate_python(batch["model_lines"])]  # fmt: skip
    removed = batch.get("remove_model_lines")
    if removed is not None:
        if not (isinstance(removed, list) and all(isinstance(i, str) for i in removed)):
            raise ValueError("remove_model_lines must be a list of model line IDs")
        site["remove_model_lines"] = removed
    if batch.get("detail_families") is not None:
        from tetragon.models import DetailFamily

        site["detail_families"] = [
            f.model_dump(mode="json")
            for f in TypeAdapter(list[DetailFamily]).validate_python(batch["detail_families"])
        ]
    if batch.get("scope_boxes") is not None:
        site["scope_boxes"] = [b.model_dump(mode="json") for b in
                               TypeAdapter(list[ScopeBox]).validate_python(batch["scope_boxes"])]  # fmt: skip
    removed = batch.get("remove_scope_boxes")
    if removed is not None:
        if not (isinstance(removed, list) and all(isinstance(i, str) for i in removed)):
            raise ValueError("remove_scope_boxes must be a list of scope box IDs")
        site["remove_scope_boxes"] = removed
    for name, model in (("trees", SiteTree), ("plantings", SitePlanting)):
        if batch.get(name) is not None:
            site[name] = [r.model_dump(mode="json")
                          for r in TypeAdapter(list[model]).validate_python(batch[name])]  # fmt: skip
        removed = batch.get("remove_" + name)
        if removed is not None:
            if not (isinstance(removed, list) and all(isinstance(i, str) for i in removed)):
                raise ValueError(f"remove_{name} must be a list of {name[:-1]} IDs")
            site["remove_" + name] = removed
    notes = batch.get("notes")
    if notes is not None and not isinstance(notes, str):
        raise ValueError("notes must be a string")
    return service.apply(
        project_id,
        revision,
        storeys=storeys,
        elements=elements,
        drawings=drawings,
        rooms=rooms,
        sheets=sheets,
        grids=grids,
        room_separators=separators,
        remove_elements=remove,
        remove_drawings=remove_drawings,
        remove_sheets=remove_sheets,
        remove_grids=remove_grids,
        remove_room_separators=remove_separators,
        remove_rooms=remove_rooms,
        notes=notes,
        **site,
    ).model_dump(mode="json")


def main():
    args = parser().parse_args()
    settings = Settings()
    if args.workspace:
        settings.workspace = args.workspace
    if args.source_root:
        settings.source_roots = tuple(args.source_root)
    service = Tetragon(settings)
    try:
        command = args.command
        if command == "serve":
            from tetragon.server import create_server

            create_server(service).run(transport="stdio")
            return 0
        if command == "doctor":
            result = settings.status()
        elif command == "tools":
            from tetragon.server import TOOLS, TOOLSETS

            if args.toolset and args.toolset not in TOOLSETS:
                raise ValueError(f"Unknown toolset {args.toolset!r}; one of {', '.join(TOOLSETS)}")
            effects = {"R": "read", "W": "write", "D": "destructive"}
            result = {
                name: [{"name": t, "title": TOOLS[t][0], "effect": effects[TOOLS[t][1]]}
                       for t in tools]
                for name, tools in TOOLSETS.items()
                if args.toolset in (None, name)
            }  # fmt: skip
        elif command == "call":
            result = call_tool(service, args.tool, args.arguments)
        elif command == "schema":
            result = Project.model_json_schema()
        elif command == "families":
            from tetragon.families import catalog

            if args.all:
                from tetragon.library import FamilyLibrary

                result = FamilyLibrary(service.workspace).list()
            else:
                result = catalog()
        elif command == "family-schema":
            from tetragon.library import family_schema

            if args.kind:
                result = family_schema(args.kind)
            else:
                from tetragon.library import KINDS

                result = {kind: family_schema(kind) for kind in KINDS}
        elif command == "save-family":
            from tetragon.library import Family, FamilyLibrary

            family = Family.model_validate_json(args.file.read_text())
            result = (
                FamilyLibrary(service.workspace).save(family, args.revision).model_dump(mode="json")
            )
        elif command == "instantiate-family":
            from tetragon.library import FamilyLibrary, validate_element

            parameters = json.loads(args.parameters.read_text()) if args.parameters else {}
            if not isinstance(parameters, dict):
                raise ValueError("Instance parameters must be a JSON object")
            result = FamilyLibrary(service.workspace).instantiate(args.family_id, **parameters)
            if args.validate:
                errors = validate_element(result)
                result = {"element": result, "valid": not errors, "errors": errors}
        elif command == "family":
            result = service.families.get(args.family_id)
        elif command == "family-history":
            result = service.families.history(args.family_id)
        elif command == "restore-family":
            family = service.families.restore(args.family_id, args.from_revision, args.revision)
            result = family.model_dump(mode="json")
        elif command == "family-usage":
            projects = [args.project] if args.project else None
            result = service.families.usage(args.family, projects)
        elif command == "repeated-elements":
            result = service.families.repeated(
                [args.project] if args.project else None,
                args.kind,
                max(2, args.min_count),
                args.ignore,
                max(1, min(args.limit, 200)),
            )
        elif command == "family-from-element":
            result = service.family_from_element(
                args.id, args.element_id, args.family_id, args.name, args.extends,
                args.description, args.tag, args.revision,
            )  # fmt: skip
        elif command == "place-family":
            instances = json.loads(args.file.read_text())
            if not isinstance(instances, list) or not all(isinstance(i, dict) for i in instances):
                raise ValueError("Instances must be a JSON list of objects")
            result = service.place_family(
                args.id, args.revision, args.family_id, instances, args.replace
            )
        elif command == "roof-over-walls":
            result = service.roof_over_walls(
                args.id, args.revision, args.wall_ids, pitch_deg=args.pitch,
                overhang_mm=args.overhang, rafter_cut=args.rafter_cut,
                fascia_depth_mm=args.fascia_depth, thickness_mm=args.thickness,
                gable_wall_ids=args.gable, roof_id=args.roof_id, attach_walls=not args.no_attach,
            ).model_dump(mode="json")  # fmt: skip
        elif command == "sweep-along-walls":
            result = service.sweep_along_walls(
                args.id, args.revision, args.wall_ids, args.height, family=args.family,
                profile=args.profile, kind=args.kind, sweep_id=args.sweep_id,
                under_roof_id=args.under_roof,
            ).model_dump(mode="json")  # fmt: skip
        elif command == "attach-walls":
            result = service.attach_walls(
                args.id, args.revision, args.wall_ids, args.target_id, detach=args.detach,
                end="base" if args.base else "top",
            ).model_dump(mode="json")  # fmt: skip
        elif command == "add-dormers":
            result = service.add_dormers(
                args.id, args.revision, args.roof_id, args.points, width_mm=args.width,
                front_height_mm=args.front_height, roof_type=args.roof_type,
                window=not args.no_window, window_width_mm=args.window_width,
                window_height_mm=args.window_height,
            ).model_dump(mode="json")  # fmt: skip
        elif command == "set-phase":
            result = service.set_phase(
                args.id, args.revision, args.element_ids, args.created, args.demolished
            ).model_dump(mode="json")
        elif command == "demolish":
            result = service.demolish(args.id, args.revision, args.element_ids).model_dump(
                mode="json"
            )
        elif command == "revision":
            row = {"id": args.revision_id, "number": args.number, "date": args.date,
                   "description": args.description, "issued": args.issued}  # fmt: skip
            result = service.set_revisions(args.id, args.revision, [row]).model_dump(mode="json")
        elif command == "option-set":
            options = []
            for text in args.options:
                option_id, _, name = text.partition(":")
                options.append({"id": option_id, "name": name or option_id})
            result = service.set_option_set(
                args.id, args.revision, args.set_id, args.name, options, args.primary
            ).model_dump(mode="json")
        elif command == "design-option":
            if bool(args.option) == args.main:
                raise ValueError("Give --option, or --main for the main model")
            result = service.set_design_option(
                args.id, args.revision, args.element_ids, None if args.main else args.option
            ).model_dump(mode="json")
        elif command == "make-primary":
            result = service.make_primary_option(args.id, args.revision, args.option_id).model_dump(
                mode="json"
            )
        elif command == "accept-primary":
            result = service.accept_primary_option(args.id, args.revision, args.set_id).model_dump(
                mode="json"
            )
        elif command == "delete-option":
            result = service.delete_design_option(
                args.id, args.revision, args.option_id
            ).model_dump(mode="json")
        elif command == "wall-join":
            result = service.set_wall_join(
                args.id, args.revision, args.wall_id, args.other_wall_id, args.join, args.butting
            ).model_dump(mode="json")
        elif command == "link-family":
            result = service.link_family(args.id, args.revision, args.family_id, args.element_ids)
        elif command == "update-family-instances":
            result = service.update_family_instances(
                args.id, args.revision, args.family_id, args.element, args.dry_run
            )
        elif command == "validate-element":
            from tetragon.library import validate_element

            element = json.loads(args.file.read_text())
            if not isinstance(element, dict):
                raise ValueError("An element must be a JSON object")
            errors = validate_element(element)
            result = {"valid": not errors, "errors": errors}
        elif command == "rainwater":
            outlets = {}
            for item in args.outlet:
                eave, _, offsets = item.partition("=")
                if not eave or not offsets:
                    raise ValueError(f"--outlet takes EAVE=OFFSET[,OFFSET...], not {item}")
                outlets[eave] = [float(o) for o in offsets.split(",")]
            result = service.add_roof_rainwater(
                args.id,
                args.revision,
                args.roof_id,
                eaves=args.eaves,
                outlets=outlets or None,
                family=args.family,
                downpipes=not args.no_downpipes,
                diameter_mm=args.diameter_mm,
                wall_mm=args.wall_mm,
                terrain_mm=args.terrain_mm,
                drain_mm=args.drain_mm,
                replace_existing=args.replace,
            )
        elif command == "apply":
            result = apply_batch(service, args.id, args.revision, json.loads(args.file.read_text()))
        elif command == "annotate":
            annotations = json.loads(args.file.read_text()) if args.file else []
            if not isinstance(annotations, list):
                raise ValueError("Annotations must be a JSON list of annotation records")
            result = service.annotate(
                args.id, args.revision, args.drawing_id, annotations, args.remove
            ).model_dump(mode="json")
        elif command == "list":
            result = service.workspace.list()
        elif command == "create":
            result = service.create(args.id, args.name, args.address).model_dump(mode="json")
        elif command == "inspect":
            result = service.inspect(args.id)
        elif command == "lint":
            from tetragon.lint import lint_project

            result = lint_project(service.workspace, args.id, checks=args.checks)
        elif command == "elements":
            from tetragon.query import elements

            result = elements(
                service.workspace.load(args.id).model_dump(mode="json"),
                ids=args.ids, kinds=args.kinds, storey=args.storey, host=args.host,
                family=args.family, phase=args.phase, design_option=args.design_option,
                same_type_as=args.same_type_as, within_bbox_mm=args.within, fields=args.fields,
                cursor=args.cursor, limit=args.limit,
            )  # fmt: skip
        elif command == "project":
            # As engine.build hands it to the worker, so a live model matches a build.
            project = service.workspace.load(args.id)
            result = Project.model_validate(project.model_dump()).model_dump(mode="json")
        elif command in ("schedules", "schedule"):
            from tetragon import schedules

            data = service.workspace.load(args.id).model_dump(mode="json")
            design = design_choice(args.option)
            if command == "schedules":
                result = schedules.listed(data, args.phase, design)
            else:
                result = schedules.page(
                    data, args.kind, not args.types, args.phase, design, args.cursor,
                    args.limit, csv_text=args.csv,
                )  # fmt: skip
                if args.csv:
                    print(result["csv"], end="")
                    return 0
        elif command == "sources":
            result = service.inspect_sources(args.id)
        elif command == "measure-reference":
            result = service.measure_reference(
                args.id, args.reference_id, json.loads(args.file.read_text())
            )
        elif command == "import-skraafoto-preview":
            result = service.import_skraafoto_preview(
                args.id, args.revision, args.catalogue_reference_id, args.item_id
            )
        elif command in ("validate", "load"):
            project = Project.model_validate_json(args.file.read_text())
            result = {
                "valid": True,
                "id": project.id,
                "element_count": len(project.elements),
                "warnings": project.quality_notes(),
            }
            if command == "load":
                result = service.workspace.save(project, args.revision).model_dump(mode="json")
        elif command == "restore":
            result = service.restore(args.id, args.from_revision, args.revision).model_dump(
                mode="json"
            )
        elif command == "revisions":
            from tetragon.history import revision_list

            result = revision_list(service.workspace, args.id, args.cursor, args.limit)
        elif command == "diff":
            from tetragon.history import revision_diff

            result = revision_diff(
                service.workspace, args.id, args.from_revision, args.to_revision, args.records
            )
        elif command == "build":
            result = service.build(args.id, args.formats, design_choice(args.option))
        elif command == "render":
            result = service.render(
                args.id,
                args.build_id,
                {
                    k: getattr(args, k)
                    for k in (
                        "view",
                        "context",
                        "width",
                        "height",
                        "samples",
                        "asset_pack",
                        "environment_rotation_deg",
                        "environment_strength",
                        "exposure",
                        "tone_mapping",
                        "terrain_elevation_m",
                        "balcony_staging",
                        "photoreal",
                        "site_reference",
                        "film_grain",
                        "aerial_haze",
                        "white_balance_kelvin",
                        "camera_azimuth_deg",
                        "camera_height_m",
                    )
                },
            )
        elif command == "audit":
            result = service.audit_build(
                args.id,
                build_id=args.build_id,
                scan_storey=args.storey,
                reuse_previous=not args.no_reuse,
                jobs=args.jobs,
                include_rooms=args.rooms,
            )
        elif command == "package":
            result = service.package(
                args.id,
                sheets=not args.no_sheets,
                scale=args.scale,
                paper=args.paper,
                render=args.render,
                design=design_choice(args.option),
            )
        elif command == "site-reference":
            result = service.prepare_site_reference(
                args.id, fetch_live=args.fetch_live, context_radius_m=args.context_radius
            )
        elif command in ("render-series", "render-timelapse"):
            from tetragon.rendering import render_series, render_timelapse

            options = json.loads(args.options.read_text()) if args.options else {}
            if command == "render-series":
                result = render_series(
                    service.workspace,
                    args.id,
                    args.build_id,
                    options,
                    json.loads(args.shots.read_text()),
                    exposure_lock=args.exposure_lock,
                    video_fps=args.video_fps,
                )
            else:
                result = render_timelapse(
                    service.workspace, args.id, args.build_id, options, args.start, args.end,
                    step_minutes=args.step, fps=args.fps,
                )  # fmt: skip
        elif command == "looks":
            from tetragon.looks import list_looks

            result = list_looks()
        elif command == "shots":
            from tetragon.render_tools import plan_shots

            result = plan_shots(
                service.workspace,
                args.id,
                build_id=args.build_id,
                look=args.look,
                shots=args.shots,
                facade=args.facade,
            )
        elif command == "render-look":
            from tetragon.render_tools import render_with_preset

            overrides = json.loads(args.overrides.read_text()) if args.overrides else None
            result = render_with_preset(
                service.workspace,
                args.id,
                args.build_id,
                look=args.look,
                shot=args.shot,
                facade=args.facade,
                quality=args.quality,
                site_reference=args.site_reference,
                overrides=overrides,
                gates=args.gates,
            )
        elif command == "render-gates":
            from tetragon.look_gates import recheck

            result = recheck(service.workspace, args.id, args.render_id, args.profile)
        elif command == "import-render-assets":
            from tetragon.render_assets import import_pack

            result = import_pack(service.workspace, json.loads(args.file.read_text()))
        elif command == "reference":
            result = service.workspace.import_reference(
                args.id, args.file, args.kind, note=args.note, expected_revision=args.revision
            ).model_dump(mode="json")
        elif command == "address":
            result = service.data.search_address(args.prefix, args.limit)
        elif command == "bind-address":
            result = service.bind_address(args.id, args.dar_id, args.revision)
        elif command == "bbr":
            result = service.data.building(args.bbr_id)
        elif command == "skraafoto":
            result = service.data.skraafoto(args.bbox, args.limit, args.collection)
        elif command == "site":
            result = service.site(args.dar_id, args.radius)
        elif command == "skraafoto-view":
            result = service.skraafoto_view(
                args.collection,
                args.item_id,
                args.easting,
                args.northing,
                args.height,
                args.size_m,
                args.max_px,
            )
        elif command == "outline-project":
            result = service.outline_project(
                args.dar_id,
                args.project_id,
                args.name,
                args.storeys,
                args.storey_height_mm,
                args.wall_mm,
                args.heights,
                args.grid_axes,
                args.party_lines,
            )
        elif command == "parcels":
            result = service.parcels(args.dar_id, args.project, args.radius)
        elif command == "planning":
            result = service.site_planning(args.dar_id, args.project)
        elif command == "street-view":
            result = service.street_view(
                args.easting,
                args.northing,
                args.height,
                args.from_easting,
                args.from_northing,
                args.radius,
                args.fov,
                args.size_px,
            )
        elif command == "geocode":
            result = service.geocode(args.address, args.region)
        elif command == "heights":
            result = service.building_heights(args.dar_id, args.easting, args.northing)
        elif command == "configure-key":
            if args.from_file:
                if (
                    args.from_file.is_symlink()
                    or not args.from_file.is_file()
                    or stat.S_IMODE(args.from_file.stat().st_mode) & 0o077
                    or args.from_file.stat().st_size > 16384
                ):
                    raise ValueError(
                        "Key input must be a private regular file (0600), at most 16 KiB"
                    )
            elif not sys.stdin.isatty():
                raise ValueError(
                    "A terminal is required for hidden input; use a secure prompt file with --from-file"
                )
            value = (
                args.from_file.read_text().strip()
                if args.from_file
                else getpass.getpass(f"{args.provider} key (hidden): ").strip()
            )
            if not value or "\n" in value or "\r" in value:
                raise ValueError("Key must be a nonempty single line")
            directory = settings.credentials_dir
            if directory.is_symlink():
                raise ValueError("Credentials directory must not be a symlink")
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            os.chmod(directory, 0o700)
            fd, path = tempfile.mkstemp(dir=directory)
            try:
                with os.fdopen(fd, "w") as f:
                    f.write(value)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(path, directory / (args.provider + ".key"))
            finally:
                Path(path).unlink(missing_ok=True)
            result = {"provider": args.provider, "configured": True, "permissions": "0600"}
        elif command == "inventory":
            ic = args.inventory_command
            if ic == "sync":
                munis = (
                    [m.strip() for m in args.municipalities.split(",") if m.strip()]
                    if args.municipalities
                    else None
                )
                result = service.inventory_sync(
                    args.preset,
                    run_id=args.run_id,
                    snapshot_utc=args.snapshot_utc,
                    municipalities=munis,
                    extract_dir=args.extract_dir,
                    page_size=args.page_size,
                )
            elif ic == "status":
                result = service.inventory_status(args.run_id)
            elif ic == "export":
                result = service.inventory_export(args.run_id, args.format, args.output)
        elif command == "archive":
            ac = args.archive_command
            if ac == "plan":
                result = service.archive_plan(
                    args.building_id,
                    municipality=args.municipality,
                    address=args.address,
                    parcel_id=args.parcel_id,
                )
            elif ac == "open":
                result = service.archive_open(
                    args.building_id,
                    municipality=args.municipality,
                    address=args.address,
                    launch_browser=not args.no_browser,
                )
            elif ac == "intake":
                result = service.archive_intake_manual(
                    args.file,
                    args.building_id,
                    args.municipality,
                    case_title=args.case_title,
                    external_case_id=args.case_id,
                    document_title=args.document_title,
                    document_date=args.document_date,
                    landing_url=args.landing_url,
                    cadastral_id=args.cadastral_id,
                    address_summary=args.address,
                    dry_run=args.dry_run,
                )
            elif ac == "review":
                result = service.archive_review(
                    args.job_id,
                    source_path=args.file,
                    render_previews=not args.no_previews,
                    allow_ocr=args.ocr,
                )
            elif ac == "pages":
                result = service.archive_pages(
                    args.acquisition_id,
                    include_correspondence=args.include_correspondence,
                    category=args.category,
                )
            elif ac == "attach":
                result = service.archive_attach(
                    args.job_id,
                    args.project,
                    args.expected_revision,
                    page_index=args.page,
                    rotation_deg=args.rotation,
                    note=args.note,
                    dry_run=args.dry_run,
                )
            elif ac == "coverage":
                result = service.archive_coverage()
        elif command == "cloud":
            cc = args.cloud_command
            if cc in ("providers", "list"):
                info = service.cloud_list_remotes()
                result = info["providers"] if cc == "providers" else info
            elif cc == "add":
                cfg: dict = {}
                if args.provider == "dropbox" and args.root_path:
                    cfg["root_path"] = args.root_path
                elif args.provider == "gdrive":
                    if args.folder_id:
                        cfg["root_folder_id"] = args.folder_id
                    if args.drive_id:
                        cfg["drive_id"] = args.drive_id
                elif args.provider == "s3":
                    if args.bucket:
                        cfg["bucket"] = args.bucket
                    if args.region:
                        cfg["region"] = args.region
                    if args.endpoint:
                        cfg["endpoint"] = args.endpoint
                    if args.prefix:
                        cfg["prefix"] = args.prefix
                    if args.path_style:
                        cfg["path_style"] = True
                elif args.provider == "nextcloud":
                    if args.url:
                        cfg["url"] = args.url
                    if args.root_path:
                        cfg["root_path"] = args.root_path
                sec_data: dict | None = None
                if args.secret_file:
                    sf = args.secret_file.expanduser()
                    if (
                        sf.is_symlink()
                        or not sf.is_file()
                        or (stat.S_IMODE(sf.stat().st_mode) & 0o077)
                    ):
                        raise ValueError("Secret file must be a private regular file (mode 0600)")
                    sec_data = json.loads(sf.read_text(encoding="utf-8"))
                elif args.secret_stdin:
                    sec_data = json.loads(sys.stdin.read())
                else:
                    sec_data = _prompt_cloud_secrets(args.provider)
                result = service.cloud_configure_remote(
                    args.name, args.provider, config=cfg, secrets=sec_data
                )
            elif cc == "remove":
                result = service.cloud_remove_remote(args.name)
            elif cc == "test":
                result = service.cloud_test_remote(args.name)
            elif cc == "ls":
                result = service.cloud_browse(
                    args.remote, args.path, limit=args.limit, cursor=args.cursor
                )
            elif cc == "pull":
                if args.project:
                    if args.expected_revision is None:
                        raise ValueError("--expected-revision is required with --project")
                    result = service.cloud_pull_reference(
                        args.project,
                        args.remote,
                        args.remote_path,
                        expected_revision=args.expected_revision,
                        kind=args.kind,
                        note=args.note,
                        dry_run=args.dry_run,
                    )
                elif args.to:
                    result = service.cloud_pull_file(args.remote, args.remote_path, args.to)
                else:
                    raise ValueError("Specify --project <id> or --to <workspace_dir>")
            elif cc == "push":
                result = service.cloud_push_project(
                    args.project_id,
                    args.remote,
                    remote_prefix=args.prefix,
                    include=args.include,
                    dry_run=args.dry_run,
                )
        elif command == "mcp-config":
            env = {"TETRAGON_WORKSPACE": str(settings.workspace.resolve())}
            if settings.find_freecad():
                env["TETRAGON_FREECAD_PYTHON"] = str(settings.find_freecad())
            if settings.source_roots:
                env["TETRAGON_SOURCE_ROOTS"] = os.pathsep.join(
                    str(p.resolve()) for p in settings.source_roots
                )
            result = {
                "mcpServers": {
                    "tetragon": {
                        "command": sys.executable,
                        "args": ["-m", "tetragon.server"],
                        "env": env,
                    }
                }
            }
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        return 0
    except Exception as exc:
        failure = {"error": str(exc), "type": type(exc).__name__}
        if isinstance(exc, ToolCallError):  # the server's {code, message, hint, details}
            failure.update({k: v for k, v in exc.info.items() if k != "message"})
        print(json.dumps(failure, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
