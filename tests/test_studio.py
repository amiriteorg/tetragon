"""Tetragon Studio pure logic. No Qt: FreeCAD's GUI imports these helpers unchanged."""

import json
import os
import stat
import subprocess
import sys
from datetime import UTC, timedelta, timezone
from pathlib import Path

import pytest

from tetragon import studio
from tetragon.bbr_units import summarize_building_units

FIXTURES = Path(__file__).parent / "fixtures" / "studio"
SESSION = "9ff4a035-cb9c-44b0-adbd-60a870641cc2"


def fixture(name):
    return json.loads((FIXTURES / name).read_text())


def test_module_imports_without_qt_pydantic_or_httpx():
    code = (
        "import sys; import tetragon.studio; "
        "bad = {'pydantic', 'httpx', 'PySide', 'PySide6', 'mcp'} & set(sys.modules); "
        "print(sorted(bad))"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, "PYTHONPATH": str(Path(studio.__file__).parents[1])},
    )
    assert result.stdout.strip() == "[]"


# ---------------------------------------------------------------- command builders


def test_cli_command_places_global_options_before_the_subcommand(tmp_path):
    command = studio.cli_command(
        "/venv/bin/python", tmp_path, "reference", "p1", source_roots=[tmp_path / "in"]
    )
    assert command == [
        "/venv/bin/python",
        "-m",
        "tetragon.cli",
        "--workspace",
        str(tmp_path),
        "--source-root",
        str(tmp_path / "in"),
        "reference",
        "p1",
    ]


def test_claude_command_allows_only_tetragon_mcp_and_reads_the_message_from_stdin():
    command = studio.claude_command(
        "/bin/claude", "/ws/.cache/studio/mcp.json", "Context here", session_id=None
    )
    assert command[:2] == ["/bin/claude", "-p"]
    pairs = dict(zip(command[2:], command[3:], strict=False))
    assert pairs["--output-format"] == "stream-json"
    assert pairs["--mcp-config"] == "/ws/.cache/studio/mcp.json"
    assert pairs["--allowedTools"] == "mcp__tetragon"
    assert pairs["--tools"] == ""
    assert pairs["--permission-mode"] == "dontAsk"
    assert pairs["--append-system-prompt"] == "Context here"
    for flag in ("--verbose", "--strict-mcp-config", "--include-partial-messages"):
        assert flag in command
    assert "--resume" not in command
    # The user's message is never an argument: it cannot be mistaken for a flag.
    assert not any(part.startswith("Hello") for part in command)


def test_claude_command_resumes_only_a_valid_session_id():
    command = studio.claude_command("/bin/claude", "/m.json", "ctx", session_id=SESSION)
    assert command[command.index("--resume") + 1] == SESSION
    with pytest.raises(ValueError):
        studio.claude_command("/bin/claude", "/m.json", "ctx", session_id="--dangerous")


def test_claude_context_carries_workspace_project_and_address():
    context = studio.claude_context(
        "/ws",
        {"id": "ab-testers-1001", "name": "A.B. Testers Vej 4", "revision": 7},
        {"text": "A.B. Testers Vej 4", "dar_id": "03f3", "easting": 1.5, "northing": 2.5},
    )
    assert "/ws" in context
    assert "ab-testers-1001" in context and "revision 7" in context
    assert "A.B. Testers Vej 4" in context and "03f3" in context
    assert "only the Tetragon" in context
    assert "audit_build_geometry" in context
    assert "no project" in studio.claude_context("/ws", None, None)
    assert studio.audit_args("demo_1", jobs=4, rooms=True) == [
        "audit",
        "demo_1",
        "--storey",
        "all",
        "--jobs",
        "4",
        "--rooms",
    ]
    assert studio.site_reference_args("demo_1", fetch_live=True) == [
        "site-reference",
        "demo_1",
        "--fetch-live",
    ]
    with pytest.raises(ValueError):
        studio.audit_args("demo_1", build_id="../bad")


def test_t3_commands_read_messages_from_stdin_and_wait_for_json():
    start = studio.t3_start_command("/bin/t3", "/repo", "Tetragon: A.B. Testers Vej 4")
    assert start[:3] == ["/bin/t3", "thread", "start"]
    assert "--wait" in start and "--json" in start
    assert start[start.index("--title") + 1] == "Tetragon: A.B. Testers Vej 4"
    assert start[-2:] == ["/repo", "-"]
    thread = "aef3bea0-4950-45dd-8aa9-f89d57574575"
    assert studio.t3_send_command("/bin/t3", thread) == [
        "/bin/t3",
        "thread",
        "send",
        "--wait",
        "--json",
        thread,
        "-",
    ]
    with pytest.raises(ValueError):
        studio.t3_send_command("/bin/t3", "--base-dir=/tmp")
    assert studio.t3_app_command("/bin/t3", "/repo") == ["/bin/t3", "app", "/repo"]


