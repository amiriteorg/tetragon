"""The build worker's independent parts, each run in a FreeCAD process of its own.

Private entry points, like tetragon.worker: they receive filenames, never executable source.
A part only saves time. One that fails, or cannot start, is done again in the worker's own
process, so a build gives the same outputs and the same errors either way.

The room audit reads only the project, so it runs while the model is built. Each sheet is drawn
in a process of its own from a snapshot of the shapes the build left, taken before any export
tessellates them; the worker meanwhile writes the render mesh and the IFC.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

# Sheets drawn at once. Each process holds the whole model, several hundred megabytes for a
# large building, so the count stays below the host's cores and under a fixed ceiling.
MAX_SHEET_PROCESSES = 12


# On macOS a part runs clamped to utility QoS, which keeps the worker's exports, the build's
# critical path, on the fastest cores while the parts take the others.
CLAMP = ["/usr/sbin/taskpolicy", "-c", "utility"] if Path("/usr/sbin/taskpolicy").exists() else []


# What a FreeCAD process of Tetragon's inherits: no API keys, no unrelated environment.
FREECAD_ENVIRONMENT = {"PATH", "HOME", "TMPDIR", "LANG", "LC_ALL", "SYSTEMROOT"}


def freecad_environment(environ):
    """The environment Tetragon runs FreeCAD's Python with (the build's worker, a live
    model's sheets): the few variables it needs, Tetragon on its path, Qt offscreen."""
    env = {k: v for k, v in environ.items() if k in FREECAD_ENVIRONMENT}
    env.update(
        {
            "PYTHONPATH": str(Path(__file__).resolve().parent.parent),
            "QT_QPA_PLATFORM": "offscreen",
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
    )
    return env


def sheet_processes(jobs):
    return max(1, min(jobs, (os.cpu_count() or 2) - 1, MAX_SHEET_PROCESSES))


class Parts:
    """The parts' scratch directory in the build's output, removed with any part still running."""

    def __init__(self, output):
        self.path = Path(tempfile.mkdtemp(prefix=".parts-", dir=output))
        self.processes = []
        self.lock = threading.Lock()

    def run(self, part, job, result):
        """Run one part to its end; its result, or None if it failed."""
        with self.lock:
            if self.path is None:
                return None
            with (self.path / (result.stem + ".log")).open("w") as log:
                try:
                    process = subprocess.Popen(
                        [
                            *CLAMP,
                            sys.executable,
                            "-m",
                            "tetragon.subtasks",
                            part,
                            str(job),
                            str(result),
                        ],
                        stdin=subprocess.DEVNULL,
                        stdout=log,
                        stderr=subprocess.STDOUT,
                    )
                except OSError:
                    return None
            self.processes.append(process)
        if process.wait():
            return None
        try:
            outcome = json.loads(result.read_text())
        except (OSError, ValueError):
            return None
        return outcome if outcome.get("ok") else None

    def close(self):
        with self.lock:
            path, self.path = self.path, None
            for process in self.processes:
                if process.poll() is None:
                    process.kill()
                    process.wait()
        if path is not None:
            shutil.rmtree(path, ignore_errors=True)


class RoomAudit:
    """audit_rooms(project) in its own process, started before the model is built."""

    def __init__(self, parts, request_path):
        self.outcome = None
        target = parts.path / "rooms.json"

        def run():
            self.outcome = parts.run("rooms", request_path, target)

        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()

    def audit(self, project):
        self.thread.join()
        if self.outcome is not None:
            return self.outcome["audit"]
        from tetragon.room_audit import audit_rooms

        return audit_rooms(project)


class Sheets:
    """Every drawing drawn in its own process, with its PDF page, and the drawing set once all
    are drawn. Started as soon as the model is saved; `drawn` maps each sheet's inputs_digest
    (see tetragon.native_sheets) to its SVG once `wait` returns."""

    def __init__(self, parts, objects, project, pdf, existing=None):
        """`existing`: the building as it stood (tetragon.phasing), by id, where a view draws
        from it."""
        import Part

        from tetragon import phasing
        from tetragon.native_sheets import inputs_digest

        self.parts, self.drawn = parts, {}
        self.base = parts.path
        self.snapshot = self.base / "model.brep"
        Part.makeCompound([o.Shape for o in objects.values()]).exportBinary(str(self.snapshot))
        self.ids = list(objects)
        self.existing = self.existing_ids = None
        if existing:
            self.existing = self.base / "existing.brep"
            shapes = [o.Shape for o in existing.values()]
            Part.makeCompound(shapes).exportBinary(str(self.existing))
            self.existing_ids = list(existing)
        current = {id: o.Proxy.current_spec(o) for id, o in objects.items()}
        model = json.loads(json.dumps(project))
        model["elements"] = [current.get(e["id"], e) for e in model["elements"]]
        model_path = self.base / "project.json"
        model_path.write_text(json.dumps(model))
        self.jobs = {}
        for index, page in enumerate(project["drawings"]):
            # As a sheet view holds them: a distance property and an integer scale.
            drawing = json.loads(json.dumps(page))
            drawing["position_mm"] = float(drawing["position_mm"])
            drawing["scale"] = int(drawing["scale"])
            needs_ex = self.existing and phasing.needs_existing(model, drawing)
            self.jobs[page["id"]] = dict(
                index=index,
                snapshot=str(self.snapshot),
                ids=self.ids,
                existing=str(self.existing) if needs_ex else None,
                existing_ids=self.existing_ids if needs_ex else None,
                project=str(model_path),
                drawing=drawing,
                page=page,
                svg=str(self.base / f"sheet-{index}.svg"),
                pdf=str(self.base / f"sheet-{index}.pdf") if pdf else None,
                key=inputs_digest(self.ids, drawing, model),
            )
        self.set_pdf = self.base / "drawing-set.pdf" if pdf and self.jobs else None
        self.title = project["name"]
        self.svgs = {}
        self.seconds = {}  # each view's drawing time, by drawing id (the report's timings_s)
        self.pool = ThreadPoolExecutor(sheet_processes(len(self.jobs)))
        # The slowest drawings start first.
        order = sorted(self.jobs.values(), key=lambda job: weight(job["drawing"]))
        self.futures = [self.pool.submit(self.draw_elsewhere, job) for job in order]
        if self.set_pdf:
            self.futures.append(self.pool.submit(self.draw_set, list(self.futures)))

    def draw_elsewhere(self, job):
        import time

        with self.parts.lock:
            base = self.parts.path
        if base is None:
            return
        path = base / f"sheet-{job['index']}.json"
        try:
            path.write_text(json.dumps(job))
        except OSError:
            return
        started = time.monotonic()
        ran = self.parts.run("sheet", path, path.with_suffix(".done"))
        self.seconds[job["page"]["id"]] = round(time.monotonic() - started, 2)
        if ran is None:
            return
        try:
            svg = Path(job["svg"]).read_text(encoding="utf-8")
        except (OSError, ValueError):
            return
        self.svgs[job["page"]["id"]] = self.drawn[job["key"]] = svg

    def draw_set(self, sheets):
        for future in sheets:
            future.result()
        with self.parts.lock:
            base = self.parts.path
        if base is None:
            self.set_pdf = None
            return
        jobs = sorted(self.jobs.values(), key=lambda job: job["index"])
        path = base / "drawing-set.json"
        if len(self.svgs) == len(jobs):
            pages = [dict(page=job["page"], svg=job["svg"]) for job in jobs]
            try:
                path.write_text(
                    json.dumps(dict(pages=pages, title=self.title, pdf=str(self.set_pdf)))
                )
            except OSError:
                self.set_pdf = None
                return
            if self.parts.run("set", path, path.with_suffix(".done")) is not None:
                return
        self.set_pdf = None

    def close(self):
        self.pool.shutdown(wait=True, cancel_futures=True)

    def wait(self):
        for future in self.futures:
            future.result()
        self.pool.shutdown()
        return self

    def draw(self, ids, drawing, project):
        """A sheet whose process failed, or whose view's inputs differ from its job's, drawn
        here from a fresh copy of the snapshot. None if it fails: the view then draws it, and
        reports its error, as it always has."""
        try:
            return draw(
                self.snapshot, self.ids, ids, drawing, project, self.existing, self.existing_ids
            )
        except Exception:
            return None

    def place_page(self, view, path):
        """Move the page drawn with the sheet to `path` if it shows the view's own SVG."""
        job = self.jobs.get(view.TetragonDrawingId)
        if not job or not job["pdf"] or self.svgs.get(job["page"]["id"]) != view.Symbol:
            return False
        if not Path(job["pdf"]).is_file():
            return False
        shutil.move(job["pdf"], path)
        return True

    def place_set(self, pages, path):
        """Move the drawing set to `path` if it holds exactly these pages' SVGs, in order."""
        jobs = sorted(self.jobs.values(), key=lambda job: job["index"])
        if not self.set_pdf or not self.set_pdf.is_file():
            return False
        if [d["id"] for d, _, _ in pages] != [j["page"]["id"] for j in jobs]:
            return False
        if any(self.svgs.get(d["id"]) != view.Symbol for d, _, view in pages):
            return False
        shutil.move(self.set_pdf, path)
        return True


def weight(drawing):
    """Sections cut and fuse the most solids; painted views come next (typical: 7–10 s, 2–3 s)."""
    painted = drawing.get("presentation") and (
        drawing["kind"] in ("elevation", "site", "axonometric")
        or drawing.get("plan_mode") == "roof"
    )
    return 0 if drawing["kind"] == "section" else 1 if painted else 2


def load(snapshot, ids):
    import Part

    shapes = Part.Shape()
    shapes.importBinary(str(snapshot))
    return {id: SimpleNamespace(Shape=s) for id, s in zip(ids, shapes.childShapes(), strict=True)}


def draw(snapshot, snapshot_ids, ids, drawing, project, existing=None, existing_ids=None):
    from tetragon.drawings import drawing_svg
    from tetragon.native_sheets import phase_selection

    objects = load(snapshot, snapshot_ids)
    stood = load(existing, existing_ids) if existing else None
    selected, styles, occluders = phase_selection(ids, drawing, project, objects, stood)
    return drawing_svg(selected, drawing, project["name"], project, styles, occluders)


def watch_parent():
    """End this part when the worker that started it has gone, killed or timed out."""
    parent = os.getppid()

    def check():
        while os.getppid() == parent:
            time.sleep(1)
        os._exit(1)

    threading.Thread(target=check, daemon=True).start()


def main():
    part, job, result = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
    watch_parent()
    os.nice(10)  # The worker's own exports are on the build's critical path.
    if part != "set":
        from tetragon.freecad_native import bootstrap, serial_parts

        bootstrap()
        serial_parts()  # the parts run side by side already
    outcome = {"ok": True}
    try:
        if part == "rooms":
            from tetragon.phasing import proposal
            from tetragon.room_audit import audit_rooms

            outcome["audit"] = audit_rooms(proposal(json.loads(job.read_text())["project"]))
        elif part == "sheet":
            job = json.loads(job.read_text())
            project = json.loads(Path(job["project"]).read_text())
            svg = draw(
                job["snapshot"],
                job["ids"],
                job["ids"],
                job["drawing"],
                project,
                job.get("existing"),
                job.get("existing_ids"),
            )
            Path(job["svg"]).write_text(svg, encoding="utf-8")
            if job["pdf"]:
                from tetragon.native_sheets import write_pdf

                page = job["page"]
                write_pdf([(page, None, SimpleNamespace(Symbol=svg))], job["pdf"], page["title"])
        elif part == "set":
            from tetragon.native_sheets import write_pdf

            job = json.loads(job.read_text())
            pages = [
                (p["page"], None, SimpleNamespace(Symbol=Path(p["svg"]).read_text("utf-8")))
                for p in job["pages"]
            ]
            write_pdf(pages, job["pdf"], job["title"])
        else:
            raise ValueError(f"Unknown part: {part}")
    except Exception as exc:
        import traceback

        traceback.print_exc(file=sys.stderr)
        outcome = {"ok": False, "error": str(exc)}
    result.write_text(json.dumps(outcome))
    return 0 if outcome["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
