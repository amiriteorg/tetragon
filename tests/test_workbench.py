import sys
from pathlib import Path
from types import SimpleNamespace

from tetragon import workbench


def test_restore_preserves_native_providers_and_restores_python_elements(monkeypatch):
    observers, restored, styled = [], [], []
    monkeypatch.setattr(workbench, "_observer", None)
    monkeypatch.setitem(
        sys.modules,
        "tetragon.freecad_native",
        SimpleNamespace(bootstrap=lambda: None, style_object=styled.append),
    )
    monkeypatch.setitem(
        sys.modules, "FreeCAD", SimpleNamespace(addDocumentObserver=observers.append)
    )
    for module, name in [
        ("ArchComponent", "ViewProviderComponent"),
        ("ArchBuildingPart", "ViewProviderBuildingPart"),
        ("ArchSite", "_ViewProviderSite"),
    ]:
        monkeypatch.setitem(sys.modules, module, SimpleNamespace(**{name: restored.append}))
    group = SimpleNamespace(TypeId="App::DocumentObjectGroup", ViewObject=SimpleNamespace())
    native = SimpleNamespace(
        TypeId="Part::Feature", TetragonId="reference", ViewObject=SimpleNamespace(Visibility=False)
    )
    pending = SimpleNamespace(
        TypeId="PartDesign::FeaturePython",
        TetragonId="wall",
        Shape=SimpleNamespace(isNull=lambda: False, Solids=[object()]),
        ViewObject=SimpleNamespace(Proxy=None, Visibility=False),
    )
    existing = SimpleNamespace(
        TypeId="PartDesign::FeaturePython",
        TetragonId="hidden_wall",
        ViewObject=SimpleNamespace(Proxy=object(), Visibility=False),
    )
    workbench.install_observer()
    observers[0].restore(SimpleNamespace(Objects=[group, native, pending, existing]))
    assert restored == [pending.ViewObject]
    assert styled == [pending]
    assert pending.ViewObject.Visibility
    assert not native.ViewObject.Visibility and not existing.ViewObject.Visibility


def test_restore_defers_material_styling_until_native_shape_is_loaded(monkeypatch):
    observers, styled = [], []
    monkeypatch.setattr(workbench, "_observer", None)
    monkeypatch.setitem(
        sys.modules,
        "tetragon.freecad_native",
        SimpleNamespace(bootstrap=lambda: None, style_object=styled.append),
    )
    monkeypatch.setitem(
        sys.modules, "FreeCAD", SimpleNamespace(addDocumentObserver=observers.append)
    )
    for module, name in [
        ("ArchComponent", "ViewProviderComponent"),
        ("ArchBuildingPart", "ViewProviderBuildingPart"),
        ("ArchSite", "_ViewProviderSite"),
    ]:
        monkeypatch.setitem(
            sys.modules,
            module,
            SimpleNamespace(**{name: lambda view: setattr(view, "Proxy", object())}),
        )
    pending = SimpleNamespace(
        TypeId="PartDesign::FeaturePython",
        TetragonId="roof",
        Shape=SimpleNamespace(isNull=lambda: True, Solids=[]),
        ViewObject=SimpleNamespace(Proxy=None, Visibility=False),
    )
    document = SimpleNamespace(Objects=[pending])
    workbench.install_observer()
    observers[0].restore(document)
    assert styled == [] and pending.ViewObject.Proxy is None
    pending.Shape = SimpleNamespace(isNull=lambda: False, Solids=[object()])
    observers[0].restore(document)
    assert styled == [pending] and pending.ViewObject.Visibility
    # A later user colour/visibility choice must not be reset by recomputation.
    pending.ViewObject.Visibility = False
    observers[0].restore(document)
    assert styled == [pending] and not pending.ViewObject.Visibility