def test_backend_argument_builders_validate_inputs():
    dar = "03f30000-0000-4000-8000-0000000000a3"
    assert studio.site_args(dar) == ["site", dar, "--radius", "60"]
    assert studio.outline_project_args(dar, "jm-4", "J.M. 4", storeys=None) == [
        "outline-project",
        dar,
        "jm-4",
        "--name",
        "J.M. 4",
        "--storey-height-mm",
        "2800",
        "--wall-mm",
        "360",
    ]
    assert "--storeys" in studio.outline_project_args(dar, "jm-4", "J.M. 4", storeys=3)
    assert "--party-lines" in studio.outline_project_args(dar, "jm-4", "J.M. 4", party_lines=True)
    assert studio.skraafoto_view_args(
        "skraafotos2025", "2025_00_00_2_0000_00000001_100mm", 681990, 6153303, height=21.4
    ) == [
        "skraafoto-view",
        "skraafotos2025",
        "2025_00_00_2_0000_00000001_100mm",
        "--easting",
        "681990",
        "--northing",
        "6153303",
        "--size-m",
        "60",
        "--max-px",
        "1280",
        "--height",
        "21.4",
    ]
    assert studio.bind_address_args("p1", dar, 3) == ["bind-address", "p1", dar, "--revision", "3"]
    assert studio.reference_args("p1", "/in/a.pdf", "plan", 4) == [
        "reference",
        "p1",
        "/in/a.pdf",
        "--kind",
        "plan",
        "--revision",
        "4",
    ]
    for bad in (
        lambda: studio.site_args("not-a-uuid"),
        lambda: studio.outline_project_args(dar, "1bad", "x"),
        lambda: studio.outline_project_args(dar, "ok", " "),
        lambda: studio.skraafoto_view_args("x", "2025_1", 1, 2),
        lambda: studio.skraafoto_view_args("skraafotos2025", "../etc", 1, 2),
        lambda: studio.reference_args("p1", "/in/a.pdf", "api", 1),
        lambda: studio.bind_address_args("p1", dar, -1),
    ):
        with pytest.raises(ValueError):
            bad()


def test_key_commands_never_carry_the_key():
    command = studio.configure_key_args("datafordeler", "/private/tmp/x/key")
    assert command == ["configure-key", "datafordeler", "--from-file", "/private/tmp/x/key"]
    with pytest.raises(ValueError):
        studio.configure_key_args("github", "/k")
    assert studio.key_test_args("datafordeler")[0] == "address"
    assert studio.key_test_args("dataforsyningen")[0] == "skraafoto"


def test_find_executable_searches_gui_safe_locations(tmp_path):
    tool = tmp_path / "claude"
    tool.write_text("#!/bin/sh\n")
    tool.chmod(0o755)
    assert studio.find_executable("claude", {"PATH": ""}, extra=[tmp_path]) == str(tool)
    assert studio.find_executable("claude", {"PATH": ""}, extra=[tmp_path / "none"]) is None
    configured = {"PATH": "", "TETRAGON_CLAUDE": str(tool)}
    assert studio.find_executable("claude", configured, extra=[]) == str(tool)


# ---------------------------------------------------------------- JSON results


def test_cli_results_parse_success_errors_and_missing_commands():
    assert studio.parse_cli_result(0, '{"a": 1}', "") == (True, {"a": 1})
    ok, message = studio.parse_cli_result(
        1, "", '{"error": "Revision conflict; reload", "type": "ConflictError"}'
    )
    assert not ok and message == "Revision conflict; reload"
    ok, message = studio.parse_cli_result(
        2, "", "usage: tetragon ...\ntetragon: error: argument command: invalid choice: 'site'"
    )
    assert not ok and "site" in message and "update" in message.lower()
    ok, message = studio.parse_cli_result(0, "not json", "")
    assert not ok and "unreadable" in message
    ok, message = studio.parse_cli_result(-1, "", "")
    assert not ok and message


