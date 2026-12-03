"""Alembic Cache Fix: edit the shape a Mesh Sequence Cache produces, key the fixes over time, bake them into a new .abc.

Edit   : selected cache objects -> temporary editable copies of the current frame (cache + earlier fixes, before any later
         modifier such as subdivision) -> normal edit mode -> Commit stores (edited - shown) as a fix.
Store  : one hidden holder mesh per cache object (ABCFIX_<object>, vertices at 0) whose shape keys are the fixes (offsets);
         geometry nodes modifier ABCFIX right after the cache adds the holder's mixed shape keys to the cache positions.
Keys   : each fix = one shape key; its value is an ordinary animated property (0 -> 1 at the edit frame -> 0, editable).
Bake   : every object reading the same cache file is exported (frame range of the scene) to <cache>_fix_vNNN.abc next to the
         original, those objects are switched to the new file, the result is compared with the fixed shapes, then the fix
         modifiers are removed. The original .abc is never written.
"""
import os
import re

import bpy
import numpy as np
from bpy.props import BoolProperty, IntProperty, StringProperty

MOD = 'ABCFIX'
GROUP = 'ABCFIX_Offset'
COLL = 'ABCFIX_data'
P_TARGET, P_FRAME = 'abcfix_target', 'abcfix_frame'
TOL = 1e-3  # bake check, scene units (float32 Alembic at ~1e3 units is ~1e-4)


# ---------------------------------------------------------------- helpers
def msc_of(ob):
    for i, m in enumerate(ob.modifiers):
        if m.type == 'MESH_SEQUENCE_CACHE' and m.cache_file:
            return i, m
    return None, None


