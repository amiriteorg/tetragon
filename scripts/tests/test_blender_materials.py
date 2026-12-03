"""Real Blender checks of mapping and scene materials; no photo-similarity assertions."""

import os
import subprocess
from pathlib import Path

import pytest

from tetragon.rendering import find_blender


def test_metric_uv_preserves_lengths_angles_and_opposite_face_courses(tmp_path):
    blender = find_blender()
    if blender is None:
        pytest.skip("Blender unavailable; actual material mapping unverified")
    script = tmp_path / "check.py"
    worker = Path("src/tetragon/blender_worker.py").resolve()
    script.write_text(
        f"import importlib.util\ns=importlib.util.spec_from_file_location('worker',{str(worker)!r})\n"
        "w=importlib.util.module_from_spec(s);s.loader.exec_module(w)\n"
        """import bpy
from mathutils import Vector
mat=w.material('Test',(0.5,0.5,0.5))
for values in [(0,1,0),(1,1,0),(1,0,1),(1,1,1),(0,1,2),(0,0,1)]:
 n=Vector(values).normalized()
 u=n.cross(Vector((0,0,1))) if abs(n.z)<.9999 else Vector((1,0,0))
 u.normalize();v=n.cross(u).normalized();p=Vector((1.2,2.4,3.1))
 verts=[p,p+u,p+u+v,p+v];maps=[]
 for face in [(0,1,2,3),(3,2,1,0)]:
  obj=w.mesh_object('Metre',[tuple(x) for x in verts],[face],mat,bpy.context.scene.collection)
  uv=[Vector(x.uv) for x in obj.data.uv_layers.active.data]
  assert abs((uv[1]-uv[0]).length-1)<2e-6, values
  assert abs((uv[2]-uv[1]).length-1)<2e-6, values
  assert abs((uv[1]-uv[0]).dot(uv[2]-uv[1]))<2e-6, values
  maps.append({loop.vertex_index:tuple(item.uv) for loop,item in zip(obj.data.loops,obj.data.uv_layers.active.data)})
 for i in range(4):
  assert (Vector(maps[0][i])-Vector(maps[1][i])).length<2e-6, values
"""
    )
    env = {k: v for k, v in os.environ.items() if k in {"HOME", "PATH", "TMPDIR", "LANG"}}
    result = subprocess.run(
        [
            str(blender),
            "--background",
            "--factory-startup",
            "--disable-autoexec",
            "--python-exit-code",
            "1",
            "--python",
            str(script),
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
