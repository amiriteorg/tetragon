import json
import math
import os
import re
import shutil
import subprocess
from pathlib import Path
from xml.etree import ElementTree

import pytest

from tetragon.config import Settings
from tetragon.engine import FreeCADError, build
from tetragon.geometry2d import offset_ring
from tetragon.models import Project
from tetragon.storage import Workspace

pytestmark = pytest.mark.freecad


def test_bootstrap_keeps_the_callers_namespace(settings):
    """FreeCAD runs its start-up script in __main__. 26.3's then deletes every module bound
    there, the caller's imports included, and the helper names it used itself (Path)."""
    runtime_check(
        settings,
        r"""
import json, math, sys
from pathlib import Path
from tetragon.freecad_native import bootstrap
def utils(): return 'mine'
names = dict(json=json, math=math, sys=sys, Path=Path, utils=utils)
App = bootstrap()
for name, value in names.items():
    assert globals().get(name) is value, f'import FreeCAD removed or replaced {name}'
assert App.Version()[0] and bootstrap() is App
""",
    )


def test_a_trim_whose_faces_nearly_touch_stays_valid(settings):
    """A dormer cheek under its dormer roof (local mm, a floor at 8400): OCC 8.0's plain cut
    left a 0.55 mm² face whose wire crosses itself; 7.8's was valid. The roof only touches."""
    runtime_check(
        settings,
        r"""
from tetragon.freecad_native import bootstrap, sweep_shape, trimmed
bootstrap()
cheek = dict(path=[[40857.832, 15607.906, 0.0], [40880.6974, 15663.3783, 0.0]],
    profile=[[851.0, 1533.779], [2656.4, 3108.256], [2656.4, 3228.256], [851.0, 3228.256]])
roof = dict(path=[[40392.8119, 15713.055, 3275.0753], [40396.7824, 15722.6876, 3215.9868]],
    profile=[[0.0, 0.0], [-0.0, 1045.889], [2448.34, 1045.889], [2240.086, 0.0]])
raw, cutter = sweep_shape(cheek, 8400.0), sweep_shape(roof, 8400.0)
assert raw.BoundBox.intersect(cutter.BoundBox)
shape = trimmed(raw, cutter)
assert shape.isValid() and len(shape.Solids) == 1, 'Trim left an invalid cheek'
assert abs(shape.Volume - raw.Volume) < 1, shape.Volume - raw.Volume
""",
    )


def test_sheet_text_keeps_its_width_whatever_size_qt_lays_it_out_at(settings):
    """Qt's SVG renderer laid each run out at 100 units up to 6.8 and at its nominal size from
    6.9; at a sheet's 7 mm, macOS's system font then tracks a title 26 % wider (FreeCAD 26.3).
    qt_text() restores the 100-unit layout: a 7 mm run inks what a 100-unit one scaled does."""
    out = runtime_check(
        settings,
        r"""
from tetragon.freecad_native import bootstrap
bootstrap()
from PySide import QtCore, QtGui, QtSvg
from tetragon.sheet_composition import qt_text
app = QtGui.QApplication.instance() or QtGui.QApplication([])
T = 'Facader mod Testervej (69 og 67A), med nye altaner'
def width(body):
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="420mm" height="30mm" viewBox="0 0 420 30">{body}</svg>'
    image = QtGui.QImage(4200, 300, QtGui.QImage.Format_ARGB32)
    image.fill(QtCore.Qt.white)
    painter = QtGui.QPainter(image)
    QtSvg.QSvgRenderer(QtCore.QByteArray(svg.encode())).render(painter, QtCore.QRectF(0, 0, 4200, 300))
    painter.end()
    inked = [x for x in range(0, 4200, 2) if any(image.pixelColor(x, y).lightness() < 128 for y in range(100, 260, 4))]
    return inked[-1] - inked[0]
small = width(qt_text(f'<text x="16" y="22" font-family="sans-serif" font-size="7" font-weight="700">{T}</text>'))
large = width(f'<g transform="scale(0.07)"><text x="228.57" y="314.29" font-family="sans-serif" font-size="100" font-weight="700">{T}</text></g>')
assert abs(small - large) <= 0.01 * large, (small, large)
print(small, large)
""",
    )
    assert out.strip()


def test_danish_joinery_native_unequal_panes_bars_and_panel_leaves(settings):
    runtime_check(
        settings,
        r"""
from tetragon.freecad_native import bootstrap, opening_shape
from tetragon.render_mesh import material_role
App=bootstrap()
wall=dict(start=[0,0],end=[6000,0],thickness_mm=480,base_mm=0)
base=dict(id='w',kind='window',width_mm=1360,height_mm=1600,depth_mm=100,
 frame_mm=60,columns=2,rows=1,mullion_mm=40,glass_mm=24,sash_mm=20,
 sill_projection_mm=0,offset_mm=0,sill_mm=0,column_ratios=[1,2],
 glazing_bars=dict(vertical=[.5],horizontal=[.5],width_mm=24,depth_mm=8))
shape=opening_shape(base,wall,0)
assert shape.isValid() and len(shape.Solids)==5
assert abs(shape.Solids[2].BoundBox.XLength-360)<1e-6, 'Unequal fag widths ignored'
assert abs(shape.Solids[4].BoundBox.XLength-760)<1e-6
plain=opening_shape({**base,'glazing_bars':None},wall,0)
expected=2*8*24*(360+1440-24)
assert abs(shape.Solids[1].Volume-plain.Solids[1].Volume-expected)<1e-5, 'Applied bars absent or double counted'
for i,a in enumerate(shape.Solids):
 assert a.isValid()
 assert material_role(base,i,5)==('glass' if i in (2,4) else 'joinery')
 for b in shape.Solids[i+1:]:
  assert a.common(b).Volume<1e-5, 'Joinery and glass intersect'
# Without a sash, bars belong to the main frame and never become glass.
no_sash=opening_shape({**base,'sash_mm':0},wall,0)
assert no_sash.isValid() and len(no_sash.Solids)==3
assert all(material_role({**base,'sash_mm':0},i,3)=='glass' for i in (1,2))
door=dict(id='d',kind='door',width_mm=1600,height_mm=2400,depth_mm=100,
 frame_mm=60,leaf_mm=45,panels=3,panel_recess_mm=8,door_type='panel',
 leaves=2,leaf_ratios=[2,1],meeting_gap_mm=3,offset_mm=0,sill_mm=0)
double=opening_shape(door,wall,0)
assert double.isValid() and len(double.Solids)==3, 'Panel leaves fused or missing'
left,right=double.Solids[1:]
assert abs(left.BoundBox.XLength/right.BoundBox.XLength-2)<1e-6
assert abs(right.BoundBox.XMin-left.BoundBox.XMax-3)<1e-6
assert all(material_role(door,i,3)=='joinery' for i in range(3))
for i,a in enumerate(double.Solids):
 for b in double.Solids[i+1:]: assert a.common(b).Volume<1e-5
""",
    )


def test_legacy_joinery_geometry_contract(settings):
    runtime_check(
        settings,
        r"""
import json,sys
from tetragon.freecad_native import bootstrap,opening_shape
bootstrap()
from pathlib import Path
expected=json.loads(Path(sys.argv[1]).read_text())
specs=json.loads(Path(sys.argv[2]).read_text())
wall=dict(start=[0,0],end=[6000,0],thickness_mm=480,base_mm=0)
for spec in specs:
 shape=opening_shape(spec,wall,0); golden=expected[spec['family']]
 assert shape.isValid()
 assert len(shape.Solids)==len(golden['solids']), spec['family']
 assert abs(shape.Volume-golden['volume_mm3'])<1e-3, spec['family']
 for solid,g in zip(shape.Solids,golden['solids']):
  assert abs(solid.Volume-g['volume_mm3'])<1e-3
  b=solid.BoundBox
  assert all(abs(a-c)<1e-6 for a,c in zip([b.XMin,b.YMin,b.ZMin,b.XMax,b.YMax,b.ZMax],g['bounds_mm']))
""",
        Path(__file__).parent / "fixtures/legacy-joinery-geometry.json",
        Path(__file__).parent / "fixtures/legacy-joinery-specs.json",
    )


@pytest.mark.parametrize("rotation", [0, 37, 90])
def test_unequal_door_plan_live_resize_and_native_restore(settings, tmp_path, rotation):
    import json
    import math

    from tetragon.models import Door

    angle = math.radians(rotation)
    d = Door(
        id="door",
        storey="ground",
        host="wall",
        offset_mm=800,
        width_mm=2000,
        height_mm=2400,
        door_type="glazed",
        leaves=2,
        leaf_ratios=[2, 1],
        meeting_gap_mm=3,
        sidelight_width_mm=400,
        sidelight_side="left",
        transom_height_mm=400,
        swing="out",
        glazing_bars={"horizontal": [0.5]},
        transom_glazing_bars={"vertical": [0.5]},
    )
    project = Project.model_validate(
        dict(
            id="joinery",
            name="Joinery regression",
            storeys=[dict(id="ground", name="Ground", elevation_mm=0, height_mm=3000)],
            elements=[
                dict(
                    id="wall",
                    kind="wall",
                    storey="ground",
                    role="exterior",
                    start=[200, 300],
                    end=[200 + 6000 * math.cos(angle), 300 + 6000 * math.sin(angle)],
                    thickness_mm=480,
                    height_mm=3000,
                ),
                d.model_dump(),
            ],
            drawings=[
                dict(
                    id="plan",
                    title="Unequal leaves",
                    kind="plan",
                    axis="z",
                    position_mm=1200,
                    paper="A1",
                    scale=20,
                    detail="architectural",
                )
            ],
        )
    )
    runtime_check(
        settings,
        r"""
import json,sys,math,re
from pathlib import Path
from xml.etree import ElementTree as ET
from tetragon.freecad_native import bootstrap,build_document
from tetragon.native_sheets import create_pages
from tetragon.opening_layout import door_columns
App=bootstrap()
project=json.loads(sys.argv[1]);out=Path(sys.argv[2])
doc,objects,report=build_document(project)
pages=create_pages(doc,objects,project,out)
door,wall=objects['door'],objects['wall']
def check(door,view):
 assert door.Shape.isValid() and len(door.Shape.Solids)==13
 assert door.Shape.common(wall.Shape).Volume<1e-4
 spec=door.Proxy.current_spec(door)
 leaves=[c for c in door_columns(spec) if c['role']=='leaf']
 swings=[e for e in ET.fromstring(view.Symbol).iter() if e.get('class')=='door-swing']
 paths=[e for e in ET.fromstring(view.Symbol).iter() if e.get('class')=='door-leaf']
 assert len(swings)==2 and len(paths)==2, 'Fixed sidelight must never swing'
 for column,path in zip(leaves,paths):
  nums=[float(x) for x in re.findall(r'-?\d+(?:\.\d+)?',path.get('d'))]
  assert abs(math.dist(nums[-4:-2],nums[-2:])-column['width_mm']/20)<.02
  # Each opening tip lies outward of the host, regardless of rotation.
  ux=math.cos(float(sys.argv[3]));uy=math.sin(float(sys.argv[3]))
  delta=[nums[-2]-nums[-4],nums[-1]-nums[-3]]
  assert delta[0]*uy+delta[1]*ux>0
 # Transom frames meet over the operating gap, with no slit or overlap.
 spec['offset_mm']=0;spec['sill_mm']=0
 from tetragon.freecad_native import opening_shape
 flat=opening_shape(spec,dict(start=[0,0],end=[6000,0],thickness_mm=480,base_mm=0),0)
 assert abs(flat.Solids[9].BoundBox.XMax-flat.Solids[11].BoundBox.XMin)<1e-6
 for i,a in enumerate(flat.Solids):
  for b in flat.Solids[i+1:]: assert a.common(b).Volume<1e-5
check(door,pages[0][2])
door.Width=2300;doc.recompute()
check(door,pages[0][2])
volume=door.Shape.Volume
filename=out/'joinery.FCStd';doc.saveAs(str(filename));App.closeDocument(doc.Name)
doc=App.openDocument(str(filename));doc.recompute()
objects={o.TetragonId:o for o in doc.Objects if hasattr(o,'TetragonId')}
door,wall=objects['door'],objects['wall']
view=doc.getObject('View_plan');check(door,view)
assert abs(door.Shape.Volume-volume)<1e-3
App.closeDocument(doc.Name)
""",
        json.dumps(project.model_dump(mode="json")),
        tmp_path,
        angle,
    )


def runtime_check(settings, code, *args):
    env = {
        key: value for key, value in os.environ.items() if key in {"HOME", "PATH", "TMPDIR", "LANG"}
    }
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
    env["QT_QPA_PLATFORM"] = "offscreen"
    result = subprocess.run(
        [str(settings.freecad_python), "-c", code, *map(str, args)],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def test_the_elevation_depth_buffer_is_the_triangle_by_triangle_one(settings):
    """elevation_ink.depth_buffer batches triangles by size (4-5x faster on a facade's 60 000)
    and gives exactly the buffer the loop it replaced gave (tests/depth_buffer_check.py, in
    FreeCAD's Python for its numpy)."""
    check = Path(__file__).with_name("depth_buffer_check.py")
    assert "same as the loop" in runtime_check(settings, check.read_text())


@pytest.mark.parametrize("architectural", [False, True])
def test_projection_rotation_preserves_analytic_surfaces(settings, architectural):
    runtime_check(
        settings,
        """
import sys
from types import SimpleNamespace
from collections import Counter
from tetragon.freecad_native import bootstrap
App=bootstrap()
import Part,TechDraw
from tetragon.drawings import drawing_svg
source=Part.makeCompound([Part.makeBox(100,200,300),Part.makeCylinder(15,250)])
before=([tuple(v.Point) for v in source.Vertexes], source.Volume)
types=Counter(type(f.Surface).__name__ for f in source.Faces)
original=TechDraw.projectToSVG
def checked(shape,*args):
 assert Counter(type(f.Surface).__name__ for f in shape.Faces)==types, 'Rigid projection converted analytic surfaces to splines'
 assert abs(shape.Volume-source.Volume)<1e-5
 return original(shape,*args)
TechDraw.projectToSVG=checked
for axis in ['x','y']:
 for sign in [-1,1]:
  drawing=dict(id='elevation',title='Elevation',kind='elevation',axis=axis,direction=sign,
    position_mm=0,scale=10,paper='A3',detail='architectural' if sys.argv[1]=='True' else 'basic')
  project=dict(name='Test',revision=0,elements=[dict(id='shape',kind='sweep',storey='ground')],
    storeys=[dict(id='ground',name='Ground',elevation_mm=0,height_mm=3000)])
  svg=drawing_svg({'shape':SimpleNamespace(Shape=source)},drawing,'Test',project)
  assert '<path' in svg
  if drawing['detail']=='basic':
   # The title block's corner: the sheet number once the view is on one.
   assert '>TETRAGON</text>' in svg
   numbered=drawing_svg({'shape':SimpleNamespace(Shape=source)},dict(drawing,sheet_number='A-102'),'Test',project)
   assert '>A-102</text>' in numbered and '>TETRAGON</text>' not in numbered
assert ([tuple(v.Point) for v in source.Vertexes], source.Volume)==before, 'Projection mutated the source geometry'
""",
        str(architectural),
    )


def test_three_fag_door_native_panels_and_live_width(settings, project_data):
    import json

    from tetragon.models import Door

    door = Door(
        id="three_fag",
        storey="ground",
        host="wall",
        offset_mm=3000,
        width_mm=1800,
        height_mm=2450,
        door_type="glazed",
        leaves=2,
        transom_height_mm=420,
        sidelight_width_mm=560,
        sidelight_side="right",
    )
    project_data["elements"].append(door.model_dump(mode="json"))
    project_data["drawings"] = [
        dict(
            id="fag_plan",
            title="Fag plan",
            kind="plan",
            axis="z",
            position_mm=1200,
            detail="architectural",
            paper="A3",
            scale=20,
        )
    ]
    project = Project.model_validate(project_data)
    runtime_check(
        settings,
        r"""
import sys,json,math,re
from xml.etree import ElementTree as ET
from tetragon.freecad_native import build_document,bootstrap,opening_shape
from tetragon.drawings import drawing_svg
App=bootstrap()
project=json.loads(sys.argv[1])
doc,objects,report=build_document(project)
door=objects['three_fag'];wall=objects['wall']
assert door.Shape.isValid() and len(door.Shape.Solids)==13
assert door.Shape.common(wall.Shape).Volume<1
assert door.SidelightWidth.Value==560
solids=door.Shape.Solids
assert solids[6].BoundBox.XMax>solids[4].BoundBox.XMax
assert abs(solids[6].BoundBox.XLength-440)<1e-6
assert all(solids[i].BoundBox.YLength==24 for i in range(2,13,2))
svg=ET.fromstring(drawing_svg(objects,project['drawings'][0],project['name'],project))
arcs=[n for n in svg.iter() if n.get('class')=='door-swing' and n.get('data-element')=='three_fag']
leafs=[n for n in svg.iter() if n.get('class')=='door-leaf' and n.get('data-element')=='three_fag']
assert len(arcs)==2 and len(leafs)==2
for leaf in leafs:
    nums=[float(v) for v in re.findall(r'-?\d+(?:\.\d+)?',leaf.get('d'))]
    assert abs(math.dist(nums[-4:-2],nums[-2:])-560/20)<0.01
door.SidelightWidth=600;doc.recompute()
assert abs(door.Shape.Solids[6].BoundBox.XLength-480)<1e-6
assert abs(door.Shape.BoundBox.XLength-1800)<1e-6
assert door.Shape.common(wall.Shape).Volume<1
spec=door.Proxy.current_spec(door);spec['sidelight_side']='left'
left=opening_shape(spec,wall.Proxy.current_spec(wall),0)
assert abs(left.Solids[2].BoundBox.XLength-480)<1e-6
assert left.Solids[2].BoundBox.XMin<left.Solids[4].BoundBox.XMin
App.closeDocument(doc.Name)
""",
        json.dumps(project.model_dump(mode="json")),
    )


def test_hip_roof_has_four_slopes_and_constant_normal_thickness(settings):
    import json

    from tetragon.models import Roof

    spec = Roof(
        id="hip",
        storey="ground",
        length_mm=4000,
        width_mm=3000,
        eaves_mm=3200,
        pitch_deg=45,
        thickness_mm=100,
        overhang_mm=0,
        roof_type="hip",
    ).model_dump(mode="json")
    runtime_check(
        settings,
        """
import json,sys,math
from tetragon.freecad_native import bootstrap,roof_shape,vector
App=bootstrap();spec=json.loads(sys.argv[1]);shape=roof_shape(spec,0)
assert shape.isValid() and len(shape.Solids)==1
assert abs(shape.BoundBox.ZMax-4700)<1e-6
assert abs(shape.BoundBox.ZMin-(3200-100*math.sqrt(2)))<1e-6
for x,y,rise in [(300,1500,300),(3700,1500,300),(2000,300,300),(2000,2700,300)]:
 assert shape.isInside(vector((x,y,3200+rise-50)),1e-6,True)
 assert not shape.isInside(vector((x,y,3200+rise+1)),1e-6,True)
 assert not shape.isInside(vector((x,y,3200+rise-145)),1e-6,True)
volume=shape.Volume
spec.update(length_mm=3000,width_mm=4000,rotation_deg=90)
other=roof_shape(spec,0)
assert other.isValid() and abs(other.Volume-volume)<1e-3
App.closeDocument(App.ActiveDocument.Name) if App.ActiveDocument else None
""",
        json.dumps(spec),
    )


def test_roof_wings_over_an_l_meet_without_overlap_and_cap_its_walls(settings):
    """An L-shaped house roofed by tetragon.roof_wings: the side wing runs into the main wing
    and is trimmed by it, and the top storey's walls are capped by both roofs."""
    import math

    from tetragon.roof_wings import wings

    outline = [(0, 0), (20, 0), (20, 10), (10, 10), (10, 20), (0, 20)]  # metres
    parts, reason = wings(outline, axis=(1, 0))
    assert reason is None and len(parts) == 2
    ids = ["roof", "roof_2"]
    centre = [(180, 180), (19820, 180), (19820, 9820), (9820, 9820), (9820, 19820), (180, 19820)]
    elements = [
        {
            "id": f"wall_{i}",
            "kind": "wall",
            "storey": "top",
            "start": list(a),
            "end": list(centre[(i + 1) % len(centre)]),
            "height_mm": 8000,
            "thickness_mm": 360,
            "role": "exterior",
            "cap_by": ids,
        }
        for i, a in enumerate(centre)
    ]
    for k, wing in enumerate(parts):
        elements.append(
            {
                "id": ids[k],
                "kind": "roof",
                "storey": "top",
                "origin": [wing["corner"][0] * 1000, wing["corner"][1] * 1000],
                "length_mm": wing["length_m"] * 1000,
                "width_mm": wing["width_m"] * 1000,
                "eaves_mm": 2800,
                "pitch_deg": 40,
                "roof_type": wing["roof_type"],
                "overhang_mm": 0,
                "rotation_deg": math.degrees(math.atan2(wing["axis"][1], wing["axis"][0])),
                "trim_by": [ids[wing["parent"]]] if wing["trim"] else [],
            }
        )
    project = Project.model_validate(
        {
            "id": "wings",
            "name": "Roof wings",
            "storeys": [{"id": "top", "name": "Top", "elevation_mm": 0, "height_mm": 3000}],
            "elements": elements,
        }
    )
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd"])
    assert result["valid"], result
    runtime_check(
        settings,
        """
import sys
from tetragon.freecad_native import bootstrap
App=bootstrap(); doc=App.openDocument(sys.argv[1]); doc.recompute()
main,side=doc.getObject('Tg_roof'),doc.getObject('Tg_roof_2')
assert main.Shape.common(side.Shape).Volume < 1, 'the side wing overlaps the main roof'
top=max(main.Shape.BoundBox.ZMax,side.Shape.BoundBox.ZMax)
for i in range(6):
  wall=doc.getObject('Tg_wall_%d'%i).Shape
  assert wall.isValid() and wall.Volume>0
  assert wall.BoundBox.ZMax < top, 'wall %d stands above the roofs'%i
  assert wall.common(main.Shape).Volume < 1 and wall.common(side.Shape).Volume < 1
App.closeDocument(doc.Name)
""",
        Path(result["directory"]) / "building.FCStd",
    )


def test_outline_roof_over_an_l_and_a_parallelogram_keeps_its_thickness(settings):
    """An outline roof from its straight skeleton: one valid solid whose every slope keeps
    the roof's normal thickness (volume = plan area x thickness / cos pitch), its ridge where
    the wings meet, gable ends standing on their walls and the roof placed at its eave."""
    import json

    from tetragon.models import Roof

    def spec(outline, gables, origin=(0, 0)):
        return Roof(
            id="r",
            storey="g",
            roof_type="outline",
            outline=outline,
            gable_edges=gables,
            eaves_mm=3000,
            pitch_deg=40,
            thickness_mm=200,
            overhang_mm=0,
            origin=origin,
            length_mm=1,
            width_mm=1,
        ).model_dump(mode="json")

    cases = [
        spec(
            [(0, 0), (20000, 0), (20000, 10000), (10000, 10000), (10000, 20000), (0, 20000)],
            [1, 4],
            (5000, 0),
        ),
        spec([(0, 0), (30000, 0), (34000, 10000), (4000, 10000)], []),
    ]
    runtime_check(
        settings,
        """
import json,sys,math
from tetragon.freecad_native import bootstrap,roof_shape,vector
App=bootstrap()
t=math.tan(math.radians(40));lift=200/math.cos(math.radians(40))
for spec,area in zip(json.loads(sys.argv[1]),(300e6,300e6)):
  shape=roof_shape(spec,1000)
  assert shape.isValid() and len(shape.Solids)==1
  assert abs(shape.Volume-area*lift)<1e-3*area*lift, (shape.Volume, area*lift)
  assert abs(shape.BoundBox.ZMax-(4000+5000*t))<1, shape.BoundBox.ZMax
ell=roof_shape(json.loads(sys.argv[1])[0],1000)
assert abs(ell.BoundBox.XMin-5000)<1 and abs(ell.BoundBox.XMax-25000)<1
ridge=lambda x,y: vector((x,y,4000+5000*t-lift/2))
assert ell.isInside(ridge(24990,5000),1e-6,True)   # the gable keeps its ridge to the end
""",
        json.dumps(cases),
    )


def test_a_profile_roof_is_a_mansard_or_cut_flat_with_every_slope_its_thickness(settings):
    """Knees cut each facet into planar bands: a mansard over a terrace (gable ends) and a hip
    cut flat at the top. Both are one valid solid whose top follows the profile and whose
    underside lies the roof's thickness square to each slope below it."""
    import json

    from tetragon.models import Roof

    def spec(profile, pitch, gables):
        return Roof(
            id="r",
            storey="g",
            roof_type="outline",
            outline=[(0, 0), (20000, 0), (20000, 10000), (0, 10000)],
            gable_edges=gables,
            profile=profile,
            eaves_mm=0,
            pitch_deg=pitch,
            thickness_mm=200,
            overhang_mm=0,
            length_mm=1,
            width_mm=1,
        ).model_dump(mode="json")

    steep = math.tan(math.radians(70))
    cases = [
        spec([(2000, round(2000 * steep, 3))], 20, [1, 3]),  # mansard, gables at x = 0 and 20 m
        spec([(3000, 3000)], 0, []),  # hip at 45°, flat from 3 m in
    ]
    runtime_check(
        settings,
        """
import json,sys,math
from tetragon.freecad_native import bootstrap,roof_shape,vector
App=bootstrap()
mansard,flat=[roof_shape(s,0) for s in json.loads(sys.argv[1])]
for shape in (mansard,flat):
  assert shape.isValid() and len(shape.Solids)==1, shape.ShapeType
steep,shallow=math.tan(math.radians(70)),math.tan(math.radians(20))
def top(t): return t*steep if t<=2000 else 2000*steep+(t-2000)*shallow
inside=lambda s,x,y,z: s.isInside(vector((x,y,z)),1e-6,True)
# Across the terrace at x = 10 m: the top surface, and 200 mm square to the slope below it.
for t,slope in ((1000,steep),(4000,shallow)):
  z=top(t);under=z-200*math.hypot(1,slope)
  assert inside(mansard,10000,t,z-20) and not inside(mansard,10000,t,z+20), t
  assert inside(mansard,10000,t,under+20) and not inside(mansard,10000,t,under-20), t
# The gable end keeps the full profile: the ridge (5 m in) stands to the end wall.
assert inside(mansard,10,5000,top(5000)-20)
assert abs(mansard.BoundBox.ZMax-top(5000))<1
# Cut flat: 45° up to 3 m in, then level at 3 m, 200 mm thick.
assert abs(flat.BoundBox.ZMax-3000)<1
assert inside(flat,10000,5000,2900) and not inside(flat,10000,5000,2700)
assert inside(flat,10000,1500,1480) and not inside(flat,10000,1500,1520)
""",
        json.dumps(cases),
    )


def test_a_stepped_building_from_the_dhm_builds_clash_free_to_ifc(settings, monkeypatch):
    """The stepped terrace house of test_site_data, made by outline_project from mocked
    registers and DHM grids: the annex's roof, trimmed by the main part's walls and slabs,
    and the walls capped by each part's roof build into IFC without a clash."""
    import math

    from test_heights import GROUND, NORTH, SOUTH
    from test_site_data import DAR_ID, KEY, TOKEN, Router, service_with

    monkeypatch.setenv("TETRAGON_DATAFORDELER_API_KEY", KEY)
    monkeypatch.setenv("TETRAGON_DATAFORSYNINGEN_TOKEN", TOKEN)

    def stepped(x, y):
        if not (700015 < x < 700025 and 6169990 < y < 6170030):
            return GROUND
        if 6170012 < y < 6170020:
            return GROUND + 4
        return GROUND + 9 + math.tan(math.radians(40)) * min(x - 700015, 700025 - x)

    service = service_with(settings, Router(neighbours=[SOUTH, NORTH], surface=stepped))
    service.outline_project(DAR_ID, "stepped", "Stepped", heights=True)
    project = service.workspace.load("stepped")
    assert {e.id for e in project.elements if e.kind == "roof"} == {"roof", "roof_part_1"}
    result = build(settings, service.workspace, project, ["fcstd", "ifc"])
    text = (Path(result["directory"]) / "building.ifc").read_text()
    assert text.count("IFCROOF(") == 2
    audit = service.audit_build("stepped")
    assert audit["clash_count"] == 0, audit["findings"][:5]


def test_an_outline_with_a_slit_builds_clash_free_to_ifc(settings, monkeypatch):
    """test_site_data's outline with a slit 600 mm wide and 4 m deep: its walls would meet at
    8.6°, and FreeCAD's mitre refused them, so the model failed to build. The slit is filled in
    and the model builds to IFC without a clash."""
    from test_site_data import DAR_ID, KEY, SLIT, TOKEN, Router, service_with

    monkeypatch.setenv("TETRAGON_DATAFORDELER_API_KEY", KEY)
    monkeypatch.setenv("TETRAGON_DATAFORSYNINGEN_TOKEN", TOKEN)
    ring = [[700015 + x / 1000, 6170000 + y / 1000, 21.0] for x, y in [*SLIT, SLIT[0]]]
    service = service_with(settings, Router(ring=ring))
    service.outline_project(DAR_ID, "slit", "Slit")
    project = service.workspace.load("slit")
    result = build(settings, service.workspace, project, ["fcstd", "ifc"])
    assert "IFCWALL(" in (Path(result["directory"]) / "building.ifc").read_text()
    assert service.audit_build("slit")["clash_count"] == 0


def test_a_site_plan_with_the_addresss_parcel_builds(settings, monkeypatch):
    """test_site_data's terrace house from outline-project, its Matriklen parcel kept: the
    standard site plan draws the registered boundary and builds to PDF with the other sheets."""
    from test_site_data import DAR_ID, KEY, TOKEN, Router, service_with

    monkeypatch.setenv("TETRAGON_DATAFORDELER_API_KEY", KEY)
    monkeypatch.setenv("TETRAGON_DATAFORSYNINGEN_TOKEN", TOKEN)
    service = service_with(settings, Router())
    service.outline_project(DAR_ID, "plot", "Plot")
    service.create_sheets("plot", 0, scale=200, paper="A3")
    project = service.workspace.load("plot")
    site = next(d for d in project.drawings if d.kind == "site")
    assert [a.boundary_type for a in site.annotations] == ["parcel"]
    result = build(settings, service.workspace, project, ["pdf"])
    sheets = {Path(p).name for p in result["exports"]}
    assert "site_plan.pdf" in sheets and "drawing-set.pdf" in sheets


def test_a_proposal_package_builds_and_zips_the_model_and_drawing_set(settings, project_data):
    """The test building packaged for real: FreeCAD builds it with the standard views, the
    audit finds no clash, and the zip holds the IFC, the drawing set and a manifest whose
    hashes match the files."""
    import hashlib
    import json
    import zipfile

    from tetragon.service import Tetragon

    service = Tetragon(settings)
    service.workspace.save(Project.model_validate(project_data))
    result = service.package(project_data["id"], paper="A3")
    assert result["clash_count"] == 0
    with zipfile.ZipFile(result["zip"]) as bundle:
        names = {n.split("/", 1)[1]: n for n in bundle.namelist()}
        assert {"building.ifc", "building.FCStd", "drawing-set.pdf", "manifest.json"} <= set(names)
        assert bundle.read(names["drawing-set.pdf"]).startswith(b"%PDF")
        assert b"IFCWALL(" in bundle.read(names["building.ifc"])
        manifest = json.loads(bundle.read(names["manifest.json"]))
        for name, entry in manifest["files"].items():
            assert hashlib.sha256(bundle.read(names[name])).hexdigest() == entry["sha256"]
    assert any(name.startswith("sheets/") for name in manifest["files"])


def test_a_sheet_too_small_for_its_view_says_so(settings, project_data):
    """A view that doesn't fit its paper fails the build with the reason, not only "failed"."""
    from tetragon.engine import FreeCADError

    project_data["drawings"] = [
        {"id": "plan", "title": "Plan", "kind": "plan", "axis": "z", "position_mm": 1200,
         "scale": 10, "paper": "A3"}
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    with pytest.raises(FreeCADError, match="Native sheet plan failed to generate: .*denominator"):
        build(settings, ws, project, ["pdf"])


def test_a_steep_roof_over_a_ragged_outline_has_planar_facets(settings):
    """A roof over an eleven-corner outline with a gable along one side: the skeleton's sweep
    times are true only to its tolerance, millimetres on a 33 m plan, which bent a facet's top
    out of plane, so OCC made no face of it (at 29°, 45° and 60°). Heights come from each
    facet's eave line now, and the roof is one valid solid."""
    import json

    from tetragon.models import Roof

    # A real GeoDanmark outline, in local mm: rounded to whole metres it builds either way.
    outline = [
        (33035.5, 13373.4), (30485.4, 13893.4), (31515.4, 18893.3), (26396.7, 19955.5),
        (25366.7, 14955.5), (2596.7, 19665.4), (2140.7, 17476.4), (-36.1, 8056.9),
        (1834.5, 7666.8), (1474.4, 5956.8), (30243.3, -35.5),
    ]  # fmt: skip
    spec = Roof(
        id="r", storey="g", roof_type="outline", outline=outline, gable_edges=[10],
        eaves_mm=0, pitch_deg=29, thickness_mm=200, overhang_mm=0, length_mm=1, width_mm=1,
    ).model_dump(mode="json")  # fmt: skip
    runtime_check(
        settings,
        """
import json,sys
from tetragon.freecad_native import bootstrap,roof_shape
App=bootstrap()
shape=roof_shape(json.loads(sys.argv[1]),0)
assert shape.isValid() and len(shape.Solids)==1, shape.ShapeType
""",
        json.dumps(spec),
    )


def test_detailed_stair_levels_supports_and_flush_balcony_transition(settings):
    runtime_check(
        settings,
        """
import json,sys
from pathlib import Path
from tetragon.freecad_native import bootstrap, sweep_shape, balcony_shape
from tetragon.stair_details import balcony_stair_parts
App=bootstrap()
parts=balcony_stair_parts('ground_stair_0','ground',[1000,-3200,-900],{'status':'design'})
shapes={p['id'].removeprefix('ground_stair_0_'):sweep_shape(p,900) for p in parts}
for name,shape in shapes.items():
 assert shape.isValid() and shape.Volume>0, name
 assert shape.BoundBox.ZMin>=-1e-5, (name,shape.BoundBox.ZMin)
for i in range(5):
 front=shapes[f'tread_{i}']; rear=shapes[f'tread_{i}_rear']; riser=shapes[f'riser_{i}']
 for tread in (front,rear):
  assert abs(tread.BoundBox.ZMax-(i+1)*150)<1e-6
  assert abs(tread.BoundBox.ZLength-30)<1e-6
  for side in ('left','right'):
   assert tread.distToShape(shapes[f'{side}_tread_bearing_{i}'])[0]<1e-5
 assert abs(front.BoundBox.YMin-(-3200+i*280-25))<1e-6
 assert abs(rear.BoundBox.YMin-front.BoundBox.YMax-4)<1e-6
 assert abs(riser.BoundBox.ZMin-i*150)<1e-6
 for name,tread in shapes.items():
  if name.startswith('tread_'):
   assert tread.common(riser).Volume<1e-5
assert abs(shapes['top_nosing'].BoundBox.ZMax-900)<1e-6
p=json.loads(Path(sys.argv[1]).read_text())
spec=next(e for e in p['elements'] if e['id']=='ground_balcony_0')
balcony=balcony_shape(spec,900)
assert shapes['top_nosing'].distToShape(balcony)[0]<1e-5
assert shapes['top_nosing'].common(balcony).Volume<1e-5
for side in ('left','right'):
 assert shapes[side+'_handrail'].distToShape(balcony)[0]<1e-5
for spec in p['elements']:
 if spec['id'].startswith('ground_balcony_0_joist_'):
  joist=sweep_shape(spec,900)
  assert joist.isValid()
  assert joist.distToShape(balcony)[0]<1e-5
  assert joist.common(balcony).Volume<1e-4
""",
        Path("examples/presentation-study.json").resolve(),
    )


def test_transom_solids_and_live_balcony_dimensions(settings, project_data):
    from tetragon.balcony_documentation import detail_views

    project_data["elements"].extend(
        [
            dict(
                kind="door",
                id="balcony_door",
                storey="ground",
                host="wall",
                offset_mm=3000,
                width_mm=1400,
                height_mm=2300,
                door_type="glazed",
                leaves=2,
                transom_height_mm=300,
                swing="out",
                glass_mm=8,
            ),
            dict(
                kind="balcony",
                id="balcony",
                storey="ground",
                origin=[0, -500],
                rotation_deg=180,
                width_mm=3600,
                projection_mm=1500,
                railing_openings=[dict(edge="front", offset_mm=260, width_mm=940)],
            ),
        ]
    )

    project = Project.model_validate(project_data)
    project = Project.model_validate(
        {**project.model_dump(), "drawings": detail_views(project, "balcony")}
    )
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd", "svg", "mesh"])
    directory = Path(result["directory"])
    runtime_check(
        settings,
        """
import sys,json
from pathlib import Path
from tetragon.freecad_native import bootstrap
App=bootstrap(); doc=App.openDocument(sys.argv[1]); doc.recompute()
door=doc.getObject('Tg_balcony_door'); wall=doc.getObject('Tg_wall')
assert door.TransomHeight.Value == 300
assert door.Shape.isValid() and len(door.Shape.Solids)==9
assert abs(door.Shape.BoundBox.ZMax-2300)<1e-6
assert door.Shape.common(wall.Shape).Volume<1
solids=door.Shape.Solids
for index in [2,4,6,8]:
    assert solids[index].BoundBox.YLength<15
assert solids[6].BoundBox.ZMin>1900 and solids[8].BoundBox.ZMin>1900
door.TransomHeight=350; doc.recompute()
assert abs(door.Shape.BoundBox.ZMax-2300)<1e-6
assert door.Shape.Solids[6].BoundBox.ZMin < solids[6].BoundBox.ZMin
balcony=doc.getObject('Tg_balcony'); view=doc.getObject('View_bal_balcony_front')
assert '>Ca. 3600<' in view.Symbol and '>Ca. 1100<' in view.Symbol and '>Ca. 900<' in view.Symbol
balcony.Width=3800; balcony.RailingHeight=1200; doc.recompute()
assert '>Ca. 3800<' in view.Symbol and '>Ca. 1200<' in view.Symbol and '>Ca. 900<' in view.Symbol
assert '>Ca. 3600<' not in view.Symbol and '>Ca. 1100<' not in view.Symbol
assert not [o.Name for o in doc.Objects if 'Invalid' in o.State]
doc.saveAs(sys.argv[2]); App.closeDocument(doc.Name)
doc=App.openDocument(sys.argv[2]); doc.recompute()
assert doc.getObject('Tg_balcony_door').TransomHeight.Value==350
assert '>Ca. 3800<' in doc.getObject('View_bal_balcony_front').Symbol
mesh=json.loads(Path(sys.argv[3]).read_text())
balcony_meta=mesh['balconies'][0]
assert balcony_meta['id']=='balcony' and balcony_meta['origin_m']==[0,-0.5]
assert balcony_meta['width_m']==3.6 and balcony_meta['projection_m']==1.5
assert balcony_meta['rotation_deg']==180 and balcony_meta['deck_elevation_m']==0
glass=next(m for m in mesh['meshes'] if m['element_id']=='balcony_door' and m['role']=='glass')
assert max(v[2] for v in glass['vertices'])>2.1
App.closeDocument(doc.Name)
""",
        directory / "building.FCStd",
        settings.workspace / "edited.FCStd",
        directory / "render-mesh.json",
    )


def test_study_masonry_and_cornices_meet_roof_without_gaps_or_overlap(settings):
    runtime_check(
        settings,
        """
import json,sys
from pathlib import Path
from tetragon.freecad_native import bootstrap,build_document
App=bootstrap()
import Part
p=json.loads(Path(sys.argv[1]).read_text())
detail=next(d for d in p['drawings'] if d['id']=='eaves_detail')
ids={'first_south','first_north','first_east','first_west','first_roof'}
p['elements']=[e for e in p['elements'] if e['id'] in ids or e['kind']=='cornice' or (e['kind']=='sweep' and 'Masonry' in e['material'])]
p['drawings']=[];p['rooms']=[]
doc,objects,report=build_document(p)
roof=objects['first_roof'].Shape
# Both eaves faces must be plumb, not normal to the pitched surface.
eaves=[f for f in roof.Faces if f.BoundBox.YLength<1e-5 and abs(f.CenterOfMass.y+540)<1e-5 or f.BoundBox.YLength<1e-5 and abs(f.CenterOfMass.y-10540)<1e-5]
assert len(eaves)==2
for face in eaves:
    assert abs(face.normalAt(0,0).z)<1e-8
    assert face.BoundBox.ZLength>150
cornices=[objects[e['id']].Shape for e in p['elements'] if e['kind']=='cornice']
for cornice in cornices:
    assert cornice.common(roof).Volume<1, 'Cornice intersects roofing'
    assert cornice.distToShape(roof)[0]<1e-5, 'Cornice floats below roof'
masonry=[objects[e['id']].Shape for e in p['elements'] if e['kind']=='wall' or 'Masonry' in e['material']]
def underside(x,y):
    ray=Part.makeLine(App.Vector(x,y,5000),App.Vector(x,y,12000))
    hits=roof.section(ray).Vertexes
    assert hits
    return min(v.Point.z for v in hits)
# Sample both faces and centre of every wall head, avoiding corner ownership seams.
points=[(x,y) for x in (3000,12000,21000) for y in (-220,0,220,9780,10000,10220)]
points += [(x,y) for x in (-220,0,220,23780,24000,24220) for y in (2000,5000,8000)]
for x,y in points:
    z=underside(x,y)
    assert any(s.isInside(App.Vector(x,y,z-.05),1e-6,True) for s in masonry), ('Wall head gap',x,y,z)
    assert roof.isInside(App.Vector(x,y,z+.05),1e-6,True)
for a in masonry:
    assert a.common(roof).Volume<1
for i,a in enumerate(masonry):
    for b in masonry[i+1:]: assert a.common(b).Volume<1, 'Masonry closure overlap'
from tetragon.architectural_drawings import sheet
from xml.etree import ElementTree
svg=sheet({id:objects[id] for id in detail['element_ids']},detail,p)
cuts=ElementTree.fromstring(svg).findall('.//{http://www.w3.org/2000/svg}path[@class="cut"]')
assert len(cuts)==2
assert all(c.attrib['fill']!='white' for c in cuts), 'Masonry roof details drawn as voids'
App.closeDocument(doc.Name)
""",
        Path("examples/presentation-study.json").resolve(),
    )


def test_study_downpipes_connect_to_gutter_and_reach_terrain(settings):
    runtime_check(
        settings,
        """
import json,sys
from pathlib import Path
from tetragon.freecad_native import bootstrap,build_document
App=bootstrap()
p=json.loads(Path(sys.argv[1]).read_text())
p['elements']=[e for e in p['elements'] if e['kind'] in ('gutter','cornice','roof') or 'downpipe' in e['id'] or e['id'].startswith('drain_')]
p['drawings']=[];p['rooms']=[]
doc,objects,report=build_document(p)
roof=objects['first_roof'].Shape
for e in p['elements']:
    if e['kind']=='gutter': assert objects[e['id']].Shape.common(roof).Volume<1, 'Gutter intersects roof'
pipes=[e for e in p['elements'] if e['kind']=='sweep']
assert len(pipes)==4
for e in pipes:
    shape=objects[e['id']].Shape
    assert abs(shape.BoundBox.ZMin)<1e-5, 'Downpipe stops above terrain'
    assert shape.isValid() and len(shape.Solids)==1
    assert shape.common(roof).Volume<1, 'Downpipe intersects roof'
    for cornice in [objects[e['id']].Shape for e in p['elements'] if e['kind']=='cornice']:
        assert shape.common(cornice).Volume<1, 'Downpipe intersects cornice'
    gutter=objects['first_gutter_'+('south' if 'south' in e['id'] else 'north')].Shape
    assert shape.distToShape(gutter)[0]<1e-5, 'Downpipe disconnected from gutter'
    # A clear bore must continue through the gutter floor and down the pipe.
    top=e['path'][0]; bottom=e['path'][-1]
    elevation=next(s['elevation_mm'] for s in p['storeys'] if s['id']==e['storey'])
    for dz in range(-5,100,5):
        q=App.Vector(top[0],top[1],gutter.BoundBox.ZMin+dz)
        assert not gutter.isInside(q,1e-6,True), 'Blocked gutter outlet'
    q=App.Vector(bottom[0],bottom[1],bottom[2]+elevation+100)
    assert not shape.isInside(q,1e-6,True), 'Solid rod instead of hollow downpipe'
App.closeDocument(doc.Name)
""",
        Path("examples/presentation-study.json").resolve(),
    )


def test_a_roofs_rainwater_connects_and_builds_clash_free(settings):
    """add_roof_rainwater on a hip-roofed house with windows by its corners and a balcony, and
    on an L-shaped house whose Two Cut - Plumb roof is on its picked walls: each gutter run is
    one valid solid, each downpipe stands in its outlet touching the gutter, runs down 30 mm off
    its facade and reaches the ground, and the build has no clash."""
    from test_rainwater import house

    from tetragon import placing
    from tetragon.service import Tetragon

    service = Tetragon(settings)
    balcony = {"origin": [10150, 1500], "rotation_deg": -90, "width_mm": 1500,
               "projection_mm": 1200, "base_mm": 0}  # fmt: skip
    hip = house(windows=[("gw0", 100), ("fw0", 100), ("gw2", 400)], balconies=[balcony])
    service.workspace.save(Project.model_validate(hip))
    service.add_roof_rainwater("house", 0, "roof")
    corners = [(0, 0), (8000, 0), (8000, 3000), (4000, 3000), (4000, 6000), (0, 6000)]
    walls = {s: [{"kind": "wall", "id": f"{s}w{i}", "storey": s, "start": list(a),
                  "end": list(corners[(i + 1) % 6]), "height_mm": 2800, "thickness_mm": 300,
                  "role": "exterior"} for i, a in enumerate(corners)] for s in ("g", "f")}  # fmt: skip
    roof, attached = placing.roof_by_walls(walls["f"], walls["f"], "f", None, 500, "two_cut_plumb")
    door = {"kind": "door", "id": "d1", "storey": "g", "host": "gw3", "offset_mm": 100,
            "width_mm": 1000, "height_mm": 2100, "sill_mm": 0}  # fmt: skip
    ell = {"id": "ell", "name": "L", "storeys": hip["storeys"],
           "elements": [*walls["g"], *attached, roof, door]}  # fmt: skip
    service.workspace.save(Project.model_validate(ell))
    out = service.add_roof_rainwater("ell", 0, roof["id"], terrain_mm=0)
    (run,) = out["runs"]
    assert run["closed"] and len(run["outlets"]) == 3, run
    for id in ("house", "ell"):
        project = service.workspace.load(id)
        result = build(settings, service.workspace, project, ["fcstd"])
        audit = service.audit_build(id, reuse_previous=False)
        assert audit["clash_count"] == 0, audit["findings"][:5]
        data = project.model_dump(mode="json")
        runs = {e["id"]: e for e in data["elements"] if e.get("gutter_eaves")}
        pipes = [e for e in data["elements"] if e.get("name") == "Downpipe"]
        assert runs and len(pipes) >= 3
        checks = [(p["id"], next(r for r in runs if p["id"].startswith(r + "_pipe_")))
                  for p in pipes]  # fmt: skip
        runtime_check(
            settings,
            f"""
import sys
from tetragon.freecad_native import bootstrap
App=bootstrap(); doc=App.openDocument(sys.argv[1])
shape=lambda id: doc.getObject('Tg_'+id).Shape
for run in {sorted(runs)!r}:
    gutter=shape(run)
    assert gutter.isValid() and len(gutter.Solids) == 1, run
for pipe, run in {checks!r}:
    p, g = shape(pipe), shape(run)
    assert p.isValid() and len(p.Solids) == 1, pipe
    assert p.common(g).Volume < 1 and p.distToShape(g)[0] < 0.6, pipe  # in its outlet
    assert abs(p.BoundBox.ZMin) < 1e-3, (pipe, p.BoundBox.ZMin)  # on the ground
""",
            Path(result["directory"]) / "building.FCStd",
        )


def test_hollow_rainwater_ifc_volume_uses_millimetre_tessellation(settings):
    runtime_check(
        settings,
        """
import json,sys,math,uuid
from pathlib import Path
from tetragon.freecad_native import bootstrap,build_document
App=bootstrap()
from tetragon.ifc_export import export_ifc
import ifcopenshell,ifcopenshell.geom,ifcopenshell.validate
p=json.loads(Path(sys.argv[1]).read_text())
p['elements']=[e for e in p['elements'] if e['id']=='drain_first_gutter_south_0'];p['drawings']=[];p['rooms']=[]
doc,objects,report=build_document(p)
export_ifc(doc,objects,p,Path(sys.argv[2]))
f=ifcopenshell.open(sys.argv[2]);log=ifcopenshell.validate.json_logger();ifcopenshell.validate.validate(f,log)
assert not log.statements,log.statements
spec=p['elements'][0]
guid=ifcopenshell.guid.compress(uuid.uuid5(uuid.NAMESPACE_URL,f"tetragon:{p['id']}:{spec['id']}").hex)
opts=ifcopenshell.geom.settings();opts.set('use-world-coords',True)
shape=ifcopenshell.geom.create_shape(opts,f.by_guid(guid));raw=shape.geometry.verts;tri=shape.geometry.faces
points=[App.Vector(*raw[i:i+3]) for i in range(0,len(raw),3)]
origin=points[0];points=[v-origin for v in points]
volume=abs(math.fsum(points[tri[i]].dot(points[tri[i+1]].cross(points[tri[i+2]]))/6 for i in range(0,len(tri),3)))
assert abs(volume-objects[spec['id']].Shape.Volume/1e9)<1e-7, 'IFC hollow pipe volume differs'
App.closeDocument(doc.Name)
""",
        Path("examples/presentation-study.json").resolve(),
        settings.workspace / "pipe.ifc",
    )


@pytest.fixture
def settings(tmp_path):
    executable = os.environ.get("TETRAGON_FREECAD_PYTHON")
    if not executable:
        pytest.skip("Real FreeCAD runtime not configured")
    return Settings(workspace=tmp_path, freecad_python=Path(executable))


def test_real_wall_cut_and_exports(settings, project_data):
    project_data["drawings"] = [
        {"id": "plan", "title": "Plan", "kind": "plan", "axis": "z", "position_mm": 1200}
    ]
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project)
    assert result["valid"]
    wall = next(e for e in result["elements"] if e["id"] == "wall")
    # 6 m × .3 m × 3 m, minus a real 1.2 × .3 × 1.5 m through-opening.
    assert wall["volume_m3"] == pytest.approx(4.86, abs=1e-8)
    assert wall["bounds_mm"] == pytest.approx([0, -150, 0, 6000, 150, 3000])
    output = Path(result["directory"])
    svg = ElementTree.parse(output / "plan.svg")
    assert svg.getroot().attrib["width"].endswith("mm")
    assert len(svg.findall(".//{http://www.w3.org/2000/svg}path")) > 4
    assert (output / "building.FCStd").read_bytes().startswith(b"PK")
    assert "ISO-10303-21" in (output / "building.step").read_text()


def test_a_top_storeys_roof_capped_walls_are_cut_in_its_plan(settings):
    """Rådhuspladsen 1's outline model, its top storey alone: fifteen walls capped by an
    approximate hipped roof, 15.2-19.3 m, the plan cut at 16.44 m. OCC's fuzzy fuse of them
    came out invalid and removeSplitter made it 4754 m3 of 542 m3 of walls, which the cut
    plane missed: the plan cut nothing and failed the package. Now the walls are cut."""
    project = Project.model_validate_json(
        (Path(__file__).parent / "fixtures/capped-top-storey-plan.json").read_text()
    )
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project)
    svg = (Path(result["directory"]) / "plan_floor_4.svg").read_text()
    assert "data-nothing-cut" not in svg
    cut = ElementTree.fromstring(svg).findall(".//{http://www.w3.org/2000/svg}path[@class='cut']")
    assert cut, "the walls are cut"
    assert not any("cut plane meets nothing" in w for w in result["warnings"])


def test_a_plan_whose_cut_meets_nothing_is_drawn_from_above_and_warned(settings, project_data):
    """An attic's plan under a low roof: its walls end below the cut plane. Drawn as Revit
    draws it, from above, with nothing cut, and the build says so; it had failed the whole
    build ("Cut plane does not intersect model geometry"), as it failed a package of
    Rådhuspladsen 1 whose top storey's walls the roof caps below 1.2 m. A section that
    meets nothing still fails: that is a section in the wrong place."""
    project_data["drawings"] = [
        {"id": "plan", "title": "Plan", "kind": "plan", "axis": "z", "position_mm": 1200,
         "detail": "architectural"},
        {"id": "attic", "title": "Attic", "kind": "plan", "axis": "z", "position_mm": 4200,
         "detail": "architectural"},
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project)
    output = Path(result["directory"])
    attic = ElementTree.parse(output / "attic.svg").getroot()
    assert attic.attrib.get("data-nothing-cut") == "1"
    assert not attic.findall(".//{http://www.w3.org/2000/svg}path[@class='cut']")
    assert len(attic.findall(".//{http://www.w3.org/2000/svg}path")) > 4  # the wall from above
    assert "data-nothing-cut" not in (output / "plan.svg").read_text()
    assert any(w.startswith("attic: its cut plane meets nothing") for w in result["warnings"])
    project_data["drawings"] = [
        {"id": "off", "title": "Off", "kind": "section", "axis": "x", "position_mm": 50000,
         "detail": "architectural"}
    ]  # fmt: skip
    project = Project.model_validate({**project_data, "id": project.id + "-off"})
    ws.save(project)
    with pytest.raises(FreeCADError, match="Cut plane does not intersect"):
        build(settings, ws, project)


def test_entire_example(settings):
    path = Path(__file__).resolve().parents[1] / "examples/courtyard-house.json"
    project = Project.model_validate_json(path.read_text())
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project)
    assert result["valid"] and result["element_count"] == len(project.elements)
    assert {e["kind"] for e in result["elements"]} == {
        "wall",
        "window",
        "door",
        "slab",
        "roof",
        "cornice",
        "gutter",
    }
    assert all(e["volume_m3"] > 0 for e in result["elements"])
    roof = next(e for e in result["elements"] if e["id"] == "roof")
    upper_window = next(e for e in result["elements"] if e["id"] == "first_south_window_0")
    assert roof["bounds_mm"][2] > 5400
    assert upper_window["bounds_mm"][2] == pytest.approx(3900)
    assert len(result["exports"]) == 5
    for name in ["ground_plan.svg", "section_a.svg", "south_elevation.svg"]:
        ElementTree.parse(Path(result["directory"]) / name)


def test_ifc_keeps_a_roof_that_caps_walls(settings, project_data):
    """A roof that caps walls is a shape dependency of theirs; FreeCAD's exporter treats such
    links as contained parts and leaves the roof out, so the IFC must still hold every element."""
    project_data["storeys"][0]["height_mm"] = 6000
    project_data["elements"] = [
        dict(
            kind="roof",
            id="roof",
            storey="ground",
            length_mm=6000,
            width_mm=4000,
            eaves_mm=1000,
            pitch_deg=45,
            thickness_mm=200,
            overhang_mm=0,
        ),
        dict(
            kind="wall",
            id="partition",
            storey="ground",
            start=[3000, 0],
            end=[3000, 4000],
            height_mm=5000,
            thickness_mm=100,
            role="interior",
            cap_by=["roof"],
        ),
    ]
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["ifc"])
    text = (Path(result["directory"]) / "building.ifc").read_text()
    assert text.count("IFCROOF(") == 1
    assert text.count("IFCWALL(") == 1


def test_ifc_semantic_export(settings, project):
    project.site.origin_easting_m = 729000
    project.site.origin_northing_m = 6171888
    project.site.north_angle_deg = 30
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["ifc"])
    text = (Path(result["directory"]) / "building.ifc").read_text()
    assert "IFCWALL(" in text
    assert "IFCWINDOW(" in text
    assert "IFCBUILDINGSTOREY(" in text
    assert "IFCRELVOIDSELEMENT(" in text
    assert "IFCRELFILLSELEMENT(" in text
    assert "Tetragon_Evidence" in text
    runtime_check(
        settings,
        """
import sys, math, uuid
from tetragon.freecad_native import bootstrap
bootstrap()
import ifcopenshell, ifcopenshell.geom, ifcopenshell.validate
from ifcopenshell.util.unit import calculate_unit_scale
model = ifcopenshell.open(sys.argv[1])
logger = ifcopenshell.validate.json_logger()
ifcopenshell.validate.validate(model, logger)
assert not logger.statements, logger.statements
assert calculate_unit_scale(model) == 1.0
assert len(model.by_type('IfcBuildingStorey')) == 1
storey = model.by_type('IfcBuildingStorey')[0]
heights = [q.LengthValue for r in storey.IsDefinedBy
           for q in getattr(r.RelatingPropertyDefinition, 'Quantities', ()) if q.Name == 'Height']
assert heights in ([], [3.0]), heights  # FreeCAD 26.3 writes a storey Height of 0
wall = model.by_type('IfcWall')[0]
window = model.by_type('IfcWindow')[0]
assert wall.GlobalId == ifcopenshell.guid.compress(uuid.uuid5(uuid.NAMESPACE_URL, 'tetragon:test:wall').hex)
assert window.OverallWidth == 1.2 and window.OverallHeight == 1.5
assert window.FillsVoids[0].RelatingOpeningElement.VoidsElements[0].RelatingBuildingElement == wall
conversion = model.by_type('IfcMapConversion')[0]
assert conversion.Eastings == 729000 and conversion.Northings == 6171888
assert abs(conversion.XAxisOrdinate - 0.5) < 1e-9
geom_settings = ifcopenshell.geom.settings()
geom_settings.set('use-world-coords', True)
shape = ifcopenshell.geom.create_shape(geom_settings, wall)
geometry = shape.geometry
vertices = geometry.verts
assert abs(min(vertices[0::3])) < 1e-6 and abs(max(vertices[0::3]) - 6) < 1e-6
assert abs(min(vertices[1::3]) + .15) < 1e-6 and abs(max(vertices[1::3]) - .15) < 1e-6
assert abs(min(vertices[2::3])) < 1e-6 and abs(max(vertices[2::3]) - 3) < 1e-6
# Independently integrate the exported triangle mesh: the window void removes .54 m³.
volume = 0.0
faces = geometry.faces
for i in range(0, len(faces), 3):
    a, b, c = [vertices[3*j:3*j+3] for j in faces[i:i+3]]
    volume += (a[0]*(b[1]*c[2]-b[2]*c[1]) + a[1]*(b[2]*c[0]-b[0]*c[2]) + a[2]*(b[0]*c[1]-b[1]*c[0]))/6
assert abs(abs(volume) - 4.86) < 1e-6, volume
""",
        Path(result["directory"]) / "building.ifc",
    )


def test_columns_build_as_ifc_columns_and_plans_cut_them(settings, project_data):
    """Revit's architectural columns: a 450 × 450 concrete column turned 30° and a round 400 one
    build as solids of their volume, export as IfcColumn, and the plan cuts them, hatched as
    walls are."""
    project_data["elements"] += [
        {"kind": "column", "id": "c1", "storey": "ground", "position": [1500, 2500],
         "width_mm": 450, "depth_mm": 450, "rotation_deg": 30},
        {"kind": "column", "id": "c2", "storey": "ground", "position": [4500, 2500],
         "profile": "round", "width_mm": 400, "height_mm": 2800, "base_mm": 100},
    ]  # fmt: skip
    project_data["drawings"] = [
        dict(id="plan", title="Plan", kind="plan", axis="z", position_mm=1200, scale=50,
             paper="A3", detail="architectural")
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd", "ifc", "svg"])
    assert result["valid"], result
    rows = {row["id"]: row for row in result["elements"]}
    assert rows["c1"]["volume_m3"] == pytest.approx(0.45 * 0.45 * 3.0, rel=1e-6)
    assert rows["c2"]["volume_m3"] == pytest.approx(math.pi * 0.2**2 * 2.8, rel=1e-3)
    directory = Path(result["directory"])
    runtime_check(
        settings,
        """
import sys
from tetragon.freecad_native import bootstrap
bootstrap()
import ifcopenshell
model = ifcopenshell.open(sys.argv[1])
names = sorted(c.Name for c in model.by_type('IfcColumn'))
assert names == ['c1', 'c2'], names
""",
        directory / "building.ifc",
    )
    root = ElementTree.parse(directory / "plan.svg").getroot()
    ns = "{http://www.w3.org/2000/svg}"
    cuts = {p.get("data-element") for p in root.iter(ns + "path") if p.get("class") == "cut"}
    assert {"c1", "c2"} <= cuts, cuts


def svg_cut_area(path, element):
    """The area (paper mm²) a plan's cut path for `element` encloses: each closed subpath's
    shoelace area, summed (the walls' cuts are simple polygons, side by side)."""
    root = ElementTree.parse(path).getroot()
    ns = "{http://www.w3.org/2000/svg}"
    total = 0.0
    for p in root.iter(ns + "path"):
        if p.get("class") != "cut" or p.get("data-element") != element:
            continue
        for sub in p.get("d").split("M ")[1:]:
            pts = [tuple(map(float, xy.split(","))) for xy in sub.replace(" Z", "").split(" L ")]
            total += (
                abs(
                    sum(
                        x0 * y1 - x1 * y0
                        for (x0, y0), (x1, y1) in zip(pts, pts[1:] + pts[:1], strict=True)
                    )
                )
                / 2
            )
    return total


def test_a_plan_cuts_every_wall_where_walls_of_two_bases_meet_end_to_end(settings):
    """A bay's side wall mitred onto a street wall, which meets a stair wall whose base is 500
    under its storey's end to end (joins "none"), on a street's 1.16° slant: the mitre leaves
    the street wall's end corners microns off the stair wall's. The walls' plain fuse lost
    seven eighths of their cut, and the plan drew the stair window and bay in a gap. The plan
    cuts all three walls, less the window."""
    data = {
        "id": "test", "name": "Test",
        "storeys": [{"id": "f2", "name": "2. sal", "elevation_mm": 6250, "height_mm": 3150}],
        "elements": [
            {"kind": "wall", "id": "bay_e", "storey": "f2", "start": [6559.08, -782.83],
             "end": [7474.92, 73.64], "height_mm": 3150, "thickness_mm": 300},
            {"kind": "wall", "id": "w_b", "storey": "f2", "start": [7474.92, 73.64],
             "end": [8334.56, 56.22], "height_mm": 3150, "thickness_mm": 450, "end_join": "none"},
            {"kind": "wall", "id": "w_st", "storey": "f2", "start": [8334.56, 56.22],
             "end": [10034.56, 21.79], "height_mm": 3150, "thickness_mm": 450, "base_mm": -500,
             "start_join": "none", "end_join": "none"},
            {"kind": "window", "id": "stw", "storey": "f2", "host": "w_st", "offset_mm": 270.6,
             "sill_mm": 150, "width_mm": 1150, "height_mm": 1650, "depth_mm": 110,
             "recess_mm": 120, "rows": 2, "row_ratios": [0.68, 0.32], "sash_mm": 35,
             "external_sill": {"projection_mm": 60, "thickness_mm": 45, "slope_deg": 8,
                               "side_overhang_mm": 30}},
        ],
        "drawings": [dict(id="plan", title="Plan", kind="plan", axis="z", position_mm=7450,
                          scale=50, paper="A3", detail="architectural")],
    }  # fmt: skip
    project = Project.model_validate(data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["svg"])
    assert result["valid"], result
    plan = Path(result["directory"]) / "plan.svg"
    cut_mm = svg_cut_area(plan, "joined-walls") * 50**2
    street_mm = (math.dist((7474.92, 73.64), (10034.56, 21.79)) - 1150) * 450
    bay_mm = math.dist((6559.08, -782.83), (7474.92, 73.64)) * 300
    assert cut_mm == pytest.approx(street_mm + bay_mm, rel=0.03)


def test_a_plan_keeps_the_walls_a_roof_cuts_at_a_canted_corner(settings):
    """The two roof slopes over a canted corner cut its walls' tops with edges about 0.01 mm long.
    OCC's fuzzy fuse at that tolerance is then empty and still valid, and the plan drew no walls."""
    outline = [(1544, 0), (12000, 0), (12000, 9000), (0, 9000), (0, 2107)]
    lines = offset_ring(outline, -150)
    eaves = [(round(x, 1), round(y, 1)) for x, y in offset_ring(outline, 30)]
    project = Project.model_validate(
        {
            "id": "corner", "name": "Corner",
            "storeys": [{"id": "g", "name": "Ground", "elevation_mm": 0, "height_mm": 3000}],
            "elements": [
                *({"kind": "wall", "id": f"w{i}", "storey": "g", "start": a, "end": b,
                   "thickness_mm": 300, "height_mm": 7900, "role": "exterior", "cap_by": ["roof"]}
                  for i, (a, b) in enumerate(zip(lines, lines[1:] + lines[:1], strict=True))),
                {"kind": "roof", "id": "roof", "storey": "g", "roof_type": "outline",
                 "outline": eaves, "length_mm": 12060, "width_mm": 9060, "eaves_mm": 3200,
                 "pitch_deg": 40, "thickness_mm": 180},
            ],
            "drawings": [{"id": "plan", "title": "Plan", "kind": "plan", "axis": "z",
                          "position_mm": 1200, "scale": 100, "detail": "architectural"}],
        }
    )  # fmt: skip
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["svg"])
    assert result["valid"], result
    # svg_cut_area adds each closed contour: the walls' outer face and the room's edge.
    faces = sum(
        abs(sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(r, r[1:] + r[:1], strict=True))) / 2
        for r in (outline, offset_ring(outline, -300))
    )
    cut = svg_cut_area(Path(result["directory"]) / "plan.svg", "joined-walls")
    assert cut * 100**2 == pytest.approx(faces, rel=0.001)


def test_views_export_as_dxf_at_full_size_in_model_coordinates(settings, project_data):
    """Revit's Export › CAD Formats › DXF: a build with format dxf writes each view at full
    size, in model mm. The plan's wall is cut on A-WALL at its faces, 150 mm each side of its
    line from x 0 to 6000, its window on A-GLAZ; the section across it at x 3000 cuts it from
    its foot to its top, 3000 mm up. FreeCAD's own DXF importer reads both where they are."""
    from test_dxf import entities, layer, points

    project_data["drawings"] = [
        dict(id="plan", title="Plan", kind="plan", axis="z", position_mm=1200, scale=50,
             paper="A3", detail="architectural"),
        dict(id="section", title="Section", kind="section", axis="x", position_mm=3000,
             scale=50, paper="A3", detail="architectural"),
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["dxf"])
    directory = Path(result["directory"])
    assert sorted(p.name for p in directory.glob("*.dxf")) == ["plan.dxf", "section.dxf"]
    assert sorted(Path(e).name for e in result["exports"]) == [
        "building.FCStd", "plan.dxf", "section.dxf"
    ]  # fmt: skip

    def read(name):
        return entities((directory / name).read_bytes().decode("cp1252").replace("\r\n", "\n"))

    plan = read("plan.dxf")
    wall = [p for e in plan if layer(e) == "A-WALL" for p in points(e)]
    assert {round(y, 3) for _, y in wall} == {-150, 150}, wall
    assert min(x for x, _ in wall) == pytest.approx(0) and max(x for x, _ in wall) == 6000
    glass = [p for e in plan if layer(e) == "A-GLAZ" for p in points(e)]
    assert glass and 1000 <= min(x for x, _ in glass) and max(x for x, _ in glass) <= 2200
    section = read("section.dxf")
    cut = [p for e in section if layer(e) == "A-WALL" for p in points(e)]
    assert {round(u, 3) for u, _ in cut} == {-150, 150}, cut
    assert min(v for _, v in cut) == pytest.approx(0) and max(v for _, v in cut) == 3000
    runtime_check(
        settings,
        """
import sys
from tetragon.freecad_native import bootstrap
App = bootstrap()
import Import
for path, low, high in ((sys.argv[1], (0, -150), (6000, 150)), (sys.argv[2], (-150, 0), (150, 3000))):
    doc = App.newDocument('dxf')
    Import.readDXF(path)
    doc.recompute()
    boxes = [o.Shape.BoundBox for o in doc.Objects if o.TypeId == 'Part::Feature']
    assert boxes, path
    assert min(b.XMin for b in boxes) <= low[0] + 1e-6 and min(b.YMin for b in boxes) <= low[1] + 1e-6
    assert max(b.XMax for b in boxes) >= high[0] - 1e-6 and max(b.YMax for b in boxes) >= high[1] - 1e-6
    App.closeDocument(doc.Name)
""",
        directory / "plan.dxf",
        directory / "section.dxf",
    )


def test_railings_build_as_ifc_railings_and_plans_draw_them(settings, project_data):
    """Revit's railings: one along a balcony's edge, one up a stair's slope. Each builds as a
    valid top rail on square balusters (a 40 mm round rail 1000 mm up, 20 mm balusters), the
    one up the slope rising with it; both export as IfcRailing, and the plan draws the level
    one, below its cut."""
    from tetragon import railings

    project_data["elements"] += [
        {"kind": "railing", "id": "r1", "storey": "ground",
         "path": [[500, 1000, 0], [2500, 1000, 0], [2500, 2000, 0]]},
        {"kind": "railing", "id": "r2", "storey": "ground", "top_rail": "rectangular",
         "top_rail_mm": 50, "height_mm": 1100, "path": [[3500, 1000, 0], [5500, 1000, 1250]]},
    ]  # fmt: skip
    project_data["drawings"] = [
        dict(id="plan", title="Plan", kind="plan", axis="z", position_mm=1200, scale=50,
             paper="A3", detail="architectural")
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd", "ifc", "svg"])
    assert result["valid"], result
    rows = {row["id"]: row for row in result["elements"]}
    r1 = project.model_dump(mode="json")["elements"][2]
    rail = math.pi * 20**2 * railings.length(r1)
    posts = len(railings.balusters(r1)) * 20 * 20 * 980
    # The rail's round corner and the posts' tops inside it make it a little less.
    assert rows["r1"]["volume_m3"] == pytest.approx((rail + posts) / 1e9, rel=0.05)
    # Up the slope, from its foot to its top rail's upper corner at the top end, square to
    # the rail: 25 mm over its centre line, tilted with the slope.
    low, high = rows["r2"]["bounds_mm"][2], rows["r2"]["bounds_mm"][5]
    slope = math.atan2(1250, 2000)
    assert low == pytest.approx(0, abs=1e-6)
    assert high == pytest.approx(1250 + 1100 - 25 + 25 * math.cos(slope), abs=0.01)
    directory = Path(result["directory"])
    runtime_check(
        settings,
        """
import sys
from tetragon.freecad_native import bootstrap
bootstrap()
import ifcopenshell
model = ifcopenshell.open(sys.argv[1])
names = sorted(r.Name for r in model.by_type('IfcRailing'))
assert names == ['r1', 'r2'], names
""",
        directory / "building.ifc",
    )
    svg = (directory / "plan.svg").read_text()
    # Below the 1200 mm cut: seen from above, in the plan's projection.
    assert svg.count('class="projection"') >= 1


def test_railings_placed_on_a_stair_stand_on_its_stringers_and_clear_them(settings):
    """Revit's Railing › Place on Stair: on a U-stair and an L-stair of two runs and a landing,
    each railing (one per side round the landing; at the L's inner corner one per run) stands
    on the stair (its lowest point within 7 mm of a stringer's or the landing's top) and
    overlaps no part of it."""
    import json

    from test_railings import STAIR

    from tetragon import placing

    l_stair = dict(STAIR, id="l", runs=[{"origin": [0, 0], "risers": 8},
                                       {"origin": [1000, 3240], "rotation_deg": -90,
                                        "risers": 8, "base_mm": 1400}],
                   landings=[{"outline": [[0, 2240], [1000, 2240], [1000, 3240], [0, 3240]],
                              "top_mm": 1400}])  # fmt: skip
    cases = []
    for raw in (STAIR, l_stair):
        stair = Project.model_validate(
            {"id": "s", "name": "Stair", "storeys": [{"id": "g", "name": "Ground",
             "elevation_mm": 0, "height_mm": 2800}], "elements": [raw]}
        ).model_dump(mode="json")["elements"][0]  # fmt: skip
        cases.append([stair, placing.stair_railings([stair], stair)])
    assert [len(railings) for _, railings in cases] == [2, 3]  # the L's inner corner: two
    runtime_check(
        settings,
        """
import json, sys
from tetragon.freecad_native import bootstrap, railing_shape, stair_shape
bootstrap()
for stair, railings in json.loads(sys.argv[1]):
    steps = stair_shape(stair, 0)
    for spec in railings:
        shape = railing_shape(spec, 0)
        assert shape.isValid() and len(shape.Solids) > 10, (stair['id'], spec['id'])
        overlap = sum(shape.common(solid).Volume for solid in steps.Solids)
        assert overlap < 1, (stair['id'], spec['id'], overlap)
        gap = min(shape.distToShape(solid)[0] for solid in steps.Solids)
        assert gap < 7, (stair['id'], spec['id'], gap)
""",
        json.dumps(cases),
    )


def test_ceilings_build_as_ifc_coverings_and_sections_cut_them(settings, project_data):
    """Revit's ceiling: over a room inside four 300 mm walls, at its walls' faces, its
    underside 2600 above the level, 25 mm thick, less a 500 mm square opening. It builds as a
    solid of that volume, touching the walls, exports as an IfcCovering, and a section across
    the room cuts it; the plan, cut below it, draws none of it."""
    walls = [((6000, 0), (6000, 4000)), ((6000, 4000), (0, 4000)), ((0, 4000), (0, 0))]
    project_data["elements"] += [
        {"kind": "wall", "id": f"wall_{i}", "storey": "ground", "start": list(a),
         "end": list(b), "height_mm": 3000, "thickness_mm": 300}
        for i, (a, b) in enumerate(walls)
    ] + [
        {"kind": "ceiling", "id": "c1", "storey": "ground",
         "outline": [[150, 150], [5850, 150], [5850, 3850], [150, 3850]],
         "openings": [[[2000, 2000], [2500, 2000], [2500, 2500], [2000, 2500]]]},
    ]  # fmt: skip
    project_data["drawings"] = [
        dict(id="plan", title="Plan", kind="plan", axis="z", position_mm=1200, scale=50,
             paper="A3", detail="architectural"),
        dict(id="aa", title="A-A", kind="section", axis="x", position_mm=3000, scale=50,
             paper="A3", detail="architectural"),
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd", "ifc", "svg"])
    assert result["valid"], result
    row = next(r for r in result["elements"] if r["id"] == "c1")
    assert row["volume_m3"] == pytest.approx((5.7 * 3.7 - 0.25) * 0.025, rel=1e-6)
    assert row["bounds_mm"] == pytest.approx([150, 150, 2600, 5850, 3850, 2625], abs=1e-6)
    directory = Path(result["directory"])
    runtime_check(
        settings,
        """
import sys
from tetragon.freecad_native import bootstrap
bootstrap()
import ifcopenshell
model = ifcopenshell.open(sys.argv[1])
names = [c.Name for c in model.by_type('IfcCovering')]
assert names == ['c1'], names
""",
        directory / "building.ifc",
    )
    ns = "{http://www.w3.org/2000/svg}"
    cut = {
        name: {p.get("data-element") for p in ElementTree.parse(directory / f"{name}.svg")
               .getroot().iter(ns + "path") if p.get("class") == "cut"}
        for name in ("plan", "aa")
    }  # fmt: skip
    assert "c1" in cut["aa"] and "c1" not in cut["plan"], cut


def test_fixtures_build_as_solids_export_their_ifc_classes_and_plans_draw_them(
    settings, project_data
):
    """A kitchen along a room's north wall (a tall unit, a counter with a hob on it, a sink
    unit, a counter) and a bathroom along its south wall (a bath, a WC, a basin, a shower):
    each builds as one valid solid, the counters and the tall unit as IfcFurniture, the hob as
    an IfcElectricAppliance, the rest as IfcSanitaryTerminals of their predefined types, their
    bowls finely faceted. The plan, cut at 1200, cuts the tall unit (casework) and draws the
    rest below the cut, thin: the hob's rings and the drains among them, no hatching."""
    walls = [((6000, 0), (6000, 4000)), ((6000, 4000), (0, 4000)), ((0, 4000), (0, 0))]
    kitchen = [
        ("tall", "tall_unit", 460, {}),
        ("c1", "counter", 1360, {"width_mm": 1200}),
        ("sink", "sink", 2260, {}),
        ("c2", "counter", 2860, {}),
    ]
    bath = [("bath", "bath", 1200, 510), ("wc", "wc", 2700, 430), ("basin", "basin", 3500, 360),
            ("shower", "shower", 5390, 610)]  # fmt: skip
    project_data["elements"] += [
        {"kind": "wall", "id": f"wall_{i}", "storey": "ground", "start": list(a),
         "end": list(b), "height_mm": 3000, "thickness_mm": 300}
        for i, (a, b) in enumerate(walls)
    ] + [
        {"kind": "fixture", "id": id, "storey": "ground", "fixture_type": kind,
         "position": [x, 3540], **size}
        for id, kind, x, size in kitchen
    ] + [
        {"kind": "fixture", "id": "hob", "storey": "ground", "fixture_type": "hob",
         "position": [1360, 3550]},
    ] + [
        {"kind": "fixture", "id": id, "storey": "ground", "fixture_type": kind,
         "position": [x, y], "rotation_deg": 180}
        for id, kind, x, y in bath
    ]  # fmt: skip
    project_data["drawings"] = [
        dict(id="plan", title="Plan", kind="plan", axis="z", position_mm=1200, scale=50,
             paper="A3", detail="architectural")
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd", "ifc", "svg"])
    assert result["valid"], result
    rows = {r["id"]: r for r in result["elements"] if r["kind"] == "fixture"}
    assert len(rows) == 9 and all(r["valid"] and r["solids"] == 1 for r in rows.values()), rows
    assert {id: r["ifc_type"] for id, r in rows.items()} == {
        "tall": "Furniture", "c1": "Furniture", "c2": "Furniture", "sink": "Sanitary Terminal",
        "hob": "Electric Appliance", "bath": "Sanitary Terminal", "wc": "Sanitary Terminal",
        "basin": "Sanitary Terminal", "shower": "Sanitary Terminal",
    }  # fmt: skip
    # A counter: its worktop, its units 20 mm back from the worktop's front, its plinth 60 back
    # from theirs; a tall unit on its plinth.
    assert rows["c1"]["volume_m3"] == pytest.approx(
        1.2 * (0.6 * 0.03 + 0.58 * 0.77 + 0.52 * 0.1), rel=1e-6
    )
    assert rows["tall"]["volume_m3"] == pytest.approx(0.6 * (0.6 * 2.0 + 0.54 * 0.1), rel=1e-6)
    # Turned 180°, the WC's back is against the south wall's inner face; the hob lies on c1.
    assert rows["wc"]["bounds_mm"] == pytest.approx([2520, 160, 0, 2880, 700, 1000], abs=1e-6)
    assert rows["hob"]["bounds_mm"][2::3] == pytest.approx([900, 906], abs=1e-6)
    directory = Path(result["directory"])
    runtime_check(
        settings,
        """
import json, sys
from tetragon.freecad_native import bootstrap
bootstrap()
import ifcopenshell, ifcopenshell.geom
model = ifcopenshell.open(sys.argv[1])
found = {e.Name: (e.is_a(), e.PredefinedType, e.ObjectType)
         for c in ('IfcFurniture', 'IfcSanitaryTerminal', 'IfcElectricAppliance')
         for e in model.by_type(c)}
assert found == {
    'tall': ('IfcFurniture', 'USERDEFINED', 'Kitchen tall unit'),
    'c1': ('IfcFurniture', 'USERDEFINED', 'Kitchen counter'),
    'c2': ('IfcFurniture', 'USERDEFINED', 'Kitchen counter'),
    'sink': ('IfcSanitaryTerminal', 'SINK', None),
    'hob': ('IfcElectricAppliance', 'ELECTRICCOOKER', None),
    'bath': ('IfcSanitaryTerminal', 'BATH', None),
    'wc': ('IfcSanitaryTerminal', 'TOILETPAN', None),
    'basin': ('IfcSanitaryTerminal', 'WASHHANDBASIN', None),
    'shower': ('IfcSanitaryTerminal', 'SHOWER', None),
}, found
# The basin's oval bowl and rounded corners faceted finely: its body's volume, not a polygon's.
settings = ifcopenshell.geom.settings()
basin = next(e for e in model.by_type('IfcSanitaryTerminal') if e.Name == 'basin')
mesh = ifcopenshell.geom.create_shape(settings, basin).geometry
v, f = mesh.verts, mesh.faces
volume = abs(sum(
    (lambda a, b, c: a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0])
     + a[2] * (b[0] * c[1] - b[1] * c[0]))(*(v[3 * f[i + k]:3 * f[i + k] + 3] for k in range(3)))
    for i in range(0, len(f), 3)) / 6)
assert abs(volume - float(sys.argv[2])) < 0.002 * float(sys.argv[2]), (volume, sys.argv[2])
""",
        directory / "building.ifc",
        rows["basin"]["volume_m3"],
    )
    root = ElementTree.parse(directory / "plan.svg").getroot()
    ns = "{http://www.w3.org/2000/svg}"
    cuts = {p.get("data-element") for p in root.iter(ns + "path") if p.get("class") == "cut"}
    assert "tall" in cuts and not cuts & (rows.keys() - {"tall"}), cuts
    # The hob's rings (the back ones bigger), the sink's and the shower's drains, in the
    # projection's model millimetres.
    radii = sorted(round(float(c.get("r")), 1) for c in root.iter(ns + "circle"))
    assert radii == [45.0, 50.0, 71.5, 71.5, 97.5, 97.5], radii
    # Cut, the tall unit is white and thin, as a door's frame is, not a wall's hatched poché.
    (tall,) = [p for p in root.iter(ns + "path") if p.get("data-element") == "tall"]
    assert (tall.get("fill"), tall.get("stroke-width")) == ("white", "0.22")


def test_a_reflected_ceiling_plan_draws_its_levels_ceilings_and_cut_walls(settings, project_data):
    """Revit's Reflected Ceiling Plan, cut 2300 up: the walls it cuts (with no gap where the
    window, below the cut, stands), the acoustic tile ceiling's edges, its 600 mm grid and its
    height tagged in it, under the room's name and area rather than on them; no door swing,
    opening tag or anything under the cut."""
    walls = [((6000, 0), (6000, 4000)), ((6000, 4000), (0, 4000)), ((0, 4000), (0, 0))]
    project_data["elements"][1].update(sill_mm=300)  # the window's head at 1800, under the cut
    project_data["elements"] += [
        {"kind": "wall", "id": f"wall_{i}", "storey": "ground", "start": list(a),
         "end": list(b), "height_mm": 3000, "thickness_mm": 300}
        for i, (a, b) in enumerate(walls)
    ] + [
        {"kind": "door", "id": "door", "storey": "ground", "host": "wall_1", "offset_mm": 1000,
         "width_mm": 900, "height_mm": 2100},
        {"kind": "ceiling", "id": "c1", "storey": "ground", "material": "Acoustic tile ceiling",
         "thickness_mm": 20, "height_mm": 2400,
         "outline": [[150, 150], [5850, 150], [5850, 3850], [150, 3850]]},
    ]  # fmt: skip
    project_data["rooms"] = [
        {"id": "hall", "name": "Hall", "storey": "ground",
         "outline": [[150, 150], [5850, 150], [5850, 3850], [150, 3850]]},
    ]  # fmt: skip
    project_data["drawings"] = [
        dict(id="rcp", title="Ground", kind="plan", axis="z", position_mm=2300, scale=50,
             paper="A3", detail="architectural", plan_mode="ceiling"),
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["svg"])
    root = ElementTree.parse(Path(result["directory"]) / "rcp.svg").getroot()
    ns = "{http://www.w3.org/2000/svg}"
    paths = {}
    for p in root.iter(ns + "path"):
        paths.setdefault(p.get("class"), []).append(p)
    assert {p.get("data-element") for p in paths["ceiling"]} == {"c1"}
    grid = paths["ceiling-grid"][0].get("d")
    # Centred 600 mm grid inside 5700 x 3700 (x 600..5400, y 500..3500): 9 + 6 symmetric lines.
    assert grid.count("M") == 9 + 6, grid.count("M")
    assert (
        "door-swing" not in paths
        and "door-leaf" not in paths
        and "projection" not in {g.get("class") for g in root.iter(ns + "g")}
    )
    cut = {p.get("data-element") for p in paths["cut"]}
    assert "joined-walls" in cut and "window" not in cut and "door" not in cut, cut
    texts = [t.text for t in root.iter(ns + "text") if t.get("class") == "ceiling-tag"]
    assert texts == ["CH 2400"]
    # R4: no opening dimension chains on an RCP (only the two overall dimensions).
    dims = [t.text for t in root.iter(ns + "text") if t.get("class") == "dimension-label"]
    assert dims and all("overall" in (d or "") for d in dims), dims
    rooms = [t for t in root.iter(ns + "text") if t.get("class") == "room-tag"]
    name = next(t for t in rooms if t.text == "Hall")
    area = next(t for t in rooms if (t.text or "").endswith("m²"))
    assert not area.text.startswith("≈"), area.text
    (tag,) = [t for t in root.iter(ns + "text") if t.get("class") == "ceiling-tag"]
    # The ceiling's centre is the room's label point: its tag stands under both, not on them.
    assert float(tag.get("x")) == pytest.approx(float(name.get("x")), abs=0.01)
    assert float(tag.get("y")) >= float(area.get("y")) + 2.5
    assert tag.get("paint-order") == "stroke" and tag.get("stroke") == "white"
    # The room's name is haloed too, on a working sheet as on a presentation one, so the
    # ceiling grid doesn't run through it.
    assert name.get("paint-order") == "stroke" and name.get("stroke") == "white"
    assert not [t for t in root.iter(ns + "text") if (t.text or "").startswith(("D0", "W0"))]


def test_a_callout_is_drawn_closer_and_its_parent_marks_it(settings, project_data):
    """Revit's Callout: a 2000 x 1000 region of a 1:100 plan round the window becomes a 1:20
    view of it, cropped there; the plan marks it with a rounded rectangle round the region and
    a numbered head with its name."""
    from tetragon import placing

    project_data["drawings"] = [
        dict(id="plan", title="Plan", kind="plan", axis="z", position_mm=1200, scale=100,
             paper="A3", detail="architectural")
    ]  # fmt: skip
    callout = placing.callout(project_data, "plan", (500, -500), (2500, 500))
    assert callout["scale"] == 20
    project_data["drawings"].append(callout)
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    directory = Path(build(settings, ws, project, ["svg"])["directory"])
    ns = "{http://www.w3.org/2000/svg}"
    plan = ElementTree.parse(directory / "plan.svg").getroot()
    (mark,) = [g for g in plan.iter(ns + "g") if g.get("class") == "callout"]
    region = next(r for r in mark.iter(ns + "rect") if r.get("class") == "callout-region")
    # 2000 x 1000 mm at 1:100, thin dash-dot boundary (audit P13).
    assert float(region.get("width")) == pytest.approx(20, abs=0.01)
    assert float(region.get("height")) == pytest.approx(10, abs=0.01)
    assert float(region.get("stroke-width")) == pytest.approx(0.18)
    assert region.get("stroke-dasharray")
    assert [t.text for t in mark.iter(ns + "text")] == ["1", "Callout of Plan"]
    close = ElementTree.parse(directory / "callout_1.svg").getroot()
    cut = [p for p in close.iter(ns + "path") if p.get("class") == "cut"]
    xs = [float(v) for p in cut for v in re.findall(r"([-\d.]+),", p.get("d"))]
    # The wall cut 0.5 m either side of the window, at 1:20: 2000 mm is 100 mm across.
    assert max(xs) - min(xs) == pytest.approx(100, abs=0.1)


def test_an_elevation_tags_only_the_openings_it_shows(settings, project_data):
    """An elevation tags the windows of the facade it looks at, not a door in an interior wall
    behind it, nor the window of a shed behind the building that the facade hides. The tags
    stand under the window's sill, clear of its frame and bars, with a white halo: the same
    window 500 mm shorter on the same sill leaves them where they were."""
    project_data["elements"] += [
        {"kind": "wall", "id": "partition", "storey": "ground", "start": [500, 2000],
         "end": [5500, 2000], "height_mm": 2700, "thickness_mm": 100, "role": "interior"},
        {"kind": "door", "id": "inner_door", "storey": "ground", "host": "partition",
         "offset_mm": 3000, "width_mm": 900, "height_mm": 2100},
        {"kind": "wall", "id": "shed", "storey": "ground", "start": [1000, 6000],
         "end": [4000, 6000], "height_mm": 2200, "thickness_mm": 150, "role": "exterior"},
        {"kind": "window", "id": "shed_window", "storey": "ground", "host": "shed",
         "offset_mm": 1000, "width_mm": 600, "height_mm": 600, "sill_mm": 1200},
    ]  # fmt: skip
    project_data["drawings"] = [
        dict(id="south", title="South", kind="elevation", axis="y", direction=-1, scale=50,
             paper="A3", detail="architectural")
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    project = ws.save(project)
    directory = Path(build(settings, ws, project, ["svg"])["directory"])
    ns = "{http://www.w3.org/2000/svg}"
    root = ElementTree.parse(directory / "south.svg").getroot()
    tags = [t for t in root.iter(ns + "text") if t.get("class") == "opening-tag"]
    # The facade's window only: W01 and its size; not D02 (inside) or W03 (the shed's).
    assert [t.text for t in tags] == ["W01", "1200 × 1500"], [t.text for t in tags]
    # On a white ground covering both lines (a halo left specks of what ran under them
    # between the glyphs, drawing audit E4).
    (ground,) = [r for r in root.iter(ns + "rect") if r.get("class") == "text-background"]
    x0, y0 = float(ground.get("x")), float(ground.get("y"))
    x1, y1 = x0 + float(ground.get("width")), y0 + float(ground.get("height"))
    assert ground.get("fill") == "#ffffff" and ground.get("data-element") == "window"
    assert all(x0 < float(t.get("x")) < x1 and y0 < float(t.get("y")) < y1 for t in tags)
    tall = [float(t.get("y")) for t in tags]
    assert tall[1] > tall[0]  # the size under the mark
    window = next(e for e in project_data["elements"] if e["kind"] == "window")
    window["height_mm"] -= 500
    project = ws.save(Project.model_validate(project_data), expected_revision=project.revision)
    directory = Path(build(settings, ws, project, ["svg"])["directory"])
    root = ElementTree.parse(directory / "south.svg").getroot()
    short = [float(t.get("y")) for t in root.iter(ns + "text") if t.get("class") == "opening-tag"]
    # Under the sill, the tags don't move; at the window's middle they would move 5 mm (1:50).
    assert short == pytest.approx(tall, abs=0.01), (short, tall)


def test_a_sheets_title_block_is_numbered_filled_and_has_a_segmented_scale_bar(
    settings, project_data
):
    """A sheet's title block as ISO 7200 lays one out (drawing audit T1, T2, E10, P12): a
    drawing number on every sheet (derived where none is set, never "TETRAGON"), only filled
    fields joined (no "· ·"), no "Y = 0 mm" on an elevation, labelled fields with the client
    and who drew and checked it, a scale bar of alternately filled segments, and the plan's
    north mark named "Project north"."""
    project_data["client"] = "AB Example"
    project_data["drawings"] = [
        dict(id="plan", title="Plan", kind="plan", axis="z", position_mm=1200,
             detail="architectural", drawn_by="AB", checked_by="CD"),
        dict(id="south", title="South", kind="elevation", axis="y", direction=-1,
             detail="architectural", sheet_number="A-210"),
        dict(id="west", title="West", kind="elevation", axis="x", direction=-1,
             detail="architectural"),
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    directory = Path(build(settings, ws, project, ["svg"])["directory"])
    ns = "{http://www.w3.org/2000/svg}"
    numbers = {}
    for id in ("plan", "south", "west"):
        root = ElementTree.parse(directory / f"{id}.svg").getroot()
        texts = ["".join(t.itertext()) for t in root.iter(ns + "text")]
        assert not [t for t in texts if "· ·" in t or t.endswith("· ") or "TETRAGON" in t], texts
        if id != "plan":
            assert not [t for t in texts if "= 0 mm" in t], texts
        (grid,) = [g for g in root.iter(ns + "g") if g.get("class") == "title-fields"]
        cells = ["".join(t.itertext()) for t in grid.iter(ns + "text")]
        numbers[id] = cells[cells.index("Drawing no.") + 1]
        (bar,) = [g for g in root.iter(ns + "g") if g.get("class") == "scale-bar"]
        segments = [r.get("fill") for r in bar.iter(ns + "rect")]
        assert len(segments) >= 4 and segments[0] != segments[1], segments
        if id == "plan":
            assert cells[cells.index("Drawn") + 1] == "AB"
            assert cells[cells.index("Checked") + 1] == "CD"
            assert cells[cells.index("Client") + 1] == "AB Example"
            assert "Project north" in texts and "local Y" not in texts
    assert numbers == {"plan": "A-101", "south": "A-210", "west": "A-201"}, numbers


def test_a_plans_dimension_chains_add_up_to_its_overall_dimension(settings):
    """A plan's dimensions as ISO 129-1 and a practice set them (drawing audit P1, P2, P4,
    P5): a facade's chain runs from outer face to outer face, round the corners, so it adds
    up to the overall dimension; its extension lines start 1.5 mm off the wall's face; a
    vertical dimension's text reads from the right (-90°); and the overall dimensions measure
    the house, not a shed beside it."""

    def wall(id, start, end, thickness=360):
        return {"kind": "wall", "id": id, "storey": "ground", "start": start, "end": end,
                "height_mm": 3000, "thickness_mm": thickness, "role": "exterior"}  # fmt: skip

    ring = [[0, 0], [8000, 0], [8000, 6000], [0, 6000]]
    elements = [wall(f"w{i}", ring[i], ring[(i + 1) % 4]) for i in range(4)]
    elements += [
        {"kind": "window", "id": "win1", "storey": "ground", "host": "w0", "offset_mm": 1000,
         "width_mm": 1200, "height_mm": 1500, "sill_mm": 900},
        {"kind": "window", "id": "win2", "storey": "ground", "host": "w0", "offset_mm": 5000,
         "width_mm": 1200, "height_mm": 1500, "sill_mm": 900},
    ]  # fmt: skip
    shed = [[1000, 8000], [4000, 8000], [4000, 10000], [1000, 10000]]
    elements += [wall(f"s{i}", shed[i], shed[(i + 1) % 4], 150) for i in range(4)]
    data = {
        "id": "dims", "name": "Dims",
        "storeys": [{"id": "ground", "name": "Ground", "elevation_mm": 0, "height_mm": 3000}],
        "elements": elements,
        "drawings": [{"id": "plan", "title": "Plan", "kind": "plan", "axis": "z",
                      "position_mm": 1200, "detail": "architectural"}],
    }  # fmt: skip
    project = Project.model_validate(data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["svg"])
    assert result["valid"], result
    root = ElementTree.parse(Path(result["directory"]) / "plan.svg").getroot()
    left, top, scale, xmin, ymin = (float(v) for v in root.get("data-view-frame").split())
    labels = [t for t in root.iter() if t.get("class") == "dimension-label"]
    angles = {float(re.match(r"rotate\(([-\d.]+)", t.get("transform")).group(1)) for t in labels}
    # P4: horizontal or read from the right; none reads top to bottom.
    assert angles <= {0.0, -90.0}, angles
    overall = {"".join(t.itertext()) for t in labels if "overall" in "".join(t.itertext())}
    # P5: the house over its faces, 8360 by 6360; not the shed's 10075 depth with it.
    assert overall == {"8360 overall", "6360 overall"}, overall
    # P1: the south facade's chain, under the house, adds up to the overall.
    south = top + (0 + 180 - ymin) / scale  # its outer face on paper (model y -180)
    chain = [int("".join(t.itertext())) for t in labels
             if float(t.get("y")) > south and "overall" not in "".join(t.itertext())
             and float(t.get("y")) < south + 15]  # fmt: skip
    assert chain and sum(chain) == 8360, chain
    # P2: its extension lines (down the sheet from the face) start 1.5 mm off it.
    starts = []
    for n in root.iter():
        if n.get("class") == "dimension":
            pattern = r"M([-\d.]+),([-\d.]+) L([-\d.]+),([-\d.]+)"
            for x0, y0, x1, y1 in re.findall(pattern, n.get("d")):
                down = abs(float(x1) - float(x0)) < 0.01 and float(y1) > float(y0)
                if down and south - 0.1 < float(y0) < south + 5:
                    starts.append(float(y0) - south)
    assert starts and min(starts) >= 1.4, starts


def test_elevation_tags_keep_off_a_stringcourse_and_a_wall_before_the_facade(
    settings, project_data
):
    """An elevation's tags stand clear of the mouldings on the facade (drawing audit E4): a
    first floor window's tags, under its sill where a stringcourse runs, move over its head;
    the ground floor's stay under its sill. A window more than a third hidden by a wall
    before the facade (a garden wall, E8) is not tagged on that wall."""
    project_data["storeys"].append(
        {"id": "first", "name": "First", "elevation_mm": 3000, "height_mm": 3000}
    )
    project_data["elements"] += [
        {"kind": "wall", "id": "upper", "storey": "first", "start": [0, 0], "end": [6000, 0],
         "height_mm": 3000, "thickness_mm": 300},
        {"kind": "window", "id": "upper_window", "storey": "first", "host": "upper",
         "offset_mm": 1000, "width_mm": 1200, "height_mm": 1500, "sill_mm": 600},
        # A stringcourse along the facade at the first floor, 150 out and 250 high.
        {"kind": "sweep", "id": "band", "storey": "first",
         "path": [[0, -150, 0], [6000, -150, 0]],
         "profile": [[-150, 0], [0, 0], [0, 250], [-150, 250]]},
        # A garden wall 3 m before the facade, 2 m high, before a second ground floor window.
        {"kind": "wall", "id": "garden", "storey": "ground", "start": [3500, -3000],
         "end": [6000, -3000], "height_mm": 2000, "thickness_mm": 200},
        {"kind": "window", "id": "low_window", "storey": "ground", "host": "wall",
         "offset_mm": 4000, "width_mm": 1200, "height_mm": 1500, "sill_mm": 900},
    ]  # fmt: skip
    project_data["drawings"] = [
        dict(id="south", title="South", kind="elevation", axis="y", direction=-1, scale=100,
             paper="A3", detail="architectural")
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    directory = Path(build(settings, ws, project, ["svg"])["directory"])
    ns = "{http://www.w3.org/2000/svg}"
    root = ElementTree.parse(directory / "south.svg").getroot()
    left, top, scale, xmin, ymin = (float(v) for v in root.get("data-view-frame").split())

    def paper_y(z):
        return top + (-z - ymin) / scale

    tags = [t for t in root.iter(ns + "text") if t.get("class") == "opening-tag"]
    texts = [t.text for t in tags]
    assert "W01" in texts and any(t.startswith("W0") for t in texts if t != "W01"), texts

    def box(t):
        size, x, y = float(t.get("font-size")), float(t.get("x")), float(t.get("y"))
        half = len(t.text) * size * 0.3
        return x - half, y - 0.75 * size, x + half, y + 0.25 * size

    # The stringcourse: z 3000 to 3250, across the facade.
    band = (paper_y(3250), paper_y(3000))
    on_band = [t.text for t in tags if box(t)[1] < band[1] and band[0] < box(t)[3]]
    assert not on_band, on_band
    # The window behind the garden wall (z 900-2400, 2 m high): not tagged at all.
    garden_top = paper_y(2000)
    assert not [t.text for t in tags if box(t)[3] > garden_top and float(t.get("x")) > 
                left + (3500 - xmin) / scale], texts  # fmt: skip
    assert len([t for t in texts if t.startswith("W")]) == 2, texts


def test_saved_model_reopens_and_updates_host_cut(settings, project):
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd"])
    runtime_check(
        settings,
        """
import sys
from tetragon.freecad_native import bootstrap
App = bootstrap()
doc = App.openDocument(sys.argv[1])
window, wall = doc.getObject('Tg_window'), doc.getObject('Tg_wall')
assert hasattr(window.Proxy, 'current_spec')
assert abs(window.Shape.BoundBox.XMin - 1000) < 1e-6
window.Width = 1400
doc.recompute()
assert 'Invalid' not in window.State and 'Invalid' not in wall.State
assert abs(window.Shape.BoundBox.XLength - 1400) < 1e-6
assert abs(wall.Shape.Volume / 1e9 - 4.77) < 1e-6
doc.saveAs(sys.argv[2])
App.closeDocument(doc.Name)
doc = App.openDocument(sys.argv[2])
doc.recompute()
assert abs(doc.getObject('Tg_window').Width.Value - 1400) < 1e-6
assert abs(doc.getObject('Tg_wall').Shape.Volume / 1e9 - 4.77) < 1e-6
App.closeDocument(doc.Name)
""",
        Path(result["directory"]) / "building.FCStd",
        settings.workspace / "edited.FCStd",
    )


def test_window_volume_does_not_double_count_frame_intersections(settings, project):
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd"])
    window = next(e for e in result["elements"] if e["kind"] == "window")
    width, height, depth, frame, mullion, glass = 1200, 1500, 100, 60, 40, 24
    inner_w, inner_h = width - 2 * frame, height - 2 * frame
    glazing_area = (inner_w - mullion) * (inner_h - mullion)
    frame_volume = (width * height - glazing_area) * depth
    glass_volume = glazing_area * glass
    sill_projection_volume = width * 40 * 20
    assert window["volume_m3"] == pytest.approx(
        (frame_volume + glass_volume + sill_projection_volume) / 1e9, abs=1e-8
    )


def test_rotated_opening_respects_host_offset_and_storey(settings, project_data):
    project_data["storeys"][0]["elevation_mm"] = 3000
    project_data["elements"][0].update(start=[5000, 1000], end=[5000, 7000])
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd"])
    window = next(e for e in result["elements"] if e["id"] == "window")
    assert window["bounds_mm"] == pytest.approx([4950, 2000, 3900, 5090, 3200, 5400], abs=1e-5)


def test_requested_families_and_architectural_sheets(settings):
    path = Path(__file__).resolve().parents[1] / "examples/family-showcase.json"
    project = Project.model_validate_json(path.read_text())
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd", "svg", "ifc"])
    assert result["valid"]
    for thickness in (360, 480, 600, 700):
        wall = next(e for e in result["elements"] if e["id"] == f"wall_{thickness}")
        assert wall["bounds_mm"][4] - wall["bounds_mm"][1] == pytest.approx(thickness)
    balcony = next(e for e in result["elements"] if e["id"] == "balcony_0")
    assert balcony["bounds_mm"][2] == pytest.approx(2840)
    assert balcony["bounds_mm"][5] == pytest.approx(4100)
    assert balcony["solids"] > 50
    svg = (Path(result["directory"]) / "showcase_plan.svg").read_text()
    assert 'class="door-swing"' in svg and 'id="masonry"' in svg
    assert 'width="841mm"' in svg
    assert "W01" in svg
    root = ElementTree.fromstring(svg)
    swings = [
        p for p in root.iter("{http://www.w3.org/2000/svg}path") if p.get("class") == "door-swing"
    ]
    assert len(swings) == 8
    for swing in swings:
        points = re.findall(r"(-?[\d.]+),(-?[\d.]+)", swing.attrib["d"])
        # All showcase hosts face local -Y: outward swings go down on the paper.
        assert float(points[-1][1]) > float(points[0][1])
    detail = ElementTree.parse(Path(result["directory"]) / "frederiksberg_detail.svg").getroot()
    ns = "{http://www.w3.org/2000/svg}"
    scale_bars = [g for g in detail.iter(ns + "g") if g.get("class") == "scale-bar"]
    assert len(scale_bars) == 1
    rects = list(scale_bars[0].iter(ns + "rect"))
    assert len(rects) >= 4
    assert max(float(r.get("x")) + float(r.get("width")) for r in rects) <= 410
    ifc = (Path(result["directory"]) / "building.ifc").read_text()
    assert "ProductReference" in ifc and "Balcony assembly" in ifc


def test_l_and_t_wall_joins_have_no_overlap_or_gap(settings):
    project = Project.model_validate(
        {
            "id": "joins",
            "name": "Wall join regression",
            "storeys": [{"id": "g", "name": "Ground", "elevation_mm": 0, "height_mm": 3000}],
            "elements": [
                {
                    "id": "south",
                    "kind": "wall",
                    "storey": "g",
                    "start": [0, 0],
                    "end": [6000, 0],
                    "height_mm": 3000,
                    "thickness_mm": 480,
                    "role": "exterior",
                },
                {
                    "id": "east",
                    "kind": "wall",
                    "storey": "g",
                    "start": [6000, 0],
                    "end": [6000, 4000],
                    "height_mm": 3000,
                    "thickness_mm": 360,
                    "role": "exterior",
                },
                {
                    "id": "partition",
                    "kind": "wall",
                    "storey": "g",
                    "start": [3000, 0],
                    "end": [3000, 3000],
                    "height_mm": 3000,
                    "thickness_mm": 120,
                    "role": "interior",
                },
            ],
        }
    )
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd"])
    runtime_check(
        settings,
        """
import sys
from tetragon.freecad_native import bootstrap
App=bootstrap(); doc=App.openDocument(sys.argv[1]); doc.recompute()
south,east,partition=[doc.getObject('Tg_'+name) for name in ('south','east','partition')]
assert south.Shape.common(east.Shape).Volume < 1, 'L join overlaps'
assert south.Shape.common(partition.Shape).Volume < 1, 'T join overlaps'
assert south.Shape.distToShape(east.Shape)[0] < 1e-6
assert south.Shape.distToShape(partition.Shape)[0] < 1e-6
assert abs(partition.Shape.BoundBox.YMin - 240) < 1e-6
# The convex outside quadrant must also be filled, not just the overlap removed.
assert south.Shape.isInside(App.Vector(6100,-100,1500),1e-6,True) or east.Shape.isInside(App.Vector(6100,-100,1500),1e-6,True)
assert abs(south.Shape.Volume + east.Shape.Volume - (6000*480+4000*360)*3000) < 1
south.Thickness=600; doc.recompute()
assert abs(partition.Shape.BoundBox.YMin - 300) < 1e-6
assert south.Shape.common(east.Shape).Volume < 1
App.closeDocument(doc.Name)
""",
        Path(result["directory"]) / "building.FCStd",
    )


def test_oblique_reversed_layered_and_unequal_height_joins(settings):
    runtime_check(
        settings,
        """
import math
from tetragon.freecad_native import wall_shape, bootstrap
App=bootstrap()
for angle in (45, 90, 125):
    for reverse in (False, True):
        end=[6000+4000*math.cos(math.radians(angle)),4000*math.sin(math.radians(angle))]
        a=dict(id='a',kind='wall',start=[0,0],end=[6000,0],thickness_mm=480,height_mm=3000,base_mm=0,role='exterior',layers=[dict(thickness_mm=180),dict(thickness_mm=300)])
        b=dict(id='b',kind='wall',start=end if reverse else [6000,0],end=[6000,0] if reverse else end,thickness_mm=360,height_mm=2400,base_mm=0,role='exterior',layers=[])
        neighbours=[(a,0),(b,0)]
        sa,sb=[wall_shape(w,0,[],neighbours) for w in (a,b)]
        assert sa.isValid() and sb.isValid()
        assert sa.common(sb).Volume < 1,(angle,reverse)
        assert sa.distToShape(sb)[0] < 1e-6
        # Above the shorter wall, the tall wall retains its original square end.
        assert sa.isInside(App.Vector(5990,-230,2700),1e-6,True)
        assert not sa.isInside(App.Vector(6050,-230,2700),1e-6,True)
        # Each wall's layers must partition its volume without overlap.
        solids=sa.Solids
        for i,solid in enumerate(solids):
            assert all(solid.common(other).Volume < 1 for other in solids[i+1:])
# Crossing walls have deterministic ownership, independent of input ordering.
c=dict(a,id='c',start=[3000,-2000],end=[3000,2000],thickness_mm=120,layers=[],role='interior')
first=wall_shape(c,0,[],[(a,0),(c,0)])
second=wall_shape(c,0,[],[(c,0),(a,0)])
assert abs(first.Volume-(4000-480)*120*3000)<1
assert abs(first.Volume-second.Volume)<1
assert first.common(wall_shape(a,0,[],[(a,0),(c,0)])).Volume < 1
""",
    )


def test_butt_mitre_and_disallowed_corner_joins(settings):
    """Revit's Wall Joins at a corner, any angle, either way round: a butt joint runs one wall
    to the other's outer face and stops the other at its inner face; a mitre shares a plane;
    Disallow Join ends both square. An exterior and an interior wall butt by default, the
    exterior running through: the outside corner was left empty before."""
    runtime_check(
        settings,
        """
import math
from tetragon.freecad_native import wall_shape, bootstrap
App=bootstrap()
def pair(angle, reverse, a_join='auto', b_join='auto', b_role='exterior', layers=()):
    end=[6000+4000*math.cos(math.radians(angle)),4000*math.sin(math.radians(angle))]
    a=dict(id='a',kind='wall',start=[0,0],end=[6000,0],thickness_mm=480,height_mm=3000,
           base_mm=0,role='exterior',layers=[dict(thickness_mm=t) for t in layers],
           end_join=a_join)
    b=dict(id='b',kind='wall',start=end if reverse else [6000,0],end=[6000,0] if reverse else end,
           thickness_mm=360,height_mm=3000,base_mm=0,role=b_role,layers=[],
           **{('end_join' if reverse else 'start_join'): b_join})
    n=[(a,0),(b,0)]
    sa,sb=[wall_shape(w,0,[],n) for w in (a,b)]
    assert sa.isValid() and sb.isValid()
    assert sa.common(sb).Volume < 1, (angle, reverse, a_join, b_join)
    assert sa.distToShape(sb)[0] < 1e-6
    return sa, sb
def filled(sa, sb, point):
    p=App.Vector(*point)
    return sa.isInside(p,1e-6,True) or sb.isInside(p,1e-6,True)
for angle in (60, 90, 125):
    for reverse in (False, True):
        mitred=pair(angle, reverse, 'miter', 'auto')
        area=sum(s.Volume for s in mitred)
        for joins in (('butt','auto'), ('auto','butt'), ('butt','auto',(180,300))):
            sa,sb=pair(angle, reverse, *joins[:2], layers=joins[2] if len(joins)>2 else ())
            # The same corner filled, only divided between the walls another way.
            assert abs(sa.Volume+sb.Volume-area) < 1, (angle, reverse, joins)
        # Butt: a runs through and b stops at its inner face, or the other way round.
        sa,sb=pair(angle, reverse, 'auto', 'butt')
        assert sa.Volume > mitred[0].Volume + 1 and sb.Volume < mitred[1].Volume - 1
        sa,sb=pair(angle, reverse, 'butt', 'auto')
        assert sa.Volume < mitred[0].Volume - 1 and sb.Volume > mitred[1].Volume + 1
        # Disallow Join: both square at their end points; the outer corner stays open.
        sa,sb=pair(angle, reverse, 'none', 'auto')
        assert abs(sa.BoundBox.XMax-6000) < 1e-6 and not filled(sa, sb, (6005,-235,1500))
# At right angles the faces are exact: b butts against a's inner face, a runs to b's outside.
sa,sb=pair(90, False, 'auto', 'butt')
assert abs(sa.BoundBox.XMax-6180) < 1e-6 and abs(sb.BoundBox.YMin-240) < 1e-6
sa,sb=pair(90, False, 'butt', 'auto')
assert abs(sa.BoundBox.XMax-5820) < 1e-6 and abs(sb.BoundBox.YMin+240) < 1e-6
# An exterior and an interior wall: the exterior runs through and the corner is filled.
sa,sb=pair(90, False, b_role='interior')
assert abs(sa.BoundBox.XMax-6180) < 1e-6 and abs(sb.BoundBox.YMin-240) < 1e-6
assert filled(sa, sb, (6100,-200,1500))
""",
    )


def test_two_cut_plumb_eaves_end_in_a_fascia_with_the_gutter_on_it(settings):
    """Revit's Rafter Cut "Two Cut - Plumb": every eave of a gable, hip, mono and outline roof
    ends in a plumb fascia 20 mm deep and a level seat back to the underside; a mono roof's high
    end and the gable verges keep their plumb cut. The Gutter tool's gutter hangs against the
    fascia, touching it without clashing."""
    runtime_check(
        settings,
        """
import math
from tetragon.freecad_native import bootstrap, roof_shape, sweep_shape
from tetragon.families import PRESETS
from tetragon.models import Roof
from tetragon.placing import eave_gutter, roof_eaves
App=bootstrap()
base=dict(kind='roof', id='r', storey='g', origin=[0,0], length_mm=6000, width_mm=4000,
          eaves_mm=3000, pitch_deg=40, thickness_mm=240, overhang_mm=450)
outline=dict(base, roof_type='outline', outline=[[0,0],[8000,0],[8000,3000],[4000,3000],
             [4000,6000],[0,6000]], overhang_mm=0, gable_edges=[1])
cases=[dict(base, roof_type='gable'), dict(base, roof_type='hip'), dict(base, roof_type='mono'),
       outline, dict(outline, profile=[[1500, 3000]], pitch_deg=25)]
profile=PRESETS['half-round-gutter']['profile']
for spec in cases:
    spec=Roof.model_validate(spec).model_dump(mode='json')
    plumb=roof_shape(spec, 0)
    cut=roof_shape(dict(spec, rafter_cut='two_cut_plumb'), 0)
    assert cut.isValid() and len(cut.Solids) == 1, spec['roof_type']
    eaves=roof_eaves(dict(spec, rafter_cut='two_cut_plumb'))
    top=eaves[0]['z']
    assert abs(cut.BoundBox.ZMin-(top-20)) < 0.1, (spec['roof_type'], cut.BoundBox.ZMin, top)
    assert plumb.BoundBox.ZMin < top-20-50 and cut.Volume < plumb.Volume
    for eave in eaves:
        (x0,y0),(x1,y1)=eave['line']; ix,iy=eave['inward']
        mx,my=(x0+x1)/2+ix*5, (y0+y1)/2+iy*5  # just inside the drip, mid-eave
        assert cut.isInside(App.Vector(mx,my,top-15),1e-6,True), (spec['roof_type'], eave['edge'])
        assert not cut.isInside(App.Vector(mx,my,top-25),1e-6,True), (spec['roof_type'], eave['edge'])
        gutter=sweep_shape(dict(kind='gutter', id='g', path=eave_gutter(eave, profile),
                                profile=profile, closed=False), 0)
        assert gutter.common(cut).Volume < 1, (spec['roof_type'], eave['edge'])
        assert cut.distToShape(gutter)[0] < 0.5, (spec['roof_type'], eave['edge'])
# A mono roof's high end keeps its plumb cut through the slab.
mono=Roof.model_validate(dict(base, roof_type='mono', rafter_cut='two_cut_plumb')).model_dump(mode='json')
shape=roof_shape(mono, 0)
high=3000+(4000+450)*math.tan(math.radians(40))
assert shape.isInside(App.Vector(3000,4445,high-240/math.cos(math.radians(40))+5),1e-6,True)
""",
    )


def test_gutter_runs_turn_their_corners_in_one_solid_with_stop_ends(settings):
    """Revit's Roof: Gutter along connected eaves: a run round a hip roof, round an L and a T
    outline, and between an outline's gables, each one valid solid. Its volume is the profile's
    area times the path's length, with the stop-ends' plates added: a gap or an overlap at a
    mitre would change it. It touches the roof without overlap: against a Two Cut - Plumb
    fascia, and tucked under a plumb cut's edge with the drip over its trough. An outlet bores
    through its floor. A gutter without eaves sweeps as any other sweep."""
    runtime_check(
        settings,
        """
import math
from tetragon.freecad_native import bootstrap, roof_shape, sweep_shape
from tetragon.families import PRESETS
from tetragon.models import Roof, Sweep
from tetragon import gutter_runs, placing
App=bootstrap()
P=PRESETS['half-round-gutter']['profile']
def area(ring):
    return abs(sum(a[0]*b[1]-b[0]*a[1] for a,b in zip(ring, ring[1:]+ring[:1])))/2
A, H, T = area(P), area(gutter_runs.hull(P)), gutter_runs.STOP_END_MM
base=dict(kind='roof', id='r', storey='g', origin=[0,0], length_mm=6000, width_mm=4000,
          eaves_mm=3000, pitch_deg=40, thickness_mm=240, overhang_mm=450)
L=dict(base, roof_type='outline', outline=[[0,0],[8000,0],[8000,3000],[4000,3000],[4000,6000],[0,6000]],
       overhang_mm=500)
tee=dict(base, roof_type='outline', overhang_mm=300, outline=[[0,0],[9000,0],[9000,3000],[6000,3000],
         [6000,7000],[3000,7000],[3000,3000],[0,3000]])
cases=[dict(base, roof_type='hip'), dict(base, roof_type='hip', rafter_cut='two_cut_plumb'),
       dict(base, roof_type='gable'), L, dict(L, rafter_cut='two_cut_plumb'), dict(L, overhang_mm=0),
       dict(L, gable_edges=[1,4]), tee, dict(tee, gable_edges=[4], rafter_cut='two_cut_plumb')]
for spec in cases:
    spec=Roof.model_validate(spec).model_dump(mode='json')
    roof=roof_shape(spec, 0)
    label=(spec['roof_type'], spec.get('gable_edges'), spec.get('rafter_cut'), spec['overhang_mm'])
    for run in placing.eave_run_gutters(spec, P):
        record=Sweep.model_validate(dict(kind='gutter', id='g', storey='g', profile=P, **run)).model_dump(mode='json')
        gutter=sweep_shape(record, 0)
        assert gutter.isValid() and len(gutter.Solids) == 1 and len(gutter.Shells) == 1, label
        closed=gutter_runs.closed(run['path'])
        expected=A*gutter_runs.length(run['path']) + (0 if closed else 2*T*(H-A))
        assert abs(gutter.Volume-expected) < 1e-6*expected+1, (label, gutter.Volume, expected)
        assert gutter.common(roof).Volume < 1, label
        if spec.get('rafter_cut') == 'two_cut_plumb':
            assert roof.distToShape(gutter)[0] < 0.5, label  # its back on the fascia
        else:
            # Under the plumb cut's foot, mid-eave: the drip falls into the trough.
            for eave in placing.roof_eaves(spec):
                if eave['edge'] not in run['gutter_eaves']:
                    continue
                (x0,y0),(x1,y1)=eave['line']; ix,iy=eave['inward']
                mx,my=(x0+x1)/2, (y0+y1)/2
                assert roof.isInside(App.Vector(mx+ix,my+iy,eave['bottom']+2),1e-6,True), label
                assert not gutter.isInside(App.Vector(mx,my,eave['bottom']-20),1e-6,True), label
                tuck=min(37.5, spec['overhang_mm'])  # under the edge only as far as it overhangs
                if tuck:
                    floor=-math.sqrt(74**2-(75-tuck)**2)  # the trough's wall under the drip
                    assert gutter.isInside(App.Vector(mx,my,eave['bottom']+floor),1e-6,True), label
                else:  # all of it outside the edge, clear of the walls under it
                    assert not gutter.isInside(App.Vector(mx+ix,my+iy,eave['bottom']-40),1e-6,True), label
                    floor=-math.sqrt(74**2-37.5**2)
                    assert gutter.isInside(App.Vector(mx-ix*37.5,my-iy*37.5,eave['bottom']+floor),1e-6,True), label
        # Stop-ends close the free ends: no way in along the trough from either end.
        if not closed:
            for p,q in ((run['path'][0], run['path'][1]), (run['path'][-1], run['path'][-2])):
                d=math.dist(p[:2],q[:2]); u=((q[0]-p[0])/d,(q[1]-p[1])/d)
                assert gutter.isInside(App.Vector(p[0]+u[0], p[1]+u[1], p[2]-40),1e-6,True), label
                assert not gutter.isInside(App.Vector(p[0]+u[0]*5, p[1]+u[1]*5, p[2]-40),1e-6,True), label
# Outlets bore through the floor anywhere along a run, clear of its corners.
spec=Roof.model_validate(dict(base, roof_type='hip')).model_dump(mode='json')
(run,)=placing.eave_run_gutters(spec, P)
outlets=[dict(offset_mm=300, diameter_mm=91), dict(offset_mm=9000, diameter_mm=91)]
record=Sweep.model_validate(dict(kind='gutter', id='g', storey='g', profile=P, gutter_outlets=outlets, **run)).model_dump(mode='json')
bored=sweep_shape(record, 0)
assert bored.isValid() and len(bored.Solids) == 1
plain=sweep_shape(dict(record, gutter_outlets=[]), 0)
assert plain.Volume-bored.Volume > 2*math.pi*45**2*1.5
for o in outlets:
    i, d, u = gutter_runs.along(run['path'], o['offset_mm'])
    a=run['path'][i]
    assert not bored.isInside(App.Vector(a[0]+u[0]*d, a[1]+u[1]*d, a[2]-74),1e-6,True)
    assert plain.isInside(App.Vector(a[0]+u[0]*d, a[1]+u[1]*d, a[2]-74),1e-6,True)
# A gutter without eaves is swept as before: as any sweep, its corners rounded.
old=dict(kind='gutter', id='o', path=[[0,0,0],[4000,0,0],[4000,3000,0]], profile=P)
a, b = sweep_shape(old, 0), sweep_shape(dict(old, kind='sweep'), 0)
assert abs(a.Volume-b.Volume) < 1e-6 and a.BoundBox.isInside(b.BoundBox) and b.BoundBox.isInside(a.BoundBox)
""",
    )


def test_a_swept_blend_builds_from_its_profile_to_its_end_profile(settings, project_data):
    """Revit's Swept Blend: 2 m from a 400 x 400 profile to a 200 x 200 one builds one valid
    solid, its volume the prismoid's L / 6 (A0 + 4 Am + A1) = 0.1867 m3, 400 tall at its start
    and 200 at its end."""
    storey = project_data["storeys"][0]["id"]
    blend = {"id": "taper", "kind": "sweep", "storey": storey,
             "path": [[1000, 6000, 0], [3000, 6000, 0]],
             "profile": [[-200, 0], [200, 0], [200, 400], [-200, 400]],
             "profile_end": [[-100, 0], [100, 0], [100, 200], [-100, 200]]}  # fmt: skip
    project_data["elements"] = [project_data["elements"][0], blend]
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project)
    built = next(e for e in result["elements"] if e["id"] == "taper")
    assert built["volume_m3"] == pytest.approx(2.0 / 6 * (0.16 + 4 * 0.09 + 0.04), rel=0.01)
    assert built["bounds_mm"][5] == pytest.approx(400, abs=1)


def test_walls_by_face_on_a_drum_build_as_two_curved_half_walls(settings, project_data):
    """Wall by Face on a revolution's upright side: two 300 mm half-circle walls on a 4 m drum
    build valid solids, each half the annulus pi (4000^2 - 3700^2) x 6000 = 21.77 m3."""
    from tetragon.placing import walls_by_face

    storey = project_data["storeys"][0]["id"]
    project_data["storeys"][0]["height_mm"] = 6000
    drum = {"id": "drum", "kind": "form", "storey": storey, "shape": "revolution", "mass": True,
            "outline": [[6000, 6000], [14000, 6000], [14000, 14000], [6000, 14000]],
            "axis": [10000, 10000], "profile": [[0, 0], [4000, 0], [4000, 6000], [0, 8000]],
            "height_mm": 8000}  # fmt: skip
    project_data["elements"] = [drum]
    walls = walls_by_face(project_data, "drum", ["round"], {"thickness_mm": 300})
    project_data["elements"] = [drum, *walls]
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project)
    volumes = {e["id"]: e["volume_m3"] for e in result["elements"]}
    half = math.pi * (4.0**2 - 3.7**2) * 6.0 / 2
    for w in walls:
        assert volumes[w["id"]] == pytest.approx(half, rel=0.02), (w["id"], volumes)


def test_floors_by_face_in_a_drum_build_as_faceted_discs(settings, project_data):
    """Mass Floors in a revolution: the drum's floor at its level builds as one valid slab, its
    volume its faceted 4 m disc's area (n corners on the circle: n/2 r^2 sin(2 pi / n), 29 of
    them here, 0.8 % short of the circle) times its thickness."""
    from tetragon.placing import floors_by_face

    storey = project_data["storeys"][0]["id"]
    drum = {"id": "drum", "kind": "form", "storey": storey, "shape": "revolution", "mass": True,
            "outline": [[6000, 6000], [14000, 6000], [14000, 14000], [6000, 14000]],
            "axis": [10000, 10000], "profile": [[0, 0], [4000, 0], [4000, 6000], [0, 8000]],
            "height_mm": 8000}  # fmt: skip
    project_data["elements"] = [drum]
    (floor_,) = [f for f in floors_by_face(project_data, "drum") if f["storey"] == storey]
    project_data["elements"] = [drum, floor_]
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project)
    volume = next(e["volume_m3"] for e in result["elements"] if e["id"] == floor_["id"])
    thickness = floor_["thickness_mm"] / 1000
    n = len(floor_["outline"])
    assert n == 29
    assert volume == pytest.approx(n / 2 * 4.0**2 * math.sin(2 * math.pi / n) * thickness, rel=1e-3)


def test_a_wall_sweep_on_picked_walls_stands_proud_of_their_faces(settings):
    """Revit's Wall Sweep along picked walls: a cornice round a house projects out from the
    walls' exterior faces, touching them without cutting into them, mitred at every corner."""
    runtime_check(
        settings,
        """
from tetragon.freecad_native import bootstrap, sweep_shape, wall_shape
from tetragon.families import PRESETS
from tetragon.placing import sweep_along_walls
App=bootstrap()
w=lambda i,a,b: dict(id=i,kind='wall',start=a,end=b,thickness_mm=300,height_mm=3000,base_mm=0,
                     role='exterior',layers=[])
house=[w('s',[0,0],[6000,0]),w('e',[6000,0],[6000,4000]),w('n',[6000,4000],[0,4000]),w('w',[0,4000],[0,0])]
n=[(x,0) for x in house]
walls=[wall_shape(x,0,[],n) for x in house]
profile=PRESETS['masonry-cornice']['profile']
cornice=sweep_shape(dict(kind='cornice',id='c',path=sweep_along_walls(house,2850),profile=profile),0)
assert cornice.isValid() and len(cornice.Solids) == 1
for shape in walls:
    assert shape.common(cornice).Volume < 1
assert min(shape.distToShape(cornice)[0] for shape in walls) < 1e-3
# Outside every face by its projection, at its height, all the way round.
box=cornice.BoundBox
assert abs(box.XMin+150+180) < 1e-3 and abs(box.XMax-6150-180) < 1e-3
assert abs(box.YMin+150+180) < 1e-3 and abs(box.YMax-4150-180) < 1e-3
assert abs(box.ZMin-2850) < 1e-3 and abs(box.ZMax-3000) < 1e-3
""",
    )


def test_a_roof_by_picked_walls_overhangs_and_its_walls_rise_to_it(settings):
    """Revit's Roof by Footprint with Pick Walls on an L-shaped house: the roof overhangs its
    walls' outer faces and ends in a Two Cut - Plumb fascia; the attached walls are capped by
    it, touching it without overlap; the wall under the edge made a gable rises to a point."""
    from tetragon import placing

    corners = [(0, 0), (8000, 0), (8000, 3000), (4000, 3000), (4000, 6000), (0, 6000)]
    walls = [{"kind": "wall", "id": f"w{i}", "storey": "g", "start": list(a),
              "end": list(corners[(i + 1) % 6]), "height_mm": 2800, "thickness_mm": 300,
              "role": "exterior"} for i, a in enumerate(corners)]  # fmt: skip
    roof, attached = placing.roof_by_walls(walls, walls, "g", None, 500, "two_cut_plumb")
    roof = placing.slope_toggled(roof, 1)  # the wing's end: a gable
    project = Project.model_validate(
        {
            "id": "picked",
            "name": "Roof by picked walls",
            "storeys": [{"id": "g", "name": "Ground", "elevation_mm": 0, "height_mm": 2800}],
            "elements": [*attached, roof],
        }
    )
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd"])
    drip = placing.roof_eaves(roof)[0]["z"]
    runtime_check(
        settings,
        f"""
import sys
from tetragon.freecad_native import bootstrap
App=bootstrap(); doc=App.openDocument(sys.argv[1])
roof=doc.getObject('Tg_roof_1').Shape
assert roof.isValid() and len(roof.Solids) == 1
assert abs(roof.BoundBox.ZMin-({drip}-20)) < 0.1, roof.BoundBox.ZMin
assert roof.BoundBox.XMin < -640 and roof.BoundBox.YMin < -640  # 150 to the face, 500 out
for i in range(6):
    wall=doc.getObject(f'Tg_w{{i}}').Shape
    assert wall.common(roof).Volume < 1, i
    assert wall.distToShape(roof)[0] < 1e-3, i
gable=doc.getObject('Tg_w1').Shape
assert gable.BoundBox.ZMax > 2800+1000, gable.BoundBox.ZMax  # up under the wing's ridge
App.closeDocument(doc.Name)
""",
        Path(result["directory"]) / "building.FCStd",
    )


def test_loft_partitions_attached_to_the_roof_follow_its_slopes(settings):
    """Revit's Attach Top/Base in a loft: a partition across the house and a knee wall along it,
    attached to the gable roof over them, rise to its underside and follow both slopes."""
    from tetragon import placing

    storeys = [{"id": "g", "name": "Ground", "elevation_mm": 0, "height_mm": 3000},
               {"id": "loft", "name": "Loft", "elevation_mm": 3000, "height_mm": 3000}]  # fmt: skip
    roof = {"kind": "roof", "id": "r", "storey": "loft", "origin": [-150, -150],
            "length_mm": 6300, "width_mm": 4300, "eaves_mm": 300, "pitch_deg": 40,
            "thickness_mm": 200, "overhang_mm": 300, "roof_type": "gable"}  # fmt: skip
    partition = {"kind": "wall", "id": "p", "storey": "loft", "start": [3000, 300],
                 "end": [3000, 3700], "height_mm": 600, "thickness_mm": 100,
                 "role": "interior"}  # fmt: skip
    knee = {"kind": "wall", "id": "k", "storey": "loft", "start": [500, 900], "end": [2950, 900],
            "height_mm": 600, "thickness_mm": 100, "role": "interior"}  # fmt: skip
    attached = placing.attached_tops([partition, knee], roof, storeys)
    project = Project.model_validate(
        {
            "id": "loft",
            "name": "Loft partitions",
            "storeys": storeys,
            "elements": [*attached, roof],
        }  # fmt: skip
    )
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd"])
    runtime_check(
        settings,
        """
import math, sys
from tetragon.freecad_native import bootstrap
App=bootstrap(); doc=App.openDocument(sys.argv[1])
roof=doc.getObject('Tg_r').Shape
for id in ('p','k'):
    wall=doc.getObject('Tg_'+id).Shape
    assert wall.isValid() and wall.common(roof).Volume < 1, id
    assert wall.distToShape(roof)[0] < 1e-3, id
# The partition's top follows both slopes up to the ridge's underside.
p=doc.getObject('Tg_p').Shape
tan=math.tan(math.radians(40)); under=200/math.cos(math.radians(40))
ridge=3000+300+(4300/2)*tan-under
assert abs(p.BoundBox.ZMax-ridge) < 1, (p.BoundBox.ZMax, ridge)
# Where it meets the slope 1150 in from the eave line at y = -150: the underside's height.
low=3000+300+(300+150)*tan-under
assert p.isInside(App.Vector(3000,300,low-5),1e-6,True) and not p.isInside(App.Vector(3000,300,low+5),1e-6,True)
App.closeDocument(doc.Name)
""",
        Path(result["directory"]) / "building.FCStd",
    )


def test_a_wall_attached_by_its_base_stands_on_the_roof_under_it(settings):
    """Revit's Attach Top/Base with Base: a loft wall across a lower annex's 30° gable roof
    stands on it (Wall.base_by). Its bottom follows the roof's top up one slope and down the
    other, nothing of it inside the roof, its top where it was."""
    from tetragon import placing

    storeys = [{"id": "g", "name": "Ground", "elevation_mm": 0, "height_mm": 3000},
               {"id": "loft", "name": "Loft", "elevation_mm": 3000, "height_mm": 3000}]  # fmt: skip
    roof = {"kind": "roof", "id": "r", "storey": "g", "origin": [-150, -150],
            "length_mm": 6300, "width_mm": 4300, "eaves_mm": 2700, "pitch_deg": 30,
            "thickness_mm": 200, "overhang_mm": 300, "roof_type": "gable"}  # fmt: skip
    wall = {"kind": "wall", "id": "w", "storey": "loft", "start": [3000, 500],
            "end": [3000, 3500], "height_mm": 1500, "thickness_mm": 100,
            "role": "interior"}  # fmt: skip
    (stood,) = placing.attached_bases([wall], roof, storeys)
    project = Project.model_validate(
        {"id": "annex", "name": "Annex", "storeys": storeys, "elements": [stood, roof]}
    )
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd"])
    runtime_check(
        settings,
        """
import math, sys
from tetragon.freecad_native import bootstrap
App=bootstrap(); doc=App.openDocument(sys.argv[1])
roof=doc.getObject('Tg_r').Shape; wall=doc.getObject('Tg_w').Shape
assert wall.isValid() and wall.common(roof).Volume < 1, wall.common(roof).Volume
assert wall.distToShape(roof)[0] < 1e-3
assert abs(wall.BoundBox.ZMax - 4500) < 1e-6, wall.BoundBox.ZMax
tan=math.tan(math.radians(30))
# The roof's top over the eave line at y = -150, rising to the ridge at y = 2000.
for y in (1000, 2000, 3000):
    top=2700+(2150-abs(y-2000))*tan
    inside=lambda z: wall.isInside(App.Vector(3000,y,z),1e-6,True)
    assert inside(top+5) and not inside(top-5), (y, top)
App.closeDocument(doc.Name)
""",
        Path(result["directory"]) / "building.FCStd",
    )


def test_a_stacked_wall_builds_its_parts_with_their_bands_joins_and_materials(settings):
    """Revit's Stacked Wall: two walls meeting at a mitred corner, each a brick plinth 1000 high
    standing 120 proud outside over a rendered wall. Each part is its own solid in its band,
    the plinths' mitre carried out to their faces; a window cuts the rendered part and a door
    both; the render and the coloured elevation take each part's material and colour."""
    plinth = {"height_mm": 1000, "thickness_mm": 480, "offset_mm": -60,
              "material": "Red brick", "display_color": "#6b3a2a"}  # fmt: skip
    rendered = {"thickness_mm": 360, "material": "Rendered masonry"}

    def wall(id, start, end):
        return {"kind": "wall", "id": id, "storey": "g", "start": start, "end": end,
                "height_mm": 3000, "thickness_mm": 360, "role": "exterior",
                "stack": [plinth, rendered]}  # fmt: skip

    elements = [
        wall("a", [0, 0], [6000, 0]),
        wall("b", [6000, 0], [6000, 4000]),
        {"kind": "window", "id": "win", "storey": "g", "host": "a", "offset_mm": 1500,
         "width_mm": 1000, "height_mm": 1200, "sill_mm": 1500},
        {"kind": "door", "id": "d", "storey": "g", "host": "a", "offset_mm": 3500,
         "width_mm": 900, "height_mm": 2100, "sill_mm": 0},
    ]  # fmt: skip
    south = {"id": "south", "title": "South", "kind": "elevation", "axis": "y", "direction": -1,
             "scale": 50, "paper": "A3", "detail": "architectural", "presentation": {}}  # fmt: skip
    project = Project.model_validate({"id": "stacked", "name": "Stacked", "elements": elements,
        "storeys": [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}],
        "drawings": [south]})  # fmt: skip
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd", "mesh", "svg"])
    runtime_check(
        settings,
        """
import sys
from tetragon.freecad_native import bootstrap
App=bootstrap(); doc=App.openDocument(sys.argv[1])
V=App.Vector
a=doc.getObject('Tg_a').Shape; b=doc.getObject('Tg_b').Shape
assert a.isValid() and b.isValid() and a.common(b).Volume < 1, a.common(b).Volume
# The door splits the plinth in two, either side of it; the rendered part stands on both.
lows=[s for s in a.Solids if round(s.BoundBox.ZMax) == 1000 and round(s.BoundBox.ZMin) == 0]
highs=[s for s in a.Solids if round(s.BoundBox.ZMin) == 1000 and round(s.BoundBox.ZMax) == 3000]
assert (len(lows), len(highs), len(a.Solids)) == (2, 1, 3), [s.BoundBox for s in a.Solids]
low=max(lows, key=lambda s: s.Volume); high=highs[0]
# Along the wall, away from the corner: the plinth from -300 to 180, the wall above +-180.
at=lambda shape, x, y, z: shape.isInside(V(x, y, z), 1e-6, True)
assert at(low, 1000, -295, 500) and not at(low, 1000, -305, 500) and at(low, 1000, 175, 500)
assert not at(low, 1000, 185, 500)
assert at(high, 1000, -175, 2000) and not at(high, 1000, -185, 2000)
# The window cuts the rendered part, the door both, the plinth's proud face too.
assert not at(a, 2000, 0, 2000) and not at(a, 3950, -250, 500) and not at(a, 3950, 0, 2000)
assert at(a, 1000, -250, 500)
# The corner: the plinths meet on the mitre out to the outer corner, nothing missing there.
plinths=[s for s in (*a.Solids, *b.Solids) if s.BoundBox.ZMax < 1001]
assert any(at(s, 6250, -250, 500) for s in plinths)
assert any(at(s, 6150, 150, 500) for s in plinths)
App.closeDocument(doc.Name)
""",
        Path(result["directory"]) / "building.FCStd",
    )
    mesh = json.loads((Path(result["directory"]) / "render-mesh.json").read_text())
    parts = {(m["role"], m.get("display_color")) for m in mesh["meshes"] if m["element_id"] == "a"}
    assert parts == {("brick", "#6b3a2a"), ("plaster", None)}
    # The coloured elevation paints the plinth its own brick, the wall above the house colour.
    fills = set(
        re.findall(r'fill="(#[0-9a-f]{6})"', (Path(result["directory"]) / "south.svg").read_text())
    )
    assert "#6b3a2a" in fills and "#d9c89e" in fills, fills


def test_a_window_in_a_stacked_walls_offset_part_sits_in_that_part(settings):
    """A window with a brick head arch in a stacked wall's upper part, set 60 mm in from the
    plinth's line: the window, its arch on the part's own exterior face, and its hole all
    stand in that part's band (stacked_walls.part_host), not on the wall's reference faces."""
    wall = {"kind": "wall", "id": "w", "storey": "g", "start": [0, 0], "end": [6000, 0],
            "height_mm": 3000, "thickness_mm": 360, "role": "exterior",
            "stack": [{"height_mm": 1000, "thickness_mm": 480},
                      {"thickness_mm": 240, "offset_mm": 60}]}  # fmt: skip
    window = {"kind": "window", "id": "win", "storey": "g", "host": "w", "offset_mm": 2000,
              "width_mm": 1000, "height_mm": 1200, "sill_mm": 1500, "head_arch": {}}  # fmt: skip
    project = Project.model_validate({"id": "offset", "name": "Offset", "elements": [wall, window],
        "storeys": [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}]})  # fmt: skip
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd"])
    runtime_check(
        settings,
        """
import sys
from tetragon.freecad_native import bootstrap
App=bootstrap(); doc=App.openDocument(sys.argv[1])
V=App.Vector
win=doc.getObject('Tg_win').Shape; w=doc.getObject('Tg_w').Shape
# The upper part's band: -60 (its exterior face) to 180.
box=win.BoundBox
assert box.YMin > -61 and box.YMax < 181, box
arch=max(win.Solids, key=lambda s: s.BoundBox.ZMax)
assert abs(arch.BoundBox.YMin + 60) < 1, arch.BoundBox
assert w.isValid() and win.common(w).Volume < 1, win.common(w).Volume
# The hole goes through the part from face to face, beside the window's frame.
assert not w.isInside(V(2500, -55, 2100), 1e-6, True) and not w.isInside(V(2500, 175, 2100), 1e-6, True)
assert w.isInside(V(1000, -55, 2100), 1e-6, True) and not w.isInside(V(1000, -65, 2100), 1e-6, True)
App.closeDocument(doc.Name)
""",
        Path(result["directory"]) / "building.FCStd",
    )


def test_a_two_cut_roof_over_walls_sits_flush_on_a_cornice_along_them(settings):
    """The agents' Revit operations together: a roof over walls with Two Cut - Plumb eaves, a
    masonry cornice along the walls with its top at the fascia's foot, and a loft partition
    attached to the roof. The roof's level seat lies on the cornice, the fascia over its front,
    without overlap; the walls and the partition meet the roof's underside."""
    from tetragon.service import Tetragon

    corners = [(0, 0), (9000, 0), (9000, 6000), (0, 6000)]
    walls = [{"kind": "wall", "id": f"w{i}", "storey": "g", "start": list(a),
              "end": list(corners[(i + 1) % 4]), "height_mm": 3000, "thickness_mm": 360,
              "role": "exterior"} for i, a in enumerate(corners)]  # fmt: skip
    walls.append({"kind": "wall", "id": "loft", "storey": "g", "start": [4500, 1500],
                  "end": [4500, 4500], "height_mm": 2500, "thickness_mm": 100,
                  "role": "interior"})  # fmt: skip
    service = Tetragon(settings)
    service.workspace.save(
        Project.model_validate(
            {
                "id": "seat",
                "name": "Seated eaves",
                "elements": walls,
                "storeys": [{"id": "g", "name": "Ground", "elevation_mm": 0, "height_mm": 3000}],
            }
        )  # fmt: skip
    )
    project = service.roof_over_walls(
        "seat", 0, ["w0", "w1", "w2", "w3"], pitch_deg=40, overhang_mm=180,
        gable_wall_ids=["w1", "w3"], roof_id="roof",
    )  # fmt: skip
    roof = next(e for e in project.elements if e.id == "roof")
    seat = roof.eaves_mm - 180 * math.tan(math.radians(40)) - 20
    project = service.sweep_along_walls(
        "seat", 1, ["w0", "w1", "w2", "w3"], family="masonry-cornice", sweep_id="cornice",
        under_roof_id="roof",
    )  # fmt: skip
    project = service.attach_walls("seat", 2, ["loft"], "roof")
    result = build(settings, service.workspace, project, ["fcstd"])
    runtime_check(
        settings,
        f"""
import sys
from tetragon.freecad_native import bootstrap
App=bootstrap(); doc=App.openDocument(sys.argv[1])
shape=lambda id: doc.getObject('Tg_'+id).Shape
roof, cornice = shape('roof'), shape('cornice')
assert roof.isValid() and cornice.isValid()
overlap, gap = roof.common(cornice).Volume, roof.distToShape(cornice)[0]
assert overlap < 1 and gap < 1e-3, (overlap, gap, roof.BoundBox.ZMin, cornice.BoundBox.ZMax)
assert abs(cornice.BoundBox.ZMax-{seat}) < 0.2 and abs(roof.BoundBox.ZMin-{seat}) < 0.2
for id in ('w0','w1','w2','w3','loft'):
    assert shape(id).common(roof).Volume < 1, id
    assert shape(id).common(cornice).Volume < 1, id
    assert shape(id).distToShape(roof)[0] < 1e-3, id
App.closeDocument(doc.Name)
""",
        Path(result["directory"]) / "building.FCStd",
    )


def test_dormers_added_from_plan_points_build_and_open_their_roof(settings):
    """add_dormers on a roof over walls: each dormer builds on its slope, opens the roof and
    touches it without overlap; one past the ridge is refused by the build, named."""
    from tetragon.service import Tetragon

    corners = [(0, 0), (9000, 0), (9000, 6000), (0, 6000)]
    walls = [{"kind": "wall", "id": f"w{i}", "storey": "g", "start": list(a),
              "end": list(corners[(i + 1) % 4]), "height_mm": 3000, "thickness_mm": 360,
              "role": "exterior"} for i, a in enumerate(corners)]  # fmt: skip
    service = Tetragon(settings)
    service.workspace.save(
        Project.model_validate(
            {
                "id": "kviste",
                "name": "Dormers",
                "elements": walls,
                "storeys": [{"id": "g", "name": "Ground", "elevation_mm": 0, "height_mm": 3000}],
            }
        )  # fmt: skip
    )
    service.roof_over_walls(
        "kviste", 0, ["w0", "w1", "w2", "w3"], pitch_deg=40, overhang_mm=300,
        gable_wall_ids=["w1", "w3"], roof_id="roof",
    )  # fmt: skip
    plain = build(settings, service.workspace, service.workspace.load("kviste"), ["fcstd"])
    project = service.add_dormers(
        "kviste", 1, "roof", [[2500, 600], [6500, 600], [4500, 5400]], width_mm=1400,
        front_height_mm=900, window_height_mm=600,
    )  # fmt: skip
    result = build(settings, service.workspace, project, ["fcstd"])
    runtime_check(
        settings,
        """
import sys
from tetragon.freecad_native import bootstrap
App=bootstrap()
before=App.openDocument(sys.argv[2]).getObject('Tg_roof').Shape.Volume
doc=App.openDocument(sys.argv[1])
roof=doc.getObject('Tg_roof').Shape
assert roof.isValid() and roof.Volume < before - 1e5, (roof.Volume, before)
for id in ('dormer_1','dormer_2','dormer_3'):
    dormer=doc.getObject('Tg_'+id).Shape
    assert dormer.isValid() and dormer.Volume > 0, id
    assert dormer.common(roof).Volume < 1 and dormer.distToShape(roof)[0] < 1e-3, id
""",
        Path(result["directory"]) / "building.FCStd",
        Path(plain["directory"]) / "building.FCStd",
    )
    project = service.add_dormers("kviste", 2, "roof", [[4500, 2900]], front_height_mm=1800)
    with pytest.raises(Exception, match="dormer_4 on roof roof does not stand on one slope"):
        build(settings, service.workspace, project, ["fcstd"])


def test_linked_native_sheets_pdf_layers_and_external_sill(settings, project_data):
    project_data["elements"][0]["party_wall"] = True
    project_data["elements"][1]["external_sill"] = {
        "projection_mm": 80,
        "thickness_mm": 40,
        "slope_deg": 8,
        "side_overhang_mm": 25,
        "embed_mm": 30,
    }
    project_data["elements"].append(
        {
            "kind": "slab",
            "id": "floor",
            "storey": "ground",
            "outline": [[0, -150], [6000, -150], [6000, 3000], [0, 3000]],
            "thickness_mm": 200,
            "base_mm": -200,
            "layers": [
                {"material": "Structure", "thickness_mm": 170},
                {"material": "Finish", "thickness_mm": 30},
            ],
        }
    )
    project_data["drawings"] = [
        {
            "id": "plan",
            "title": "Plan",
            "kind": "plan",
            "axis": "z",
            "position_mm": 1200,
            "scale": 50,
            "detail": "architectural",
            "sheet_number": "A-101",
            "show_sill_heights": True,
            "annotations": [
                {
                    "id": "boundary",
                    "kind": "party_line",
                    "boundary_type": "party_wall",
                    "host_wall_id": "wall",
                    "points": [[0, 0, 1200], [6000, 0, 1200]],
                    "text": "Party-wall reference",
                },
                {
                    "id": "street",
                    "kind": "street",
                    "space": "paper",
                    "points": [[20, 22, 0]],
                    "text": "Eksempelvej 12A",
                },
            ],
        },
        {
            "id": "facade",
            "title": "Facade",
            "kind": "elevation",
            "axis": "y",
            "direction": -1,
            "scale": 50,
            "detail": "architectural",
            "sheet_number": "A-201",
        },
    ]
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd", "svg", "pdf", "ifc"])
    directory = Path(result["directory"])
    assert len(result["sheets"]) == 2
    svg = (directory / "plan.svg").read_text()
    assert 'stroke-dasharray="8 2 1 2"' in svg
    assert "Party-wall reference [provisional]" in svg
    assert "BK 900*" in svg and "Eksempelvej 12A" in svg
    assert 'class="material-hatch"' in svg
    for name in ("plan.pdf", "facade.pdf", "drawing-set.pdf"):
        data = (directory / name).read_bytes()
        assert data.startswith(b"%PDF-") and len(data) > 10000
    portable = settings.workspace / "portable.FCStd"
    shutil.copyfile(directory / "building.FCStd", portable)
    runtime_check(
        settings,
        """
import sys
from pathlib import Path
from tetragon.freecad_native import bootstrap
App=bootstrap();doc=App.openDocument(sys.argv[1]);doc.recompute()
page,view=doc.getObject('Sheet_plan'),doc.getObject('View_plan')
assert view in page.Views and page in view.InList
assert Path(page.Template.PageResult).is_file()
assert hasattr(view.Proxy,'execute') and len(view.SourceObjects)==3
window,wall,floor=[doc.getObject('Tg_'+name) for name in ('window','wall','floor')]
assert window.Shape.common(wall.Shape).Volume < 1
assert window.Shape.BoundBox.YMin < -229.99
assert window.Shape.BoundBox.ZMin < 860
assert len(floor.Shape.Solids)==2
assert floor.Shape.Solids[0].common(floor.Shape.Solids[1]).Volume < 1
before=view.Symbol
window.Width=1400;doc.recompute()
assert view.Symbol!=before
assert 'Invalid' not in view.State and 'Invalid' not in window.State
assert window.Shape.common(wall.Shape).Volume < 1
App.closeDocument(doc.Name)
""",
        portable,
    )


def test_presentation_native_faces_patterns_and_axonometry(settings, project_data):
    project_data["elements"][0]["role"] = "exterior"
    project_data["drawings"] = [
        {
            "id": "colour",
            "title": "Material facade",
            "kind": "elevation",
            "axis": "y",
            "direction": -1,
            "scale": 50,
            "paper": "A4",
            "detail": "architectural",
            "presentation": {},
        },
        {
            "id": "model",
            "title": "Model",
            "kind": "axonometric",
            "axis": "z",
            "scale": 40,
            "paper": "A4",
            "detail": "architectural",
            "presentation": {"show_dimensions": True},
        },
    ]
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd", "svg", "pdf"])
    directory = Path(result["directory"])
    svg = (directory / "colour.svg").read_text()
    assert 'class="surface"' in svg and 'class="surface-pattern"' in svg
    assert 'data-material="glass"' in svg and 'fill="#d9c89e"' in svg
    assert 'class="presentation-frame"' in svg and 'width="297mm"' in svg
    assert "W01" not in svg and "overall" not in svg
    assert "Axonometric model view" in (directory / "model.svg").read_text()
    assert 'class="model-render"' in (directory / "model.svg").read_text()
    assert result["elements"][0]["volume_m3"] == pytest.approx(4.86)
    runtime_check(
        settings,
        """
import sys
from tetragon.freecad_native import bootstrap
App=bootstrap();doc=App.openDocument(sys.argv[1]);doc.recompute()
view=doc.getObject('View_colour');before=view.Symbol
doc.getObject('Tg_window').Width=1400;doc.recompute()
assert before!=view.Symbol and 'Invalid' not in view.State
assert 'surface-pattern' in view.Symbol
App.closeDocument(doc.Name)
""",
        directory / "building.FCStd",
    )


def test_balcony_stair_access_is_clear_of_railing(settings):
    runtime_check(
        settings,
        """
from tetragon.freecad_native import bootstrap,balcony_shape
App=bootstrap()
import Part
spec=dict(width_mm=3600,projection_mm=1500,frame_height_mm=160,frame_width_mm=70,steel_mm=6,
 deck_mm=25,board_mm=120,board_gap_mm=6,railing_height_mm=1100,railing_style='vesterbro',
 max_clear_gap_mm=90,origin=[0,0],base_mm=0,rotation_deg=0)
closed=balcony_shape(spec,0)
spec['railing_openings']=[dict(edge='front',offset_mm=2360,width_mm=940)]
opened=balcony_shape(spec,0)
probe=Part.makeBox(898,80,800,App.Vector(2401,1440,200))
assert closed.common(probe).Volume>1000
assert opened.isValid() and opened.Volume>0 and opened.Volume<closed.Volume
assert opened.common(probe).Volume<1
spec['width_mm']=2500
try:
 balcony_shape(spec,0)
except ValueError as error:
 assert 'no longer fits' in str(error)
else:
 raise AssertionError('Native edit accepted an out-of-bounds opening')
""",
    )


def test_axonometric_roof_occludes_nearer_internal_wall(settings):
    runtime_check(
        settings,
        """
import math,base64
from types import SimpleNamespace
from xml.etree import ElementTree as ET
from tetragon.freecad_native import bootstrap
App=bootstrap()
import Part
from PySide import QtGui
from tetragon.presentation import raster_model
objects={'roof':SimpleNamespace(Shape=Part.makeBox(6000,2000,200,App.Vector(0,0,3000))),
 'wall':SimpleNamespace(Shape=Part.makeBox(200,2000,2800,App.Vector(4800,0,0)))}
style=dict(wall_color='#d9c89e',roof_color='#ba704d',joinery_color='#51473b',glass_color='#c6d3d1',surface_patterns=False)
paper=lambda p:((p[0]+p[1])/math.sqrt(2)/50,(p[0]-p[1]-2*p[2])/math.sqrt(6)/50)
svg=raster_model(objects,{'roof':{'kind':'roof'},'wall':{'kind':'wall'}},{'presentation':style},paper)
image=ET.fromstring(svg)
png=base64.b64decode(image.attrib['{http://www.w3.org/1999/xlink}href'].split(',')[1])
q=QtGui.QImage.fromData(png,'PNG');assert not q.isNull()
point=paper((5500,500,3200))
x=int((point[0]-float(image.attrib['x']))/float(image.attrib['width'])*q.width())
y=int((point[1]-float(image.attrib['y']))/float(image.attrib['height'])*q.height())
pixel=q.pixelColor(x,y)
# The roof in full sun, in its own colour.
assert abs(pixel.red()-186)<=1 and abs(pixel.green()-112)<=1 and abs(pixel.blue()-77)<=1,(pixel.red(),pixel.green(),pixel.blue())
""",
    )


def test_a_model_view_has_a_sun_a_shadow_and_two_sides(settings):
    """The house's shadow lies on the ground away from the sun, a balcony by itself throws
    none, direction -1 shows the other side, and lines leave a railing its colour and gaps."""
    from tetragon.models import Balcony

    balcony = Balcony(id="b", storey="ground")
    runtime_check(
        settings,
        """
import json,math,base64,sys
from types import SimpleNamespace
from xml.etree import ElementTree as ET
from tetragon.freecad_native import bootstrap
App=bootstrap()
import Part
from PySide import QtGui
from tetragon.presentation import raster_model
style=dict(wall_color='#d9c89e',roof_color='#ba704d',joinery_color='#51473b',glass_color='#c6d3d1',surface_patterns=False)
box=lambda *a: SimpleNamespace(Shape=Part.makeBox(*a))
def view(objects,kinds,sign=1,unit=50):
 def paper(p):
  x,y=sign*p[0],sign*p[1]
  return 200+(x+y)/math.sqrt(2)/unit,150+(x-y-2*p[2])/math.sqrt(6)/unit
 svg=raster_model(objects,kinds,dict(presentation=style,direction=sign,scale=unit),paper)
 image=ET.fromstring(svg)
 q=QtGui.QImage.fromData(base64.b64decode(image.attrib['{http://www.w3.org/1999/xlink}href'].split(',')[1]),'PNG')
 def colour(*p):
  at=paper(p)
  x=int((at[0]-float(image.attrib['x']))/float(image.attrib['width'])*q.width())
  y=int((at[1]-float(image.attrib['y']))/float(image.attrib['height'])*q.height())
  c=q.pixelColor(x,y);return c.red(),c.green(),c.blue()
 return colour
house={'wall':box(4000,4000,2000)}
for sign in (1,-1):
 colour=view(house,{'wall':{'kind':'wall'}},sign)
 # The sun stands over the viewer's left shoulder, so the shadow falls to the far right.
 east=4000 if sign==1 else 0
 lit,front=colour(2000,2000,2000),colour(2000,0 if sign==1 else 4000,1000)
 assert lit==(217,200,158),lit
 assert colour(east+sign*300,2000,0)!=(255,255,255),sign
 assert max(colour(east+sign*300,2000,0))<240
 assert front<lit and front>colour(east,2000,1000),(front,colour(east,2000,1000))
colour=view({'b':box(4000,4000,2000)},{'b':json.loads(sys.argv[1])})
assert colour(4300,2000,0)==(255,255,255),colour(4300,2000,0)
bars={'b%d'%k:box(16,16,1000) for k in range(20)}
for k in range(20): bars['b%d'%k].Shape.translate(App.Vector(100*k,0,0))
colour=view(bars,{id:{**json.loads(sys.argv[1]),'display_color':'#a0a0a0'} for id in bars},unit=125)
assert colour(950+8,0,500)==(255,255,255),colour(950+8,0,500)
assert min(colour(900+8,0,500))>90,colour(900+8,0,500)
""",
        balcony.model_dump_json(),
    )


def test_triangles_are_drawn_like_their_boxes_were(settings):
    """draw_triangles walks each triangle's rows. The nearest triangle at each pixel is the
    one the box by box loop finds."""
    runtime_check(
        settings,
        """
from tetragon.freecad_native import bootstrap
bootstrap()
import numpy as np
from tetragon.presentation import draw_triangles,triangle_pixels
rng=np.random.default_rng(7)
points=rng.uniform((-20,-20,0),(140,110,50),(300,3,3))
points[:60,1:]=points[:60,:1]+rng.uniform(-3,3,(60,2,3))  # small ones
points[60:90,2]=points[60:90,1]+(0.4,90,3)  # slivers
points[90]=points[90,0]  # and one with no area
width,height=120,90
depth=np.full((height,width),-np.inf);owner=np.full((height,width),-1)
for index,triangle in enumerate(points):
 found=triangle_pixels(triangle,width,height)
 if found is None: continue
 region,weights,covered=found
 z=sum(w*c for w,c in zip(weights,triangle[:,2]))
 nearer=covered&(z>depth[region])
 depth[region][nearer]=z[nearer];owner[region][nearer]=index
got,who=draw_triangles(points,width,height,owners=True)
same=who==owner
assert same.mean()>0.999,same.mean()  # an edge through a pixel's very centre may go either way
assert np.allclose(got[same&(who>=0)],depth[same&(who>=0)],atol=1e-3)
assert np.array_equal(draw_triangles(points,width,height),got)
""",
    )


def test_slab_voids_and_render_mesh(settings, project_data):
    import json

    project_data["elements"].append(
        dict(
            kind="slab",
            id="floor",
            storey="ground",
            outline=[(0, 0), (6000, 0), (6000, 4000), (0, 4000)],
            thickness_mm=200,
            base_mm=-200,
            layers=[
                dict(material="Concrete", thickness_mm=170),
                dict(material="Finish", thickness_mm=30),
            ],
            openings=[[(1000, 1000), (2000, 1000), (2000, 3000), (1000, 3000)]],
        )
    )
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["mesh"])
    slab = next(e for e in result["elements"] if e["id"] == "floor")
    assert slab["volume_m3"] == pytest.approx(4.4)
    mesh = json.loads((Path(result["directory"]) / "render-mesh.json").read_text())
    assert mesh["units"] == "m" and mesh["project_revision"] == 0
    assert {m["element_id"] for m in mesh["meshes"]} == {"floor", "wall", "window"}
    assert any(m["role"] == "glass" for m in mesh["meshes"])
    # Independently integrate the exported triangle volume of the two cut layers.
    volume = 0
    for entry in mesh["meshes"]:
        if entry["element_id"] != "floor":
            continue
        vertices = entry["vertices"]
        for face in entry["triangles"]:
            a, b, c = [vertices[i] for i in face]
            volume += (
                a[0] * (b[1] * c[2] - b[2] * c[1])
                + a[1] * (b[2] * c[0] - b[0] * c[2])
                + a[2] * (b[0] * c[1] - b[1] * c[0])
            ) / 6
    assert abs(volume) == pytest.approx(4.4)


def test_registered_source_plan_survives_native_reopen(settings, project_data):
    import hashlib
    import json
    import struct
    import zlib

    def chunk(kind, data):
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">2I5B", 100, 100, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress((b"\0" + b"\xe0\xe0\xe0" * 100) * 100)) + chunk(
        b"IEND", b""
    )
    digest = hashlib.sha256(png).hexdigest()
    project_data["references"] = [
        dict(
            id="scan",
            name="Original plan",
            kind="plan",
            relative_path="references/source.png",
            sha256=digest,
            captured_at="2026-11-16",
            calibration=dict(start=[0, 0], end=[100, 0], distance_mm=6000, unit="pixel"),
        )
    ]
    project_data["drawings"] = [
        dict(
            id="plan",
            title="Registered source",
            kind="plan",
            axis="z",
            detail="architectural",
            position_mm=1200,
            source_overlay=dict(
                reference_id="scan",
                pixel_origin=[0, 100],
                crop_px=[0, 0, 100, 100],
                model_opacity=0.2,
            ),
        )
    ]
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    source = ws.project_dir(project.id) / "references/source.png"
    source.parent.mkdir()
    source.write_bytes(png)
    result = build(settings, ws, project, ["svg", "pdf"])
    root = ElementTree.parse(Path(result["directory"]) / "plan.svg").getroot()
    scan = root.find(".//{http://www.w3.org/2000/svg}image")
    assert float(scan.attrib["width"]) == 60 and float(scan.attrib["height"]) == 60
    assert scan.attrib["{http://www.w3.org/1999/xlink}href"].startswith("data:image/png;base64,")
    source.unlink()  # Native document carries its snapshot, no external paths needed.
    runtime_check(
        settings,
        """
import sys
from tetragon.freecad_native import bootstrap
App=bootstrap()
doc=App.openDocument(sys.argv[1]); view=doc.getObject('View_plan')
view.touch();doc.recompute()
assert 'Invalid' not in view.State and 'original-plan' in view.Symbol
App.closeDocument(doc.Name)
""",
        Path(result["directory"]) / "building.FCStd",
    )
    assert (
        json.loads((Path(result["directory"]) / "project.json").read_text())["references"][0][
            "sha256"
        ]
        == digest
    )


def test_facade_roof_slope_occludes_recessed_ceiling(settings):
    runtime_check(
        settings,
        """
from types import SimpleNamespace
from tetragon.freecad_native import bootstrap, roof_shape
App=bootstrap()
import Part
from PySide import QtGui,QtCore,QtSvg
from tetragon.presentation import coloured_faces
roof=roof_shape(dict(length_mm=6000,width_mm=4000,overhang_mm=300,pitch_deg=30,
 thickness_mm=150,roof_type='gable',origin=[0,0],eaves_mm=3000,rotation_deg=0),0)
objects={'roof':SimpleNamespace(Shape=roof),'ceiling':SimpleNamespace(
 Shape=Part.makeBox(6000,3800,100,App.Vector(0,100,2860)))}
style=dict(wall_color='#d9c89e',roof_color='#ba704d',joinery_color='#51473b',
 glass_color='#c6d3d1',surface_patterns=False)
paper=lambda p:(20+p[0]/10,500-p[2]/10)
path=lambda ps,close=False:'M '+' L '.join(f'{x},{y}' for x,y in ps)+(' Z' if close else '')
content=coloured_faces(objects,{'roof':{'kind':'roof'},'ceiling':{'kind':'slab'}},
 dict(kind='elevation',axis='y',direction=-1,presentation=style),paper,path)
svg=f'<svg xmlns="http://www.w3.org/2000/svg" width="700" height="520" viewBox="0 0 700 520">{content}</svg>'
app=QtGui.QApplication.instance() or QtGui.QApplication([])
image=QtGui.QImage(700,520,QtGui.QImage.Format_ARGB32);image.fill(QtGui.QColor('white'))
painter=QtGui.QPainter(image);QtSvg.QSvgRenderer(QtCore.QByteArray(svg.encode())).render(painter);painter.end()
x,y=paper((3000,0,2900));pixel=image.pixelColor(int(x),int(y))
assert (pixel.red(),pixel.green(),pixel.blue())==(186,112,77),(pixel.red(),pixel.green(),pixel.blue())
""",
    )


def test_facade_draws_round_balusters_seen_frontally_and_clear_glass_screens(settings):
    from tetragon.models import Balcony

    spec = Balcony(id="b", storey="ground", width_mm=3000, projection_mm=1300, handrail_width_mm=70)
    runtime_check(
        settings,
        """
import json,sys
from types import SimpleNamespace
from tetragon.freecad_native import bootstrap, balcony_shape
App=bootstrap()
import Part
from tetragon.presentation import coloured_faces
spec=json.loads(sys.argv[1])
style=dict(wall_color='#d9c89e',roof_color='#ba704d',joinery_color='#51473b',
 glass_color='#c6d3d1',surface_patterns=False,glazing_shading=True)
paper=lambda p:(20+p[0]/10,500-p[2]/10)
path=lambda ps,close=False:'M '+' L '.join(f'{x},{y}' for x,y in ps)+(' Z' if close else '')
shape=balcony_shape(spec,0)
rods=[s for s in shape.Solids if any(isinstance(f.Surface,Part.Cylinder) for f in s.Faces)]
front={f'r{i}' for i,r in enumerate(rods) if abs(r.BoundBox.Center.y-1280)<1}
sides={f'r{i}' for i,r in enumerate(rods) if min(abs(r.BoundBox.Center.x-20),abs(r.BoundBox.Center.x-2980))<1}
assert len(front)>=20 and len(sides)>=10
objects={f'r{i}':SimpleNamespace(Shape=r) for i,r in enumerate(rods)}
for axis,facing in (('y',front),('x',sides)):
    for direction in (1,-1):
        content=coloured_faces(objects,{id:dict(spec) for id in objects},
         dict(kind='elevation',axis=axis,direction=direction,presentation=style),paper,path)
        # Every round baluster on a run facing this view is drawn, from either side.
        drawn={id for id in objects if f'data-element="{id}"' in content}
        assert facing<=drawn,(axis,direction,len(facing-drawn))
screen=Part.makeBox(10,1300,1800)
content=coloured_faces({'s':SimpleNamespace(Shape=screen),'w':SimpleNamespace(Shape=screen.copy())},
 {'s':{'kind':'sweep','material':'Glass side screen'},'w':{'kind':'window','material':'Glass'}},
 dict(kind='elevation',axis='x',direction=1,presentation=style),paper,path)
screen_paths=[g for g in content.split('<g ')[1:] if 'data-element="s"' in g]
pane_paths=[g for g in content.split('<g ')[1:] if 'data-element="w"' in g]
assert screen_paths and all('fill-opacity=".35"' in g for g in screen_paths)
# Qt's PDF writer paints gradient fills opaque, so clear glass takes a flat tone.
assert not any('url(#glass-tone)' in g for g in screen_paths)
# Roof glazing keeps the glass tone seen from above, flat or in a steep (60.46°) mansard slope.
for pitch in (0,60.46):
    light=Part.makeBox(800,600,10)
    light.rotate(App.Vector(0,0,0),App.Vector(1,0,0),pitch)
    content=coloured_faces({'r':SimpleNamespace(Shape=light)},{'r':{'kind':'sweep','material':'Rooflight glass'}},
     dict(kind='plan',axis='z',direction=1,presentation=style),paper,path)
    assert 'url(#glass-tone)' in content and 'fill-opacity' not in content,pitch
assert pane_paths and not any('fill-opacity' in g for g in pane_paths)
""",
        spec.model_dump_json(),
    )


def test_downpipe_on_an_oblique_facade_stays_visible_but_not_over_a_balcony(settings):
    runtime_check(
        settings,
        """
from types import SimpleNamespace
import math
from tetragon.freecad_native import bootstrap, sweep_shape
App=bootstrap()
import Part
from PySide import QtGui,QtCore,QtSvg
from tetragon.presentation import coloured_faces
wall=Part.makeBox(6000,300,3000)
wall.rotate(App.Vector(0,0,0),App.Vector(0,0,1),15)
# The facade recedes to the right; the pipe stands 150 mm in front of it near the far end.
face_y=5000*0.267949
ring=[[45*math.cos(i*math.pi/9),45*math.sin(i*math.pi/9)] for i in range(18)]
pipe=sweep_shape({'path':[(5000,face_y-150,2700),(5000,face_y-150,200)],'profile':ring},0)
# A balcony slab well in front of the whole facade still covers the pipe's foot.
slab=Part.makeBox(400,100,800,App.Vector(4800,-600,0))
objects={'w':SimpleNamespace(Shape=wall),'p':SimpleNamespace(Shape=pipe),'s':SimpleNamespace(Shape=slab)}
specs={'w':{'kind':'wall','role':'exterior'},'p':{'kind':'gutter','material':'Zinc downpipe'},'s':{'kind':'slab'}}
style=dict(wall_color='#d9c89e',roof_color='#ba704d',joinery_color='#51473b',
 glass_color='#c6d3d1',surface_patterns=False)
paper=lambda p:(20+p[0]/10,500-p[2]/10)
path=lambda ps,close=False:'M '+' L '.join(f'{x},{y}' for x,y in ps)+(' Z' if close else '')
content=coloured_faces(objects,specs,dict(kind='elevation',axis='y',direction=-1,presentation=style),paper,path)
svg=f'<svg xmlns="http://www.w3.org/2000/svg" width="700" height="520" viewBox="0 0 700 520">{content}</svg>'
app=QtGui.QApplication.instance() or QtGui.QApplication([])
image=QtGui.QImage(700,520,QtGui.QImage.Format_ARGB32);image.fill(QtGui.QColor('white'))
painter=QtGui.QPainter(image);QtSvg.QSvgRenderer(QtCore.QByteArray(svg.encode())).render(painter);painter.end()
rgb=lambda x,y:(lambda c:(c.red(),c.green(),c.blue()))(image.pixelColor(int(x),int(y)))
wall_rgb=rgb(*paper((2500,0,1500)))
assert rgb(*paper((5000,0,1500)))!=wall_rgb, 'Downpipe hidden by the oblique facade behind it'
assert rgb(*paper((5000,0,400)))==rgb(*paper((4850,0,400))), 'Downpipe drawn over the slab in front of it'
""",
    )


def test_rainwater_downpipe_and_balcony_on_an_oblique_facade_stay_in_front_of_it(settings):
    from tetragon.models import Balcony

    # Wall face line: (t cos 15°, t sin 15°). The balcony hangs on it near the far end, facing out.
    t = 5200
    spec = Balcony(
        id="b",
        storey="g",
        width_mm=1500,
        projection_mm=1300,
        rotation_deg=195,
        origin=(t * 0.965926 + 1.3, t * 0.258819 - 4.8),
    )
    runtime_check(
        settings,
        """
import json,math,sys
from types import SimpleNamespace
from tetragon.freecad_native import bootstrap, balcony_shape, sweep_shape
App=bootstrap()
import Part
from PySide import QtGui,QtCore,QtSvg
from tetragon.presentation import coloured_faces
spec=json.loads(sys.argv[1])
wall=Part.makeBox(6000,300,3000,App.Vector(0,0,-1000))
wall.rotate(App.Vector(0,0,0),App.Vector(0,0,1),15)
ring=[[45*math.cos(i*math.pi/9),45*math.sin(i*math.pi/9)] for i in range(18)]
y=2500*0.267949
pipe=sweep_shape({'path':[(2500,y-150,1900),(2500,y-150,-900)],'profile':ring},0)
# A glass side screen at the balcony's outer end, ending short of the front as some built screens
# do: it stands in front of the side railing yet must not stop the balcony being drawn over the
# facade.
place=App.Placement(App.Vector(*spec['origin'],0),App.Rotation(App.Vector(0,0,1),195))
screen=Part.makeBox(10,1150,2100,App.Vector(1485,0,0));screen.Placement=place
objects={'w':SimpleNamespace(Shape=wall),'drain_g_0':SimpleNamespace(Shape=pipe),
 'b':SimpleNamespace(Shape=balcony_shape(spec,0)),'s':SimpleNamespace(Shape=screen)}
specs={'w':{'kind':'wall','role':'exterior'},'drain_g_0':{'kind':'sweep','material':'Zinc'},'b':spec,
 's':{'kind':'sweep','material':'Glass - side screen'}}
style=dict(wall_color='#d9c89e',roof_color='#ba704d',joinery_color='#51473b',
 glass_color='#c6d3d1',surface_patterns=False)
paper=lambda p:(20+p[0]/4,600-p[2]/4)
path=lambda ps,close=False:'M '+' L '.join(f'{x},{y}' for x,y in ps)+(' Z' if close else '')
content=coloured_faces(objects,specs,dict(kind='elevation',axis='y',direction=-1,presentation=style),paper,path)
svg=f'<svg xmlns="http://www.w3.org/2000/svg" width="1560" height="900" viewBox="0 0 1560 900">{content}</svg>'
app=QtGui.QApplication.instance() or QtGui.QApplication([])
image=QtGui.QImage(1560,900,QtGui.QImage.Format_ARGB32);image.fill(QtGui.QColor('white'))
painter=QtGui.QPainter(image);QtSvg.QSvgRenderer(QtCore.QByteArray(svg.encode())).render(painter);painter.end()
rgb=lambda x,y:(lambda c:(c.red(),c.green(),c.blue()))(image.pixelColor(int(x),int(y)))
wall_rgb=rgb(*paper((1000,0,1500)))
# The pipe and the balcony's front frame (mid-width, 80 mm under the deck) stay visible.
assert rgb(*paper((2500,0,500)))!=wall_rgb,'Rainwater downpipe hidden by the oblique facade'
a=math.radians(195)
front=(spec['origin'][0]+750*math.cos(a)-1300*math.sin(a),0,-80)
assert rgb(*paper(front))!=wall_rgb,'Balcony front hidden by the oblique facade'
# The mid post of the run along the wall end (local x 20, y 650) sorts behind the facade's near
# end; only the raise shows it, and the glass screen in front of the railing must not cap it.
post=(spec['origin'][0]+20*math.cos(a)-650*math.sin(a),0,500)
assert rgb(*paper(post))!=wall_rgb,'Balcony railing near the wall hidden by the oblique facade'
# Bands are seamless: no white hairlines across the open wall between the pipe and the balcony.
row=[rgb(x,paper((0,0,1500))[1]) for x in range(int(paper((3000,0,0))[0]),int(paper((4000,0,0))[0]))]
assert all(p!=(255,255,255) for p in row),'Seam between wall bands'
""",
        spec.model_dump_json(),
    )


def test_raised_balcony_stays_behind_the_concrete_bottom_in_front_of_it(settings):
    from tetragon.models import Balcony

    t = 5200
    spec = Balcony(
        id="b",
        storey="g",
        width_mm=1500,
        projection_mm=1300,
        rotation_deg=195,
        origin=(t * 0.965926 + 1.3, t * 0.258819 - 4.8),
    )
    runtime_check(
        settings,
        """
import json,math,sys
from types import SimpleNamespace
from tetragon.freecad_native import bootstrap, balcony_shape
App=bootstrap()
import Part
from PySide import QtGui,QtCore,QtSvg
from tetragon.presentation import coloured_faces
spec=json.loads(sys.argv[1])
# The oblique wall's near end lies behind the slab, so the slab paints over the wall.
wall=Part.makeBox(3000,300,3000,App.Vector(3000,0,-1000))
wall.rotate(App.Vector(0,0,0),App.Vector(0,0,1),15)
place=App.Placement(App.Vector(*spec['origin'],0),App.Rotation(App.Vector(0,0,1),195))
# A concrete bottom just in front of the balcony's front frame, wider than the balcony.
slab=Part.makeBox(2100,20,180,App.Vector(-300,1305,-170));slab.Placement=place
objects={'w':SimpleNamespace(Shape=wall),'b':SimpleNamespace(Shape=balcony_shape(spec,0)),'s':SimpleNamespace(Shape=slab)}
specs={'w':{'kind':'wall','role':'exterior'},'b':spec,'s':{'kind':'slab','material':'Concrete'}}
style=dict(wall_color='#d9c89e',roof_color='#ba704d',joinery_color='#51473b',
 glass_color='#c6d3d1',surface_patterns=False)
paper=lambda p:(20+p[0]/4,600-p[2]/4)
path=lambda ps,close=False:'M '+' L '.join(f'{x},{y}' for x,y in ps)+(' Z' if close else '')
content=coloured_faces(objects,specs,dict(kind='elevation',axis='y',direction=-1,presentation=style),paper,path)
svg=f'<svg xmlns="http://www.w3.org/2000/svg" width="1560" height="900" viewBox="0 0 1560 900">{content}</svg>'
app=QtGui.QApplication.instance() or QtGui.QApplication([])
image=QtGui.QImage(1560,900,QtGui.QImage.Format_ARGB32);image.fill(QtGui.QColor('white'))
painter=QtGui.QPainter(image);QtSvg.QSvgRenderer(QtCore.QByteArray(svg.encode())).render(painter);painter.end()
rgb=lambda x,y:(lambda c:(c.red(),c.green(),c.blue()))(image.pixelColor(int(x),int(y)))
world=lambda x,y,z:(lambda v:(v.x,v.y,v.z))(place.multVec(App.Vector(x,y,z)))
slab_rgb=rgb(*paper(world(-150,1315,-80)))
assert rgb(*paper(world(750,1315,-80)))==slab_rgb,'Raised balcony frame painted over its concrete bottom'
""",
        spec.model_dump_json(),
    )


def test_a_dimension_string_draws_a_segment_and_label_between_each_pair(settings, project_data):
    """Revit's continuous dimension on the sheet: three references in the street draw two
    segments, each with its witness lines, ticks and its own length."""
    string = {"id": "string", "kind": "dimension",
              "points": [[0, -1500, 0], [1234, -1500, 0], [4321, -1500, 0]]}  # fmt: skip
    project_data["drawings"] = [
        dict(id="plan", title="Plan", kind="plan", axis="z", position_mm=1200, scale=100,
             paper="A3", detail="architectural", annotations=[string])
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    directory = Path(build(settings, ws, project, ["svg"])["directory"])
    root = ElementTree.parse(directory / "plan.svg").getroot()
    ns = "{http://www.w3.org/2000/svg}"
    texts = [t.text for t in root.iter(ns + "text")]
    assert texts.count("1234") == 1 and texts.count("3087") == 1, texts
    # Each segment's line with its two witness lines, 12.34 and 30.87 mm long at 1:100.
    lines = []
    for node in root.iter(ns + "path"):
        subpaths = (
            re.findall(r"M[^M]*", node.get("d", "")) if node.get("class") == "dimension" else []
        )
        if len(subpaths) == 3:
            (x0, y0), (x1, y1) = [
                tuple(map(float, p)) for p in re.findall(r"([-\d.]+),([-\d.]+)", subpaths[2])
            ]
            lines.append(round(math.hypot(x1 - x0, y1 - y0), 2))
    assert 12.34 in lines and 30.87 in lines, lines


def test_a_labelled_dimension_prints_its_parameter_and_value(settings, project_data):
    """Revit's labelled dimension on the sheet: "width_mm = 4321"; an unlabelled one beside
    it prints its length alone."""
    project_data["drawings"] = [
        dict(id="plan", title="Plan", kind="plan", axis="z", position_mm=1200, scale=100,
             paper="A3", detail="architectural", annotations=[
                 {"id": "w", "kind": "dimension", "text": "width_mm",
                  "points": [[0, -1500, 0], [4321, -1500, 0]]},
                 {"id": "d", "kind": "dimension", "points": [[0, -3000, 0], [1234, -3000, 0]]}])
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    directory = Path(build(settings, ws, project, ["svg"])["directory"])
    root = ElementTree.parse(directory / "plan.svg").getroot()
    texts = [t.text for t in root.iter("{http://www.w3.org/2000/svg}text")]
    assert texts.count("width_mm = 4321") == 1 and texts.count("1234") == 1, texts


def test_a_color_scheme_fills_a_plans_rooms_under_its_walls_with_a_legend(settings, project_data):
    """Revit's Color Fill by department: two rooms of flat A share a colour, flat B's has
    another, filled under the cut walls; the legend lists each department and its area."""
    storey = project_data["storeys"][0]["id"]

    def room(id, name, x0, x1, department):
        return {"id": id, "name": name, "storey": storey, "department": department,
                "outline": [[x0, 200], [x1, 200], [x1, 2800], [x0, 2800]]}  # fmt: skip

    project_data["rooms"] = [room("a1", "Kitchen", 200, 1800, "Flat A"),
                             room("a2", "Living", 1800, 3000, "Flat A"),
                             room("b1", "Kitchen", 3000, 4800, "Flat B")]  # fmt: skip
    project_data["drawings"] = [
        dict(id="plan", title="Plan", kind="plan", axis="z", position_mm=1200, scale=50,
             paper="A3", detail="architectural", color_scheme="department")
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    directory = Path(build(settings, ws, project, ["svg", "pdf"])["directory"])
    svg = (directory / "plan.svg").read_text()
    root = ElementTree.fromstring(svg)
    ns = "{http://www.w3.org/2000/svg}"
    fills = [n.get("fill") for n in root.iter(ns + "path") if n.get("class") == "color-fill"]
    assert len(fills) == 3 and fills[0] == fills[1] != fills[2], fills
    # Under the walls: every fill comes before the plan's first cut.
    assert svg.index('class="color-fill"') < svg.index('class="cut"'), "fills under the walls"
    legend = next(g for g in root.iter(ns + "g") if g.get("class") == "color-fill-legend")
    assert [t.text for t in legend.iter(ns + "text")] == [
        "Department", "Flat A  7.3 m²", "Flat B  4.7 m²",
    ]  # fmt: skip


def test_an_area_plan_draws_its_levels_gross_area_on_its_sheet(settings, project_data):
    """Revit's Area Plan (Gross Building): a plan in the scheme draws its level's area
    boundary, violet, to the walls' outer faces, and a tag with the area the Area Schedule
    lists; the same plan without the scheme draws neither."""
    from tetragon.areas import BOUNDARY_COLOR, gross_areas

    walls = [((6000, 0), (6000, 3000)), ((6000, 3000), (0, 3000)), ((0, 3000), (0, 0))]
    project_data["elements"][0]["role"] = "exterior"
    project_data["elements"] += [
        {"kind": "wall", "id": f"wall_{i}", "storey": "ground", "start": list(a),
         "end": list(b), "height_mm": 3000, "thickness_mm": 300, "role": "exterior"}
        for i, (a, b) in enumerate(walls)
    ]  # fmt: skip
    plan = dict(id="plan", title="Plan", kind="plan", axis="z", position_mm=1200, scale=50,
                paper="A3", detail="architectural")  # fmt: skip
    project_data["drawings"] = [dict(plan, area_scheme="gross"), dict(plan, id="plain")]
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    directory = Path(build(settings, ws, project, ["svg", "pdf"])["directory"])
    ns = "{http://www.w3.org/2000/svg}"
    root = ElementTree.parse(directory / "plan.svg").getroot()
    (group,) = [g for g in root.iter(ns + "g") if g.get("class") == "area-plan"]
    (boundary,) = [p for p in group.iter(ns + "path") if p.get("class") == "area-boundary"]
    assert boundary.get("stroke") == BOUNDARY_COLOR and boundary.get("d").endswith(" Z")
    (level,) = gross_areas(project.model_dump(mode="json"))
    assert level["area_m2"] == pytest.approx(6.3 * 3.3)
    assert [t.text for t in group.iter(ns + "text")] == [
        "Gross Building Area", f"{level['area_m2']:.2f} m²"
    ]  # fmt: skip
    plain = ElementTree.parse(directory / "plain.svg").getroot()
    assert not [g for g in plain.iter(ns + "g") if g.get("class") == "area-plan"]
    assert (directory / "plan.pdf").read_bytes()[:4] == b"%PDF"


def test_a_cased_opening_cuts_its_wall_and_builds_its_frame_alone(settings, project_data):
    """Revit's cased opening: the 900 × 2100 hole goes through the 300 mm wall (its volume less
    by that much more than with the window alone), the opening is its frame (two jambs and a
    head, 60 × 100 mm), and the plan draws no swing for it."""
    from test_cased_openings import with_opening

    plain = Project.model_validate(project_data)
    opened = Project.model_validate(with_opening(project_data))
    ws = Workspace(settings.workspace)
    volumes = {}
    for name, project in (("plain", plain), ("opened", opened)):
        project = project.model_copy(update={"id": name})
        ws.save(project)
        project.drawings = []
        result = build(settings, ws, project, ["fcstd", "ifc"])
        assert result["valid"], result
        volumes[name] = {e["id"]: e["volume_m3"] for e in result["elements"]}
    hole = 0.9 * 2.1 * 0.3
    assert volumes["plain"]["wall"] - volumes["opened"]["wall"] == pytest.approx(hole, abs=1e-6)
    frame = 2 * 0.06 * 0.1 * 2.1 + (0.9 - 2 * 0.06) * 0.1 * 0.06
    assert volumes["opened"]["opening"] == pytest.approx(frame, abs=1e-6)
    drawing = dict(id="plan", title="Plan", kind="plan", axis="z", position_mm=1000,
                   detail="architectural")  # fmt: skip
    project = Project.model_validate(dict(with_opening(project_data), id="drawn",
                                          drawings=[drawing]))  # fmt: skip
    ws.save(project)
    directory = Path(build(settings, ws, project, ["svg"])["directory"])
    svg = (directory / "plan.svg").read_text()
    assert 'class="door-swing"' not in svg


def test_oblique_wall_opening_chain_sits_just_outside_its_own_face(settings, project_data):
    wall, window = project_data["elements"]
    wall.update(role="exterior", start=[0, 0], end=[20000, 0])
    # A 45° wing: the sheet's far corner lies 50 mm out along its normal at 1:100.
    project_data["elements"] = [
        wall,
        {**wall, "id": "wing", "start": [20000, 0], "end": [27071.07, 7071.07]},
        {**window, "id": "wing_window", "host": "wing", "offset_mm": 3000},
        {**wall, "id": "back", "start": [27071.07, 7071.07], "end": [0, 7071.07]},
        {**wall, "id": "end", "start": [0, 7071.07], "end": [0, 0]},
    ]
    project_data["drawings"] = [
        dict(
            id="plan",
            title="Plan",
            kind="plan",
            axis="z",
            position_mm=1200,
            scale=100,
            paper="A3",
            detail="architectural",
        )
    ]
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    directory = Path(build(settings, ws, project, ["svg"])["directory"])
    extensions = {"oblique": [], "cardinal": []}
    for node in ElementTree.parse(directory / "plan.svg").iter():
        subpaths = (
            re.findall(r"M[^M]*", node.get("d", "")) if node.get("class") == "dimension" else []
        )
        for sub in subpaths[:2] if len(subpaths) == 3 else []:
            (x0, y0), *_, (x1, y1) = [
                tuple(map(float, p)) for p in re.findall(r"([-\d.]+),([-\d.]+)", sub)
            ]
            kind = "oblique" if min(abs(x1 - x0), abs(y1 - y0)) > 1e-3 else "cardinal"
            extensions[kind].append(math.hypot(x1 - x0, y1 - y0))
    # The wing's chain: starts 1.5 mm off its outer face and runs 2 mm past the 10 mm line (10.5 mm).
    assert extensions["oblique"] and max(extensions["oblique"]) < 10 - 1.5 + 2 + 0.05, extensions
    assert min(extensions["oblique"]) > 10
    # Cardinal walls follow the same rule (10.5 mm); the overall dimension sits 22 mm off the
    # face with the same 1.5 mm gap and 2 mm overrun (22.5 mm).
    assert extensions["cardinal"]
    assert {round(e, 3) for e in extensions["cardinal"]} <= {10 - 1.5 + 2, 22 - 1.5 + 2}, extensions


def test_head_arch_builds_a_stik_band_in_a_wall_pocket_and_refuses_clashes(settings, project_data):
    import copy
    import json

    window = project_data["elements"][1]
    window.update(external_sill={}, display_color="#f3f1ea")
    plain = copy.deepcopy(project_data)
    window["head_arch"] = dict(
        rise_mm=150, height_mm=228, extension_mm=60, proud_mm=20, display_color="#8a3b2a"
    )
    common = dict(scale=50, paper="A4", detail="architectural", presentation={})
    project_data["drawings"] = [
        dict(id="facade", title="Facade", kind="elevation", axis="y", direction=-1, **common),
        dict(id="plan", title="Plan", kind="plan", axis="z", position_mm=1200, **common),
    ]
    clash = copy.deepcopy(project_data)
    # A balcony frame on the wall face, across the arch's proud face.
    clash["elements"].append(
        dict(
            kind="balcony",
            id="balcony",
            storey="ground",
            origin=[2300, -150],
            rotation_deg=180,
            width_mm=1500,
            projection_mm=1200,
            base_mm=2700,
        )
    )
    dumps = [
        json.dumps(Project.model_validate(data).model_dump(mode="json"))
        for data in (project_data, plain, clash)
    ]
    runtime_check(
        settings,
        """
import json,math,sys
from tetragon.freecad_native import bootstrap,build_document
App=bootstrap()
from tetragon.drawings import drawing_svg
project,plain,clash=(json.loads(a) for a in sys.argv[1:4])
doc,objects,report=build_document(project)
pdoc,pobjects,_=build_document(plain)
w,pw=objects['window'].Shape,pobjects['window'].Shape
assert len(w.Solids)==len(pw.Solids)+1,'One arch solid, before the sill'
arch,sill=w.Solids[-2],w.Solids[-1]
assert arch.isValid() and sill.BoundBox.YMin<-200
# Head 900 + 1500 = 2400, 1200 wide: intrados radius and centre for a 150 mm rise.
R=1200**2/(8*150)+75;cz=2400+150-R;half=600+60
start=math.atan2(math.sqrt(R*R-half*half),-half)
bb=arch.BoundBox
assert abs(bb.YMin+170)<1e-6 and abs(bb.YMax+42)<1e-6,('20 mm proud, 108 mm into the wall',bb)
assert abs(bb.ZMax-(2400+150+228))<1e-3 and abs(bb.ZMin-(cz+R*math.sin(start)))<1e-3,bb
assert abs(bb.XMin-(1600+(R+228)*math.cos(start)))<1e-3 and abs(bb.XMax-(1600-(R+228)*math.cos(start)))<1e-3,bb
area=0.5*((R+228)**2-R**2)*(2*start-math.pi)
assert abs(arch.Volume-area*128)<1e-6*area*128,(arch.Volume,area*128)
# The wall gives up exactly the arch's pocket, and nothing overlaps.
lost=pobjects['wall'].Shape.Volume-objects['wall'].Shape.Volume
assert abs(lost-area*108)<1e-6*area*108,(lost,area*108)
assert objects['wall'].Shape.common(w).Volume<1
drawings={d['id']:d for d in project['drawings']}
facade=drawing_svg(objects,drawings['facade'],project['name'],project)
groups=[g for g in facade.split('<g ')[1:] if 'data-element="window"' in g and 'fill="#8a3b2a"' in g]
assert groups and any('class="surface-pattern"' in g for g in groups),'Arch colour and brick courses'
# Its bricks stand on end: one joint line per joint, on its front face only and with no
# courses there, each on a radius of the arch from the intrados to the extrados (at 1:50),
# and as many left of the crown as right of it, so a key brick sits at the crown.
import re
from tetragon.opening_layout import head_arch_bricks
spec=next(e for e in project['elements'] if e['id']=='window')
count=head_arch_bricks(spec)['count']
stik=[g for g in groups if 'data-pattern="stik"' in g]
assert len(stik)==1 and stik[0].count('class="surface-pattern"')==1,'Joints, not courses, on the face'
d=re.search(r'data-pattern="stik" d="([^"]*)"',stik[0]).group(1)
lines=[tuple(map(float,m)) for m in re.findall(r'M ([-\\d.]+),([-\\d.]+) L ([-\\d.]+),([-\\d.]+)',d)]
assert count%2==1 and len(lines)==count-1,(count,len(lines))
def meet(p,q):
    (x0,y0,x1,y1),(x2,y2,x3,y3)=p,q;ux,uy,vx,vy=x1-x0,y1-y0,x3-x2,y3-y2
    t=((x2-x0)*vy-(y2-y0)*vx)/(ux*vy-uy*vx);return x0+ux*t,y0+uy*t
cx,cy=meet(lines[0],lines[-1])
for x0,y0,x1,y1 in lines:
    near,far=sorted((math.hypot(x0-cx,y0-cy),math.hypot(x1-cx,y1-cy)))
    assert abs(near-R/50)<0.06 and abs(far-(R+228)/50)<0.06,(near,far)
    assert abs((x1-x0)*(cy-y0)-(y1-y0)*(cx-x0))/math.hypot(x1-x0,y1-y0)<5e-3,'Not on a radius'
assert sum(x0<cx and x1<cx for x0,_,x1,_ in lines)==sum(x0>cx and x1>cx for x0,_,x1,_ in lines)==count//2
assert '#8a3b2a' not in drawing_svg(objects,drawings['plan'],project['name'],project)
# Renders: the arch is a brick mesh in its own colour; the sill stays stone, the frame joinery.
import tempfile
from pathlib import Path
from tetragon.render_mesh import export_mesh
mesh=Path(tempfile.mkdtemp())/'mesh.json'
export_mesh(objects,{**project,'revision':1},mesh)
roles={(m['role'],m.get('display_color')) for m in json.loads(mesh.read_text())['meshes'] if m['element_id']=='window'}
assert roles=={('joinery','#f3f1ea'),('glass',None),('brick','#8a3b2a'),('stone',None)},roles
# The arch mesh alone has UVs along its bricks: u counts bricks from the left end cut, so its
# joints lie at whole multiples of the pitch; v runs radially on the face, into the wall on
# the soffit and extrados, so the joints run across those too.
entries=[m for m in json.loads(mesh.read_text())['meshes'] if m['element_id']=='window']
stik=next(m for m in entries if m['role']=='brick')
assert all('uv' not in m and 'joint_pitch_m' not in m for m in entries if m is not stik)
pitch,along=stik['joint_pitch_m'],head_arch_bricks(spec)['along']
assert pitch==0.066 and len(stik['uv'])==len(stik['vertices'])
seen=set()
for tri in stik['triangles']:
    a,b,c=(App.Vector(*stik['vertices'][i]) for i in tri)
    n=(b-a).cross(c-a)
    if n.Length<1e-12: continue
    n.normalize()
    for i in tri:
        (x,y,z),(u,v)=(k*1000 for k in stik['vertices'][i]),stik['uv'][i]
        if abs(n.y)>0.999:
            kind='face';assert abs(v*1000-(math.hypot(x-1600,z-cz)-R))<1e-6,(x,z,v)
        elif abs(n.x*(x-1600)+n.z*(z-cz))>0.999*math.hypot(x-1600,z-cz):
            kind='soffit';assert abs(v-y/1000)<1e-9,(y,v)
        else:
            continue
        assert abs(u/pitch-along(x,z))<1e-6,(kind,u,x,z);seen.add(kind)
assert seen=={'face','soffit'},seen
App.closeDocument(doc.Name);App.closeDocument(pdoc.Name)
try:
    build_document(clash)
except ValueError as error:
    assert 'window' in str(error) and 'head arch' in str(error) and 'balcony' in str(error),error
else:
    raise AssertionError('A head arch through a balcony frame was accepted')
""",
        *dumps,
    )


def test_stik_joints_follow_an_oblique_raised_wall_and_a_flat_stik_stands_upright(
    settings, project_data
):
    import json

    project_data["storeys"][0]["elevation_mm"] = 2800
    wall, window = project_data["elements"]
    wall.update(start=[500, 200], end=[5500, 3200], base_mm=200)
    window["head_arch"] = dict(extension_mm=110)
    segmental = {**window, "id": "segmental", "offset_mm": 3200, "head_arch": dict(rise_mm=150)}
    project_data["elements"].append(segmental)
    common = dict(scale=50, paper="A3", detail="architectural", presentation={})
    project_data["drawings"] = [
        dict(id="facade", title="Facade", kind="elevation", axis="y", direction=-1, **common),
        dict(id="axon", title="Axon", kind="axonometric", axis="z", **common),
    ]
    project = Project.model_validate(project_data).model_dump(mode="json")
    runtime_check(
        settings,
        """
import json,math,re,sys,tempfile
from pathlib import Path
from tetragon.freecad_native import bootstrap,build_document
App=bootstrap()
import Part
from tetragon.drawings import drawing_svg
from tetragon.opening_layout import head_arch_bricks,head_arch_geometry
from tetragon.presentation import raster_model,stik_joints
from tetragon.render_mesh import export_mesh
project=json.loads(sys.argv[1])
doc,objects,report=build_document(project)
specs={e['id']:e for e in project['elements']}
ux,uy=5000/math.hypot(5000,3000),3000/math.hypot(5000,3000)
def local(p):
    return (p[0]-500)*ux+(p[1]-200)*uy,p[2]-3000
for id in ('window','segmental'):
    # Of the arch band's faces only the front one has joints, and the wall's frame and base
    # (storey 2800 + wall base 200) are found from it; each joint lies on that face.
    found=[]
    for f in objects[id].Shape.Solids[-1].Faces:
        u0,u1,v0,v1=f.ParameterRange
        n=f.normalAt((u0+u1)/2,(v0+v1)/2)
        frame=stik_joints(specs[id],specs['wall'],[p for w in f.Wires for p in w.discretize(Deflection=2)],n)
        if frame:
            found.append((f,n,frame))
    assert len(found)==1,(id,len(found))
    face,n,(origin,axis,joints)=found[0]
    assert max(abs(a-b) for a,b in zip(origin,(500,200,3000)))<1e-6,origin
    origin,axis=App.Vector(*origin),App.Vector(*axis)
    plane=n*(face.Vertexes[0].Point-origin).dot(n)
    for (x0,z0),(x1,z1) in joints:
        for t in (0,0.5,1):
            p=origin+plane+axis*(x0+(x1-x0)*t)+App.Vector(0,0,z0+(z1-z0)*t)
            assert face.distToShape(Part.Vertex(p))[0]<1e-6,(id,t)
facade=drawing_svg(objects,next(d for d in project['drawings'] if d['id']=='facade'),project['name'],project)
def joint_lines(id):
    group=next(g for g in facade.split('<g ')[1:] if 'data-element="'+id+'"' in g and 'data-pattern="stik"' in g)
    d=re.search(r'data-pattern="stik" d="([^"]*)"',group).group(1)
    return [tuple(map(float,m)) for m in re.findall(r'M ([-\\d.]+),([-\\d.]+) L ([-\\d.]+),([-\\d.]+)',d)]
# A flat stik is a soldier course: upright joints, evenly spaced along the oblique wall.
lines,bricks=joint_lines('window'),head_arch_bricks(specs['window'])
x0,x1,z0,z1=head_arch_geometry(specs['window'])['bounds']
assert len(lines)==bricks['count']-1 and bricks['count']%2==1
assert all(abs(a-c)<1e-3 and abs(abs(b-d)-(z1-z0)/50)<0.05 for a,b,c,d in lines),lines
xs=sorted(a for a,_,_,_ in lines)
steps=[q-p for p,q in zip(xs,xs[1:])]
assert max(abs(s-(x1-x0)/bricks['count']*ux/50) for s in steps)<1e-3,steps
# A segmental stik's joints, seen obliquely, still meet in one point: the arch centre.
lines=joint_lines('segmental')
def meet(p,q):
    (x0,y0,x1,y1),(x2,y2,x3,y3)=p,q;ux,uy,vx,vy=x1-x0,y1-y0,x3-x2,y3-y2
    t=((x2-x0)*vy-(y2-y0)*vx)/(ux*vy-uy*vx);return x0+ux*t,y0+uy*t
cx,cy=meet(lines[0],lines[-1])
assert len(lines)==head_arch_bricks(specs['segmental'])['count']-1
assert all(abs((c-a)*(cy-b)-(d-b)*(cx-a))/math.hypot(c-a,d-b)<5e-3 for a,b,c,d in lines)
# The axonometric raster draws them too: patterns change the arch's pixels.
axon={**next(d for d in project['drawings'] if d['id']=='axon')}
arch={'segmental':objects['segmental']}
plain=dict(axon,presentation={**axon['presentation'],'surface_patterns':False})
def paper(p):
    return (p[0]+p[1])/math.sqrt(2)/50,(p[0]-p[1]-2*p[2])/math.sqrt(6)/50
assert raster_model(arch,specs,axon,paper)!=raster_model(arch,specs,plain,paper)
assert 'model-render' in drawing_svg(objects,axon,project['name'],project)
# Render UVs use the same frame: on the front face u counts bricks and v runs radially.
mesh=Path(tempfile.mkdtemp())/'mesh.json'
export_mesh(objects,{**project,'revision':1},mesh)
for id in ('window','segmental'):
    entry=next(m for m in json.loads(mesh.read_text())['meshes'] if m['element_id']==id and 'uv' in m)
    along,shape=head_arch_bricks(specs[id])['along'],head_arch_geometry(specs[id])
    checked=0
    for tri in entry['triangles']:
        a,b,c=(App.Vector(*entry['vertices'][i]) for i in tri)
        normal=(b-a).cross(c-a)
        if normal.Length<1e-12 or abs(normal.normalize().dot(App.Vector(uy,-ux,0)))<0.999:
            continue
        for i in tri:
            x,z=local([k*1000 for k in entry['vertices'][i]]);u,v=entry['uv'][i]
            across=z-shape['bounds'][2] if shape['centre'] is None else math.dist((x,z),shape['centre'])-shape['radii'][0]
            assert abs(u/entry['joint_pitch_m']-along(x,z))<1e-6 and abs(v*1000-across)<1e-6,(id,x,z,u,v)
            checked+=1
    assert checked,id
""",
        json.dumps(project),
    )


def stair_tower(project_data, head_arch):
    """A stair tower in plan, with a stik window.

    A 45° wall runs from the street facade to the tower's side, meeting each at a re-entrant
    135° corner, where the mitre shortens its exterior face. Its kitchen window stands 222 mm
    from each end.
    """
    wall, window = project_data["elements"]
    wall.update(role="exterior", thickness_mm=480)
    corners = [[0, 0], [3400, 0], [4365, -965], [4365, -2700]]
    walls = [
        {**wall, "id": id, "start": a, "end": b}
        for id, a, b in zip(("facade", "diagonal", "tower"), corners, corners[1:], strict=False)
    ]
    window.update(
        host="diagonal", offset_mm=222.358, width_mm=920, height_mm=1550, head_arch=head_arch
    )
    project_data["elements"] = [*walls, window]
    return project_data


def test_head_arch_dies_into_joined_corners_and_still_refuses_other_clashes(
    settings, project_data, tmp_path
):
    import copy
    import json

    project_data = stair_tower(project_data, dict(rise_mm=120, extension_mm=60, proud_mm=20))
    plain = copy.deepcopy(project_data)
    plain["elements"][-1]["head_arch"] = None
    # The facade stopping 10 mm short of the corner is not joined there, so it trims nothing.
    loose = copy.deepcopy(project_data)
    loose["elements"][0]["end"] = [3390, 0]
    # A flat stik 50 mm from the corner: the facade's mitre reaches in over the opening.
    tight = copy.deepcopy(project_data)
    tight["elements"][-1].update(offset_mm=50, head_arch=dict(extension_mm=0))
    # A balcony frame across the stik's proud face, on the 45° wall.
    balcony = copy.deepcopy(project_data)
    s, right = math.sqrt(0.5), 222.358 + 460 + 400  # the balcony's rear right corner
    balcony["elements"].append(
        dict(
            kind="balcony",
            id="balcony",
            storey="ground",
            origin=[3400 + (right - 240) * s, -(right + 240) * s],
            rotation_deg=135,
            width_mm=800,
            projection_mm=1200,
            base_mm=2700,
        )
    )
    dumps = [
        json.dumps(Project.model_validate(data).model_dump(mode="json"))
        for data in (project_data, plain, loose, tight, balcony)
    ]
    runtime_check(
        settings,
        """
import json,sys
from pathlib import Path
from tetragon.freecad_native import bootstrap,build_document,head_arch_shape,wall_transform
App=bootstrap()
import Part
project,plain,loose,tight,balcony=(json.loads(a) for a in sys.argv[1:6])
doc,objects,report=build_document(project)
pdoc,pobjects,_=build_document(plain)
spec,host=(next(e for e in project['elements'] if e['id']==id) for id in ('window','diagonal'))
whole=head_arch_shape(spec,host,0)
span=Part.makeBox(920,2000,1000,App.Vector(222.358,-1000,2400))
span.Placement=wall_transform(host,0)
def corners(objects):
    arch=objects['window'].Shape.Solids[-1]
    assert arch.isValid() and arch.Volume<whole.Volume-1e5,'The stik was not trimmed'
    # It dies into both corners: no overlap with either neighbour, and no gap before it.
    for id in ('facade','tower'):
        wall=objects[id].Shape
        assert arch.common(wall).Volume<1 and arch.distToShape(wall)[0]<1e-6,id
    # Over the opening, between its jambs, it is whole; its host gives up just its pocket.
    assert abs(arch.common(span).Volume-whole.common(span).Volume)<1e-6*whole.Volume
    assert objects['diagonal'].Shape.common(arch).Volume<1
    return arch
arch=corners(objects)
assert report['wall_joins']['valid'],report['wall_joins']
lost=pobjects['diagonal'].Shape.Volume-objects['diagonal'].Shape.Volume
assert abs(lost-arch.common(pobjects['diagonal'].Shape).Volume)<1,lost
App.closeDocument(pdoc.Name)
# A neighbour's edit reaches the stik: a thicker facade moves the corner's mitre along it.
objects['facade'].Thickness=600;doc.recompute()
assert corners(objects).Volume<arch.Volume-1e5
# The trim is saved with the document and recomputes the same after a reload.
path=str(Path(sys.argv[6])/'corner.FCStd');volume=objects['window'].Shape.Volume
doc.saveAs(path);App.closeDocument(doc.Name);doc=App.openDocument(path)
objects={o.TetragonId:o for o in doc.Objects if hasattr(o,'TetragonId')}
for o in objects.values():
    o.touch()
doc.recompute()
assert corners(objects).Volume<arch.Volume-1e5 and abs(objects['window'].Shape.Volume-volume)<1e-3
# Documents saved before corner trimming have no HostNeighbours: they keep the whole stik,
# in the opening and in its host's pocket.
objects['window'].removeProperty('HostNeighbours')
objects['window'].touch();objects['diagonal'].touch();doc.recompute()
old=objects['window'].Shape.Solids[-1]
assert abs(old.Volume-whole.Volume)<1e-6*whole.Volume,(old.Volume,whole.Volume)
assert objects['diagonal'].Shape.common(old).Volume<1
App.closeDocument(doc.Name)
# A wall that is not joined at the corner, a cut over the opening and a balcony stay refused.
for data,message in (
    (loose,'window: head arch collides with facade'),
    (tight,'window: head arch collides with facade over the opening'),
    (balcony,'window: head arch collides with balcony'),
):
    try:
        build_document(data)
    except ValueError as error:
        assert str(error)==message,error
    else:
        raise AssertionError('Accepted: '+message)
""",
        *dumps,
        tmp_path,
    )


def test_head_arch_past_a_joined_wall_end_is_trimmed_there_or_refused(settings, project_data):
    import copy
    import json

    outside = copy.deepcopy(project_data)
    # Kitchen windows under the dk-two-fag-stik family's stik: a 120 mm rise run 110 mm
    # past each jamb puts the skewbacks past both of the 45° wall's ends, into the corner walls.
    tower = stair_tower(project_data, dict(rise_mm=120, extension_mm=110))
    # A plain L's outside corner: a flat stik 400 mm past its jamb would end 300 mm past the
    # wall's end, 150 mm out beyond the corner, where no wall carries it.
    wall, window = outside["elements"]
    wall.update(role="exterior", end=[2000, 0])
    window.update(offset_mm=700, head_arch=dict(extension_mm=400))
    outside["elements"].insert(1, {**wall, "id": "corner", "start": [2000, 0], "end": [2000, 3000]})
    dumps = [
        json.dumps(Project.model_validate(data).model_dump(mode="json"))
        for data in (tower, outside)
    ]
    runtime_check(
        settings,
        """
import json,sys
from tetragon.freecad_native import bootstrap,build_document,head_arch_shape
App=bootstrap()
tower,outside=(json.loads(a) for a in sys.argv[1:3])
doc,objects,report=build_document(tower)
spec,host=(next(e for e in tower['elements'] if e['id']==id) for id in ('window','diagonal'))
arch=objects['window'].Shape.Solids[-1]
assert arch.isValid() and arch.Volume<head_arch_shape(spec,host,0).Volume-1e5
for id in ('facade','tower'):
    wall=objects[id].Shape
    assert arch.common(wall).Volume<1 and arch.distToShape(wall)[0]<1e-6,id
assert objects['diagonal'].Shape.common(arch).Volume<1 and report['wall_joins']['valid']
App.closeDocument(doc.Name)
try:
    build_document(outside)
except ValueError as error:
    assert str(error)=='window: head arch runs past the end of wall',error
else:
    raise AssertionError('A stik standing out past an outside corner was accepted')
""",
        *dumps,
    )


def test_court_wall_chain_sits_at_its_face_and_facade_segments_stay_aligned(settings, project_data):
    wall, window = project_data["elements"]
    wall["role"] = "exterior"
    corners = [[0, 0], [10000, 0], [20000, 0], [20000, 15000], [14000, 15000], [14000, 5000]]
    corners += [[0, 5000]]
    # An L plan: the court wall at x 14000 faces 14 m of open court to the plan's west edge.
    walls = [
        {**wall, "id": f"w{i}", "start": a, "end": b}
        for i, (a, b) in enumerate(zip(corners, corners[1:] + corners[:1], strict=True))
    ]
    project_data["elements"] = walls + [
        {**window, "id": "court_window", "host": "w4", "offset_mm": 4000},
        {**window, "id": "street_window", "host": "w1", "offset_mm": 4000},
        # A balcony in front of the first street segment only.
        dict(
            kind="balcony",
            id="balcony",
            storey="ground",
            origin=[4000, -150],
            rotation_deg=180,
            width_mm=3000,
            projection_mm=1500,
        ),
    ]
    project_data["drawings"] = [
        dict(
            id="plan",
            title="Plan",
            kind="plan",
            axis="z",
            position_mm=1200,
            scale=100,
            paper="A2",
            detail="architectural",
        )
    ]
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    directory = Path(build(settings, ws, project, ["svg"])["directory"])
    west, south = [], []
    for node in ElementTree.parse(directory / "plan.svg").iter():
        subpaths = (
            re.findall(r"M[^M]*", node.get("d", "")) if node.get("class") == "dimension" else []
        )
        for sub in subpaths[:2] if len(subpaths) == 3 else []:
            (x0, y0), *_, (x1, y1) = [
                tuple(map(float, p)) for p in re.findall(r"([-\d.]+),([-\d.]+)", sub)
            ]
            if abs(y1 - y0) < 1e-6 and x1 < x0:
                west.append((x0, x0 - x1))
            elif abs(x1 - x0) < 1e-6 and y1 > y0:
                south.append((y0, y1 - y0))
    court = [length for x0, length in west if x0 == max(x for x, _ in west)]
    # Chains and the overall dimension both start 1.5 mm off the street wall's outer face.
    south = [length for y0, length in south if y0 == min(y for y, _ in south)]
    # The court wall's chain: starts 1.5 mm off its outer face to 10 mm + 2 mm overrun (10.5 mm);
    # it used to run 140 mm across the court to the plan's west edge.
    assert court and max(court) < 10 - 1.5 + 2 + 0.05, court
    # Both street segments share the balcony-clearing chain (1505 mm past outer face + 10 mm
    # clearance - 1.5 mm gap + 2 mm overrun = 25.55 mm); the overall sits 12 mm further out.
    south_chains = [length for length in south if length < 30]
    assert south_chains and all(
        abs(length - (10 + 15.05 - 1.5 + 2)) < 0.05 for length in south_chains
    ), south
    assert any(abs(length - (22 + 15.05 - 1.5 + 2)) < 0.05 for length in south), south


def test_facade_gable_in_front_of_a_slope_paints_over_it_despite_the_slopes_eave(settings):
    runtime_check(
        settings,
        """
import math
from types import SimpleNamespace
from tetragon.freecad_native import bootstrap
App=bootstrap()
import Part
from PySide import QtGui,QtCore,QtSvg
from tetragon.presentation import coloured_faces
# A corner gable: a slope whose eave overhang stands 400 mm proud of a gable's face, then
# rises behind it. Sorted by its nearest point (the eave), the slope painted over the gable.
rise=math.degrees(math.atan2(3000,3400))
roof=Part.makeBox(6000,math.hypot(3400,3000),150)
roof.rotate(App.Vector(0,0,0),App.Vector(1,0,0),rise)
roof.translate(App.Vector(0,-400,3000))
gable=Part.makeBox(2000,300,3000,App.Vector(2000,0,3000))
objects={'roof':SimpleNamespace(Shape=roof),'gable':SimpleNamespace(Shape=gable)}
specs={'roof':{'kind':'roof'},'gable':{'kind':'wall','role':'exterior','material':'Rendered gable'}}
style=dict(wall_color='#d9c89e',roof_color='#ba704d',joinery_color='#51473b',
 glass_color='#c6d3d1',surface_patterns=False)
paper=lambda p:(20+p[0]/10,700-p[2]/10)
path=lambda ps,close=False:'M '+' L '.join(f'{x},{y}' for x,y in ps)+(' Z' if close else '')
content=coloured_faces(objects,specs,dict(kind='elevation',axis='y',direction=-1,presentation=style),paper,path)
svg=f'<svg xmlns="http://www.w3.org/2000/svg" width="700" height="720" viewBox="0 0 700 720">{content}</svg>'
app=QtGui.QApplication.instance() or QtGui.QApplication([])
image=QtGui.QImage(700,720,QtGui.QImage.Format_ARGB32);image.fill(QtGui.QColor('white'))
painter=QtGui.QPainter(image);QtSvg.QSvgRenderer(QtCore.QByteArray(svg.encode())).render(painter);painter.end()
rgb=lambda x,z:(lambda c:(c.red(),c.green(),c.blue()))(image.pixelColor(*map(int,paper((x,0,z)))))
assert rgb(1000,5000)==(186,112,77),'Slope beside the gable must be drawn'
# Above z 3353 the gable's face is in front of the slope.
for z in (3800,4500,5500):
    assert rgb(3000,z)==(217,200,158),('Slope painted over the gable in front of it',z,rgb(3000,z))
""",
    )


def test_facade_splits_crossing_faces_so_each_is_in_front_on_its_own_side(settings):
    runtime_check(
        settings,
        """
import math,re
from types import SimpleNamespace
from tetragon.freecad_native import bootstrap
App=bootstrap()
import Part
from PySide import QtGui,QtCore,QtSvg
from tetragon.presentation import coloured_faces
app=QtGui.QApplication.instance() or QtGui.QApplication([])
paper=lambda p:(20+p[0]/10,700-p[2]/10)
path=lambda ps,close=False:'M '+' L '.join(f'{x},{y}' for x,y in ps)+(' Z' if close else '')
def draw(shapes,specs,patterns=False):
    style=dict(wall_color='#d9c89e',roof_color='#ba704d',joinery_color='#51473b',
     glass_color='#c6d3d1',surface_patterns=patterns)
    return coloured_faces({id:SimpleNamespace(Shape=s) for id,s in shapes.items()},specs,
     dict(kind='elevation',axis='y',direction=-1,presentation=style),paper,path)
def raster(content):
    svg=f'<svg xmlns="http://www.w3.org/2000/svg" width="700" height="720" viewBox="0 0 700 720">{content}</svg>'
    image=QtGui.QImage(700,720,QtGui.QImage.Format_ARGB32);image.fill(QtGui.QColor('white'))
    painter=QtGui.QPainter(image);QtSvg.QSvgRenderer(QtCore.QByteArray(svg.encode())).render(painter);painter.end()
    return lambda x,z:(lambda c:(c.red(),c.green(),c.blue()))(image.pixelColor(*map(int,paper((x,0,z)))))
def stroked(content):
    # Paper segments drawn in an outline colour; fill-coloured strokes and patterns are not edges.
    result=[]
    for tag in re.findall(r'<path [^>]*>',content):
        fill,stroke=re.search(r' fill="([^"]*)"',tag)[1],re.search(r' stroke="([^"]*)"',tag)[1]
        if stroke in ('none',fill) or 'surface-pattern' in tag:
            continue
        for sub in re.findall(r'M[^MZ]*Z?',re.search(r' d="([^"]*)"',tag)[1]):
            pts=[tuple(map(float,p.split(','))) for p in re.findall(r'[-\\d.e]+,[-\\d.e]+',sub)]
            result.extend(zip(pts,pts[1:]+pts[:1] if sub.rstrip().endswith('Z') else pts[1:]))
    return result
def courses(content,id):
    # An element's pattern as merged spans per paper line: courses are level, joints plumb.
    lines={}
    for group in content.split('<g ')[1:]:
        if f'data-element="{id}"' in group:
            for d in re.findall(r'class="surface-pattern" d="([^"]*)"',group):
                for seg in re.findall(r'M ([-\\d.e]+),([-\\d.e]+) L ([-\\d.e]+),([-\\d.e]+)',d):
                    x0,y0,x1,y1=map(float,seg)
                    level=abs(y1-y0)<1e-6
                    key=('-',round(y0,4)) if level else ('|',round(x0,4))
                    lines.setdefault(key,[]).append(tuple(sorted((x0,x1) if level else (y0,y1))))
    merged={}
    for key,spans in lines.items():
        out=[]
        for s,e in sorted(spans):
            if out and s<=out[-1][1]+1e-6:
                out[-1]=(out[-1][0],max(out[-1][1],e))
            else:
                out.append((s,e))
        merged[key]=[(round(s,4),round(e,4)) for s,e in out]
    return merged
# The corner gable (the test above): the slope's top face crosses the gable's face (y 0) at
# z 3553, in front of it below and behind it above. Painted whole, the gable covered the strip.
rise=math.degrees(math.atan2(3000,3400))
roof=Part.makeBox(6000,math.hypot(3400,3000),150)
roof.rotate(App.Vector(0,0,0),App.Vector(1,0,0),rise)
roof.translate(App.Vector(0,-400,3000))
gable=Part.makeBox(2000,300,3000,App.Vector(2000,0,3000))
specs={'roof':{'kind':'roof'},'gable':{'kind':'wall','role':'exterior','material':'Rendered gable'}}
content=draw({'roof':roof,'gable':gable},specs)
rgb=raster(content)
assert rgb(3000,3300)==(186,112,77),('Gable painted over the slope in front of it',rgb(3000,3300))
for z in (3800,4500,5500):
    assert rgb(3000,z)==(217,200,158),('Slope painted over the gable in front of it',z,rgb(3000,z))
crossing=700-355.3
assert not [s for s in stroked(content) if all(abs(p[1]-crossing)<1.5 for p in s)],'Cut stroked'
# Two walls crossing in plan, an X: a's left arm stands in front of b, b's right arm in front of a.
walls={}
for id,angle in (('a',15),('b',-15)):
    walls[id]=Part.makeBox(6000,200,3000,App.Vector(500,-100,0))
    walls[id].rotate(App.Vector(3500,0,0),App.Vector(0,0,1),angle)
specs={'a':{'kind':'wall','role':'exterior','display_color':'#aa3311'},
 'b':{'kind':'wall','role':'exterior','display_color':'#1133aa'}}
content=draw(walls,specs)
rgb=raster(content)
assert rgb(1500,1500)==(170,51,17),('b painted over the arm of a in front of it',rgb(1500,1500))
assert rgb(5500,1500)==(17,51,170),('a painted over the arm of b in front of it',rgb(5500,1500))
assert not [s for s in stroked(content) if all(abs(p[0]-370)<1 for p in s)],'Cut stroked'
# The pieces' brick courses and joints line up: together they draw the whole face's pattern.
patterned=draw(walls,specs,True)
for id in walls:
    assert courses(patterned,id)==courses(draw({id:walls[id]},specs,True),id),id
""",
    )


def test_cut_rings_splits_concave_and_holed_faces_into_clean_pieces(settings):
    runtime_check(
        settings,
        """
from tetragon.freecad_native import bootstrap
App=bootstrap()
from tetragon.presentation import cut_rings,inside
V=lambda x,y:App.Vector(x,y,0)
square=[V(0,0),V(100,0),V(100,100),V(0,100)]
hole=[V(30,30),V(30,70),V(70,70),V(70,30)]
u=[V(0,0),V(100,0),V(100,100),V(70,100),V(70,30),V(30,30),V(30,100),V(0,100)]
axis=App.Vector(0,0,1)
cases=[([square],V(50,0),V(1,0.2)),([square+[square[0]]],V(50,0),V(1,0)),
 ([square,hole],V(0,50),V(0,1)),([square,hole],V(0,30),V(0,1)),([u],V(0,60),V(0.3,1)),
 ([u],V(50,50),V(1,1)),([u,[V(5,5),V(5,20),V(20,20),V(20,5)]],V(0,12),V(0.1,1))]
for rings,point,normal in cases:
    halves=cut_rings(rings,point,normal,axis)
    assert halves,(point,normal)
    flat=lambda rs:[[(p.x,p.y) for p in r] for r in rs]
    for i in range(41):
        for j in range(41):
            xy=(-2.5+i*2.6,-2.5+j*2.6)
            want=inside(flat(rings),xy)
            front=(V(*xy)-point).dot(normal)>=0
            got=tuple(inside(flat(h),xy) for h in halves)
            assert got==(want and front,want and not front),(point,normal,xy,got)
    # No edge twice in a side: a doubled bridge along the cut would be stroked.
    for half in halves:
        edges=[tuple(sorted((tuple(round(c,6) for c in p),tuple(round(c,6) for c in q))))
         for r in half for p,q in zip(r,r[1:]+r[:1])]
        assert len(edges)==len(set(edges)),(point,normal)
# A plane that misses the face, or only runs along its edge, leaves it whole.
for point,normal in ((V(150,0),V(1,0)),(V(100,0),V(1,0)),(V(100,0),V(-1,0))):
    assert cut_rings([square],point,normal,axis) is None,(point,normal)
""",
    )


def test_facade_draws_no_seams_between_coplanar_solids_of_one_fill(settings):
    runtime_check(
        settings,
        """
import re
from types import SimpleNamespace
from tetragon.freecad_native import bootstrap
App=bootstrap()
import Part
from tetragon.presentation import coloured_faces
box=lambda w,h,x,z:Part.makeBox(w,300,h,App.Vector(x,0,z))
# Two stacked storeys of one wall; a long wall over two short ones; a plinth of its own colour.
shapes={'s1':box(6000,3000,0,0),'s2':box(6000,3000,0,3000),'a':box(3000,3000,8000,0),
 'b':box(3000,3000,11000,0),'long':box(6000,3000,8000,3000),'plinth':box(6000,500,0,-500)}
objects={id:SimpleNamespace(Shape=s) for id,s in shapes.items()}
specs={id:{'kind':'wall','role':'exterior','material':'Rendered masonry'} for id in shapes}
specs['plinth']['material']='Rendered plinth'
style=dict(wall_color='#d9c89e',roof_color='#ba704d',joinery_color='#51473b',
 glass_color='#c6d3d1',surface_patterns=False)
paper=lambda p:(20+p[0]/20,400-p[2]/20)
path=lambda ps,close=False:'M '+' L '.join(f'{x},{y}' for x,y in ps)+(' Z' if close else '')
content=coloured_faces(objects,specs,dict(kind='elevation',axis='y',direction=-1,presentation=style),paper,path)
stroked=[]
for tag in re.findall(r'<path [^>]*>',content):
    fill,stroke=re.search(r' fill="([^"]*)"',tag)[1],re.search(r' stroke="([^"]*)"',tag)[1]
    if stroke in ('none',fill):
        continue
    for sub in re.findall(r'M[^MZ]*Z?',re.search(r' d="([^"]*)"',tag)[1]):
        pts=[tuple(map(float,p.split(','))) for p in re.findall(r'[-\\d.]+,[-\\d.]+',sub)]
        stroked.extend(zip(pts,pts[1:]+pts[:1] if sub.rstrip().endswith('Z') else pts[1:]))
def covered(a,b):
    # Length of the paper line a-b (axis-aligned) that lies under stroked segments.
    axis=0 if a[1]==b[1] else 1
    lo,hi=sorted((a[axis],b[axis]))
    spans=sorted((max(lo,min(p[axis],q[axis])),min(hi,max(p[axis],q[axis])))
     for p,q in stroked if abs(p[1-axis]-a[1-axis])<1e-6 and abs(q[1-axis]-a[1-axis])<1e-6)
    total,end=0,lo
    for s,e in spans:
        if e>end:
            total+=e-max(s,end);end=e
    return total
p=lambda x,z:paper((x,0,z))
# Storey joint, the long wall's underside over both short walls, and the short walls' joint.
for a,b in ((p(0,3000),p(6000,3000)),(p(8000,3000),p(14000,3000)),(p(11000,0),p(11000,3000))):
    assert covered(a,b)<1e-6,('Seam stroked between coplanar solids',a,b,covered(a,b))
# The silhouettes, the plinth's colour break and the walls' outer corners stay stroked.
for a,b in ((p(0,-500),p(0,6000)),(p(0,6000),p(6000,6000)),(p(6000,-500),p(6000,6000)),
            (p(0,0),p(6000,0)),(p(8000,0),p(8000,6000)),(p(8000,6000),p(14000,6000)),
            (p(14000,0),p(14000,6000)),(p(8000,0),p(14000,0))):
    assert abs(covered(a,b)-abs(a[0]-b[0])-abs(a[1]-b[1]))<1e-6,('Outline not stroked',a,b,covered(a,b))
""",
    )


def test_a_technical_elevation_does_not_draw_through_window_glass(settings, project_data):
    """As Revit draws an elevation: a partition standing inside, seen only through a window's
    glass, is not drawn. The facade's line work is the same with it as without it."""
    wall, window = project_data["elements"]
    wall["end"] = [6000, 0]
    window.update(offset_mm=2000, width_mm=1200, sill_mm=900, height_mm=1500)
    inside = {**wall, "id": "inside", "start": [2300, 1500], "end": [2900, 1500],
              "thickness_mm": 100, "role": "interior"}  # fmt: skip
    drawing = dict(id="facade", title="Facade", kind="elevation", axis="y", direction=-1,
                   scale=50, paper="A3", detail="architectural")  # fmt: skip

    def lines(elements, name):
        project = Project.model_validate(
            {**project_data, "elements": elements, "drawings": [drawing]}
        )
        ws = Workspace(settings.workspace / name)
        ws.save(project)
        directory = build(
            Settings(workspace=ws.root, freecad_python=settings.freecad_python), ws, project,
            ["svg"],
        )["directory"]  # fmt: skip
        svg = (Path(directory) / "facade.svg").read_text()
        return {
            (g, d)
            for g, d in re.findall(
                r'<g class="(silhouette|pen-[\d.]+)"[^>]*><path d="([^"]*)"', svg
            )
        }

    without = lines([wall, window], "without")
    assert without, "the facade draws its line work"
    assert lines([wall, window, inside], "with") == without


def test_party_lines_are_pale_hairlines_that_stop_at_elevation_openings(settings, project_data):
    wall, window = project_data["elements"]
    wall["party_wall"] = True
    # A stair tower 2 m in front of the line's facade, and a rear wing 5 m behind it; both face
    # the viewer and have a window where a line crosses.
    project_data["elements"] += [
        {**wall, "id": "divider", "start": [7400, 150], "end": [7400, 4850], "thickness_mm": 200},
        {**wall, "id": "tower", "start": [6500, -2000], "end": [8500, -2000], "party_wall": False},
        {**window, "id": "tower_window", "host": "tower", "offset_mm": 300},
        {**wall, "id": "wing", "start": [0, 5000], "end": [6000, 5000], "party_wall": False},
        {**window, "id": "wing_window", "host": "wing", "offset_mm": 3400},
    ]
    line = lambda id, x, z0, z1, host="wall", y=0: dict(  # noqa: E731
        id=id, kind="party_line", host_wall_id=host, points=[[x, y, z0], [x, y, z1]]
    )
    common = dict(scale=50, paper="A4", detail="architectural", presentation={})
    project_data["drawings"] = [
        dict(
            id="facade",
            title="Facade",
            kind="elevation",
            axis="y",
            direction=-1,
            # One line crosses the window (offset 1000, width 1200), one runs clear of it (the
            # rear wing's window is behind it), one passes behind the stair tower's window.
            annotations=[
                line("through", 1600, 0, 3000),
                line("clear", 4000, 0, 3000),
                line("tower", 7400, 0, 3000, "divider", 200),
            ],
            **common,
        ),
        dict(
            id="plan",
            title="Plan",
            kind="plan",
            axis="z",
            position_mm=1200,
            annotations=[
                dict(
                    id="along",
                    kind="party_line",
                    host_wall_id="wall",
                    points=[[0, 0, 1200], [6000, 0, 1200]],
                )
            ],
            **{**common, "scale": 100},
        ),
    ]
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    directory = Path(build(settings, ws, project, ["svg"])["directory"])
    lines = {}
    for name in ("facade", "plan"):
        for node in ElementTree.parse(directory / (name + ".svg")).iter():
            if node.get("class") == "party-line":
                lines[node.get("data-annotation")] = node
    assert set(lines) == {"through", "clear", "tower", "along"}
    for node in lines.values():
        assert node.get("stroke-width") == ".13" and node.get("stroke-dasharray") == "8 2 1 2"
        red, green = (int(node.get("stroke")[i : i + 2], 16) for i in (1, 3))
        assert red > 200 and green > 90, node.get("stroke")
    runs = {
        id: re.findall(r"M\s*[-\d.]+,([-\d.]+)\s*L\s*[-\d.]+,([-\d.]+)", n.get("d"))
        for id, n in lines.items()
    }
    assert len(runs["clear"]) == 1 and len(runs["along"]) == 1
    # The line through the window breaks over its full 1500 mm height, ~30 mm on paper at 1:50.
    assert len(runs["through"]) == 2 and len(runs["tower"]) == 2
    (a0, a1), (b0, b1) = sorted(tuple(sorted(map(float, r))) for r in runs["through"])
    assert b0 - a1 >= 1500 / 50 - 1e-6


def test_a_party_lines_label_keeps_off_a_dimension_value_listed_after_it(settings, project_data):
    """As on a plan with a courtyard balcony: the party line came before the balcony's depth in
    the drawing's annotations, so its label, at its first point, was placed before the "Ca."
    value beside it was drawn and printed over it. Party lines are placed last now, clear of
    the values drawn by then: this one moves to its middle."""
    from tetragon.label_collisions import collisions

    project_data["elements"][0]["party_wall"] = True
    project_data["drawings"] = [
        dict(
            id="plan",
            title="Plan",
            kind="plan",
            axis="z",
            position_mm=1200,
            scale=100,
            paper="A4",
            detail="architectural",
            presentation={},
            annotations=[
                dict(
                    id="p",
                    kind="party_line",
                    host_wall_id="wall",
                    points=[[0, 0, 1200], [6000, 0, 1200]],
                ),
                dict(
                    id="d",
                    kind="dimension",
                    approximate=True,
                    points=[[1000, 650, 1200], [1000, -650, 1200]],
                ),
            ],
        )  # fmt: skip
    ]
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    directory = Path(build(settings, ws, project, ["svg"])["directory"])
    svg = (directory / "plan.svg").read_text()
    assert collisions(svg) == []
    party = [n for n in ElementTree.fromstring(svg).iter()
             if n.get("class") == "annotation-party_line"]  # fmt: skip
    value = [n for n in ElementTree.fromstring(svg).iter()
             if n.get("class") == "dimension-label" and "Ca. 1300" in "".join(n.itertext())]  # fmt: skip
    assert len(party) == 1 and len(value) == 1
    # The wall runs 60 mm on paper; its line's label left its first point for the middle.
    assert float(party[0].get("x")) == pytest.approx(float(value[0].get("x")) + 28, abs=1)


def test_elevation_balcony_labels_follow_one_rule_per_facade(settings, project_data):
    """Every Ca. label is centred on its balcony, and all of a facade's labels sit the same
    way: below their lines only when every one is clear of the openings there, otherwise all
    just under their balconies. A label never slides along its line on its own."""
    wall, window = project_data["elements"]
    project_data["storeys"].append(
        {"id": "first", "name": "First", "elevation_mm": 3000, "height_mm": 3000}
    )
    upper = {**wall, "id": "upper", "storey": "first", "end": [12000, 0]}
    wall["end"] = [12000, 0]

    def balcony(id, x):
        return dict(
            kind="balcony",
            id=id,
            storey="first",
            origin=[x, -150],
            rotation_deg=180,
            width_mm=2000,
            projection_mm=1200,
        )

    drawing = dict(
        id="facade",
        title="Facade",
        kind="elevation",
        axis="y",
        direction=-1,
        scale=50,
        paper="A3",
        detail="architectural",
        presentation={},
        show_balcony_dimensions=True,
    )
    ns = "{http://www.w3.org/2000/svg}"
    numbers = lambda d: [float(v) for v in re.findall(r"-?[\d.]+", d)]  # noqa: E731

    def labels(with_window):
        # The window head (2700) is 300 mm under the first balcony; the second has blank wall.
        window.update(offset_mm=2400, sill_mm=900, height_mm=1800)
        elements = [wall, upper, balcony("a", 4000), balcony("b", 10000)]
        if with_window:
            elements.insert(1, window)
        data = {**project_data, "elements": elements, "drawings": [drawing]}
        project = Project.model_validate(data)
        ws = Workspace(settings.workspace / ("w" if with_window else "n"))
        ws.save(project)
        directory = Path(
            build(
                Settings(workspace=ws.root, freecad_python=settings.freecad_python),
                ws,
                project,
                ["svg"],
            )["directory"]
        )
        root = ElementTree.parse(directory / "facade.svg").getroot()
        lines = sorted(
            numbers(p.get("d"))[-4:]
            for p in root.iter(ns + "path")
            if p.get("class") == "dimension" and p.get("d").count("M") == 3
        )
        texts = sorted(
            (float(t.get("x")), float(t.get("y")))
            for t in root.iter(ns + "text")
            if t.text == "Ca. 2000"
        )
        return lines, texts

    for with_window in (True, False):
        lines, texts = labels(with_window)
        assert len(lines) == len(texts) == 2
        offsets = []
        for line, (x, y) in zip(lines, texts, strict=True):
            assert x == pytest.approx((line[0] + line[2]) / 2), "centred on its balcony"
            offsets.append(y - line[1])
        assert offsets[0] == pytest.approx(offsets[1]), "one rule for the whole facade"
        # With a window under one balcony both stay above their lines; on blank wall both
        # hang below them.
        assert (offsets[0] < 0) if with_window else (offsets[0] > 2.5), offsets


def test_a_coloured_elevation_draws_profile_lines_when_asked(settings, project_data):
    """presentation.profile_lines (off by default): the building's outline at 0.35 mm and a
    ground line at 0.5 mm over the coloured faces, as Revit's profile lines; without it, no
    such lines."""
    common = dict(kind="elevation", axis="y", direction=-1, scale=50, paper="A3",
                  detail="architectural")  # fmt: skip
    project_data["drawings"] = [
        dict(id="plain", title="Plain", presentation={}, **common),
        dict(id="profiled", title="Profiled", presentation={"profile_lines": True}, **common),
    ]
    project = Project.model_validate(project_data)
    assert "profile_lines" not in project.drawings[0].presentation.model_dump(mode="json")
    ws = Workspace(settings.workspace)
    ws.save(project)
    directory = Path(build(settings, ws, project, ["svg"])["directory"])
    plain = ElementTree.parse(directory / "plain.svg").getroot()
    profiled = ElementTree.parse(directory / "profiled.svg").getroot()
    classes = lambda root: {n.get("class"): n for n in root.iter() if n.get("class")}  # noqa: E731
    assert "silhouette" not in classes(plain) and "ground-line" not in classes(plain)
    outline, ground = classes(profiled)["silhouette"], classes(profiled)["ground-line"]
    # Drawn in the view's model frame: 0.35 mm on paper is 0.35 x 50 model mm.
    assert float(outline.get("stroke-width")) == pytest.approx(0.35 * 50)
    assert float(ground.get("stroke-width")) == pytest.approx(0.5)
    assert outline.get("stroke") == ground.get("stroke") == "#202b30"


def test_overlapping_balcony_columns_stack_their_widths_in_rows(settings, project_data):
    """On a courtyard elevation one balcony stood in front of another, their columns overlapping
    on paper: both widths sat in the one row under the facade and printed over each other ("Ca.
    Ca. 2200"). The second takes the row below, as Revit stacks overlapping strings."""
    from tetragon.label_collisions import collisions

    wall, _ = project_data["elements"]
    project_data["storeys"].append(
        {"id": "first", "name": "First", "elevation_mm": 3000, "height_mm": 3000}
    )
    wall["end"] = [12000, 0]
    upper = {**wall, "id": "upper", "storey": "first"}

    def balcony(id, storey, x, width, depth=1200):
        return dict(kind="balcony", id=id, storey=storey, origin=[x, -150], rotation_deg=180,
                    width_mm=width, projection_mm=depth)  # fmt: skip

    drawing = dict(id="facade", title="Facade", kind="elevation", axis="y", direction=-1,
                   scale=50, paper="A3", detail="architectural", presentation={},
                   show_balcony_dimensions=True, balcony_dimension_layout="column")  # fmt: skip
    elements = [wall, upper, balcony("wide", "first", 4000, 3500),
                balcony("narrow", "ground", 4700, 2200, 800)]  # fmt: skip
    project = Project.model_validate({**project_data, "elements": elements, "drawings": [drawing]})
    ws = Workspace(settings.workspace / "stacked")
    ws.save(project)
    directory = Path(
        build(
            Settings(workspace=ws.root, freecad_python=settings.freecad_python),
            ws,
            project,
            ["svg"],
        )["directory"]
    )
    svg = (directory / "facade.svg").read_text()
    labels = sorted(
        (float(t.get("y")), t.text)
        for t in ElementTree.fromstring(svg).iter("{http://www.w3.org/2000/svg}text")
        if (t.text or "").startswith("Ca. ")
    )
    assert sorted(t for _, t in labels) == ["Ca. 2200", "Ca. 3500"]
    assert labels[1][0] - labels[0][0] == pytest.approx(6), "the second in the row below"
    assert collisions(svg) == []


def test_elevation_balcony_labels_in_columns_stand_in_one_row_under_the_facade(
    settings, project_data
):
    """balcony_dimension_layout "column" (user, 2026-11-24: the Ca. labels under each balcony
    stood on the windows below, "ligner et rod"): one Ca. width per column of balconies of one
    width, centred on it, all in one row under the facade, each with its line and two ticks."""
    wall, window = project_data["elements"]
    project_data["storeys"] += [
        {"id": "first", "name": "First", "elevation_mm": 3000, "height_mm": 3000},
        {"id": "second", "name": "Second", "elevation_mm": 6000, "height_mm": 3000},
    ]
    wall["end"] = [12000, 0]
    upper = [{**wall, "id": f"upper_{s}", "storey": s} for s in ("first", "second")]

    def balcony(id, storey, x, width=2000):
        return dict(
            kind="balcony",
            id=id,
            storey=storey,
            origin=[x, -150],
            rotation_deg=180,
            width_mm=width,
            projection_mm=1200,
        )

    drawing = dict(
        id="facade",
        title="Facade",
        kind="elevation",
        axis="y",
        direction=-1,
        scale=50,
        paper="A3",
        detail="architectural",
        presentation={},
        show_balcony_dimensions=True,
        balcony_dimension_layout="column",
    )
    elements = [wall, *upper]
    elements += [balcony("a1", "first", 4000), balcony("a2", "second", 4000)]
    elements += [balcony("b1", "first", 10000, 2400)]
    data = {**project_data, "elements": elements, "drawings": [drawing]}
    project = Project.model_validate(data)
    ws = Workspace(settings.workspace / "columns")
    ws.save(project)
    directory = Path(
        build(
            Settings(workspace=ws.root, freecad_python=settings.freecad_python),
            ws,
            project,
            ["svg"],
        )["directory"]
    )
    ns = "{http://www.w3.org/2000/svg}"
    root = ElementTree.parse(directory / "facade.svg").getroot()
    numbers = lambda d: [float(v) for v in re.findall(r"-?[\d.]+", d)]  # noqa: E731
    lines = sorted(
        numbers(p.get("d"))[-4:]
        for p in root.iter(ns + "path")
        if p.get("class") == "dimension" and p.get("d").count("M") == 3
    )
    labels = sorted(
        (float(t.get("x")), float(t.get("y")), t.text)
        for t in root.iter(ns + "text")
        if (t.text or "").startswith("Ca. ")
    )
    assert [t for *_, t in labels] == ["Ca. 2000", "Ca. 2400"]
    assert len(lines) == 2 and lines[0][1] == lines[1][1], "one row"
    surfaces = [
        y
        for g in root.iter()
        if g.get("class") == "surface"
        for p in g.iter(ns + "path")
        for y in numbers(p.get("d"))[1::2]
    ]
    assert lines[0][1] > max(surfaces), "under the facade"
    for (x0, y, x1, _), (x, ty, _) in zip(lines, labels, strict=True):
        assert x == pytest.approx((x0 + x1) / 2) and ty > y
    assert abs((lines[0][2] - lines[0][0]) * 50 - 2000) < 1
    assert abs((lines[1][2] - lines[1][0]) * 50 - 2400) < 1


def test_a_built_hip_roof_gets_four_slope_marks_down_its_slopes(settings):
    """Revit's roof plan slope arrows (tetragon.roof_slope) read from a built hip roof: one per
    plane, each pointing down its slope, its pitch the roof's."""
    runtime_check(
        settings,
        """
from tetragon.freecad_native import bootstrap, roof_shape
App=bootstrap()
from tetragon.roof_slope import faces_of, marks
roof=roof_shape(dict(length_mm=8000,width_mm=6000,overhang_mm=300,pitch_deg=40,
 thickness_mm=150,roof_type='hip',origin=[0,0],eaves_mm=3000,rotation_deg=0),0)
found=marks(faces_of(roof.Solids))
assert len(found)==4,found
assert all(abs(p-40)<0.5 for _,_,p in found),found
# Each arrow points away from the roof's middle (4000, 3000): down its slope.
for (x,y),(dx,dy),_ in found:
    assert (x-4000)*dx+(y-3000)*dy>0,(x,y,dx,dy)
""",
    )


def test_a_gable_roof_by_extrusion_gets_its_slope_arrows_on_the_roof_plan(settings, project_data):
    """A Roof by Extrusion (built as a sweep) is marked as Revit marks a roof plan: an arrow
    down each of its gable's two slopes and its pitch, atan(1500 / 3000) = 26.5°."""
    from tetragon import placing

    storey = project_data["storeys"][0]["id"]
    line = placing.roof_line("gable", 6000, 1500)
    roof = placing.extruded_roof(project_data, storey, (0, 3000), (8000, 3000), line, 3000, 200)
    project_data["elements"] = [project_data["elements"][0], roof]
    project_data["drawings"] = [
        dict(id="roof", title="Roof", kind="plan", axis="z", position_mm=1200, scale=100,
             paper="A3", detail="architectural", plan_mode="roof"),
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    directory = Path(build(settings, ws, project, ["svg"])["directory"])
    root = ElementTree.parse(directory / "roof.svg").getroot()
    arrows = [e for e in root.iter() if "roof-slope" in (e.get("class") or "")
              and e.get("data-element") == roof["id"]]  # fmt: skip
    labels = [e.text for e in root.iter() if e.get("class") == "slope-label"
              and e.get("data-element") == roof["id"]]  # fmt: skip
    assert len(arrows) == 2, len(arrows)
    assert labels == ["26.5°", "26.5°"], labels


def test_a_roof_by_extrusion_is_cut_through_by_its_opening(settings, project_data):
    """A 1 m x 1 m vertical opening in a gable Roof by Extrusion (a void it is cut by) takes
    the roof's slab out under it: 1 m² times its 200 mm thickness, which extruded_roof
    measures plumb (its underside the line 200 down), 0.2 m³, beside the same roof uncut."""
    from tetragon import placing

    storey = project_data["storeys"][0]["id"]
    line = placing.roof_line("gable", 6000, 1500)
    whole = placing.extruded_roof(project_data, storey, (0, 3000), (8000, 3000), line, 3000, 200)
    project_data["elements"] = [project_data["elements"][0], whole]
    cut = {**placing.extruded_roof(project_data, storey, (0, 12000), (8000, 12000), line, 3000,
                                   200), "id": "roof_cut"}  # fmt: skip
    project_data["elements"].append(cut)
    void, cut = placing.extruded_roof_opened(
        project_data, cut, [(3000, 12500), (4000, 12500), (4000, 13500), (3000, 13500)])  # fmt: skip
    project_data["elements"] = [project_data["elements"][0], whole, cut, void]
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project)
    volumes = {e["id"]: e["volume_m3"] for e in result["elements"]}
    assert volumes[whole["id"]] - volumes["roof_cut"] == pytest.approx(1.0 * 0.2, rel=0.01)


def test_a_by_face_opening_in_a_roof_by_extrusion_cuts_square_to_its_slope(settings, project_data):
    """An Opening by Face on a 1-in-2 gable slope removes the same 0.2 m3 a vertical one does
    (1 m2 of plan times its 200 mm plumb depth), but square to the slope: at the roof's
    underside the cut stands 100 mm uphill of the plan outline, so the roof stays just inside
    its downhill edge there and is cut just past its uphill edge."""
    from tetragon import placing

    storey = project_data["storeys"][0]["id"]
    line = placing.roof_line("gable", 6000, 1500)
    roof = placing.extruded_roof(project_data, storey, (0, 0), (8000, 0), line, 3000, 200)
    hole = [(3000, -2000), (4000, -2000), (4000, -1000), (3000, -1000)]
    project_data["elements"] = [project_data["elements"][0], roof]
    whole = {**roof, "id": "roof_whole", "path": [[0, 9000, 3000], [8000, 9000, 3000]]}
    void, cut = placing.extruded_roof_opened(project_data, roof, hole, cut="face")
    project_data["elements"] = [project_data["elements"][0], cut, void, whole]
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd"])
    volumes = {e["id"]: e["volume_m3"] for e in result["elements"]}
    assert volumes["roof_whole"] - volumes[roof["id"]] == pytest.approx(0.2, rel=0.01)
    runtime_check(
        settings,
        """
import sys
from tetragon.freecad_native import bootstrap
App = bootstrap()
doc = App.openDocument(sys.argv[1])
roof = next(o for o in doc.Objects if getattr(o, 'TetragonId', '') == sys.argv[2]).Shape
# 20 mm over the underside: at y -1950 the top is 3525, the underside 3325; at -950, 3825.
assert roof.isInside(App.Vector(3500, -1950, 3345), 1e-3, True), 'cut plumb, not by face'
assert not roof.isInside(App.Vector(3500, -950, 3845), 1e-3, True), 'not cut uphill'
""",
        Path(result["directory"]) / "building.FCStd",
        roof["id"],
    )


def test_roof_plan_shades_slopes_apart_and_draws_hips_against_a_dark_fill(settings):
    runtime_check(
        settings,
        """
import re
from types import SimpleNamespace
from tetragon.freecad_native import bootstrap, roof_shape
App=bootstrap()
from tetragon.presentation import coloured_faces
roof=roof_shape(dict(length_mm=8000,width_mm=6000,overhang_mm=300,pitch_deg=40,
 thickness_mm=150,roof_type='hip',origin=[0,0],eaves_mm=3000,rotation_deg=0),0)
style=dict(wall_color='#d9c89e',roof_color='#45494b',joinery_color='#51473b',
 glass_color='#c6d3d1',surface_patterns=False)
paper=lambda p:(20+p[0]/10,500-p[1]/10)
path=lambda ps,close=False:'M '+' L '.join(f'{x},{y}' for x,y in ps)+(' Z' if close else '')
drawing=dict(kind='plan',axis='z',direction=1,plan_mode='roof',presentation=style)
content=coloured_faces({'roof':SimpleNamespace(Shape=roof)},{'roof':{'kind':'roof'}},drawing,paper,path)
grey=lambda c:sum(int(c[i:i+2],16) for i in (1,3,5))/3
slopes={}
for g in content.split('<g ')[1:]:
    ring=re.findall(r'([-\\d.]+),([-\\d.]+)',re.search(r' d="([^"]*)"',g)[1])
    pts=list({(round(float(x),3),round(float(y),3)) for x,y in ring})
    cx,cy=sum(p[0] for p in pts)/len(pts),sum(p[1] for p in pts)/len(pts)
    side='S' if cy>500-3000/10+5 else 'N' if cy<500-3000/10-5 else 'E' if cx>20+400 else 'W'
    fill=re.search(r' fill="(#[0-9a-f]{6})"',g)[1]
    slopes[side]=fill
    # Hips and eaves are drawn lighter than a dark fill, at a weight that reads.
    for colour,width in re.findall(r' stroke="(#[0-9a-f]{6})" stroke-width="([.\\d]+)"',g):
        if colour!=fill:
            assert grey(colour)>grey(fill)+25 and float(width)>=.18,(side,fill,colour,width)
assert set(slopes)=={'N','S','E','W'},slopes
# Light from the south-west: the slopes facing it read lighter than those facing away.
assert min(grey(slopes['S']),grey(slopes['W']))>max(grey(slopes['N']),grey(slopes['E']))+12,slopes
# The same roof in a facade keeps its flat colour.
facade=coloured_faces({'roof':SimpleNamespace(Shape=roof)},{'roof':{'kind':'roof'}},
 dict(kind='elevation',axis='y',direction=-1,presentation=style),paper,path)
assert set(re.findall(r' fill="(#[0-9a-f]{6})"',facade))=={'#45494b'}
""",
    )


@pytest.mark.parametrize("presentation", [True, False])
def test_presentation_plan_window_is_a_light_frame_glass_and_sill_symbol(
    settings, project_data, presentation
):
    project_data["drawings"] = [
        dict(
            id="plan",
            title="Plan",
            kind="plan",
            axis="z",
            position_mm=1200,
            scale=50,
            paper="A4",
            detail="architectural",
            **({"presentation": {}} if presentation else {}),
        )
    ]
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    directory = Path(build(settings, ws, project, ["svg"])["directory"])
    nodes = list(ElementTree.parse(directory / "plan.svg").iter())
    window = [n for n in nodes if n.get("data-element") == "window"]
    wall = next(n for n in nodes if n.get("data-element") == "joined-walls")
    roles = {n.get("data-role"): n for n in window if n.get("class") == "cut"}
    assert set(roles) == {"window-frame", "window-glass"}
    assert roles["window-frame"].get("stroke-width") == (".13" if presentation else ".18")
    assert roles["window-glass"].get("stroke-width") == ".09"
    assert float(wall.get("stroke-width")) > float(roles["window-frame"].get("stroke-width"))
    # Sill and window-board lines across the reveal, at both faces of the 300 mm wall.
    sill = next(n for n in window if n.get("class") == "window-sill")
    runs = re.findall(r"M\s*([-\d.]+),([-\d.]+)\s*L\s*([-\d.]+),([-\d.]+)", sill.get("d"))
    assert len(runs) == 2 and sill.get("stroke-width") == ".13"
    (ax0, ay, ax1, _), (bx0, by, bx1, _) = [tuple(map(float, r)) for r in runs]
    assert abs(abs(ax1 - ax0) - 1200 / 50) < 1e-6 and abs(abs(ay - by) - 300 / 50) < 1e-6


def test_flagged_stair_well_without_flights_gets_a_dotted_hatch(settings, project_data):
    square = lambda x: [[x, 300], [x + 1800, 300], [x + 1800, 2500], [x, 2500]]  # noqa: E731
    project_data["rooms"] = [
        dict(id="well", name="Trappe", storey="ground", outline=square(200), stair_well=True),
        dict(id="built", name="Trappe", storey="ground", outline=square(2200), stair_well=True),
        # Not flagged: a room named for a stair is not guessed to be one.
        dict(id="plain", name="Trappe", storey="ground", outline=square(4200)),
    ]
    project_data["elements"].append(
        dict(
            kind="sweep",
            id="flight",
            storey="ground",
            path=[[3100, 600, 0], [3100, 2200, 1200]],
            profile=[[-450, -150], [450, -150], [450, 0], [-450, 0]],
        )
    )
    # A roof piece of the same storey lies high over the well (a loft). It does not
    # start at the floor, so it is not a flight and the well keeps its hatch.
    project_data["elements"].append(
        dict(
            kind="sweep",
            id="roof_piece",
            storey="ground",
            path=[[200, 1400, 2000], [2000, 1400, 2000]],
            profile=[[-900, 0], [900, 0], [900, 200], [-900, 200]],
        )
    )
    project_data["drawings"] = [
        dict(
            id="plan",
            title="Plan",
            kind="plan",
            axis="z",
            position_mm=1200,
            scale=50,
            paper="A4",
            detail="architectural",
            presentation={},
        )
    ]
    project = Project.model_validate(project_data)
    assert Project.model_validate({**project_data, "rooms": project_data["rooms"][2:]})
    ws = Workspace(settings.workspace)
    ws.save(project)
    directory = Path(build(settings, ws, project, ["svg"])["directory"])
    hatches = [
        n
        for n in ElementTree.parse(directory / "plan.svg").iter()
        if n.get("class") == "stair-hatch"
    ]
    assert [n.get("data-room") for n in hatches] == ["well"]
    marks = re.findall(r"M([-\d.]+),([-\d.]+)", hatches[0].get("d"))
    assert len(marks) > 50
    # All marks lie inside the well (x 200..2000 mm at 1:50 is 36 mm of paper).
    xs = [float(x) for x, _ in marks]
    assert max(xs) - min(xs) < 1800 / 50


def test_rainwater_goods_draw_light_zinc_with_a_thin_light_outline(settings):
    runtime_check(
        settings,
        """
import math,re
from types import SimpleNamespace
from tetragon.freecad_native import bootstrap, sweep_shape
App=bootstrap()
import Part
from tetragon.presentation import coloured_faces
ring=[[45*math.cos(i*math.pi/9),45*math.sin(i*math.pi/9)] for i in range(18)]
pipe=lambda x:sweep_shape({'path':[(x,-150,2700),(x,-150,200)],'profile':ring},0)
objects={'drain_f0_0':SimpleNamespace(Shape=pipe(1000)),'p':SimpleNamespace(Shape=pipe(2000)),
 'g':SimpleNamespace(Shape=Part.makeBox(3000,120,100,App.Vector(0,-250,2800))),'c':SimpleNamespace(Shape=pipe(3000))}
specs={'drain_f0_0':{'kind':'sweep','material':'Zinc'},'p':{'kind':'sweep','material':'Zinc downpipe 90 mm'},
 'g':{'kind':'gutter','material':'Zinc'},'c':{'kind':'sweep','material':'Zinc downpipe','display_color':'#3c3f41'}}
style=dict(wall_color='#d9c89e',roof_color='#ba704d',joinery_color='#51473b',
 glass_color='#c6d3d1',surface_patterns=False)
paper=lambda p:(20+p[0]/10,500-p[2]/10)
path=lambda ps,close=False:'M '+' L '.join(f'{x},{y}' for x,y in ps)+(' Z' if close else '')
content=coloured_faces(objects,specs,dict(kind='elevation',axis='y',direction=-1,presentation=style),paper,path)
groups=lambda id:[g for g in content.split('<g ')[1:] if f'data-element="{id}"' in g]
for id in ('drain_f0_0','p','g'):
    assert groups(id) and all('fill="#a8aeb1"' in g for g in groups(id)),id
    # Facets of a polygonal pipe are each ~0.1 mm on paper: a dark outline would read as charcoal.
    assert all('stroke-width=".06"' in g for g in groups(id)),id
    strokes={s for g in groups(id) for s in re.findall(r'stroke="(#[0-9a-f]{6})"',g)}
    assert strokes and all(min(int(s[i:i+2],16) for i in (1,3,5))>0x80 for s in strokes),(id,strokes)
assert groups('c') and all('fill="#3c3f41"' in g for g in groups('c')),'An explicit display colour must win'
""",
    )


def test_plan_dimensions_exclude_plinth_and_clear_balconies(settings, project_data):
    project_data["elements"][0]["role"] = "exterior"
    project_data["elements"].extend(
        [
            {**project_data["elements"][0], "id": "plinth", "base_mm": -500, "height_mm": 500},
            dict(
                kind="balcony",
                id="balcony",
                storey="ground",
                origin=[4000, -500],
                rotation_deg=180,
                width_mm=3000,
                projection_mm=1500,
            ),
        ]
    )
    project_data["drawings"] = [
        dict(
            id="plan",
            title="Plan",
            kind="plan",
            axis="z",
            position_mm=1200,
            scale=50,
            paper="A3",
            detail="architectural",
            presentation=dict(show_dimensions=True),
        )
    ]
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["svg"])
    svg = (Path(result["directory"]) / "plan.svg").read_text()
    assert ">6000<" not in svg, "Plinth below cut contributed a duplicate full-length chain"
    root = ElementTree.fromstring(svg)
    texts = [e for e in root.iter() if e.tag.endswith("text")]
    chain = next(e for e in texts if e.text == "1200")
    wall = next(e for e in root.iter() if e.get("data-element") == "joined-walls")
    coordinates = [tuple(map(float, p)) for p in re.findall(r"([-\d.]+),([-\d.]+)", wall.get("d"))]
    wall_bottom = max(p[1] for p in coordinates)
    assert float(chain.get("y")) - wall_bottom > 2000 / 50, "Opening chain lies over the balcony"


def test_soffit_has_true_thickness_flush_front_fall_and_no_frame_collision(settings):
    from tetragon.models import Balcony

    spec = Balcony(
        id="b", storey="ground", width_mm=3000, projection_mm=1300, railing_style="norrebro"
    )
    runtime_check(
        settings,
        """
import math,json,sys
from tetragon.freecad_native import bootstrap, balcony_shape
App=bootstrap()
base=json.loads(sys.argv[1])
legacy=balcony_shape(base,3200)
base.update(soffit_mm=3,soffit_fall_percent=1)
covered=balcony_shape(base,3200)
assert len(covered.Solids)==len(legacy.Solids)+1
plate=covered.Solids[-1]; frame=covered.Solids[0]
assert plate.isValid() and plate.Volume>0
assert abs(plate.BoundBox.ZMin-frame.BoundBox.ZMin)<1e-7
assert plate.common(frame).Volume<1e-6
assert plate.distToShape(frame)[0]<1e-6
normal=App.Vector(0,.01,1);normal.normalize()
levels=[normal.dot(v.Point) for v in plate.Vertexes]
assert abs(max(levels)-min(levels)-3)<1e-7
assert abs(plate.Volume - 2860*1160*3*math.sqrt(1.0001))<1e-3
for angle in [90,180,270]:
 base['rotation_deg']=angle
 rotated=balcony_shape(base,3200).Solids[-1]
 assert abs(rotated.Volume-plate.Volume)<1e-4
 assert abs(rotated.BoundBox.ZMin-3040)<1e-7
base.update(soffit_fall_percent=0,rotation_deg=0,continuous_railing=True)
flat=balcony_shape(base,3200)
assert abs(flat.Solids[-1].BoundBox.ZLength-3)<1e-7
assert not any(abs(s.BoundBox.XLength-40)<1e-6 and abs(s.BoundBox.YLength-40)<1e-6
               and s.BoundBox.ZLength>1000 for s in flat.Solids)
""",
        spec.model_dump_json(),
    )


def test_handrail_tops_the_railing_with_mitred_corners_and_steel_below(settings):
    from tetragon.models import Balcony

    spec = Balcony(id="b", storey="ground", width_mm=3000, projection_mm=1300, handrail_width_mm=70)
    runtime_check(
        settings,
        """
import json,sys
from tetragon.freecad_native import bootstrap, balcony_shape
from tetragon.render_mesh import material_role
App=bootstrap()
spec=json.loads(sys.argv[1])
solids=balcony_shape(spec,0).Solids
roles=[material_role(spec,i,len(solids)) for i in range(len(solids))]
rails=[s for s,r in zip(solids,roles) if r=='deck' and s.BoundBox.ZMin>0]
assert len(rails)==3
assert all(abs(r.BoundBox.ZMax-1100)<1e-6 and abs(r.BoundBox.ZLength-45)<1e-6 for r in rails)
# Mitred ends keep the centre-line length: (1260 + 2960 + 1260) x 70 x 45.
assert abs(sum(r.Volume for r in rails)-5480*70*45)<1e-3
for a,b in [(rails[0],rails[1]),(rails[1],rails[2])]:
    assert a.common(b).Volume<1e-6 and a.distToShape(b)[0]<1e-6
assert max(s.BoundBox.ZMax for s,r in zip(solids,roles) if r=='metal')<=1055+1e-6
assert len(balcony_shape(dict(spec,handrail_width_mm=0),0).Solids)==len(solids)-3
""",
        spec.model_dump_json(),
    )


def test_a_frederiksberg_railing_takes_its_street_detail(settings):
    """The Frederiksberg railing as built on Copenhagen streets: a second
    flat 100 mm under the top rail and posts only at the corners, round balusters between;
    without the fields, the railing is built as before (a post every 1200 mm at most)."""
    from tetragon.models import Balcony

    spec = Balcony(id="b", storey="ground", width_mm=2610, projection_mm=900,
                   railing_style="frederiksberg", upper_flat_mm=100, corner_posts_only=True)  # fmt: skip
    runtime_check(
        settings,
        """
import json,sys
from tetragon.freecad_native import bootstrap, balcony_shape
App=bootstrap()
spec=json.loads(sys.argv[1])
def parts(spec):
    shape=balcony_shape(spec,0)
    assert shape.isValid()
    metal=[s for s in shape.Solids if s.BoundBox.ZMin>=-1e-6]
    posts=[s for s in metal if abs(s.BoundBox.XLength-40)<1e-6 and abs(s.BoundBox.YLength-40)<1e-6]
    flats=sorted({round(s.BoundBox.ZMin) for s in metal if abs(s.BoundBox.ZLength-10)<1e-6})
    return posts, flats
posts, flats = parts(spec)
# The two front corners and the two ends at the wall; the top rail, the flat under it, the lower flat.
assert len(posts)==4, len(posts)
assert flats==[80, 980, 1090], flats
plain={k:v for k,v in spec.items() if k not in ('upper_flat_mm','corner_posts_only')}
posts, flats = parts(plain)
assert len(posts)==6 and flats==[80, 1090], (len(posts), flats)
""",
        spec.model_dump_json(),
    )


def test_splayed_balcony_follows_the_wall_with_reference_railing_detail(settings):
    from tetragon.models import Balcony

    spec = Balcony(
        id="b",
        storey="ground",
        width_mm=2800,
        projection_mm=1300,
        right_splay_mm=965,
        right_splay_depth_mm=965,
        railing_style="frederiksberg",
        baluster_profile="square",
        post_mm=20,
        handrail_width_mm=70,
        handrail_gap_mm=120,
        soffit_mm=3,
        soffit_fall_percent=1,
    )
    runtime_check(
        settings,
        """
import json,sys
from tetragon.freecad_native import bootstrap, balcony_shape
from tetragon.render_mesh import material_role, railing_segments
App=bootstrap()
spec=json.loads(sys.argv[1])
shape=balcony_shape(spec,0)
solids=shape.Solids
assert shape.isValid() and all(s.isValid() and s.Volume>0 for s in solids)
roles=[material_role(spec,i,len(solids)) for i in range(len(solids))]
# Frame, boards, posts, balusters and soffit stay inside the 45° wall line x - y = 2800, the
# outer side x = 3765 and the facade y = 0; the 50 mm rails and 70 mm handrail, centred 20 mm
# inside the edge, overhang it by 5 and 15 mm, as on rectangular balconies.
def reach(group):
    points=[v.Point for s in group for v in s.Vertexes]
    return max(p.x-p.y for p in points)-2800, max(p.x for p in points)-3765, min(p.y for p in points)
inside=[s for s in solids if not (s.BoundBox.ZMin>0 and s.BoundBox.ZLength<=45+1e-6)]
assert all(v<=1e-6 for v in reach(inside)[:2]) and reach(inside)[2]>=-1e-6
diagonal,side,_=reach(solids)
assert diagonal<=15*2**0.5+1e-6 and side<=15+1e-6
boards=[s for s,r in zip(solids,roles) if r=='deck' and s.BoundBox.ZMax<=1e-6]
rails=[s for s,r in zip(solids,roles) if r=='deck' and s.BoundBox.ZMin>0]
assert len(boards)==10 and boards[-1].BoundBox.XMax>3765-70-1  # front boards reach the splay
assert len(rails)==len(railing_segments(spec))==4
assert all(abs(r.BoundBox.ZMax-1100)<1e-6 for r in rails)
for a,b in zip(rails,rails[1:]):  # mitred joints, including the 135° one, touch without overlap
    assert a.common(b).Volume<1e-6 and a.distToShape(b)[0]<1e-6
metal=[s for s,r in zip(solids,roles) if r=='metal' and s.BoundBox.ZMin>=-1e-6]
tall=[s for s in metal if s.BoundBox.ZMax>1100-45-120+1e-6]
# Only the 20 mm posts bridge the 120 mm gap up to the handrail.
assert tall and all(abs(s.BoundBox.XLength-20)<1e-6 and abs(s.BoundBox.ZMax-1055)<1e-6 for s in tall)
assert any(abs(s.BoundBox.ZMax-(1100-45-120-10))<1e-6 and abs(s.Volume-16*16*s.BoundBox.ZLength)<1e-3 for s in metal)
soffit=solids[-1]
assert roles[-1]=='soffit' and abs(soffit.Volume/soffit.Faces[0].Area)>0
assert max(v.Point.x-v.Point.y for v in soffit.Vertexes)<2800-1
# Cut back along a line (negative splay): valid, and nothing crosses x = 2800 - 700 y / 1300.
cut=balcony_shape(dict(spec,right_splay_mm=-700,right_splay_depth_mm=0),0)
assert cut.isValid() and all(s.isValid() for s in cut.Solids)
assert max(v.Point.x-(2800-700*v.Point.y/1300) for s in cut.Solids if not (s.BoundBox.ZMin>0 and s.BoundBox.ZLength<=45+1e-6) for v in s.Vertexes)<=1e-6
# A cut starting 450 mm out: square side, then the line; valid and inside x >= 1043 (y-450)/850.
late=balcony_shape(dict(spec,right_splay_mm=0,right_splay_depth_mm=0,left_splay_mm=-1043,left_splay_start_mm=450),0)
assert late.isValid() and all(s.isValid() for s in late.Solids)
assert min(v.Point.x-max(0,1043*(v.Point.y-450)/850) for s in late.Solids if not (s.BoundBox.ZMin>0 and s.BoundBox.ZLength<=45+1e-6) for v in s.Vertexes)>=-1e-6
# No railing on the splayed side a wall closes: the front run still reaches the corner, but no
# railing part stands along the diagonal or the short straight side behind the front.
walled=balcony_shape(dict(spec,right_railing=False),0)
assert walled.isValid()
assert not any(s.BoundBox.Center.x>2850 and s.BoundBox.Center.y<1240 for s in walled.Solids if s.BoundBox.ZMin>1)
assert any(s.BoundBox.XMax>3700 for s in walled.Solids if s.BoundBox.ZMin>1)
# With reach the front run, its end post and handrail continue 80 mm past the deck edge.
reached=balcony_shape(dict(spec,right_railing=False,right_railing_reach_mm=80),0)
assert reached.isValid()
assert abs(max(s.BoundBox.XMax for s in reached.Solids if s.BoundBox.ZMin>1)-max(s.BoundBox.XMax for s in walled.Solids if s.BoundBox.ZMin>1)-80)<1e-6
# Without the new fields a rectangular balcony is built exactly as before.
plain={k:v for k,v in spec.items() if k not in ('right_splay_mm','right_splay_depth_mm','baluster_profile','post_mm','handrail_gap_mm')}
same=balcony_shape(plain,0)
legacy=balcony_shape({**plain,'right_splay_mm':0,'right_splay_depth_mm':0,'baluster_profile':'round','post_mm':40,'handrail_gap_mm':0},0)
assert len(same.Solids)==len(legacy.Solids) and abs(same.Volume-legacy.Volume)<1e-6
""",
        spec.model_dump_json(),
    )


def test_room_labels_can_omit_areas_and_keep_names(settings):
    runtime_check(
        settings,
        """
import json,sys
from pathlib import Path
from xml.etree import ElementTree
from tetragon.freecad_native import bootstrap,build_document
from tetragon.architectural_drawings import sheet
App=bootstrap()
p=json.loads(Path(sys.argv[1]).read_text())
p['elements']=[e for e in p['elements'] if e['storey']=='ground' and e['kind'] in ('wall','slab')]
plan=next(d for d in p['drawings'] if d['id']=='plan_ground')
p['drawings']=[]
doc,objects,report=build_document(p)
def texts(drawing):
    svg=sheet(objects,drawing,p)
    return [e.text for e in ElementTree.fromstring(svg).iter() if e.tag.endswith('}text')]
full,named=texts(plan),texts(dict(plan,show_room_areas=False))
assert 'Køkken' in full and 'Køkken' in named
assert any((t or '').endswith('m²') for t in full)
assert not any((t or '').endswith('m²') for t in named)
App.closeDocument(doc.Name)
""",
        Path("examples/presentation-study.json").resolve(),
    )


def test_a_plan_tags_a_door_on_the_side_it_does_not_swing_into(settings, project_data):
    """A door's mark in plan stands beside its wall on the side its leaf doesn't swing into,
    clear of the swing's arc; a window's on the inside. A door swinging in has its mark
    outside, one swinging out has it inside."""
    import re

    project_data["elements"] += [
        {"kind": "door", "id": "door_in", "storey": "ground", "host": "wall",
         "offset_mm": 3200, "width_mm": 900, "height_mm": 2100, "swing": "in"},
        {"kind": "door", "id": "door_out", "storey": "ground", "host": "wall",
         "offset_mm": 4600, "width_mm": 900, "height_mm": 2100, "swing": "out"},
    ]  # fmt: skip
    project_data["drawings"] = [
        dict(id="plan", title="Plan", kind="plan", axis="z", position_mm=1200, scale=50,
             paper="A3", detail="architectural")
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    directory = Path(build(settings, ws, project, ["svg"])["directory"])
    ns = "{http://www.w3.org/2000/svg}"
    root = ElementTree.parse(directory / "plan.svg").getroot()
    tags = {t.text: (float(t.get("x")), float(t.get("y")))
            for t in root.iter(ns + "text") if t.get("class") == "opening-tag"}  # fmt: skip
    swings = [p.get("d") for p in root.iter(ns + "path") if p.get("class") == "door-swing"]
    ys = [[float(v) for v in re.findall(r"[-\d.]+,([-\d.]+)", d)] for d in swings]
    # The wall runs along x at model y 0; each swing lies on one side of it in paper y.
    marks = sorted(k for k in tags if k.startswith("D"))
    assert len(marks) == 2 and len(ys) == 2, (tags, swings)
    window_y = next(y for k, (x, y) in tags.items() if k.startswith("W"))
    for mark, swing in zip(marks, ys, strict=True):
        tag_y = tags[mark][1]
        # The mark is not among the arc's points: it stands on the far side of the wall.
        assert tag_y < min(swing) - 0.5 or tag_y > max(swing) + 0.5, (mark, tag_y, swing)
    # The door that swings in has its mark on the other side from the window's (inside) tag.
    in_y, out_y = tags[marks[0]][1], tags[marks[1]][1]
    # The door swinging in has its mark outside; the one swinging out, inside with the window's.
    assert (in_y - window_y) * (out_y - window_y) < 0 or abs(out_y - window_y) < 1, (in_y, out_y)


def test_a_window_over_a_bath_is_tagged_outside_its_wall(settings, project_data):
    """A window's mark in plan stands inside its wall, unless that spot lies on a fixture (a
    bath under the window): then it stands outside, off the fixture's lines."""
    project_data["elements"] += [
        {"kind": "window", "id": "bath_window", "storey": "ground", "host": "wall",
         "offset_mm": 3800, "width_mm": 1200, "height_mm": 1500, "sill_mm": 900},
        {"kind": "fixture", "id": "bath", "storey": "ground", "fixture_type": "bath",
         "position": [4400, 500], "rotation_deg": 180},
    ]  # fmt: skip
    project_data["drawings"] = [
        dict(id="plan", title="Plan", kind="plan", axis="z", position_mm=1200, scale=50,
             paper="A3", detail="architectural")
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    directory = Path(build(settings, ws, project, ["svg"])["directory"])
    ns = "{http://www.w3.org/2000/svg}"
    root = ElementTree.parse(directory / "plan.svg").getroot()
    tags = sorted((float(t.get("x")), float(t.get("y"))) for t in root.iter(ns + "text")
                  if t.get("class") == "opening-tag" and (t.text or "").startswith("W"))  # fmt: skip
    assert len(tags) == 2, tags
    (_, plain_y), (_, bath_y) = tags  # by paper x: the plain window, then the bath's
    # Each 8 paper mm off the wall's centre line (150 mm half thickness + 5 mm at 1:50), on
    # opposite sides: the plain window's inside, the bath window's outside.
    assert abs(plain_y - bath_y) > 12, (plain_y, bath_y)


def test_a_plan_draws_a_window_above_its_cut_dashed(settings, project_data):
    """A window whose sill is above the plan's cut (a bathroom's high window) shows where the
    cut wall has it: its jambs and its glass line, dashed, as overhead. One the cut passes
    through is cut as before, with no overhead lines."""
    project_data["elements"].append(
        {"kind": "window", "id": "high", "storey": "ground", "host": "wall",
         "offset_mm": 3800, "width_mm": 600, "height_mm": 900, "sill_mm": 1500}
    )  # fmt: skip
    project_data["drawings"] = [
        dict(id="plan", title="Plan", kind="plan", axis="z", position_mm=1200, scale=50,
             paper="A3", detail="architectural")
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    directory = Path(build(settings, ws, project, ["svg"])["directory"])
    root = ElementTree.parse(directory / "plan.svg").getroot()
    above = [p for p in root.iter("{http://www.w3.org/2000/svg}path")
             if p.get("class") == "opening-above"]  # fmt: skip
    assert [p.get("data-element") for p in above] == ["high"], above
    assert above[0].get("d").count("M") == 3  # two jambs and the glass line


def test_an_associative_dimension_follows_the_window_it_measures(settings, project_data):
    """A dimension referencing a wall's start and a window's edges is drawn where the window
    is now: widened and moved after the dimension was placed, the sheet measures 1500 and
    1400, not the stored 1000 and 1200."""
    project_data["elements"][1].update(offset_mm=1500, width_mm=1400)  # moved after placing
    dimension = {
        "id": "d", "kind": "dimension", "space": "model",
        "points": [[0, -1500, 0], [1000, -1500, 0], [2200, -1500, 0]],
        "references": [{"element_id": "wall", "anchor": "start"},
                       {"element_id": "window", "anchor": "left"},
                       {"element_id": "window", "anchor": "right"}],
    }  # fmt: skip
    project_data["drawings"] = [
        dict(id="plan", title="Plan", kind="plan", axis="z", position_mm=1200, scale=50,
             paper="A3", detail="architectural", annotations=[dimension])
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    directory = Path(build(settings, ws, project, ["svg"])["directory"])
    texts = [t.text for t in ElementTree.parse(directory / "plan.svg").getroot().iter()
             if t.tag.endswith("}text") and t.text]  # fmt: skip
    assert "1500" in texts and "1400" in texts and "1000" not in texts, texts


def test_a_tag_prints_its_windows_size_as_it_is_now(settings, project_data):
    """A tag hosted on a window draws on the sheet as the window's width × height now: the
    window widened after tagging reads 1600, at its new middle."""
    project_data["elements"][1]["width_mm"] = 1600  # widened after it was tagged
    tag = {"id": "t", "kind": "tag", "space": "model", "element_id": "window",
           "tag_label": "width_height", "offset_mm": [0, 600], "points": [[1600, 600, 0]]}  # fmt: skip
    project_data["drawings"] = [
        dict(id="plan", title="Plan", kind="plan", axis="z", position_mm=1200, scale=50,
             paper="A3", detail="architectural", annotations=[tag])
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    directory = Path(build(settings, ws, project, ["svg"])["directory"])
    texts = [t.text for t in ElementTree.parse(directory / "plan.svg").getroot().iter()
             if t.tag.endswith("}text") and t.text]  # fmt: skip
    assert "1600 × 1500" in texts, texts


def test_a_views_filters_hide_what_they_match_on_its_sheet(settings, project_data):
    """Revit's view filters: a plan with a filter "windows narrower than 1500" not visible
    draws no W01 tag for its 1200 window; a filter matching nothing leaves it; a plain plan
    tags it."""
    plain = dict(id="plain", title="Plain", kind="plan", axis="z", position_mm=1200, scale=50,
                 paper="A3", detail="architectural")  # fmt: skip
    project_data["view_filters"] = [
        {"id": "narrow", "name": "Narrow windows", "categories": ["window"],
         "rules": [{"parameter": "width_mm", "operator": "less", "value": 1500}]},
        {"id": "wide", "name": "Wide windows", "categories": ["window"],
         "rules": [{"parameter": "width_mm", "operator": "greater", "value": 5000}]},
    ]  # fmt: skip
    project_data["drawings"] = [
        plain,
        {**plain, "id": "narrow_off", "title": "Narrow off",
         "filters": [{"filter": "narrow", "visible": False}]},
        {**plain, "id": "wide_off", "title": "Wide off",
         "filters": [{"filter": "wide", "visible": False}]},
    ]  # fmt: skip
    window = next(e for e in project_data["elements"] if e["kind"] == "window")
    assert window["width_mm"] < 1500
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    directory = Path(build(settings, ws, project, ["svg"])["directory"])

    def texts(name):
        root = ElementTree.parse(directory / f"{name}.svg").getroot()
        return [t.text for t in root.iter() if t.tag.endswith("}text") and t.text]

    assert "W01" in texts("plain")
    assert "W01" not in texts("narrow_off")
    assert "W01" in texts("wide_off")


def test_a_views_visibility_graphics_hide_and_halftone_on_its_sheet(settings, project_data):
    """Revit's Visibility/Graphics saved with the view: a plan hiding Windows draws no window
    and no window tag, and draws its halftone Walls in the halftone layer; the same plan
    without it tags the window W01."""
    plain = dict(id="plain", title="Plain", kind="plan", axis="z", position_mm=1200, scale=50,
                 paper="A3", detail="architectural")  # fmt: skip
    project_data["drawings"] = [
        plain,
        {**plain, "id": "vg", "title": "VG", "hidden_categories": ["window"],
         "halftone_categories": ["wall"]},
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    directory = Path(build(settings, ws, project, ["svg"])["directory"])

    def read(name):
        root = ElementTree.parse(directory / f"{name}.svg").getroot()
        texts = [t.text for t in root.iter() if t.tag.endswith("}text") and t.text]
        groups = [g.get("class") for g in root.iter() if g.tag.endswith("}g")]
        return texts, groups

    texts, groups = read("plain")
    assert "W01" in texts, texts
    texts, groups = read("vg")
    assert "W01" not in texts, texts
    assert "phase-existing" in groups, groups  # the walls, halftone


def test_an_oblique_elevation_draws_a_turned_building_as_a_square_one(settings, project_data):
    """Revit's elevation at an angle (tetragon.oblique): the test building turned 30° and an
    elevation turned 30° with it print the same sheet texts (tags, levels, dimensions) as the
    building square to the axes in a square elevation; a section across it likewise."""
    from tetragon.placing import rotated_all

    elevation = dict(id="south", title="South", kind="elevation", axis="y", direction=-1,
                     position_mm=-5000, scale=50, paper="A3", detail="architectural")  # fmt: skip

    def texts(data, drawing, name):
        data = {**data, "id": name, "drawings": [drawing]}
        project = Project.model_validate(data)
        ws = Workspace(settings.workspace)
        ws.save(project)
        directory = Path(build(settings, ws, project, ["svg"])["directory"])
        root = ElementTree.parse(directory / "south.svg").getroot()
        return sorted(t.text for t in root.iter() if t.tag.endswith("}text") and t.text)

    ids = [e["id"] for e in project_data["elements"]]
    turned = {**project_data, "elements": rotated_all(project_data["elements"], ids, (0, 0), 30)}
    # A section across the wall (looking -x at x 3000) too: its cut.
    section = {**elevation, "kind": "section", "axis": "x", "direction": 1, "position_mm": 3000}
    for n, drawing in enumerate((elevation, section)):
        square = texts(project_data, drawing, f"square{n}")
        oblique = texts(turned, {**drawing, "angle_deg": 30}, f"oblique{n}")
        assert square and oblique == square, (drawing["kind"], square, oblique)
    assert "W01" in texts(project_data, elevation, "tagged"), "the facade's window is tagged"


def test_a_plan_turned_on_its_sheet_draws_a_turned_building_as_a_square_one(settings, project_data):
    """A plan turned on its sheet (Drawing.rotation_deg, drawn as tetragon.oblique draws a
    turned view): the test building turned 90° (and 180°) in a plan turned with it prints the
    same sheet texts (tags, dimensions, levels) as the square building in a plain plan."""
    from tetragon.placing import rotated_all

    plan = dict(id="plan", title="Plan", kind="plan", axis="z", position_mm=1200, scale=50,
                paper="A3", detail="architectural")  # fmt: skip

    def texts(data, drawing, name):
        data = {**data, "id": name, "drawings": [drawing]}
        project = Project.model_validate(data)
        ws = Workspace(settings.workspace)
        ws.save(project)
        directory = Path(build(settings, ws, project, ["svg"])["directory"])
        root = ElementTree.parse(directory / "plan.svg").getroot()
        return sorted(t.text for t in root.iter() if t.tag.endswith("}text") and t.text)

    square = texts(project_data, plan, "square")
    ids = [e["id"] for e in project_data["elements"]]
    for turn in (90, 180):
        turned = {**project_data,
                  "elements": rotated_all(project_data["elements"], ids, (0, 0), turn)}  # fmt: skip
        assert texts(turned, {**plan, "rotation_deg": turn}, f"turned{turn}") == square, turn
    assert square


def test_a_curved_wall_builds_its_arc_with_a_flat_window_cut_through_it(settings, tmp_path):
    """Revit's curved wall (tetragon.wall_arcs): a half-circle wall of radius 3000 builds as
    the band between its two arcs, a flat window set on the tangent at its middle cut clean
    through it; its plan cuts the curve. The wall's volume is its arc's area less the hole."""
    project = {
        "id": "arc", "name": "Arc", "storeys": [
            {"id": "g", "name": "Ground", "elevation_mm": 0, "height_mm": 3000}],
        "elements": [
            {"kind": "wall", "id": "c", "storey": "g", "start": [0, 0], "end": [6000, 0],
             "arc_mm": -3000, "thickness_mm": 300, "height_mm": 3000},
            {"kind": "window", "id": "w", "storey": "g", "host": "c", "offset_mm": 4112,
             "width_mm": 1000, "height_mm": 1200, "sill_mm": 900},
        ],
        "drawings": [{"id": "plan", "title": "Plan", "kind": "plan", "axis": "z",
                      "position_mm": 1200, "detail": "architectural", "scale": 50}],
    }  # fmt: skip
    data = tmp_path / "arc.json"
    data.write_text(Project.model_validate(project).model_dump_json())
    runtime_check(
        settings,
        """
import json,math,sys
from pathlib import Path
from tetragon.freecad_native import bootstrap,build_document
from tetragon.architectural_drawings import sheet
App=bootstrap()
p=json.loads(Path(sys.argv[1]).read_text())
doc,objects,report=build_document(p)
wall,window=objects['c'].Shape,objects['w'].Shape
assert wall.isValid() and window.isValid()
band=math.pi/2*(3150**2-2850**2)*3000  # a half annulus, 3000 high
assert band-1000*1200*330<wall.Volume<band-1000*1200*290,(wall.Volume,band)
# The window stands where the arc is at its middle: 4612 along, centre (3000, 0), r 3000.
c=window.BoundBox.Center
a=math.pi-4612/3000
assert abs(math.hypot(c.x-3000,c.y)-3000)<200 and abs(math.atan2(-c.y,c.x-3000)-a)<0.05,(c,a)
svg=sheet(objects,p['drawings'][0],p)
assert 'class="cut"' in svg and 'data-element="joined-walls"' in svg  # the curve, cut
assert 'class="opening-tag"' in svg  # and its window tagged
App.closeDocument(doc.Name)
""",
        data,
    )


def test_a_curved_wall_exports_to_ifc_with_its_window_voided(settings, project_data):
    """A curved wall and its window build and export to IFC as a straight one does: one
    IfcWall, its window filling a void through the arc's bulge, the file valid."""
    wall = project_data["elements"][0]
    project_data["elements"][0] = {**wall, "arc_mm": -1500}
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd", "svg", "ifc"])
    text = (Path(result["directory"]) / "building.ifc").read_text()
    assert text.count("IFCWALL(") == 1 and "IFCWINDOW(" in text
    assert "IFCRELVOIDSELEMENT(" in text and "IFCRELFILLSELEMENT(" in text
    runtime_check(
        settings,
        """
import sys
from tetragon.freecad_native import bootstrap
bootstrap()
import ifcopenshell, ifcopenshell.validate
model = ifcopenshell.open(sys.argv[1])
logger = ifcopenshell.validate.json_logger()
ifcopenshell.validate.validate(model, logger)
assert not logger.statements, logger.statements
""",
        Path(result["directory"]) / "building.ifc",
    )


def test_a_curved_wall_mitres_to_the_straight_walls_it_shares_ends_with(settings):
    """Revit's curved wall joins: a 4000 arc bulging 800 between two straight 300 walls meets
    each in one mitre line, its tangent at the end standing in for it (wall_arcs.tangent_proxy):
    at 1500 up, both corners of its section's end are the straight wall's, outer face to outer
    face and inner to inner, with nothing between them, for either bulge."""
    runtime_check(
        settings,
        """
from tetragon.models import Project
from tetragon.freecad_native import bootstrap, build_document
App = bootstrap()
for bulge in (800, -800):
    walls = [dict(id='arc', kind='wall', storey='g', start=[0, 0], end=[4000, 0], arc_mm=bulge,
                  height_mm=3000, thickness_mm=300, role='exterior'),
             dict(id='east', kind='wall', storey='g', start=[4000, 0], end=[4000, -3000],
                  height_mm=3000, thickness_mm=300, role='exterior'),
             dict(id='west', kind='wall', storey='g', start=[0, -3000], end=[0, 0],
                  height_mm=3000, thickness_mm=300, role='exterior')]
    p = Project.model_validate(dict(id='a', name='A', elements=walls, storeys=[
        dict(id='g', name='G', elevation_mm=0, height_mm=3000)])).model_dump(mode='json')
    doc, objs, _ = build_document(p)
    def corners(k):
        return [(v.X, v.Y) for w in objs[k].Shape.slice(App.Vector(0, 0, 1), 1500)
                for v in w.Vertexes]
    arc = corners('arc')
    for k in ('east', 'west'):
        assert objs[k].Shape.common(objs['arc'].Shape).Volume < 1, (bulge, k)
        near = [c for c in corners(k) if abs(c[1]) < 400]  # its end at the arc
        shared = [c for c in near if any(abs(c[0] - a[0]) < 1 and abs(c[1] - a[1]) < 1 for a in arc)]
        assert len(shared) == 2, (bulge, k, near, arc)
    App.closeDocument(doc.Name)
""",
    )


def test_two_curved_walls_mitre_on_their_own_faces(settings):
    """Two curved walls sharing an end mitre on the line through where their face arcs cross
    (wall_arcs.circle_circle), not their tangents': at 1500 up, both corners of each one's
    section at the joint are the other's, with nothing between them, bulging out or in (an
    inward pair meeting under 45° is an acute junction, refused as straight walls' are)."""
    runtime_check(
        settings,
        """
from tetragon.models import Project
from tetragon.freecad_native import bootstrap, build_document
App = bootstrap()
for bulge in (800, -300):
    walls = [dict(id='a', kind='wall', storey='g', start=[0, 0], end=[4000, 0], arc_mm=bulge,
                  height_mm=3000, thickness_mm=300, role='exterior'),
             dict(id='b', kind='wall', storey='g', start=[4000, 0], end=[4000, -4000],
                  arc_mm=bulge, height_mm=3000, thickness_mm=300, role='exterior')]
    p = Project.model_validate(dict(id='c', name='C', elements=walls, storeys=[
        dict(id='g', name='G', elevation_mm=0, height_mm=3000)])).model_dump(mode='json')
    doc, objs, _ = build_document(p)
    def corners(k):
        return [(v.X, v.Y) for w in objs[k].Shape.slice(App.Vector(0, 0, 1), 1500)
                for v in w.Vertexes if abs(v.X - 4000) < 500 and abs(v.Y) < 500]
    a, b = corners('a'), corners('b')
    shared = [c for c in a if any(abs(c[0] - d[0]) < 1 and abs(c[1] - d[1]) < 1 for d in b)]
    assert len(shared) == 2, (bulge, a, b)
    assert objs['a'].Shape.common(objs['b'].Shape).Volume < 1, bulge
    App.closeDocument(doc.Name)
""",
    )


def test_a_wall_opening_cuts_its_hole_straight_or_curved(settings):
    """Revit's Wall Opening (models.WallCut): a 1200 x 2100 hole from the floor through a
    straight 300 wall takes exactly its volume out and splits the wall's plan cut in two; one
    in a curved wall builds valid, its volume less than the wall's."""
    runtime_check(
        settings,
        """
from tetragon.models import Project
from tetragon.freecad_native import bootstrap, build_document
App = bootstrap()
cut = {'offset_mm': 2000, 'width_mm': 1200, 'sill_mm': 0, 'height_mm': 2100}
walls = [dict(id='plain', kind='wall', storey='g', start=[0, 0], end=[6000, 0], height_mm=3000,
              thickness_mm=300),
         dict(id='cut', kind='wall', storey='g', start=[0, 5000], end=[6000, 5000],
              height_mm=3000, thickness_mm=300, cuts=[cut]),
         dict(id='arc', kind='wall', storey='g', start=[0, 10000], end=[6000, 10000],
              arc_mm=1500, height_mm=3000, thickness_mm=300, cuts=[cut]),
         dict(id='arc0', kind='wall', storey='g', start=[0, 15000], end=[6000, 15000],
              arc_mm=1500, height_mm=3000, thickness_mm=300)]
p = Project.model_validate(dict(id='o', name='O', elements=walls, storeys=[
    dict(id='g', name='G', elevation_mm=0, height_mm=3000)])).model_dump(mode='json')
doc, objs, _ = build_document(p)
plain, holed = objs['plain'].Shape, objs['cut'].Shape
assert holed.isValid() and abs(plain.Volume - holed.Volume - 1200 * 300 * 2100) < 1, (
    plain.Volume - holed.Volume)
assert len(holed.slice(App.Vector(0, 0, 1), 1200)) == 2  # its plan cut, in two
assert abs(len(holed.slice(App.Vector(0, 0, 1), 2500)) - 1) == 0  # above the hole, whole
arc, arc0 = objs['arc'].Shape, objs['arc0'].Shape
assert arc.isValid() and arc0.Volume - arc.Volume > 1200 * 300 * 2100 * 0.95
""",
    )


def test_a_wall_reveal_grooves_its_face_through_a_mitred_corner(settings):
    """Revit's Wall Reveal (models.WallReveal): a 25 x 15 groove at 1000 along the exterior
    faces of two walls mitred at a corner takes its volume out of each, and runs on round the
    corner (the groove cuts each wall's mitred end)."""
    runtime_check(
        settings,
        """
from tetragon.models import Project
from tetragon.freecad_native import bootstrap, build_document
App = bootstrap()
import Part
def walls(reveal):
    r = [{'z_mm': 1000, 'height_mm': 25, 'depth_mm': 15}] if reveal else []
    return [dict(id='a', kind='wall', storey='g', start=[0, 0], end=[6000, 0], height_mm=3000,
                 thickness_mm=300, role='exterior', reveals=r),
            dict(id='b', kind='wall', storey='g', start=[6000, 0], end=[6000, 4000],
                 height_mm=3000, thickness_mm=300, role='exterior', reveals=r)]
volumes = []
for reveal in (False, True):
    p = Project.model_validate(dict(id='r', name='R', elements=walls(reveal), storeys=[
        dict(id='g', name='G', elevation_mm=0, height_mm=3000)])).model_dump(mode='json')
    doc, objs, _ = build_document(p)
    volumes.append({k: objs[k].Shape.Volume for k in 'ab'})
    if reveal:
        a = objs['a'].Shape
        assert a.isValid()
        # The exterior face (local -y, y = -150) has the groove at 1000..1025, 15 deep.
        probe = Part.makeBox(100, 10, 10, App.Vector(3000, -150, 1007))
        assert a.common(probe).Volume < 1e-6, a.common(probe).Volume  # in the groove
        probe = Part.makeBox(100, 10, 10, App.Vector(3000, -140, 1050))
        assert a.common(probe).Volume > 0  # above it, wall
    App.closeDocument(doc.Name)
for k in 'ab':
    lost = volumes[0][k] - volumes[1][k]
    assert lost > 25 * 15 * 3800, (k, lost)  # at least its own face's run, corner included
""",
    )


def test_vertical_and_profiled_reveals_take_their_grooves_out_of_the_wall(settings):
    """Revit's Vertical Reveal and reveal profiles (models.WallReveal): a 30 x 15 groove up a
    3000 high wall at 2000 along it takes its profile's area times the wall's height: a
    rectangle's, a V's half and a round one's half ellipse."""
    runtime_check(
        settings,
        """
import math
from tetragon.models import Project
from tetragon.freecad_native import bootstrap, build_document
App = bootstrap()
import Part
def volume(reveals):
    wall = dict(id='a', kind='wall', storey='g', start=[0, 0], end=[6000, 0], height_mm=3000,
                thickness_mm=300, reveals=reveals)
    p = Project.model_validate(dict(id='r', name='R', elements=[wall], storeys=[
        dict(id='g', name='G', elevation_mm=0, height_mm=3000)])).model_dump(mode='json')
    doc, objs, _ = build_document(p)
    shape = objs['a'].Shape
    assert shape.isValid()
    result = shape.Volume
    if reveals and reveals[0]['profile'] == 'rectangular':
        probe = Part.makeBox(10, 10, 10, App.Vector(2010, -150, 1500))
        assert shape.common(probe).Volume < 1e-6  # in the groove
        probe = Part.makeBox(10, 10, 10, App.Vector(2050, -150, 1500))
        assert shape.common(probe).Volume > 0  # beside it, wall
    App.closeDocument(doc.Name)
    return result
whole = volume([])
areas = {'rectangular': 30 * 15, 'v': 30 * 15 / 2, 'round': math.pi * 15 * 15 / 2}
for profile, area in areas.items():
    reveal = dict(z_mm=0, height_mm=30, depth_mm=15, direction='vertical', offset_mm=2000,
                  profile=profile)
    lost = whole - volume([reveal])
    assert abs(lost - area * 3000) < area * 3000 * 0.02, (profile, lost, area * 3000)
""",
    )


def test_join_geometry_cuts_the_second_where_they_meet(settings):
    """Revit's Join Geometry (tetragon.model_joins): a 300 x 300 column joined to a 200 thick
    floor it stands through takes its cross-section times the floor's thickness out of the
    floor; switched, the floor takes it out of the column instead."""
    runtime_check(
        settings,
        """
from tetragon import model_joins
from tetragon.models import Project
from tetragon.freecad_native import bootstrap, build_document
App = bootstrap()
slab = {'kind': 'slab', 'id': 'f', 'storey': 'g', 'thickness_mm': 200, 'base_mm': 1000,
        'outline': [[0, 0], [4000, 0], [4000, 4000], [0, 4000]]}
column = {'kind': 'column', 'id': 'c', 'storey': 'g', 'position': [2000, 2000]}
base = {'id': 'j', 'name': 'J', 'storeys': [dict(id='g', name='G', elevation_mm=0,
                                                  height_mm=3000)]}
def volumes(elements):
    p = Project.model_validate({**base, 'elements': elements}).model_dump(mode='json')
    doc, objs, _ = build_document(p)
    assert all(objs[k].Shape.isValid() for k in 'fc')
    out = {k: objs[k].Shape.Volume for k in 'fc'}
    App.closeDocument(doc.Name)
    return out
plain = volumes([slab, column])
(cut_floor,) = model_joins.joined([slab, column], 'c', 'f')
joined = volumes([cut_floor, column])
overlap = 300 * 300 * 200
assert abs(plain['f'] - joined['f'] - overlap) < 1, (plain, joined)
assert abs(plain['c'] - joined['c']) < 1
records = {r['id']: r for r in model_joins.switched([cut_floor, column], 'c', 'f')}
switched = volumes([records['f'], records['c']])
assert abs(plain['c'] - switched['c'] - overlap) < 1 and abs(plain['f'] - switched['f']) < 1
""",
    )


def test_model_text_builds_its_letters_standing_or_lying(settings):
    """Revit's Model Text (models.ModelText): "12A" 400 high stands on its baseline 2200 up,
    its letters 20 deep in front of local y = 0, their holes kept (an A's), centred about its
    position; lying, it reads in plan 20 thick."""
    runtime_check(
        settings,
        """
from tetragon import placing
from tetragon.models import Project
from tetragon.freecad_native import bootstrap, build_document
App = bootstrap()
base = {'id': 't', 'name': 'T', 'storeys': [dict(id='g', name='G', elevation_mm=0,
                                                  height_mm=3000)], 'elements': []}
stand = placing.model_text(base, 'g', (1000, 0), '12A', 400, base_mm=2200, align='center')
lie = {**placing.model_text(base, 'g', (0, 5000), '12A', 400, orientation='horizontal'),
       'id': 'model_text_2'}
p = Project.model_validate({**base, 'elements': [stand, lie]}).model_dump(mode='json')
doc, objs, _ = build_document(p)
shape = objs['model_text_1'].Shape
assert shape.isValid() and len(shape.Solids) >= 3, len(shape.Solids)
box = shape.BoundBox
assert abs(box.YMin + 20) < 0.01 and abs(box.YMax) < 0.01, box
assert 2200 - 1 < box.ZMin < 2200 + 40 and 2200 + 250 < box.ZMax < 2200 + 450, box
assert abs((box.XMin + box.XMax) / 2 - 1000) < 1, box
holes = sum(len(f.Wires) - 1 for s in shape.Solids for f in s.Faces if abs(f.normalAt(0, 0).y) > 0.99)
assert holes >= 2, holes  # the A's counter, front and back
flat = objs['model_text_2'].Shape.BoundBox
assert abs(flat.ZMin) < 0.01 and abs(flat.ZMax - 20) < 0.01 and flat.XMin >= -1, flat
""",
    )


def test_model_text_on_a_facade_builds_prints_and_exports(settings, project_data):
    """Model Text on the test building's exterior face (a house number) goes through a whole
    build: its elevation sheet prints, the IFC holds it as a building element proxy, and the
    render mesh takes it."""
    from tetragon import placing

    number = placing.model_text(project_data, "ground", (3000, -150), "12A", 400,
                                base_mm=2300, align="center")  # fmt: skip
    elevation = dict(id="south", title="South", kind="elevation", axis="y", direction=-1,
                     position_mm=-5000, scale=50, paper="A3", detail="architectural")  # fmt: skip
    data = {**project_data, "id": "number", "elements": [*project_data["elements"], number],
            "drawings": [elevation]}  # fmt: skip
    project = Project.model_validate(data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd", "svg", "ifc", "mesh"])
    directory = Path(result["directory"])
    assert (directory / "south.svg").stat().st_size > 0
    ifc = next(directory.glob("*.ifc")).read_text(errors="ignore")
    assert "IFCBUILDINGELEMENTPROXY" in ifc.upper() and "model_text_1" in ifc


def test_a_toposurface_builds_its_ground_and_a_site_plan_draws_its_contours(settings, project_data):
    """Revit's Toposurface (models.Toposurface): a hill of five points builds as one valid
    solid, its top through its points, its bottom 800 below its lowest; its volume the
    triangulated top's prism down to it. The building's site plan draws its contours, and the
    IFC and render mesh take it."""
    from tetragon import placing, topography

    hill = [(-4000, -4000, -300), (10000, -4000, -100), (10000, 4000, 600), (-4000, 4000, 300),
            (3000, 0, 900)]  # fmt: skip
    ground = placing.toposurface(project_data, "ground", hill, depth_mm=800)
    site = dict(id="site", title="Site", kind="site", axis="z", position_mm=20000, scale=200,
                paper="A3", detail="architectural")  # fmt: skip
    data = {**project_data, "id": "topo", "elements": [*project_data["elements"], ground],
            "drawings": [site]}  # fmt: skip
    project = Project.model_validate(data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd", "svg", "ifc", "mesh"])
    directory = Path(result["directory"])
    svg = (directory / "site.svg").read_text()
    lines = topography.contours(hill, topography.triangles(hill), 500)
    assert svg.count('<path class="contour') == len(lines) > 0
    assert "toposurface_1" in next(directory.glob("*.ifc")).read_text(errors="ignore")
    # Its render mesh is the site's ground: grass, its lowest surveyed point where the render's
    # flat ground goes under it.
    meshes = json.loads((directory / "render-mesh.json").read_text())["meshes"]
    ground = [m for m in meshes if m["element_id"] == "toposurface_1"]
    assert [m["role"] for m in ground] == ["lawn"] and ground[0]["terrain_low_m"] == -0.3
    runtime_check(
        settings,
        f"""
from tetragon.freecad_native import bootstrap
App = bootstrap()
doc = App.openDocument({str(next(directory.glob("*.FCStd")))!r})
obj = next(o for o in doc.Objects if getattr(o, 'TetragonId', '') == 'toposurface_1')
shape = obj.Shape
assert shape.isValid() and len(shape.Solids) == 1, shape
box = shape.BoundBox
assert abs(box.ZMax - 900) < 0.5 and abs(box.ZMin - (-300 - 800)) < 0.5, box
""",
    )


def test_dependent_sheets_print_their_matchline_and_where_the_other_part_is(settings, project_data):
    """Revit's Matchlines (tetragon.matchlines): the test building's plan split into a west and
    an east dependent meeting at x 3000; each dependent's sheet prints MATCH LINE and SEE the
    other's sheet number."""
    from tetragon import matchlines, scope_boxes

    plan = dict(id="plan", title="Ground", kind="plan", axis="z", position_mm=1200, scale=50,
                paper="A3", detail="architectural")  # fmt: skip
    data = {**project_data, "id": "parts", "drawings": [plan]}
    west = {**scope_boxes.dependent_duplicated(data, "plan"), "crop_view": True,
            "crop_region_mm": [-1000, -2000, 3200, 2000], "sheet_number": "A-101"}  # fmt: skip
    data["drawings"].append(west)
    east = {**scope_boxes.dependent_duplicated(data, "plan"), "crop_view": True,
            "crop_region_mm": [2800, -2000, 7000, 2000], "sheet_number": "A-102"}  # fmt: skip
    data["drawings"].append(east)
    parent, _ = matchlines.placed(data, "plan")
    data["drawings"][0] = parent
    for view in (west, east):  # the dependents show the parent's matchline
        view["annotations"] = parent["annotations"]
    project = Project.model_validate(data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    directory = Path(build(settings, ws, project, ["svg"])["directory"])
    for view, other in ((west, "A-102"), (east, "A-101")):
        svg = (directory / f"{view['id']}.svg").read_text()
        assert "MATCH LINE" in svg and f"SEE {other}" in svg, view["id"]


def test_paint_lies_on_its_walls_face_round_its_openings_and_splits_to_its_region(
    settings, project_data
):
    """Revit's Paint and Split Face (models.Paint): white render over the test wall's whole
    exterior face is its face less its window, 2 mm thick in front of it (local -y); a split
    plinth 600 high is its region's area, 2 mm; interior paint lies on the other side. The
    elevation builds, and the render mesh takes the paint by its material."""
    from tetragon import placing

    whole = placing.painted(project_data, "wall", material="White render", display_color="#f2efe8")
    data = {**project_data, "elements": [*project_data["elements"], whole]}
    plinth = placing.painted(data, "wall", material="Dark grey paint", region_mm=(0, 0, 6000, 600))
    data = {**data, "elements": [*data["elements"], plinth]}
    inside = placing.painted(data, "wall", "interior", "Painted render")
    data = {**data, "id": "painted", "elements": [*data["elements"], inside],
            "drawings": [dict(id="south", title="South", kind="elevation", axis="y", direction=-1,
                              position_mm=-5000, scale=50, paper="A3",
                              detail="architectural")]}  # fmt: skip
    project = Project.model_validate(data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd", "svg", "mesh"])
    directory = Path(result["directory"])
    assert (directory / "south.svg").stat().st_size > 0
    meshes = json.loads((directory / "render-mesh.json").read_text())["meshes"]
    roles = {m["element_id"]: m["role"] for m in meshes if m["element_id"].startswith("paint")}
    assert roles == {"paint_1": "plaster", "paint_2": "plaster", "paint_3": "plaster"}
    runtime_check(
        settings,
        f"""
from tetragon.freecad_native import bootstrap
App = bootstrap()
doc = App.openDocument({str(next(directory.glob("*.FCStd")))!r})
objs = {{getattr(o, 'TetragonId', ''): o for o in doc.Objects}}
face = 6000 * 3000 - 1200 * 1500
whole, plinth, inside = (objs[k].Shape for k in ('paint_1', 'paint_2', 'paint_3'))
assert all(s.isValid() for s in (whole, plinth, inside))
assert abs(whole.Volume - face * 2) < face * 2 * 0.01, (whole.Volume, face * 2)
assert abs(plinth.Volume - 6000 * 600 * 3) < 1, plinth.Volume  # a region stands 1 mm proud
box, wall = whole.BoundBox, objs['wall'].Shape.BoundBox
assert abs(box.YMax - wall.YMin) < 0.01 and abs(box.YMin - (wall.YMin - 2)) < 0.01, box
inner = inside.BoundBox
assert abs(inner.YMin - wall.YMax) < 0.01 and abs(inner.YMax - (wall.YMax + 2)) < 0.01, inner
""",
    )


def test_paint_lies_on_a_floors_top_a_roofs_slopes_and_a_ceilings_soffit(settings):
    """Revit's Paint beyond walls (models.Paint): on a two-layer floor's top only the top layer's
    face is painted (the face between its layers is no face to paint); on a gable roof's top
    both slopes, each 2 mm along its own normal; on a ceiling its soffit."""
    runtime_check(
        settings,
        """
from tetragon import placing
from tetragon.models import Project
from tetragon.freecad_native import bootstrap, build_document
App = bootstrap()
storeys = [dict(id='g', name='G', elevation_mm=0, height_mm=3000)]
slab = {'id': 'f', 'kind': 'slab', 'storey': 'g', 'thickness_mm': 200, 'base_mm': 0,
        'outline': [[0, 0], [6000, 0], [6000, 4000], [0, 4000]],
        'layers': [{'material': 'Concrete', 'thickness_mm': 150},
                   {'material': 'Oak floor', 'thickness_mm': 50}]}
roof = {'kind': 'roof', 'id': 'r', 'storey': 'g', 'origin': [10000, 0], 'length_mm': 6000,
        'width_mm': 4000, 'eaves_mm': 3000, 'pitch_deg': 35, 'overhang_mm': 0}
ceiling = {'id': 'c', 'kind': 'ceiling', 'storey': 'g', 'height_mm': 2600,
           'outline': [[0, 0], [6000, 0], [6000, 4000], [0, 4000]]}
data = {'id': 'paint', 'name': 'P', 'storeys': storeys, 'elements': [slab, roof, ceiling]}
for host, face in (('f', 'top'), ('r', 'top'), ('c', 'bottom')):
    data['elements'].append(placing.painted(data, host, face, 'Timber cladding'))
p = Project.model_validate(data).model_dump(mode='json')
doc, objs, _ = build_document(p)
floor, slopes, soffit = (objs[f'paint_{i}'].Shape for i in (1, 2, 3))
assert all(s.isValid() for s in (floor, slopes, soffit))
assert abs(floor.Volume - 6000 * 4000 * 2) < 1, floor.Volume
assert abs(floor.BoundBox.ZMin - 200) < 0.01 and abs(floor.BoundBox.ZMax - 202) < 0.01
top = sum(f.Area for f in objs['r'].Shape.Faces if f.normalAt(0, 0).z > 0.2)
assert abs(slopes.Volume - top * 2) < top * 2 * 0.01, (slopes.Volume, top * 2)
assert len(slopes.Solids) == 2
under = objs['c'].Shape.BoundBox.ZMin
assert abs(soffit.Volume - 6000 * 4000 * 2) < 1 and abs(soffit.BoundBox.ZMax - under) < 0.01
""",
    )


def test_a_split_face_paints_its_outline_on_a_floor_a_roofs_slopes_and_a_soffit(settings):
    """Revit's Split Face beyond walls (models.Paint.outline_mm): a plan outline paints the part
    of a floor's top, a roof's slopes (its area up the slope) and a ceiling's soffit it lies
    over, 3 mm deep (a split part 1 mm over the whole face's paint); an outline off the face
    fails the build, named."""
    runtime_check(
        settings,
        """
import math
from tetragon import placing
from tetragon.models import Project
from tetragon.freecad_native import bootstrap, build_document
App = bootstrap()
storeys = [dict(id='g', name='G', elevation_mm=0, height_mm=3000)]
slab = {'id': 'f', 'kind': 'slab', 'storey': 'g', 'thickness_mm': 200, 'base_mm': 0,
        'outline': [[0, 0], [6000, 0], [6000, 4000], [0, 4000]]}
roof = {'kind': 'roof', 'id': 'r', 'storey': 'g', 'origin': [10000, 0], 'length_mm': 6000,
        'width_mm': 4000, 'eaves_mm': 3000, 'pitch_deg': 35, 'overhang_mm': 0}
ceiling = {'id': 'c', 'kind': 'ceiling', 'storey': 'g', 'height_mm': 2600,
           'outline': [[0, 0], [6000, 0], [6000, 4000], [0, 4000]]}
data = {'id': 'split', 'name': 'S', 'storeys': storeys, 'elements': [slab, roof, ceiling]}
rug = [(1000, 1000), (3000, 1000), (3000, 2500), (1000, 2500)]
band = [(11000, -100), (13000, -100), (13000, 4100), (11000, 4100)]  # over both slopes
data['elements'].append(placing.painted(data, 'f', 'top', 'Timber cladding', outline_mm=rug))
data['elements'].append(placing.painted(data, 'r', 'top', 'Zinc cladding', outline_mm=band))
data['elements'].append(placing.painted(data, 'c', 'bottom', outline_mm=rug))
p = Project.model_validate(data).model_dump(mode='json')
doc, objs, _ = build_document(p)
floor, slopes, soffit = (objs[f'paint_{i}'].Shape for i in (1, 2, 3))
assert all(s.isValid() for s in (floor, slopes, soffit))
assert abs(floor.Volume - 2000 * 1500 * 3) < 1, floor.Volume
assert abs(floor.BoundBox.XMin - 1000) < 0.01 and abs(floor.BoundBox.ZMin - 200) < 0.01
up_slope = 2000 * 4000 / math.cos(math.radians(35))
assert abs(slopes.Volume - up_slope * 3) < up_slope * 3 * 0.01, (slopes.Volume, up_slope * 3)
assert len(slopes.Solids) == 2
assert abs(soffit.Volume - 2000 * 1500 * 3) < 1, soffit.Volume
off = placing.painted(data, 'f', 'top', outline_mm=[(20000, 0), (21000, 0), (21000, 900)])
p = Project.model_validate({**data, 'elements': [slab, off]}).model_dump(mode='json')
try:
    build_document(p)
except ValueError as exc:
    assert 'validation failed: paint_4' in str(exc), exc
else:
    raise AssertionError('an outline off its floor built')
""",
    )


def test_keynotes_print_boxed_on_a_plan_with_their_legend(settings, project_data):
    """Revit's Keynotes (tetragon.keynotes): the test wall's Element keynote and a User keynote
    print boxed on the built plan sheet, the one its wall's Keynote, the other its key's text,
    and the Keynote Legend keys both in key order."""
    from tetragon import keynotes

    table = "B2010\tExterior walls\nB2010.A1\tBrick cavity wall\tB2010\nC1030\tFittings\n"
    project_data["elements"][0]["keynote"] = "B2010.A1"
    plan = dict(id="plan", title="Ground", kind="plan", axis="z", position_mm=1200, scale=50,
                paper="A3", detail="architectural")  # fmt: skip
    plan = keynotes.placed(plan, project_data["elements"], (2500, -1500), element_id="wall",
                           z=1200)  # fmt: skip
    plan = keynotes.placed(plan, project_data["elements"], (4000, 2500), key="C1030",
                           leader_end=(3000, 1000), display="text", z=1200)  # fmt: skip
    plan = keynotes.legend_placed(plan, (7000, 4000), z=1200)
    data = {**project_data, "id": "keyed", "drawings": [plan], "keynotes": keynotes.parsed(table)}
    project = Project.model_validate(data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd", "svg"])
    svg = (Path(result["directory"]) / "plan.svg").read_text()
    assert svg.count('class="keynote-box"') == 2, svg.count('class="keynote-box"')
    assert ">B2010.A1</text>" in svg and ">Fittings</text>" in svg
    assert ">Keynote Legend</text>" in svg and ">Brick cavity wall</text>" in svg
    assert svg.index(">B2010.A1</text>", svg.index('class="legend"')) < svg.index(">C1030</text>")


def test_model_lines_print_on_their_levels_plan_and_the_elevation(settings, project_data):
    """Revit's Model Lines (tetragon.model_lines): a dashed line on the ground level in front of
    the test wall prints on the ground plan, the south elevation and a 3D view, and builds as
    nothing."""
    from tetragon import model_lines

    line = model_lines.placed(project_data, "ground", [(500, -1500), (5500, -1500, 1000)], "dashed")
    views = [dict(id="plan", title="Ground", kind="plan", axis="z", position_mm=1200, scale=50,
                  paper="A3", detail="architectural"),
             dict(id="south", title="South", kind="elevation", axis="y", direction=-1,
                  position_mm=-5000, scale=50, paper="A3", detail="architectural"),
             dict(id="axo", title="3D", kind="axonometric", axis="z", position_mm=0,
                  scale=100, paper="A3", detail="architectural", presentation={})]  # fmt: skip
    data = {**project_data, "id": "lines", "drawings": views, "model_lines": [line]}
    project = Project.model_validate(data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd", "svg"])
    directory = Path(result["directory"])
    # The report says where the build's time went (worker timings_s), view by view too.
    timings = result["timings_s"]
    assert {"model", "save", "views", "pages", "total"} <= set(timings), timings
    assert set(timings["views_each"]) == {"plan", "south", "axo"}
    assert timings["total"] >= timings["model"] + timings["views"]
    for view in ("plan", "south", "axo"):
        svg = (directory / f"{view}.svg").read_text()
        assert 'data-line="model_line_1"' in svg and 'stroke-dasharray="2 1"' in svg, view
    assert {e["id"] for e in result["elements"]} == {"wall", "window"}  # nothing built


def test_a_roof_by_extrusion_builds_its_barrel_vault(settings):
    """Revit's Roof by Extrusion (placing.extruded_roof): a barrel vault 6000 across rising 1500
    over a 10000 run builds as one valid solid, its crown 1500 above the eaves at 3000, its
    volume its section's area times its run."""
    runtime_check(
        settings,
        """
from tetragon import placing
from tetragon.models import Project
from tetragon.freecad_native import bootstrap, build_document
App = bootstrap()
p = {'id': 'b', 'name': 'B', 'storeys': [dict(id='g', name='G', elevation_mm=0,
                                                height_mm=3000)], 'elements': []}
line = placing.roof_line('barrel', 6000, 1500, segments=32)
roof = placing.extruded_roof(p, 'g', (0, 0), (10000, 0), line, 3000, 200)
p = Project.model_validate({**p, 'elements': [roof]}).model_dump(mode='json')
doc, objs, _ = build_document(p)
shape = objs[roof['id']].Shape
assert shape.isValid() and len(shape.Solids) == 1
box = shape.BoundBox
assert abs(box.ZMax - 4500) < 1 and abs(box.ZMin - 2800) < 1, box
ring = [tuple(q) for q in roof['profile']]
area = abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:] + ring[:1]))) / 2
assert abs(shape.Volume - area * 10000) < area * 10000 * 1e-6, (shape.Volume, area * 10000)
""",
    )


def test_roof_openings_cut_vertical_and_square_to_the_slope(settings):
    """Revit's roof openings (placing.roof_opened): an 800 x 800 plan square through a 35
    degree gable roof 200 thick takes its area times the roof's vertical depth either way; a
    vertical cut leaves four plumb sides, a cut by face two plumb and two square to the slope."""
    runtime_check(
        settings,
        """
import math
from tetragon import placing
from tetragon.models import Project
from tetragon.freecad_native import bootstrap, build_document
App = bootstrap()
roof = {'kind': 'roof', 'id': 'r', 'storey': 'g', 'origin': [0, 0], 'length_mm': 8000,
        'width_mm': 6000, 'eaves_mm': 3000, 'pitch_deg': 35, 'overhang_mm': 0}
square = [(3000, 1000), (3800, 1000), (3800, 1800), (3000, 1800)]
base = {'id': 'b', 'name': 'B', 'storeys': [dict(id='g', name='G', elevation_mm=0,
                                                   height_mm=3000)]}
volumes, sides = {}, {}
for cut in (None, 'vertical', 'face'):
    record = roof if cut is None else placing.roof_opened(roof, square, cut)
    p = Project.model_validate({**base, 'elements': [record]}).model_dump(mode='json')
    doc, objs, _ = build_document(p)
    shape = objs['r'].Shape
    assert shape.isValid() and len(shape.Solids) == 1, cut
    volumes[cut] = shape.Volume
    inner = [f for f in shape.Faces if 2990 < f.CenterOfMass.x < 3810
             and 990 < f.CenterOfMass.y < 1810 and f.Area < 400000]
    sides[cut] = sorted(round(abs(f.normalAt(0, 0).z), 2) for f in inner)
taken = 800 * 800 * 200 / math.cos(math.radians(35))
for cut in ('vertical', 'face'):
    assert abs(volumes[None] - volumes[cut] - taken) < taken * 0.02, (cut, volumes, taken)
assert sides['vertical'] == [0.0, 0.0, 0.0, 0.0], sides
assert sides['face'][:2] == [0.0, 0.0] and min(sides['face'][2:]) > 0.5, sides
""",
    )


def test_a_curtain_wall_builds_panels_and_mullions_and_cuts_as_glazing(settings, project_data):
    """Revit's curtain wall (tetragon.curtain): a 6000 x 3000 storefront builds its glass
    panels and mullions as the layout has them, its plan cut draws them as glazing (frame and
    glass, not the walls' poché) and it exports as an IfcCurtainWall."""
    grid = {"u_spacing_mm": 1500, "v_spacing_mm": 1500, "mullion_width_mm": 60, "panel_mm": 24}
    wall = {**project_data["elements"][0], "thickness_mm": 150, "role": "exterior",
            "material": "Aluminium and glass", "curtain": grid}  # fmt: skip
    project_data["elements"] = [wall]
    project_data["drawings"] = [
        dict(id="plan", title="Plan", kind="plan", axis="z", position_mm=1200, scale=50,
             paper="A3", detail="architectural"),
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd", "svg", "ifc"])
    directory = Path(result["directory"])
    svg = (directory / "plan.svg").read_text()
    assert f'data-element="{wall["id"]}" data-role="window-glass"' in svg
    assert f'data-element="{wall["id"]}" data-role="window-frame"' in svg
    assert 'data-element="joined-walls"' not in svg
    ifc = (directory / "building.ifc").read_text()
    assert ifc.count("IFCCURTAINWALL(") == 1 and "IFCWALL(" not in ifc
    runtime_check(
        settings,
        """
import sys
from tetragon.freecad_native import bootstrap
App = bootstrap()
doc = App.openDocument(sys.argv[1])
obj = next(o for o in doc.Objects if getattr(o, 'TetragonId', '') == sys.argv[2])
solids = obj.Shape.Solids
# 4 bays of 1500, 2 rows: 8 panels; 5 verticals and 3 horizontals in each bay.
assert len(solids) == 8 + 5 + 4 * 3, len(solids)
# An edge mullion stands whole inside the edge (60), a middle one centred (30 each side):
# the end bays' panels are 1410 wide, the middle ones' 1440, every row's 1410 high.
glass = sum(s.Volume for s in solids[:8])
assert abs(glass - 24 * 1410 * (2 * 1410 + 2 * 1440) * 2) < 1, glass
""",
        directory / "building.FCStd",
        wall["id"],
    )


def test_a_curtain_wall_builds_at_its_grid_lines_placed_by_hand(settings, project_data):
    """Revit's Curtain Grid placed by hand: grid lines at 1000 and 4600 along a 6000 wall and
    at 900 up it build 3 bays of 1000, 3600 and 1400 and 2 rows: 6 panels, 4 verticals and 3
    horizontals in each bay, the widest panel 3540 wide."""
    grid = {"u_spacing_mm": 1500, "v_spacing_mm": 1500, "mullion_width_mm": 60, "panel_mm": 24,
            "u_lines_mm": [1000, 4600], "v_lines_mm": [900]}  # fmt: skip
    wall = {**project_data["elements"][0], "thickness_mm": 150, "role": "exterior",
            "material": "Aluminium and glass", "curtain": grid}  # fmt: skip
    project_data["elements"] = [wall]
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    directory = Path(build(settings, ws, project, ["fcstd"])["directory"])
    runtime_check(
        settings,
        """
import sys
from tetragon.freecad_native import bootstrap
App = bootstrap()
doc = App.openDocument(sys.argv[1])
obj = next(o for o in doc.Objects if getattr(o, 'TetragonId', '') == sys.argv[2])
solids = obj.Shape.Solids
assert len(solids) == 6 + 4 + 3 * 3, len(solids)
widths = sorted(round(max(s.BoundBox.XLength, s.BoundBox.YLength)) for s in solids
                if min(s.BoundBox.XLength, s.BoundBox.YLength) < 30)
assert widths[-1] == 3540, widths
""",
        directory / "building.FCStd",
        wall["id"],
    )


def test_a_curtain_walls_fixed_number_layout_builds_its_bays(settings, project_data):
    """A Fixed Number layout of 5 along a 6000 wall and Fixed Distance of 1000 up its 3000
    height: 5 bays of 1200 and 3 rows of 1000, 15 panels, 6 verticals, 4 horizontals a bay."""
    grid = {"u_spacing_mm": 1500, "v_spacing_mm": 1000, "mullion_width_mm": 60, "panel_mm": 24,
            "u_layout": "fixed_number", "u_number": 5, "v_layout": "fixed_distance"}  # fmt: skip
    wall = {**project_data["elements"][0], "thickness_mm": 150, "role": "exterior",
            "material": "Aluminium and glass", "curtain": grid}  # fmt: skip
    project_data["elements"] = [wall]
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    directory = Path(build(settings, ws, project, ["fcstd"])["directory"])
    runtime_check(
        settings,
        """
import sys
from tetragon.freecad_native import bootstrap
App = bootstrap()
doc = App.openDocument(sys.argv[1])
obj = next(o for o in doc.Objects if getattr(o, 'TetragonId', '') == sys.argv[2])
assert len(obj.Shape.Solids) == 15 + 6 + 5 * 4, len(obj.Shape.Solids)
""",
        directory / "building.FCStd",
        wall["id"],
    )


def test_a_curtain_walls_round_mullions_build_as_bars(settings, project_data):
    """Circular mullions: the wall builds its glass as before and each mullion as a round bar
    60 across, so its volume is the panels' plus pi 30^2 times every mullion's length."""
    from tetragon.curtain import layout

    grid = {"u_spacing_mm": 1500, "v_spacing_mm": 1500, "mullion_width_mm": 60, "panel_mm": 24,
            "mullion_profile": "circular"}  # fmt: skip
    wall = {**project_data["elements"][0], "thickness_mm": 150, "role": "exterior",
            "material": "Aluminium and glass", "curtain": grid}  # fmt: skip
    project_data["elements"] = [wall]
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project)
    built = next(e for e in result["elements"] if e["id"] == wall["id"])
    parts = layout(project.model_dump(mode="json")["elements"][0])
    glass = sum((x1 - x0) * 24 * (z1 - z0) for x0, x1, z0, z1 in parts["panels"])
    bars = sum(math.pi * 30**2 * max(x1 - x0, z1 - z0) for x0, x1, z0, z1 in parts["mullions"])
    assert built["volume_m3"] == pytest.approx((glass + bars) / 1e9, rel=0.01)


def test_a_curtain_wall_in_a_basic_wall_cuts_its_own_opening(settings, project_data):
    """Revit's Automatically Embed: a 3000 x 2400 storefront drawn along a 6000 x 3000 brick
    wall, 360 thick, cuts its opening through it: the brick wall loses 3.0 x 0.36 x 2.4 m3,
    and the curtain wall builds whole in the hole."""
    storey = project_data["storeys"][0]["id"]
    brick = {"id": "brick", "kind": "wall", "storey": storey, "start": [0, 0], "end": [6000, 0],
             "height_mm": 3000, "thickness_mm": 360, "role": "exterior", "layers": []}  # fmt: skip
    shop = {"id": "shop", "kind": "wall", "storey": storey, "start": [1500, 0],
            "end": [4500, 0], "height_mm": 2400, "thickness_mm": 150, "role": "exterior",
            "material": "Aluminium and glass",
            "curtain": {"u_spacing_mm": 1500, "v_spacing_mm": 2400, "mullion_width_mm": 60,
                        "panel_mm": 24}}  # fmt: skip
    project_data["elements"] = [brick, shop]
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project)
    volumes = {e["id"]: e["volume_m3"] for e in result["elements"]}
    assert volumes["brick"] == pytest.approx(6.0 * 0.36 * 3.0 - 3.0 * 0.36 * 2.4, rel=1e-3)
    assert volumes["shop"] > 0


def test_quad_corner_mullion_curtain_walls_meet_on_one_post(settings):
    """Two quad-cornered curtain walls meeting in an L build one 150 x 150 post on the corner
    (wall a's), neither keeps its edge mullion there, and their solids don't overlap. With
    "none" they meet as an L on a's edge mullion, b stopping at its face: no overlap either
    (the build refused that pair before, its two edge mullions crossing)."""
    runtime_check(
        settings,
        """
from tetragon.models import Project
from tetragon.freecad_native import bootstrap, build_document
App = bootstrap()
def walls(kind):
    grid = dict(u_spacing_mm=1500, v_spacing_mm=1500, mullion_width_mm=60, panel_mm=24,
                corner_mullion=kind)
    w = lambda id, a, b: dict(id=id, kind='wall', storey='g', start=a, end=b, height_mm=3000,
                              thickness_mm=150, role='exterior', curtain=grid)
    data = {'id': 'q', 'name': 'Q', 'storeys': [dict(id='g', name='G', elevation_mm=0,
            height_mm=3000)], 'elements': [w('a', [0, 0], [4000, 0]), w('b', [4000, 0],
            [4000, 3000])]}
    doc, objects, report = build_document(Project.model_validate(data).model_dump(mode='json'))
    return objects['a'].Shape, objects['b'].Shape
a, b = walls('quad')
assert a.isValid() and b.isValid()
assert a.common(b).Volume < 1, a.common(b).Volume
post = [s for s in a.Solids if abs(s.BoundBox.XLength - 150) < 1e-6
        and abs(s.BoundBox.YLength - 150) < 1e-6]
assert len(post) == 1 and abs(post[0].BoundBox.Center.x - 4000) < 1e-6, len(post)
a0, b0 = walls('none')
assert a0.isValid() and b0.isValid() and a0.common(b0).Volume < 1, a0.common(b0).Volume
assert not [s for s in a0.Solids if abs(s.BoundBox.XLength - 150) < 1e-6
            and abs(s.BoundBox.YLength - 150) < 1e-6]  # no post
""",
    )


def test_l_trapezoid_and_v_corner_mullions_build_on_square_and_sharp_corners(settings):
    """L, Trapezoid and V Corner Mullions (curtain.corner_post) build valid prisms on a square
    corner and on a 60 degree one: wall a builds the one mullion, full height, and the two
    walls' solids don't overlap."""
    runtime_check(
        settings,
        """
import math
from tetragon.models import Project
from tetragon.freecad_native import bootstrap, build_document
App = bootstrap()
def walls(kind, angle, size=None):
    grid = dict(u_spacing_mm=1500, v_spacing_mm=1500, mullion_width_mm=60, panel_mm=24,
                corner_mullion=kind, corner_mullion_mm=size)
    w = lambda id, a, b: dict(id=id, kind='wall', storey='g', start=a, end=b, height_mm=3000,
                              thickness_mm=150, role='exterior', curtain=grid)
    far = [4000 - 3000 * math.cos(math.radians(angle)), 3000 * math.sin(math.radians(angle))]
    data = {'id': 'q', 'name': 'Q', 'storeys': [dict(id='g', name='G', elevation_mm=0,
            height_mm=3000)], 'elements': [w('a', [0, 0], [4000, 0]), w('b', [4000, 0], far)]}
    doc, objects, report = build_document(Project.model_validate(data).model_dump(mode='json'))
    return objects['a'].Shape, objects['b'].Shape
for kind, size in (('l', 300), ('trapezoid', None), ('v', None)):
    for angle in (90, 60):
        a, b = walls(kind, angle, size)
        assert a.isValid() and b.isValid(), (kind, angle)
        assert a.common(b).Volume < 1, (kind, angle, a.common(b).Volume)
        posts = [s for s in a.Solids if len(s.Faces) == (6 if kind == 'trapezoid' else 8)
                 and abs(s.BoundBox.ZLength - 3000) < 1e-6 and s.BoundBox.XMax > 3900]
        assert len(posts) == 1, (kind, angle, len(posts))
        assert posts[0].isValid() and posts[0].Volume > 0
""",
    )


def test_a_curtain_wall_door_panel_builds_its_leaf_and_swings_in_plan(settings, project_data):
    """Revit's curtain wall door panel (tetragon.curtain): bay 1 of a 6000 x 3000 storefront
    builds a glazed leaf (its glass with the panels, its frame among the mullions, 50 deep),
    and the plan draws its swing as a door's."""
    grid = {"u_spacing_mm": 1500, "v_spacing_mm": 1500, "mullion_width_mm": 60, "panel_mm": 24,
            "doors": [{"bay": 1, "swing": "out"}]}  # fmt: skip
    wall = {**project_data["elements"][0], "thickness_mm": 150, "role": "exterior",
            "material": "Aluminium and glass", "curtain": grid}  # fmt: skip
    project_data["elements"] = [wall]
    project_data["drawings"] = [
        dict(id="plan", title="Plan", kind="plan", axis="z", position_mm=1200, scale=50,
             paper="A3", detail="architectural"),
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd", "svg"])
    directory = Path(result["directory"])
    svg = (directory / "plan.svg").read_text()
    assert svg.count(f'class="door-swing" data-element="{wall["id"]}"') == 1
    assert svg.count(f'class="door-leaf" data-element="{wall["id"]}"') == 1
    runtime_check(
        settings,
        """
import sys
from tetragon.freecad_native import bootstrap
App = bootstrap()
doc = App.openDocument(sys.argv[1])
obj = next(o for o in doc.Objects if getattr(o, 'TetragonId', '') == sys.argv[2])
solids = obj.Shape.Solids
# 3 bays x 2 rows of panels and the leaf's glass; 5 verticals, 3 horizontals in each of 3
# bays and the door bay's head; the leaf's 4 frame members.
assert len(solids) == 6 + 1 + 5 + 3 * 3 + 1 + 4, len(solids)
frames = solids[-4:]
assert all(abs(s.BoundBox.YLength - 50) < 1e-6 or abs(s.BoundBox.XLength - 50) < 1e-6
           for s in frames), [s.BoundBox for s in frames]
assert all(s.BoundBox.ZMin < 1 for s in frames[:2])  # its stiles stand on the floor
""",
        directory / "building.FCStd",
        wall["id"],
    )


def test_a_spiral_stair_builds_its_treads_round_a_post_with_a_railing(settings, project_data):
    """Revit's spiral stair: two clicks' worth (placing.spiral_stair) builds a tread per
    riser and its centre post, a railing placed on it winds up its outer edge, and the plan
    draws its symbol (UP, its break)."""
    from tetragon import placing

    stair = placing.spiral_stair(project_data, "ground", (3000, 3000), (4100, 3000))
    rails = placing.stair_railings([stair], stair)
    assert len(rails) == 1  # one, up its outer edge
    project_data["elements"] = [stair, *rails]
    project_data["drawings"] = [
        dict(id="plan", title="Plan", kind="plan", axis="z", position_mm=1200, scale=50,
             paper="A3", detail="architectural"),
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd", "svg"])
    directory = Path(result["directory"])
    texts = [t.text for t in ElementTree.parse(directory / "plan.svg").getroot().iter()
             if t.tag.endswith("}text") and t.text]  # fmt: skip
    assert "UP" in texts, texts
    runtime_check(
        settings,
        """
import sys, math
from tetragon.freecad_native import bootstrap
App = bootstrap()
doc = App.openDocument(sys.argv[1])
obj = next(o for o in doc.Objects if getattr(o, 'TetragonId', '') == sys.argv[2])
solids = obj.Shape.Solids
assert obj.Shape.isValid() and len(solids) == int(sys.argv[3]) + 1, len(solids)
box = obj.Shape.BoundBox
assert abs(box.XMax - 4100) < 1 and abs(box.ZMax - 3000) < 1, box
""",
        directory / "building.FCStd",
        stair["id"],
        stair["runs"][0]["risers"],
    )


def test_a_winder_turn_builds_its_tapered_treads(settings, project_data):
    """Revit's winder turn (placing.with_winders): an L stair's landing built as three
    tapered treads fanned from its inner corner, the stair still arriving a storey up, its
    plan drawn with UP."""
    from tetragon import placing

    project_data["storeys"][0]["height_mm"] = 2880
    layout = placing.stair_layout(project_data, "ground", (1000, 1000),
                                  [(1000, 3000), (3000, 3000)])  # fmt: skip
    stair = placing.with_winders(placing.stair_record(layout))
    # The wall gives the plan's cut something to cut; it draws the stair as a symbol.
    project_data["elements"] = [project_data["elements"][0], stair]
    project_data["drawings"] = [
        dict(id="plan", title="Plan", kind="plan", axis="z", position_mm=1200, scale=50,
             paper="A3", detail="architectural"),
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd", "svg"])
    directory = Path(result["directory"])
    texts = [t.text for t in ElementTree.parse(directory / "plan.svg").getroot().iter()
             if t.tag.endswith("}text") and t.text]  # fmt: skip
    assert "UP" in texts, texts
    runtime_check(
        settings,
        """
import sys
from tetragon.freecad_native import bootstrap
App = bootstrap()
doc = App.openDocument(sys.argv[1])
obj = next(o for o in doc.Objects if getattr(o, 'TetragonId', '') == sys.argv[2])
assert obj.Shape.isValid(), 'invalid'
box = obj.Shape.BoundBox
assert abs(box.ZMax - 2880) < 50, box
""",
        directory / "building.FCStd",
        stair["id"],
    )


def test_a_u_stairs_winders_build_and_its_plan_draws_them(settings, project_data):
    """Revit's U stair with winders (placing.with_winders on a half landing): six tapered
    treads fanned from both runs' inner corners build valid, the stair arriving 2880 up, and
    the plan draws it with UP."""
    from tetragon import placing

    project_data["storeys"][0]["height_mm"] = 2880
    storey = project_data["storeys"][0]["id"]
    stair = {"id": "u", "kind": "stair", "storey": storey, "width_mm": 980, "going_mm": 280,
             "riser_mm": 180,
             "runs": [{"origin": [1000, 1000], "rotation_deg": 0, "risers": 8},
                      {"origin": [3060, 3240], "rotation_deg": 180, "risers": 8,
                       "base_mm": 1440}],
             "landings": [{"outline": [[1000, 3240], [3060, 3240], [3060, 4220],
                                       [1000, 4220]], "top_mm": 1440}]}  # fmt: skip
    stair = placing.with_winders(stair)
    assert stair["landings"][0]["winders"] == 6
    project_data["elements"] = [project_data["elements"][0], stair]
    project_data["drawings"] = [
        dict(id="plan", title="Plan", kind="plan", axis="z", position_mm=1200, scale=50,
             paper="A3", detail="architectural"),
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd", "svg"])
    directory = Path(result["directory"])
    texts = [t.text for t in ElementTree.parse(directory / "plan.svg").getroot().iter()
             if t.tag.endswith("}text") and t.text]  # fmt: skip
    assert "UP" in texts, texts
    runtime_check(
        settings,
        """
import sys
from tetragon.freecad_native import bootstrap
App = bootstrap()
doc = App.openDocument(sys.argv[1])
obj = next(o for o in doc.Objects if getattr(o, 'TetragonId', '') == sys.argv[2])
assert obj.Shape.isValid(), 'invalid'
box = obj.Shape.BoundBox
assert abs(box.ZMax - 2880) < 50, box
# The winders sit over the half landing: solids reaching its far side (y 4220).
assert box.YMax > 4200, box
""",
        directory / "building.FCStd",
        stair["id"],
    )


def test_a_sketched_stair_of_two_runs_builds_its_landing(settings, project_data):
    """A sketched stair of two runs of 8 riser lines with a straight landing between them:
    14 treads and the landing, arriving 2880 up, and the plan draws it with UP."""
    from tetragon import placing

    project_data["storeys"][0]["height_mm"] = 2880
    storey = project_data["storeys"][0]["id"]
    runs = [[[[6000, 1000 + y0 + k * 280], [7000, 1000 + y0 + k * 280]] for k in range(8)]
            for y0 in (0, 3160)]  # fmt: skip
    stair = placing.sketched_stair(project_data, storey, [], runs=runs)
    project_data["elements"] = [project_data["elements"][0], stair]
    project_data["drawings"] = [
        dict(id="plan", title="Plan", kind="plan", axis="z", position_mm=1200, scale=50,
             paper="A3", detail="architectural"),
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd", "svg"])
    directory = Path(result["directory"])
    texts = [t.text for t in ElementTree.parse(directory / "plan.svg").getroot().iter()
             if t.tag.endswith("}text") and t.text]  # fmt: skip
    assert "UP" in texts, texts
    runtime_check(
        settings,
        """
import sys
from tetragon.freecad_native import bootstrap
App = bootstrap()
doc = App.openDocument(sys.argv[1])
obj = next(o for o in doc.Objects if getattr(o, 'TetragonId', '') == sys.argv[2])
assert obj.Shape.isValid(), 'invalid'
assert len(obj.Shape.Solids) == 15, len(obj.Shape.Solids)  # 14 treads and the landing
box = obj.Shape.BoundBox
assert abs(box.ZMax - 2700) < 1, box  # run 2's last tread: 15 x 180
assert abs(box.YMin - 1000) < 1 and abs(box.YMax - 6120) < 1, box
""",
        directory / "building.FCStd",
        stair["id"],
    )


def test_a_sketched_l_stair_builds_its_square_landing(settings, project_data):
    """An L stair by sketch: 8 riser lines up +y, then 8 turned a quarter up +x off the
    landing's side; its landing is the turn's 1000 x 1200 square, and it builds 14 treads and
    the landing within the L's extent."""
    from tetragon import placing

    project_data["storeys"][0]["height_mm"] = 2880
    storey = project_data["storeys"][0]["id"]
    first = [[[6000, 1000 + k * 280], [7000, 1000 + k * 280]] for k in range(8)]
    second = [[[7000 + k * 280, 4160], [7000 + k * 280, 3160]] for k in range(8)]
    stair = placing.sketched_stair(project_data, storey, [], runs=[first, second])
    assert sorted(map(tuple, stair["landings"][0]["outline"])) == [
        (6000, 2960), (6000, 4160), (7000, 2960), (7000, 4160)]  # fmt: skip
    project_data["elements"] = [project_data["elements"][0], stair]
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    directory = Path(build(settings, ws, project, ["fcstd"])["directory"])
    runtime_check(
        settings,
        """
import sys
from tetragon.freecad_native import bootstrap
App = bootstrap()
doc = App.openDocument(sys.argv[1])
obj = next(o for o in doc.Objects if getattr(o, 'TetragonId', '') == sys.argv[2])
assert obj.Shape.isValid(), 'invalid'
assert len(obj.Shape.Solids) == 15, len(obj.Shape.Solids)
box = obj.Shape.BoundBox
assert abs(box.XMin - 6000) < 1 and abs(box.XMax - 8960) < 1, box
assert abs(box.YMin - 1000) < 1 and abs(box.YMax - 4160) < 1 and abs(box.ZMax - 2700) < 1, box
""",
        directory / "building.FCStd",
        stair["id"],
    )


def test_a_sketched_stair_builds_its_treads_and_its_plan(settings, project_data):
    """Revit's stair by sketch (placing.sketched_stair): 16 riser lines fanned through a
    quarter build 15 treads, the stair arriving 2880 up, and the plan draws it with UP."""
    import math

    from tetragon import placing

    project_data["storeys"][0]["height_mm"] = 2880
    storey = project_data["storeys"][0]["id"]
    lines = []
    for k in range(16):
        a = math.pi / 2 * k / 15
        lines.append([[3000 + 1500 * math.cos(a), 3000 + 1500 * math.sin(a)],
                      [3000 + 2500 * math.cos(a), 3000 + 2500 * math.sin(a)]])  # fmt: skip
    stair = placing.sketched_stair(project_data, storey, lines)
    project_data["elements"] = [project_data["elements"][0], stair]
    project_data["drawings"] = [
        dict(id="plan", title="Plan", kind="plan", axis="z", position_mm=1200, scale=50,
             paper="A3", detail="architectural"),
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd", "svg"])
    directory = Path(result["directory"])
    texts = [t.text for t in ElementTree.parse(directory / "plan.svg").getroot().iter()
             if t.tag.endswith("}text") and t.text]  # fmt: skip
    assert "UP" in texts, texts
    runtime_check(
        settings,
        """
import sys
from tetragon.freecad_native import bootstrap
App = bootstrap()
doc = App.openDocument(sys.argv[1])
obj = next(o for o in doc.Objects if getattr(o, 'TetragonId', '') == sys.argv[2])
assert obj.Shape.isValid(), 'invalid'
assert len(obj.Shape.Solids) == 15, len(obj.Shape.Solids)
box = obj.Shape.BoundBox
assert abs(box.ZMax - 2700) < 1 and abs(box.ZMin - 140) < 1, box  # tread 15's top: 15 x 180
""",
        directory / "building.FCStd",
        stair["id"],
    )


def test_a_shaft_opens_the_floors_it_runs_through(settings, project_data, tmp_path):
    """Revit's Shaft Opening (placing.shaft_cut): the floor above its base built with the
    shaft's hole through it (its volume less the hole's), the base level's floor whole."""
    from tetragon import placing

    square = [[0, 0], [8000, 0], [8000, 6000], [0, 6000]]
    project_data["storeys"] = [
        {"id": "ground", "name": "Ground", "elevation_mm": 0, "height_mm": 3000},
        {"id": "first", "name": "First", "elevation_mm": 3000, "height_mm": 3000},
    ]
    floors = [{"kind": "slab", "id": f"floor_{s}", "storey": s, "outline": square,
               "thickness_mm": 200} for s in ("ground", "first")]  # fmt: skip
    project_data["elements"] = floors
    shaft = [[1000, 1000], [3000, 1000], [3000, 2500], [1000, 2500]]
    (cut,) = placing.shaft_cut(project_data, shaft, "ground", "first")
    project_data["elements"] = [floors[0], cut]
    data = tmp_path / "shaft.json"
    data.write_text(Project.model_validate(project_data).model_dump_json())
    runtime_check(
        settings,
        """
import json, sys
from pathlib import Path
from tetragon.freecad_native import bootstrap, build_document
App = bootstrap()
p = json.loads(Path(sys.argv[1]).read_text())
doc, objects, report = build_document(p)
whole = 8000 * 6000 * 200
assert abs(objects['floor_ground'].Shape.Volume - whole) < 1
assert abs(objects['floor_first'].Shape.Volume - (whole - 2000 * 1500 * 200)) < 1
App.closeDocument(doc.Name)
""",
        data,
    )


def test_a_sloped_floor_builds_its_falls_and_its_plan_arrow(settings, project_data, tmp_path):
    """Revit's sloped floor (tetragon.floor_slope): a 4000 x 2000 floor rising 1.5 % from its
    y = 0 edge builds with its top 30 higher at the far side, its thickness vertical (its
    volume a flat one's), and its plan draws the slope arrow labelled 1.5 %."""
    storey = project_data["storeys"][0]["id"]
    floor = {"kind": "slab", "id": "terrace", "storey": storey, "thickness_mm": 200,
             "outline": [[0, -3000], [4000, -3000], [4000, -1000], [0, -1000]],
             "slope": {"edge": 0, "slope_pct": 1.5}}  # fmt: skip
    project_data["elements"] = [project_data["elements"][0], floor]
    project_data["drawings"] = [
        dict(id="plan", title="Plan", kind="plan", axis="z", position_mm=1200, scale=50,
             paper="A3", detail="architectural"),
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    data = tmp_path / "slope.json"
    data.write_text(project.model_dump_json())
    runtime_check(
        settings,
        """
import json, sys
from pathlib import Path
from tetragon.freecad_native import bootstrap, build_document
App = bootstrap()
p = json.loads(Path(sys.argv[1]).read_text())
doc, objects, report = build_document(p)
shape = objects['terrace'].Shape
assert shape.isValid() and abs(shape.Volume - 4000 * 2000 * 200) < 1, shape.Volume
box = shape.BoundBox
assert abs(box.ZMax - (200 + 30)) < 0.01 and abs(box.ZMin) < 0.01, box
App.closeDocument(doc.Name)
""",
        data,
    )
    ws = Workspace(settings.workspace)
    ws.save(project)
    directory = Path(build(settings, ws, project, ["svg"])["directory"])
    svg = (directory / "plan.svg").read_text()
    assert 'class="slope-arrow"' in svg and ">1.5 %<" in svg


def test_a_floor_laid_to_a_drain_builds_its_falls_and_its_plan_symbol(
    settings, project_data, tmp_path
):
    """Revit's floor laid to falls (tetragon.floor_falls): a 3000 x 2000 bathroom floor, its
    50 screed falling 20 to a drain, builds its top layer as the fan of falls (a 20 deep
    pyramid out of a flat one: 40 000 000 mm³ less) on a flat 150 below, and its plan draws
    the split lines, the drain and the fall."""
    storey = project_data["storeys"][0]["id"]
    floor = {"kind": "slab", "id": "bath", "storey": storey, "thickness_mm": 200,
             "outline": [[0, -3000], [3000, -3000], [3000, -1000], [0, -1000]],
             "layers": [{"material": "Concrete", "thickness_mm": 150},
                        {"material": "Screed", "thickness_mm": 50}],
             "drain": {"point": [2000, -2000], "depth_mm": 20}}  # fmt: skip
    project_data["elements"] = [project_data["elements"][0], floor]
    project_data["drawings"] = [
        dict(id="plan", title="Plan", kind="plan", axis="z", position_mm=1200, scale=50,
             paper="A3", detail="architectural"),
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    data = tmp_path / "falls.json"
    data.write_text(project.model_dump_json())
    runtime_check(
        settings,
        """
import json, sys
from pathlib import Path
from tetragon.freecad_native import bootstrap, build_document
App = bootstrap()
p = json.loads(Path(sys.argv[1]).read_text())
doc, objects, report = build_document(p)
shape = objects['bath'].Shape
assert shape.isValid(), shape
full = 3000 * 2000 * 200
assert abs(shape.Volume - (full - 3000 * 2000 * 20 / 3)) < 1, shape.Volume
assert abs(shape.BoundBox.ZMax - 200) < 0.01
low = shape.common(__import__('Part').makeBox(10, 10, 300, App.Vector(1995, -2005, -50)))
assert abs(low.BoundBox.ZMax - 180) < 0.5, low.BoundBox  # the drain 20 down
App.closeDocument(doc.Name)
""",
        data,
    )
    ws = Workspace(settings.workspace)
    ws.save(project)
    directory = Path(build(settings, ws, project, ["svg"])["directory"])
    svg = (directory / "plan.svg").read_text()
    assert 'class="floor-falls" data-element="bath"' in svg and ">FALL 2.0 %<" in svg


def test_a_floor_laid_to_several_drains_builds_its_planes_and_plans_each(
    settings, project_data, tmp_path
):
    """Several drains (models.Slab.drains, tetragon.floor_falls.surface): a 6000 x 2000 terrace,
    its 50 screed falling 20 to two drains, builds its top layer as the outline triangulated
    with both, each 20 down (the volume its planes take out of the flat layer), and its plan
    draws the split lines, both drains and a fall beside each."""
    from tetragon import floor_falls

    storey = project_data["storeys"][0]["id"]
    outline = [[0, -3000], [6000, -3000], [6000, -1000], [0, -1000]]
    drains = [{"point": [1500, -2000], "depth_mm": 20}, {"point": [4500, -2000], "depth_mm": 20}]
    floor = {"kind": "slab", "id": "terrace", "storey": storey, "thickness_mm": 200,
             "outline": outline, "drains": drains,
             "layers": [{"material": "Concrete", "thickness_mm": 150},
                        {"material": "Screed", "thickness_mm": 50}]}  # fmt: skip
    planes = floor_falls.surface(outline, floor_falls.drains_of(floor), 200)
    taken = sum(
        abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]))
        / 2
        * sum(200 - v[2] for v in (a, b, c))
        / 3
        for a, b, c in planes
    )
    assert all(any(v[2] < 200 for v in t) for t in planes)  # no flat plane between them
    project_data["elements"] = [project_data["elements"][0], floor]
    project_data["drawings"] = [
        dict(id="plan", title="Plan", kind="plan", axis="z", position_mm=1200, scale=50,
             paper="A3", detail="architectural"),
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    data = tmp_path / "falls.json"
    data.write_text(project.model_dump_json())
    runtime_check(
        settings,
        f"""
import json, sys
from pathlib import Path
from tetragon.freecad_native import bootstrap, build_document
App = bootstrap()
import Part
p = json.loads(Path(sys.argv[1]).read_text())
doc, objects, report = build_document(p)
shape = objects['terrace'].Shape
assert shape.isValid(), shape
assert abs(shape.Volume - (6000 * 2000 * 200 - {taken!r})) < 1, shape.Volume
for x in (1500, 4500):
    low = shape.common(Part.makeBox(10, 10, 300, App.Vector(x - 5, -2005, -50)))
    assert abs(low.BoundBox.ZMax - 180) < 0.5, low.BoundBox  # each drain 20 down
App.closeDocument(doc.Name)
""",
        data,
    )
    ws = Workspace(settings.workspace)
    ws.save(project)
    directory = Path(build(settings, ws, project, ["svg"])["directory"])
    svg = (directory / "plan.svg").read_text()
    assert 'class="floor-falls" data-element="terrace"' in svg
    assert svg.count(">FALL 2.0 %<") == 2


def test_a_ramp_builds_its_slope_and_railings_and_its_plan_arrow(settings, project_data):
    """Revit's Ramp (placing.ramp): 6000 long rising 450, its floor's top from 0 at its foot to
    450 at its head, its railings built, and the plan's slope arrow labelled 7.5 %."""
    from tetragon import placing

    storey = project_data["storeys"][0]["id"]
    records, _ = placing.ramp(project_data, storey, (1000, -3000), (7000, -3000), rise_mm=450)
    project_data["elements"] = [project_data["elements"][0], *records]
    project_data["drawings"] = [
        dict(id="plan", title="Plan", kind="plan", axis="z", position_mm=1200, scale=50,
             paper="A3", detail="architectural"),
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd", "svg"])
    directory = Path(result["directory"])
    svg = (directory / "plan.svg").read_text()
    assert 'class="slope-arrow"' in svg and ">7.5 %<" in svg
    runtime_check(
        settings,
        """
import sys
from tetragon.freecad_native import bootstrap
App = bootstrap()
import Part
doc = App.openDocument(sys.argv[1])
objs = {getattr(o, 'TetragonId', ''): o for o in doc.Objects}
ramp = objs['ramp_1'].Shape
assert ramp.isValid(), 'invalid'
def top(x):
    probe = Part.makeBox(10, 10, 2000, App.Vector(x - 5, -3005, -1000))
    return ramp.common(probe).BoundBox.ZMax
assert abs(top(1010)) < 2 and abs(top(6990) - 450) < 2, (top(1010), top(6990))
assert all(objs[r].Shape.isValid() for r in ('railing_1', 'railing_2'))
""",
        directory / "building.FCStd",
    )


def test_a_curved_ramp_builds_its_warped_floor_and_railings(settings, project_data):
    """Revit's Center-ends Arc ramp (placing.curved_ramp): a quarter turn of radius 5000 rising
    600 builds its floor warped through its corners (valid, its top 0 at its foot, 300 half
    way round, 600 at its head), its railings along both arcs, and its plan arrow."""
    from tetragon import placing

    storey = project_data["storeys"][0]["id"]
    records, _ = placing.curved_ramp(project_data, storey, (15000, 0), (10000, 5000),
                                     (10000, 0), rise_mm=600)  # fmt: skip
    project_data["elements"] = [project_data["elements"][0], *records]
    project_data["drawings"] = [
        dict(id="plan", title="Plan", kind="plan", axis="z", position_mm=1200, scale=50,
             paper="A3", detail="architectural"),
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd", "svg"])
    directory = Path(result["directory"])
    svg = (directory / "plan.svg").read_text()
    assert 'class="slope-arrow"' in svg
    runtime_check(
        settings,
        """
import math, sys
from tetragon.freecad_native import bootstrap
App = bootstrap()
import Part
doc = App.openDocument(sys.argv[1])
objs = {getattr(o, 'TetragonId', ''): o for o in doc.Objects}
ramp = objs['ramp_1'].Shape
assert ramp.isValid() and len(ramp.Solids) == 1, 'invalid'
# One smooth top: a single face rises from foot to head, no facets to draw.
assert len(ramp.Faces) == 6, len(ramp.Faces)
def top(angle_deg, r=5000):
    a = math.radians(angle_deg)
    x, y = 10000 + r * math.cos(a), r * math.sin(a)
    # optimalBoundingBox: a spline face's BoundBox reaches its control points, not the face.
    piece = ramp.common(Part.makeBox(10, 10, 3000, App.Vector(x - 5, y - 5, -1000)))
    return piece.optimalBoundingBox().ZMax
assert abs(top(0.2)) < 3 and abs(top(45) - 300) < 3 and abs(top(89.8) - 600) < 3, (
    top(0.2), top(45), top(89.8))
assert abs(ramp.Volume - math.pi / 4 * (5600**2 - 4400**2) * 200) < 0.01 * ramp.Volume
assert all(objs[r].Shape.isValid() for r in ('railing_1', 'railing_2'))
# Any other warp is triangulated: a square tilted on two corners, its volume its area times 200.
from tetragon.freecad_native import warped_solid
tilted = warped_solid([[0, 0], [1000, 0], [1000, 1000], [0, 1000]], [0, 0, 100, 100], 0, 200)
assert tilted.isValid() and abs(tilted.Volume - 1000 * 1000 * 200) < 1, tilted.Volume
""",
        directory / "building.FCStd",
    )


def test_an_in_place_form_builds_joins_and_prints(settings, project_data):
    """Revit's Model In-Place (placing.in_place_form): a 6000 x 600 plinth 450 high in front of
    the test wall builds as its extrusion; overlapping the wall by 100 and joined to it (the wall
    cutting it, model_joins), it loses that overlap; the plan and the south elevation print it."""
    from tetragon import model_joins, placing

    storey = project_data["storeys"][0]["id"]
    wall = project_data["elements"][0]
    (x0, y0), (x1, y1) = wall["start"], wall["end"]
    half = wall["thickness_mm"] / 2
    # Along the wall's length, from 100 inside its exterior (-y) face outward 600.
    outline = [(x0, y0 - half + 100), (x1, y1 - half + 100), (x1, y1 - half - 500),
               (x0, y0 - half - 500)]  # fmt: skip
    form = placing.in_place_form(project_data, storey, outline, 450, material="Granite plinth")
    elements = model_joins.joined([wall, form], wall["id"], form["id"])
    form = next(e for e in elements if e["id"] == form["id"])
    project_data["elements"] = [wall, form]
    project_data["drawings"] = [
        dict(id="plan", title="Plan", kind="plan", axis="z", position_mm=300, scale=50,
             paper="A3", detail="architectural"),
        dict(id="south", title="South", kind="elevation", axis="y", direction=-1,
             position_mm=-5000, scale=50, paper="A3", detail="architectural"),
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd", "svg"])
    directory = Path(result["directory"])
    length = math.dist((x0, y0), (x1, y1))
    runtime_check(
        settings,
        f"""
from tetragon.freecad_native import bootstrap
App = bootstrap()
doc = App.openDocument({str(directory / "building.FCStd")!r})
objs = {{getattr(o, 'TetragonId', ''): o for o in doc.Objects}}
form = objs['form_1'].Shape
assert form.isValid() and len(form.Solids) == 1
# 600 deep less the 100 inside the wall, 450 high, the wall's length.
assert abs(form.Volume - {length!r} * 500 * 450) < 1, form.Volume
assert objs['form_1'].IfcType == 'Building Element Proxy', objs['form_1'].IfcType
""",
    )
    assert 'data-element="form_1"' in (directory / "plan.svg").read_text()
    # Elevations project every solid without ids: the south one differs from the wall's alone.
    bare = Project.model_validate({**project_data, "id": "bare", "elements": [wall]})
    ws.save(bare)
    alone = Path(build(settings, ws, bare, ["svg"])["directory"]) / "south.svg"

    def projected(svg):  # the model's projected lines, not the title block
        import re

        return re.findall(r'<g class="projection".*?</g>', svg, re.S)

    with_form = projected((directory / "south.svg").read_text())
    assert with_form and with_form != projected(alone.read_text())


def test_an_in_place_void_cuts_a_niche_and_stays_out_of_the_build(settings):
    """Revit's in-place void (models.Form.void, placing.void_cuts): a void 1000 wide reaching
    into a 300 wall's exterior half, 1200 high from 600, cuts a 1000 x 150 x 1200 niche out of
    the wall; the void itself is hidden and not among the build's elements."""
    runtime_check(
        settings,
        """
from tetragon import placing
from tetragon.models import Project
from tetragon.freecad_native import bootstrap, build_document
App = bootstrap()
storeys = [dict(id='g', name='G', elevation_mm=0, height_mm=3000)]
wall = {'id': 'w', 'kind': 'wall', 'storey': 'g', 'start': [0, 0], 'end': [6000, 0],
        'height_mm': 3000, 'thickness_mm': 300}
data = {'id': 'void', 'name': 'V', 'storeys': storeys, 'elements': [wall]}
void = placing.in_place_form(data, 'g', [(2500, -200), (3500, -200), (3500, 0), (2500, 0)],
                             1200, base_mm=600, void=True)
cut = placing.void_cuts(data, void)
assert [r['id'] for r in cut] == ['w']
p = Project.model_validate({**data, 'elements': [*cut, void]}).model_dump(mode='json')
doc, objects, report = build_document(p)
assert void['id'] not in objects and set(objects) == {'w'}
hidden = next(o for o in doc.Objects if getattr(o, 'TetragonId', '') == void['id'])
assert hidden.Visibility is False
shape = objects['w'].Shape
assert shape.isValid() and len(shape.Solids) == 1
full = 6000 * 300 * 3000
assert abs(shape.Volume - (full - 1000 * 150 * 1200)) < 1, shape.Volume
""",
    )


def test_a_curtain_system_builds_round_a_drum_in_flat_facets(settings):
    """A curtain system on a 4 m drum's upright side builds valid: 29 facets of one bay and
    four rows, so 116 glass panels, each flat and within 25 mm of the drum's circle."""
    runtime_check(
        settings,
        """
from tetragon import placing
from tetragon.models import Project
from tetragon.freecad_native import bootstrap, build_document
App = bootstrap()
storeys = [dict(id='g', name='G', elevation_mm=0, height_mm=3000)]
data = {'id': 'cs', 'name': 'C', 'storeys': storeys, 'elements': []}
drum = placing.in_place_revolution(data, 'g', (0, 0), [(0, 0), (4000, 0), (4000, 6000),
                                                        (0, 8000)], mass=True)
data['elements'].append(drum)
system = placing.curtain_system_by_face(data, drum['id'], ['round'])
data['elements'].append(system)
p = Project.model_validate(data).model_dump(mode='json')
doc, objects, report = build_document(p)
shape = objects[system['id']].Shape
assert shape.isValid(), 'invalid'
from tetragon.curtain_system import layout
parts = layout(system, drum, 0.0)
cells = sum(len(f['cells']) for f in parts)
mullions = sum(len(f['mullions']) for f in parts)
assert len(parts) == 29 and cells == 116, (len(parts), cells)
assert len(shape.Solids) == cells + mullions, (len(shape.Solids), cells, mullions)
# The glass, first: each pane's middle within 25 mm of the 4 m circle, inside it.
for pane in shape.Solids[:cells]:
    c = pane.CenterOfMass
    assert 3975 <= (c.x ** 2 + c.y ** 2) ** 0.5 <= 4000.5, (c.x, c.y)
box = shape.BoundBox
assert abs(box.ZMax - 6000) < 100, box
""",
    )


def test_a_curtain_system_builds_on_its_masss_faces_and_the_mass_stays_out(settings):
    """Revit's Curtain System by Face on an In-Place Mass (models.CurtainSystem, Form.mass): on
    a 6000 x 4000 x 7000 mass's south side and top, 20 + 12 glass panels then 11 + 9 mullions,
    each centred on its face; on an L-shaped mass's top the cells its notch crosses are trimmed
    to it, so the glass covers the L less the mullions. The masses themselves stay in the
    document, seen (through, in the GUI), but are no element of the build."""
    runtime_check(
        settings,
        """
from tetragon import placing
from tetragon.curtain_system import layout
from tetragon.models import Project
from tetragon.render_mesh import material_role
from tetragon.freecad_native import bootstrap, build_document
App = bootstrap()
storeys = [dict(id='g', name='G', elevation_mm=1000, height_mm=3000)]
data = {'id': 'cs', 'name': 'C', 'storeys': storeys, 'elements': []}
box = placing.in_place_form(data, 'g', [(0, 0), (6000, 0), (6000, 4000), (0, 4000)], 7000,
                            mass=True)
data['elements'].append(box)
ell = placing.in_place_form(data, 'g', [(10000, 0), (16000, 0), (16000, 2000), (13000, 2000),
                                        (13000, 4000), (10000, 4000)], 3000, mass=True)
data['elements'].append(ell)
on_box = placing.curtain_system_by_face(data, box['id'], ['side:0', 'top'])
data['elements'].append(on_box)
on_ell = placing.curtain_system_by_face(data, ell['id'], ['top'], 2000, 1600)
data['elements'].append(on_ell)
p = Project.model_validate(data).model_dump(mode='json')
doc, objects, report = build_document(p)
assert set(objects) == {on_box['id'], on_ell['id']}, set(objects)
for id in (box['id'], ell['id']):
    assert next(o for o in doc.Objects if getattr(o, 'TetragonId', '') == id).Shape.isValid()
shape = objects[on_box['id']].Shape
assert shape.isValid() and len(shape.Solids) == 32 + 20, len(shape.Solids)
glass, mullions = shape.Solids[:32], shape.Solids[32:]
first = glass[0].BoundBox
assert abs(first.XLength - 1440) < 1e-6 and abs(first.ZLength - 1340) < 1e-6
assert abs(first.YMin + 12) < 1e-6 and abs(first.YMax - 12) < 1e-6 and abs(first.ZMin - 1030) < 1e-6
assert all(abs(s.Volume - 24 * s.BoundBox.XLength * s.BoundBox.ZLength) < 1 for s in glass[:20])
roof = glass[20].BoundBox  # the top's glass, centred on it at 1000 + 7000
assert abs(roof.ZMin - 7988) < 1e-6 and abs(roof.ZMax - 8012) < 1e-6
edge = max(mullions[:11], key=lambda s: s.BoundBox.ZLength).BoundBox
assert abs(edge.YLength - 150) < 1e-6 and abs(edge.YMin + 75) < 1e-6
roles = [material_role(on_box, i, len(shape.Solids), box) for i in range(len(shape.Solids))]
assert roles == ['glass'] * 32 + ['metal'] * 20
# The L's top: its glass is the L's area less the mullions' strips, trimmed at the notch.
top = objects[on_ell['id']].Shape
(face,) = layout(on_ell, ell, 1000)
panes = top.Solids[:len(top.Solids) - len(face['mullions'])]
area = sum(s.Volume for s in panes) / 24
cells = sum((u1 - u0) * (v1 - v0) for (u0, u1, v0, v1), _ in face['cells'])
notch = (3970 - 3000) * (3970 - 2696.6666666666665) + (3970 - 3000) * (2636.6666666666665 - 2000) \
    + (5970 - 4030) * (2636.6666666666665 - 2000)
assert len(panes) == 8 and abs(area - (cells - notch)) < 1, (len(panes), area, cells - notch)
assert all(10000 <= s.BoundBox.XMin and s.BoundBox.XMax <= 16000 for s in panes)
""",
    )


def test_a_curtain_systems_solid_and_empty_panels_build(settings):
    """Solid and Empty panels on a curtain system (models.SystemPanel): on a 6000 x 4000 x 7000
    mass's south side, bay 0 Solid in all 5 rows and one cell of bay 2 Empty leave 14 glass
    panes, then 5 Solid panels, 1440 x 1340 x 24 each in bay 0, then the 11 mullions; nothing
    fills the Empty cell."""
    runtime_check(
        settings,
        """
from tetragon import placing
from tetragon.models import Project
from tetragon.freecad_native import bootstrap, build_document
App = bootstrap()
storeys = [dict(id='g', name='G', elevation_mm=0, height_mm=3000)]
data = {'id': 'sp', 'name': 'S', 'storeys': storeys, 'elements': []}
box = placing.in_place_form(data, 'g', [(0, 0), (6000, 0), (6000, 4000), (0, 4000)], 7000,
                            mass=True)
data['elements'].append(box)
system = placing.curtain_system_by_face(data, box['id'], ['side:0'])
system = placing.system_panel_set(system, box, 'side:0', 0, 'solid')
system = placing.system_panel_set(system, box, 'side:0', 2, 'empty', row=1)
data['elements'].append(system)
p = Project.model_validate(data).model_dump(mode='json')
doc, objects, report = build_document(p)
shape = objects[system['id']].Shape
assert shape.isValid() and len(shape.Solids) == 14 + 5 + 11, len(shape.Solids)
solid = shape.Solids[14:19]
for s in solid:
    b = s.BoundBox
    assert abs(b.XLength - 1440) < 1e-6 and abs(b.ZLength - 1340) < 1e-6 and abs(b.YLength - 24) < 1e-6
    assert b.XMax < 1500  # bay 0
empty = App.Vector(3750, 0, 2250)  # bay 2, row 1's middle
assert not any(s.isInside(empty, 1e-6, True) for s in shape.Solids[:19])
""",
    )


def test_a_curtain_systems_door_panel_builds(settings):
    """A door panel in a curtain system (models.SystemDoor): on a 6000 x 4000 x 7000 mass's
    south side, bay 1 a two-leaf door up to its head at 2800 builds as 20 panes (two the
    door's), then 13 mullions (the threshold and the 1400 line open across it) and 8 frames
    50 deep, thinner than the 150 mullions; no mullion crosses the opening below its head."""
    runtime_check(
        settings,
        """
from tetragon import placing
from tetragon.models import Project
from tetragon.freecad_native import bootstrap, build_document
App = bootstrap()
storeys = [dict(id='g', name='G', elevation_mm=0, height_mm=3000)]
data = {'id': 'sd', 'name': 'D', 'storeys': storeys, 'elements': []}
box = placing.in_place_form(data, 'g', [(0, 0), (6000, 0), (6000, 4000), (0, 4000)], 7000,
                            mass=True)
data['elements'].append(box)
system = placing.curtain_system_by_face(data, box['id'], ['side:0'])
system = placing.system_door_set(system, box, 'side:0', 1, leaves=2)
data['elements'].append(system)
p = Project.model_validate(data).model_dump(mode='json')
doc, objects, report = build_document(p)
shape = objects[system['id']].Shape
assert shape.isValid() and len(shape.Solids) == 20 + 13 + 8, len(shape.Solids)
frames = shape.Solids[33:]
assert all(abs(s.BoundBox.YLength - 50) < 1e-6 for s in frames)
assert all(1500 <= s.BoundBox.XMin and s.BoundBox.XMax <= 3000 for s in frames)
mullions = shape.Solids[20:33]
# Nothing crosses the opening between its jambs below the head.
assert not any(s.isInside(App.Vector(2250, 0, z), 1e-6, True) for s in mullions for z in (0, 1400))
# The plan swings its two leaves out of the face, as a curtain wall's door panel.
from tetragon.drawings import drawing_svg
plan = {'id': 'plan', 'title': 'Plan', 'kind': 'plan', 'axis': 'z', 'position_mm': 1200,
        'scale': 100, 'detail': 'architectural'}
drawn = Project.model_validate({**data, 'drawings': [plan]}).model_dump(mode='json')
svg = drawing_svg(objects, drawn['drawings'][0], p['name'], drawn)
swings = [line for line in svg.split('<path ') if 'class="door-swing"' in line
          and 'data-element="' + system['id'] + '"' in line]
assert len(swings) == 2, len(swings)
""",
    )


def test_a_roof_by_face_on_a_blends_sloped_sides_lies_on_them(settings):
    """Roof by Face on a blend's sloped sides (placing.roof_by_face with every side): a 6000 x
    4000 mass narrowing to a 4000 x 2000 top 2000 up, each side set in 1000. The 200 roof
    builds valid, touching the mass (its underside on the sloped faces and the top) without
    cutting into it, and its flat top stands at 2000 + 200."""
    runtime_check(
        settings,
        """
from tetragon import placing
from tetragon.models import Project
from tetragon.freecad_native import bootstrap, build_document
App = bootstrap()
storeys = [dict(id='g', name='G', elevation_mm=0, height_mm=3000)]
data = {'id': 'rs', 'name': 'R', 'storeys': storeys, 'elements': []}
mass = placing.in_place_blend(data, 'g', [(0, 0), (6000, 0), (6000, 4000), (0, 4000)],
                              [(1000, 1000), (5000, 1000), (5000, 3000), (1000, 3000)], 2000,
                              mass=True)
data['elements'].append(mass)
roof = placing.roof_by_face(data, mass['id'], None, ['side:0', 'side:1', 'side:2', 'side:3'])
data['elements'].append(roof)
p = Project.model_validate(data).model_dump(mode='json')
doc, objects, report = build_document(p)
shape = objects[roof['id']].Shape
form = next(o for o in doc.Objects if getattr(o, 'TetragonId', '') == mass['id']).Shape
assert shape.isValid() and shape.Volume > 0
assert abs(shape.BoundBox.ZMax - 2200) < 1, shape.BoundBox
assert shape.common(form).Volume < 1e4, shape.common(form).Volume  # no more than a sliver
assert shape.distToShape(form)[0] < 1
""",
    )


def test_a_roof_by_face_on_a_revolutions_dome_lies_on_it(settings):
    """Roof by Face on a revolution's curved top (placing.roof_by_face): a dome 6000 in radius
    on a 4000 drum, its crown at 9000. The 200 roof builds valid, touching the mass without
    cutting into it; along a facet's middle its underside lies on the dome, and its apex
    stands a thickness square to the last slope over the crown."""
    runtime_check(
        settings,
        """
import math
from tetragon import placing
from tetragon.models import Project
from tetragon.freecad_native import bootstrap, build_document
App = bootstrap()
import Part
storeys = [dict(id='g', name='G', elevation_mm=0, height_mm=3000)]
data = {'id': 'rd', 'name': 'R', 'storeys': storeys, 'elements': []}
arc = [(6000 * math.cos(math.radians(a)), 4000 + 5000 * math.sin(math.radians(a)))
       for a in (20, 40, 60, 75)]
profile = [(0, 0), (6000, 0), (6000, 4000), *arc, (0, 9000)]
mass = placing.in_place_revolution(data, 'g', (2000, 1000), profile, mass=True)
data['elements'].append(mass)
roof = placing.roof_by_face(data, mass['id'])
data['elements'].append(roof)
p = Project.model_validate(data).model_dump(mode='json')
doc, objects, report = build_document(p)
assert report['valid'], report
shape = objects[roof['id']].Shape
form = next(o for o in doc.Objects if getattr(o, 'TetragonId', '') == mass['id']).Shape
assert shape.isValid() and shape.Volume > 0
# No face folded flat along a hip: no area, but meshed (shown, rendered) as a fin.
assert all(f.Area > 1 for f in shape.Faces), sum(1 for f in shape.Faces if f.Area <= 1)
assert shape.common(form).Volume < 1e4, shape.common(form).Volume  # no more than a sliver
assert shape.distToShape(form)[0] < 1
apex = 9000 + 200 * math.hypot(1, math.tan(math.radians(roof['pitch_deg'])))
assert abs(shape.BoundBox.ZMax - apex) < 2, (shape.BoundBox.ZMax, apex)
# Along a facet's middle (east of the axis), the underside on the dome at each radius.
def dome_z(r):
    points = [(6000, 4000), *[(round(x, 1), round(z, 1)) for x, z in arc], (0, 9000)]
    for (r0, z0), (r1, z1) in zip(points, points[1:]):
        if r1 <= r <= r0:
            return z0 + (z1 - z0) * (r0 - r) / (r0 - r1)
for r in (5500, 4000, 2500, 1000):
    line = Part.makeLine(App.Vector(2000 + r, 1000, 0), App.Vector(2000 + r, 1000, 20000))
    low = min(v.Point.z for v in line.section(shape).Vertexes)
    assert abs(low - dome_z(r)) < 2, (r, low, dome_z(r))
""",
    )


def test_a_roof_by_face_on_a_lantern_dome_builds_a_roof_per_tier(settings):
    """Roof by Face on a revolution that steps straight up (placing.roofs_by_face): a 45° cone
    from a 1000 drum, stepped up at 1500 out into a lantern 1000 tall with a 45° cap. Both
    200 roofs build valid, touching the mass without cutting into it; the lower one's opening
    clears the lantern's drum, whose side stands free through it; the lantern's roof crowns
    it a thickness square to its slope over the axis."""
    runtime_check(
        settings,
        """
import math
from tetragon import placing
from tetragon.models import Project
from tetragon.freecad_native import bootstrap, build_document
App = bootstrap()
import Part
storeys = [dict(id='g', name='G', elevation_mm=0, height_mm=3000)]
data = {'id': 'rl', 'name': 'R', 'storeys': storeys, 'elements': []}
profile = [(0, 0), (3000, 0), (3000, 1000), (1500, 2500), (1500, 3500), (0, 5000)]
mass = placing.in_place_revolution(data, 'g', (4000, 4000), profile, mass=True)
data['elements'].append(mass)
low, top = placing.roofs_by_face(data, mass['id'])
data['elements'] += [low, top]
p = Project.model_validate(data).model_dump(mode='json')
doc, objects, report = build_document(p)
assert report['valid'], report
form = next(o for o in doc.Objects if getattr(o, 'TetragonId', '') == mass['id']).Shape
for roof in (low, top):
    shape = objects[roof['id']].Shape
    assert shape.isValid() and shape.Volume > 0, roof['id']
    assert all(f.Area > 1 for f in shape.Faces), roof['id']  # none folded flat along a hip
    assert shape.common(form).Volume < 1e4, (roof['id'], shape.common(form).Volume)
    assert shape.distToShape(form)[0] < 1, roof['id']
lower, upper = objects[low['id']].Shape, objects[top['id']].Shape
# The lantern's drum (radius 1500, 2500 to 3500 up) stands through the lower roof's hole.
drum = Part.makeCylinder(1490, 1000, App.Vector(4000, 4000, 2500))
assert lower.common(drum).Volume < 1, lower.common(drum).Volume
assert lower.BoundBox.ZMax < 2500 + 2 * 200 * math.sqrt(2), lower.BoundBox
apex = 5000 + 200 * math.sqrt(2)
assert abs(upper.BoundBox.ZMax - apex) < 2, (upper.BoundBox.ZMax, apex)
# Along a facet's middle, each underside on its tier's cone.
for r, z in ((2500, 1500), (1800, 2200), (1000, 4000), (300, 4700)):
    line = Part.makeLine(App.Vector(4000 + r, 4000, 0), App.Vector(4000 + r, 4000, 20000))
    shape = lower if r > 1500 else upper
    low_z = min(v.Point.z for v in line.section(shape).Vertexes)
    assert abs(low_z - z) < 2, (r, low_z, z)
""",
    )


def test_a_roof_by_face_on_a_hemisphere_starts_above_its_steep_foot(settings):
    """Roof by Face on a hemisphere 3000 in radius, its arc in 15° steps: the stretch from its
    foot to 15° rises at over 80°, so the roof starts at 15°, its outline round that circle.
    It builds valid, with no face folded flat along a hip, touching the mass without cutting
    into it, its apex a thickness square to its last slope over the crown."""
    runtime_check(
        settings,
        """
import math
from tetragon import placing
from tetragon.models import Project
from tetragon.freecad_native import bootstrap, build_document
App = bootstrap()
import Part
storeys = [dict(id='g', name='G', elevation_mm=0, height_mm=3000)]
data = {'id': 'rh', 'name': 'R', 'storeys': storeys, 'elements': []}
arc = [(3000 * math.cos(math.radians(a)), 3000 * math.sin(math.radians(a)))
       for a in range(0, 90, 15)]
mass = placing.in_place_revolution(data, 'g', (0, 0), [(0, 0), *arc, (0, 3000)], mass=True)
data['elements'].append(mass)
(roof,) = placing.roofs_by_face(data, mass['id'])
foot = sorted(r for r, _ in mass['profile'])[-2]  # the 15° point's radius, as stored
a, b = roof['outline'][:2]
assert abs(math.hypot((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) - foot) < 0.01, roof['outline'][:2]
data['elements'].append(roof)
doc, objects, report = build_document(Project.model_validate(data).model_dump(mode='json'))
assert report['valid'], report
shape = objects[roof['id']].Shape
form = next(o for o in doc.Objects if getattr(o, 'TetragonId', '') == mass['id']).Shape
assert shape.isValid() and shape.Volume > 0
assert all(f.Area > 1 for f in shape.Faces)
assert shape.common(form).Volume < 1e4, shape.common(form).Volume
assert shape.distToShape(form)[0] < 1
apex = 3000 + 200 * math.hypot(1, math.tan(math.radians(roof['pitch_deg'])))
assert abs(shape.BoundBox.ZMax - apex) < 2, (shape.BoundBox.ZMax, apex)
""",
    )


def test_a_roof_by_face_on_sides_sloping_differently_lies_on_each(settings):
    """Roof by Face on a blend whose sides slope differently: a 6000 x 4000 mass narrowing to a
    5000 x 2000 top 2000 up (its long sides set in 1000, its short sides 500). The 200 roof,
    each edge at its own pitch, builds valid, touching the mass without cutting into it, its
    underside on the middle of every sloped face, its flat top at 2000 + 200."""
    runtime_check(
        settings,
        """
from tetragon import placing
from tetragon.models import Project
from tetragon.freecad_native import bootstrap, build_document
App = bootstrap()
import Part
storeys = [dict(id='g', name='G', elevation_mm=0, height_mm=3000)]
data = {'id': 'ru', 'name': 'R', 'storeys': storeys, 'elements': []}
mass = placing.in_place_blend(data, 'g', [(0, 0), (6000, 0), (6000, 4000), (0, 4000)],
                              [(500, 1000), (5500, 1000), (5500, 3000), (500, 3000)], 2000,
                              mass=True)
data['elements'].append(mass)
roof = placing.roof_by_face(data, mass['id'], None, ['side:0', 'side:1', 'side:2', 'side:3'])
assert roof['edge_pitches_deg']
data['elements'].append(roof)
p = Project.model_validate(data).model_dump(mode='json')
doc, objects, report = build_document(p)
shape = objects[roof['id']].Shape
form = next(o for o in doc.Objects if getattr(o, 'TetragonId', '') == mass['id']).Shape
assert shape.isValid() and shape.Volume > 0
assert abs(shape.BoundBox.ZMax - 2200) < 1, shape.BoundBox
# Its underside lies on the faces: their common is a sheet under a micron thick (OCC's
# trace of two coplanar faces), not a cut into the mass.
sloped = sum(f.Area for f in form.Faces if 0.01 < abs(f.normalAt(0, 0).z) < 0.99)
assert shape.common(form).Volume < 0.001 * sloped, (shape.common(form).Volume, sloped)
for x, y in ((3000, 500), (5750, 2000), (3000, 3500), (250, 2000)):  # each face's middle
    point = Part.Vertex(App.Vector(x, y, 1000))
    assert shape.distToShape(point)[0] < 1, (x, y, shape.distToShape(point)[0])
""",
    )


def test_an_entire_walls_string_replaces_its_walls_plan_chain(settings):
    """A plan draws an automatic dimension chain along each exterior wall at its cut. An Entire
    Walls string on a wall (placing.wall_dimension_string, which records its wall) replaces
    that wall's chain: strung on all four, the plan draws 18 fewer dimension lines than the
    same strings would beside the chains, and keeps its overall dimensions."""
    runtime_check(
        settings,
        """
from tetragon import placing
from tetragon.models import Project
from tetragon.drawings import drawing_svg
from tetragon.freecad_native import bootstrap, build_document
App = bootstrap()
def wall(id, a, b):
    return {'id': id, 'kind': 'wall', 'storey': 'g', 'start': a, 'end': b, 'height_mm': 3000,
            'thickness_mm': 300, 'role': 'exterior'}
els = [wall('s', [0, 0], [8000, 0]), wall('e', [8000, 0], [8000, 5000]),
       wall('n', [8000, 5000], [0, 5000]), wall('w', [0, 5000], [0, 0]),
       {'id': 'win', 'kind': 'window', 'storey': 'g', 'host': 's', 'offset_mm': 1000,
        'width_mm': 1200, 'height_mm': 1300, 'sill_mm': 900}]
plan = {'id': 'plan', 'title': 'Plan', 'kind': 'plan', 'axis': 'z', 'position_mm': 1200,
        'detail': 'architectural', 'scale': 100}
p = Project.model_validate({'id': 'c', 'name': 'C', 'storeys': [
    {'id': 'g', 'name': 'G', 'elevation_mm': 0, 'height_mm': 3000}], 'elements': els,
    'drawings': [plan]}).model_dump(mode='json')
doc, objects, report = build_document(p)
def drawn(drawing):
    d = Project.model_validate({**p, 'drawings': [drawing]}).model_dump(mode='json')['drawings'][0]
    return drawing_svg(objects, d, 'C', {**p, 'drawings': [d]})
strung, _ = placing.walls_dimensioned(p, p['drawings'][0])
assert {a['element_id'] for a in strung['annotations']} == {'s', 'e', 'n', 'w'}
beside = {**strung, 'annotations': [{k: v for k, v in a.items() if k != 'element_id'}
                                    for a in strung['annotations']]}
replaced, both = drawn(strung), drawn(beside)
assert both.count('class="dimension"') - replaced.count('class="dimension"') == 18, (
    both.count('class="dimension"'), replaced.count('class="dimension"'))
assert 'overall' in replaced and 'overall' in both
""",
    )


def test_walls_floors_and_a_roof_by_face_build_round_a_mass(settings):
    """Revit's Wall, Floor and Roof by Face on a 6000 x 4000 x 6000 In-Place Mass over two
    3000 levels: four 300 walls with their exteriors on its faces, joined at its corners, a
    floor at each level and a flat 200 roof on its top, all valid and clash-free; the walls'
    outer faces lie on the mass's."""
    runtime_check(
        settings,
        """
from tetragon import placing
from tetragon.models import Project
from tetragon.freecad_native import bootstrap, build_document
App = bootstrap()
storeys = [dict(id='g', name='G', elevation_mm=0, height_mm=3000),
           dict(id='u', name='U', elevation_mm=3000, height_mm=3000)]
data = {'id': 'bf', 'name': 'By face', 'storeys': storeys, 'elements': []}
mass = placing.in_place_form(data, 'g', [(0, 0), (6000, 0), (6000, 4000), (0, 4000)], 6000,
                             mass=True)
data['elements'].append(mass)
walls = placing.walls_by_face(data, mass['id'], ['side:0', 'side:1', 'side:2', 'side:3'])
data['elements'] += walls
floors = placing.floors_by_face(data, mass['id'])
data['elements'] += floors
roof = placing.roof_by_face(data, mass['id'])
data['elements'].append(roof)
assert [f['storey'] for f in floors] == ['g', 'u']
p = Project.model_validate(data).model_dump(mode='json')
doc, objects, report = build_document(p)
assert report['valid'] and report['wall_joins']['valid'], report['wall_joins']
assert set(objects) == {w['id'] for w in walls} | {f['id'] for f in floors} | {roof['id']}
box = App.BoundBox()
for w in walls:
    shape = objects[w['id']].Shape
    assert shape.isValid() and abs(shape.BoundBox.ZLength - 6000) < 1
    box.add(shape.BoundBox)
assert abs(box.XMin) < 1 and abs(box.XMax - 6000) < 1 and abs(box.YMin) < 1 \\
    and abs(box.YMax - 4000) < 1, box
for f in floors:
    assert objects[f['id']].Shape.isValid()
top = objects[roof['id']].Shape
assert top.isValid() and abs(top.BoundBox.ZMin - 6000) < 1 and abs(top.BoundBox.ZMax - 6200) < 1
assert abs(top.BoundBox.XMin) < 1 and abs(top.BoundBox.XMax - 6000) < 1, top.BoundBox
""",
    )


def test_a_curtain_walls_solid_and_empty_panels_build(settings):
    """Revit's System Panel Solid and Empty (models.CurtainPanel): a 4000 x 3000 curtain wall
    of 3 bays and 2 rows with bay 0 solid and one cell of bay 1 empty builds 3 glass panels, its
    13 mullions and 2 solid panels; the solid ones render as metal, after the mullions."""
    runtime_check(
        settings,
        """
from tetragon import curtain, placing
from tetragon.models import Project
from tetragon.render_mesh import material_role
from tetragon.freecad_native import bootstrap, build_document
App = bootstrap()
grid = {'u_spacing_mm': 1500, 'v_spacing_mm': 1500, 'mullion_width_mm': 60, 'panel_mm': 24}
wall = {'kind': 'wall', 'id': 'cw', 'storey': 'g', 'start': [0, 0], 'end': [4000, 0],
        'height_mm': 3000, 'thickness_mm': 150, 'curtain': grid}
wall = placing.curtain_panel_set(wall, 0, 'solid')
wall = placing.curtain_panel_set(wall, 1, 'empty', row=0)
p = Project.model_validate({'id': 'cp', 'name': 'C', 'elements': [wall], 'storeys': [
    dict(id='g', name='G', elevation_mm=0, height_mm=3000)]}).model_dump(mode='json')
doc, objects, report = build_document(p)
shape = objects['cw'].Shape
assert shape.isValid() and len(shape.Solids) == 3 + 13 + 2, len(shape.Solids)
parts = curtain.layout(p['elements'][0])
count = len(shape.Solids)
roles = [material_role(p['elements'][0], i, count) for i in range(count)]
assert roles == ['glass'] * 3 + ['metal'] * 15, roles
# The solid panels, each a bay wide and a row high, the glass's thickness.
x0, x1, z0, z1 = parts['solid'][0]
assert abs(shape.Solids[-1].Volume - (x1 - x0) * 24 * (z1 - z0)) < 1
""",
    )


def test_in_place_blends_and_revolutions_build(settings):
    """Revit's Blend and Revolve (models.Form.shape): a 1000 square lofted 2000 up to a 500
    square builds a square frustum, h/3 (A1 + A2 + sqrt(A1 A2)); a 400 x 600 rectangle of
    profile revolved about an axis 200 from it builds pi (r2^2 - r1^2) h."""
    runtime_check(
        settings,
        """
import math
from tetragon import placing
from tetragon.models import Project
from tetragon.freecad_native import bootstrap, build_document
App = bootstrap()
storeys = [dict(id='g', name='G', elevation_mm=0, height_mm=3000)]
data = {'id': 'forms', 'name': 'F', 'storeys': storeys, 'elements': []}
blend = placing.in_place_blend(data, 'g', [(0, 0), (1000, 0), (1000, 1000), (0, 1000)],
                               [(250, 250), (750, 250), (750, 750), (250, 750)], 2000)
data['elements'].append(blend)
ring = placing.in_place_revolution(data, 'g', (5000, 0),
                                   [(200, 0), (600, 0), (600, 600), (200, 600)])
data['elements'].append(ring)
p = Project.model_validate(data).model_dump(mode='json')
doc, objects, report = build_document(p)
frustum = objects[blend['id']].Shape
assert frustum.isValid() and len(frustum.Solids) == 1
a1, a2 = 1000 * 1000, 500 * 500
assert abs(frustum.Volume - 2000 / 3 * (a1 + a2 + math.sqrt(a1 * a2))) < 1, frustum.Volume
assert abs(frustum.BoundBox.ZMax - 2000) < 0.01
tube = objects[ring['id']].Shape
assert tube.isValid(), tube
expected = math.pi * (600**2 - 200**2) * 600
assert abs(tube.Volume - expected) < expected * 0.001, (tube.Volume, expected)
assert abs(tube.BoundBox.XMax - 5600) < 1 and abs(tube.BoundBox.YMin + 600) < 1
""",
    )


def test_a_plans_underlay_is_halftone_and_its_view_depth_reaches_down(settings, project_data):
    """Revit's Underlay and View Depth on a plan: the first floor's plan with the ground
    floor as its underlay draws the ground's wall in the halftone layer; with a view depth
    down to the ground it draws that wall as it is, not halftone; with neither, not at all."""
    ground = project_data["storeys"][0]
    project_data["storeys"].append({"id": "first", "name": "First",
                                    "elevation_mm": ground["height_mm"], "height_mm": 3000})  # fmt: skip
    wall = project_data["elements"][0]
    upper = {**wall, "id": "upper", "storey": "first", "start": [0, 4000], "end": [6000, 4000]}
    project_data["elements"] = [wall, upper]
    cut = ground["height_mm"] + 1200
    plan = dict(id="plan", title="First", kind="plan", axis="z", position_mm=cut, scale=50,
                paper="A3", detail="architectural")  # fmt: skip

    def drawn(**view):
        name = "range_" + "_".join(sorted(view)) if view else "range_plain"
        data = {**project_data, "id": name, "drawings": [{**plan, **view}]}
        project = Project.model_validate(data)
        ws = Workspace(settings.workspace)
        ws.save(project)
        directory = Path(build(settings, ws, project, ["svg"])["directory"])
        return (directory / "plan.svg").read_text()

    plain = drawn()
    assert 'class="phase-existing"' not in plain
    under = drawn(underlay=ground["id"])
    assert 'class="phase-existing"' in under  # the ground floor's wall, halftone
    deep = drawn(view_depth_mm=-float(ground["height_mm"]))
    assert 'class="phase-existing"' not in deep and len(deep) > len(plain)


def test_a_layered_walls_plan_draws_each_layer_in_its_material(settings, project_data):
    """Revit's and Vectorworks' Fine detail: a brick cavity wall (facing brick, insulation,
    block) cut by an architectural plan draws each layer in its own pattern (brick hatched,
    insulation zigzag, block stippled), its window still cut through all three."""
    from tetragon import placing

    cavity = dict(placing.WALL_TYPES)["Exterior - 408 mm Brick Cavity"]
    project_data["elements"][0] = {**project_data["elements"][0], **cavity}
    project_data["drawings"] = [
        dict(id="plan", title="Plan", kind="plan", axis="z", position_mm=1200, scale=20,
             paper="A3", detail="architectural"),
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    directory = Path(build(settings, ws, project, ["svg"])["directory"])
    svg = (directory / "plan.svg").read_text()
    for pattern in ("brick", "insulation", "block"):
        assert f'data-layer="{pattern}"' in svg, pattern
    # One path per layer, each cut either side of the window: two closed pieces.
    layers = re.findall(r'class="wall-layer" [^>]*d="([^"]*)"', svg)
    assert len(layers) == 3 and all(d.count("Z") == 2 for d in layers), layers
    assert 'class="cut-outline"' in svg


def test_wall_layers_stay_in_their_phase_group_and_demolished_ones_dash(settings):
    """Fine-detail wall layers in a phased plan (review of #243): with Show All, the existing
    layered walls' layers and outline are drawn inside the halftone group only, nothing of
    them in full ink outside it; a demolished layered wall's layers and outline are dashed
    and its layer hatches left out."""
    from test_phasing import DEMOLISHED, house

    from tetragon import placing

    cavity = dict(placing.WALL_TYPES)["Exterior - 408 mm Brick Cavity"]
    data = house(east=DEMOLISHED)
    data["elements"] = [{**e, **cavity} if e["kind"] == "wall" and e["id"] != "partition"
                        else e for e in data["elements"]]  # fmt: skip
    data["drawings"] = [{"id": "all", "title": "All", "kind": "plan", "axis": "z",
                         "position_mm": 1200, "scale": 50, "detail": "architectural",
                         "phase_filter": "show_all"}]  # fmt: skip
    project = Project.model_validate(data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    # As the phased house's own test builds it (the building as it stood beside the proposal).
    result = build(settings, ws, project, ["svg", "ifc"])
    svg = (Path(result["directory"]) / "all.svg").read_text()
    root = ElementTree.fromstring(svg)
    inside, outside = [], []

    def walk(node, group):
        for child in node:
            cls = child.get("class") or ""
            here = cls if cls.startswith("phase-") else group
            if cls.startswith(("wall-layer", "cut-outline")):
                (inside if group else outside).append((group, child))
            walk(child, here)

    walk(root, None)
    assert inside and not outside, [c.get("class") for _, c in outside]
    demolished = [c for g, c in inside if g == "phase-demolished"]
    assert demolished and all(c.get("class") != "wall-layer-hatch" for c in demolished)
    assert all(c.get("stroke-dasharray") for c in demolished), [c.attrib for c in demolished]


def test_a_wall_closure_returns_the_brick_round_the_window(settings, project_data, tmp_path):
    """Vectorworks' Wall Closure (Opening.wall_closure "exterior"): a window in a brick cavity
    wall (108 brick, 200 insulation, 100 block) with its closure on returns the brick 108
    wide through the 200 cavity at both jambs, over its head and under its sill: the brick
    layer gains exactly what the insulation loses, the block and the whole stay as they
    were, and the plan's brick cut draws the returns."""
    from tetragon import placing

    cavity = dict(placing.WALL_TYPES)["Exterior - 408 mm Brick Cavity"]
    project_data["elements"][0] = {**project_data["elements"][0], **cavity}
    plain = Project.model_validate(project_data).model_dump(mode="json")
    project_data["elements"][1] = {**project_data["elements"][1], "wall_closure": "exterior"}
    closed = Project.model_validate(project_data).model_dump(mode="json")
    for name, data in (("plain", plain), ("closed", closed)):
        (tmp_path / f"{name}.json").write_text(json.dumps(data))
    runtime_check(
        settings,
        """
import json, sys
from pathlib import Path
from tetragon.freecad_native import bootstrap, build_document
App = bootstrap()
volumes = {}
for name in ('plain', 'closed'):
    p = json.loads(Path(sys.argv[1], name + '.json').read_text())
    doc, objects, report = build_document(p)
    layers = objects['wall'].Shape.childShapes()
    assert len(layers) == 3, len(layers)
    volumes[name] = [layer.Volume for layer in layers]
    App.closeDocument(doc.Name)
# The returns: jambs 108 x 200 over 900-108 .. 2400+108, head and sill 1200 x 200 x 108.
returns = 2 * 108 * 200 * (1500 + 2 * 108) + 2 * 1200 * 200 * 108
brick, insulation, block = (c - p for c, p in zip(volumes['closed'], volumes['plain']))
assert abs(brick - returns) < 1 and abs(insulation + returns) < 1 and abs(block) < 1, (
    brick, insulation, block, returns)
""",
        tmp_path,
    )
    project_data["drawings"] = [
        dict(id="plan", title="Plan", kind="plan", axis="z", position_mm=1200, scale=20,
             paper="A3", detail="architectural"),
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    svg = (Path(build(settings, ws, project, ["svg"])["directory"]) / "plan.svg").read_text()
    brick = re.search(r'class="wall-layer" [^>]*data-layer="brick" d="([^"]*)"', svg).group(1)
    # Each piece of brick now turns into the jamb: more corners than a plain rectangle's.
    assert all(piece.count(" L ") > 4 for piece in brick.split("Z") if piece.strip()), brick


def test_a_ground_plan_draws_the_sites_planting_under_the_building(settings, project_data):
    """Vectorworks' planting plan look (tetragon.landscape): the ground floor's plan draws the
    site's lawn, hedge and trees (each canopy over its shadow) first, under the building, the
    view framed round them while its overall dimensions stay the building's; a plan of an
    upper level draws none."""
    project_data["trees"] = [
        {"id": "t1", "position": [1500, -4500], "crown_radius_mm": 2400, "species": "linden"},
        {"id": "t2", "position": [8200, -2600], "crown_radius_mm": 1500, "species": "blossom"},
    ]
    project_data["plantings"] = [
        {"id": "h", "kind": "hedge", "points": [[-4000, -1200], [-500, -1200]]},
        {"id": "l", "kind": "lawn",
         "points": [[-4000, -8000], [9500, -8000], [9500, -1800], [-4000, -1800]]},
    ]  # fmt: skip
    ground = project_data["storeys"][0]
    project_data["storeys"].append({"id": "first", "name": "First",
                                    "elevation_mm": ground["height_mm"], "height_mm": 3000})  # fmt: skip
    project_data["elements"].append({**project_data["elements"][0], "id": "upper",
                                     "storey": "first"})  # fmt: skip
    plan = dict(kind="plan", axis="z", scale=100, paper="A3", detail="architectural")
    project_data["drawings"] = [
        {**plan, "id": "ground", "title": "Ground", "position_mm": 1200},
        {**plan, "id": "first", "title": "First", "position_mm": ground["height_mm"] + 1200},
    ]
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    directory = Path(build(settings, ws, project, ["svg"])["directory"])
    svg = (directory / "ground.svg").read_text()
    assert svg.count('class="tree-canopy"') == 2 and 'class="landscape-lawn"' in svg
    assert svg.index('class="landscape"') < svg.index('class="cut"')  # under the building
    assert "6000 overall" in svg and "13500 overall" not in svg
    assert 'class="landscape"' not in (directory / "first.svg").read_text()


def test_a_cropped_plan_tags_its_rooms_with_their_own_areas(settings):
    """Revit's room tag in a callout or a cropped view: a room whose tag point is in the region
    is tagged there with its whole area, not the area of the part the crop leaves; a room the
    region only grazes is drawn as far as it shows but not tagged. Before, the stair, the
    living room and the hall, cut to slivers, were tagged with their slivers' areas."""
    runtime_check(
        settings,
        """
import json,sys
from pathlib import Path
from xml.etree import ElementTree
from tetragon.freecad_native import bootstrap,build_document
from tetragon.architectural_drawings import sheet
App=bootstrap()
p=json.loads(Path(sys.argv[1]).read_text())
p['elements']=[e for e in p['elements'] if e['storey']=='ground' and e['kind'] in ('wall','slab')]
plan=next(d for d in p['drawings'] if d['id']=='plan_ground')
p['drawings']=[]
doc,objects,report=build_document(p)
def texts(drawing):
    svg=sheet(objects,drawing,p)
    return [e.text for e in ElementTree.fromstring(svg).iter() if e.tag.endswith('}text')]
# x 3000..5900, y 4300..8000: the left kitchen (2260..4380 x 4560..7740, tagged at 3650, 7000)
# cut through but its tag point in; slivers of the living room, the stair and the hall.
cropped=texts(dict(plan,crop_view=True,crop_region_mm=[3000,4300,5900,8000]))
assert 'Køkken' in cropped and '6.7 m²' in cropped, cropped
assert not {'Ophold / spisestue','Trapperum','Entré'} & set(cropped), cropped
assert [t for t in cropped if (t or '').endswith('m²')]==['6.7 m²'], cropped
App.closeDocument(doc.Name)
""",
        Path("examples/presentation-study.json").resolve(),
    )


def test_saved_build_audit_rejects_gaps_stale_shapes_and_archive_traversal(settings, project):

    report = build(
        settings,
        Workspace(settings.workspace),
        Workspace(settings.workspace).save(project),
        ["fcstd"],
    )
    runtime_check(
        settings,
        r"""
import sys,json,zipfile,shutil
from pathlib import Path
from types import SimpleNamespace
from tetragon.freecad_native import bootstrap
App=bootstrap()
import Part
from tetragon.native_audit import read_build_shapes,check_connections
root=Path(sys.argv[1]);objects,project,report,provenance=read_build_shapes(root)
assert len(objects)==2 and provenance['source_fcstd_sha256']
# A roof touching at one corner must not pass coverage for the rest of the wall.
a=Part.makeBox(100,100,100)
b=Part.makeBox(10,100,10,App.Vector(0,0,100))
shapes={'wall':SimpleNamespace(Shape=a),'cap':SimpleNamespace(Shape=b)}
pair={'a':'wall','b':'cap','max_gap_mm':.001}
assert check_connections(shapes,{'pairs':[pair]})['passed']
probe={'id':'wall-top','targets':['cap'],'points_mm':[[5,50,100],[95,50,100]],'tolerance_mm':.001}
assert not check_connections(shapes,{'probes':[probe]})['passed']
coverage=dict(id='top-area',source='wall',targets=['cap'],axis='z',position_mm=100)
try:check_connections(shapes,{'coverage':[dict(coverage,targets=['wall'])]})
except ValueError:pass
else:raise AssertionError('Self coverage passed')
partial=check_connections(shapes,{'coverage':[coverage]})
assert not partial['passed'] and abs(partial['checks'][0]['uncovered_mm2']-9000)<1e-6
shapes['cap'].Shape=Part.makeBox(100,100,10,App.Vector(0,0,100))
assert check_connections(shapes,{'pairs':[pair],'probes':[probe],'coverage':[coverage]})['passed']
assert not check_connections(shapes,{})['passed']
try:check_connections(shapes,{'pairs':[dict(pair,b='missing')]})
except ValueError:pass
else:raise AssertionError('Unknown ID passed')
# Corrupt copies only. The original fixture stays immutable.
copy=root.parent/'corrupt';shutil.copytree(root,copy)
r=json.loads((copy/'report.json').read_text());r['elements'][0]['bounds_mm'][0]+=1
(copy/'report.json').write_text(json.dumps(r))
try:read_build_shapes(copy)
except ValueError as e:assert 'differs from build report' in str(e)
else:raise AssertionError('Stale report passed')
(copy/'report.json').write_text((root/'report.json').read_text())
with zipfile.ZipFile(root/'building.FCStd') as z:members={n:z.read(n) for n in z.namelist()}
from xml.etree import ElementTree as ET
xml=ET.fromstring(members['Document.xml'])
for o in xml.findall('./ObjectData/Object'):
 props=o.find('Properties')
 if props.find("Property[@name='TetragonId']/String") is not None:
  props.find("Property[@name='Shape']/Part").set('file','../outside.brp');break
members['Document.xml']=ET.tostring(xml)
with zipfile.ZipFile(copy/'building.FCStd','w') as z:
 for n,data in members.items():z.writestr(n,data)
try:read_build_shapes(copy)
except ValueError as e:assert 'member name' in str(e)
else:raise AssertionError('Archive traversal passed')
""",
        report["directory"],
    )


def test_explicit_wall_roof_trim_is_live_and_survives_reopen(settings, project_data, tmp_path):
    import json

    project_data["elements"][0]["trim_by"] = ["roof"]
    project_data["elements"].append(
        dict(
            kind="slab",
            id="roof",
            storey="ground",
            outline=[[500, -300], [5500, -300], [5500, 300], [500, 300]],
            base_mm=2500,
            thickness_mm=1000,
        )
    )
    project = Project.model_validate(project_data)
    runtime_check(
        settings,
        r"""
import sys,json
from tetragon.freecad_native import bootstrap,build_document
App=bootstrap()
p=json.loads(sys.argv[1]);doc,objects,report=build_document(p)
wall,roof=objects['wall'],objects['roof']
assert wall.Shape.common(roof.Shape).Volume<1, 'Roof intersects trimmed wall'
from tetragon.ifc_export import export_ifc
from pathlib import Path
export_ifc(doc,objects,p,Path(sys.argv[2]).with_suffix('.ifc'))
import ifcopenshell
model=ifcopenshell.open(str(Path(sys.argv[2]).with_suffix('.ifc')))
assert len(model.by_type('IfcWall'))==1 and len(model.by_type('IfcSlab'))==1 and len(model.by_type('IfcWindow'))==1
import ifcopenshell.geom,ifcopenshell.util.shape
mesh=ifcopenshell.geom.create_shape(ifcopenshell.geom.settings(),model.by_type('IfcWall')[0])
assert abs(ifcopenshell.util.shape.get_volume(mesh.geometry)-wall.Shape.Volume/1e9)<1e-5
assert [o.TetragonId for o in wall.TrimBy]==['roof']
volume=wall.Shape.Volume
roof.StoreyElevation=100;doc.recompute()
assert wall.Shape.Volume>volume
assert wall.Shape.common(roof.Shape).Volume<1
name=doc.Name;doc.saveAs(sys.argv[2]);App.closeDocument(name)
doc=App.openDocument(sys.argv[2]);doc.recompute()
wall=doc.getObject('Tg_wall');roof=doc.getObject('Tg_roof')
assert [o.TetragonId for o in wall.TrimBy]==['roof']
assert wall.Shape.common(roof.Shape).Volume<1
roof.StoreyElevation=200;doc.recompute()
assert wall.Shape.Volume>volume
assert wall.Shape.common(roof.Shape).Volume<1
App.closeDocument(doc.Name)
""",
        json.dumps(project.model_dump(mode="json")),
        tmp_path / "trim.FCStd",
    )


def test_arched_window_has_a_round_head_cut_through_its_top_lights(
    settings, project_data, tmp_path
):
    """A round-headed window, an old street front's ground floor's: three bays with sashes and
    top lights under a 500 mm arch. Its frame follows the head (no corner left above the
    arch), its top lights' sashes and glass are cut to it, the panes below stay as they were;
    the wall stays whole in the spandrels and its IFC void follows the arch."""
    import json

    project_data["elements"][1].update(
        width_mm=1300, height_mm=2200, sill_mm=500, columns=3, rows=2, row_ratios=[3, 1],
        sash_mm=50, depth_mm=80, arch_rise_mm=500,
    )  # fmt: skip
    p = Project.model_validate(project_data)
    plain = p.model_dump(mode="json")
    del plain["elements"][1]["arch_rise_mm"]
    runtime_check(
        settings,
        r"""
import sys,json
from tetragon.freecad_native import bootstrap,build_document
App=bootstrap()
p=json.loads(sys.argv[1]);plain=json.loads(sys.argv[2])
doc,objects,report=build_document(p);obj=objects['window'];s=obj.Shape
assert report['valid'] and s.isValid()
doc2,objects2,_=build_document(plain);r=objects2['window'].Shape
# Frame, then each pane's sash and glass (column by column, bottom row first): the same
# solids as the rectangular window.
assert len(s.Solids)==len(r.Solids)==13, (len(s.Solids),len(r.Solids))
x0,z0=1000,500
assert not s.isInside(App.Vector(x0+15,0,z0+2190),1e-6,True), 'Rectangular corner above the arch'
assert s.isInside(App.Vector(x0+650,0,z0+2190),1e-6,True), 'No frame at the crown'
assert any(type(e.Curve).__name__=='Circle' for e in s.Solids[0].Edges)
# The top lights' sashes and glass are cut to the frame's inner arch; the panes below match.
assert s.Volume<r.Volume
for i in (1,2,5,6,9,10):
    assert abs(s.Solids[i].Volume-r.Solids[i].Volume)<1e-6, i
for i in (3,4,7,8,11,12):
    assert s.Solids[i].Volume<r.Solids[i].Volume, i
    assert any(type(e.Curve).__name__=='Circle' for e in s.Solids[i].Edges), i
assert all(type(e.Curve).__name__!='Circle' for e in s.Solids[2].Edges)
w=objects['wall'].Shape
assert w.isInside(App.Vector(x0+15,0,z0+2190),1e-6,True), 'Wall cut square above the arch'
assert not w.isInside(App.Vector(x0+650,0,z0+2190),1e-6,True)
assert s.common(w).Volume<1
from tetragon.ifc_export import export_ifc
from pathlib import Path
export_ifc(doc,objects,p,Path(sys.argv[3]))
import ifcopenshell
model=ifcopenshell.open(sys.argv[3])
(void,)=[o for o in model.by_type('IfcOpeningElement') if o.Name=='window opening']
profile=void.Representation.Representations[0].Items[0].SweptArea
assert profile.is_a('IfcArbitraryClosedProfileDef'), profile.is_a()
xy=[tuple(q.Coordinates) for q in profile.OuterCurve.Points]
assert abs(max(y for _,y in xy)-2.2)<1e-9 and (0.0,2.2) not in xy
""",
        json.dumps(p.model_dump(mode="json")),
        json.dumps(plain),
        tmp_path / "window.ifc",
    )


def test_arched_door_has_curved_frame_and_glass_with_live_rise(settings, project_data, tmp_path):
    import json

    project_data["elements"].append(
        dict(
            kind="door",
            id="arch",
            storey="ground",
            host="wall",
            offset_mm=3000,
            width_mm=1200,
            height_mm=2800,
            depth_mm=128,
            frame_mm=55,
            door_type="glazed",
            leaves=1,
            leaf_frame_mm=85,
            bottom_panel_mm=1050,
            transom_height_mm=750,
            arch_rise_mm=600,
        )
    )
    p = Project.model_validate(project_data)
    runtime_check(
        settings,
        r"""
import sys,json
from tetragon.freecad_native import bootstrap,build_document
App=bootstrap()
from tetragon.render_mesh import material_role
p=json.loads(sys.argv[1]);doc,objects,_=build_document(p);obj=objects['arch'];s=obj.Shape
assert len(s.Solids)==5
assert not s.isInside(App.Vector(3010,0,2790),1e-6,True), 'Rectangular corner remains above arch'
assert s.isInside(App.Vector(3600,0,2790),1e-6,True)
assert s.Solids[4].isInside(App.Vector(3600,0,2600),1e-6,True)
assert not s.Solids[4].isInside(App.Vector(3150,0,2600),1e-6,True)
assert any(type(e.Curve).__name__=='Circle' for e in s.Solids[0].Edges)
assert any(type(e.Curve).__name__=='Circle' for e in s.Solids[4].Edges)
assert [material_role(p['elements'][-1],i,5) for i in range(5)]==['joinery','joinery','glass','joinery','glass']
# The wall's opening follows the arch: solid wall in the spandrels beside the crown, no
# rectangular hole round the frame (user, 2026-11-24: "fix buet dør top cuts").
w=objects['wall'].Shape
assert w.isInside(App.Vector(3010,0,2790),1e-6,True), 'Wall cut square above the arch'
assert w.isInside(App.Vector(4190,0,2790),1e-6,True), 'Wall cut square above the arch'
assert not w.isInside(App.Vector(3600,0,2790),1e-6,True)
assert not w.isInside(App.Vector(3010,0,2100),1e-6,True)
assert obj.Shape.common(w).Volume<1
from tetragon.ifc_export import export_ifc
from pathlib import Path
export_ifc(doc,objects,p,Path(sys.argv[2]))
import ifcopenshell
model=ifcopenshell.open(sys.argv[2]);product=model.by_type('IfcDoor')[0]
assert product.Representation.Representations[0].RepresentationType=='Tessellation'
# Its IfcOpeningElement voids the wall to the arch too, not a rectangle round it.
(void,)=[o for o in model.by_type('IfcOpeningElement') if o.Name=='arch opening']
profile=void.Representation.Representations[0].Items[0].SweptArea
assert profile.is_a('IfcArbitraryClosedProfileDef'), profile.is_a()
xy=[tuple(p.Coordinates) for p in profile.OuterCurve.Points]
assert abs(max(y for _,y in xy)-2.8)<1e-9 and (0.0,2.8) not in xy and (1.2,2.8) not in xy
assert any(abs(x-0.6)<1e-6 and abs(y-2.8)<1e-6 for x,y in xy)
volume=s.Volume;obj.ArchRise=450;doc.recompute()
assert obj.Shape.isValid() and len(obj.Shape.Solids)==5 and abs(obj.Shape.Volume-volume)>1
assert obj.Shape.common(objects['wall'].Shape).Volume<1
App.closeDocument(doc.Name)
""",
        json.dumps(p.model_dump(mode="json")),
        tmp_path / "arch.ifc",
    )


def test_room_enclosure_detects_crossings_leaks_and_ambiguous_seeds(settings):
    runtime_check(
        settings,
        """
from copy import deepcopy
from tetragon.room_audit import audit_rooms
walls=[]
for i,(a,b) in enumerate([((0,0),(4000,0)),((4000,0),(4000,4000)),((4000,4000),(0,4000)),((0,4000),(0,0))]):
 walls.append(dict(id=str(i),kind='wall',storey='f',start=a,end=b,thickness_mm=200,height_mm=3000,base_mm=0,layers=[],role='exterior'))
p=dict(storeys=[dict(id='f',elevation_mm=0)],elements=walls,rooms=[dict(id='room',storey='f',outline=[[50,50],[3900,50],[3900,3900],[50,3900]])])
before=deepcopy(p)
r=audit_rooms(p)
assert not r['passed'] and 'crosses_wall' in r['rooms'][0]['issues']
assert p==before, 'Audit mutated project'
p['rooms'][0]['outline']=r['rooms'][0]['proposed_outline']
r=audit_rooms(p)
assert r['passed'] and abs(r['rooms'][0]['area_m2']-14.44)<1e-6
p['rooms'].append(dict(p['rooms'][0],id='duplicate'))
r=audit_rooms(p)
assert not r['passed'] and all('shared_enclosure' in x['issues'] and x['proposed_outline'] is None for x in r['rooms'])
p['rooms']=p['rooms'][:1];p['elements']=walls[:3]
r=audit_rooms(p)
assert not r['passed'] and 'open_to_exterior' in r['rooms'][0]['issues']
""",
    )


def test_audit_require_clear_fails_on_findings_without_changing_default(settings, tmp_path):
    project = Project.model_validate(
        dict(
            id="clash",
            name="Clash fixture",
            storeys=[dict(id="f", name="Floor", elevation_mm=0, height_mm=3000)],
            elements=[
                dict(
                    id=id,
                    kind="slab",
                    storey="f",
                    outline=[[0, 0], [1000, 0], [1000, 1000], [0, 1000]],
                    thickness_mm=200,
                )
                for id in ["a", "b"]
            ],
        )
    )
    workspace = Workspace(settings.workspace)
    workspace.save(project)
    report = build(settings, workspace, project, ["fcstd"])
    runtime_check(
        settings,
        """
import importlib.util,sys,json
from pathlib import Path
s=importlib.util.spec_from_file_location('audit',sys.argv[1]);m=importlib.util.module_from_spec(s);s.loader.exec_module(m)
build,out=Path(sys.argv[2]),Path(sys.argv[3])
for name,flags,expected in [('default',[],0),('gate',['--require-clear'],1)]:
 target=out/(name+'.json');sys.argv=['audit',str(build),str(target),'--scan-storey','all',*flags]
 assert m.main()==expected
 result=json.loads(target.read_text());assert result['intersection_scan']['status']=='requires_review'
 assert len(result['intersection_scan']['findings'])==1
""",
        Path("scripts/audit_build.py").resolve(),
        report["directory"],
        tmp_path,
    )


def test_audit_reuse_and_workers_find_what_a_full_audit_finds(settings, tmp_path):
    def slab(id, x, y, size=1000):
        outline = [[x, y], [x + size, y], [x + size, y + size], [x, y + size]]
        return dict(id=id, kind="slab", storey="f", outline=outline, thickness_mm=200)

    def project(elements):
        return Project.model_validate(
            dict(
                id="reuse",
                name="Reuse fixture",
                storeys=[dict(id="f", name="Floor", elevation_mm=0, height_mm=3000)],
                elements=elements,
            )
        )

    workspace = Workspace(settings.workspace)
    first = project(
        [slab("a", 0, 0), slab("b", 500, 0), slab("c", 3000, 0), slab("d", 6000, 0)]
        + [slab("e", 3400, 300), slab("g", 8000, 0), slab("h", 8500, 0)]
    )
    workspace.save(first)
    old = build(settings, workspace, first, ["fcstd"])
    # b moves, d goes, f is new; e now comes before c (the same BReps in the other order).
    second = workspace.save(
        project(
            [slab("a", 0, 0), slab("b", 300, 200), slab("e", 3400, 300), slab("c", 3000, 0)]
            + [slab("f", 200, 600, 600), slab("g", 8000, 0), slab("h", 8500, 0)]
        ),
        workspace.load("reuse").revision,
    )
    new = build(settings, workspace, second, ["fcstd"])
    script = Path("scripts/audit_build.py").resolve()
    env = {k: v for k, v in os.environ.items() if k in {"HOME", "PATH", "TMPDIR", "LANG"}}
    env.update(PYTHONPATH=str(script.parents[1] / "src"), QT_QPA_PLATFORM="offscreen")

    def audit(build_report, name, *flags, workers_from=None):
        out = tmp_path / f"{name}.json"
        run_env = dict(env, TETRAGON_AUDIT_PARALLEL_MIN=str(workers_from or 1000))
        result = subprocess.run(
            [str(settings.freecad_python), str(script), build_report["directory"], str(out)]
            + ["--scan-storey", "all", *map(str, flags)],
            env=run_env,
            capture_output=True,
            text=True,
            timeout=300,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        return json.loads(out.read_text())

    previous = audit(old, "old")
    full = audit(new, "full")
    pairs = {(f["a"], f["b"]) for f in full["intersection_scan"]["findings"]}
    assert pairs == {("a", "b"), ("a", "f"), ("b", "f"), ("e", "c"), ("g", "h")}
    assert audit(new, "workers", "--jobs", 2, workers_from=1) == full
    for name, flags in [("reuse", []), ("reuse-workers", ["--jobs", 2])]:
        reused = audit(new, name, "--reuse", tmp_path / "old.json", *flags, workers_from=1)
        assert {k: v for k, v in reused.items() if k != "reuse"} == full
        assert reused["reuse"]["previous_build_id"] == previous["build_id"]
        # Only g-h is unchanged in the same order; e-c is in the other order, the rest changed.
        counts = reused["reuse"]
        assert counts["unchanged_elements"] == 5
        assert (counts["reused_contacts"], counts["recomputed_contacts"]) == (1, 4)


def test_sales_view_workers_write_the_same_views(settings, tmp_path, project_data):
    project_data["drawings"] = [
        dict(id=id, title=id, kind="plan", axis="z", position_mm=z, detail="architectural")
        for id, z in [("plan_low", 1200), ("plan_high", 2400)]
    ]
    project = Project.model_validate(project_data)
    workspace = Workspace(settings.workspace)
    workspace.save(project)
    report = build(settings, workspace, project, ["fcstd", "svg"])
    (tmp_path / "build.json").write_text(json.dumps(report))
    script = Path("scripts/export_sales_views.py").resolve()
    env = {k: v for k, v in os.environ.items() if k in {"HOME", "PATH", "TMPDIR", "LANG"}}
    env.update(PYTHONPATH=str(script.parents[1] / "src"), QT_QPA_PLATFORM="offscreen")
    packs = {}
    for name, flags in [("one", []), ("workers", ["--jobs", "2"])]:
        result = subprocess.run(
            [str(settings.freecad_python), str(script), str(tmp_path / "build.json")]
            + [str(tmp_path / name), "--approximate-only", *flags],
            env=env,
            capture_output=True,
            text=True,
            timeout=300,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        packs[name] = tmp_path / name
    one, workers = (json.loads((packs[n] / "manifest.json").read_text()) for n in packs)
    assert [v["id"] for v in one["views"]] == ["plan_low", "plan_high"]
    for view in one["views"]:
        svg = view["id"] + ".svg"
        assert (packs["one"] / svg).read_bytes() == (packs["workers"] / svg).read_bytes()

    # Qt's PDF writer stamps each file with its time and a new document ID, so two runs of one
    # export differ there too; everything else is the same.
    def stamps_removed(pdf):
        pdf = re.sub(rb"D:\d{14}[+-]\d\d'\d\d'", b"D:", pdf)
        pdf = re.sub(rb"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d", b"T", pdf)
        pdf = re.sub(rb"uuid:[0-9a-fA-F-]{36}", b"uuid:", pdf)
        return re.sub(rb"<[0-9a-fA-F]{72}>", b"<>", pdf)

    def without_pdf_digests(manifest):
        return {**manifest, "views": [{**v, "sha256": None} for v in manifest["views"]]}

    assert without_pdf_digests(one) == without_pdf_digests(workers)
    for view in one["views"]:
        a, b = (stamps_removed((packs[n] / view["file"]).read_bytes()) for n in packs)
        assert a == b


def test_component_audit_distinguishes_touching_layers_from_floor_islands(settings):
    runtime_check(
        settings,
        """
from tetragon.freecad_native import bootstrap
bootstrap()
import Part
from FreeCAD import Vector
from types import SimpleNamespace
from tetragon.native_audit import check_connections
base=Part.makeBox(1000,1000,210)
finish=Part.makeBox(1000,1000,30,Vector(0,0,210))
island=Part.makeBox(1000,10,240,Vector(0,2000,0))
objects={'floor':SimpleNamespace(Shape=Part.makeCompound([base,finish,island]))}
checks={'components':[dict(id='floor-integrity',elements=['floor'],max_components=1,tolerance_mm=.01)]}
r=check_connections(objects,checks)
assert not r['passed'] and r['checks'][0]['component_count']==2
objects['floor'].Shape=Part.makeCompound([base,finish])
r=check_connections(objects,checks)
assert r['passed'] and r['checks'][0]['component_count']==1
""",
    )


def test_closed_stair_flight_has_full_riser_bearing_and_no_overlapping_parts(settings):
    import json
    import math

    from tetragon.stair_details import closed_stair_flight_parts

    projects = []
    for angle in [0, 45, 180]:
        a = math.radians(angle)
        c, s = math.cos(a), math.sin(a)

        def pt(x, y, c=c, s=s):
            return [c * x - s * y, s * x + c * y]

        parts = closed_stair_flight_parts(
            "stair", "f", [0, 0, 0], {"status": "design"}, rotation_deg=angle
        )
        supports = []
        for name, y0, y1, z in [("lower", -500, 18, -70), ("upper", 2520, 3020, 1430)]:
            supports.append(
                dict(
                    id=name,
                    kind="slab",
                    storey="f",
                    outline=[pt(x, y) for x, y in [(-60, y0), (1040, y0), (1040, y1), (-60, y1)]],
                    base_mm=z,
                    thickness_mm=70,
                )
            )
        for part in parts:
            if "stringer" in part["id"]:
                part["trim_by"] = ["lower", "upper"]
        projects.append(
            Project.model_validate(
                dict(
                    id="test",
                    name="Stair test",
                    storeys=[dict(id="f", name="Floor", elevation_mm=0, height_mm=3000)],
                    elements=parts + supports,
                )
            ).model_dump(mode="json")
        )
    runtime_check(
        settings,
        """
import json,sys,itertools
from tetragon.freecad_native import bootstrap,build_document
from tetragon.native_audit import check_connections
App=bootstrap()
for project in json.loads(sys.argv[1]):
 doc,objects,report=build_document(project)
 checks={'coverage':[]}
 for n in range(9):
  id='stair_riser_'+str(n);prev='lower' if n==0 else 'stair_tread_'+str(n-1)
  checks['coverage'].append(dict(id=id,source=id,targets=[prev],axis='z',position_mm=objects[id].Shape.BoundBox.ZMin,max_uncovered_mm2=1))
 assert check_connections(objects,checks)['passed']
 for a,b in itertools.combinations(objects.values(),2):
  if a.Shape.BoundBox.intersect(b.Shape.BoundBox):assert a.Shape.common(b.Shape).Volume<1, (a.TetragonId,b.TetragonId)
 App.closeDocument(doc.Name)
""",
        json.dumps(projects),
    )


def test_native_materials_follow_specification_across_primitive_types(settings):
    runtime_check(
        settings,
        """
import json
from types import SimpleNamespace
from tetragon.freecad_native import bootstrap, style_object
bootstrap()
import Part
def styled(kind, material, **extra):
 shape=Part.makeBox(10,20,30)
 obj=SimpleNamespace(Specification=json.dumps(dict(kind=kind,material=material,**extra)),
                     Shape=shape,ViewObject=SimpleNamespace())
 style_object(obj)
 return obj.ViewObject
zinc=[styled(kind,'Zinc dormer').ShapeColor for kind in ['roof','wall','sweep']]
assert zinc[0]==zinc[1]==zinc[2], zinc
slate=[styled(kind,'Slate roof').ShapeColor for kind in ['roof','sweep']]
assert slate[0]==slate[1] and slate[0]!=zinc[0], slate
wood=styled('slab','Timber stair tread')
assert wood.ShapeColor!=styled('slab','Concrete').ShapeColor
glass=styled('sweep','Rooflight glass',display_color='#ff0000')
assert glass.ShapeColor!=styled('sweep','Painted steel',display_color='#ff0000').ShapeColor
assert styled('roof','Zinc dormer',display_color='#123456').ShapeColor==tuple(v/255 for v in [18,52,86])
# Legacy unspecified materials retain the existing kind default.
assert styled('roof','').ShapeColor==(0.39,0.31,0.27)
""",
    )


def test_closed_winder_risers_bear_on_previous_treads_without_clashes(settings):
    import json
    import math

    from tetragon.stair_details import closed_winder_parts

    projects = []
    for angle, mirror in [(0, 1), (180, 1), (0, -1)]:
        lines = []
        c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        for i in range(19):
            a = math.radians(-45 + i * 15)
            ux, uy = math.cos(a), math.sin(a)
            r = min(750 / max(abs(ux), 1e-9), 725 / max(abs(uy), 1e-9))
            lines.append(
                [
                    [mirror * (c * x - s * y), s * x + c * y]
                    for x, y in [(ux * 110, uy * 110), (ux * r, uy * r)]
                ]
            )
        parts = closed_winder_parts("w", "f", lines, 3000, {"status": "design"})
        projects.append(
            Project.model_validate(
                dict(
                    id="stairs",
                    name="Winder",
                    storeys=[dict(id="f", name="Floor", elevation_mm=0, height_mm=3000)],
                    elements=parts,
                )
            ).model_dump(mode="json")
        )
    runtime_check(
        settings,
        """
import json,sys,itertools
from tetragon.freecad_native import bootstrap,build_document
from tetragon.native_audit import check_connections
App=bootstrap()
for project in json.loads(sys.argv[1]):
 doc,objs,report=build_document(project)
 assert len(objs)==36
 checks={'coverage':[dict(id='bearing'+str(i),source='w_riser_'+str(i),targets=['w_tread_'+str(i-1)],axis='z',position_mm=i*3000/18,max_uncovered_mm2=1) for i in range(1,18)]}
 assert check_connections(objs,checks)['passed']
 for a,b in itertools.combinations(objs.values(),2):
  if a.Shape.BoundBox.intersect(b.Shape.BoundBox):assert a.Shape.common(b.Shape).Volume<1,(a.TetragonId,b.TetragonId)
 for i in range(18):
  assert abs(objs['w_tread_'+str(i)].Shape.BoundBox.ZMax-(i+1)*3000/18)<1e-6
 App.closeDocument(doc.Name)
""",
        json.dumps(projects),
    )


def test_balcony_attachment_requires_complete_rear_face_contact(settings):
    import json

    cases = []
    for width, offset, expected in [(3000, 240, True), (1000, 240, False), (3000, 380, False)]:
        project = Project.model_validate(
            dict(
                id="contact",
                name="Contact",
                storeys=[dict(id="g", name="Ground", elevation_mm=0, height_mm=3000)],
                elements=[
                    dict(
                        id="wall",
                        kind="wall",
                        storey="g",
                        start=[0, 0],
                        end=[width, 0],
                        height_mm=3000,
                        thickness_mm=480,
                    ),
                    dict(
                        id="balcony",
                        kind="balcony",
                        storey="g",
                        origin=[0, offset],
                        base_mm=160,
                        width_mm=3000,
                    ),
                ],
            )
        )
        cases.append([project.model_dump(mode="json"), expected])
    runtime_check(
        settings,
        """
import json,sys
from tetragon.freecad_native import bootstrap,build_document
from tetragon.balcony_documentation import attachment_checks
from tetragon.native_audit import check_connections
App=bootstrap()
for p,expected in json.loads(sys.argv[1]):
 doc,objects,_=build_document(p)
 checks=attachment_checks(p,{'balcony':['wall']})
 result=check_connections(objects,checks)
 assert result['passed']==expected,result
 if p['elements'][0]['end'][0]==1000:
  assert objects['balcony'].Shape.distToShape(objects['wall'].Shape)[0]<.01
  assert next(c for c in result['checks'] if 'uncovered_mm2' in c)['uncovered_mm2']>1000
 App.closeDocument(doc.Name)
""",
        json.dumps(cases),
    )


@pytest.mark.parametrize("roof_balcony", [False, True])
def test_roof_plan_projects_above_cut_and_includes_lower_roofs(settings, roof_balcony):
    import json

    from tetragon.models import Drawing

    project = Project.model_validate(
        dict(
            id="roofs",
            name="Roofs",
            storeys=[
                dict(id="g", name="Ground", elevation_mm=0, height_mm=3000),
                dict(id="a", name="Attic", elevation_mm=3000, height_mm=3000),
            ],
            elements=[
                dict(
                    id="door",
                    kind="door",
                    storey="a",
                    host="wall",
                    offset_mm=1000,
                    width_mm=900,
                    height_mm=2100,
                ),
                dict(
                    id="wall",
                    kind="wall",
                    storey="a",
                    start=[0, 0],
                    end=[6000, 0],
                    height_mm=2500,
                    thickness_mm=300,
                ),
                dict(
                    id="roof",
                    kind="roof",
                    storey="a",
                    origin=[0, 0],
                    length_mm=6000,
                    width_mm=4000,
                    eaves_mm=2800,
                ),
                dict(
                    id="extension",
                    kind="roof",
                    storey="g",
                    origin=[6500, 0],
                    length_mm=2000,
                    width_mm=2000,
                    eaves_mm=2800,
                ),
            ],
        )
    )
    drawing = Drawing(
        id="plan",
        title="Plan",
        kind="plan",
        axis="z",
        detail="architectural",
        position_mm=4000,
        presentation={},
    )
    from tetragon.models import Balcony

    project.elements.append(
        Balcony(id="lower_balcony", storey="g", origin=[-4000, 0], width_mm=3000)
    )
    if roof_balcony:
        project.elements.append(
            Balcony(id="roof_balcony", storey="a", origin=[-4000, 6000], width_mm=3000)
        )
    runtime_check(
        settings,
        """
import json,sys
from xml.etree import ElementTree as ET
from tetragon.freecad_native import bootstrap,build_document
from tetragon.drawings import drawing_svg
App=bootstrap()
project,d=json.loads(sys.argv[1]);doc,objects,_=build_document(project)
before=drawing_svg(objects,d,project['name'],project)
d['plan_mode']='roof';d['show_rooms']=False
svg=drawing_svg(objects,d,project['name'],project);root=ET.fromstring(svg)
surfaces=[n for n in root.iter() if n.get('class')=='surface']
assert {'roof','extension'} <= {n.get('data-element') for n in surfaces}
visible={n.get('data-element') for n in surfaces}
assert 'lower_balcony' not in visible
assert ('roof_balcony' in visible)==any(e['id']=='roof_balcony' for e in project['elements'])
assert not any(n.get('class') in ('cut','room-wash','door-swing') for n in root.iter())
d['plan_mode']='cut'
assert drawing_svg(objects,d,project['name'],project)==before
d['kind']='site'
site=ET.fromstring(drawing_svg(objects,d,project['name'],project))
assert 'lower_balcony' in {n.get('data-element') for n in site.iter() if n.get('class')=='surface'}
App.closeDocument(doc.Name)
""",
        json.dumps([project.model_dump(mode="json"), drawing.model_dump(mode="json")]),
    )


@pytest.mark.parametrize("support_width,area", [(3000, 180000), (1000, 60000), (0, 0)])
def test_plan_projects_only_existing_balcony_support_ledge(settings, support_width, area):
    import json

    from tetragon.models import Drawing

    elements = [
        dict(
            id="upper",
            kind="wall",
            storey="upper",
            start=[0, 0],
            end=[3000, 0],
            thickness_mm=480,
            height_mm=3000,
            role="exterior",
        ),
        dict(
            id="balcony",
            kind="balcony",
            storey="upper",
            origin=[3000, -300],
            rotation_deg=180,
            width_mm=3000,
            base_mm=-25,
        ),
    ]
    if support_width:
        elements.append(
            dict(
                id="support",
                kind="wall",
                storey="ground",
                start=[0, 0],
                end=[support_width, 0],
                thickness_mm=600,
                height_mm=3000,
                role="exterior",
            )
        )
    project = Project.model_validate(
        dict(
            id="ledge",
            name="Ledge",
            storeys=[
                dict(id="ground", name="Ground", elevation_mm=0, height_mm=3000),
                dict(id="upper", name="Upper", elevation_mm=3000, height_mm=3000),
            ],
            elements=elements,
        )
    )
    drawing = Drawing(
        id="plan",
        title="Plan",
        kind="plan",
        axis="z",
        detail="architectural",
        position_mm=4000,
        presentation={},
    )
    runtime_check(
        settings,
        """
import json,sys
from xml.etree import ElementTree as ET
from tetragon.freecad_native import bootstrap,build_document
from tetragon.drawings import drawing_svg
App=bootstrap()
p,d,area=json.loads(sys.argv[1]);doc,objects,_=build_document(p)
volumes={id:o.Shape.Volume for id,o in objects.items()}
root=ET.fromstring(drawing_svg(objects,d,p['name'],p))
ledges=[n for n in root.iter() if n.get('data-role')=='balcony-support-ledge']
assert abs(sum(float(n.get('data-area-mm2')) for n in ledges)-area)<.01
assert all(n.get('data-element')=='balcony' for n in ledges)
assert volumes=={id:o.Shape.Volume for id,o in objects.items()}
d['plan_mode']='roof'
roof=ET.fromstring(drawing_svg(objects,d,p['name'],p))
assert not any(n.get('data-role')=='balcony-support-ledge' for n in roof.iter())
App.closeDocument(doc.Name)
""",
        json.dumps([project.model_dump(mode="json"), drawing.model_dump(mode="json"), area]),
    )


def test_wall_join_audit_skips_distant_pairs_with_identical_results(settings):
    """Joins are audited exactly, but only bounding-box neighbours pay for distToShape."""
    walls = []
    for name, dx in [("a", 0), ("b", 50000)]:
        walls += [
            dict(
                id=f"{name}_south",
                start=[dx, 0],
                end=[dx + 6000, 0],
                thickness_mm=480,
                role="exterior",
            ),
            dict(
                id=f"{name}_east",
                start=[dx + 6000, 0],
                end=[dx + 6000, 4000],
                thickness_mm=360,
                role="exterior",
            ),
            dict(
                id=f"{name}_part",
                start=[dx + 3000, 0],
                end=[dx + 3000, 3000],
                thickness_mm=120,
                role="interior",
            ),
        ]
    project = Project.model_validate(
        {
            "id": "distant",
            "name": "Distant wall clusters",
            "storeys": [{"id": "g", "name": "Ground", "elevation_mm": 0, "height_mm": 3000}],
            "elements": [dict(kind="wall", storey="g", height_mm=3000, **w) for w in walls],
        }
    )
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd"])
    runtime_check(
        settings,
        """
import itertools, sys
from tetragon.freecad_native import bootstrap
App=bootstrap(); doc=App.openDocument(sys.argv[1]); doc.recompute()
from tetragon.freecad_native import inspect_wall_joins
objects={o.TetragonId: o for o in doc.Objects if hasattr(o, 'TetragonId')}
calls=[0]
class Counted:
    def __init__(self, shape): self._s=shape
    def __getattr__(self, name):
        attr=getattr(self._s, name)
        if not callable(attr): return attr
        return lambda *args: attr(*[getattr(x, '_s', x) for x in args])
    def distToShape(self, other):
        calls[0]+=1
        return self._s.distToShape(getattr(other, '_s', other))
class View:
    def __init__(self, obj): self._o=obj; self.Shape=Counted(obj.Shape)
    def __getattr__(self, name): return getattr(self._o, name)
report=inspect_wall_joins({k: View(o) for k, o in objects.items()})
expected=sorted(sorted([a, b]) for a, b in itertools.combinations(sorted(objects), 2)
                if objects[a].Shape.distToShape(objects[b].Shape)[0] <= 1e-5)
assert sorted(sorted(c) for c in report['contacts']) == expected, (report['contacts'], expected)
assert report['valid'] and report['supported_endpoints'] == 6, report
pairs=len(objects)*(len(objects)-1)//2
assert calls[0] < pairs, (calls[0], pairs)
App.closeDocument(doc.Name)
""",
        Path(result["directory"]) / "building.FCStd",
    )


def test_distant_walls_neither_slice_nor_cut_a_wall(settings):
    """Only walls that touch a wall's end can change its envelope; distant walls cost nothing."""
    runtime_check(
        settings,
        """
import tetragon.freecad_native as native
native.bootstrap()

def wall(id, start, end, base=0, height=3000, thickness=300, role='interior'):
    return dict(id=id, kind='wall', start=start, end=end, base_mm=base, height_mm=height,
                thickness_mm=thickness, role=role, layers=[])

spec = wall('a', [0, 0], [4000, 0], role='exterior')
corner = wall('b', [4000, 0], [4000, 3000], role='exterior')
# A distant, lower-priority wall whose base and top fall inside spec's height.
distant = wall('far', [40000, 0], [40000, 3000], base=500, height=1500, thickness=120)
neighbours = [(spec, 0), (corner, 0), (distant, 0)]
footprints, envelopes = [0], []
real_footprint, real_envelope = native.wall_footprint, native.wall_envelope

def counted_footprint(*args, **kwargs):
    footprints[0] += 1
    return real_footprint(*args, **kwargs)

def counted_envelope(s, *args, **kwargs):
    envelopes.append(s['id'])
    return real_envelope(s, *args, **kwargs)

native.wall_footprint = counted_footprint
envelope = native.wall_envelope(spec, 0, neighbours)
assert footprints[0] == 1, footprints  # one height slice: the distant wall adds no stops
native.wall_envelope = counted_envelope
shape = native.wall_shape(spec, 0, [], neighbours)
assert 'far' not in envelopes, envelopes  # never built as a cutter
assert abs(shape.Volume - envelope.Volume) < 1e-6 and shape.isValid()
""",
    )


def test_plan_draws_partitions_apart_from_the_envelope_and_butted_to_it(settings, project_data):
    """Exterior walls keep the hatched cut; interior walls get a solid grey cut that stops at the
    envelope's inner face (the envelope owns the junction, as in the model)."""
    walls = [
        ("south", [0, 0], [6000, 0], "exterior", 300),
        ("east", [6000, 0], [6000, 4000], "exterior", 300),
        ("north", [6000, 4000], [0, 4000], "exterior", 300),
        ("west", [0, 4000], [0, 0], "exterior", 300),
        ("partition", [3000, 0], [3000, 4000], "interior", 100),
        ("spur", [3000, 2000], [6000, 2000], "interior", 100),
    ]
    project_data["elements"] = [
        dict(
            kind="wall",
            id=id,
            storey="ground",
            start=a,
            end=b,
            role=role,
            thickness_mm=t,
            height_mm=3000,
        )
        for id, a, b, role, t in walls
    ]
    project_data["drawings"] = [
        dict(
            id="plan",
            title="Plan",
            kind="plan",
            axis="z",
            position_mm=1200,
            scale=50,
            detail="architectural",
            presentation={},
        )
    ]
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["svg"])
    root = ElementTree.parse(Path(result["directory"]) / "plan.svg").getroot()
    cuts = {e.get("data-element"): e for e in root.iter() if e.get("class") == "cut"}
    envelope, partitions = cuts["joined-walls"], cuts["interior-walls"]
    assert partitions.get("data-wall-class") == "interior"
    assert partitions.get("fill") not in (envelope.get("fill"), "white")
    hatches = [e for e in root.iter() if e.get("class") == "material-hatch"]
    assert len(hatches) == 1, "Only the envelope is hatched"

    def extent(e):
        pts = [tuple(map(float, p)) for p in re.findall(r"(-?[\d.]+),(-?[\d.]+)", e.get("d"))]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        return max(xs) - min(xs), max(ys) - min(ys)

    # Envelope 6300 x 4300; the partitions run between the inner faces: 3700 tall, and the
    # spur reaches the east wall's inner face (3000 - 50 + 2850 = 2900 wide incl. the partition).
    assert extent(envelope) == pytest.approx((6300 / 50, 4300 / 50), abs=0.05)
    assert extent(partitions) == pytest.approx((2900 / 50, 3700 / 50), abs=0.05)
    # One fused partition outline: no seam where the spur meets the partition.
    assert partitions.get("d").count("M") == 1


def test_wall_capped_by_a_pitched_roof_follows_its_underside(settings, project_data):
    """A loft partition and a knee wall under a 45° gable: cap_by removes everything above the
    roof's underside, so each wall meets the slope without gap or overlap."""
    import json

    project_data["storeys"][0]["height_mm"] = 6000
    roof = dict(
        kind="roof",
        id="roof",
        storey="ground",
        length_mm=6000,
        width_mm=4000,
        eaves_mm=1000,
        pitch_deg=45,
        thickness_mm=200,
        overhang_mm=0,
    )
    partition = dict(
        kind="wall",
        id="partition",
        storey="ground",
        start=[3000, 0],
        end=[3000, 4000],
        height_mm=5000,
        thickness_mm=100,
        role="interior",
        cap_by=["roof"],
    )
    knee = dict(
        kind="wall",
        id="knee",
        storey="ground",
        start=[0, 800],
        end=[6000, 800],
        height_mm=5000,
        thickness_mm=100,
        role="interior",
        cap_by=["roof"],
    )
    project_data["elements"] = [roof, partition, knee]
    project = Project.model_validate(project_data).model_dump(mode="json")
    runtime_check(
        settings,
        """
import json,sys,math
from tetragon.freecad_native import bootstrap,build_document,vector
App=bootstrap();project=json.loads(sys.argv[1])
doc,objects,report=build_document(project)
assert report["valid"], report
roof=objects["roof"].Shape
for id in ("partition","knee"):
    wall=objects[id].Shape
    assert wall.isValid() and wall.Volume>0, id
    assert wall.common(roof).Volume<1, id+" overlaps the roof"
    assert wall.distToShape(roof)[0]<0.01, id+" does not reach the roof"
    assert wall.BoundBox.ZMax<roof.BoundBox.ZMax, id+" pokes through the roof"
# The partition is tallest at the ridge and lowest at the eaves; its outline follows the
# underside (eaves 1000, 45 deg, 200 mm normal thickness: underside 1000-200*sqrt(2)+d).
p=objects["partition"].Shape
under=lambda d:1000-200*math.sqrt(2)+d
assert p.isInside(vector((3000,2000,under(2000)-5)),1e-6,True)
assert not p.isInside(vector((3000,2000,under(2000)+5)),1e-6,True)
assert p.isInside(vector((3000,500,under(500)-5)),1e-6,True)
assert not p.isInside(vector((3000,500,under(500)+5)),1e-6,True)
# The knee wall runs along the slope at 800 mm in: one constant height.
k=objects["knee"].Shape
assert abs(k.BoundBox.ZMax-under(850))<0.5
""",
        json.dumps(project),
    )


def test_wall_capped_by_two_roof_slabs_at_a_ridge_leaves_no_fin(settings, project_data):
    """Two separate roof slabs meeting at a ridge (as in a middle wing): their caps touch
    in the ridge's vertical plane, and the cut must not leave a zero-thickness fin there."""
    import json

    project_data["storeys"][0]["height_mm"] = 6000
    left = dict(
        kind="sweep",
        id="left",
        storey="ground",
        path=[[0, 0, 0], [6000, 0, 0]],
        profile=[[0, 1000], [2000, 3000], [2000, 3283], [0, 1283]],
    )
    right = dict(
        kind="sweep",
        id="right",
        storey="ground",
        path=[[0, 0, 0], [6000, 0, 0]],
        profile=[[2000, 3000], [4000, 1000], [4000, 1283], [2000, 3283]],
    )
    partition = dict(
        kind="wall",
        id="partition",
        storey="ground",
        start=[3000, 100],
        end=[3000, 3900],
        height_mm=5500,
        thickness_mm=100,
        role="interior",
        cap_by=["left", "right"],
    )
    project_data["elements"] = [left, right, partition]
    project = Project.model_validate(project_data).model_dump(mode="json")
    runtime_check(
        settings,
        """
import json,sys
from tetragon.freecad_native import bootstrap,build_document
App=bootstrap();project=json.loads(sys.argv[1])
doc,objects,report=build_document(project)
assert report["valid"], report
wall=objects["partition"].Shape
# The ridge underside is at z 3000 (profile y), and nothing of the wall may stand above it.
assert wall.BoundBox.ZMax<=3000+1e-3, wall.BoundBox.ZMax
assert all(f.Area>1 for f in wall.Faces), "degenerate face"
for id in ("left","right"):
    assert wall.common(objects[id].Shape).Volume<1, id
""",
        json.dumps(project),
    )


def test_capped_wall_left_standing_above_its_roofs_fails_the_build(settings, project_data):
    """Where no listed roof lies over part of a capped wall (a roof missing from cap_by, or a
    crack between facets), the wall would stand to its full height there: a fin that passes the
    validity and clash checks. The build must refuse it, naming the wall."""
    import json

    project_data["storeys"][0]["height_mm"] = 6000
    roof = dict(
        kind="sweep",
        id="half",
        storey="ground",
        path=[[0, 0, 0], [3000, 0, 0]],
        profile=[[0, 1000], [2000, 3000], [2000, 3283], [0, 1283]],
    )
    # The wall runs on past the roof's end at x 3000, where nothing caps it.
    wall = dict(
        kind="wall",
        id="partition",
        storey="ground",
        start=[1000, 1000],
        end=[5000, 1000],
        height_mm=5000,
        thickness_mm=100,
        role="interior",
        cap_by=["half"],
    )
    project_data["elements"] = [roof, wall]
    project = Project.model_validate(project_data).model_dump(mode="json")
    runtime_check(
        settings,
        """
import json,sys
from tetragon.freecad_native import bootstrap,build_document
App=bootstrap();project=json.loads(sys.argv[1])
try:
    build_document(project)
except ValueError as error:
    assert "partition" in str(error) and "above its capping" in str(error), error
else:
    raise AssertionError("an uncapped part of the wall was accepted")
""",
        json.dumps(project),
    )


def test_technical_sheets_are_drawn_again_from_an_immutable_build(settings, project_data):
    """A build's technical sheets are reissued with the current drawing code without a rebuild.
    With no override every sheet equals the build's own; an issue override changes only the
    title-block issue, never the printed model revision; the build itself is left untouched."""
    import hashlib
    import json

    issue = dict(detail="architectural", revision_label="P01", issue_date="2026-11-01")
    project_data["drawings"] = [
        dict(id="plan", title="Plan", kind="plan", axis="z", position_mm=1200, **issue),
        dict(
            id="front",
            title="Front",
            kind="elevation",
            axis="y",
            direction=-1,
            position_mm=-1000,
            presentation={},
            **issue,
        ),
        dict(id="outline", title="Outline", kind="plan", axis="z", position_mm=1200),
    ]
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd", "svg", "pdf"])
    source = Path(result["directory"])
    (settings.workspace / "build.json").write_text(json.dumps(result))

    def snapshot():
        return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in source.iterdir()}

    before = snapshot()
    env = {key: value for key, value in os.environ.items() if key in {"HOME", "PATH", "TMPDIR"}}
    env.update(PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
    env.update(QT_QPA_PLATFORM="offscreen")
    script = Path(__file__).resolve().parents[1] / "scripts/export_technical_sheets.py"

    def export(name, *options):
        output = settings.workspace / name
        process = subprocess.run(
            [
                str(settings.freecad_python),
                str(script),
                str(settings.workspace / "build.json"),
                str(output),
                *options,
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=300,
        )
        assert process.returncode == 0, process.stdout + process.stderr
        return output, json.loads((output / "manifest.json").read_text())

    same, manifest = export("same")
    assert [s["id"] for s in manifest["sheets"]] == ["plan", "front", "outline"]
    assert manifest["build_id"] == result["build_id"]
    for sheet in manifest["sheets"]:
        assert (same / f"{sheet['id']}.svg").read_text() == (
            source / f"{sheet['id']}.svg"
        ).read_text()
        assert sheet["svg_sha256"] == sheet["build_svg_sha256"]
        assert (same / sheet["file"]).read_bytes().startswith(b"%PDF")
    assert (same / "drawing-set.pdf").read_bytes().startswith(b"%PDF")
    reissued, manifest = export("reissued", "--revision-label", "P07", "--issue-date", "2026-11-18")
    assert manifest["revision_label"] == "P07" and manifest["issue_date"] == "2026-11-18"
    for id in ("plan", "front"):
        old, new = (source / f"{id}.svg").read_text(), (reissued / f"{id}.svg").read_text()
        assert "P07" in new and "P01" not in new and "2026-11-18" in new
        assert f"model rev. {project.revision}" in new or id == "front"
        assert new.replace("P07", "P01").replace("2026-11-18", "2026-11-01") == old
    assert snapshot() == before


def test_frosted_screen_is_drawn_opaque_and_light_in_front_of_the_facade(settings):
    runtime_check(
        settings,
        """
import json
from types import SimpleNamespace
from tetragon.freecad_native import bootstrap, style_object
App=bootstrap()
import Part
from PySide import QtGui,QtCore,QtSvg
from tetragon.presentation import coloured_faces
# A frosted privacy screen (matteret glas) 500 mm in front of a rendered facade.
wall=Part.makeBox(4000,300,3000)
screen=Part.makeBox(1000,10,1800,App.Vector(1000,-500,0))
objects={'w':SimpleNamespace(Shape=wall),'s':SimpleNamespace(Shape=screen)}
specs={'w':{'kind':'wall','role':'exterior','material':'Rendered masonry'},
 's':{'kind':'sweep','material':'Frosted laminated glass privacy screen'}}
style=dict(wall_color='#d9c89e',roof_color='#ba704d',joinery_color='#51473b',
 glass_color='#c6d3d1',surface_patterns=False,glazing_shading=True)
paper=lambda p:(20+p[0]/10,400-p[2]/10)
path=lambda ps,close=False:'M '+' L '.join(f'{x},{y}' for x,y in ps)+(' Z' if close else '')
content=coloured_faces(objects,specs,dict(kind='elevation',axis='y',direction=-1,presentation=style),paper,path)
screen_paths=[g for g in content.split('<g ')[1:] if 'data-element="s"' in g]
# Not see-through glass: no translucent tone and no glass gradient.
assert screen_paths and not any('fill-opacity' in g or 'glass-tone' in g for g in screen_paths)
svg=f'<svg xmlns="http://www.w3.org/2000/svg" width="440" height="420" viewBox="0 0 440 420">{content}</svg>'
app=QtGui.QApplication.instance() or QtGui.QApplication([])
image=QtGui.QImage(440,420,QtGui.QImage.Format_ARGB32);image.fill(QtGui.QColor('white'))
painter=QtGui.QPainter(image);QtSvg.QSvgRenderer(QtCore.QByteArray(svg.encode())).render(painter);painter.end()
rgb=lambda x,y:(lambda c:(c.red(),c.green(),c.blue()))(image.pixelColor(int(x),int(y)))
facade, panel = rgb(*paper((3000,0,900))), rgb(*paper((1500,0,900)))
# The panel covers the facade behind it and reads lighter than it.
assert panel!=facade and min(panel)>200 and sum(panel)>sum(facade),(panel,facade)
def styled(material):
 obj=SimpleNamespace(Specification=json.dumps(dict(kind='sweep',material=material)),
                     Shape=Part.makeBox(10,20,30),ViewObject=SimpleNamespace())
 style_object(obj)
 return obj.ViewObject.ShapeColor
frosted,clear=styled('Frosted glass privacy screen'),styled('Glass privacy screen')
assert frosted!=clear and min(frosted)>0.8,(frosted,clear)
""",
    )


@pytest.mark.parametrize("height", [4, 40])
def test_joint_too_thin_for_a_pixel_still_paints_over_the_wall_behind_it(settings, height):
    runtime_check(
        settings,
        """
import sys
from types import SimpleNamespace
from tetragon.freecad_native import bootstrap
App=bootstrap()
import Part
from tetragon.presentation import coloured_faces
# A rusticated stue: joints 2 mm proud of the facade and 4 mm tall, under a pixel at
# 1:150 (and 40 mm, which covers pixel centres: exactly 2 mm proud, it must still count). The
# wall paints only after a face it hides; a slanted strip running out from behind its end
# has a nearer key than the joints, and the joints must not paint before the wall.
height=float(sys.argv[1])
wall=Part.makeBox(4000,300,3000,App.Vector(0,-300,0))
joint=Part.makeBox(3000,2,height,App.Vector(0,-302,1200))
strip=Part.makePolygon([App.Vector(3500,-100,0),App.Vector(5000,-600,0),App.Vector(5000,-600,3000),
 App.Vector(3500,-100,3000),App.Vector(3500,-100,0)])
objects={'w':SimpleNamespace(Shape=wall),'j':SimpleNamespace(Shape=joint),
 'x':SimpleNamespace(Shape=Part.Face(strip).extrude(App.Vector(0,10,0)))}
specs={'w':{'kind':'wall','role':'exterior','material':'Rendered facade'},
 'j':{'kind':'sweep','material':'Rendered rustication joint','display_color':'#727275'},
 'x':{'kind':'sweep','material':'Rendered screen wall'}}
style=dict(wall_color='#d9c89e',roof_color='#ba704d',joinery_color='#51473b',
 glass_color='#c6d3d1',surface_patterns=False)
paper=lambda p:(20+p[0]/150,200-p[2]/150)
path=lambda ps,close=False:'M '+' L '.join(f'{x:.4f},{y:.4f}' for x,y in ps)+(' Z' if close else '')
content=coloured_faces(objects,specs,dict(kind='elevation',axis='y',direction=-1,presentation=style),paper,path)
groups=content.split('<g ')[1:]
first=lambda id:next(i for i,g in enumerate(groups) if f'data-element="{id}"' in g)
last=lambda id:max(i for i,g in enumerate(groups) if f'data-element="{id}"' in g)
assert first('x')<first('w'),'the wall hides the strip, so the strip paints first'
assert last('w')<first('j'),'joint painted under the wall in front of which it stands'
""",
        height,
    )


def test_a_wall_mitred_on_a_roof_hip_keeps_no_sliver_above_it(settings, project_data):
    """A benchmark building's top storey under a 60° stand-in roof: one wall's mitred end lies
    on the hip along its corner's bisector, where the facets meet to a fraction of a
    millimetre. A sliver that thin stood to the wall's full height above the roof and the build
    refused the wall. Every capped wall now ends under its roof and clear of it."""
    import json

    fixture = json.loads(
        (Path(__file__).parent / "fixtures/capped-wall-hip-sliver.json").read_text()
    )
    project_data["storeys"] = [fixture["storey"]]
    project_data["elements"] = fixture["elements"]
    project = Project.model_validate(project_data).model_dump(mode="json")
    runtime_check(
        settings,
        """
import json,sys
from tetragon.freecad_native import bootstrap,build_document,point_above_roofs
App=bootstrap();project=json.loads(sys.argv[1])
doc,objects,report=build_document(project)
assert report["valid"], report
walls=[e for e in project["elements"] if e.get("cap_by")]
assert len(walls)>20
for spec in walls:
    wall=objects[spec["id"]].Shape
    caps=[objects[id].Shape for id in spec["cap_by"]]
    assert wall.isValid() and wall.Volume>0, spec["id"]
    assert point_above_roofs(wall,caps) is None, spec["id"]
    for id,cap in zip(spec["cap_by"],caps):
        assert wall.common(cap).Volume<1, (spec["id"],id)
""",
        json.dumps(project),
    )


def test_wall_capped_where_many_roof_facets_meet_keeps_a_valid_top(settings, project_data):
    """An angled wing: loft partition w5b under roofs C and Ae, Ae trimmed by C and S into
    three solids. Fusing every cap tool into one region gave FreeCAD an invalid region there,
    and the build failed validation; on other walls the fused region was silently empty, so
    they stood on inside the roof. The geometry is the case's, with the neighbours it needs."""
    import json

    fixture = json.loads(
        (Path(__file__).parent / "fixtures/capped-walls-angled-wing.json").read_text()
    )
    project_data["storeys"] = [fixture["storey"]]
    project_data["elements"] = fixture["elements"]
    project = Project.model_validate(project_data).model_dump(mode="json")
    runtime_check(
        settings,
        """
import json,sys
from tetragon.freecad_native import bootstrap,build_document
App=bootstrap();project=json.loads(sys.argv[1])
doc,objects,report=build_document(project)
assert report["valid"], report
walls=[e for e in project["elements"] if e.get("cap_by")]
for spec in walls:
    wall=objects[spec["id"]].Shape
    caps=[objects[id].Shape for id in spec["cap_by"]]
    assert wall.isValid() and wall.Volume>0, spec["id"]
    assert wall.BoundBox.ZMax<=max(c.BoundBox.ZMax for c in caps)+1, spec["id"]
    for id,cap in zip(spec["cap_by"],caps):
        assert wall.common(cap).Volume<1, (spec["id"],id)
""",
        json.dumps(project),
    )


def test_a_wall_whose_fused_cap_region_fails_is_still_capped(settings, project_data):
    """A church's tower front from the address pipeline, 39.5 m tall, under the stand-in roof
    over its whole outline: its mitred end lies on a hip whose facets meet a fraction of a
    millimetre apart, so the one-at-a-time cut leaves a sliver. Fusing the cap tools into one
    region raised 'Null shape' there, the wall kept its full height and the build refused it.
    The shifted cut that removes such slivers now still runs."""
    import json

    fixture = json.loads(
        (Path(__file__).parent / "fixtures/capped-wall-fuse-fails.json").read_text()
    )
    project_data["storeys"] = [fixture["storey"]]
    project_data["elements"] = fixture["elements"]
    project = Project.model_validate(project_data).model_dump(mode="json")
    runtime_check(
        settings,
        """
import json,sys
from tetragon.freecad_native import bootstrap,build_document,point_above_roofs
App=bootstrap();project=json.loads(sys.argv[1])
doc,objects,report=build_document(project)
assert report["valid"], report
wall=objects["floor_1_wall_02"].Shape
roof=objects["roof"].Shape
assert wall.isValid() and wall.Volume>0
assert wall.BoundBox.ZMax<15000, wall.BoundBox
assert point_above_roofs(wall,[roof]) is None
assert wall.common(roof).Volume<1
""",
        json.dumps(project),
    )


def test_sliver_mostly_behind_a_wall_is_not_moved_over_it(settings):
    runtime_check(
        settings,
        """
from types import SimpleNamespace
from tetragon.freecad_native import bootstrap
App=bootstrap()
import Part
from tetragon.presentation import coloured_faces
# An eave gutter: a sliver (4 mm tall, under a pixel at 1:150) running 5 m back behind a
# wall, out past the wall's end at one end, where it is in front of the wall's plane. The
# wall waits on a face it hides (as in the joint test), so only an ordering constraint could
# put the sliver after it; the few samples past the wall's end must not.
wall=Part.makeBox(4000,300,3000,App.Vector(0,-300,0))
a,b=App.Vector(4060,-320,1200),App.Vector(100,5000,1200)
sliver=Part.Face(Part.makePolygon([a,b,b+App.Vector(0,0,4),a+App.Vector(0,0,4),a]))
strip=Part.makePolygon([App.Vector(3500,-100,0),App.Vector(5000,-600,0),App.Vector(5000,-600,3000),
 App.Vector(3500,-100,3000),App.Vector(3500,-100,0)])
side=App.Vector(a.y-b.y,b.x-a.x,0);side.normalize()
objects={'w':SimpleNamespace(Shape=wall),'g':SimpleNamespace(Shape=sliver.extrude(side*2)),
 'x':SimpleNamespace(Shape=Part.Face(strip).extrude(App.Vector(0,10,0)))}
specs={'w':{'kind':'wall','role':'exterior','material':'Rendered facade'},
 'g':{'kind':'sweep','material':'Zinc gutter'},'x':{'kind':'sweep','material':'Rendered screen wall'}}
style=dict(wall_color='#d9c89e',roof_color='#ba704d',joinery_color='#51473b',
 glass_color='#c6d3d1',surface_patterns=False)
paper=lambda p:(20+p[0]/150,200-p[2]/150)
path=lambda ps,close=False:'M '+' L '.join(f'{x:.4f},{y:.4f}' for x,y in ps)+(' Z' if close else '')
content=coloured_faces(objects,specs,dict(kind='elevation',axis='y',direction=-1,presentation=style),paper,path)
groups=content.split('<g ')[1:]
first=lambda id:next(i for i,g in enumerate(groups) if f'data-element="{id}"' in g)
last=lambda id:max(i for i,g in enumerate(groups) if f'data-element="{id}"' in g)
assert first('x')<first('w')
# Only the sliver's end, out past the wall (paper x 46.67), may paint after the wall.
import re
xs=lambda g:[float(v) for v in re.findall(r'(-?[0-9.]+),-?[0-9.]+',g.split('d="')[1].split('"')[0])]
late=[g for i,g in enumerate(groups) if 'data-element="g"' in g and i>first('w')]
assert all(min(xs(g))>46.6 for g in late),'sliver behind the wall painted over it'
""",
    )


def test_sill_whose_back_edge_lies_in_the_opening_paints_over_the_wall(settings):
    runtime_check(
        settings,
        """
from types import SimpleNamespace
from tetragon.freecad_native import bootstrap
App=bootstrap()
import Part
from tetragon.presentation import coloured_faces
# Window sills: a sliver 5 mm tall on paper at 1:150, its front edge 50 mm proud of
# the wall and its long back edge 150 mm back, in the window opening along its bottom. Behind
# the wall's plane is not behind the wall there: the opening has no wall in it. The wall
# waits on a face it hides (as in the joint test), so only an ordering constraint puts the
# sliver after it.
wall=Part.makeBox(4000,300,3000,App.Vector(0,-300,0)).cut(Part.makeBox(2000,400,1000,App.Vector(1000,-350,1000)))
front=[App.Vector(1400,-350,1009),App.Vector(2600,-350,1009)]
back=[App.Vector(3100,-150,1014),App.Vector(900,-150,1014)]
top=Part.Face(Part.makePolygon(front+back+front[:1]))
strip=Part.makePolygon([App.Vector(3500,-100,0),App.Vector(5000,-600,0),App.Vector(5000,-600,3000),
 App.Vector(3500,-100,3000),App.Vector(3500,-100,0)])
objects={'w':SimpleNamespace(Shape=wall),'s':SimpleNamespace(Shape=top.extrude(App.Vector(0,0,-20))),
 'x':SimpleNamespace(Shape=Part.Face(strip).extrude(App.Vector(0,10,0)))}
specs={'w':{'kind':'wall','role':'exterior','material':'Rendered facade'},
 's':{'kind':'sweep','material':'Stone sill'},'x':{'kind':'sweep','material':'Rendered screen wall'}}
style=dict(wall_color='#d9c89e',roof_color='#ba704d',joinery_color='#51473b',
 glass_color='#c6d3d1',surface_patterns=False)
paper=lambda p:(20+p[0]/150,200-p[2]/150)
path=lambda ps,close=False:'M '+' L '.join(f'{x:.4f},{y:.4f}' for x,y in ps)+(' Z' if close else '')
content=coloured_faces(objects,specs,dict(kind='elevation',axis='y',direction=-1,presentation=style),paper,path)
groups=content.split('<g ')[1:]
first=lambda id:next(i for i,g in enumerate(groups) if f'data-element="{id}"' in g)
last=lambda id:max(i for i,g in enumerate(groups) if f'data-element="{id}"' in g)
assert first('x')<first('w')
# The sloped top (z 1009-1014, paper y 193.27-193.24; its front and end faces reach z 989,
# y 193.41) follows the wall.
tops=[i for i,g in enumerate(groups) if 'data-element="s"' in g and '193.24' in g and '193.40' not in g]
assert tops and all(i>last('w') for i in tops),'sill top painted under the wall'
""",
    )


def test_capped_wall_standing_through_a_lower_part_of_its_roof_fails_the_build(
    settings, project_data
):
    """A capped wall must stay under the roof over each point of it, not only under the
    highest roof: one building's partitions stood up to 134 mm through the roof at the middle wing's
    ridge, below the ridge itself. Here a wall runs out past the eave of a pitched roof, under
    the ridge's height but with no roof over it."""
    import json

    project_data["storeys"][0]["height_mm"] = 6000
    roof = dict(
        kind="sweep",
        id="half",
        storey="ground",
        path=[[0, 0, 0], [3000, 0, 0]],
        profile=[[0, 1000], [2000, 3000], [2000, 3283], [0, 1283]],
    )
    # Across the eave line y 0 at x 1500: from y -1000 to 1000, 2 m high (the ridge is 3.3 m).
    wall = dict(
        kind="wall",
        id="partition",
        storey="ground",
        start=[1500, -1000],
        end=[1500, 1000],
        height_mm=2000,
        thickness_mm=100,
        role="interior",
        cap_by=["half"],
    )
    project_data["elements"] = [roof, wall]
    project = Project.model_validate(project_data).model_dump(mode="json")
    runtime_check(
        settings,
        """
import json,sys
from tetragon.freecad_native import bootstrap,build_document
App=bootstrap();project=json.loads(sys.argv[1])
try:
    build_document(project)
except ValueError as error:
    assert "partition" in str(error) and "above its capping" in str(error), error
else:
    raise AssertionError("a wall standing out past its roof was accepted")
""",
        json.dumps(project),
    )


def product_balcony(style, **overrides):
    from tetragon.families import instantiate
    from tetragon.models import Balcony

    spec = instantiate(f"danish-steel-balcony-{style}", id="b", storey="g", **overrides)
    return Balcony.model_validate(spec).model_dump(mode="json")


def test_legacy_balconies_build_identically_with_the_product_detail_fields(settings):
    """Balconies captured before the balcony product detail, as stored and as re-validated
    with the new fields' defaults, build the same solids (tests/fixtures/legacy-balcony-*)."""
    import json

    from tetragon.models import Balcony

    fixtures = Path(__file__).parent / "fixtures"
    specs = json.loads((fixtures / "legacy-balcony-specs.json").read_text())
    pairs = [[s, Balcony.model_validate(s).model_dump(mode="json")] for s in specs]
    runtime_check(
        settings,
        r"""
import json,sys
from pathlib import Path
from tetragon.freecad_native import bootstrap,balcony_shape
bootstrap()
expected=json.loads(Path(sys.argv[1]).read_text())
for stored,validated in json.loads(sys.argv[2]):
 golden=expected[stored['id']]
 for spec in (stored,validated):
  shape=balcony_shape(spec,3000)
  assert shape.isValid() and len(shape.Solids)==len(golden['solids']),spec['id']
  assert abs(shape.Volume-golden['volume_mm3'])<1e-2,spec['id']
  for solid,g in zip(shape.Solids,golden['solids']):
   assert abs(solid.Volume-g['volume_mm3'])<1e-3,spec['id']
   b=solid.BoundBox
   assert all(abs(a-c)<1e-5 for a,c in zip([b.XMin,b.YMin,b.ZMin,b.XMax,b.YMax,b.ZMax],g['bounds_mm'])),spec['id']
""",
        fixtures / "legacy-balcony-geometry.json",
        json.dumps(pairs),
    )


def test_upe160_frame_is_a_true_section_mitred_round_a_recessed_deck(settings):
    import json

    specs = [
        product_balcony("vesterbro", mounting="none"),
        product_balcony(
            "frederiksberg",
            width_mm=2800,
            projection_mm=1300,
            right_splay_mm=965,
            right_splay_depth_mm=965,
        ),
    ]
    runtime_check(
        settings,
        r"""
import json,math,sys
from tetragon.freecad_native import bootstrap,balcony_shape
from tetragon.render_mesh import material_role
App=bootstrap()
import Part
for spec in json.loads(sys.argv[1]):
 w,p=spec['width_mm'],spec['projection_mm']
 square=not spec['right_splay_mm']
 shape=balcony_shape(spec,0); solids=shape.Solids
 frame=solids[0]
 assert shape.isValid() and frame.isValid()
 # UPE 160 (EN 10365): 160 x 70, web 5.5, parallel flanges 9.5, root radius 12; 21.7 cm².
 area=160*70-(70-5.5)*(160-2*9.5)+2*12**2*(1-math.pi/4)
 def section(normal,at,keep):
  return [f for f in (Part.Face(w) for w in frame.slice(App.Vector(*normal),at)) if keep(f.BoundBox)]
 front=section((1,0,0),w/2,lambda b:b.YMin>p/2)
 assert len(front)==1 and abs(front[0].Area-area)<1e-3,front[0].Area
 b=front[0].BoundBox
 assert [round(v,6) for v in (b.YMin,b.YMax,b.ZMin,b.ZMax)]==[p-70,p,-160,0]
 assert any(isinstance(e.Curve,Part.Circle) and abs(e.Curve.Radius-12)<1e-6 for e in front[0].Edges)
 side=section((0,1,0),p/2,lambda b:b.XMax<w/2)
 assert len(side)==1 and abs(side[0].Area-area)<1e-3
 # Mitred: the webs run on round the front corner, closing the channel ends.
 for x,y in ((2.75,p-35),(35,p-2.75)):
  assert frame.isInside(App.Vector(x,y,-80),1e-6,True),(x,y)
 assert not frame.isInside(App.Vector(35,p-35,-80),1e-6,True)  # the channel's hollow
 # The rear member drops under the deck: no steel above the deck's underside along the wall.
 rear=section((1,0,0),w/2,lambda b:b.YMax<p/2)
 assert len(rear)==1 and abs(rear[0].BoundBox.ZMax+25)<1e-6
 assert frame.common(Part.makeBox(w+2000,70,25,App.Vector(-1000,0,-25))).Volume<1e-6
 roles=[material_role(spec,i,len(solids)) for i in range(len(solids))]
 boards=[s for s,r in zip(solids,roles) if r=='deck' and s.BoundBox.ZMax<1e-6]
 # Recessed: every board's top is flush with the frame's top, its body sunk into the frame.
 assert all(abs(s.BoundBox.ZMax)<1e-6 and abs(s.BoundBox.ZMin+25)<1e-6 for s in boards)
 fitted=boards[-1]
 assert abs(fitted.BoundBox.YMin)<1e-6 and abs(fitted.BoundBox.YMax-70)<1e-6
 assert all(s.BoundBox.YMin>=70-1e-6 for s in boards[:-1])
 assert fitted.common(frame).Volume<1e-6 and fitted.distToShape(frame)[0]<1e-6
 if square:
  # The innermost board, fitted to the masonry, runs the full width over the cut-down member;
  # with the frame's web below it, the rear face against the wall is closed.
  assert abs(fitted.BoundBox.XMin)<1e-6 and abs(fitted.BoundBox.XMax-w)<1e-6
  assert all(s.BoundBox.XMin>=70-1e-6 and s.BoundBox.XMax<=w-70+1e-6 for s in boards[:-1])
  faces=[f for s in (frame,fitted) for f in s.Faces if abs(f.BoundBox.YMin)<1e-9 and abs(f.BoundBox.YMax)<1e-9]
  assert abs(sum(f.Area for f in faces)-w*160)<1e-3
""",
        json.dumps(specs),
    )


def test_steel_balcony_railings_build_their_published_profiles_with_gaps_under_89_mm(settings):
    import json

    specs = [
        product_balcony(style, mounting="none")
        for style in ("frederiksberg", "norrebro", "vesterbro", "osterbro")
    ]
    runtime_check(
        settings,
        r"""
import json,sys
from tetragon.freecad_native import bootstrap,balcony_shape
from tetragon.render_mesh import material_role
from tetragon.profiles import handrail,metrics
App=bootstrap()
import Part
published={'frederiksberg':([(50,10),(50,10)],(12,12)),'norrebro':([(60,15)],(30,6)),
 'vesterbro':([(50,10),(50,10)],(30,6)),'osterbro':([(40,10)],(30,6))}
for spec in json.loads(sys.argv[1]):
 style=spec['railing_style']; flats_want,(bw,bd)=published[style]
 w,p=spec['width_mm'],spec['projection_mm']; y=p-20  # the front railing line
 solids=balcony_shape(spec,0).Solids
 roles=[material_role(spec,i,len(solids)) for i in range(len(solids))]
 on_front=lambda s:abs(s.BoundBox.Center.y-y)<1 and s.BoundBox.ZMin>-1e-6
 steel=[s for s,r in zip(solids,roles) if r=='metal' and on_front(s)]
 flats=[s for s in steel if s.BoundBox.XLength>100]
 verticals=sorted((s for s in steel if s.BoundBox.ZLength>500),key=lambda s:s.BoundBox.XMin)
 rail=[s for s,r in zip(solids,roles) if r=='deck' and on_front(s)]
 assert len(rail)==1 and abs(rail[0].BoundBox.ZMax-1100)<1e-6,style
 bays=1 if spec['continuous_railing'] else 3
 sizes=sorted((round(s.BoundBox.YLength,6),round(s.BoundBox.ZLength,6)) for s in flats)
 assert sizes==sorted(flats_want*bays),(style,sizes)
 posts=[s for s in verticals if abs(s.BoundBox.ZMax-1055)<1e-6]
 balusters=[s for s in verticals if s not in posts]
 assert all((round(s.BoundBox.XLength,6),round(s.BoundBox.YLength,6))==(bw,bd) for s in balusters),style
 if spec['continuous_railing']:
  # Balusters stand on the frame under the one flat; the håndliste is seated on that flat.
  assert not posts and all(abs(s.BoundBox.ZMin)<1e-6 for s in balusters)
  top=max(f.BoundBox.ZMax for f in flats)
  assert abs(rail[0].BoundBox.ZMin-top)<1e-6
  assert all(abs(s.BoundBox.ZMax-(top-flats_want[0][1]))<1e-6 for s in balusters)
  ends=(verticals[0].BoundBox.XMin-20,w-20-verticals[-1].BoundBox.XMax)
 else:
  # Balusters run between the lower and upper flat; 25 mm posts carry the håndliste.
  assert len(posts)==4 and all(abs(s.BoundBox.XLength-25)<1e-6 for s in posts)
  lower=min(f.BoundBox.ZMin for f in flats); upper=max(f.BoundBox.ZMax for f in flats)
  assert all(abs(s.BoundBox.ZMin-(lower+10))<1e-6 and abs(s.BoundBox.ZMax-(upper-10))<1e-6 for s in balusters)
  assert 0<lower<=89 and 0<rail[0].BoundBox.ZMin-upper<=89,(lower,rail[0].BoundBox.ZMin-upper)
  ends=(0,0)
 gaps=[b.BoundBox.XMin-a.BoundBox.XMax for a,b in zip(verticals,verticals[1:])]
 assert min(gaps)>0 and max(gaps+list(ends))<=89+1e-6,(style,max(gaps))
 # The håndliste's rounded section (profiles.handrail, r 8).
 cut=[Part.Face(wire) for wire in rail[0].slice(App.Vector(1,0,0),w/2)]
 assert len(cut)==1
 want=metrics(handrail(70,45,radius_mm=8,segments=6))['area_mm2']
 assert abs(cut[0].Area-want)<1e-3 and cut[0].Area<70*45-27
""",
        json.dumps(specs),
    )


def test_tension_rods_and_brackets_reach_the_wall_and_clear_the_railing(settings):
    import json

    from tetragon.render_mesh import balcony_fixings

    specs = [
        product_balcony("vesterbro"),
        product_balcony("vesterbro", mounting="short_tension_rod"),
        product_balcony("frederiksberg", mounting="bracket", rotation_deg=0),
    ]
    runtime_check(
        settings,
        r"""
import json,sys
from tetragon.freecad_native import bootstrap,balcony_shape
App=bootstrap()
import Part
for spec,fixings in json.loads(sys.argv[1]):
 solids=balcony_shape(spec,0).Solids
 frame=solids[0]; used=set()
 def find(box):
  for i,s in enumerate(solids):
   b=s.BoundBox
   if all(abs(a-c)<1e-6 for a,c in zip((b.XMin,b.XMax,b.YMin,b.YMax,b.ZMin,b.ZMax),box)):
    used.add(i); return s
  raise AssertionError(('missing',box))
 for f in fixings:
  plate=find(f['wall_plate'])
  assert abs(plate.BoundBox.YMin)<1e-9  # on the facade
  if 'rod' in f:
   (a,b,d)=f['rod']; lug,wall_lug=find(f['lug']),find(f['wall_lug'])
   i,rod=next((i,s) for i,s in enumerate(solids) if abs(s.BoundBox.Center.x-a[0])<1 and any(
    isinstance(x.Surface,Part.Cylinder) and abs(x.Surface.Radius-d/2)<1e-6 for x in s.Faces))
   used.add(i)
   # Rod into both lugs; the lugs on the frame's end and on the wall plate.
   assert rod.distToShape(lug)[0]<1e-6 and rod.distToShape(wall_lug)[0]<1e-6
   assert lug.distToShape(frame)[0]<1e-6 and wall_lug.distToShape(plate)[0]<1e-6
   assert rod.BoundBox.ZMin<=f['lug'][5]+1e-6 and rod.BoundBox.ZMax>=f['wall_lug'][4]-1e-6
  else:
   leg=find(f['leg'])
   i,strut=next((i,s) for i,s in enumerate(solids) if i not in used and s.BoundBox.ZMax<=-160+1e-6
    and abs(s.BoundBox.Center.x-f['strut'][0][0])<1 and s.BoundBox.YLength>500)
   used.add(i)
   assert leg.distToShape(plate)[0]<1e-6 and leg.distToShape(frame)[0]<1e-6
   assert strut.distToShape(leg)[0]<1e-6 and strut.distToShape(frame)[0]<1e-6
 # Nothing of the railing comes within 15 mm of a rod or bracket (the håndliste overhangs 15 mm).
 railing=[s for i,s in enumerate(solids) if i not in used and i and s.BoundBox.ZMin>-1e-6]
 for i in used:
  assert min(solids[i].distToShape(s)[0] for s in railing)>=15-1e-6
""",
        json.dumps([[s, balcony_fixings(s)] for s in specs]),
    )


def test_privacy_screen_is_frosted_glass_outside_everything_for_the_full_depth(settings):
    import json

    from tetragon.render_mesh import screen_panels

    specs = [
        product_balcony("frederiksberg", screen_side="both"),
        product_balcony("norrebro", screen_side="left", mounting="cantilever"),
    ]
    runtime_check(
        settings,
        r"""
import json,sys
from tetragon.freecad_native import bootstrap,balcony_shape
from tetragon.render_mesh import material_role
App=bootstrap()
for spec,panels in json.loads(sys.argv[1]):
 p=spec['projection_mm']
 solids=balcony_shape(spec,0).Solids
 roles=[material_role(spec,i,len(solids)) for i in range(len(solids))]
 glass=[s for s,r in zip(solids,roles) if r=='frosted']
 assert len(glass)==len(panels)
 clamps={i for i,s in enumerate(solids) for panel in panels for c in panel['clamps']
  if all(abs(a-b)<1e-6 for a,b in zip((s.BoundBox.XMin,s.BoundBox.XMax,s.BoundBox.YMin,s.BoundBox.YMax,s.BoundBox.ZMin,s.BoundBox.ZMax),c))}
 assert len(clamps)==4*len(panels)
 for g,panel in zip(glass,panels):
  b=g.BoundBox
  assert abs(b.XLength-10)<1e-6 and abs(b.YMin-10)<1e-6 and abs(b.YMax-p)<1e-6
  assert abs(b.ZMin+160)<1e-6 and abs(b.ZMax-1800)<1e-6
  assert [round(v,6) for v in (b.XMin,b.XMax)]==panel['glass'][:2]
  # 10 mm clear of frame, flats, posts, håndliste and rods; only its clamps touch it.
  others=[s for i,s in enumerate(solids) if i not in clamps and roles[i]!='frosted']
  assert min(g.distToShape(s)[0] for s in others)>=10-1e-6
  assert sum(g.distToShape(solids[i])[0]<1e-6 for i in clamps)==4
""",
        json.dumps([[s, screen_panels(s)] for s in specs]),
    )


def test_product_balconies_are_valid_with_no_self_overlap_and_right_roles(settings):
    import json

    specs = [
        product_balcony("frederiksberg", screen_side="right"),
        product_balcony("norrebro", mounting="short_tension_rod"),
        product_balcony("vesterbro", mounting="bracket", screen_side="both", rotation_deg=90),
        product_balcony("osterbro", mounting="cantilever", screen_side="left"),
        product_balcony(
            "frederiksberg",
            width_mm=2800,
            projection_mm=1300,
            right_splay_mm=965,
            right_splay_depth_mm=965,
            railing_openings=[{"edge": "front", "offset_mm": 900, "width_mm": 800}],
        ),
    ]
    runtime_check(
        settings,
        r"""
import json,sys
from tetragon.freecad_native import bootstrap,balcony_shape
from tetragon.render_mesh import material_role
App=bootstrap()
for spec in json.loads(sys.argv[1]):
 shape=balcony_shape(spec,0); solids=shape.Solids
 assert shape.isValid() and all(s.isValid() and s.Volume>0 for s in solids)
 for i,a in enumerate(solids):
  for j in range(i+1,len(solids)):
   if a.BoundBox.intersect(solids[j].BoundBox):
    v=a.common(solids[j]).Volume
    assert v<=1,(spec['railing_style'],i,j,v)
 roles=[material_role(spec,i,len(solids)) for i in range(len(solids))]
 assert roles[0]=='metal' and roles[-1]=='soffit'
 h=spec['railing_height_mm']
 for s,r in zip(solids,roles):
  b=s.BoundBox
  if r=='deck':  # boards (sunk into the frame) and håndlister, nothing else
   assert abs(b.ZMax)<1e-6 or abs(b.ZMax-h)<1e-6
  elif r=='frosted':
   assert abs(min(b.XLength,b.YLength)-10)<1e-6 and abs(b.ZMax-spec['screen_height_mm'])<1e-6
 assert roles.count('frosted')=={'none':0,'left':1,'right':1,'both':2}[spec['screen_side']]
""",
        json.dumps(specs),
    )


def test_a_concrete_balconys_slab_colour_reaches_the_render_mesh(settings, project_data):
    """slab_color (a darker grey Hicon slab) colours the slab's mesh; the railing keeps its own
    display colour."""
    import json

    from tetragon.families import instantiate

    project_data["elements"].append(
        {
            **instantiate("danish-concrete-balcony-norrebro", id="grey", storey="ground",
                          width_mm=2800, projection_mm=800, origin=[3600, -150],
                          rotation_deg=180, base_mm=-25, frame_height_mm=80),
            "display_color": "#1d1f21",
            "slab_color": "#6b6e6f",
        }
    )  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    directory = Path(build(settings, ws, project, ["mesh"])["directory"])
    meshes = json.loads((directory / "render-mesh.json").read_text())["meshes"]
    grey = {m["role"]: m.get("display_color") for m in meshes if m["element_id"] == "grey"}
    assert grey == {"concrete": "#6b6e6f", "metal": "#1d1f21"}


def test_concrete_balcony_is_one_slab_under_its_railing_in_mesh_and_ifc(settings, project_data):
    """A concrete balcony (square and splayed): one 160 mm slab over the whole outline, its top
    the deck; the black railing stands on it with no frame, boards or soffit; the render mesh
    colours only the railing; IFC names the slab and the railing as constituents."""
    import json

    from tetragon.families import instantiate
    from tetragon.models import Balcony

    def concrete(**overrides):
        spec = instantiate("danish-concrete-balcony-norrebro", id="b", storey="g", **overrides)
        return Balcony.model_validate(spec).model_dump(mode="json")

    specs = [
        concrete(width_mm=2800, projection_mm=800),
        concrete(width_mm=2800, projection_mm=1300, right_splay_mm=600, right_splay_depth_mm=600),
    ]
    runtime_check(
        settings,
        r"""
import json,sys
from tetragon.freecad_native import bootstrap,balcony_shape
from tetragon.render_mesh import balcony_outline,material_role
App=bootstrap()
import Part
for spec in json.loads(sys.argv[1]):
 shape=balcony_shape(spec,0); solids=shape.Solids
 assert shape.isValid() and all(s.isValid() and s.Volume>0 for s in solids)
 roles=[material_role(spec,i,len(solids)) for i in range(len(solids))]
 assert roles[0]=='concrete' and set(roles[1:])=={'metal'},roles
 slab=solids[0].BoundBox
 points,_=balcony_outline(spec)
 area=Part.Face(Part.makePolygon([App.Vector(x,y,0) for x,y in points+points[:1]])).Area
 assert abs(solids[0].Volume-area*160)<1e-3,(solids[0].Volume,area)
 assert abs(slab.ZMin+160)<1e-6 and abs(slab.ZMax)<1e-6
 # Everything else stands on the slab and does not enter it.
 assert all(s.BoundBox.ZMin>-1e-6 for s in solids[1:])
 assert all(solids[0].common(s).Volume<=1e-6 for s in solids[1:])
 balusters=[s for s in solids[1:] if s.BoundBox.ZLength>500]
 assert balusters and all(abs(s.BoundBox.ZMin)<1e-6 for s in balusters)
 # Square runs: each baluster 30 along its run and 6 across it (the splay's run is oblique).
 square=[s for s in balusters if min(s.BoundBox.XLength,s.BoundBox.YLength)<6+1e-6]
 assert square and (spec['right_splay_mm'] or len(square)==len(balusters))
 assert all(sorted((round(s.BoundBox.XLength,6),round(s.BoundBox.YLength,6)))==[6,30] for s in square)
 assert abs(max(s.BoundBox.ZMax for s in solids)-1100)<1e-6
""",
        json.dumps(specs),
    )
    # On a facade, through the build: the render mesh and the IFC.
    project_data["elements"].append(
        {
            **instantiate(
                "danish-concrete-balcony-norrebro",
                id="balcony",
                storey="ground",
                width_mm=2800,
                projection_mm=800,
                origin=[3600, -150],
                rotation_deg=180,
                base_mm=-25,
            ),
            "display_color": "#1d1f21",
        }
    )
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["ifc", "mesh"])
    directory = Path(result["directory"])
    meshes = json.loads((directory / "render-mesh.json").read_text())["meshes"]
    balcony = {m["role"]: m.get("display_color") for m in meshes if m["element_id"] == "balcony"}
    assert balcony == {"concrete": None, "metal": "#1d1f21"}
    runtime_check(
        settings,
        """
import sys
from tetragon.freecad_native import bootstrap
bootstrap()
import ifcopenshell, ifcopenshell.validate
model = ifcopenshell.open(sys.argv[1])
logger = ifcopenshell.validate.json_logger()
ifcopenshell.validate.validate(model, logger)
assert not logger.statements, logger.statements
(sets,) = [model.by_type('IfcMaterialConstituentSet')]
assert len(sets) == 1 and sets[0].Name == 'Concrete balcony'
parts = {c.Name: c.Material.Name for c in sets[0].MaterialConstituents}
assert parts == {'Slab': 'Reinforced concrete slab', 'Railing': 'Black powder-coated steel'}, parts
(rel,) = [r for r in model.by_type('IfcRelAssociatesMaterial') if r.RelatingMaterial == sets[0]]
assert len(rel.RelatedObjects) == 1 and rel.RelatedObjects[0].ObjectType.startswith('Balcony')
""",
        directory / "building.ifc",
    )


def test_rods_draw_as_hairlines_and_screens_as_opaque_frosted_panels(settings):
    import json

    spec = product_balcony("frederiksberg", screen_side="left", mounting="long_tension_rod")
    runtime_check(
        settings,
        r"""
import json,re,sys
from types import SimpleNamespace
from tetragon.freecad_native import bootstrap,balcony_shape
from tetragon.render_mesh import material_role
App=bootstrap()
import Part
from tetragon.presentation import FROSTED,coloured_faces
spec=json.loads(sys.argv[1])
style=dict(wall_color='#d9c89e',roof_color='#ba704d',joinery_color='#51473b',
 glass_color='#c6d3d1',surface_patterns=False,glazing_shading=True)
paper=lambda p:(20+p[0]/100,500-p[2]/100)  # 1:100, front view along y
path=lambda ps,close=False:'M '+' L '.join(f'{x},{y}' for x,y in ps)+(' Z' if close else '')
solids=balcony_shape(spec,0).Solids
rods=[i for i,s in enumerate(solids) if any(isinstance(f.Surface,Part.Cylinder) and abs(f.Surface.Radius-10)<1e-6 for f in s.Faces)]
assert len(rods)==2
objects={f's{i}':SimpleNamespace(Shape=s) for i,s in enumerate(solids)}
specs={f's{i}':dict(spec) for i in range(len(solids))}
content=coloured_faces(objects,specs,dict(kind='elevation',axis='y',direction=1,presentation=style),paper,path)
for i in rods:
 groups=[g for g in content.split('<g ')[1:] if f'data-element="s{i}"' in g]
 assert groups,i
 xs=[float(x) for g in groups for x in re.findall(r'([-\d.]+),[-\d.]+',g.split(' d="')[1].split('"')[0])]
 assert max(xs)-min(xs)<=0.2+1e-6  # a 20 mm rod seen end-on: 0.2 mm on paper at 1:100
# Seen from its side, the screen is an opaque frosted panel in front of the railing.
assert sum(material_role(spec,i,len(solids))=='frosted' for i in range(len(solids)))==1
side=coloured_faces({'b':SimpleNamespace(Shape=Part.makeCompound(solids))},{'b':spec},
 dict(kind='elevation',axis='x',direction=-1,presentation=style),lambda p:(20+p[1]/100,500-p[2]/100),path)
groups=[g for g in side.split('<g ')[1:] if f'fill="{FROSTED}"' in g]
assert groups and not any('fill-opacity' in g for g in groups)
""",
        json.dumps(spec),
    )


def test_balcony_showcase_has_no_clashes_and_full_rear_contact(settings):
    """The case pipeline's clash and contact audits on the showcase facade: no two elements
    overlap by more than 1 mm³, and each balcony's rear face, rod wall plates included, lies
    wholly on its wall."""
    import importlib.util
    import json

    module = importlib.util.spec_from_file_location(
        "showcase", Path(__file__).resolve().parents[1] / "scripts/make_balcony_showcase.py"
    )
    showcase = importlib.util.module_from_spec(module)
    module.loader.exec_module(showcase)
    project = showcase.showcase()
    keep = {"ground_wall_0", "first_wall_0", "second_wall_0"}
    elements = [
        e
        for e in project.elements
        if e.id in keep or getattr(e, "host", None) in keep or e.kind == "balcony"
    ]
    project = Project.model_validate(
        {
            **project.model_dump(mode="json"),
            "elements": [e.model_dump(mode="json") for e in elements],
            "drawings": [],
        }
    )
    assert project.quality_notes()[-1:] == ["Vertical datum is unknown"]  # no fixing conflicts
    runtime_check(
        settings,
        r"""
import itertools,json,sys
from tetragon.freecad_native import bootstrap,build_document
from tetragon.balcony_documentation import attachment_checks
from tetragon.native_audit import check_connections
App=bootstrap()
p=json.loads(sys.argv[1])
doc,objects,_=build_document(p)
for (a,oa),(b,ob) in itertools.combinations(objects.items(),2):
 if oa.Shape.BoundBox.intersect(ob.Shape.BoundBox):
  v=oa.Shape.common(ob.Shape).Volume
  assert v<=1,(a,b,v)
balconies=[e['id'] for e in p['elements'] if e['kind']=='balcony']
assert len(balconies)==4
# The frame bears on the ground floor's wall; rod plates land on the first floor's.
hosts={b:['ground_wall_0','first_wall_0'] for b in balconies}
result=check_connections(objects,attachment_checks(p,hosts))
assert result['passed'],[c for c in result['checks'] if not c['passed']]
App.closeDocument(doc.Name)
""",
        json.dumps(project.model_dump(mode="json")),
    )


def live_project():
    """Two storeys: four exterior walls joined at their corners, an interior wall in T-junctions,
    windows and a door, a slab, and a loft partition capped by a gable roof."""

    def wall(id, start, end, **extra):
        return {
            **dict(
                kind="wall",
                id=id,
                storey="ground",
                start=start,
                end=end,
                height_mm=3000,
                thickness_mm=300,
                role="exterior",
            ),
            **extra,
        }

    def window(id, host, offset):
        return dict(
            kind="window",
            id=id,
            storey="ground",
            host=host,
            offset_mm=offset,
            width_mm=1000,
            height_mm=1200,
            sill_mm=900,
        )

    return dict(
        id="live",
        name="Live link",
        storeys=[
            dict(id="ground", name="Ground", elevation_mm=0, height_mm=3000),
            dict(id="loft", name="Loft", elevation_mm=3000, height_mm=4000),
        ],
        elements=[
            wall("s", [0, 0], [6000, 0]),
            wall("e", [6000, 0], [6000, 4000]),
            wall("n", [6000, 4000], [0, 4000]),
            wall("w", [0, 4000], [0, 0]),
            wall("i", [3000, 0], [3000, 4000], role="interior", thickness_mm=100),
            window("ws1", "s", 800),
            window("ws2", "s", 4000),
            window("we", "e", 1500),
            dict(
                kind="door",
                id="d1",
                storey="ground",
                host="n",
                offset_mm=4000,
                width_mm=1000,
                height_mm=2100,
            ),
            dict(
                kind="slab",
                id="floor",
                storey="ground",
                thickness_mm=200,
                base_mm=-200,
                outline=[[0, 0], [6000, 0], [6000, 4000], [0, 4000]],
            ),
            dict(
                kind="roof",
                id="roof",
                storey="loft",
                length_mm=6000,
                width_mm=4000,
                eaves_mm=1000,
                pitch_deg=45,
                thickness_mm=200,
                overhang_mm=0,
            ),
            dict(
                kind="wall",
                id="partition",
                storey="loft",
                start=[3000, 0],
                end=[3000, 4000],
                height_mm=3500,
                thickness_mm=100,
                role="interior",
                cap_by=["roof"],
            ),
        ],
    )


def test_live_model_follows_each_project_change_as_a_fresh_build(settings):
    """sync_document brings a built model to each new revision element by element, and every
    element then matches a fresh build of that revision: its spec, links, floor and solid. A
    window's change recomputes only it and its host wall."""
    import copy

    versions = [live_project()]

    def edit(change):
        data = copy.deepcopy(versions[-1])
        data["revision"] = len(versions)
        change(data)
        versions.append(data)

    def element(data, id):
        return next(e for e in data["elements"] if e["id"] == id)

    edit(lambda d: element(d, "ws2").update(sill_mm=600))
    edit(
        lambda d: (
            element(d, "e").update(thickness_mm=400),
            element(d, "ws1").update(width_mm=1400),
        )
    )
    edit(
        lambda d: (
            d["elements"].remove(element(d, "d1")),
            d["elements"].append(
                dict(
                    kind="window",
                    id="ww",
                    storey="ground",
                    host="w",
                    offset_mm=1500,
                    width_mm=900,
                    height_mm=1200,
                    sill_mm=900,
                )
            ),
            element(d, "i").update(name="Hall wall"),
        )
    )
    edit(lambda d: d["storeys"][1].update(elevation_mm=3100, name="Attic"))
    edit(
        lambda d: d["elements"].__setitem__(
            d["elements"].index(element(d, "ws2")),
            dict(
                kind="door",
                id="ws2",
                storey="ground",
                host="s",
                offset_mm=4000,
                width_mm=1000,
                height_mm=2100,
            ),
        )
    )
    edit(
        lambda d: (
            element(d, "i").update(start=[2500, 0], end=[2500, 4000]),
            element(d, "floor").update(storey="loft"),
        )
    )
    edit(
        lambda d: (
            d["elements"].remove(element(d, "roof")),
            element(d, "partition").update(cap_by=[]),
        )
    )
    payloads = [Project.model_validate(v).model_dump(mode="json") for v in versions]
    added = copy.deepcopy(payloads[-1])
    added["storeys"].append(dict(added["storeys"][-1], id="roofspace", elevation_mm=7000))
    (settings.workspace / "versions.json").write_text(json.dumps(payloads))
    (settings.workspace / "added.json").write_text(json.dumps(added))
    output = runtime_check(
        settings,
        r"""
import json,sys
from tetragon.freecad_native import bootstrap,build_document,sync_document
App=bootstrap()
versions=json.loads(open(sys.argv[1]).read());added=json.loads(open(sys.argv[2]).read())

def state(doc):
    rows={}
    for o in doc.Objects:
        if not hasattr(o,'TetragonId') or not hasattr(o,'Specification'):
            continue
        s=o.Shape;bb=s.BoundBox
        rows[o.TetragonId]=dict(
            spec=o.Proxy.current_spec(o),host=o.HostSpecification,arches=o.HostNeighbours,
            elevation=o.StoreyElevation.Value,label=o.Label,ifc=o.IfcType,
            links=[[x.TetragonId for x in getattr(o,p)] for p in ('TrimBy','CapBy','Openings')],
            floor=[f.TetragonStoreyId for f in o.InList if hasattr(f,'TetragonStoreyId')],
            valid=s.isValid(),solids=len(s.Solids),volume=s.Volume,area=s.Area,
            bounds=[bb.XMin,bb.YMin,bb.ZMin,bb.XMax,bb.YMax,bb.ZMax])
    floors={f.TetragonStoreyId:(f.Label,f.TetragonElevation.Value) for f in doc.Objects if hasattr(f,'TetragonStoreyId')}
    return rows,floors

def same(live,fresh,revision):
    (a,fa),(b,fb)=live,fresh
    assert fa==fb,(revision,fa,fb)
    assert sorted(a)==sorted(b),(revision,sorted(a),sorted(b))
    for id in a:
        x,y=a[id],b[id]
        for key in ('spec','host','arches','elevation','label','ifc','links','floor','valid','solids'):
            assert x[key]==y[key],(revision,id,key,x[key],y[key])
        assert abs(x['volume']-y['volume'])<1e-3*max(1,y['volume']*1e-9),(revision,id,x['volume'],y['volume'])
        assert abs(x['area']-y['area'])<1e-3*max(1,y['area']*1e-6),(revision,id,x['area'],y['area'])
        assert all(abs(p-q)<1e-6 for p,q in zip(x['bounds'],y['bounds'])),(revision,id,x['bounds'],y['bounds'])

doc,objects,report=build_document(versions[0])
assert report['valid'],report
reports=[sync_document(doc,versions[0])]
for version in versions[1:]:
    # BIM's floors and building are compounds of every element: a sync leaves them alone.
    containers=[o for o in doc.Objects if hasattr(o,'TetragonStoreyId') or hasattr(o,'TetragonProject')]
    shapes={o.Name:o.Shape for o in containers}
    reports.append(sync_document(doc,version))
    if not reports[-1].get('rebuild'):
        assert all(o.Shape.isSame(shapes[o.Name]) for o in containers),'a floor or the building was recomputed'
        assert not [o.Name for o in containers if 'Touched' in o.State]
    building=next(o for o in doc.Objects if hasattr(o,'TetragonProject'))
    assert json.loads(building.TetragonProject)==version
    fresh,_,_=build_document(version)
    same(state(doc),state(fresh),version['revision'])
    App.closeDocument(fresh.Name)
before=state(doc)
reports.append(sync_document(doc,added))
assert state(doc)==before
# An element deleted from the model by hand comes back with the next revision.
doc.removeObject(next(o.Name for o in doc.Objects if getattr(o,'TetragonId','')=='ws1'))
again=dict(versions[-1],revision=versions[-1]['revision']+1)
restored=sync_document(doc,again)
assert restored['restored']==['ws1'] and restored['added']==['ws1'],restored
fresh,_,_=build_document(again)
same(state(doc),state(fresh),again['revision'])
App.closeDocument(fresh.Name)
print(json.dumps(reports))
""",
        settings.workspace / "versions.json",
        settings.workspace / "added.json",
    )
    reports = json.loads(output.strip().splitlines()[-1])
    unchanged, sill, corner, swap, storey, kind, moved, uncapped, storeys = reports
    assert unchanged["recomputed"] == [] and not unchanged["changed"]
    assert sill["changed"] == ["ws2"] and sorted(sill["recomputed"]) == ["s", "ws2"]
    assert sorted(corner["changed"]) == ["e", "ws1"]
    assert {"e", "s", "n", "ws1"} <= set(corner["recomputed"])
    assert swap["removed"] == ["d1"] and swap["added"] == ["ww"] and swap["changed"] == ["i"]
    assert sorted(storey["changed"]) == ["partition", "roof"]
    assert kind["removed"] == ["ws2"] and kind["added"] == ["ws2"]
    assert moved["changed"] == ["i", "floor"] and {"i", "s", "n"} <= set(moved["recomputed"])
    assert uncapped["removed"] == ["roof"] and uncapped["changed"] == ["partition"]
    assert all(not r.get("issues") for r in reports[:-1])
    assert storeys["rebuild"] == "storeys were added, removed or reordered"


def test_live_session_opens_a_private_copy_and_the_browser_follows_it(settings):
    """A session opens a copy of the latest build without redrawing its sheets, follows a new
    revision, and the project browser lists the model and selects across in both directions."""
    import copy
    import hashlib

    data = live_project()
    data["drawings"] = [
        dict(id="plan", title="Ground plan", kind="plan", axis="z", position_mm=1200)
    ]
    ws = Workspace(settings.workspace)
    project = ws.save(Project.model_validate(data))
    result = build(settings, ws, project, ["fcstd", "svg"])
    model = Path(result["directory"]) / "building.FCStd"
    digest = hashlib.sha256(model.read_bytes()).hexdigest()
    current = Project.model_validate(ws.load("live").model_dump()).model_dump(mode="json")
    following = copy.deepcopy(current)
    following["revision"] += 1
    following["elements"].append(
        dict(following["elements"][5], id="ww", host="w", offset_mm=1500, name="")
    )
    following = Project.model_validate(following).model_dump(mode="json")
    (settings.workspace / "following.json").write_text(json.dumps(following))
    (settings.workspace / "current.json").write_text(json.dumps(current))
    runtime_check(
        settings,
        r"""
import json,sys
from pathlib import Path
from tetragon.freecad_native import bootstrap
App=bootstrap()
from PySide import QtGui,QtCore
app=QtGui.QApplication.instance() or QtGui.QApplication([])
sys.path.insert(0,sys.argv[1])
import tetragon_live
import tetragon.drawings
drawn=[]
def boom(*a,**k): drawn.append(1); raise AssertionError('a sheet was drawn')
tetragon.drawings.drawing_svg=boom
workspace=Path(sys.argv[2])
current=json.loads((workspace/'current.json').read_text())
following=json.loads((workspace/'following.json').read_text())

class View(tetragon_live.FreeCADView):
    def __init__(self): self.doc=None;self.selections=[];self.fits=0;self.current=[];self.messages=[]
    def active_document(self): return self.doc
    def selected_ids(self,doc_name): return self.current
    def select(self,doc,objects): self.selections.append([o.TetragonId for o in objects])
    def fit_selection(self): self.fits+=1
    def show_model(self,doc): self.doc=doc
    def mark_saved(self,doc): pass
    def message(self,text): self.messages.append(text)
    def busy(self,on): pass

class Runner:
    def start(self,*a,**k): pass

view=View()
session=tetragon_live.LiveSession(view,workspace,'live',Runner())
session.open(current)
assert session.state=='live',(session.state,session.message)
doc=session.document()
assert doc.Label=='Live link (live)'
assert Path(doc.FileName).parent==session.copy and session.copy.is_dir()
assert not [o for o in doc.Objects if o.TypeId.startswith('TechDraw::')] and not drawn
assert session.report['changed']==[] and session.report['recomputed']==[]
browser=tetragon_live.ProjectBrowser(view,Runner())
browser.workspace=workspace
browser.set_projects([{'id':'live','name':'Live link'}])
assert browser.session is session and browser.doc_name==doc.Name
assert browser.status.text()==f"Live · Revision {current['revision']}: no model changes",browser.status.text()
top=[browser.tree.topLevelItem(i).text(0) for i in range(browser.tree.topLevelItemCount())]
assert top==['Views (all)','Schedules/Quantities (all)','Sheets (all)','Families','Levels','Builds'],top
views=browser.tree.topLevelItem(0).child(0)
assert views.text(0)=='Floor Plans' and views.child(0).data(0,QtCore.Qt.UserRole)['open'].endswith('plan.svg')
schedules=browser.tree.topLevelItem(1)
listed=[schedules.child(i).text(0) for i in range(schedules.childCount())]
assert 'Wall Schedule' in listed,listed
browser.items['ws1'].setSelected(True)
assert view.selections[-1]==['ws1']
browser.tree.clearSelection()
levels=browser.tree.topLevelItem(4)
levels.child(1).setSelected(True)
assert view.selections[-1]==['roof','partition'],view.selections[-1]
view.current=['roof','partition']
browser.model_selected()
assert [i.text(0) for i in browser.tree.selectedItems()]==['Loft'],'the group row stays selected'
view.current=['e','n']
browser.model_selected()
assert sorted(browser.view_ids())==['e','n']
browser._double_clicked(browser.items['e'],0)
assert view.fits==1
session.apply(following)
assert session.state=='live' and session.report['added']==['ww']
assert 'ww' in browser.items and sorted(browser.view_ids())==['e','n']
browser.filter.setText('ww')
assert list(browser.items)==['ww']
copy=session.copy
session.close_model()
assert session.document() is None and not copy.exists()
""",
        Path(__file__).resolve().parents[1] / "freecad" / "Tetragon",
        settings.workspace,
    )
    assert hashlib.sha256(model.read_bytes()).hexdigest() == digest


def test_revit_view_commands_hide_isolate_reset_select_and_show_categories(settings):
    """The workbench's Revit keys on a real model: temporary hide and isolate add up and reset
    shows what they hid, Hide in View stays, Select All Instances finds a type's instances, and
    Visibility/Graphics shows or hides whole categories."""
    project = Project.model_validate(live_project()).model_dump(mode="json")
    runtime_check(
        settings,
        r"""
import json,sys
from tetragon.freecad_native import bootstrap,build_document
App=bootstrap()
from PySide import QtGui,QtCore
app=QtGui.QApplication.instance() or QtGui.QApplication([])
sys.path.insert(0,sys.argv[1])
import tetragon_live,tetragon_view
doc,objects,_=build_document(json.loads(sys.argv[2]))

class View(tetragon_live.FreeCADView):
    def __init__(self): self.hidden=set();self.tinted=set();self.current=[];self.ran=[];self.messages=[]
    def tint(self,objs,color):
        for o in objs: (self.tinted.add if color else self.tinted.discard)(o.TetragonId)
    def active_document(self): return doc
    def selected_ids(self,name): return self.current
    def select(self,d,objs): self.current=[o.TetragonId for o in objs]
    def visible(self,obj): return obj.TetragonId not in self.hidden
    def set_visible(self,objs,on):
        for o in objs: (self.hidden.discard if on else self.hidden.add)(o.TetragonId)
    def run(self,command,index=0): self.ran.append((command,index))
    def draw_style(self,index): self.ran.append(('Std_DrawStyle',index))
    def message(self,text): self.messages.append(text)
    def main_window(self): return None
    def shortcut(self,command): return {'Tetragon_SelectAllInstances':'S, A'}.get(command,'')

view=View()
run=lambda c: tetragon_view.run(c,view)
view.current=['ws1'];run('Tetragon_HideElement')
assert view.hidden=={'ws1'}
assert view.messages[-1]=='Temporary Hide/Isolate: 1 element hidden. HR resets.'
view.current=['s'];run('Tetragon_IsolateCategory')
walls={'s','e','n','w','i','partition'}
assert view.hidden==set(objects)-walls,sorted(view.hidden)
view.current=['e'];run('Tetragon_HideInView')
run('Tetragon_ResetTemporary')
assert view.hidden=={'e'},'reset leaves what Hide in View hid'
view.current=['e'];run('Tetragon_UnhideInView')
assert not view.hidden
view.current=['ws1'];run('Tetragon_SelectAllInstances')
assert view.current==['ws1','ws2','we'],view.current
run('Tetragon_Wireframe');run('Tetragon_ZoomToFit')
assert view.ran==[('Std_DrawStyle',2),('Std_ViewFitAll',0)],view.ran
records=[o.Proxy.current_spec(o) for o in objects.values()]
dialog=tetragon_view.VisibilityGraphics(view,doc,objects,records)
names=[dialog.table.topLevelItem(i).text(0) for i in range(dialog.table.topLevelItemCount())]
assert names==['Walls','Windows','Doors','Floors','Roofs'],names
dialog.rows['wall'].setCheckState(0,QtCore.Qt.Unchecked)
dialog.apply()
assert view.hidden==walls
dialog=tetragon_view.VisibilityGraphics(view,doc,objects,records)
assert dialog.rows['wall'].checkState(0)==QtCore.Qt.Unchecked
shortcuts=tetragon_view.KeyboardShortcuts(view)
table=shortcuts.findChild(QtGui.QTreeWidget)
rows={table.topLevelItem(i).text(1):table.topLevelItem(i).text(0) for i in range(table.topLevelItemCount())}
assert rows['Select All Instances']=='SA' and rows['Zoom to Fit']=='—',rows
# Reveal Hidden Elements: the hidden walls show tinted; hiding while on keeps it shown, tinted;
# Unhide in View shows one for good; off, the rest hide again.
run('Tetragon_RevealHidden')
assert not view.hidden and view.tinted==walls,(view.hidden,view.tinted)
assert view.messages[-1].startswith('Reveal Hidden Elements: 6 hidden'),view.messages[-1]
view.current=['ws1'];run('Tetragon_HideInView')
assert not view.hidden and view.tinted==walls|{'ws1'}
view.current=['e'];run('Tetragon_UnhideInView')
assert 'e' not in view.tinted
run('Tetragon_RevealHidden')
assert view.hidden==(walls-{'e'})|{'ws1'} and not view.tinted,(view.hidden,view.tinted)
view.hidden=set();run('Tetragon_RevealHidden')
assert view.messages[-1]=='Nothing is hidden in this model.' and not view.tinted
""",
        Path(__file__).resolve().parents[1] / "freecad" / "Tetragon",
        json.dumps(project),
    )


def test_the_studio_form_edits_a_stacked_walls_parts(settings):
    """Studio's Build-up section edits Wall.stack in rows, the top part first as Revit lists
    them: the values come back bottom first, a part's layers and colour kept; Add part puts a
    Variable part on top, the old top taking a height; the result is a valid stacked wall."""
    freecad = Path(__file__).resolve().parents[1] / "freecad" / "Tetragon"
    out = runtime_check(
        settings,
        r"""
import json, sys
from tetragon.freecad_native import bootstrap
App=bootstrap()
from PySide import QtGui
app=QtGui.QApplication.instance() or QtGui.QApplication([])
sys.path.insert(0,sys.argv[1])
import tetragon_studio
from tetragon.models import Wall
plinth={"height_mm":1000,"thickness_mm":480,"offset_mm":-60,"material":"Red brick",
        "display_color":"#6b3a2a","layers":[{"material":"Red brick","thickness_mm":480}]}
rendered={"thickness_mm":360,"material":"Rendered masonry"}
spec={"name":"stack","type":"list","label":"Stack","items":{"type":"object"}}
row=tetragon_studio.FieldRow(spec,{"stack":[plinth,rendered]})
editor=row.editor
assert isinstance(editor,tetragon_studio.StackEditor)
assert row.value()==[plinth,rendered], row.value()
first=editor.layout_.itemAt(1).widget().findChild(QtGui.QLineEdit)
assert first.text()=="Rendered masonry"  # the top part listed first
assert editor.rows[-1][3].text()=="Variable"
editor._add()
value=editor.value()
assert [p.get("height_mm") for p in value]==[1000,1000,None], value
assert value[0]["layers"]==plinth["layers"] and value[0]["display_color"]=="#6b3a2a"
wall={"id":"w","storey":"g","start":[0,0],"end":[6000,0],"height_mm":3000,"thickness_mm":360}
Wall.model_validate({**wall,"stack":value})
editor._remove(editor.rows[1])
assert [p.get("material","") for p in editor.value()]==["Red brick",""]
print("ok", editor.note.text())
""",
        freecad,
    )
    assert out.startswith("ok 2 parts, 1000 mm given, the top one taking the rest"), out


def test_type_properties_edits_a_stacked_wall_in_studios_editor(settings):
    """Type Properties' Structure row: Edit… opens Studio's StackEditor in a dialog; on OK the
    parts it holds are committed to the row and the button counts them."""
    freecad = Path(__file__).resolve().parents[1] / "freecad" / "Tetragon"
    out = runtime_check(
        settings,
        r"""
import sys
from tetragon.freecad_native import bootstrap
App=bootstrap()
from PySide import QtGui
app=QtGui.QApplication.instance() or QtGui.QApplication([])
sys.path.insert(0,sys.argv[1])
import tetragon_properties, tetragon_studio
stack=[{"height_mm":1000,"thickness_mm":480},{"thickness_mm":360}]
row={"key":"stack","label":"Stack","value":stack,"mixed":False,"editable":True,
     "spec":{"name":"stack","type":"list","items":{"type":"object"}}}
committed=[]
edit=tetragon_properties.editor(row, lambda r, v: committed.append(v))
assert isinstance(edit, QtGui.QPushButton) and edit.text()=="Edit… (2 parts)", edit.text()
def accept(dialog):
    editor=dialog.findChild(tetragon_studio.StackEditor)
    assert editor.value()==stack
    editor._add()  # a part on top
    return 1
QtGui.QDialog.exec_=accept
edit.click()
(value,)=committed
assert [p.get("height_mm") for p in value]==[1000,1000,None], value
assert edit.text()=="Edit… (3 parts)" and edit.dialog.windowTitle()=="Edit Stacked Wall"
layers={"key":"layers","label":"Structure","value":[],"mixed":False,"editable":True,
        "spec":{"name":"layers","type":"list","items":{"type":"object"}}}
assert tetragon_properties.editor(layers, lambda r, v: None).text()=="Edit…"
print("ok")
""",
        freecad,
    )
    assert out.strip().endswith("ok"), out


def test_ribbon_buttons_grey_out_in_one_grey_with_their_commands(settings):
    """A greyed-out ribbon button's icon is one grey: its ink and its blue both the theme's ink,
    faded as one to 35 %. The button follows the enabled state FreeCAD keeps on its command's
    action; without FreeCAD's GUI it is left as it is."""
    runtime_check(
        settings,
        r"""
import sys
from tetragon.freecad_native import bootstrap
App=bootstrap()
from PySide import QtGui,QtCore
app=QtGui.QApplication.instance() or QtGui.QApplication([])
sys.path.insert(0,sys.argv[1])
import tetragon_ribbon,tetragon_studio

def colours(pixmap):
    image=pixmap.toImage().convertToFormat(QtGui.QImage.Format_ARGB32)
    return [c for c in (QtGui.QColor.fromRgba(image.pixel(x,y))
            for x in range(image.width()) for y in range(image.height())) if c.alpha()]

ink='#e8e8e8'
normal=colours(tetragon_studio.svg_pixmap('ribbon-wall',ink,32))
assert any(c.blue()-c.red()>100 for c in normal)
faded=colours(tetragon_studio.svg_pixmap('ribbon-wall',ink,32,accent=ink,opacity=tetragon_ribbon.DISABLED))
assert faded and not any(abs(c.blue()-c.red())>8 for c in faded)
assert max(c.alpha() for c in faded)<=round(255*tetragon_ribbon.DISABLED)+1
icon=tetragon_studio.svg_icon('ribbon-wall',ink,32,disabled_color=ink,disabled_opacity=tetragon_ribbon.DISABLED)
assert icon.availableSizes(QtGui.QIcon.Disabled)
# The ribbon's accent is tetragon.sh's glacier: no logo blue left in a tinted icon.
glacier=QtGui.QColor(tetragon_studio.GLACIER)
tinted=colours(tetragon_studio.svg_pixmap('ribbon-wall',ink,32,accent=tetragon_studio.GLACIER))
assert not any(c.blue()-c.red()>100 for c in tinted)
assert any(abs(c.red()-glacier.red())<6 and abs(c.green()-glacier.green())<6
           and abs(c.blue()-glacier.blue())<6 for c in tinted)
assert tetragon_studio.icon_accent() in (tetragon_studio.GLACIER, tetragon_studio.GLACIER_DEEP)
glacial=tetragon_studio.svg_icon('ribbon-wall',ink,32,accent=tetragon_studio.GLACIER)
assert glacial.availableSizes(QtGui.QIcon.Normal)
action=QtGui.QAction(None)
button=QtGui.QToolButton()
tetragon_ribbon.link(action,button)
assert button.isEnabled()
action.setEnabled(False)
assert not button.isEnabled()
action.setEnabled(True)
assert button.isEnabled()
tetragon_ribbon.follow('Tetragon_NoSuchCommand',button)
assert button.isEnabled()
""",
        Path(__file__).resolve().parents[1] / "freecad" / "Tetragon",
    )


def test_properties_palette_edits_the_project_and_the_live_model_follows(settings):
    """Small edits in FreeCAD reach the project: the palette sets a sill, Undo and Redo restore
    revisions, Edit Type changes every window of the type, and Delete takes a wall with its
    windows. Each goes through the real CLI, revision-checked, and the live model follows."""
    data = live_project()
    ws = Workspace(settings.workspace)
    project = ws.save(Project.model_validate(data))
    build(settings, ws, project, ["fcstd"])
    current = Project.model_validate(ws.load("live").model_dump()).model_dump(mode="json")
    (settings.workspace / "current.json").write_text(json.dumps(current))
    runtime_check(
        settings,
        r"""
import json,sys,time
from pathlib import Path
from tetragon.freecad_native import bootstrap
App=bootstrap()
from PySide import QtGui,QtCore
app=QtGui.QApplication.instance() or QtGui.QApplication([])
sys.path.insert(0,sys.argv[1])
import tetragon_live,tetragon_properties,tetragon_studio
workspace=Path(sys.argv[2])
tetragon_live.workspace=lambda: workspace

def wait(test,limit=90):
    end=time.monotonic()+limit
    while time.monotonic()<end:
        app.processEvents();time.sleep(0.03)
        if test(): return True
    raise AssertionError('timed out')

class View(tetragon_live.FreeCADView):
    def __init__(self): self.doc=None;self.current=[];self.messages=[]
    def active_document(self): return self.doc
    def selected_ids(self,name): return self.current
    def select(self,doc,objects): self.current=[o.TetragonId for o in objects]
    def show_model(self,doc): self.doc=doc
    def mark_saved(self,doc): pass
    def message(self,text): self.messages.append(text)
    def busy(self,on): pass

view=View();runner=tetragon_studio.Runner()
session=tetragon_live.LiveSession(view,workspace,'live',runner)
session.open(json.loads((workspace/'current.json').read_text()))
assert session.state=='live',session.message
doc=session.document()
objects=lambda: {o.TetragonId:o for o in doc.Objects if hasattr(o,'TetragonId')}
spec=lambda id: next(e for e in session.project['elements'] if e['id']==id)
palette=tetragon_properties.PropertiesPalette(view,runner)
wait(lambda: 'window' in tetragon_properties._state['schemas'])
view.current=['ws1'];palette.refresh()
assert palette.category.text()=='Windows (1)' and palette.types.isEnabled()
rows={palette.grid.topLevelItem(g).child(r).text(0):palette.grid.itemWidget(palette.grid.topLevelItem(g).child(r),1)
      for g in range(palette.grid.topLevelItemCount()) for r in range(palette.grid.topLevelItem(g).childCount())}
assert {'Level','Sill Height','Head Height','Host','Mark','Element ID'}<=set(rows),sorted(rows)
start=session.project['revision']
rows['Sill Height'].setText('600');rows['Sill Height'].editingFinished.emit()
wait(lambda: session.project['revision']==start+1)
assert spec('ws1')['sill_mm']==600 and abs(objects()['ws1'].Sill.Value-600)<1e-9
assert session.report['changed']==['ws1']
done=[];session.undo(lambda ok,text: done.append(ok));wait(lambda: done)
assert done==[True] and spec('ws1')['sill_mm']==900 and abs(objects()['ws1'].Sill.Value-900)<1e-9
done=[];session.redo(lambda ok,text: done.append(ok));wait(lambda: done)
assert done==[True] and spec('ws1')['sill_mm']==600
palette.refresh()
# A sill is the instance's own: the three windows are still one type.
dialog=tetragon_properties.TypeProperties(palette,spec('ws1'))
assert dialog.note.text()=='These values apply to 3 elements of this type.',dialog.note.text()
before=session.project['revision']
dialog.values={'width_mm':1100};dialog.apply()
wait(lambda: session.project['revision']==before+1)
assert {spec(i)['width_mm'] for i in ('ws1','ws2','we')}=={1100}
# Duplicate gives the selection a type of its own.
dialog=tetragon_properties.TypeProperties(palette,spec('ws1'))
before=session.project['revision']
dialog.values={'width_mm':900};dialog.duplicate_as('narrow')
wait(lambda: session.project['revision']==before+1)
assert spec('ws1')['width_mm']==900 and spec('ws2')['width_mm']==1100
palette.refresh()
assert [palette.types.itemText(i) for i in range(palette.types.count())]==['1100 x 1200 mm  (2)','900 x 1200 mm  (1)']
before=session.project['revision']
done=[];session.delete(['s'],lambda ok,text: done.append((ok,text)));wait(lambda: done)
assert done[0][0],done
ids={e['id'] for e in session.project['elements']}
assert not {'s','ws1','ws2'}&ids and 'e' in ids and not {'s','ws1','ws2'}&set(objects())
before=session.project['revision']
done=[];session.edit([dict(spec('e'),height_mm=-5)],(),'bad',lambda ok,text: done.append((ok,text)));wait(lambda: done)
assert not done[0][0] and session.project['revision']==before,done
session.close_model()
runner.shutdown()
""",
        Path(__file__).resolve().parents[1] / "freecad" / "Tetragon",
        settings.workspace,
    )


def test_undo_and_redo_step_back_and_forth_over_more_than_one_edit(settings):
    """Revit's Undo and Redo, more than one step: two edits, two Undo, two Redo, Undo. An Undo
    saves the revision before its edit again, as a new revision; the edit before it must undo
    from there (it was refused as a change made outside FreeCAD), and Redo likewise."""
    data = live_project()
    ws = Workspace(settings.workspace)
    project = ws.save(Project.model_validate(data))
    build(settings, ws, project, ["fcstd"])
    current = Project.model_validate(ws.load("live").model_dump()).model_dump(mode="json")
    (settings.workspace / "current.json").write_text(json.dumps(current))
    runtime_check(
        settings,
        r"""
import json,sys,time
from pathlib import Path
from tetragon.freecad_native import bootstrap
App=bootstrap()
from PySide import QtGui
app=QtGui.QApplication.instance() or QtGui.QApplication([])
sys.path.insert(0,sys.argv[1])
import tetragon_live,tetragon_studio
workspace=Path(sys.argv[2])
tetragon_live.workspace=lambda: workspace

def wait(test,limit=90):
    end=time.monotonic()+limit
    while time.monotonic()<end:
        app.processEvents();time.sleep(0.03)
        if test(): return True
    raise AssertionError('timed out')

class View(tetragon_live.FreeCADView):
    def __init__(self): self.doc=None;self.current=[];self.messages=[]
    def active_document(self): return self.doc
    def selected_ids(self,name): return self.current
    def show_model(self,doc): self.doc=doc
    def mark_saved(self,doc): pass
    def message(self,text): self.messages.append(text)
    def busy(self,on): pass

view=View();runner=tetragon_studio.Runner()
session=tetragon_live.LiveSession(view,workspace,'live',runner)
session.open(json.loads((workspace/'current.json').read_text()))
assert session.state=='live',session.message
sill=lambda: next(e for e in session.project['elements'] if e['id']=='ws1')['sill_mm']
def run(call,*args):
    done=[];call(*args,lambda ok,text: done.append((ok,text)));wait(lambda: done)
    assert done[0][0],(call.__name__,done,sill())
assert sill()==900
for value in (600,700):
    window=next(e for e in session.project['elements'] if e['id']=='ws1')
    run(session.edit,[dict(window,sill_mm=value)],(),f'Sill {value}')
assert sill()==700
run(session.undo);assert sill()==600
run(session.undo);assert sill()==900
run(session.redo);assert sill()==600
run(session.redo);assert sill()==700
run(session.undo);assert sill()==600
session.close_model()
runner.shutdown()
""",
        Path(__file__).resolve().parents[1] / "freecad" / "Tetragon",
        settings.workspace,
    )


def test_a_stair_element_builds_as_a_stair_in_the_model_ifc_plan_and_section(
    settings, project_data
):
    """A stair element (two runs and a landing) builds as one IfcStair whose treads, risers,
    stringers and landing are its solids; an architectural plan draws it as Revit does (treads
    below the cut, a break, dashes above, the walk line and UP) and not as a cut fill, and the
    plan of the level it climbs to draws it from above (its part over the lower cut, the break,
    the walk line down and DN); a section cuts it."""
    from tetragon import placing

    project_data["storeys"].append(
        {"id": "first", "name": "First", "elevation_mm": 3000, "height_mm": 3000}
    )
    layout = placing.stair_layout(
        project_data, "ground", (1000, 500), [(1000, 500 + 6 * 280), (5000, 2770)]
    )
    project_data["elements"].append(placing.stair_record(layout))
    project_data["elements"].append(
        {"kind": "wall", "id": "upper", "storey": "first", "start": [0, 0], "end": [6000, 0],
         "height_mm": 3000, "thickness_mm": 300}
    )  # fmt: skip
    project_data["drawings"] = [
        {"id": "plan", "title": "Ground plan", "kind": "plan", "axis": "z",
         "position_mm": 1200, "detail": "architectural"},
        {"id": "first", "title": "First floor plan", "kind": "plan", "axis": "z",
         "position_mm": 4200, "detail": "architectural"},
        {"id": "cut", "title": "Section", "kind": "section", "axis": "x",
         "position_mm": 1000, "detail": "architectural"},
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["ifc", "svg"])
    assert result["valid"], result
    stair = next(e for e in result["elements"] if e["id"] == "stair_1")
    assert stair["kind"] == "stair" and stair["volume_m3"] > 0
    assert stair["bounds_mm"][5] == pytest.approx(3040, abs=5)  # the stringers' top, above 3000
    directory = Path(result["directory"])
    ifc = (directory / "building.ifc").read_text()
    assert "IFCSTAIR(" in ifc
    plan = (directory / "plan.svg").read_text()
    for role in ("stair-below", "stair-above", "stair-break", "stair-walk", "stair-up"):
        assert f'class="{role}"' in plan, role
    assert 'data-element="stair_1"' in plan and 'class="stair-down"' not in plan
    upper = ElementTree.parse(directory / "first.svg").getroot()
    drawn = {n.get("class") for n in upper.iter() if n.get("data-element") == "stair_1"}
    assert drawn == {"stair-below", "stair-break", "stair-walk", "stair-down"}, drawn
    (down,) = [n for n in upper.iter() if n.get("class") == "stair-down"]
    assert "".join(down.itertext()) == "DN"
    # Both plans keep their sheet's frame and title block where a sheet finds them.
    from tetragon.sheet_composition import content

    for drawing in project_data["drawings"][:2]:
        content((directory / f"{drawing['id']}.svg").read_text(), drawing)
    section = ElementTree.parse(directory / "cut.svg").getroot()
    cut = [n for n in section.iter() if n.get("data-element") == "stair_1"]
    assert cut, "the section cuts the stair"


def test_a_stairs_up_label_keeps_off_the_room_tag_before_its_start(settings, project_data):
    """A stairwell's name and area stand just before the stair's first riser, where UP goes
    first: UP moves to a place clear of the tag instead of printing over it."""
    from tetragon import placing
    from tetragon.label_collisions import collisions

    layout = placing.stair_layout(project_data, "ground", (1000, 500), [(1000, 500 + 8 * 280)])
    project_data["elements"] = [placing.stair_record(layout)]
    project_data["rooms"] = [
        {"id": "hall", "name": "Stairwell", "storey": "ground", "label_position": [1150, 250],
         "outline": [[-2000, -3000], [4000, -3000], [4000, 4000], [-2000, 4000]]},
    ]  # fmt: skip
    project_data["drawings"] = [
        {"id": "plan", "title": "Ground plan", "kind": "plan", "axis": "z", "scale": 100,
         "position_mm": 1200, "detail": "architectural"},
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    svg = (Path(build(settings, ws, project, ["svg"])["directory"]) / "plan.svg").read_text()
    assert 'class="stair-up"' in svg and ">Stairwell<" in svg
    clashes = [
        c for c in collisions(svg) if {"stair-up", "room-tag"} == {c["a_class"], c["b_class"]}
    ]
    assert clashes == []


def test_a_callouts_head_and_name_keep_off_the_marks_already_drawn(settings, project_data):
    """A callout's head goes off its region's top right corner, its name beside it; where that
    name would print over a door's mark, the head goes off another corner, clear of it."""
    from tetragon import placing
    from tetragon.label_collisions import collisions

    project_data["elements"].append(
        {"kind": "door", "id": "front", "storey": "ground", "host": "wall", "offset_mm": 4500,
         "width_mm": 900, "height_mm": 2100, "swing": "out"}
    )  # fmt: skip
    plan = {"id": "plan", "title": "Ground floor", "kind": "plan", "axis": "z", "scale": 100,
            "position_mm": 1200, "detail": "architectural"}  # fmt: skip
    project_data["drawings"] = [plan]
    callout = placing.callout(project_data, "plan", (500, -2000), (1500, 150))
    project_data["drawings"].append(callout)
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    svg = (Path(build(settings, ws, project, ["svg"])["directory"]) / "plan.svg").read_text()
    assert 'class="callout-name"' in svg and 'class="opening-tag"' in svg
    clashes = [c for c in collisions(svg) if "callout-name" in (c["a_class"], c["b_class"])]
    assert clashes == []


def test_a_stacked_stair_is_drawn_once_on_the_level_it_climbs_to(settings):
    """A U stair stacked over the one below, on the level that stair climbs to (the drawing
    audit's S1–S6): the stair below is drawn by its symbol only, not as well by its treads
    seen through the floor's opening; nothing of it inside the flight going up; its DN arrow
    on the half landing, well clear of the UP arrow at the break; each walk line starts at a
    dot; the break has a zigzag; and UP stands clear of the section line up the flight."""
    from tetragon import placing

    def wall(id, storey, start, end):
        return {"kind": "wall", "id": id, "storey": storey, "start": start, "end": end,
                "height_mm": 3000, "thickness_mm": 300, "role": "exterior"}  # fmt: skip

    data = {
        "id": "stacked",
        "name": "Stacked stair",
        "storeys": [
            {"id": "ground", "name": "Ground", "elevation_mm": 0, "height_mm": 3000},
            {"id": "first", "name": "First", "elevation_mm": 3000, "height_mm": 3000},
        ],
        "elements": [],
        "drawings": [
            {"id": "first", "title": "First floor plan", "kind": "plan", "axis": "z",
             "position_mm": 4200, "detail": "architectural"},
            # Through the first flight's walk line, as the showcase's A-A runs.
            {"id": "aa", "title": "A-A", "kind": "section", "axis": "x", "position_mm": 1000,
             "direction": -1, "detail": "architectural"},
        ],
    }  # fmt: skip
    ring = [[0, 0], [3600, 0], [3600, 4200], [0, 4200]]
    for storey in ("ground", "first"):
        data["elements"] += [wall(f"{storey}_{i}", storey, ring[i], ring[(i + 1) % 4])
                             for i in range(4)]  # fmt: skip
        layout = placing.stair_layout(data, storey, (1000, 500),
                                      [(1000, 2740), (1770, 3230), (2540, 780)],
                                      prefix=f"stair_{storey}")  # fmt: skip
        data["elements"].append(placing.stair_record(layout))
    well = [[500, 400], [3040, 400], [3040, 3730], [500, 3730]]
    data["elements"].append(
        {"kind": "slab", "id": "first_floor", "storey": "first", "outline": ring,
         "base_mm": -200, "thickness_mm": 200, "openings": [well]}
    )  # fmt: skip
    project = Project.model_validate(data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["svg"])
    assert result["valid"], result
    root = ElementTree.parse(Path(result["directory"]) / "first.svg").getroot()
    frame = [float(v) for v in root.get("data-view-frame").split()]
    left, top, scale, xmin, ymin = frame

    def paper(x, y):
        return left + (x - xmin) / scale, top + (-y - ymin) / scale

    def points(d):
        values = [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?(?:e-?\d+)?", d)]
        return list(zip(values[0::2], values[1::2], strict=True))

    def subpaths(d):
        return [points(part) for part in re.split(r"(?=M)", d) if part.strip()]

    # 1. The stair below is not drawn again by its treads through the floor's opening: the
    # projection (model mm) has nothing over the stairs, inside the well.
    projected = [
        p for g in root.iter() if g.get("class") == "projection"
        for n in g.iter() if n.tag.endswith("path") and re.fullmatch(r"[\sML\d.\-e]+", n.get("d"))
        for p in points(n.get("d"))
    ]  # fmt: skip
    inside = [(x, y) for x, y in projected if 520 < x < 3020 and 510 < y < 3710]
    assert not inside, inside[:5]

    def drawn(css, element):
        return [n for n in root.iter() if n.get("class") == css
                and n.get("data-element") == element]  # fmt: skip

    # 2. Nothing of the stair below inside the first flight going up (x 510-1490, y 500-2740).
    run = (*paper(510, 2740), *paper(1490, 500))
    below = [p for n in drawn("stair-below", "stair_ground") for line in subpaths(n.get("d"))
             for p in zip(line, line[1:], strict=False)]  # fmt: skip
    assert below
    middles = [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) for a, b in below]
    under = [m for m in middles if run[0] + 0.1 < m[0] < run[2] - 0.1 and run[1] + 0.1 < m[1] < run[3] - 0.1]  # fmt: skip
    assert not under, under

    # 3. The walk lines' arrows (each walk's last subpath is its arrowhead, its tip in the
    # middle) stand apart: DN's on the half landing, UP's at the break.
    def tip(element):
        (path,) = [n for n in drawn("stair-walk", element) if n.tag.endswith("path")]
        return subpaths(path.get("d"))[-1][1]

    up_tip, down_tip = tip("stair_first"), tip("stair_ground")
    assert math.dist(up_tip, down_tip) >= 3, (up_tip, down_tip)
    assert math.dist(down_tip, paper(1000, 3230)) < 0.01
    # 4. Each walk line starts at a dot.
    for element in ("stair_first", "stair_ground"):
        assert [n for n in drawn("stair-walk", element) if n.tag.endswith("circle")], element
    # 5. The break has a zigzag across it: more than its two ends.
    (cut,) = drawn("stair-break", "stair_first")
    assert len(points(cut.get("d"))) >= 6
    # 6. UP stands clear of the section line, which runs up the flight's walk line.
    (line,) = [n for n in root.iter() if n.get("class") == "section-line"]
    section_x = points(line.get("d"))[0][0]
    (label,) = drawn("stair-up", "stair_first")
    size, x = float(label.get("font-size")), float(label.get("x"))
    half = len("UP") * size * 0.65 / 2
    assert not x - half <= section_x <= x + half, (x, section_x)


def test_a_technical_elevation_has_a_line_hierarchy_a_ground_line_and_roof_courses(settings):
    """A technical elevation as a practice draws one (the drawing audit's E1-E3): the building's
    silhouette heaviest (0.5), the rest by how far the surfaces either side of an edge lie apart
    in depth (at least three pens in all), no line where one storey's wall stands on the
    other's, a 0.7 ground line running on past the building, and a slate roof's courses."""

    def wall(id, storey, start, end):
        return {"kind": "wall", "id": id, "storey": storey, "start": start, "end": end,
                "height_mm": 3000, "thickness_mm": 300, "role": "exterior"}  # fmt: skip

    elements = []
    ring = [[0, 0], [8000, 0], [8000, 6000], [0, 6000]]
    for storey in ("ground", "first"):
        elements += [wall(f"{storey}_{i}", storey, ring[i], ring[(i + 1) % 4]) for i in range(4)]
        elements.append(
            {"kind": "window", "id": f"{storey}_w", "storey": storey, "host": f"{storey}_0",
             "offset_mm": 1000, "width_mm": 1200, "height_mm": 1500, "sill_mm": 900}
        )  # fmt: skip
    # A ground slab under the walls, its underside 200 below their foot: in the ground.
    elements.append({"kind": "slab", "id": "ground_floor", "storey": "ground",
                     "outline": [[-150, -150], [8150, -150], [8150, 6150], [-150, 6150]],
                     "base_mm": -200, "thickness_mm": 200})  # fmt: skip
    elements.append(
        {"kind": "roof", "id": "roof", "storey": "first", "origin": [-150, -150],
         "length_mm": 8300, "width_mm": 6300, "eaves_mm": 3000, "pitch_deg": 40,
         "thickness_mm": 200, "overhang_mm": 300, "roof_type": "gable", "material": "Slate"}
    )  # fmt: skip
    data = {
        "id": "house", "name": "House",
        "storeys": [{"id": "ground", "name": "Ground", "elevation_mm": 0, "height_mm": 3000},
                    {"id": "first", "name": "First", "elevation_mm": 3000, "height_mm": 3000}],
        "elements": elements,
        "drawings": [{"id": "south", "title": "South", "kind": "elevation", "axis": "y",
                      "direction": -1, "detail": "architectural"}],
    }  # fmt: skip
    project = Project.model_validate(data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["svg"])
    assert result["valid"], result
    root = ElementTree.parse(Path(result["directory"]) / "south.svg").getroot()
    left, top, scale, xmin, ymin = (float(v) for v in root.get("data-view-frame").split())

    def segments(node):
        """A projection's line segments, in its own frame (model mm, y up)."""
        out = []
        for n in node.iter():
            if n.tag.endswith("path") and re.fullmatch(r"[\sML\d.\-e]+", n.get("d") or ""):
                for run in re.split(r"(?=M)", n.get("d")):
                    v = [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?(?:e-?\d+)?", run)]
                    points = list(zip(v[0::2], v[1::2], strict=True))
                    out += list(zip(points, points[1:], strict=False))
        return out

    projections = [g for g in root.iter() if g.get("class") == "projection"]
    lines = [s for g in projections for s in segments(g)]
    # Nothing below grade, the walls' foot at 0: the slab's edge lies in the ground.
    assert lines and min(p[1] for s in lines for p in s) > -1
    # No line where the first floor's wall stands on the ground floor's, across the facade.
    joints = [s for s in lines if abs(s[0][1] - 3000) < 1 and abs(s[1][1] - 3000) < 1
              and abs(s[0][0] - s[1][0]) > 500]  # fmt: skip
    assert not joints, joints[:3]
    # Pens: the silhouette at 0.5 mm, and at least three widths in all.
    pens = {float(g.get("stroke-width")) / scale: g for g in root.iter()
            if g.get("class") in ("silhouette",) or (g.get("class") or "").startswith("pen-")}  # fmt: skip
    assert len(pens) >= 3 and 0.5 in pens, sorted(pens)
    outline = segments(pens[0.5])
    assert outline
    # The ground line: 0.7 wide, on past the building's outline on both sides.
    (ground,) = [n for n in root.iter() if n.get("class") == "ground-line"]
    assert float(ground.get("stroke-width")) >= 0.7
    ends = [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?", ground.get("d"))]
    xs = [left + (p[0] - xmin) / scale for s in outline for p in s]
    assert ends[0] < min(xs) - 10 and ends[2] > max(xs) + 10, (ends, min(xs), max(xs))
    # The slate roof's courses, under the lines.
    courses = [s for g in root.iter() if g.get("class") == "surface-pattern" for s in segments(g)]
    assert len(courses) >= 10


def test_a_section_stands_on_earth_and_poches_its_cut_by_material(settings):
    """A section as a practice draws one (the drawing audit's X1-X5): a 0.7 ground line at
    the foot of the walls, with a band of earth hatched under it, on which the building and a
    cut garden wall stand; the cut stair pochéd, not white; walls, floor slabs and the stair
    hatched each by its material; each cut's own outline thin and their outer outline 0.45;
    what lies just beyond the cut 0.25, further back 0.13."""
    from tetragon import placing

    def wall(id, storey, start, end, **extra):
        return {"kind": "wall", "id": id, "storey": storey, "start": start, "end": end,
                "height_mm": 3000, "thickness_mm": 300, "role": "exterior", **extra}  # fmt: skip

    ring = [[0, 0], [3600, 0], [3600, 4200], [0, 4200]]
    data = {
        "id": "cut", "name": "Cut",
        "storeys": [{"id": "ground", "name": "Ground", "elevation_mm": 0, "height_mm": 3000},
                    {"id": "first", "name": "First", "elevation_mm": 3000, "height_mm": 3000}],
        "elements": [wall(f"{s}_{i}", s, ring[i], ring[(i + 1) % 4])
                     for s in ("ground", "first") for i in range(4)],
        "drawings": [{"id": "aa", "title": "A-A", "kind": "section", "axis": "x",
                      "position_mm": 1000, "direction": -1, "detail": "architectural"},
                     {"id": "floor", "title": "Floor", "kind": "section", "axis": "x",
                      "position_mm": 1000, "detail": "architectural",
                      "element_ids": ["first_floor"]}],
    }  # fmt: skip
    data["elements"] += [
        {"kind": "slab", "id": "ground_floor", "storey": "ground", "outline": ring,
         "base_mm": -200, "thickness_mm": 200},
        {"kind": "slab", "id": "first_floor", "storey": "first", "outline": ring,
         "base_mm": -200, "thickness_mm": 200,
         "openings": [[[500, 400], [3040, 400], [3040, 3730], [500, 3730]]]},
        # A garden wall 3 m out from the house, cut by the section as well.
        wall("garden", "ground", [0, -3000], [3600, -3000], height_mm=1800,
             thickness_mm=200, role="unspecified"),
    ]  # fmt: skip
    layout = placing.stair_layout(data, "ground", (1000, 500),
                                  [(1000, 2740), (1770, 3230), (2540, 780)])  # fmt: skip
    data["elements"].append(placing.stair_record(layout))
    stair_id = data["elements"][-1]["id"]
    project = Project.model_validate(data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["svg"])
    assert result["valid"], result
    root = ElementTree.parse(Path(result["directory"]) / "aa.svg").getroot()
    left, top, scale, xmin, ymin = (float(v) for v in root.get("data-view-frame").split())
    grade = top + (-0 - ymin) / scale  # the walls' foot, at 0

    def numbers(d):
        return [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?", d)]

    def by_class(css):
        return [n for n in root.iter() if n.get("class") == css]

    # X1: the ground line at the walls' foot, 0.7, and earth hatched under it.
    (ground,) = by_class("ground-line")
    assert float(ground.get("stroke-width")) >= 0.7
    assert all(abs(y - grade) < 0.01 for y in numbers(ground.get("d"))[1::2])
    (earth,) = by_class("earth-hatch")
    ys = numbers(earth.get("d"))[1::2]
    assert ys and min(ys) >= grade - 0.01 and max(ys) > grade + 5
    # X2: the cut stair is pochéd.
    stair = [n for n in by_class("cut") if n.get("data-element") == stair_id]
    assert stair and all(n.get("fill") not in ("white", "#ffffff") for n in stair)
    # X4: hatches by material: brick walls, concrete slabs, the timber stair.
    materials = {n.get("data-material") for n in by_class("material-hatch")}
    assert {"masonry", "concrete", "timber"} <= materials, materials
    # X5: each cut's outline thin, one outer outline over them all at 0.45.
    walls = [n for n in by_class("cut") if n.get("data-element") == "joined-walls"]
    assert walls and all(float(n.get("stroke-width")) < 0.45 for n in walls)
    (outline,) = by_class("cut-outline")
    assert float(outline.get("stroke-width")) == 0.45
    # X3: two pens beyond the cut.
    pens = {round(float(g.get("stroke-width")) / scale, 2) for p in by_class("projection")
            for g in p.iter() if g.get("stroke-width")}  # fmt: skip
    assert {0.25, 0.13} <= pens, pens
    # A detail with no exterior wall in it does not know where the ground is.
    floor = ElementTree.parse(Path(result["directory"]) / "floor.svg").getroot()
    assert not {n.get("class") for n in floor.iter()} & {"earth", "earth-hatch", "ground-line"}


def test_a_sections_overall_dimensions_measure_what_it_shows(settings):
    """An L-shaped house cut through its narrow wing. Looking back at the wide front the section
    is as wide and high as the house; looking away from it, as the wing alone."""
    ring = [[0, 0], [10000, 0], [10000, 4000], [4000, 4000], [4000, 9000], [0, 9000]]
    data = {
        "id": "ell", "name": "Ell",
        "storeys": [{"id": "ground", "name": "Ground", "elevation_mm": 0, "height_mm": 3000}],
        "elements": [
            {"kind": "wall", "id": f"w{i}", "storey": "ground", "start": a, "end": b,
             "height_mm": 3000, "thickness_mm": 300, "role": "exterior"}
            for i, (a, b) in enumerate(zip(ring, ring[1:] + ring[:1], strict=True))
        ] + [
            {"kind": "slab", "id": "front", "storey": "ground", "base_mm": 3000,
             "outline": ring[:3] + [[0, 4000]], "thickness_mm": 500},
        ],
        "drawings": [
            {"id": id, "title": id, "kind": "section", "axis": "y", "position_mm": 6500,
             "direction": direction, "detail": "architectural"}
            for id, direction in (("back", 1), ("away", -1))
        ],
    }  # fmt: skip
    project = Project.model_validate(data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["svg"])
    assert result["valid"], result

    def overall(name):
        svg = (Path(result["directory"]) / f"{name}.svg").read_text()
        return re.findall(r">(\d+) overall<", svg)

    assert overall("back") == ["10300", "3500"]
    assert overall("away") == ["4300", "3000"]


def test_a_section_sees_a_door_through_an_opening_and_not_through_a_wall(settings):
    """Beyond a section's cut, a partition with a door hides what stands behind its solid
    part, here a second partition's door, and shows what its own door opening frames. Only
    what the cut plane crosses is clipped; what lies wholly beyond it is drawn whole. (One
    boolean over everything beyond the cut drew a door hidden like this one on one of the
    showcase block's four floors, and treads behind closed stringers; this small model
    doesn't reproduce that, it guards the hidden lines of elements drawn whole.)"""

    def wall(id, start, end, **extra):
        return {"kind": "wall", "id": id, "storey": "ground", "start": start, "end": end,
                "height_mm": 3000, "thickness_mm": 300, "role": "exterior", **extra}  # fmt: skip

    ring = [[0, 0], [6000, 0], [6000, 6000], [0, 6000]]
    data = {
        "id": "beyond", "name": "Beyond",
        "storeys": [{"id": "ground", "name": "Ground", "elevation_mm": 0, "height_mm": 3000}],
        "elements": [wall(f"w{i}", ring[i], ring[(i + 1) % 4]) for i in range(4)] + [
            wall("near", [3000, 150], [3000, 5850], thickness_mm=100, role="interior"),
            wall("far", [5000, 150], [5000, 5850], thickness_mm=100, role="interior"),
            {"kind": "slab", "id": "floor", "storey": "ground", "outline": ring,
             "base_mm": -200, "thickness_mm": 200},
            {"kind": "door", "id": "seen", "storey": "ground", "host": "near",
             "offset_mm": 650, "width_mm": 1000, "height_mm": 2100},
            {"kind": "door", "id": "hidden", "storey": "ground", "host": "far",
             "offset_mm": 3150, "width_mm": 1000, "height_mm": 2100},
        ],
        # Cut at x = 1000, looking east (+x) at both partitions.
        "drawings": [{"id": "aa", "title": "A-A", "kind": "section", "axis": "x",
                      "position_mm": 1000, "direction": -1, "detail": "architectural"}],
    }  # fmt: skip
    project = Project.model_validate(data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["svg"])
    assert result["valid"], result
    root = ElementTree.parse(Path(result["directory"]) / "aa.svg").getroot()
    # Lines beyond the cut, in the view's own frame: x is -y in the model, y is z.
    segments = [
        [tuple(float(v) for v in point.split()) for point in run.strip().split(" L ")]
        for group in root.iter()
        if group.get("class") == "projection"
        for node in group.iter()
        if node.get("d")
        for run in node.get("d").split("M")[1:]
    ]

    def drawn(y0, y1):
        """Length of the lines beyond the cut between model y0 and y1, below the doors' head
        and off the floor and the walls' heads."""
        total = 0.0
        for points in segments:
            if all(-y1 <= x <= -y0 and 50 <= z <= 2050 for x, z in points):
                total += sum(math.dist(a, b) for a, b in zip(points, points[1:], strict=False))
        return total

    # The near partition's door (y 800-1800), seen whole in its opening: frame and leaf.
    assert drawn(780, 1820) > 2 * 2000, drawn(780, 1820)
    # The far partition's door (y 3300-4300) stands behind the near partition's solid part.
    assert drawn(3280, 4320) == 0, drawn(3280, 4320)


def test_a_sheet_of_several_views_composes_their_sheets_and_leaves_them_as_they_were(
    settings, project_data
):
    """A sheet places an outline elevation, an architectural plan and a presentation plan,
    each its own sheet's content cropped to its ink, under a title block of its own; the
    views' own sheets are byte for byte what a build without the sheet draws."""
    project_data["drawings"] = [
        {"id": "south", "title": "South", "kind": "elevation", "axis": "y", "direction": -1},
        {"id": "plan", "title": "Ground plan", "kind": "plan", "axis": "z",
         "position_mm": 1200, "detail": "architectural", "sheet_number": "A-101"},
        {"id": "sales", "title": "Sales plan", "kind": "plan", "axis": "z",
         "position_mm": 1200, "detail": "architectural", "presentation": {}},
    ]  # fmt: skip
    plain = Project.model_validate(project_data)
    sheet = {"id": "s1", "number": "A-201", "name": "Plans and elevation",
             "views": [{"drawing": "south", "x_mm": 105, "y_mm": 90},
                       {"drawing": "plan", "x_mm": 300, "y_mm": 90},
                       {"drawing": "sales", "x_mm": 210, "y_mm": 200}]}  # fmt: skip
    with_sheet = Project.model_validate(dict(project_data, id="sheeted", sheets=[sheet]))
    ws = Workspace(settings.workspace)
    ws.save(plain)
    ws.save(with_sheet)
    before = Path(build(settings, ws, plain, ["svg", "pdf"])["directory"])
    result = build(settings, ws, with_sheet, ["svg", "pdf"])
    after = Path(result["directory"])
    for drawing in project_data["drawings"]:
        name = drawing["id"] + ".svg"
        assert (after / name).read_bytes() == (before / name).read_bytes(), name
    assert result["composed_sheets"] == [
        {"sheet_id": "s1", "number": "A-201", "views": ["south", "plan", "sales"]}
    ]
    svg = (after / "sheet-s1.svg").read_text()
    root = ElementTree.fromstring(svg)
    views = [n for n in root.iter() if n.get("data-drawing")]
    assert [v.get("data-drawing") for v in views] == ["south", "plan", "sales"]
    # The views' own title blocks stay behind; the sheet has its own.
    assert "TETRAGON" not in svg and ">A-201</text>" in svg and svg.count("A-101") == 0
    assert (after / "sheet-s1.pdf").read_bytes()[:4] == b"%PDF"
    names = [Path(e).name for e in result["exports"]]
    assert "sheet-s1.pdf" in names and "drawing-set.pdf" in names


def test_a_legend_prints_on_two_sheets_and_a_keynote_legend_by_sheet(settings, project_data):
    """Revit's Legend on several sheets (models.SheetLegend): the plan's legend prints on both
    composed sheets, drawn from the plan as it is; a Keynote Legend by sheet keys the wall's
    keynote on the sheet showing the plan that keynotes it, and is left off the other."""
    from tetragon import keynotes, placing

    project_data["elements"][0]["keynote"] = "B1"
    plan = {"id": "plan", "title": "Ground plan", "kind": "plan", "axis": "z",
            "position_mm": 1200, "detail": "architectural", "scale": 50}  # fmt: skip
    plan = placing.region(plan, [(0, 0), (1000, 0), (1000, 1000)], fill_pattern="brick", z=1200)
    plan = placing.legend(plan, (6000, 3000), title="Materials", z=1200)
    plan = keynotes.placed(plan, project_data["elements"], (2500, -1500), element_id="wall",
                           z=1200)  # fmt: skip
    south = {"id": "south", "title": "South", "kind": "elevation", "axis": "y", "direction": -1}
    sheets = [
        {"id": "s1", "number": "A-201", "name": "Plan", "views": [
            {"drawing": "plan", "x_mm": 200, "y_mm": 120}],
         "legends": [{"x_mm": 330, "y_mm": 30, "drawing": "plan", "legend": "legend_1"},
                     {"x_mm": 330, "y_mm": 90, "keynotes": True}]},
        {"id": "s2", "number": "A-202", "name": "Elevation", "views": [
            {"drawing": "south", "x_mm": 200, "y_mm": 120}],
         "legends": [{"x_mm": 330, "y_mm": 30, "drawing": "plan", "legend": "legend_1"},
                     {"x_mm": 330, "y_mm": 90, "keynotes": True}]},
    ]  # fmt: skip
    data = {**project_data, "id": "legends", "drawings": [plan, south], "sheets": sheets,
            "keynotes": keynotes.parsed("B1\tBrick wall\n")}  # fmt: skip
    project = Project.model_validate(data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    after = Path(build(settings, ws, project, ["svg", "pdf"])["directory"])
    one, two = ((after / f"sheet-{s}.svg").read_text() for s in ("s1", "s2"))
    for svg in (one, two):
        assert svg.count('class="sheet-legend"') >= 1 and ">Materials</text>" in svg
    assert ">Brick wall</text>" in one and one.count('class="sheet-legend"') == 2
    assert ">Brick wall</text>" not in two and two.count('class="sheet-legend"') == 1
    assert (after / "sheet-s2.pdf").read_bytes()[:4] == b"%PDF"


def test_revision_clouds_and_the_revision_schedule_print_on_their_sheets(settings, project_data):
    """Revit's revisions: a cloud of P02 on the plan prints scalloped with its tag; the plan's
    own sheet lists P01 (named) and P02 (clouded), and its title block reads P02; a sheet of
    several views lists its own and those clouded on its views, and the section's sheet none."""
    revisions = [
        {"id": "p01", "number": "P01", "date": "2026-11-20", "description": "First proposal"},
        {"id": "p02", "number": "P02", "date": "2026-12-07", "description": "Window moved"},
    ]  # fmt: skip
    cloud = {"id": "cloud", "kind": "revision_cloud", "revision_id": "p02",
             "points": [[500, -800, 0], [3500, -800, 0], [3500, 800, 0], [500, 800, 0]]}  # fmt: skip
    project_data["drawings"] = [
        {"id": "plan", "title": "Ground plan", "kind": "plan", "axis": "z", "position_mm": 1200,
         "detail": "architectural", "sheet_number": "A-101", "revisions": ["p01"],
         "annotations": [cloud]},
        {"id": "aa", "title": "A-A", "kind": "section", "axis": "x", "position_mm": 2000,
         "detail": "architectural", "sheet_number": "A-301"},
    ]  # fmt: skip
    sheet = {"id": "s1", "number": "A-201", "name": "Plan and section", "views": [
        {"drawing": "plan", "x_mm": 120, "y_mm": 120}, {"drawing": "aa", "x_mm": 300, "y_mm": 120}]}  # fmt: skip
    project = Project.model_validate(dict(project_data, revisions=revisions, sheets=[sheet]))
    ws = Workspace(settings.workspace)
    ws.save(project)
    directory = Path(build(settings, ws, project, ["svg", "pdf"])["directory"])
    ns = "{http://www.w3.org/2000/svg}"

    def schedule(name):
        root = ElementTree.parse(directory / name).getroot()
        tables = [g for g in root.iter(ns + "g") if g.get("class") == "revision-schedule"]
        return [[t.text for t in g.iter(ns + "text")] for g in tables], root

    (rows,), root = schedule("plan.svg")
    assert rows[3:] == ["P01", "2026-11-20", "First proposal", "P02", "2026-12-07", "Window moved"]
    clouds = [g for g in root.iter(ns + "g") if g.get("class") == "revision-cloud"]
    assert len(clouds) == 1 and clouds[0].get("data-annotation") == "cloud"
    arcs = next(clouds[0].iter(ns + "path")).get("d").count("A")
    assert arcs == 16, arcs  # scalloped: a 30 × 16 mm boundary in 6 mm arcs, 5 + 3 + 5 + 3
    assert any(t.text == "P02" for t in clouds[0].iter(ns + "text"))
    fields = [g for g in root.iter(ns + "g") if g.get("class") == "title-fields"]
    assert len(fields) == 1
    field_texts = [t.text or "" for t in fields[0].iter(ns + "text")]
    assert "Rev." in field_texts and "P02" in field_texts, field_texts
    assert schedule("aa.svg")[0] == []
    (rows,), root = schedule("sheet-s1.svg")
    assert [r for r in rows[3:] if r.startswith("P")] == ["P02"]  # clouded on its plan only
    assert len([g for g in root.iter(ns + "g") if g.get("class") == "revision-schedule"]) == 1
    assert (directory / "sheet-s1.pdf").read_bytes()[:4] == b"%PDF"


def test_angular_dimensions_print_on_plans_and_sections(settings, project_data):
    """Revit's Angular Dimension on sheets: a plan's right angle between two lines reads 90°,
    and a section's angle is measured in the section's plane (y and z for one along x)."""
    plan_angle = {"id": "corner", "kind": "angular_dimension",
                  "points": [[0, 0, 0], [3000, 0, 0], [0, 2000, 0], [700, 700, 0]]}  # fmt: skip
    pitch = {"id": "pitch", "kind": "angular_dimension",
             "points": [[2000, 0, 3000], [2000, 4000, 3000], [2000, 2000, 4000],
                        [2000, 1500, 3300]]}  # fmt: skip
    project_data["drawings"] = [
        {"id": "plan", "title": "Ground plan", "kind": "plan", "axis": "z", "position_mm": 1200,
         "detail": "architectural", "annotations": [plan_angle]},
        {"id": "aa", "title": "A-A", "kind": "section", "axis": "x", "position_mm": 2000,
         "detail": "architectural", "annotations": [pitch]},
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    directory = Path(build(settings, ws, project, ["svg", "pdf"])["directory"])
    ns = "{http://www.w3.org/2000/svg}"
    for name, mark, value in (("plan", "corner", "90°"), ("aa", "pitch", "26.57°")):
        root = ElementTree.parse(directory / f"{name}.svg").getroot()
        drawn = [g for g in root.iter(ns + "g") if g.get("class") == "angular-dimension"]
        assert [g.get("data-annotation") for g in drawn] == [mark], name
        assert [t.text for t in drawn[0].iter(ns + "text")] == [value], name
        assert (directory / f"{name}.pdf").read_bytes()[:4] == b"%PDF"


def test_a_builds_parts_switch_occ_to_one_thread_with_the_same_triangles(settings):
    """A build's parts (its sheets, the room audit) run side by side already, so each meshes
    and fuses on its own thread (serial_parts): FreeCAD's OCC lets it switch, and the meshes
    come out the same. (Its time is measured in docs/quality-and-speed.md: a timing assertion
    here could not tell one thread from many on a loaded machine.)"""
    runtime_check(
        settings,
        r"""
from tetragon.freecad_native import bootstrap,serial_parts
App=bootstrap()
import Part
def shapes():
    out=[]
    for i in range(60):
        wall=Part.makeBox(6000,300,3000,App.Vector(0,i*1000,0))
        holes=[Part.makeBox(900,500,1400,App.Vector(400+1200*k,i*1000-100,800)) for k in range(4)]
        out.append(wall.cut(Part.makeCompound(holes)).fuse(Part.makeCylinder(400,3000,App.Vector(0,i*1000,0))))
    return out
def meshed(items):
    return [([tuple(v) for v in vertices],indices) for vertices,indices in (s.tessellate(5) for s in items)]
before=meshed(shapes())
assert serial_parts()
assert meshed(shapes())==before
""",
    )


@pytest.mark.skipif(os.name == "nt", reason="Windows has no SIGCHLD")
def test_booleans_survive_the_signal_a_child_process_sends_when_it_exits(settings):
    """OCC 7.8's thread pool ends a wait on any wakeup, and on macOS a handled signal is one. In
    FreeCAD's GUI, Qt handles SIGCHLD whenever a child (a build, a live edit) exits, so a parallel
    boolean went on while a worker was still running and crashed. serial_booleans() leaves OCC no
    workers to wait for: cuts under a stream of SIGCHLD all finish, with the same volume. Without
    it this crashed in each of three runs on FreeCAD 1.1.4; without the signals it did not."""
    runtime_check(
        settings,
        r"""
import os,signal,subprocess,sys
from tetragon.freecad_native import bootstrap,serial_booleans
App=bootstrap()
import Part
assert serial_booleans() and serial_booleans()  # switched, or not needed (OCC 8 waits in a loop)
signal.signal(signal.SIGCHLD,lambda *a:None)  # as Qt does for its child processes
sender=subprocess.Popen([sys.executable,'-c','''
import os,sys,time
parent,number=int(sys.argv[1]),int(sys.argv[2])
for _ in range(30000):
    try: os.kill(parent,number)
    except ProcessLookupError: break
    time.sleep(0.002)
''',str(os.getpid()),str(int(signal.SIGCHLD))],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
def box(l,w,h,x,y,z): return Part.makeBox(l,w,h,App.Vector(x,y,z))
walls=[box(12000,360,3000,0,0,0),box(360,8000,3000,0,0,0),box(12000,360,3000,0,7640,0),
       box(360,8000,3000,11640,0,0)]
tools=[box(1200,1000,1500,600+1500*i,y,900) for i in range(7) for y in (-300,7340)]
tools+=[box(1000,1200,2100,-300,1000+2000*i,0) for i in range(3)]
volumes={round(Part.makeCompound(walls).cut(Part.makeCompound(tools)).Volume) for _ in range(40)}
sender.kill()
sender.wait()
assert volumes=={31406400000},volumes
""",
    )


def test_a_live_floor_plan_draws_its_stair_with_up_and_the_stair_from_below_with_dn(settings):
    """The workbench's working plan of a level draws over its cut, as Revit does, its own
    stair (UP) and the stair climbing to it from the level below (DN); the ground floor's
    plan has only its stair's UP."""
    from tetragon import placing

    project = {
        "id": "stairs",
        "name": "Stairs",
        "storeys": [
            {"id": "ground", "name": "Ground", "elevation_mm": 0, "height_mm": 3000},
            {"id": "loft", "name": "Loft", "elevation_mm": 3000, "height_mm": 3000},
        ],
        "elements": [],
    }
    for storey in ("ground", "loft"):
        layout = placing.stair_layout(project, storey, (1000, 500),
                                      [(1000, 2740), (1770, 3230), (2540, 780)])  # fmt: skip
        project["elements"].append(placing.stair_record(layout))
    assert [e["storey"] for e in project["elements"]] == ["ground", "loft"]
    runtime_check(
        settings,
        r"""
import json,sys
from tetragon.freecad_native import bootstrap
App=bootstrap()
from PySide import QtGui
app=QtGui.QApplication.instance() or QtGui.QApplication([])
sys.path.insert(0,sys.argv[1])
import tetragon_views
from pivy import coin
project=json.loads(sys.argv[2])
tetragon_views.project_of=lambda record: project
def labels(level,position):
    node=tetragon_views.symbols_node({"spec":{"level":level,"cut":((0,0,-1),-position)}})
    search=coin.SoSearchAction()
    search.setType(coin.SoText2.getClassTypeId())
    search.setInterest(coin.SoSearchAction.ALL)
    search.apply(node)
    paths=search.getPaths()
    return sorted(paths[i].getTail().string.getValues()[0] for i in range(paths.getLength()))
assert labels("ground",1200)==["UP"],labels("ground",1200)
assert labels("loft",4200)==["DN","UP"],labels("loft",4200)
""",
        Path(__file__).resolve().parents[1] / "freecad" / "Tetragon",
        json.dumps(project),
    )


def test_copy_to_clipboard_and_paste_aligned_to_selected_levels_in_a_live_model(settings):
    """In a live model Ctrl+C copies the selected elements to Tetragon's clipboard, and Paste >
    Aligned to Selected Levels offers the other levels and saves the copies there as one edit;
    outside a live model Ctrl+C is FreeCAD's Copy."""
    project = Project.model_validate(live_project()).model_dump(mode="json")
    runtime_check(
        settings,
        r"""
import json,sys
from tetragon.freecad_native import bootstrap
App=bootstrap()
from PySide import QtGui
app=QtGui.QApplication.instance() or QtGui.QApplication([])
sys.path.insert(0,sys.argv[1])
import tetragon_live,tetragon_view
project=json.loads(sys.argv[2])
class Doc: Name='Live'
class Session:
    def __init__(self): self.project=project; self.edits=[]
    def edit(self,elements,remove,label,done):
        self.edits.append((elements,remove,label)); done(True,'Saved revision 2.')
class View:
    def __init__(self): self.messages=[]; self.ran=[]
    def active_document(self): return Doc
    def selected_ids(self,name): return ['s','ws1','ws2']
    def message(self,text): self.messages.append(text)
    def run(self,command): self.ran.append(command)
session=Session()
tetragon_live._state['sessions']['Live']=session
view=View()
tetragon_view.edit('Tetragon_CopyToClipboard',view)
assert tetragon_view._clipboard=={'doc':'Live','ids':['s','ws1','ws2']},tetragon_view._clipboard
assert view.messages[-1].startswith('Copied 3 elements to the clipboard'),view.messages
offered=[]
tetragon_view.paste_aligned_to_levels(view,lambda v,levels:offered.append([l['name'] for l in levels]) or ['loft'])
assert offered==[['Loft']],offered
((elements,remove,label),)=session.edits
assert label=='Paste Aligned to Selected Levels' and remove==()
assert sorted(e['kind'] for e in elements)==['wall','window','window']
assert {e['storey'] for e in elements}=={'loft'},elements
wall=next(e for e in elements if e['kind']=='wall')
assert {e['host'] for e in elements if e['kind']=='window'}=={wall['id']}
assert view.messages[-1]=='Saved revision 2.',view.messages
del tetragon_live._state['sessions']['Live']
tetragon_view.edit('Tetragon_CopyToClipboard',view)
assert view.ran==['Std_Copy'],view.ran
""",
        Path(__file__).resolve().parents[1] / "freecad" / "Tetragon",
        json.dumps(project),
    )


def test_edits_queued_behind_one_that_fails_are_told_they_were_not_saved(settings):
    """An edit made while another is saving waits in the queue; if the one saving fails, each
    one waiting is told it was not saved (they were made on what failed)."""
    runtime_check(
        settings,
        r"""
import sys
from pathlib import Path
from tetragon.freecad_native import bootstrap
App=bootstrap()
from PySide import QtGui
app=QtGui.QApplication.instance() or QtGui.QApplication([])
sys.path.insert(0,sys.argv[1])
import tetragon_live
class View(tetragon_live.FreeCADView):
    def __init__(self): pass
    def message(self,text): pass
    def busy(self,on): pass
class Runner:
    def start(self,*a,**k): pass
session=tetragon_live.LiveSession(View(),Path(sys.argv[2]),'live',Runner())
session.project={'id':'live','revision':3,'elements':[]}
session.state='live'
session.document=lambda: object()
runs=[]
session.cli=lambda args,finished,key=None: runs.append(finished)
told=[]
wall={'kind':'wall','id':'w','storey':'ground','start':[0,0],'end':[1000,0]}
session.edit([wall],(),'first',lambda ok,text: told.append(('first',ok)))
session.edit([dict(wall,id='v')],(),'second',lambda ok,text: told.append(('second',ok,text)))
assert len(runs)==1 and len(session.queue)==1,(runs,session.queue)
runs[0](1,'','{"error": "an invalid wall"}')
assert told==[('first',False),('second',False,'Not saved: an earlier edit failed.')],told
assert session.queue==[] and not session.editing
""",
        Path(__file__).resolve().parents[1] / "freecad" / "Tetragon",
        settings.workspace,
    )


def test_grids_draw_in_plans_sections_and_elevations_as_revit_draws_them(settings, project_data):
    """Grid lines: a plan draws each from its start to its end with its bubble and name; a
    section draws the grids square to it where it cuts them, an elevation likewise; a
    presentation plan draws none; the sheets still compose; and a live view marks them the
    same way."""
    from tetragon.sheet_composition import content

    project_data["grids"] = [
        {"id": "grid_1", "name": "1", "start": [0, -2000], "end": [0, 3000]},
        {"id": "grid_2", "name": "2", "start": [6000, -2000], "end": [6000, 3000]},
        {"id": "grid_3", "name": "A", "start": [-2000, 0], "end": [8000, 0]},
    ]
    project_data["drawings"] = [
        {"id": "plan", "title": "Ground plan", "kind": "plan", "axis": "z",
         "position_mm": 1200, "detail": "architectural"},
        {"id": "cut", "title": "Section", "kind": "section", "axis": "y",
         "position_mm": 0, "detail": "architectural"},
        {"id": "east", "title": "East", "kind": "elevation", "axis": "x", "direction": -1,
         "detail": "architectural"},
        {"id": "sales", "title": "Sales plan", "kind": "plan", "axis": "z",
         "position_mm": 1200, "detail": "architectural", "presentation": {}},
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["svg"])
    assert result["valid"], result
    directory = Path(result["directory"])
    shown = {}
    for drawing in project.model_dump(mode="json")["drawings"]:
        svg = (directory / f"{drawing['id']}.svg").read_text()
        root = ElementTree.fromstring(svg)
        lines = {n.get("data-grid") for n in root.iter() if n.get("class") == "grid"}
        names = {"".join(n.itertext()) for n in root.iter() if n.get("class") == "grid-name"}
        heads = [n for n in root.iter() if n.get("class") == "grid-head"]
        assert names == lines and len(heads) == len(lines), (drawing["id"], lines, names)
        shown[drawing["id"]] = lines
        if drawing.get("presentation") is None:
            content(svg, drawing)  # its frame and title block where a sheet finds them
    assert shown == {"plan": {"1", "2", "A"}, "cut": {"1", "2"}, "east": {"A"}, "sales": set()}
    runtime_check(
        settings,
        r"""
import json,sys
from types import SimpleNamespace
from tetragon.freecad_native import bootstrap
App=bootstrap()
from PySide import QtGui
app=QtGui.QApplication.instance() or QtGui.QApplication([])
sys.path.insert(0,sys.argv[1])
import tetragon_views
project=json.loads(sys.argv[2])
plan=tetragon_views.grid_marks(project,{"level":"ground","cut":((0,0,-1),-1200)})
assert [(m[3],m[0][:2],m[1][:2],m[2]) for m in plan][0]==("1",(0,-2000),(0,3000),(0,3400,1199.5)),plan
box=SimpleNamespace(XMin=-150,XMax=6000,YMin=-150,YMax=150,ZMin=0,ZMax=3000)
cut=tetragon_views.grid_marks(project,{"direction":(0,1,0),"cut":((0,1,0),0)},box,-350)
assert [(m[3],m[0],m[1]) for m in cut]==[("1",(0,-350,-1000),(0,-350,4000)),("2",(6000,-350,-1000),(6000,-350,4000))],cut
east=tetragon_views.grid_marks(project,{"direction":(-1,0,0),"cut":None},box,6200)
assert [(m[3],m[0][:2]) for m in east]==[("A",(6200,0))],east
""",
        Path(__file__).resolve().parents[1] / "freecad" / "Tetragon",
        json.dumps(project.model_dump(mode="json")),
    )


def test_working_plans_mark_sections_and_elevations_as_revit_does(settings, project_data):
    """A working plan draws each section's line with its two heads and each elevation's marker,
    named by its view, in the margin round the plan; a sales plan draws none unless its style
    opts in; a detail of chosen elements has none; the sheets still compose."""
    from tetragon.sheet_composition import content

    project_data["drawings"] = [
        {"id": "plan", "title": "Ground plan", "kind": "plan", "axis": "z",
         "position_mm": 1200, "detail": "architectural"},
        {"id": "cut", "title": "A-A", "kind": "section", "axis": "x",
         "position_mm": 3000, "detail": "architectural"},
        {"id": "east", "title": "East", "kind": "elevation", "axis": "x", "direction": -1,
         "detail": "architectural"},
        {"id": "detail", "title": "Window detail", "kind": "elevation", "axis": "y",
         "direction": -1, "detail": "architectural", "element_ids": ["window"]},
        {"id": "sales", "title": "Sales plan", "kind": "plan", "axis": "z",
         "position_mm": 1200, "detail": "architectural", "presentation": {}},
        {"id": "marked", "title": "Marked sales plan", "kind": "plan", "axis": "z",
         "position_mm": 1200, "detail": "architectural",
         "presentation": {"show_view_markers": True}},
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    assert "show_view_markers" not in project.model_dump(mode="json")["drawings"][4]["presentation"]
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["svg"])
    assert result["valid"], result
    directory = Path(result["directory"])
    marked = {}
    for drawing in ("plan", "sales", "marked"):
        svg = (directory / f"{drawing}.svg").read_text()
        root = ElementTree.fromstring(svg)
        groups = [n for n in root.iter() if n.get("class") == "view-marker"]
        marked[drawing] = sorted((g.get("data-kind"), g.get("data-views"),
                                  "".join(next(t for t in g.iter() if t.tag.endswith("text"))
                                          .itertext())) for g in groups)  # fmt: skip
        numbers = [float(v) for g in groups for n in g.iter() for v in
                   re.findall(r"-?\d+\.?\d*", n.get("d") or "")]  # fmt: skip
        assert all(10 < v < 410 for v in numbers), (drawing, min(numbers), max(numbers))
        if drawing == "plan":
            content(svg, project.drawings[0].model_dump(mode="json"))
            heads = [n for g in groups if g.get("data-kind") == "section" for n in g.iter()
                     if n.get("class") == "marker-head"]  # fmt: skip
            assert len(heads) == 1 and heads[0].get("d").count("Z") == 2  # two circles
            # Audit T5: section identifier printed beside both section heads; elevation once.
            section_labels = [
                "".join(t.itertext())
                for g in groups if g.get("data-kind") == "section"
                for t in g.iter() if t.get("class") == "marker-name"
            ]  # fmt: skip
            elev_labels = [
                "".join(t.itertext())
                for g in groups if g.get("data-kind") == "elevation"
                for t in g.iter() if t.get("class") == "marker-name"
            ]  # fmt: skip
            assert section_labels == ["A-A", "A-A"] and elev_labels == ["East"]
            # Outside the dimension strings, as Revit's drawings set them: no head's circle
            # (4 mm) on a string's line.
            lines = [
                [float(v) for v in re.findall(r"-?\d+\.?\d*", n.get("d"))]
                for n in root.iter()
                if n.get("class") == "dimension" and "L" in n.get("d")
            ]  # not the ticks
            centres = [(sum(c[0::2]) / (len(c) // 2), sum(c[1::2]) / (len(c) // 2))
                       for g in groups for n in g.iter() if n.get("class") == "marker-head"
                       for c in [[float(v) for v in re.findall(r"-?\d+\.?\d*", circle)]
                                 for circle in n.get("d").split("Z") if circle.strip()]]  # fmt: skip
            assert lines and len(centres) == 3, (lines, centres)

            def apart(point, a, b):
                (px, py), (ax, ay), (bx, by) = point, a, b
                t = ((px - ax) * (bx - ax) + (py - ay) * (by - ay)) / max(
                    (bx - ax) ** 2 + (by - ay) ** 2, 1e-9
                )
                t = min(1, max(0, t))
                return math.dist(point, (ax + t * (bx - ax), ay + t * (by - ay)))

            for line in lines:  # each string's line: its last segment (M aa L bb)
                a, b = tuple(line[-4:-2]), tuple(line[-2:])
                assert all(apart(c, a, b) > 4 for c in centres), (line, centres)
    expected = [("elevation", "east", "East"), ("section", "cut", "A-A")]
    assert marked == {"plan": expected, "sales": [], "marked": expected}, marked


def test_a_phased_model_builds_the_proposal_and_draws_each_phase_as_revit_does(settings):
    """Revit's phasing on a small house: an existing window demolished for a new door in its
    place, an existing partition demolished and a new one put up. The model (FCStd, IFC) is
    the proposal: nothing demolished in it. The proposal plan shows the door and the new
    partition; the plan of the building as it stood (a second build), the window and the old
    partition; the demolition plan (New Construction, Show Previous + Demo) what stays
    halftone and what goes dashed, nothing new; Show All, all three. A south elevation with
    Show All draws the demolished window dashed over the wall."""
    from test_phasing import DEMOLISHED, NEW, house

    data = house(window=DEMOLISHED, partition=DEMOLISHED)
    data["elements"] += [
        {"kind": "door", "id": "door", "storey": "g", "host": "south", "offset_mm": 1000,
         "width_mm": 900, "height_mm": 2100, **NEW},
        {"kind": "wall", "id": "new_partition", "storey": "g", "start": [2000, 150],
         "end": [2000, 3850], "height_mm": 2800, "thickness_mm": 100, "role": "interior",
         **NEW},
    ]  # fmt: skip
    plan = {"kind": "plan", "axis": "z", "position_mm": 1200, "detail": "architectural"}
    data["drawings"] = [
        {"id": "proposal", "title": "Proposal", **plan},
        {"id": "existing", "title": "Existing", **plan, "phase": "existing"},
        {"id": "demolition", "title": "Demolition", **plan,
         "phase_filter": "show_previous_demo"},
        {"id": "all", "title": "All", **plan, "phase_filter": "show_all"},
        {"id": "south", "title": "South", "kind": "elevation", "axis": "y", "direction": -1,
         "detail": "architectural", "phase_filter": "show_all"},
    ]  # fmt: skip
    project = Project.model_validate(data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["svg", "ifc"])
    assert result["valid"], result
    built = {row["id"] for row in result["elements"]}
    assert built == {"south", "east", "north", "west", "roof", "door", "new_partition"}
    assert result["ifc"]["elements"] == 7
    assert result["existing_phase"] == {"elements": 7, "valid": True}
    # The clash audit reads the build: the proposal, without the demolished window.
    from tetragon.service import Tetragon

    audit = Tetragon(settings).audit_build("phased", build_id=result["build_id"])
    assert audit["pairs_checked"] > 0 and audit["build_id"] == result["build_id"]
    # A later build's audit reuses this one's: the earlier build is read as the proposal too.
    again = build(settings, ws, project, ["fcstd"])
    audit = Tetragon(settings).audit_build("phased", build_id=again["build_id"])
    assert audit["pairs_checked"] > 0 and audit["build_id"] == again["build_id"]
    directory = Path(result["directory"])

    def drawn(drawing):
        root = ElementTree.fromstring((directory / f"{drawing}.svg").read_text())
        groups = {}
        for group in root.iter():
            if group.get("class") in ("phase-existing", "phase-demolished"):
                groups[group.get("class")] = {
                    n.get("data-element") for n in group.iter() if n.get("data-element")
                }
        ids = {n.get("data-element") for n in root.iter() if n.get("data-element")}
        return ids, groups

    ids, groups = drawn("proposal")
    assert {"door"} <= ids and "window" not in ids and not groups
    ids, groups = drawn("existing")
    assert "window" in ids and "door" not in ids and not groups
    ids, groups = drawn("demolition")
    assert "door" not in ids
    assert "window" in groups["phase-demolished"]
    assert "joined-walls" in groups["phase-existing"]  # the walls that stay, halftone
    assert "interior-walls" in groups["phase-demolished"]  # the old partition, dashed
    ids, groups = drawn("all")
    assert "door" in ids and "door" not in groups["phase-existing"] | groups["phase-demolished"]
    assert "window" in groups["phase-demolished"]
    svg = (directory / "south.svg").read_text()
    assert 'class="phase-demolished"' in svg and 'class="phase-existing"' in svg
    assert re.search(r'<g class="phase-demolished"><g class="projection" stroke-dasharray', svg)
    # The IFC carries IFC4's renovation status, as Revit and ArchiCAD exchange it, and stays
    # valid.
    out = runtime_check(
        settings,
        r"""
import json, sys
from tetragon.freecad_native import bootstrap
bootstrap()
import ifcopenshell, ifcopenshell.util.element, ifcopenshell.validate
f = ifcopenshell.open(sys.argv[1])
log = ifcopenshell.validate.json_logger()
ifcopenshell.validate.validate(f, log)
statuses = {}
for product in f.by_type("IfcProduct"):
    psets = ifcopenshell.util.element.get_psets(product)
    if "Tetragon_Evidence" in psets:
        statuses[psets["Tetragon_Evidence"]["ElementId"]] = sorted(
            v["Status"] for k, v in psets.items() if k.endswith("Common") and "Status" in v
        )
print(json.dumps({"log": [str(s) for s in log.statements], "statuses": statuses}))
""",
        directory / "building.ifc",
    )
    found = json.loads(out.strip().splitlines()[-1])
    assert not found["log"], found["log"]
    assert found["statuses"] == {
        **{id: ["EXISTING"] for id in ("south", "east", "north", "west", "roof")},
        "door": ["NEW"], "new_partition": ["NEW"],
    }  # fmt: skip


def test_crop_view_clips_a_drawing_to_its_crop_region(settings, project_data):
    """Revit's Crop View on a build's drawings: a plan cropped across the wall draws the wall
    to the region's edge, without the window left outside it, its tag or overall dimensions;
    an elevation cropped to half the wall's height draws half of it; a presentation plan
    cropped through the window keeps the window's frame and glass apart. Drawings without
    a crop region take their elements as they are."""
    window = project_data["elements"][1]
    project_data["elements"] += [dict(window, id="w2", offset_mm=3000, width_mm=800),
                                 dict(window, id="w3", offset_mm=4500, width_mm=800)]  # fmt: skip
    project_data["drawings"] = [
        {"id": "plan", "title": "Plan", "kind": "plan", "axis": "z", "position_mm": 1200,
         "detail": "architectural"},
        {"id": "cropped", "title": "Cropped plan", "kind": "plan", "axis": "z",
         "position_mm": 1200, "detail": "architectural", "crop_view": True,
         "crop_region_mm": [2500, -1000, 7000, 1000]},
        {"id": "low", "title": "Low elevation", "kind": "elevation", "axis": "y",
         "direction": -1, "detail": "architectural", "crop_view": True,
         "crop_region_mm": [-1000, -500, 7000, 1500]},
        {"id": "sales", "title": "Cropped sales plan", "kind": "plan", "axis": "z",
         "position_mm": 1200, "detail": "architectural", "presentation": {},
         "crop_view": True, "crop_region_mm": [1500, -1000, 7000, 1000]},
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["svg"])
    assert result["valid"], result
    directory = Path(result["directory"])
    svgs = {d.id: (directory / f"{d.id}.svg").read_text() for d in project.drawings}
    assert "overall" in svgs["plan"] and ">W01<" in svgs["plan"]
    assert "overall" not in svgs["cropped"] and ">W01<" not in svgs["cropped"]
    assert ">W02<" in svgs["cropped"] and ">W03<" in svgs["cropped"]  # tagged where they show
    roles = {n.get("data-role") for n in ElementTree.fromstring(svgs["sales"]).iter()}
    assert {"window-frame", "window-glass"} <= roles, roles
    runtime_check(
        settings,
        r"""
import json,sys
from types import SimpleNamespace
from tetragon.freecad_native import bootstrap
App=bootstrap()
import Part
from tetragon.drawings import cropped, solid_parts
project=json.loads(sys.argv[1])
drawings={d['id']:d for d in project['drawings']}
wall=Part.makeBox(6000,300,3000,App.Vector(0,-150,0))
window=Part.makeCompound([Part.makeBox(1200,60,1500,App.Vector(1000,-30,900)),
                          Part.makeBox(1100,10,1400,App.Vector(1050,-5,950))])
objects={'wall':SimpleNamespace(Shape=wall),'window':SimpleNamespace(Shape=window)}
same,partial=cropped(objects,drawings['plan'])
assert same is objects and not partial
plan,partial=cropped(objects,drawings['cropped'])
assert partial and set(plan)=={'wall'},plan
box=plan['wall'].Shape.BoundBox
assert (round(box.XMin),round(box.XMax),round(box.YMin))==(2500,6000,-150),box
low,_=cropped(objects,drawings['low'])
assert round(low['wall'].Shape.BoundBox.ZMax)==1500 and set(low)=={'wall','window'}
parts,count=solid_parts(cropped(objects,drawings['sales'])[0]['window'])
assert count==2 and [i for i,_ in parts]==[0,1],parts
assert round(parts[0][1].BoundBox.XMin)==1500
try:
 cropped(objects,dict(drawings['cropped'],crop_region_mm=[9000,0,9500,500]))
 raise AssertionError('an empty crop region drew')
except ValueError as exc:
 assert 'holds none' in str(exc)
""",
        json.dumps(project.model_dump(mode="json")),
    )


def test_the_room_tool_finds_the_space_around_a_click_as_the_room_audit_finds_it(settings):
    """Revit's Room (RM): a click inside walls gives the space's outline at their faces; a
    room placed from it passes the room audit. In a wall, outside the walls, in a space the
    walls leave open or around a wall standing free, there is no room to place."""
    runtime_check(
        settings,
        r"""
from tetragon.room_audit import RoomRegions, audit_rooms
def wall(id,a,b,t=200):
 return dict(id=id,kind='wall',storey='f',start=a,end=b,thickness_mm=t,height_mm=3000,base_mm=0,layers=[],role='exterior')
box=[wall('s',(0,0),(6000,0)),wall('e',(6000,0),(6000,4000)),wall('n',(6000,4000),(0,4000)),
     wall('w',(0,4000),(0,0)),wall('i',(3000,0),(3000,4000),100)]
p=dict(storeys=[dict(id='f',elevation_mm=0),dict(id='g',elevation_mm=3000)],elements=box,rooms=[])
def refused(regions,point):
 try: regions.at(point)
 except ValueError as exc: return str(exc)
 raise AssertionError(f'a room at {point}')
regions=RoomRegions(p,'f')
left,right=regions.at((1500,2000)),regions.at((4500,1000))
assert sorted(map(tuple,left))==[(100,100),(100,3900),(2950,100),(2950,3900)],left
assert sorted(map(tuple,right))==[(3050,100),(3050,3900),(5900,100),(5900,3900)],right
assert 'in a wall' in refused(regions,(3000,2000))
assert 'inside the walls' in refused(regions,(7000,2000))
p['rooms']=[dict(id='r1',storey='f',outline=left),dict(id='r2',storey='f',outline=right)]
audit=audit_rooms(p)
assert audit['passed'],audit['rooms']
p['rooms']=[]
assert "don't close" in refused(RoomRegions(dict(p,elements=box[:2]+box[3:]),'f'),(1500,2000))
island=dict(p,elements=box+[wall('x',(4000,2000),(5000,2000),100)])
assert 'hole' in refused(RoomRegions(island,'f'),(4500,1000))
assert 'No walls' in refused(RoomRegions(p,'g'),(1500,2000))
""",
    )


def test_room_separators_bound_rooms_where_no_wall_does(settings, project_data):
    """Revit's Room Separator: an open box split by a separator gives two rooms meeting on its
    line, at the walls' faces, and both pass the room audit, which without the line finds them
    sharing one space. Drawn to a wall's face it closes too; one ending free or standing free
    inside the box leaves it one room; one on another level changes nothing. A working plan
    draws the line, a sales plan doesn't."""
    runtime_check(
        settings,
        r"""
from tetragon.room_audit import RoomRegions, audit_rooms
def wall(id,a,b,t=200):
 return dict(id=id,kind='wall',storey='f',start=a,end=b,thickness_mm=t,height_mm=3000,base_mm=0,layers=[],role='exterior')
box=[wall('s',(0,0),(8000,0)),wall('e',(8000,0),(8000,5000)),wall('n',(8000,5000),(0,5000)),
     wall('w',(0,5000),(0,0))]
def line(a,b,storey='f'): return dict(id='separator_1',storey=storey,start=a,end=b)
p=dict(storeys=[dict(id='f',elevation_mm=0),dict(id='g',elevation_mm=3000)],elements=box,rooms=[],
       room_separators=[line((4000,0),(4000,5000))])
def outline(lines,point): return RoomRegions(dict(p,room_separators=lines),'f').at(point)
def room(lines,point): return sorted(map(tuple,outline(lines,point)))
left,right=outline(p['room_separators'],(2000,2500)),outline(p['room_separators'],(6000,2500))
assert sorted(map(tuple,left))==[(100,100),(100,4900),(4000,100),(4000,4900)],left
assert sorted(map(tuple,right))==[(4000,100),(4000,4900),(7900,100),(7900,4900)],right
p['rooms']=[dict(id='r1',storey='f',outline=left),dict(id='r2',storey='f',outline=right)]
audit=audit_rooms(p)
assert audit['passed'],audit['rooms']
audit=audit_rooms(dict(p,room_separators=[]))
assert all('shared_enclosure' in r['issues'] for r in audit['rooms']),audit['rooms']
p['rooms']=[]
assert room([line((4000,100),(4000,4900))],(2000,2500))==sorted(map(tuple,left))
whole=[(100,100),(100,4900),(7900,100),(7900,4900)]
assert room([line((4000,0),(4000,3000))],(2000,2500))==whole
assert room([line((3000,2000),(5000,2000))],(2000,2500))==whole
assert room([line((4000,0),(4000,5000),'g')],(2000,2500))==whole
""",
    )
    project_data["room_separators"] = [
        {"id": "separator_1", "storey": "ground", "start": [2000, -1000], "end": [2000, 1000]}
    ]
    project_data["drawings"] = [
        {"id": "plan", "title": "Ground plan", "kind": "plan", "axis": "z",
         "position_mm": 1200, "detail": "architectural"},
        {"id": "sales", "title": "Sales plan", "kind": "plan", "axis": "z",
         "position_mm": 1200, "detail": "architectural", "presentation": {}},
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["svg"])
    assert result["valid"], result
    directory = Path(result["directory"])
    drawn = {}
    for drawing in ("plan", "sales"):
        root = ElementTree.fromstring((directory / f"{drawing}.svg").read_text())
        drawn[drawing] = [n.get("d") for n in root.iter() if n.get("class") == "room-separator"]
    assert len(drawn["plan"]) == 1 and drawn["sales"] == [], drawn


# ---------------------------------------------------------------- dormers


def dormer_house(roof, *dormers, walls=()):
    """A synthetic loft under one roof, its dormers on it: storey-relative, millimetres."""
    roof = {
        "kind": "roof",
        "id": "r",
        "storey": "loft",
        "length_mm": 12000,
        "width_mm": 8000,
        "eaves_mm": 0,
        "pitch_deg": 40,
        "overhang_mm": 400,
        **roof,
    }
    dormers = [
        {"kind": "dormer", "storey": "loft", "host": "r", "window": {}, **d} for d in dormers
    ]
    return Project.model_validate(
        {
            "id": "dormers",
            "name": "Dormers",
            "storeys": [{"id": "loft", "name": "Loft", "elevation_mm": 6000, "height_mm": 3000}],
            "elements": [roof, *dormers, *walls],
        }
    ).model_dump(mode="json")


SMALL = {"width_mm": 1200, "front_height_mm": 1000, "setback_mm": 400,
         "window": {"width_mm": 800, "height_mm": 600}}  # fmt: skip
DORMER_HOSTS = {
    "gable": dormer_house(
        {},
        {"id": "dg", "offset_mm": 2500, "roof_type": "gable"},
        {"id": "dh", "offset_mm": 6000, "roof_type": "hip"},
        {"id": "ds", "offset_mm": 9500, "roof_type": "shed"},
        {"id": "df", "edge": 2, "offset_mm": 6000, "roof_type": "flat"},
        # A loft partition under the gable dormer, capped by the roof and by the dormer.
        walls=[
            {
                "kind": "wall",
                "id": "partition",
                "storey": "loft",
                "start": [2500, 100],
                "end": [2500, 7900],
                "height_mm": 6000,
                "thickness_mm": 100,
                "role": "interior",
                "cap_by": ["r", "dg"],
            }
        ],  # fmt: skip
    ),
    # Two Cut - Plumb eaves (a fascia and a level seat): the slope above them is the same.
    "two_cut": dormer_house(
        {"rafter_cut": "two_cut_plumb"},
        {"id": "dg", "offset_mm": 3000, "roof_type": "gable", "setback_mm": 0},
        {"id": "dh", "offset_mm": 6000, "roof_type": "hip", "setback_mm": -200},
        {"id": "ds", "offset_mm": 9000, "roof_type": "shed"},
        {"id": "df", "edge": 2, "offset_mm": 6000, "roof_type": "flat"},
    ),
    "hip": dormer_house(
        {"roof_type": "hip"},
        {"id": "dg", "offset_mm": 6000, "roof_type": "gable"},
        {"id": "dh", "edge": 2, "offset_mm": 6000, "roof_type": "hip", "setback_mm": 800},
        {"id": "ds", "edge": 1, "offset_mm": 4000, "roof_type": "shed", **SMALL},
        {"id": "df", "edge": 3, "offset_mm": 4000, "roof_type": "flat", **SMALL},
    ),
    "outline": dormer_house(
        {
            "roof_type": "outline",
            "length_mm": 1,
            "width_mm": 1,
            "overhang_mm": 0,
            "outline": [[0, 0], [14000, 0], [14000, 18000], [6000, 18000], [6000, 8000], [0, 8000]],
        },  # fmt: skip
        {"id": "dg", "offset_mm": 6000, "roof_type": "gable"},
        {
            "id": "dh",
            "edge": 1,
            "offset_mm": 7000,
            "roof_type": "hip",
            "width_mm": 1600,
            "front_height_mm": 1200,
            "window": {"width_mm": 900, "height_mm": 800},
        },
        {
            "id": "ds",
            "edge": 5,
            "offset_mm": 4000,
            "roof_type": "shed",
            "width_mm": 1200,
            "front_height_mm": 900,
            "window": {"width_mm": 800, "height_mm": 500},
        },
        {
            "id": "df",
            "edge": 3,
            "offset_mm": 5000,
            "roof_type": "flat",
            "width_mm": 1400,
            "window": {"width_mm": 900},
        },
    ),
}
# An outline roof that overhangs its outline: the same roof, run 400 out past it.
DORMER_HOSTS["outline_overhang"] = {
    **DORMER_HOSTS["outline"],
    "elements": [
        {**DORMER_HOSTS["outline"]["elements"][0], "overhang_mm": 400},
        *DORMER_HOSTS["outline"]["elements"][1:],
    ],
}


def test_dormers_of_every_roof_type_stand_on_gable_hip_and_outline_roofs(settings):
    """Each dormer builds as sound solids (front, cheeks, roof, window) standing on its
    slope, the host loses exactly the slab inside it, and nothing overlaps: not the parts of a
    dormer, nor a dormer and its roof, nor a wall capped by both."""
    (settings.workspace / "hosts.json").write_text(json.dumps(DORMER_HOSTS))
    output = runtime_check(
        settings,
        r"""
import json,sys,math
from tetragon.freecad_native import bootstrap,build_document,roof_shape,dormer_geometry
App=bootstrap()
import Part
hosts=json.loads(open(sys.argv[1]).read())
out={}
for name,project in hosts.items():
    doc,objects,report=build_document(project)
    assert report['valid'],(name,report['invalid_elements'])
    specs={e['id']:e for e in project['elements']}
    roof=objects['r'].Shape
    raw=roof_shape(specs['r'],6000)
    lost,expected=raw.Volume-roof.Volume,0.0
    row={}
    for id,spec in specs.items():
        if spec['kind']!='dormer':
            continue
        shape=objects[id].Shape
        solids=shape.Solids
        assert len(solids)>=5 and all(s.isValid() and s.Volume>1 for s in solids),(name,id)
        for i,a in enumerate(solids):
            for b in solids[i+1:]:
                assert a.common(b).Volume<1,(name,id,'parts overlap')
        assert shape.common(roof).Volume<1,(name,id,'dormer and roof overlap')
        geometry=dormer_geometry(spec,specs['r'],6000)
        foot=geometry['foot']
        area=abs(sum(a[0]*b[1]-b[0]*a[1] for a,b in zip(foot,foot[1:]+foot[:1])))/2
        drop=specs['r']['thickness_mm']*math.hypot(1,geometry['slope'])
        expected+=area*drop
        # The front, cheeks and roof stand on the slope: they touch the roof, none dips into it.
        for index in range(4):
            assert solids[index].distToShape(roof)[0]<1e-3,(name,id,index,'off the slope')
        row[id]=dict(solids=len(solids),volume=shape.Volume/1e9)
        for other in objects:
            if other in (id,'r'):
                continue
            assert shape.common(objects[other].Shape).Volume<1,(name,id,other)
    assert abs(lost-expected)<1e-6*raw.Volume,(name,lost,expected)
    row['lost_m3']=lost/1e9
    out[name]=row
    App.closeDocument(doc.Name)
print(json.dumps(out))
""",
        settings.workspace / "hosts.json",
    )
    built = json.loads(output.strip().splitlines()[-1])
    assert set(built) == {"gable", "two_cut", "hip", "outline", "outline_overhang"}
    for name, row in built.items():
        assert {"dg", "dh", "ds", "df"} <= set(row), name
        assert row["lost_m3"] > 0.5, (name, row)
    # A window of two panes: its frame and two glass panes after the front, cheeks and roof.
    assert built["gable"]["dg"]["solids"] == 7


@pytest.mark.parametrize(
    "roof,dormer,message",
    [
        ({}, {"offset_mm": 6000, "front_height_mm": 3500}, "crosses a ridge or slope break"),
        ({"roof_type": "hip"}, {"offset_mm": 2600}, "crosses a hip, valley or verge"),
        ({}, {"offset_mm": 300}, "crosses a hip, valley or verge"),
        ({}, {"offset_mm": 6000, "setback_mm": -300}, "crosses the eave"),
        ({"roof_type": "hip"}, {"offset_mm": 600, "setback_mm": 1000}, "does not rise from edge 0"),
        (
            {"roof_type": "outline", "length_mm": 1, "width_mm": 1, "overhang_mm": 0,
             "outline": [[0, 0], [12000, 0], [12000, 8000], [0, 8000]],
             "profile": [[1500, 2500]], "pitch_deg": 20},
            {"offset_mm": 6000, "setback_mm": 600},
            "crosses a ridge or slope break",
        ),
    ],
)  # fmt: skip
def test_a_dormer_off_its_slope_fails_the_build_naming_it_and_its_roof(
    settings, roof, dormer, message
):
    project = Project.model_validate(dormer_house(roof, {"id": "k1", **dormer}))
    ws = Workspace(settings.workspace)
    ws.save(project)
    from tetragon.engine import FreeCADError

    with pytest.raises(FreeCADError, match=f"Dormer k1 on roof r.*{message}"):
        build(settings, ws, project, ["fcstd"])


def test_a_dormer_is_an_ifc_assembly_of_walls_a_roof_and_a_window_filling_its_roof(settings):
    project = Project.model_validate(DORMER_HOSTS["gable"])
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["ifc"])
    volumes = {e["id"]: e["volume_m3"] for e in result["elements"]}
    (settings.workspace / "volumes.json").write_text(json.dumps(volumes))
    runtime_check(
        settings,
        r"""
import json,sys
from tetragon.freecad_native import bootstrap
bootstrap()
import ifcopenshell,ifcopenshell.geom,ifcopenshell.validate,ifcopenshell.util.shape
model=ifcopenshell.open(sys.argv[1]);volumes=json.loads(open(sys.argv[2]).read())
logger=ifcopenshell.validate.json_logger();ifcopenshell.validate.validate(model,logger)
assert not logger.statements,logger.statements
assert not model.by_type('IfcBuildingElementProxy')
(roof,)=[r for r in model.by_type('IfcRoof') if r.Name=='r']
settings=ifcopenshell.geom.settings()
assemblies={a.Name:a for a in model.by_type('IfcElementAssembly')}
assert sorted(assemblies)==['df','dg','dh','ds'],sorted(assemblies)
for id,a in assemblies.items():
    assert a.ObjectType=='Dormer' and a.PredefinedType=='USERDEFINED'
    assert [r.RelatingStructure.Name for r in a.ContainedInStructure]==['Loft']
    parts=[p for rel in a.IsDecomposedBy for p in rel.RelatedObjects]
    assert [p.is_a() for p in parts]==['IfcWall','IfcWall','IfcWall','IfcRoof','IfcWindow'],(id,parts)
    assert not any(p.ContainedInStructure for p in parts)
    (fill,)=a.FillsVoids
    assert fill.RelatingOpeningElement.VoidsElements[0].RelatingBuildingElement==roof
    window=parts[-1]
    assert window.FillsVoids[0].RelatingOpeningElement.VoidsElements[0].RelatingBuildingElement==parts[0]
    assert window.OverallWidth==1.0 and window.OverallHeight==1.1
    total=sum(ifcopenshell.util.shape.get_volume(ifcopenshell.geom.create_shape(settings,p).geometry) for p in parts)
    assert abs(total-volumes[id])<1e-6,(id,total,volumes[id])
    materials={p.Name:[r.RelatingMaterial.Name for r in p.HasAssociations] for p in parts}
    assert materials[id+' roof']==['Zinc roofing'] and materials[id+' front']==['Zinc cladding']
""",
        Path(result["directory"]) / "building.ifc",
        settings.workspace / "volumes.json",
    )


def test_the_roof_follows_its_dormers_live_and_a_section_cuts_them(settings):
    """Changing the roof moves its dormers with it; moving or deleting a dormer opens or
    closes the roof, each as a fresh build of that revision. Sections cut a dormer as they cut
    a roof."""
    import copy

    first = DORMER_HOSTS["hip"]
    versions = [first]
    for change in (
        lambda d: d["elements"][0].update(pitch_deg=45, eaves_mm=200),
        lambda d: d["elements"][1].update(offset_mm=5000, width_mm=2000),
        lambda d: d["elements"].pop(1),
    ):
        data = copy.deepcopy(versions[-1])
        data["revision"] = len(versions)
        change(data)
        versions.append(Project.model_validate(data).model_dump(mode="json"))
    (settings.workspace / "versions.json").write_text(json.dumps(versions))
    output = runtime_check(
        settings,
        r"""
import json,sys
from tetragon.freecad_native import bootstrap,build_document,sync_document,roof_shape
App=bootstrap()
versions=json.loads(open(sys.argv[1]).read())
def state(doc):
    return {o.TetragonId:(o.Proxy.current_spec(o),o.HostSpecification,
            [x.TetragonId for x in o.Openings],round(o.Shape.Volume,3),len(o.Shape.Solids))
            for o in doc.Objects if hasattr(o,'TetragonId') and hasattr(o,'Specification')}
doc,objects,_=build_document(versions[0])
volumes=[]
for version in versions[1:]:
    report=sync_document(doc,version)
    assert not report['issues'],report
    fresh,_,_=build_document(version)
    live,new=state(doc),state(fresh)
    assert sorted(live)==sorted(new)
    for id in live:
        assert live[id][:3]==new[id][:3],(version['revision'],id)
        assert abs(live[id][3]-new[id][3])<1e-3*max(1,new[id][3]*1e-9),(version['revision'],id)
    App.closeDocument(fresh.Name)
    volumes.append(doc.getObject('Tg_r').Shape.Volume)
    print(json.dumps(report))
roof=versions[-1]['elements'][0]
openings=[d for d in versions[-1]['elements'] if d['kind']=='dormer']
raw=roof_shape(roof,6000).Volume
print(json.dumps(dict(volumes=volumes,raw=raw,left=len(openings))))
""",
        settings.workspace / "versions.json",
    )
    *reports, summary = [json.loads(line) for line in output.strip().splitlines()[-4:]]
    pitch, moved, deleted = reports
    assert pitch["changed"] == ["r"] and {"r", "dg", "dh", "ds", "df"} <= set(pitch["recomputed"])
    assert moved["changed"] == ["dg"] and set(moved["recomputed"]) == {"dg", "r"}
    assert deleted["removed"] == ["dg"] and "r" in deleted["recomputed"]
    assert summary["volumes"][2] > summary["volumes"][1]  # the roof closed where dg stood

    project = Project.model_validate(
        {
            **DORMER_HOSTS["gable"],
            "drawings": [
                {"id": "cut", "title": "Section", "kind": "section", "axis": "x",
                 "position_mm": 6000, "detail": "architectural"},
            ],
        }
    )  # fmt: skip
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["svg"])
    root = ElementTree.fromstring((Path(result["directory"]) / "cut.svg").read_text())
    cuts = [n for n in root.iter() if n.get("class") == "cut" and n.get("data-element") == "dh"]
    # Its front and roof filled as construction, its window as joinery.
    assert {n.get("fill") for n in cuts} == {"#e6e8e8", "white"}, [n.attrib for n in cuts]


def test_filled_and_masking_regions_print_over_the_model_and_under_text(settings, project_data):
    """Revit's Filled Region and Masking Region on a built plan's sheet and in its PDF: the
    region's pattern lines are detailing.pattern's, a masking region is opaque white over the
    cut wall, and the note on it draws after both."""
    from tetragon import detailing

    project_data["drawings"] = [
        {
            "id": "plan", "title": "Plan", "kind": "plan", "axis": "z", "position_mm": 1200,
            "scale": 50, "detail": "architectural",
            "annotations": [
                {"id": "note", "kind": "note", "text": "Brick infill", "points": [[1000, 600, 0]]},
                {"id": "brick", "kind": "filled_region", "fill_pattern": "brick",
                 "points": [[500, 500, 0], [2500, 500, 0], [2500, 1500, 0], [500, 1500, 0]]},
                {"id": "mask", "kind": "masking_region", "line_style": "invisible",
                 "points": [[3500, -400, 0], [5000, -400, 0], [5000, 400, 0], [3500, 400, 0]]},
            ],
        }
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd", "svg", "pdf"])
    directory = Path(result["directory"])
    svg = (directory / "plan.svg").read_text()
    root = ElementTree.fromstring(svg)
    ns = "{http://www.w3.org/2000/svg}"
    order = [
        e.text if e.tag == ns + "text" else e.get("class")
        for e in root.iter()
        if e.get("class") in ("cut", "filled-region", "masking-region")
        or (e.tag == ns + "text" and e.text == "Brick infill")
    ]
    assert order.index("filled-region") > order.index("cut")
    assert (
        order.index("Brick infill") > order.index("masking-region") > order.index("filled-region")
    )
    brick = next(e for e in root.iter() if e.get("data-annotation") == "brick")
    lines = next(e for e in brick if e.get("class") == "fill-pattern").get("d")
    ring = next(e for e in brick if e.get("class") == "region-boundary").get("d")
    corners = [tuple(map(float, p.split(","))) for p in re.findall(r"[-\d.]+,[-\d.]+", ring)]
    expected = detailing.pattern("brick", [(x, -y) for x, y in corners], 1.0, 50)
    assert lines.count("M") == len(expected) > 20
    mask = next(e for e in root.iter() if e.get("data-annotation") == "mask")
    assert [(e.get("fill"), e.get("stroke")) for e in mask] == [("#ffffff", "none")]
    data = (directory / "plan.pdf").read_bytes()
    assert data.startswith(b"%PDF-") and len(data) > 10000


def test_a_live_model_shows_the_design_option_being_edited(settings):
    """Revit's Edit Selected: synced with the pair chosen, the live model built of the primary
    design swaps the wide window for the pair and the partition, element by element, and
    matches a model built of that design; Finish Editing brings the wide window back."""
    from test_design_options import house

    from tetragon import design_options

    data = Project.model_validate(dict(house(), drawings=[])).model_dump(mode="json")
    (settings.workspace / "house.json").write_text(json.dumps(data))
    output = runtime_check(
        settings,
        r"""
import json,sys
from tetragon.design_options import state
from tetragon.freecad_native import bootstrap,build_document,sync_document
App=bootstrap()
house=json.loads(open(sys.argv[1]).read())
ids=lambda doc:sorted(o.TetragonId for o in doc.Objects if hasattr(o,'TetragonId') and hasattr(o,'Specification'))
doc,objects,report=build_document(state(house))
assert report['valid'],report
shown=[ids(doc)]
paired=sync_document(doc,house,{'balconies':'pair'})
shown.append(ids(doc))
fresh,_,_=build_document(state(house,{'balconies':'pair'}))
volumes=lambda d:{o.TetragonId:round(o.Shape.Volume) for o in d.Objects if hasattr(o,'TetragonId') and hasattr(o,'Specification')}
assert volumes(doc)==volumes(fresh),(volumes(doc),volumes(fresh))
back=sync_document(doc,house)
shown.append(ids(doc))
print(json.dumps({'shown':shown,'paired':{k:sorted(paired[k]) for k in ('added','removed')},'back':{k:sorted(back[k]) for k in ('added','removed')}}))
""",
        settings.workspace / "house.json",
    )
    result = json.loads(output.strip().splitlines()[-1])
    walls = ["east", "north", "south", "west"]
    assert result["shown"] == [
        sorted([*walls, "wide"]), sorted([*walls, "left", "partition", "right"]),
        sorted([*walls, "wide"]),
    ]  # fmt: skip
    assert result["paired"] == {"added": ["left", "partition", "right"], "removed": ["wide"]}
    assert result["back"] == {"added": ["wide"], "removed": ["left", "partition", "right"]}
    assert design_options.editing(data, "pair") == {"balconies": "pair"}


def test_a_build_makes_the_main_model_and_each_sets_primary_option(settings):
    """Revit's design options: the house's south wall takes one wide window (primary) or a
    pair with a partition. The build, its IFC and the clash audit are the primary design;
    made primary, the pair is built instead."""
    from test_design_options import house

    from tetragon import design_options
    from tetragon.service import Tetragon

    data = house()
    data["drawings"] = []
    project = Project.model_validate(data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["fcstd", "ifc"])
    assert result["valid"], result
    assert {row["id"] for row in result["elements"]} == {"south", "east", "north", "west", "wide"}
    assert result["ifc"]["elements"] == 5
    audit = Tetragon(settings).audit_build("options", build_id=result["build_id"])
    assert audit["pairs_checked"] > 0 and audit["build_id"] == result["build_id"]
    assert result["design"] == {"balconies": "wide"}
    pair = {"south", "east", "north", "west", "left", "right", "partition"}
    chosen = build(settings, ws, project, ["fcstd"], {"balconies": "pair"})
    assert chosen["valid"] and chosen["design"] == {"balconies": "pair"}, chosen
    assert {row["id"] for row in chosen["elements"]} == pair
    paired = Project.model_validate(design_options.made_primary(data, "pair"))
    result = build(settings, ws, paired, ["fcstd"])
    assert result["valid"], result
    assert {row["id"] for row in result["elements"]} == pair


def bay_with_bent_balcony():
    """A facade with a bay: its 45° side and front, the balcony bent round their corner by
    placing.balcony_on_path, as a Frederiksberg product balcony 1500 deep."""
    from tetragon.families import instantiate
    from tetragon.placing import balcony_on_path

    def wall(id, start, end):
        return dict(kind="wall", id=id, storey="ground", start=start, end=end, height_mm=3000,
                    thickness_mm=300, role="exterior")  # fmt: skip

    walls = [
        wall("main_left", [0, 0], [2000, 0]),
        wall("side", [2000, 0], [2800, -800]),
        wall("front", [2800, -800], [5200, -800]),
        wall("side_right", [5200, -800], [6000, 0]),
        wall("main_right", [6000, 0], [8000, 0]),
    ]
    # The exterior faces, 150 out from the centre lines; their corner, and a point on each.
    c45 = math.cos(math.radians(45))
    corner = (2800 - 150 * math.tan(math.radians(22.5)), -950)
    path = [(corner[0] + 1000, -950), corner, (corner[0] - 900 * c45, corner[1] + 900 * c45)]
    balcony = instantiate(
        "danish-steel-balcony-frederiksberg", id="bent", storey="ground", base_mm=900,
        **balcony_on_path(path, 1500),
    )  # fmt: skip
    return walls, balcony


def test_bent_balcony_boards_meet_on_the_mitre_over_a_frame_member_clear_of_the_walls(settings):
    """One balcony bent round a bay's corner: a UPE ring round the outline with a member under
    the mitre, the boards of each leg along its wall meeting on the mitre, a fitted board along
    both walls, the railing round the free edges and ending 20 mm off the walls, posts square to
    their runs; nothing enters the walls."""
    import json

    from tetragon.models import Balcony

    walls, record = bay_with_bent_balcony()
    spec = Balcony.model_validate(record).model_dump(mode="json")
    runtime_check(
        settings,
        r"""
import json,math,sys
from tetragon.freecad_native import bootstrap,balcony_shape,build_document
from tetragon.render_mesh import material_role,board_zones,deck_boards,railing_segments
App=bootstrap()
import Part
spec,walls=json.loads(sys.argv[1]),json.loads(sys.argv[2])
# In the balcony's own coordinates first: its origin at 0, local x along x, its deck at z 0.
shape=balcony_shape(dict(spec,origin=[0,0],rotation_deg=0,base_mm=0),0); solids=shape.Solids
assert shape.isValid() and all(s.isValid() and s.Volume>0 for s in solids)
roles=[material_role(spec,i,len(solids)) for i in range(len(solids))]
rows=deck_boards(spec); zones,mitres=board_zones(spec)
assert len(zones)==2 and len(mitres)==1
# Deck boards, the fitted board and four handrails take the deck role, nothing else does.
assert roles.count('deck')==len(rows)+1+len(railing_segments(spec))==len(rows)+5
boards=[s for s,r in zip(solids,roles) if r=='deck' and s.BoundBox.ZMax<=1e-6][:len(rows)]
# Each board's long edges run along its zone's wall: along local x or at 45° to it.
for board,(_,u,_,_,_) in zip(boards,rows):
 longest=max(board.Edges,key=lambda e:e.Length)
 d=longest.Vertexes[1].Point-longest.Vertexes[0].Point
 assert abs(d.x*u[1]-d.y*u[0])<1e-6*d.Length,(u,d)
# The boards meet on the mitre: none crosses it.
(cx,cy),(dx,dy)=mitres[0]
for board in boards:
 sides={(v.Point.x-cx)*dy-(v.Point.y-cy)*dx>0 for v in board.Vertexes if abs((v.Point.x-cx)*dy-(v.Point.y-cy)*dx)>1e-6}
 assert len(sides)==1
# The frame carries a member under the mitre: it meets the board ends from below.
frame=solids[0]
assert frame.distToShape(Part.Vertex(App.Vector(cx+dx*700,cy+dy*700,-spec['deck_mm'])))[0]<1e-6
# Placed on its storey, nothing of it enters the walls (built as the project builds them).
doc,objects,_=build_document(json.loads(sys.argv[3]))
for wall in walls:
 v=objects['bent'].Shape.common(objects[wall['id']].Shape).Volume
 assert v<=1,(wall['id'],v)
# Its frame stands on both walls' faces, along the whole of each wall edge.
for wall in ('side','front'):
 assert objects['bent'].Shape.distToShape(objects[wall].Shape)[0]<0.02,wall  # 0.01 mm off
App.closeDocument(doc.Name)
""",
        json.dumps(spec),
        json.dumps(walls),
        json.dumps(
            Project.model_validate(
                {
                    "id": "bay",
                    "name": "Bay",
                    "storeys": [
                        {"id": "ground", "name": "G", "elevation_mm": 0, "height_mm": 3000}
                    ],
                    "elements": walls + [record],
                }
            ).model_dump(mode="json")
        ),
    )


def test_bent_balcony_builds_through_ifc_mesh_and_a_dimensioned_plan(settings):
    import json

    walls, record = bay_with_bent_balcony()
    data = {
        "id": "bay",
        "name": "Bay",
        "storeys": [{"id": "ground", "name": "Ground", "elevation_mm": 0, "height_mm": 3000}],
        "elements": walls + [record],
        "drawings": [
            dict(
                id="plan",
                title="Plan",
                kind="plan",
                axis="z",
                position_mm=1500,
                scale=50,
                paper="A3",
                detail="architectural",
                presentation={},
                show_balcony_dimensions=True,
            ),
        ],  # fmt: skip
    }
    project = Project.model_validate(data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project, ["ifc", "mesh", "svg"])
    directory = Path(result["directory"])
    meshes = json.loads((directory / "render-mesh.json").read_text())
    roles = {m["role"] for m in meshes["meshes"] if m["element_id"] == "bent"}
    assert roles == {"metal", "deck", "soffit"}  # the preset has an iBOND soffit
    (staged,) = [b for b in meshes["balconies"] if b["id"] == "bent"]
    assert staged["width_m"] == staged["projection_m"] == 0  # no furniture on a bent deck
    svg = next(directory.rglob("*plan*.svg")).read_text()
    spec = project.elements[-1]
    labels = re.findall(r"Ca\. ?([\d.]+)", svg)
    assert str(round(spec.width_mm, -2))[:-2] in labels and "1500" in labels, labels
    runtime_check(
        settings,
        """
import sys
from tetragon.freecad_native import bootstrap
bootstrap()
import ifcopenshell, ifcopenshell.validate
model = ifcopenshell.open(sys.argv[1])
logger = ifcopenshell.validate.json_logger()
ifcopenshell.validate.validate(model, logger)
assert not logger.statements, logger.statements
(balcony,) = [p for p in model.by_type('IfcProduct') if p.Name == 'bent' or (p.ObjectType or '').startswith('Balcony')]
""",
        directory / "building.ifc",
    )


def test_plan_polish_wall_weights_door_leaf_room_numbers_and_narrow_areas(settings, project_data):
    """Drawing audit #10 (P7–P10, P13) and #9 (R5) on a technical plan: exterior walls read
    heavier (0.45) than interior partitions (0.35, lighter #e2e5e5 fill); door leaf (0.25) is
    distinct from swing arc (0.13); windows carry frame/glass/sill lines; room numbers print
    cleanly without '≈' on areas; narrow room areas fit inside partition walls; and the Color
    Fill legend titles 'Room use'."""
    from tetragon.architectural_drawings import label_width

    walls = [((6000, 0), (6000, 5000)), ((6000, 5000), (0, 5000)), ((0, 5000), (0, 0))]
    project_data["elements"][0]["role"] = "exterior"
    project_data["elements"][1]["offset_mm"] = 3000  # clear of the partition at x = 1200
    project_data["elements"] += [
        {"kind": "wall", "id": f"ext_{i}", "storey": "ground", "start": list(a), "end": list(b),
         "height_mm": 3000, "thickness_mm": 300, "role": "exterior"}
        for i, (a, b) in enumerate(walls)
    ] + [
        {"kind": "wall", "id": "part", "storey": "ground", "start": [1200, 150],
         "end": [1200, 4850], "height_mm": 3000, "thickness_mm": 100, "role": "interior"},
        {"kind": "door", "id": "inner_door", "storey": "ground", "host": "part",
         "offset_mm": 1000, "width_mm": 800, "height_mm": 2100},
    ]  # fmt: skip
    project_data["rooms"] = [
        {"id": "bath", "name": "Bath", "number": "101", "storey": "ground",
         "outline": [[150, 150], [1150, 150], [1150, 4850], [150, 4850]]},
        {"id": "living", "name": "Living", "number": "102", "storey": "ground",
         "outline": [[1250, 150], [5850, 150], [5850, 4850], [1250, 4850]]},
    ]  # fmt: skip
    project_data["drawings"] = [
        dict(id="plan", title="Plan", kind="plan", axis="z", position_mm=1200, scale=100,
             paper="A3", detail="architectural", color_scheme="name"),
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    directory = Path(build(settings, ws, project, ["svg"])["directory"])
    svg = (directory / "plan.svg").read_text()
    root = ElementTree.fromstring(svg)
    ns = "{http://www.w3.org/2000/svg}"

    # P7: exterior 0.45 hatched vs interior 0.35 lighter #e2e5e5.
    cuts = {n.get("data-element"): n for n in root.iter(ns + "path") if n.get("class") == "cut"}
    assert float(cuts["joined-walls"].get("stroke-width")) == pytest.approx(0.45)
    assert cuts["interior-walls"].get("fill") == "#e2e5e5"
    assert float(cuts["interior-walls"].get("stroke-width")) == pytest.approx(0.35)

    # P9: door leaf (0.25) and swing arc (0.13) are separate paths with distinct CSS weights.
    assert ".door-swing{stroke:#4e676f;stroke-width:.13;fill:none}" in svg
    assert ".door-leaf{stroke:#4e676f;stroke-width:.25;fill:none}" in svg
    swings = [p for p in root.iter(ns + "path") if p.get("class") == "door-swing"]
    leafs = [p for p in root.iter(ns + "path") if p.get("class") == "door-leaf"]
    assert len(swings) == 1 and len(leafs) == 1

    # P8: technical window has frame, glass, and wall-face sill lines.
    win_nodes = [n for n in root.iter(ns + "path") if n.get("data-element") == "window"]
    assert {"window-frame", "window-glass"} == {
        n.get("data-role") for n in win_nodes if n.get("class") == "cut"
    }
    assert any(n.get("class") == "window-sill" for n in win_nodes)

    # P10 & R5: room numbers present, no "≈", legend titled "Room use", narrow bath area fits.
    room_tags = [t for t in root.iter(ns + "text") if t.get("class") == "room-tag"]
    tag_texts = [t.text for t in room_tags]
    assert "101" in tag_texts and "102" in tag_texts
    assert "4.7 m²" in tag_texts and not any("≈" in (t or "") for t in tag_texts)
    bath_area = next(t for t in room_tags if t.text == "4.7 m²")
    # Bath is 1000 mm wide = 10 mm on paper at 1:100: area text must fit inside 10 mm.
    assert float(bath_area.get("font-size")) < 2.5
    assert label_width(bath_area.text, float(bath_area.get("font-size"))) <= 9.6
    legend = next(g for g in root.iter(ns + "g") if g.get("class") == "color-fill-legend")
    legend_texts = [t.text for t in legend.iter(ns + "text")]
    assert legend_texts[0] == "Room use"
    assert not any("≈" in (t or "") for t in legend_texts)


def test_rcp_centres_tile_grid_symmetrically_for_off_origin_room(settings, project_data):
    """Drawing audit #9 (R2–R5): an off-origin ceiling centres its 600 mm tile grid inside its
    bounding box with equal margins and no slivers, formats its height 'CH 2400', skips opening
    dimension chains, and shrinks the narrow room's area label cleanly."""
    walls = [((3650, 250), (3650, 1450)), ((3650, 1450), (350, 1450)), ((350, 1450), (350, 250))]
    project_data["elements"][0].update(start=[350, 250], end=[3650, 250], role="exterior")
    project_data["elements"][1].update(offset_mm=600, width_mm=900, sill_mm=300, height_mm=1200)
    project_data["elements"] += [
        {"kind": "wall", "id": f"w_{i}", "storey": "ground", "start": list(a), "end": list(b),
         "height_mm": 3000, "thickness_mm": 300, "role": "exterior"}
        for i, (a, b) in enumerate(walls)
    ] + [
        {"kind": "ceiling", "id": "c1", "storey": "ground", "material": "Acoustic tile ceiling",
         "thickness_mm": 20, "height_mm": 2400,
         "outline": [[500, 400], [3500, 400], [3500, 1300], [500, 1300]]},
    ]  # fmt: skip
    project_data["rooms"] = [
        {"id": "corridor", "name": "Bath", "storey": "ground",
         "outline": [[500, 400], [3500, 400], [3500, 1300], [500, 1300]]},
    ]  # fmt: skip
    project_data["drawings"] = [
        dict(id="rcp", title="RCP", kind="plan", axis="z", position_mm=2300, scale=100,
             paper="A3", detail="architectural", plan_mode="ceiling"),
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    root = ElementTree.parse(
        Path(build(settings, ws, project, ["svg"])["directory"]) / "rcp.svg"
    ).getroot()
    ns = "{http://www.w3.org/2000/svg}"
    left, top, scale, xmin, ymin = (float(v) for v in root.get("data-view-frame").split())
    (grid_path,) = [p for p in root.iter(ns + "path") if p.get("class") == "ceiling-grid"]
    xs, ys = set(), set()
    for seg in re.findall(r"M\s*([-\d.]+),([-\d.]+)\s*L\s*([-\d.]+),([-\d.]+)", grid_path.get("d")):
        x0, y0, x1, y1 = map(float, seg)
        mx0, my0 = xmin + (x0 - left) * scale, -(ymin + (y0 - top) * scale)
        mx1, my1 = xmin + (x1 - left) * scale, -(ymin + (y1 - top) * scale)
        if abs(mx0 - mx1) < 1:
            xs.add(round((mx0 + mx1) / 2, 1))
        elif abs(my0 - my1) < 1:
            ys.add(round((my0 + my1) / 2, 1))
    # X span 500..3500 (3000 mm, centre 2000): 4 lines at 1100, 1700, 2300, 2900 (margins 600 mm).
    # Y span 400..1300 (900 mm, centre 850): 1 line at 850 (margins 450 mm, no sliver!).
    assert sorted(xs) == pytest.approx([1100.0, 1700.0, 2300.0, 2900.0], abs=1.0)
    assert sorted(ys) == pytest.approx([850.0], abs=1.0)
    assert [t.text for t in root.iter(ns + "text") if t.get("class") == "ceiling-tag"] == [
        "CH 2400"
    ]
    dims = [t.text for t in root.iter(ns + "text") if t.get("class") == "dimension-label"]
    assert len(dims) == 2 and all("overall" in d for d in dims), dims


def test_a_plan_chain_leaves_out_openings_below_its_cut(settings, project_data):
    """A cellar window under the ground floor's window, in a wall that starts below the floor,
    is wall where the plan cuts: the chain dimensions the window the plan shows, not the
    cellar window's edges (whose 400 mm segment's value landed on the 1000's)."""
    wall, window = project_data["elements"]
    wall.update(role="exterior", base_mm=-950, height_mm=3950)
    window.update(sill_mm=1850)  # 900 above the floor
    project_data["elements"].append(
        {"kind": "window", "id": "cellar", "storey": "ground", "host": "wall",
         "offset_mm": 1400, "width_mm": 800, "height_mm": 600, "sill_mm": 100}
    )  # fmt: skip
    project_data["drawings"] = [
        dict(id="plan", title="Ground", kind="plan", axis="z", position_mm=1200, scale=100,
             paper="A3", detail="architectural"),
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    root = ElementTree.parse(
        Path(build(settings, ws, project, ["svg"])["directory"]) / "plan.svg"
    ).getroot()
    ns = "{http://www.w3.org/2000/svg}"
    dims = [t.text for t in root.iter(ns + "text") if t.get("class") == "dimension-label"]
    chain = sorted(d for d in dims if "overall" not in d)
    assert chain == ["1000", "1200", "3800"], dims


def test_a_plan_chain_raises_short_segment_values_clear_of_their_neighbours(settings, project_data):
    """300 mm piers between windows, at 1:100, are too short for their values: each is raised a
    row out of the chain instead of pushed onto the next window's value, so no two dimension
    values print over each other (tetragon.label_collisions)."""
    from tetragon.label_collisions import collisions

    wall, window = project_data["elements"]
    wall.update(role="exterior")
    project_data["elements"] = [wall] + [
        {**window, "id": f"w{i}", "offset_mm": offset}
        for i, offset in enumerate((1000, 2500, 4000))
    ]
    project_data["drawings"] = [
        dict(id="plan", title="Ground", kind="plan", axis="z", position_mm=1200, scale=100,
             paper="A3", detail="architectural"),
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    svg = (Path(build(settings, ws, project, ["svg"])["directory"]) / "plan.svg").read_text()
    root = ElementTree.fromstring(svg)
    ns = "{http://www.w3.org/2000/svg}"
    dims = [t for t in root.iter(ns + "text") if t.get("class") == "dimension-label"]
    values = sorted(t.text for t in dims if "overall" not in t.text)
    assert values == ["1000", "1200", "1200", "1200", "300", "300", "800"], values
    clashes = [c for c in collisions(svg) if "dimension-label" in (c["a_class"], c["b_class"])]
    assert clashes == []


def test_elevation_and_section_level_heads_stand_outside_facade(settings, project_data):
    """Drawing audit #11 (E6, X6): level datum lines stop outside the building/facade
    horizontal extent with circular architectural level heads on the right (and left where
    room permits), never dashing across facade stringcourses or cornices."""
    project_data["storeys"].append(
        {"id": "first", "name": "First", "elevation_mm": 3000, "height_mm": 3000}
    )
    walls = [((6000, 0), (6000, 4000)), ((6000, 4000), (0, 4000)), ((0, 4000), (0, 0))]
    project_data["elements"][0]["role"] = "exterior"
    project_data["elements"] += [
        {"kind": "wall", "id": f"g_{i}", "storey": "ground", "start": list(a), "end": list(b),
         "height_mm": 3000, "thickness_mm": 300, "role": "exterior"}
        for i, (a, b) in enumerate(walls)
    ] + [
        {"kind": "wall", "id": f"f_{i}", "storey": "first", "start": list(a), "end": list(b),
         "height_mm": 3000, "thickness_mm": 300, "role": "exterior"}
        for i, (a, b) in enumerate([((0, 0), (6000, 0)), *walls])
    ]  # fmt: skip
    project_data["drawings"] = [
        {"id": "south", "title": "South", "kind": "elevation", "axis": "y", "direction": -1,
         "scale": 100, "paper": "A3", "detail": "architectural"},
        {"id": "aa", "title": "A-A", "kind": "section", "axis": "x", "position_mm": 3000,
         "direction": -1, "scale": 100, "paper": "A3", "detail": "architectural"},
    ]  # fmt: skip
    project = Project.model_validate(project_data)
    ws = Workspace(settings.workspace)
    ws.save(project)
    directory = Path(build(settings, ws, project, ["svg"])["directory"])
    ns = "{http://www.w3.org/2000/svg}"
    for name, span_mm in (("south", 6300), ("aa", 4300)):
        root = ElementTree.parse(directory / f"{name}.svg").getroot()
        left, _, scale, _, _ = (float(v) for v in root.get("data-view-frame").split())
        facade_x0, facade_x1 = left, left + span_mm / scale
        level_paths = [p for p in root.iter(ns + "path") if p.get("class") == "level"]
        level_heads = [g for g in root.iter(ns + "g") if g.get("class") == "level-head"]
        level_labels = [t.text for t in root.iter(ns + "text") if t.get("class") == "level-label"]
        # Two storeys -> both right and left leaders & circular target heads (4 of each).
        assert len(level_paths) == 4 and len(level_heads) == 4, (
            name,
            len(level_paths),
            len(level_heads),
        )
        assert level_labels == ["+0.000 · Ground", "+3.000 · First"], (name, level_labels)
        # No level leader or head crosses the building/facade horizontal extent.
        for path_el in level_paths:
            match = re.fullmatch(r"M([-\d.]+),([-\d.]+)\s+H([-\d.]+)", path_el.get("d"))
            assert match, path_el.get("d")
            x0, x1 = sorted((float(match.group(1)), float(match.group(3))))
            assert x1 < facade_x0 or x0 > facade_x1, (name, x0, x1, facade_x0, facade_x1)
        for head in level_heads:
            circle = next(head.iter(ns + "circle"))
            cx, r = float(circle.get("cx")), float(circle.get("r"))
            assert cx + r < facade_x0 or cx - r > facade_x1, (name, cx, r, facade_x0, facade_x1)
        # Level heads also clear the ground line so +0.000 heads and labels are never struck through.
        ground_xs = [
            float(val)
            for p in root.iter(ns + "path")
            if p.get("class") == "ground-line"
            for val in re.findall(r"[MH]([-.\d]+)", p.get("d") or "")
        ]
        if ground_xs:
            gx0, gx1 = min(ground_xs), max(ground_xs)
            for head in level_heads:
                circle = next(head.iter(ns + "circle"))
                cx, r = float(circle.get("cx")), float(circle.get("r"))
                assert cx + r < gx0 or cx - r > gx1, (name, cx, r, gx0, gx1)


def test_a_parametric_form_builds_as_its_derived_outline(settings):
    """A parametric form (models.Form.parametric) reaches FreeCAD as its outline, derived from
    its sketch at its dimensions where its placement puts it: a 2000 x 600 counter turned a
    quarter at (5000, 2000) is a 600 x 2000 solid there, 1100 mm tall."""
    planes = {
        "left": {"axis": "x", "of": "width_mm", "factor": -0.5},
        "right": {"axis": "x", "of": "width_mm", "factor": 0.5},
        "front": {"axis": "y", "of": "depth_mm", "factor": -0.5},
        "back": {"axis": "y", "of": "depth_mm", "factor": 0.5},
    }
    project = Project.model_validate({
        "id": "counter", "name": "Counter",
        "storeys": [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}],
        "elements": [{"kind": "form", "id": "c1", "storey": "g", "height_mm": 1100,
                      "outline": [[0, 0], [1, 0], [1, 1]],
                      "dimensions": {"width_mm": 2000, "depth_mm": 600}, "planes": planes,
                      "sketch": [["left", "front"], ["right", "front"], ["right", "back"],
                                 ["left", "back"]],
                      "placement": {"at": [5000, 2000], "rotation_deg": 90}}],
    })  # fmt: skip
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project)
    form = next(e for e in result["elements"] if e["id"] == "c1")
    assert form["bounds_mm"] == pytest.approx([4700, 1000, 0, 5300, 3000, 1100], abs=0.01)
    assert form["volume_m3"] == pytest.approx(0.6 * 2.0 * 1.1, abs=1e-6)


def test_a_parametric_revolution_builds_at_its_derived_profile(settings):
    """A parametric revolution reaches FreeCAD as its profile at its dimensions, turned about
    its placement: a 500 mm radius drum 600 tall at (2000, 3000) with a 150 mm cap to 1200."""
    project = Project.model_validate({
        "id": "finial", "name": "Finial",
        "storeys": [{"id": "g", "name": "G", "elevation_mm": 0, "height_mm": 3000}],
        "elements": [{"kind": "form", "id": "f1", "storey": "g", "shape": "revolution",
                      "outline": [[0, 0], [1, 0], [1, 1]],
                      "dimensions": {"radius_mm": 500, "drum_mm": 600, "height_mm": 1200},
                      "planes": {"axis": {"axis": "r"},
                                 "rim": {"axis": "r", "of": "radius_mm", "factor": 1},
                                 "base": {"axis": "z"},
                                 "drum": {"axis": "z", "of": "drum_mm", "factor": 1},
                                 "top": {"axis": "z", "of": "height_mm", "factor": 1}},
                      "sketch": [["axis", "base"], ["rim", "base"], ["rim", "drum"],
                                 [150, "drum"], [150, "top"], ["axis", "top"]],
                      "placement": {"at": [2000, 3000]}}],
    })  # fmt: skip
    ws = Workspace(settings.workspace)
    ws.save(project)
    result = build(settings, ws, project)
    form = next(e for e in result["elements"] if e["id"] == "f1")
    assert form["bounds_mm"] == pytest.approx([1500, 2500, 0, 2500, 3500, 1200], abs=0.5)
    volume = math.pi * (0.5**2 * 0.6 + 0.15**2 * 0.6)
    assert form["volume_m3"] == pytest.approx(volume, rel=1e-3)