def node_group():
    ng = bpy.data.node_groups.get(GROUP)
    if ng:
        return ng
    ng = bpy.data.node_groups.new(GROUP, 'GeometryNodeTree')
    it = ng.interface
    it.new_socket('Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
    it.new_socket('Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
    it.new_socket('Fix Holder', in_out='INPUT', socket_type='NodeSocketObject')
    fac = it.new_socket('Factor', in_out='INPUT', socket_type='NodeSocketFloat')
    fac.default_value, fac.min_value, fac.max_value = 1.0, 0.0, 2.0
    N, L = ng.nodes, ng.links
    gi, go = N.new('NodeGroupInput'), N.new('NodeGroupOutput')
    info = N.new('GeometryNodeObjectInfo')
    info.transform_space = 'ORIGINAL'
    samp = N.new('GeometryNodeSampleIndex')
    samp.data_type, samp.domain = 'FLOAT_VECTOR', 'POINT'
    pos, idx = N.new('GeometryNodeInputPosition'), N.new('GeometryNodeInputIndex')
    mul = N.new('ShaderNodeVectorMath')
    mul.operation = 'SCALE'
    setp = N.new('GeometryNodeSetPosition')
    L.new(gi.outputs['Fix Holder'], info.inputs['Object'])
    L.new(info.outputs['Geometry'], samp.inputs['Geometry'])
    L.new(pos.outputs['Position'], samp.inputs['Value'])
    L.new(idx.outputs['Index'], samp.inputs['Index'])
    L.new(samp.outputs['Value'], mul.inputs[0])
    L.new(gi.outputs['Factor'], mul.inputs['Scale'])
    L.new(gi.outputs['Geometry'], setp.inputs['Geometry'])
    L.new(mul.outputs['Vector'], setp.inputs['Offset'])
    L.new(setp.outputs['Geometry'], go.inputs['Geometry'])
    for x, n in enumerate((gi, info, samp, mul, setp, go)):
        n.location = (x * 220, 0)
    pos.location, idx.location = (220, -200), (220, -300)
    return ng


def sock_id(ng, name):
    return next(s.identifier for s in ng.interface.items_tree if s.item_type == 'SOCKET' and s.in_out == 'INPUT'
                and s.name == name)


def gn_input(m, name):
    """(owner, prop) of a geometry nodes modifier input: 5.x m.properties.inputs.<id>.value, older m['<id>']"""
    i = sock_id(m.node_group, name)
    p = getattr(m, 'properties', None)
    return (getattr(p.inputs, i), 'value') if p is not None and hasattr(p, 'inputs') else (m, '["%s"]' % i)


def gn_get(m, name):
    o, p = gn_input(m, name)
    return getattr(o, p) if p == 'value' else o[p[2:-2]]


def gn_set(m, name, v):
    o, p = gn_input(m, name)
    if p == 'value':
        o.value = v
    else:
        o[p[2:-2]] = v


def holder_of(ob):
    m = ob.modifiers.get(MOD)
    return gn_get(m, 'Fix Holder') if m and m.node_group else None


def after_mods(ob):
    """modifiers after the fix (or the cache when there is no fix yet): left out of edit / bake shapes"""
    i = ob.modifiers.find(MOD)
    if i < 0:
        i = msc_of(ob)[0]
    return [m for m in list(ob.modifiers)[i + 1:] if m.show_viewport]


class mods_off:
    def __init__(self, mods):
        self.mods = mods

    def __enter__(self):
        for m in self.mods:
            m.show_viewport = False
        bpy.context.view_layer.update()

    def __exit__(self, *a):
        for m in self.mods:
            m.show_viewport = True
        bpy.context.view_layer.update()


def positions(me):
    a = np.empty(len(me.vertices) * 3, np.float32)
    me.vertices.foreach_get('co', a)
    return a.reshape(-1, 3)


def eval_co(ob):
    return positions(ob.evaluated_get(bpy.context.evaluated_depsgraph_get()).data).astype(np.float64)


def ensure_fix(ob, n):
    m, h = ob.modifiers.get(MOD), holder_of(ob)
    if m and h:
        if len(h.data.vertices) != n:
            raise RuntimeError('%s: cache has %d points, fix holder %d' % (ob.name, n, len(h.data.vertices)))
        return h
    coll = bpy.data.collections.get(COLL)
    if coll is None:
        coll = bpy.data.collections.new(COLL)
        bpy.context.scene.collection.children.link(coll)
    me = bpy.data.meshes.new('ABCFIX_' + ob.name)
    me.vertices.add(n)  # all at 0: the mixed shape keys ARE the offsets
    h = bpy.data.objects.new('ABCFIX_' + ob.name, me)
    coll.objects.link(h)
    h.hide_render = h.hide_select = True
    h.shape_key_add(name='Basis', from_mix=False)
    h.data.shape_keys.use_relative = True
    if m is None:
        m = ob.modifiers.new(MOD, 'NODES')
        ob.modifiers.move(len(ob.modifiers) - 1, msc_of(ob)[0] + 1)
        m = ob.modifiers[MOD]  # the python reference goes stale after move()
    m.node_group = node_group()
    gn_set(m, 'Fix Holder', h)
    m.show_in_editmode = False
    return h


def proxies(sc):
    return [o for o in sc.objects if P_TARGET in o]


def frame_of(name):
    m = re.match(r'F(-?\d+)', name)
    return int(m.group(1)) if m else None


def drop_fcurve(key, path):
    ad = key.animation_data
    if not (ad and ad.action):
        return
    from bpy_extras import anim_utils
    cb = anim_utils.action_get_channelbag_for_slot(ad.action, ad.action_slot)
    fc = cb.fcurves.find(path) if cb else None
    if fc:
        cb.fcurves.remove(fc)


def abc_name(s):  # Blender's Alembic writer replaces these in object names
    return re.sub(r'[ .:]', '_', s)


def cache_targets(ctx):
    sel = [o for o in ctx.selected_objects if o.type == 'MESH' and msc_of(o)[1] and P_TARGET not in o]
    a = ctx.active_object
    if a and a.type == 'MESH' and msc_of(a)[1] and a not in sel:
        sel.append(a)
    return sel


# ---------------------------------------------------------------- edit session
class ABCFIX_OT_edit(bpy.types.Operator):
    """Edit the cache shape of the selected cache objects at this frame (temporary editable copies, edit mode)"""
    bl_idname, bl_label, bl_options = 'abcfix.edit', 'Edit at Frame', {'REGISTER', 'UNDO'}

    def execute(self, ctx):
        sc = ctx.scene
        if proxies(sc):
            self.report({'ERROR'}, 'An edit is already open: Commit or Cancel it')
            return {'CANCELLED'}
        tg = cache_targets(ctx)
        if not tg:
            self.report({'ERROR'}, 'Select objects with a Mesh Sequence Cache modifier')
            return {'CANCELLED'}
        if ctx.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        f, made = sc.frame_current, []
        for t in tg:
            with mods_off(after_mods(t)):
                dg = ctx.evaluated_depsgraph_get()
                me = bpy.data.meshes.new_from_object(t.evaluated_get(dg), depsgraph=dg)
            me.name = 'ABCFIX_EDIT_' + t.name
            n = len(me.vertices)
            me.attributes.new('abcfix_base', 'FLOAT_VECTOR', 'POINT').data.foreach_set('vector', positions(me).ravel())
            me.attributes.new('abcfix_idx', 'INT', 'POINT').data.foreach_set('value', np.arange(n, dtype=np.int32))
            p = bpy.data.objects.new(me.name, me)
            sc.collection.objects.link(p)
            p.matrix_world = t.matrix_world.copy()
            p[P_TARGET], p[P_FRAME] = t.name, f
            made.append(p)
        bpy.ops.object.select_all(action='DESELECT')
        for t in tg:
            t.hide_set(True)
        for p in made:
            p.select_set(True)
        ctx.view_layer.objects.active = made[0]
        bpy.ops.object.mode_set(mode='EDIT')
        self.report({'INFO'}, 'Editing %d object(s) at frame %d' % (len(made), f))
        return {'FINISHED'}


def close_session(ctx, ps):
    if ctx.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    ts = [bpy.data.objects.get(p[P_TARGET]) for p in ps]
    for p in ps:
        me = p.data
        bpy.data.objects.remove(p)
        bpy.data.meshes.remove(me)
    for t in ts:
        if t:
            t.hide_set(False)
            t.select_set(True)
            ctx.view_layer.objects.active = t


class ABCFIX_OT_commit(bpy.types.Operator):
    """Store the edits as fixes (shape keys keyed around the edit frame) and close the edit"""
    bl_idname, bl_label, bl_options = 'abcfix.commit', 'Commit', {'REGISTER', 'UNDO'}

    def execute(self, ctx):
        sc, s = ctx.scene, ctx.scene.abcfix
        ps = proxies(sc)
        if not ps:
            return {'CANCELLED'}
        if ctx.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')  # flush edit mode
        todo = []
        for p in ps:  # check everything before changing anything
            t, me = bpy.data.objects.get(p[P_TARGET]), p.data
            base, ia = me.attributes.get('abcfix_base'), me.attributes.get('abcfix_idx')
            if t is None or base is None or ia is None:
                self.report({'ERROR'}, '%s: target or stored data missing' % p.name)
                return {'CANCELLED'}
            n = len(me.vertices)
            b = np.empty(n * 3, np.float32)
            base.data.foreach_get('vector', b)
            idx = np.empty(n, np.int32)
            ia.data.foreach_get('value', idx)
            n0 = int(idx.max()) + 1 if n else 0
            if len(np.unique(idx)) != n or n0 != n:
                self.report({'ERROR'}, '%s: points were added or deleted - only move them (undo, then Commit)' % p.name)
                return {'CANCELLED'}
            d = np.zeros((n, 3), np.float64)
            d[idx] = positions(me) - b.reshape(-1, 3)
            todo.append((p, t, d))
        f = ps[0][P_FRAME]
        out = []
        for p, t, d in todo:
            if np.abs(d).max() < 1e-7:
                continue
            h = ensure_fix(t, len(d))
            kbs = h.data.shape_keys.key_blocks
            kb = kbs[h.active_shape_key_index] if s.update_active and h.active_shape_key_index > 0 else None
            if kb is not None:
                if kb.value < 1e-3:
                    self.report({'ERROR'}, '%s: active fix %s is 0 at this frame' % (t.name, kb.name))
                    return {'CANCELLED'}
                cur = positions_kb(kb)
                kb.data.foreach_set('co', (cur + d / kb.value).astype(np.float32).ravel())
            else:
                name = 'F%04d' % f
                kb = h.shape_key_add(name=name, from_mix=False)
                kb.data.foreach_set('co', d.astype(np.float32).ravel())
                kb.slider_max = 2.0
                for fr, v in ((f, 1.0), (f - s.ramp_in, 0.0), (f + s.ramp_out, 0.0)):
                    if v or fr != f:  # ramp 0 = no zero key on that side (fix held)
                        kb.value = v
                        kb.keyframe_insert('value', frame=fr)
                h.active_shape_key_index = list(kbs).index(kb)
            out.append('%s:%s' % (t.name, kb.name))
        close_session(ctx, ps)
        sc.frame_set(sc.frame_current)
        self.report({'INFO'}, 'Fixes: ' + (', '.join(out) or 'nothing moved'))
        return {'FINISHED'}


def positions_kb(kb):
    a = np.empty(len(kb.data) * 3, np.float32)
    kb.data.foreach_get('co', a)
    return a.reshape(-1, 3).astype(np.float64)


class ABCFIX_OT_cancel(bpy.types.Operator):
    """Close the edit without storing anything"""
    bl_idname, bl_label, bl_options = 'abcfix.cancel', 'Cancel', {'REGISTER', 'UNDO'}

    def execute(self, ctx):
        close_session(ctx, proxies(ctx.scene))
        return {'FINISHED'}


# ---------------------------------------------------------------- keys
def active_fix(ctx):
    o = ctx.active_object
    h = holder_of(o) if o else None
    if h is None or h.active_shape_key_index <= 0:
        return None, None
    return h, h.data.shape_keys.key_blocks[h.active_shape_key_index]


class ABCFIX_OT_key(bpy.types.Operator):
    """Insert a key of the active fix's current value at this frame"""
    bl_idname, bl_label, bl_options = 'abcfix.key', 'Key Value', {'REGISTER', 'UNDO'}

    def execute(self, ctx):
        h, kb = active_fix(ctx)
        if kb is None:
            return {'CANCELLED'}
        kb.keyframe_insert('value', frame=ctx.scene.frame_current)
        return {'FINISHED'}


class ABCFIX_OT_jump(bpy.types.Operator):
    """Go to the frame the active fix was made at"""
    bl_idname, bl_label = 'abcfix.jump', 'Go to Fix Frame'

    def execute(self, ctx):
        h, kb = active_fix(ctx)
        f = frame_of(kb.name) if kb else None
        if f is None:
            return {'CANCELLED'}
        ctx.scene.frame_set(f)
        return {'FINISHED'}


class ABCFIX_OT_remove(bpy.types.Operator):
    """Delete the active fix and its keys"""
    bl_idname, bl_label, bl_options = 'abcfix.remove', 'Delete Fix', {'REGISTER', 'UNDO'}

    def execute(self, ctx):
        h, kb = active_fix(ctx)
        if kb is None:
            return {'CANCELLED'}
        drop_fcurve(h.data.shape_keys, 'key_blocks["%s"].value' % kb.name)
        h.shape_key_remove(kb)
        h.active_shape_key_index = max(1, h.active_shape_key_index - 1) if len(h.data.shape_keys.key_blocks) > 1 else 0
        ctx.scene.frame_set(ctx.scene.frame_current)
        return {'FINISHED'}


# ---------------------------------------------------------------- bake
def next_version(cf):
    src = bpy.path.abspath(cf.filepath)
    stem = re.sub(r'_fix_v\d+$', '', os.path.splitext(os.path.basename(src))[0])
    d = os.path.dirname(src)
    v = 1
    while os.path.exists(os.path.join(d, '%s_fix_v%03d.abc' % (stem, v))):
        v += 1
    return os.path.join(d, '%s_fix_v%03d.abc' % (stem, v))


class ABCFIX_OT_bake(bpy.types.Operator):
    """Write every object reading the active object's cache file (fixes included, later modifiers such as
    subdivision left out) to a new .abc next to the original, switch those objects to it, check, drop the fixes"""
    bl_idname, bl_label, bl_options = 'abcfix.bake', 'Bake to Alembic', {'REGISTER', 'UNDO'}
    filepath: StringProperty(subtype='FILE_PATH', default='', description='Empty = <cache>_fix_vNNN.abc next to it')

    def execute(self, ctx):
        sc, vl = ctx.scene, ctx.view_layer
        a = ctx.active_object
        cf = msc_of(a)[1].cache_file if a and a.type == 'MESH' and msc_of(a)[1] else None
        if cf is None or proxies(sc):
            self.report({'ERROR'}, 'Active object must be a cache object, with no edit open')
            return {'CANCELLED'}
        if ctx.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        objs = [o for o in vl.objects if o.type == 'MESH' and msc_of(o)[1] and msc_of(o)[1].cache_file == cf]
        out = bpy.path.abspath(self.filepath) if self.filepath else next_version(cf)
        f0, f1, fc = sc.frame_start, sc.frame_end, sc.frame_current
        check = {f0, (f0 + f1) // 2, f1}
        for o in objs:
            h = holder_of(o)
            for kb in (h.data.shape_keys.key_blocks[1:] if h else []):
                f = frame_of(kb.name)
                if f is not None and f0 <= f <= f1:
                    check.add(f)
        check = sorted(check)
        later = [m for o in objs for m in after_mods(o)]
        hidden = [o for o in objs if o.hide_get()]
        disabled = [o for o in objs if o.hide_viewport]
        sel, act = list(ctx.selected_objects), vl.objects.active
        before, after = {}, {}
        swapped = []
        try:
            with mods_off(later):
                for f in check:
                    sc.frame_set(f)
                    before[f] = {o.name: eval_co(o) for o in objs}
                for o in hidden:
                    o.hide_set(False)
                for o in disabled:
                    o.hide_viewport = False
                bpy.ops.object.select_all(action='DESELECT')
                for o in objs:
                    o.select_set(True)
                vl.objects.active = objs[0]
                os.makedirs(os.path.dirname(out), exist_ok=True)
                bpy.ops.wm.alembic_export(filepath=out, start=f0, end=f1, init_scene_frame_range=False, selected=True,
                                          flatten=True, uvs=True, normals=False, orcos=False, face_sets=False,
                                          use_instancing=False, export_hair=False, export_particles=False,
                                          export_custom_properties=False, apply_subdiv=False, evaluation_mode='VIEWPORT')
                if not os.path.exists(out):
                    raise RuntimeError('export wrote nothing: ' + out)
                cf2 = cf.copy()
                cf2.name = os.path.splitext(os.path.basename(out))[0]
                same_drive = bpy.data.filepath and os.path.splitdrive(out)[0].lower() == \
                    os.path.splitdrive(bpy.data.filepath)[0].lower()
                cf2.filepath = bpy.path.relpath(out) if same_drive else out
                fixmods = [o.modifiers[MOD] for o in objs if o.modifiers.get(MOD)]
                for o in objs:
                    m = msc_of(o)[1]
                    swapped.append((m, m.cache_file, m.object_path))
                    m.cache_file = cf2
                    m.object_path = '/%s/%s' % (abc_name(o.name), abc_name(o.data.name))
                for m in fixmods:
                    m.show_viewport = False
                vl.update()
                paths = {p.path.split('/')[1]: p.path for p in cf2.object_paths if p.path.count('/') == 2}
                for (m, _, _), o in zip(swapped, objs):  # actual names written, when the file reports them
                    m.object_path = paths.get(abc_name(o.name), m.object_path)
                for f in check:
                    sc.frame_set(f)
                    after[f] = {o.name: eval_co(o) for o in objs}
                err = max(float(np.abs(after[f][n] - before[f][n]).max()) if after[f][n].shape == before[f][n].shape
                          else float('inf') for f in check for n in before[f])
                for m in fixmods:
                    m.show_viewport = True
                if err > TOL:
                    raise RuntimeError('baked file differs from the fixed shapes by %.4g (file kept: %s)' % (err, out))
            ver = cf2.name.rsplit('_', 1)[-1]
            for o in objs:
                h = holder_of(o)
                if o.modifiers.get(MOD):
                    o.modifiers.remove(o.modifiers[MOD])
                if h:
                    h.name = h.data.name = '%s__baked_%s' % (h.name, ver)
            skipped = [o.name for o in sc.objects if o.name not in vl.objects and o.type == 'MESH' and msc_of(o)[1]
                       and msc_of(o)[1].cache_file == cf]  # not in this view layer: still on the old file
            sc.abcfix.last_bake = '%s  (%d objects, frames %d-%d, max diff %.2g%s)' % (
                out, len(objs), f0, f1, err, ', NOT in view layer, left on old file: %s' % skipped if skipped else '')
            self.report({'INFO'}, 'Baked ' + sc.abcfix.last_bake)
            return {'FINISHED'}
        except Exception as e:
            for m, c, p in swapped:
                m.cache_file, m.object_path = c, p
            for o in objs:
                if o.modifiers.get(MOD):
                    o.modifiers[MOD].show_viewport = True
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        finally:
            for o in hidden:
                o.hide_set(True)
            for o in disabled:
                o.hide_viewport = True
            bpy.ops.object.select_all(action='DESELECT')
            for o in sel:
                if o.name in vl.objects:
                    o.select_set(True)
            vl.objects.active = act
            sc.frame_set(fc)


# ---------------------------------------------------------------- UI
class ABCFIX_UL_fixes(bpy.types.UIList):
    def draw_item(self, ctx, layout, data, kb, icon, active_data, active_prop, index=0):
        r = layout.row(align=True)
        r.prop(kb, 'name', text='', emboss=False)
        r.prop(kb, 'value', text='')
        r.prop(kb, 'mute', text='', emboss=False, icon='CHECKBOX_DEHLT' if kb.mute else 'CHECKBOX_HLT')

    def filter_items(self, ctx, data, prop):
        items = getattr(data, prop)
        return [0 if i == 0 else self.bitflag_filter_item for i in range(len(items))], []


class ABCFIX_PT_main(bpy.types.Panel):
    bl_space_type, bl_region_type, bl_category, bl_label = 'VIEW_3D', 'UI', 'AbcFix', 'Alembic Cache Fix'

    def draw(self, ctx):
        L, sc, s = self.layout, ctx.scene, ctx.scene.abcfix
        ps = proxies(sc)
        if ps:
            b = L.box()
            b.label(text='Editing frame %d: %d object(s)' % (ps[0][P_FRAME], len(ps)), icon='EDITMODE_HLT')
            r = b.row(align=True)
            r.operator('abcfix.commit', icon='CHECKMARK')
            r.operator('abcfix.cancel', icon='X')
            b.prop(s, 'update_active')
            if not s.update_active:
                r = b.row(align=True)
                r.prop(s, 'ramp_in')
                r.prop(s, 'ramp_out')
            return
        o = ctx.active_object
        m = msc_of(o)[1] if o and o.type == 'MESH' else None
        if m is None:
            L.label(text='Select a cache object (Mesh Sequence Cache)')
            return
        L.label(text=o.name, icon='MESH_DATA')
        L.label(text=os.path.basename(bpy.path.abspath(m.cache_file.filepath)), icon='FILE_CACHE')
        r = L.row(align=True)
        r.scale_y = 1.4
        r.operator('abcfix.edit', icon='EDITMODE_HLT')
        r = L.row(align=True)
        r.prop(s, 'ramp_in')
        r.prop(s, 'ramp_out')
        h = holder_of(o)
        if h and h.data.shape_keys:
            L.label(text='Fixes (value = animated, keyable)')
            L.template_list('ABCFIX_UL_fixes', '', h.data.shape_keys, 'key_blocks', h, 'active_shape_key_index', rows=4)
            r = L.row(align=True)
            r.operator('abcfix.key', icon='KEY_HLT')
            r.operator('abcfix.jump', icon='TIME')
            r.operator('abcfix.remove', icon='TRASH')
            L.prop(*gn_input(o.modifiers[MOD], 'Factor'), text='All fixes')
        L.separator()
        L.operator('abcfix.bake', icon='EXPORT')
        if s.last_bake:
            L.label(text=s.last_bake)


class ABCFIX_Settings(bpy.types.PropertyGroup):
    ramp_in: IntProperty(name='Ramp In', default=10, min=0, description='Frames before the edit frame where the fix is 0 (0 = hold)')
    ramp_out: IntProperty(name='Ramp Out', default=10, min=0, description='Frames after the edit frame where the fix is 0 (0 = hold)')
    update_active: BoolProperty(name='Add to active fix', default=False,
                                description='Put this edit into the active fix (scaled by its value here) instead of a new one')
    last_bake: StringProperty()


classes = (ABCFIX_Settings, ABCFIX_OT_edit, ABCFIX_OT_commit, ABCFIX_OT_cancel, ABCFIX_OT_key, ABCFIX_OT_jump,
           ABCFIX_OT_remove, ABCFIX_OT_bake, ABCFIX_UL_fixes, ABCFIX_PT_main)


def register():
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.Scene.abcfix = bpy.props.PointerProperty(type=ABCFIX_Settings)


def unregister():
    del bpy.types.Scene.abcfix
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
