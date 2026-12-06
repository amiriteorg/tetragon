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