def test_t3_output_skips_log_lines_before_the_json_reply():
    reply = studio.t3_reply(studio.parse_t3_output((FIXTURES / "t3-start.txt").read_text()))
    assert reply == {
        "thread_id": "aef3bea0-4950-45dd-8aa9-f89d57574575",
        "status": "completed",
        "reply": "The project has 4 exterior walls.",
        "error": None,
    }
    assert studio.parse_t3_output("WARN only\n") is None


def test_doctor_summary_reports_runtime_and_keys():
    summary = studio.doctor_summary(fixture("doctor.json"), blender="/bin/blender")
    assert summary == {
        "freecad": "/opt/freecad/bin/python",
        "keys": {"datafordeler": True, "dataforsyningen": False},
        "blender": "/bin/blender",
    }
    assert (
        studio.doctor_summary({**fixture("doctor.json"), "blender": None}, "x")["blender"] is None
    )


# ---------------------------------------------------------------- Claude stream-json


def stream_events():
    parser = studio.StreamJsonParser()
    raw = (FIXTURES / "claude-stream.jsonl").read_bytes()
    events = []
    # Arbitrary chunk boundaries split lines and UTF-8 sequences.
    for start in range(0, len(raw), 37):
        events += parser.feed(raw[start : start + 37])
    return events + parser.flush()


def test_stream_parser_turns_claude_events_into_chat_events():
    events = stream_events()
    kinds = [e["type"] for e in events]
    assert kinds == [
        "session",
        "tool_use",
        "tool_result",
        "text_delta",
        "text_delta",
        "text",
        "result",
    ]
    assert events[0] == {
        "type": "session",
        "session_id": SESSION,
        "mcp": {"tetragon": "connected"},
        "tools": 3,
    }
    assert events[1]["title"] == "Tetragon Status" and events[1]["input"] == {}
    assert events[2]["id"] == "toolu_1" and '"workspace"' in events[2]["text"]
    assert events[-1]["ok"] and events[-1]["session_id"] == SESSION


def test_transcript_merges_streamed_text_and_tool_results():
    transcript = studio.Transcript()
    transcript.add_user("Is FreeCAD configured?")
    changes = []
    for event in stream_events():
        changes += transcript.apply(event)
    items = transcript.items
    assert [i["kind"] for i in items] == ["user", "tool", "assistant"]
    assert items[1]["title"] == "Tetragon Status" and items[1]["status"] == "done"
    assert '"freecad_python"' in items[1]["result"]
    assert items[2]["text"] == "FreeCAD is configured. Both keys are present."
    assert items[2]["streaming"] is False
    assert transcript.session_id == SESSION and not transcript.running
    assert ("update", 2) in changes  # streamed deltas refresh one bubble, not new ones


def test_transcript_reports_failed_tools_login_and_missing_mcp():
    transcript = studio.Transcript()
    transcript.apply({"type": "tool_use", "id": "t", "name": "x", "title": "X", "input": {"a": 1}})
    transcript.apply({"type": "tool_result", "id": "t", "text": "boom", "is_error": True})
    assert transcript.items[0]["status"] == "error"
    transcript.apply({"type": "session", "session_id": SESSION, "mcp": {"tetragon": "failed"}})
    assert transcript.items[-1]["kind"] == "error"
    assert "Tetragon tools did not start" in transcript.items[-1]["text"]
    events = studio.chat_events(
        {
            "type": "result",
            "subtype": "success",
            "is_error": True,
            "result": "Not logged in · Please run /login",
        }
    )
    transcript.apply(events[0])
    assert "sign in" in transcript.items[-1]["text"].lower()
    assert studio.classify_claude_failure("", "zsh: command not found: claude") == "missing"


def test_stream_parser_tolerates_noise_and_long_tool_results():
    parser = studio.StreamJsonParser()
    noise = (
        b"not json\n\n"
        + json.dumps(
            {
                "type": "user",
                "message": {
                    "content": [
                        {"type": "tool_result", "tool_use_id": "t", "content": "x" * 20000},
                    ]
                },
            }
        ).encode()
    )
    events = parser.feed(noise) + parser.flush()
    assert [e["type"] for e in events] == ["tool_result"]
    assert len(events[0]["text"]) <= studio.TOOL_TEXT_LIMIT + 1


def test_tool_titles_are_readable_without_metadata():
    events = studio.chat_events(
        {
            "type": "assistant",
            "message": {
                "content": [
                    {"type": "tool_use", "id": "a", "name": "mcp__tetragon__bind_site_address"}
                ]
            },
        }
    )
    assert events[0]["title"] == "Bind site address"