def test_commands_use_custom_icons_and_register_the_studio(monkeypatch):
    added = {}
    monkeypatch.setitem(
        sys.modules,
        "FreeCADGui",
        SimpleNamespace(addCommand=lambda name, command: added.__setitem__(name, command)),
    )
    names = workbench.register()
    assert names[0] == "Tetragon_Studio"
    assert set(names) == {
        "Tetragon_Studio",
        "Tetragon_Browser",
        "Tetragon_Open",
        "Tetragon_Build",
        "Tetragon_Inspect",
        "Tetragon_Audit",
        "Tetragon_Package",
        "Tetragon_Families",
        "Tetragon_SetupEnvironment",
    }
    for name in names:
        resources = added[name].GetResources()
        pixmap = Path(resources["Pixmap"])
        assert pixmap == workbench.ICONS / f"{name}.svg" and pixmap.is_file()
        assert pixmap.read_text().startswith("<svg")
    assert (workbench.ICONS / "Tetragon.svg").is_file()


def test_studio_command_toggles_the_panel(monkeypatch):
    calls = []
    monkeypatch.setitem(
        sys.modules, "tetragon_studio", SimpleNamespace(toggle=lambda: calls.append(1))
    )
    workbench.Studio().Activated()
    assert calls == [1]


def test_browser_command_toggles_the_project_browser(monkeypatch):
    calls = []
    monkeypatch.setitem(sys.modules, "tetragon_studio", SimpleNamespace())
    monkeypatch.setitem(
        sys.modules, "tetragon_live", SimpleNamespace(toggle=lambda: calls.append(1))
    )
    workbench.ProjectBrowser().Activated()
    assert calls == [1]


def test_every_tool_handles_the_events_its_view_sends():
    """Tool.on_move and on_button call the tool's move and click: a tool without them raises in
    the 3D view's event callback at every mouse move, and the view then drops the ribbon's next
    click (Demolish did, 2026-12-07). Read from source: the workbench imports FreeCAD."""
    import ast
    from pathlib import Path

    source = Path(__file__).resolve().parents[1] / "freecad" / "Tetragon" / "tetragon_place.py"
    classes = {c.name: c for c in ast.parse(source.read_text()).body if isinstance(c, ast.ClassDef)}

    def methods(name):
        node = classes.get(name)
        if node is None:
            return set()
        own = {f.name for f in node.body if isinstance(f, ast.FunctionDef)}
        for base in node.bases:
            own |= methods(base.id) if isinstance(base, ast.Name) else set()
        return own

    def is_tool(name):
        node = classes.get(name)
        return node is not None and any(
            isinstance(b, ast.Name) and (b.id == "Tool" or is_tool(b.id)) for b in node.bases
        )

    bases = {b.id for c in classes.values() for b in c.bases if isinstance(b, ast.Name)}
    # The tools a command starts: abstract bases (SelectionTool, LibraryTool) leave the events
    # to their subclasses.
    tools = [name for name in classes if is_tool(name) and name not in bases]
    assert len(tools) > 30
    missing = {name: {"move", "click"} - methods(name) for name in tools}
    assert not {k: v for k, v in missing.items() if v}, missing


def test_the_workbench_leaves_freecads_standard_toolbars_out():
    """FreeCAD's Python workbench starts with a copy of its standard toolbars (File, Edit with
    the document's Undo, Workbench, View…); Tetragon's leaves them all out, and offers its own
    switcher in the ribbon when FreeCAD's was a toolbar."""

    class Bench:
        def __init__(self, names):
            self.names = list(names)

        def listToolbars(self):
            return list(self.names)

        def removeToolbar(self, name):
            self.names.remove(name)

    standard = ["File", "Edit", "Clipboard", "Workbench", "Macro", "View", "Structure", "Help"]
    bench = Bench(standard)
    assert workbench.bare_toolbars(bench) == standard
    assert bench.names == [] and workbench._layout["switcher"] is True
    assert workbench.bare_toolbars(Bench(["File", "View"])) == ["File", "View"]
    assert workbench._layout["switcher"] is False  # FreeCAD's switcher is in its menu bar
