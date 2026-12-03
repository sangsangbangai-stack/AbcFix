"""Self-check of the AbcFix add-on on a real shot (nothing saved).
blender -b --factory-startup <shot.blend> --python test_abcfix.py -- <cache file name> <out dir>
Edit 2 objects of one cache at a frame (move points), commit, check the offsets in time (ramp), bake to <out dir>, check the
baked file reproduces the fixed shapes and the fix modifiers are gone."""
import importlib.util
import os
import sys
import time

import bmesh
import bpy
import numpy as np
from bpy_extras import anim_utils
from mathutils import Vector

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('abc_fix', os.path.join(HERE, '..', 'abc_fix', '__init__.py'))
af = importlib.util.module_from_spec(spec)
spec.loader.exec_module(af)
af.register()
cname, outdir = sys.argv[sys.argv.index('--') + 1:][:2]
sc = bpy.context.scene
objs = sorted([o for o in sc.objects if o.type == 'MESH' and af.msc_of(o)[1] and af.msc_of(o)[1].cache_file.name == cname],
              key=lambda o: -len(o.data.vertices))
a, b = objs[0], objs[1]
print('TARGETS', a.name, len(a.data.vertices), b.name, len(b.data.vertices), 'of', len(objs))
F, MOVE = 200, np.array([0.0, 0.0, 5.0])


def raw(o):  # cache (+fix) only, later modifiers off
    with af.mods_off(af.after_mods(o)):
        return af.eval_co(o)


sc.frame_set(F)
base_a, base_b = raw(a), raw(b)
bpy.ops.object.select_all(action='DESELECT')
a.select_set(True)
b.select_set(True)
bpy.context.view_layer.objects.active = a
assert bpy.ops.abcfix.edit() == {'FINISHED'}
assert bpy.context.mode == 'EDIT_MESH', bpy.context.mode
ps = af.proxies(sc)
assert len(ps) == 2 and a.hide_get() and b.hide_get()
moved = {}
for p in ps:
    bm = bmesh.from_edit_mesh(p.data)
    bm.verts.ensure_lookup_table()
    n = min(40, len(bm.verts))
    for v in bm.verts[:n]:
        v.co += Vector(MOVE)
    bmesh.update_edit_mesh(p.data)
    moved[p[af.P_TARGET]] = n
sc.abcfix.ramp_in, sc.abcfix.ramp_out = 10, 10
assert bpy.ops.abcfix.commit() == {'FINISHED'}
assert not af.proxies(sc) and not a.hide_get()
h = af.holder_of(a)
kb = h.data.shape_keys.key_blocks['F%04d' % F]
print('MODS', [m.name for m in a.modifiers], 'HOLDER', h.name, [k.name for k in h.data.shape_keys.key_blocks])
assert [m.type for m in a.modifiers][:2] == ['MESH_SEQUENCE_CACHE', 'NODES'], 'fix must sit right after the cache'

for f, w in ((F, 1.0), (F - 10, 0.0), (F + 10, 0.0), (F - 30, 0.0), (F + 5, None)):
    sc.frame_set(f)
    for o, base in ((a, base_a), (b, base_b)):
        with af.mods_off([o.modifiers[af.MOD]]):
            cache = raw(o)
        d = raw(o) - cache
        n = moved[o.name]
        got = d[:n, 2]
        if w is None:
            assert 0.0 < got.min() <= got.max() < 5.0, (f, got.min(), got.max())
        else:
            assert np.allclose(got, 5.0 * w, atol=1e-4), (o.name, f, got[:3])
        assert np.abs(d[n:]).max() < 1e-6, 'unmoved points must not move'
        if f == F:
            assert np.abs(raw(o)[:n] - (base[:n] + MOVE)).max() < 1e-4
    print('TIME_OK', f, 'w', w)
ad = h.data.shape_keys.animation_data
print('KEYS', [(round(k.co[0]), round(k.co[1], 3)) for k in
               anim_utils.action_get_channelbag_for_slot(ad.action, ad.action_slot).fcurves[0].keyframe_points])

# bake
sc.frame_set(F)
fixed_a = raw(a)
t = time.time()
bpy.context.view_layer.objects.active = a
out = os.path.join(outdir, cname + '_fix_v001.abc')
r = bpy.ops.abcfix.bake(filepath=out)
print('BAKE', r, round(time.time() - t, 1), 's', sc.abcfix.last_bake)
assert r == {'FINISHED'}
m = af.msc_of(a)[1]
print('NEW CACHE', m.cache_file.name, m.cache_file.filepath, m.object_path, 'mods', [x.name for x in a.modifiers])
assert af.MOD not in a.modifiers and os.path.exists(out)
sc.frame_set(F)
assert np.abs(raw(a) - fixed_a).max() < af.TOL
assert all(af.msc_of(o)[1].cache_file == m.cache_file for o in objs)
print('ALL_OK size %.1f MB' % (os.path.getsize(out) / 2**20))