# ---------------------------------------------------------------- map geometry

BBOX = [681930.0, 6153243.0, 682050.0, 6153363.0]


def test_world_and_pixel_transforms_follow_the_wms_bbox():
    size = (1200, 1200)
    assert studio.world_to_pixel(BBOX, size, (681930.0, 6153363.0)) == (0.0, 0.0)
    assert studio.world_to_pixel(BBOX, size, (682050.0, 6153243.0)) == (1200.0, 1200.0)
    x, y = studio.world_to_pixel(BBOX, (600, 300), (681990.0, 6153303.0))
    assert (x, y) == pytest.approx((300.0, 150.0))
    e, n = studio.pixel_to_world(BBOX, (600, 300), (x, y))
    assert (e, n) == pytest.approx((681990.0, 6153303.0))
    ring = [[681930.0, 6153363.0], [682050.0, 6153363.0], [682050.0, 6153243.0]]
    assert studio.ring_to_pixels(BBOX, size, ring) == [(0, 0), (1200, 0), (1200, 1200)]
    with pytest.raises(ValueError):
        studio.world_to_pixel([1, 1, 1, 2], size, (1, 1))


def test_outline_picking_prefers_the_smallest_containing_outline():
    outlines = fixture("site.json")["outlines"]
    assert studio.pick_outline(outlines, (681990.0, 6153300.0)) == 0
    assert studio.pick_outline(outlines, (682020.0, 6153300.0)) == 1
    assert studio.pick_outline(outlines, (681931.0, 6153244.0)) is None
    nested = [
        {"ring": [[0, 0], [10, 0], [10, 10], [0, 10]]},
        {"ring": [[2, 2], [4, 2], [4, 4], [2, 4]]},
    ]
    assert studio.pick_outline(nested, (3, 3)) == 1
    assert studio.address_outline(outlines) == 0
    assert studio.address_outline([{"ring": [], "is_address_building": False}]) is None
    assert studio.ring_area([[0, 0], [10, 0], [10, 5], [0, 5], [0, 0]]) == 50


def test_scale_bar_uses_round_lengths():
    metres, pixels = studio.scale_bar(BBOX, 400, target_px=90)
    assert metres == 20 and pixels == pytest.approx(400 / 120 * 20)


def test_outline_local_coordinates_invert_the_site_transform():
    from tetragon.coordinates import model_to_map
    from tetragon.models import Site

    site = {
        "origin_easting_m": 681993.53,
        "origin_northing_m": 6153293.017,
        "north_angle_deg": 71.48,
    }
    x, y = studio.map_to_model(site, 682000.0, 6153300.0)
    e, n, _ = model_to_map(Site.model_validate(site), (x, y, 0))
    assert (e, n) == pytest.approx((682000.0, 6153300.0), abs=1e-6)

    ring = fixture("site.json")["outlines"][0]["ring"]
    points, origin = studio.outline_local_mm(ring)
    assert points[0] == (0.0, 0.0) and points[-1] == points[0]
    assert len(points) == 5 and (30000.0, 24000.0) in points
    assert origin["kind"] == "outline" and origin["easting"] == 681975.0
    points, origin = studio.outline_local_mm(ring, site)
    assert origin["kind"] == "project" and points[-1] == points[0]
    assert studio.map_to_model(site, *ring[2]) == pytest.approx(points[2])
    with pytest.raises(ValueError):
        studio.outline_local_mm([[0, 0], [1, 1]])


# ---------------------------------------------------------------- sources


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("Perfekt plan + snit.pdf", "plan"),
        ("letter.PDF", "plan"),
        ("IMG_1234.HEIC", "image"),
        ("facade photo.jpg", "image"),
        ("grundplan_1957.png", "plan"),
        ("Snit A-A.jpeg", "plan"),
        ("archive-scan.tif", "plan"),
        ("tegning 3.png", "plan"),
        ("garden.png", "image"),
        ("notes.docx", None),
        ("outline.json", None),
        ("no-suffix", None),
    ],
)
def test_reference_kind_detection(name, kind):
    assert studio.reference_kind(name) == kind


def test_reference_file_stays_inside_the_project(tmp_path):
    (tmp_path / "references").mkdir()
    (tmp_path / "references" / "a.png").write_bytes(b"x")
    assert (
        studio.reference_file(tmp_path, {"relative_path": "references/a.png"})
        == (tmp_path / "references" / "a.png").resolve()
    )
    assert studio.reference_file(tmp_path, {"relative_path": "../outside.png"}) is None
    assert studio.reference_file(tmp_path, {"relative_path": "references/missing.png"}) is None


# ---------------------------------------------------------------- key files


def test_private_key_file_lifecycle(tmp_path):
    keyfile = studio.PrivateKeyFile("  secret-value  ", parent=tmp_path)
    path, directory = keyfile.path, keyfile.path.parent
    assert path.read_text() == "secret-value"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    assert directory.parent == tmp_path
    keyfile.cleanup()
    keyfile.cleanup()  # idempotent
    assert not path.exists() and not directory.exists()

    with pytest.raises(RuntimeError), studio.PrivateKeyFile("k", parent=tmp_path) as inner:
        held = inner.path
        raise RuntimeError("process failed to start")
    assert not held.exists() and list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("value", ["", "   ", "a\nb", "a\rb", "x" * 16385])
def test_private_key_file_rejects_invalid_values(tmp_path, value):
    with pytest.raises(ValueError):
        studio.PrivateKeyFile(value, parent=tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_key_file_is_accepted_by_configure_key_and_removed_afterwards(tmp_path):
    credentials = tmp_path / "credentials"
    env = {
        **os.environ,
        "TETRAGON_CREDENTIALS_DIR": str(credentials),
        "TETRAGON_DATAFORDELER_API_KEY": "",
    }
    with studio.PrivateKeyFile("fixture-key-123", parent=tmp_path) as keyfile:
        command = studio.cli_command(
            sys.executable,
            tmp_path / "ws",
            *studio.configure_key_args("datafordeler", keyfile.path),
        )
        result = subprocess.run(command, capture_output=True, text=True, env=env, timeout=60)
        held = keyfile.path
    assert result.returncode == 0, result.stderr
    assert "fixture-key-123" not in result.stdout + result.stderr
    saved = credentials / "datafordeler.key"
    assert saved.read_text() == "fixture-key-123"
    assert stat.S_IMODE(saved.stat().st_mode) == 0o600
    assert not held.exists() and not held.parent.exists()


# ---------------------------------------------------------------- projects


def write_project(directory, project_id, revision, pad=0):
    directory.mkdir(parents=True)
    data = {
        "schema_version": 1,
        "id": project_id,
        "name": 'Vej "4", Frederiksberg',
        "revision": revision,
        "units": "mm",
        "site": {"address": "Vej 4", "origin_easting_m": 1.0, "origin_northing_m": 2.0},
        "elements": [{"id": f"e{i}", "pad": "x" * 100} for i in range(pad)],
    }
    (directory / "project.json").write_text(json.dumps(data, indent=2))


def test_project_header_reads_only_the_start_of_large_projects(tmp_path):
    write_project(tmp_path / "p1", "p1", 7, pad=2000)
    assert (tmp_path / "p1" / "project.json").stat().st_size > 200_000
    header = studio.project_header(tmp_path / "p1" / "project.json", limit=4096)
    assert header == {
        "id": "p1",
        "name": 'Vej "4", Frederiksberg',
        "revision": 7,
        "site": {"address": "Vej 4", "origin_easting_m": 1.0, "origin_northing_m": 2.0},
    }


def test_project_rows_join_listing_headers_and_latest_builds(tmp_path):
    write_project(tmp_path / "p1", "p1", 3)
    write_project(tmp_path / "p2", "p2", 0)
    build = tmp_path / "p1" / "builds" / "20261118T010721-e57b8ec5"
    build.mkdir(parents=True)
    (build / "building.FCStd").write_bytes(b"x")
    (tmp_path / "p1" / "latest-build.json").write_text(
        json.dumps({"build_id": "20261118T010721-e57b8ec5", "revision": 2})
    )
    (tmp_path / "p2" / "latest-build.json").write_text(
        json.dumps({"build_id": "../../escape", "revision": 0})
    )
    listing = [
        {"id": "p1", "path": str(tmp_path / "p1" / "project.json")},
        {"id": "p2", "path": str(tmp_path / "p2" / "project.json")},
    ]
    rows = studio.project_rows(tmp_path, listing)
    assert [r["id"] for r in rows] == ["p1", "p2"]
    latest = rows[0]["build"]
    assert latest["build_id"] == "20261118T010721-e57b8ec5"
    assert latest["model"] == str(build / "building.FCStd") and latest["drawings"] is None
    assert latest["is_current"] is False and rows[0]["revision"] == 3
    assert rows[1]["build"] is None


def test_build_time_and_project_ids():
    when = studio.format_build_time("20261118T010721-e57b8ec5", tz=timezone(timedelta(hours=1)))
    assert when == "18 Nov 2026, 02:07"
    assert studio.format_build_time("20261118T010721-e57b8ec5", tz=UTC) == "18 Nov 2026, 01:07"
    assert studio.format_build_time("bad") == "bad"
    assert studio.slugify("A.B. Testers Vej 4, 1961 Frederiksberg C") == "ab-testers-vej-4"
    assert studio.slugify("Ågade 12 st.") == "aagade-12-st"
    assert studio.slugify("12 Østergade") == "p-12-oestergade"
    assert studio.slugify("!!!") == "project"
    assert studio.valid_project_id("ab-testers-vej-4")
    assert not studio.valid_project_id("4-jm") and not studio.valid_project_id("a/b")


# ---------------------------------------------------------------- site facts and photos


def test_photo_directions_put_the_newest_first_in_compass_order():
    groups = studio.photo_directions(fixture("site.json")["skraafoto"])
    assert [g["direction"] for g in groups] == ["north", "east", "south", "west", "nadir"]
    north = groups[0]["photos"]
    assert [p["collection"] for p in north] == [
        "skraafotos2025",
        "skraafotos2023",
        "skraafotos2019",
    ]
    assert studio.photo_year(north[0]) == "2025"
    assert studio.photo_directions([]) == []


def test_bbr_facts_are_formatted_and_codes_stay_visible():
    facts = dict(studio.bbr_facts(fixture("site.json")["bbr"]))
    assert facts["Built"] == "1882"
    assert facts["Storeys"] == "5"
    assert facts["Built area"] == "312 m²"
    assert facts["Floor area"] == "1 450 m²"
    assert facts["Walls"] == "Brick (BBR 1)"
    assert facts["Roof"] == "Tile (BBR 5)"
    assert facts["Use"].endswith("(BBR 140)")
    assert studio.bbr_facts(None) == []
    assert dict(studio.bbr_facts({"wall_material": "Mursten", "storeys": None})) == {
        "Walls": "Mursten"
    }


def test_registered_units_are_rows_beside_the_bbr_facts():
    pair = [{"enh026EnhedensSamledeAreal": a, "enh020EnhedensAnvendelse": "140"} for a in (80, 90)]
    units = summarize_building_units(
        [{**u, "id_lokalId": f"{f}{i}", "etage": f, "opgang": "s"}
         for f in ("1", "2", "3") for i, u in enumerate(pair[: 1 if f == "3" else 2])],
        [{"id_lokalId": f, "eta006BygningensEtagebetegnelse": f"0{f}"} for f in ("1", "2", "3")],
        [{"id_lokalId": "s"}],
        [],
    )  # fmt: skip
    facts = dict(studio.unit_facts(units))
    assert facts["Units"] == "5 units, 1 stairwell"
    assert facts["By floor"].splitlines()[-1] == "3: 1 unit (80 m²)"
    assert (
        "Floor 3: flats may be merged. BBR has 1 unit (80 m²) there, but 2 each on floors 1, 2."
        in facts["To check"]
    )
    assert studio.unit_facts(None) == studio.unit_facts({"total_units": 0}) == []


def test_photo_dates_and_year_labels_stay_distinct():
    assert studio.format_date("2025-04-27T10:23:09Z") == "27 Apr 2025"
    assert studio.format_date("garbage") == "garbage"
    assert studio.format_date(None) == ""
    photos = [
        {"collection": "skraafotos2025", "datetime": "2025-04-27T10:23:09Z"},
        {"collection": "skraafotos2025", "datetime": "2025-04-27T10:41:22Z"},
        {"collection": "skraafotos2023", "datetime": "2023-05-09T05:59:13Z"},
    ]
    assert studio.photo_labels(photos) == ["2025", "2025 · 2", "2023"]
    assert studio.photo_years(photos) == 2


# ---------------------------------------------------------------- families tab


def test_family_command_builders_validate_ids():
    assert studio.family_args() == ["families", "--all"]
    assert studio.family_schema_args("gutter") == ["family-schema", "gutter"]
    with pytest.raises(ValueError):
        studio.family_schema_args("stair")
    assert studio.validate_family_args("danish-casement", "/c/p.json") == [
        "instantiate-family",
        "danish-casement",
        "--parameters",
        "/c/p.json",
        "--validate",
    ]
    with pytest.raises(ValueError):
        studio.validate_family_args("--all", "/c/p.json")
    assert studio.save_family_args("/c/f.json") == ["save-family", "/c/f.json"]
    assert studio.save_family_args("/c/f.json", 2)[-2:] == ["--revision", "2"]
    assert studio.apply_args("house", "/c/b.json", 4) == [
        "apply",
        "house",
        "/c/b.json",
        "--revision",
        "4",
    ]
    with pytest.raises(ValueError):
        studio.apply_args("house", "/c/b.json", -1)


def test_family_rows_group_search_and_mark_sources():
    from tetragon.families import catalog

    listing = {
        "builtins": catalog(),
        "custom": {
            "heritage-window": {
                "id": "heritage-window",
                "name": "Heritage window",
                "kind": "window",
                "revision": 3,
                "parameters": {"width_mm": 1200, "material": "Oak"},
            }
        },
    }
    groups = studio.family_rows(listing)
    assert [g[0] for g in groups][:4] == ["window", "door", "balcony", "wall"]
    windows = dict((k, rows) for k, _, rows in groups)["window"]
    assert windows[0]["source"] == "builtin" and windows[-1]["id"] == "heritage-window"
    custom = windows[-1]
    assert custom["revision"] == 3 and custom["title"] == "Heritage window"
    futura = next(r for r in windows if r["id"] == "idealcombi-futura-plus-window")
    assert futura["title"] == "IdealCombi Futura+" and futura["status"] == "reference"
    assert "kind" not in futura["parameters"] and futura["parameters"]["width_mm"] == 1188
    assert next(r for r in windows if r["id"] == "danish-casement")["title"] == "Danish casement"
    assert next(r for r in windows if r["id"].startswith("dk-dan"))["title"].startswith("DK ")
    oak = studio.family_rows(listing, "oak WINDOW")
    assert [[r["id"] for r in g[2]] for g in oak] == [["heritage-window"]]
    concept = studio.family_rows(listing, "vrögum concept")
    assert {r["id"] for _, _, rows in concept for r in rows} == {
        "vrogum-timber-window-concept",
        "vrogum-balcony-door-concept",
    }
    assert studio.family_rows(listing, "no such thing") == []
    assert studio.family_rows({}) == []


def test_form_values_changes_and_number_lists():
    fields = [
        {"name": "width_mm", "default": 1000, "placement": False},
        {"name": "rows", "default": 2, "placement": False},
        {"name": "offset_mm", "placement": True},
        {"name": "row_ratios", "default": None, "placement": False},
    ]
    base = studio.form_values(fields, {"width_mm": 1188, "offset_mm": 50})
    assert base == {"width_mm": 1188, "rows": 2, "row_ratios": None}
    assert studio.changed_fields({**base, "rows": 3}, base) == {"rows"}
    assert studio.parse_number_list("2, 1; 0.5,") == [2, 1, 0.5]
    assert studio.parse_number_list("3,4", integer=True) == [3, 4]
    assert studio.parse_number_list("  ") == []
    with pytest.raises(ValueError, match="Not a number: x"):
        studio.parse_number_list("1, x")
    with pytest.raises(ValueError):
        studio.parse_number_list("nan")
    assert studio.format_number_list([2.0, 1, 0.5]) == "2, 1, 0.5"
    assert studio.format_number_list(None) == ""


def test_save_family_payload_keeps_only_set_or_changed_parameters():
    fields = [
        {"name": "width_mm", "default": None},
        {"name": "rows", "default": 2},
        {"name": "columns", "default": 2},
        {"name": "material", "default": "Unspecified"},
        {"name": "product", "default": None},
        {"name": "sill_mm", "default": 900},
    ]
    source = {"width_mm": 1188, "material": "Timber", "product": {"series": "X"}, "evidence": {}}
    values = {"width_mm": 1200, "rows": 3, "columns": 2, "material": "Timber", "sill_mm": 900}
    payload = studio.save_family_payload("my-window", " Mine ", "window", source, values, fields)
    assert payload == {
        "id": "my-window",
        "name": "Mine",
        "kind": "window",
        "parameters": {
            "width_mm": 1200,
            "rows": 3,
            "material": "Timber",
            "product": {"series": "X"},
        },
    }
    bare = studio.save_family_payload(
        "w", "W", "window", source, values, fields, keep_product=False
    )
    assert "product" not in bare["parameters"] and "evidence" not in bare["parameters"]
    with pytest.raises(ValueError):
        studio.save_family_payload("9bad", "W", "window", source, values, fields)


def test_instance_element_and_unique_ids():
    parameters = {"kind": "window", "width_mm": 1188, "evidence": {"status": "design"}, "host": "x"}
    element = studio.instance_element(
        "window",
        "danish-casement",
        parameters,
        {"width_mm": 1200},
        {"host": "front", "offset_mm": 500, "sill_mm": 900},
        "window-1",
        "ground",
        "Casement",
    )
    assert element == {
        "width_mm": 1200,
        "evidence": {"status": "design"},
        "host": "front",
        "offset_mm": 500,
        "sill_mm": 900,
        "id": "window-1",
        "storey": "ground",
        "kind": "window",
        "family": "danish-casement",
        "name": "Casement",
    }
    with pytest.raises(ValueError):
        studio.instance_element("window", "f", {}, {}, {}, "1-bad", "ground")
    assert studio.unique_element_id(["window-1", "window-2"], "window") == "window-3"
    assert studio.unique_element_id([], "2 Gutter!") == "p-2-gutter-1"


def test_field_errors_split_field_and_cross_field_messages():
    by_field, general = studio.field_errors(
        [
            {"loc": ["width_mm"], "msg": "Input should be greater than 0"},
            {"loc": ["layers", 1, "thickness_mm"], "msg": "Field required"},
            {"loc": [], "msg": "Frame must leave a positive opening"},
        ]
    )
    assert by_field == {
        "width_mm": ["Input should be greater than 0"],
        "layers": ["1.thickness_mm: Field required"],
    }
    assert general == ["Frame must leave a positive opening"]


def test_insert_summary_names_the_placement_and_revision():
    project = {
        "revision": 4,
        "storeys": [{"id": "ground", "name": "Stueetage"}],
        "elements": [
            {
                "kind": "wall",
                "id": "front",
                "storey": "ground",
                "start": [0, 0],
                "end": [3000, 4000],
            },
            {"kind": "wall", "id": "up", "storey": "first", "start": [0, 0], "end": [1, 0]},
        ],
    }
    assert [w["id"] for w in studio.walls_on(project, "ground")] == ["front"]
    assert studio.wall_length(project["elements"][0]) == 5000
    window = {
        "kind": "window",
        "id": "w1",
        "storey": "ground",
        "host": "front",
        "offset_mm": 1200,
        "sill_mm": 900,
    }
    text = studio.insert_summary(window, project, "Danish casement")
    assert text.startswith("Add window w1 (Danish casement) on Stueetage in wall front at 1 200 mm")
    assert "Revision 4 → 5" in text
    gutter = {"kind": "gutter", "id": "g", "storey": "ground", "path": [[0, 0, 0], [3000, 4000, 0]]}
    assert "along 2 points, 5 000 mm" in studio.insert_summary(gutter, project)
    balcony = {
        "kind": "balcony",
        "id": "b",
        "storey": "ground",
        "origin": [10, 20],
        "rotation_deg": 90,
    }
    assert "at (10 mm, 20 mm), rotated 90°" in studio.insert_summary(balcony, project)


def test_cli_errors_from_pydantic_read_as_plain_sentences():
    raw = (
        "1 validation error for Project\n  Value error, w9: opening extends above wall "
        "[type=value_error, input_value={'schema_version': 1, 'id...rooms': [], 'notes': ''}, "
        "input_type=dict]\n    For further information visit "
        "https://errors.pydantic.dev/2.14/v/value_error"
    )
    stderr = json.dumps({"error": raw, "type": "ValidationError"})
    assert studio.parse_cli_result(1, "", stderr) == (False, "w9: opening extends above wall")
    located = (
        "2 validation errors for list[...]\n0.window.width_mm\n  Input should be greater than 0 "
        "[type=greater_than, input_value=-5, input_type=int]\n    For further information visit "
        "https://errors.pydantic.dev/2.14/v/greater_than\n0.window.host\n  Field required "
        "[type=missing, input_value={}, input_type=dict]"
    )
    message = studio.parse_cli_result(1, "", json.dumps({"error": located}))[1]
    assert (
        message
        == "0.window.width_mm: Input should be greater than 0; 0.window.host: Field required"
    )
    # Other errors pass through unchanged.
    plain = json.dumps({"error": "Revision conflict; reload the project before changing it"})
    assert studio.parse_cli_result(1, "", plain)[1].startswith("Revision conflict")
