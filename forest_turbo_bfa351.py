# SPDX-License-Identifier: MIT
bl_info = {
    "name": "Forest Turbo - Bforartists 3.5.1",
    "author": "OpenAI",
    "version": (2, 4, 0),
    "blender": (3, 5, 0),
    "location": "3D View > Sidebar (N) > Forest Turbo",
    "description": "Animation-stable instanced forests, conservative camera-path culling and EEVEE 3.5 presets",
    "category": "Object",
}

import bisect
from array import array
import json
import math
import random
import time

import bpy
from bpy.props import (
    BoolProperty, FloatProperty, IntProperty, PointerProperty,
)
from mathutils import Vector

# Scene custom property (not a global application preference): stored in .blend.
BACKUP_KEY = "_forest_turbo_eevee_backup_v1"
MATERIAL_BACKUP_KEY = "_forest_turbo_foliage_backup_v1"
VIEWPORT_BACKUP_KEY = "_forest_turbo_viewport_backup_v1"
FOREST_MARKER = "forest_turbo_generated_v1"
NODE_MARKER = "forest_turbo_node_group_v1"
PROXY_MARKER = "forest_turbo_lod_collection_v2"
PROXY_OBJECT_MARKER = "forest_turbo_lod_object_v2"


def _eligible_mesh(obj):
    return obj is not None and obj.type == 'MESH'


def _find_socket(sockets, name):
    """Some Random Value sockets share the same name but have different types."""
    options = [s for s in sockets if s.name == name]
    for s in options:
        if s.enabled and not s.hide:
            return s
    for s in options:
        if s.enabled:
            return s
    if options:
        return options[0]
    raise KeyError("Socket '%s' was not found" % name)


def _new_random(nodes, data_type, seed, minimum, maximum, loc):
    node = nodes.new('FunctionNodeRandomValue')
    node.data_type = data_type
    node.location = loc
    _find_socket(node.inputs, 'Min').default_value = minimum
    _find_socket(node.inputs, 'Max').default_value = maximum
    _find_socket(node.inputs, 'Seed').default_value = seed
    return node


def _build_nodes(settings, source_collection, proxy_collection=None, camera=None,
                 fixed_lod=False, segment_span=0, segment_start=1):
    """One shared point cloud; no Realize Instances; two LOD tiers when enabled."""
    group = bpy.data.node_groups.new('Forest Turbo | Adaptive Instanced Trees', 'GeometryNodeTree')
    group[NODE_MARKER] = True
    try:
        group.inputs.new('NodeSocketGeometry', 'Geometry')
        group.outputs.new('NodeSocketGeometry', 'Geometry')
        nodes, links = group.nodes, group.links
        inp = nodes.new('NodeGroupInput')
        inp.location = (-1050, 340)
        out = nodes.new('NodeGroupOutput')
        out.location = (1120, 340)

        # GeometryNodeIsViewport ensures viewport thinning never affects F12.
        # Viewport sampling uses planting IDs, not compressed point indices:
        # spatial density is stable even if temporal pruning removes points.
        viewport_id = nodes.new('GeometryNodeInputNamedAttribute')
        viewport_id.data_type = 'INT'
        viewport_id.inputs['Name'].default_value = 'ft_tree_id'
        viewport_id.location = (-1020, -350)
        mod = nodes.new('ShaderNodeMath')
        mod.name = 'FT_VIEWPORT_STRIDE'
        mod.label = 'Forest Turbo | Live Viewport Density'
        mod.operation = 'MODULO'
        mod.location = (-840, -340)
        mod.inputs[1].default_value = max(1, settings.ft_preview_stride)
        links.new(viewport_id.outputs['Attribute'], mod.inputs[0])
        nonzero = nodes.new('ShaderNodeMath')
        nonzero.operation = 'GREATER_THAN'
        nonzero.location = (-650, -340)
        nonzero.inputs[1].default_value = 0.1
        links.new(mod.outputs[0], nonzero.inputs[0])
        delete = nodes.new('GeometryNodeDeleteGeometry')
        delete.domain = 'POINT'
        delete.mode = 'ALL'
        delete.location = (-460, -200)
        links.new(inp.outputs['Geometry'], delete.inputs['Geometry'])
        links.new(nonzero.outputs[0], delete.inputs['Selection'])
        is_viewport = nodes.new('GeometryNodeIsViewport')
        is_viewport.location = (-470, -460)
        switch = nodes.new('GeometryNodeSwitch')
        switch.input_type = 'GEOMETRY'
        switch.location = (-220, 330)
        links.new(is_viewport.outputs['Is Viewport'], switch.inputs['Switch'])
        links.new(inp.outputs['Geometry'], switch.inputs['False'])
        links.new(delete.outputs['Geometry'], switch.inputs['True'])

        # Per-frame Geometry Nodes visibility: a 16-bit tree mask. Each bit is the
        # conservative union of visible frames in a multi-frame segment.
        # Scene Time updates the selection every frame without Python handlers.
        points_output = switch.outputs['Output']
        if segment_span:
            time_node = nodes.new('GeometryNodeInputSceneTime')
            time_node.location = (-1050, -1170)
            offset = nodes.new('ShaderNodeMath')
            offset.operation = 'SUBTRACT'
            offset.inputs[1].default_value = segment_start
            offset.location = (-850, -1170)
            links.new(time_node.outputs['Frame'], offset.inputs[0])
            segment = nodes.new('ShaderNodeMath')
            segment.operation = 'DIVIDE'
            segment.inputs[1].default_value = segment_span
            segment.location = (-650, -1170)
            links.new(offset.outputs[0], segment.inputs[0])
            bucket = nodes.new('ShaderNodeMath')
            bucket.operation = 'FLOOR'
            bucket.location = (-450, -1170)
            links.new(segment.outputs[0], bucket.inputs[0])
            power = nodes.new('ShaderNodeMath')
            power.operation = 'POWER'
            power.inputs[0].default_value = 2.0
            power.location = (-250, -1170)
            links.new(bucket.outputs[0], power.inputs[1])
            mask_attr = nodes.new('GeometryNodeInputNamedAttribute')
            mask_attr.data_type = 'INT'
            mask_attr.inputs['Name'].default_value = 'ft_chunk_mask'
            mask_attr.location = (-450, -1370)
            divide = nodes.new('ShaderNodeMath')
            divide.operation = 'DIVIDE'
            divide.location = (-40, -1170)
            links.new(mask_attr.outputs['Attribute'], divide.inputs[0])
            links.new(power.outputs[0], divide.inputs[1])
            whole = nodes.new('ShaderNodeMath')
            whole.operation = 'FLOOR'
            whole.location = (150, -1170)
            links.new(divide.outputs[0], whole.inputs[0])
            bit = nodes.new('ShaderNodeMath')
            bit.operation = 'MODULO'
            bit.inputs[1].default_value = 2.0
            bit.location = (330, -1170)
            links.new(whole.outputs[0], bit.inputs[0])
            not_visible = nodes.new('ShaderNodeMath')
            not_visible.operation = 'LESS_THAN'
            not_visible.inputs[1].default_value = 0.5
            not_visible.location = (510, -1170)
            links.new(bit.outputs[0], not_visible.inputs[0])
            segment_delete = nodes.new('GeometryNodeDeleteGeometry')
            segment_delete.domain = 'POINT'
            segment_delete.mode = 'ALL'
            segment_delete.location = (680, -1170)
            links.new(points_output, segment_delete.inputs['Geometry'])
            links.new(not_visible.outputs[0], segment_delete.inputs['Selection'])
            points_output = segment_delete.outputs['Geometry']

        def collection_info(collection, location):
            info = nodes.new('GeometryNodeCollectionInfo')
            info.location = location
            info.transform_space = 'ORIGINAL'
            info.inputs['Collection'].default_value = collection
            info.inputs['Separate Children'].default_value = True
            info.inputs['Reset Children'].default_value = True
            return info

        source = collection_info(source_collection, (100, 110))
        # Collection Info sorts children alphabetically. Proxy names carry a
        # zero-padded ordinal matching the sorted original-source names.
        variants = len(source_collection.objects)
        choice = _new_random(nodes, 'INT', settings.ft_seed + 201, 0,
                             variants - 1, (80, -330))
        spin = _new_random(nodes, 'FLOAT', settings.ft_seed + 301, 0.0,
                           math.tau, (80, -520))
        rot = nodes.new('ShaderNodeCombineXYZ')
        rot.location = (310, -470)
        links.new(spin.outputs['Value'], rot.inputs['Z'])
        size = _new_random(nodes, 'FLOAT', settings.ft_seed + 401,
                           settings.ft_scale_min, settings.ft_scale_max, (80, -740))
        # Stable point identity is essential: pruning must not re-randomize
        # species, scale and orientation for all surviving points.
        tree_id = nodes.new('GeometryNodeInputNamedAttribute')
        tree_id.data_type = 'INT'
        tree_id.inputs['Name'].default_value = 'ft_tree_id'
        tree_id.location = (-180, -600)
        for node in (choice, spin, size):
            links.new(tree_id.outputs['Attribute'], node.inputs['ID'])

        uniform = nodes.new('ShaderNodeCombineXYZ')
        uniform.location = (310, -690)
        for coord in ('X', 'Y', 'Z'):
            links.new(size.outputs['Value'], uniform.inputs[coord])

        def add_instances(collection_node, location, selection_socket=None):
            inst = nodes.new('GeometryNodeInstanceOnPoints')
            inst.location = location
            links.new(points_output, inst.inputs['Points'])
            links.new(_find_socket(collection_node.outputs, 'Instances'), inst.inputs['Instance'])
            inst.inputs['Pick Instance'].default_value = True
            links.new(choice.outputs['Value'], inst.inputs['Instance Index'])
            links.new(rot.outputs['Vector'], inst.inputs['Rotation'])
            links.new(uniform.outputs['Vector'], inst.inputs['Scale'])
            if selection_socket is not None:
                links.new(selection_socket, inst.inputs['Selection'])
            return inst

        if proxy_collection is not None:
            if not fixed_lod and camera is None:
                raise ValueError('Dynamic LOD needs an active camera')
            if fixed_lod:
                # The per-tree decision is calculated once across the WHOLE
                # animation. No per-frame threshold crossing or LOD popping.
                lod_attr = nodes.new('GeometryNodeInputNamedAttribute')
                lod_attr.data_type = 'INT'
                lod_attr.inputs['Name'].default_value = 'ft_lod_far'
                lod_attr.location = (-230, -900)
                far_test = nodes.new('ShaderNodeMath')
                far_test.operation = 'GREATER_THAN'
                far_test.inputs[1].default_value = 0.5
                far_test.location = (40, -900)
                links.new(lod_attr.outputs['Attribute'], far_test.inputs[0])
                near_test = nodes.new('FunctionNodeBooleanMath')
                near_test.operation = 'NOT'
                near_test.location = (290, -900)
                links.new(far_test.outputs[0], near_test.inputs[0])
                near_selection = near_test.outputs[0]
                far_selection = far_test.outputs[0]
            else:
                caminfo = nodes.new('GeometryNodeObjectInfo')
                caminfo.location = (-240, -950)
                caminfo.inputs['Object'].default_value = camera
                position = nodes.new('GeometryNodeInputPosition')
                position.location = (-250, -760)
                distance = nodes.new('ShaderNodeVectorMath')
                distance.operation = 'DISTANCE'
                distance.location = (-20, -900)
                links.new(position.outputs['Position'], distance.inputs[0])
                links.new(caminfo.outputs['Location'], distance.inputs[1])
                near_test = nodes.new('ShaderNodeMath')
                near_test.operation = 'LESS_THAN'
                near_test.inputs[1].default_value = settings.ft_lod_distance
                near_test.location = (200, -900)
                links.new(distance.outputs['Value'], near_test.inputs[0])
                invert = nodes.new('FunctionNodeBooleanMath')
                invert.operation = 'NOT'
                invert.location = (430, -900)
                links.new(near_test.outputs[0], invert.inputs[0])
                near_selection = near_test.outputs[0]
                far_selection = invert.outputs[0]

            if settings.ft_viewport_proxy_only:
                # The renderer uses untouched scene-wide LOD. Interactive
                # viewport evaluates cheap proxies for every retained tree.
                not_viewport = nodes.new('FunctionNodeBooleanMath')
                not_viewport.operation = 'NOT'
                not_viewport.location = (315, -1430)
                links.new(is_viewport.outputs['Is Viewport'], not_viewport.inputs[0])
                near_gate = nodes.new('FunctionNodeBooleanMath')
                near_gate.operation = 'AND'
                near_gate.location = (505, -1430)
                links.new(near_selection, near_gate.inputs[0])
                links.new(not_viewport.outputs[0], near_gate.inputs[1])
                far_gate = nodes.new('FunctionNodeBooleanMath')
                far_gate.operation = 'OR'
                far_gate.location = (505, -1630)
                links.new(far_selection, far_gate.inputs[0])
                links.new(is_viewport.outputs['Is Viewport'], far_gate.inputs[1])
                near_selection = near_gate.outputs[0]
                far_selection = far_gate.outputs[0]
            near_inst = add_instances(source, (610, 380), near_selection)
            proxy = collection_info(proxy_collection, (100, -90))
            far_inst = add_instances(proxy, (610, 90), far_selection)
            join = nodes.new('GeometryNodeJoinGeometry')
            join.location = (880, 320)
            links.new(near_inst.outputs['Instances'], join.inputs['Geometry'])
            links.new(far_inst.outputs['Instances'], join.inputs['Geometry'])
            links.new(join.outputs['Geometry'], out.inputs['Geometry'])
        else:
            inst = add_instances(source, (710, 300))
            links.new(inst.outputs['Instances'], out.inputs['Geometry'])
        return group
    except Exception:
        if group.users == 0:
            bpy.data.node_groups.remove(group)
        raise


def _cleanup_proxy_collection(collection):
    """Only delete proxy datablocks created by this addon."""
    if collection is None or not collection.get(PROXY_MARKER):
        return
    for obj in list(collection.objects):
        if obj.get(PROXY_OBJECT_MARKER):
            data = obj.data
            bpy.data.objects.remove(obj, do_unlink=True)
            if data is not None and data.users == 0:
                bpy.data.meshes.remove(data)
    if collection.users == 0 or collection.get(PROXY_MARKER):
        bpy.data.collections.remove(collection, do_unlink=True)


def _build_proxy_collection(context, sources, settings):
    """Decimate one source mesh per species once, without touching originals.

    Source modifiers are intentionally not copied. The raw source mesh is
    simplified; object deformation stacks may require a manually baked LOD.
    """
    collection = bpy.data.collections.new('Forest Turbo | Generated Distant LOD')
    collection[PROXY_MARKER] = True
    context.scene.collection.children.link(collection)
    try:
        for idx, source in enumerate(sorted(sources.objects, key=lambda o: o.name)):
            mesh = None
            if len(source.data.polygons) <= 250:
                # Already cheap. Reuse shared original mesh, no redundant copy.
                mesh = source.data
            else:
                # Temporary evaluation object is NOT added to source collection.
                tmp = bpy.data.objects.new('FT_TEMP_DECIMATE', source.data)
                context.scene.collection.objects.link(tmp)
                try:
                    decimate = tmp.modifiers.new('FT_TEMP_DECIMATE', 'DECIMATE')
                    decimate.decimate_type = 'COLLAPSE'
                    decimate.ratio = settings.ft_lod_ratio
                    depsgraph = context.evaluated_depsgraph_get()
                    evaluated = tmp.evaluated_get(depsgraph)
                    mesh = bpy.data.meshes.new_from_object(
                        evaluated, preserve_all_data_layers=True, depsgraph=depsgraph)
                    if mesh is None or len(mesh.polygons) == 0:
                        raise RuntimeError('LOD mesh empty: %s' % source.name)
                    mesh.name = 'Forest Turbo | LOD Mesh %04d' % idx
                    if len(mesh.materials) == 0:
                        for mat in source.data.materials:
                            mesh.materials.append(mat)
                finally:
                    bpy.data.objects.remove(tmp, do_unlink=True)
            try:
                proxy = bpy.data.objects.new('FT_LOD_%06d' % idx, mesh)
                collection.objects.link(proxy)
                proxy[PROXY_OBJECT_MARKER] = True
                # Source prototypes must not appear as ordinary scene geometry.
                # Reset Children in Collection Info removes this displacement.
                proxy.location = (1000000.0 + idx * 20.0, 1000000.0, 0.0)
                proxy.rotation_euler = source.rotation_euler.copy()
                proxy.scale = source.scale.copy()
            except Exception:
                if mesh is not None and mesh.users == 0:
                    bpy.data.meshes.remove(mesh)
                raise
        return collection
    except Exception:
        _cleanup_proxy_collection(collection)
        raise


def _triangles_world(terrain, depsgraph, max_slope_deg):
    """Fetch evaluated terrain once; areas are measured in WORLD coordinates."""
    evaluated = terrain.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    if mesh is None:
        raise ValueError('Could not evaluate terrain mesh')
    try:
        mesh.calc_loop_triangles()
        world = terrain.matrix_world
        coords = [world @ v.co for v in mesh.vertices]
        cutoff = math.cos(math.radians(max_slope_deg))
        triangles = []
        accumulated = []
        total_area = 0.0
        for tri in mesh.loop_triangles:
            i0, i1, i2 = tri.vertices
            a, b, c = coords[i0], coords[i1], coords[i2]
            cross = (b - a).cross(c - a)
            double_area = cross.length
            if double_area <= 1e-10:
                continue
            # Down-facing normals are skipped deliberately; fix inverted normals.
            if cross.z / double_area < cutoff:
                continue
            total_area += 0.5 * double_area
            triangles.append((tuple(a), tuple(b), tuple(c)))
            accumulated.append(total_area)
        return triangles, accumulated, total_area
    finally:
        evaluated.to_mesh_clear()


def _sample_points(settings, terrain, depsgraph):
    triangles, cumulative, total = _triangles_world(
        terrain, depsgraph, settings.ft_max_slope)
    if not triangles or total <= 0.0:
        raise ValueError('No usable upward-facing terrain triangles. Check mesh normals and slope limit.')

    rng = random.Random(settings.ft_seed)
    count = settings.ft_tree_count
    spacing = settings.ft_spacing
    spacing2 = spacing * spacing
    grid = {}
    result = []
    # Bounded rejection prevents hangs when minimum spacing is impossible.
    max_attempts = min(1500000, max(5000, count * 100))
    for _ in range(max_attempts):
        if len(result) >= count:
            break
        i = bisect.bisect_left(cumulative, rng.random() * total)
        a, b, c = triangles[min(i, len(triangles) - 1)]
        u, v = rng.random(), rng.random()
        root_u = math.sqrt(u)
        p = Vector((
            (1 - root_u) * a[0] + root_u * (1 - v) * b[0] + root_u * v * c[0],
            (1 - root_u) * a[1] + root_u * (1 - v) * b[1] + root_u * v * c[1],
            (1 - root_u) * a[2] + root_u * (1 - v) * b[2] + root_u * v * c[2],
        ))
        if spacing > 0:
            cell = (math.floor(p.x / spacing), math.floor(p.y / spacing))
            collision = False
            for gx in range(cell[0] - 1, cell[0] + 2):
                for gy in range(cell[1] - 1, cell[1] + 2):
                    for prev in grid.get((gx, gy), ()):
                        if (p.x - prev.x) ** 2 + (p.y - prev.y) ** 2 < spacing2:
                            collision = True
                            break
                    if collision:
                        break
                if collision:
                    break
            if collision:
                continue
            grid.setdefault(cell, []).append(p)
        result.append(p)
    return result


def _max_tree_radius(sources, maximum_scale):
    """Conservative origin-centred radius to keep full crowns at image edges."""
    radius = 0.0
    for obj in sources.objects:
        factor = max(abs(x) for x in obj.scale)
        try:
            radius = max(radius, max(Vector(corner).length for corner in obj.bound_box) * factor)
        except Exception:
            radius = max(radius, max(obj.dimensions) * 1.5)
    return max(0.5, radius * maximum_scale * 1.25)


def _camera_cull(scene, points, sources, settings, return_indices=False):
    """Static final-shot pruning; sphere/frustum tests avoid trunk-only culling.

    Returns new points and counts. Keep objects overlapping the near plane,
    image edges or cast-shadow margin conservatively.
    """
    camera = scene.camera
    if camera is None:
        raise ValueError('A scene camera is needed for final-shot pruning')
    if camera.data.type not in {'PERSP', 'ORTHO'}:
        raise ValueError('Camera culling needs perspective or orthographic camera')
    inv = camera.matrix_world.inverted_safe()
    radius = _max_tree_radius(sources, settings.ft_scale_max)
    frame = camera.data.view_frame(scene=scene)
    xs = [p.x for p in frame]
    ys = [p.y for p in frame]
    near, far = camera.data.clip_start, camera.data.clip_end
    persp = camera.data.type == 'PERSP'
    margin = settings.ft_cull_margin
    if persp:
        xx = [p.x / -p.z for p in frame]
        yy = [p.y / -p.z for p in frame]
        left, right = min(xx), max(xx)
        bottom, top = min(yy), max(yy)
    else:
        left, right = min(xs), max(xs)
        bottom, top = min(ys), max(ys)
    width = right - left
    height = top - bottom
    left -= margin * width
    right += margin * width
    bottom -= margin * height
    top += margin * height
    projected_height = scene.render.resolution_y * scene.render.resolution_percentage / 100.0
    kept = []
    counts = dict(outside=0, tiny=0, distant=0)
    for index, p in enumerate(points):
        v = inv @ p
        d = -v.z
        if settings.ft_render_distance_enabled and (d - radius) > settings.ft_render_max_distance:
            counts['distant'] += 1
            continue
        if settings.ft_camera_cull:
            if (d + radius < near or d - radius > far):
                counts['outside'] += 1
                continue
            if persp:
                # Test sphere vs four frustum side planes. Each normal's
                # magnitude compensates for the bounding sphere radius.
                planes = ((v.x - left * d, math.sqrt(1 + left * left)),
                          (right * d - v.x, math.sqrt(1 + right * right)),
                          (v.y - bottom * d, math.sqrt(1 + bottom * bottom)),
                          (top * d - v.y, math.sqrt(1 + top * top)))
                if any(value < -radius * norm for value, norm in planes):
                    counts['outside'] += 1
                    continue
            else:
                if (v.x + radius < left or v.x - radius > right or
                    v.y + radius < bottom or v.y - radius > top):
                    counts['outside'] += 1
                    continue
        if settings.ft_min_pixels_enabled:
            if persp:
                # Conservative bound; a tree whose sphere intersects the
                # camera position or near plane is never considered tiny.
                px = (2 * radius / max(0.01, d - radius) /
                      max(1e-6, height) * projected_height) if d > radius else float('inf')
            else:
                px = 2 * radius / max(1e-6, height) * projected_height
            if px < settings.ft_min_pixel_height:
                counts['tiny'] += 1
                continue
        kept.append(index if return_indices else p)
    return kept, counts


def _animation_culling_policy(scene, allow_shadow_culling=False):
    """Safely gate visibility pruning for camera blur and off-screen shadows.

    Return (allowed, reason). Fixed LOD still works when pruning is skipped.
    """
    if (getattr(getattr(scene, 'eevee', None), 'use_motion_blur', False) or
            getattr(getattr(scene, 'render', None), 'use_motion_blur', False)):
        return False, 'Motion blur is on; integer-frame visibility cannot guarantee subframe coverage'
    if not allow_shadow_culling:
        for obj in scene.objects:
            if (obj.type == 'LIGHT' and getattr(obj.data, 'use_shadow', False)
                    and not getattr(obj, 'hide_render', False)):
                return False, 'Shadow-casting lights are on; out-of-camera trees could affect visible shadows'
    return True, None


def _animation_frames(start, end, step):
    """Include the end frame even if step does not divide the range."""
    if step < 1 or end < start:
        raise ValueError('Invalid animation frame interval')
    frames = list(range(start, end + 1, step))
    if frames[-1] != end:
        frames.append(end)
    return frames


def _animation_plan(scene, points, sources, settings, use_pruning,
                    segmented=False, compute_lod=True):
    """Precompute conservative animation-wide visibility and fixed per-tree LOD.

    Reused by all rendered frames. No frame-change handler or per-frame rebuild.
    Sampling integer frames with motion blur OFF is the supported safe path.
    """
    frames = _animation_frames(scene.frame_start, scene.frame_end,
                               settings.ft_animation_step)
    operations = len(frames) * len(points)
    if operations > 12000000:
        raise ValueError('Animation analysis exceeds 12M point-frames; reduce trees or increase sampling step')
    if not scene.camera:
        raise ValueError('Animation analysis requires a scene camera')
    if segmented and (not use_pruning or settings.ft_animation_step != 1):
        raise ValueError('Temporal segments require camera culling and frame step 1')
    # 16 segments, one exact integer bit per segment in the mesh attribute.
    # This keeps numeric bit extraction exact for 16-bit masks in math nodes.
    segment_span = max(1, (scene.frame_end - scene.frame_start + 16) // 16)
    masks = [0] * len(points) if segmented else None
    previous_frame = scene.frame_current
    previous_subframe = scene.frame_subframe
    radius = _max_tree_radius(sources, settings.ft_scale_max)
    minimum_distances = [float('inf')] * len(points)
    retained = set() if use_pruning else set(range(len(points)))
    try:
        for frame in frames:
            scene.frame_set(frame)
            camera = scene.camera
            if camera is None or camera.data.type not in {'PERSP', 'ORTHO'}:
                raise ValueError('Camera must stay perspective or orthographic over animation')
            origin = camera.matrix_world.translation
            if compute_lod:
                for i, point in enumerate(points):
                    d = (point - origin).length
                    if d < minimum_distances[i]:
                        minimum_distances[i] = d
            if use_pruning:
                visible_ids, _ = _camera_cull(
                    scene, points, sources, settings, return_indices=True)
                bucket = (frame - scene.frame_start) // segment_span
                for idx in visible_ids:
                    retained.add(idx)
                    if masks is not None:
                        masks[idx] |= 1 << bucket
    finally:
        scene.frame_set(previous_frame, subframe=previous_subframe)
    selected_ids = sorted(retained)
    filtered = [points[i] for i in selected_ids]
    # Keep detailed tree if it EVER approaches the transition. A guard radius
    # stops crowns near the threshold from being over-simplified.
    cutoff = settings.ft_lod_distance + radius + settings.ft_animation_lod_guard
    far_flags = ([minimum_distances[i] > cutoff for i in selected_ids]
                 if compute_lod else None)
    counts = dict(outside=len(points) - len(selected_ids), tiny=0, distant=0)
    selected_masks = [masks[i] for i in selected_ids] if masks is not None else None
    return (filtered, selected_ids, far_flags, counts, len(frames),
            selected_masks, segment_span if segmented else 0)


def _write_int_point_attribute(mesh, name, values):
    """Blender 3.5 C-level bulk copy for integer point-domain attributes."""
    attr = mesh.attributes.new(name, 'INT', 'POINT')
    data = [int(value) for value in values]
    attr.data.foreach_set('value', data)
    return attr


def _write_point_vertices(mesh, points):
    """Allocate and copy a vertex-only point mesh without from_pydata loops."""
    mesh.vertices.add(len(points))
    coords = array('f', (float(component) for point in points for component in point))
    mesh.vertices.foreach_set('co', coords)


def _create_or_update_forest(context, points, source_collection, settings,
                             proxy_collection=None, counts=None, point_ids=None,
                             fixed_lod_flags=None, segment_masks=None,
                             segment_span=0):
    scene = context.scene
    old = settings.ft_output
    if old and not old.get(FOREST_MARKER):
        raise ValueError('Output slot references a non-Forest-Turbo object; clear it first')

    mesh = bpy.data.meshes.new('Forest Turbo | %d point positions' % len(points))
    group = None
    try:
        _write_point_vertices(mesh, points)
        # Blender 3.5 point-domain INT attributes survive node evaluation.
        ids = point_ids if point_ids is not None else list(range(len(points)))
        if len(ids) != len(points):
            raise ValueError('Point ID length mismatch')
        _write_int_point_attribute(mesh, 'ft_tree_id', ids)
        if fixed_lod_flags is not None:
            if len(fixed_lod_flags) != len(points):
                raise ValueError('Stable LOD length mismatch')
            _write_int_point_attribute(
                mesh, 'ft_lod_far', (int(bool(v)) for v in fixed_lod_flags))
        if segment_masks is not None:
            if len(segment_masks) != len(points) or not segment_span:
                raise ValueError('Temporal segment mask mismatch')
            if any(not 0 <= value <= 65535 for value in segment_masks):
                raise ValueError('Temporal segment mask outside 16-bit range')
            _write_int_point_attribute(mesh, 'ft_chunk_mask', segment_masks)
        mesh.update()
        group = _build_nodes(settings, source_collection, proxy_collection,
                             scene.camera, fixed_lod=fixed_lod_flags is not None,
                             segment_span=segment_span,
                             segment_start=scene.frame_start)
    except Exception:
        if group is not None and group.users == 0:
            bpy.data.node_groups.remove(group)
        bpy.data.meshes.remove(mesh)
        raise

    if old is None:
        obj = bpy.data.objects.new('Forest Turbo | Instances', mesh)
        scene.collection.objects.link(obj)
        obj[FOREST_MARKER] = True
        settings.ft_output = obj
    else:
        obj = old

    modifier = next((m for m in obj.modifiers
                     if m.type == 'NODES' and m.get('forest_turbo_modifier')), None)
    if modifier is None:
        modifier = obj.modifiers.new('Forest Turbo | Geometry Instances', 'NODES')
        modifier['forest_turbo_modifier'] = 1
    previous_group, previous_mesh = modifier.node_group, obj.data
    modifier.node_group = group
    if obj.data != mesh:
        obj.data = mesh
    if previous_group and previous_group.get(NODE_MARKER) and previous_group.users == 0:
        bpy.data.node_groups.remove(previous_group)
    if previous_mesh and previous_mesh != mesh and previous_mesh.users == 0:
        bpy.data.meshes.remove(previous_mesh)

    from mathutils import Matrix
    obj.matrix_world = Matrix.Identity(4)
    obj['ft_instances'] = len(points)
    obj['ft_source_collection'] = source_collection.name
    obj['ft_lod_enabled'] = bool(proxy_collection is not None)
    obj['ft_temporally_fixed_lod'] = bool(fixed_lod_flags is not None)
    obj['ft_temporal_culling'] = bool(segment_masks is not None)
    obj['ft_temporal_segment_span'] = int(segment_span)
    obj['ft_animation_range'] = (
        '%d-%d' % (scene.frame_start, scene.frame_end)
        if settings.ft_animation_enabled else 'single-shot')
    if counts:
        obj['ft_cull_outside'] = counts['outside']
        obj['ft_cull_tiny'] = counts['tiny']
        obj['ft_cull_distant'] = counts['distant']
    return obj


EEVEE_KEYS = (
    'taa_render_samples', 'taa_samples', 'use_gtao', 'use_ssr',
    'use_ssr_refraction', 'use_bloom', 'use_motion_blur', 'use_shadows',
    'use_soft_shadows', 'use_volumetric_lights',
    'use_volumetric_shadows', 'volumetric_samples',
    'shadow_cube_size', 'shadow_cascade_size',
    'use_overscan', 'use_shadow_high_bitdepth',
)
RENDER_KEYS = ('resolution_percentage', 'use_simplify',
               'simplify_subdivision_render', 'use_persistent_data',
               'use_high_quality_normals')


def _snapshot(scene):
    # Blender/Bforartists 3.5 controls shadow casting on individual Lights.
    # SceneEEVEE.use_shadows is not guaranteed to exist in this version.
    lights = {}
    for obj in scene.objects:
        if obj.type == 'LIGHT' and obj.data.name not in lights:
            data = obj.data
            lights[data.name] = {key: bool(getattr(data, key)) for key in
                                 ('use_shadow', 'use_contact_shadow')
                                 if hasattr(data, key)}
    return {
        'render_engine': scene.render.engine,
        'eevee': {k: getattr(scene.eevee, k) for k in EEVEE_KEYS
                  if hasattr(scene.eevee, k)},
        'render': {k: getattr(scene.render, k) for k in RENDER_KEYS
                   if hasattr(scene.render, k)},
        'lights': lights,
    }


def _apply_light_shadows(scene, stored, disable=False):
    seen = set()
    for obj in scene.objects:
        if obj.type != 'LIGHT' or obj.data.name in seen:
            continue
        data = obj.data
        seen.add(data.name)
        if disable:
            values = {'use_shadow': False, 'use_contact_shadow': False}
        else:
            values = stored.get(data.name, {})
        for key, value in values.items():
            if hasattr(data, key):
                try:
                    setattr(data, key, value)
                except (AttributeError, RuntimeError) as exc:
                    print('[Forest Turbo] Cannot change %s.%s: %s' %
                          (data.name, key, exc))


def _apply_values(target, changes):
    for key, value in changes.items():
        if hasattr(target, key):
            setattr(target, key, value)


def _profile(scene, mode):
    if mode == "animation":
        # Keep full pixel resolution to avoid spatial flicker from upscaling.
        # Shadow disabling is a deliberate quality trade-off.
        eve = dict(
            taa_render_samples=24, taa_samples=8, use_gtao=False,
            use_ssr=False, use_ssr_refraction=False, use_bloom=False,
            use_motion_blur=False, use_shadows=False,
            use_soft_shadows=False, use_volumetric_lights=False,
            use_volumetric_shadows=False, volumetric_samples=16,
            shadow_cube_size='256', shadow_cascade_size='512',
            use_overscan=False, use_shadow_high_bitdepth=False,
        )
        render = dict(resolution_percentage=100,
                      use_simplify=True, simplify_subdivision_render=0,
                      use_persistent_data=True, use_high_quality_normals=False)
    elif mode == "super":
        eve = dict(
            taa_render_samples=8, taa_samples=4, use_gtao=False,
            use_ssr=False, use_ssr_refraction=False, use_bloom=False,
            use_motion_blur=False, use_shadows=False,
            use_soft_shadows=False, use_volumetric_lights=False,
            use_volumetric_shadows=False, volumetric_samples=16,
            shadow_cube_size="128", shadow_cascade_size="256",
            use_overscan=False, use_shadow_high_bitdepth=False,
        )
        render = dict(resolution_percentage=50,
                      use_simplify=True, simplify_subdivision_render=0)
    elif mode == "fast":
        eve = dict(
            taa_render_samples=16, taa_samples=8, use_gtao=False,
            use_ssr=False, use_ssr_refraction=False, use_bloom=False,
            use_motion_blur=False, use_shadows=False,
            use_soft_shadows=False, use_volumetric_lights=False,
            use_volumetric_shadows=False, volumetric_samples=16,
            shadow_cube_size='128', shadow_cascade_size='256',
            use_overscan=False, use_shadow_high_bitdepth=False,
        )
        render = dict(resolution_percentage=70,
                      use_simplify=True, simplify_subdivision_render=0)
    else:
        eve = dict(
            taa_render_samples=32, taa_samples=16, use_gtao=True,
            use_ssr=False, use_ssr_refraction=False, use_bloom=False,
            use_motion_blur=False, use_shadows=True,
            use_soft_shadows=False, use_volumetric_lights=False,
            use_volumetric_shadows=False, volumetric_samples=32,
            shadow_cube_size='256', shadow_cascade_size='512',
            use_overscan=False, use_shadow_high_bitdepth=False,
        )
        render = dict(resolution_percentage=100,
                      use_simplify=True, simplify_subdivision_render=1)
    # Save the original profile once. When upgrading from v1, supplement newly
    # tracked keys BEFORE changing them, without overwriting existing backup.
    if BACKUP_KEY not in scene:
        scene[BACKUP_KEY] = json.dumps(_snapshot(scene))
    else:
        backup = json.loads(scene[BACKUP_KEY])
        current = _snapshot(scene)
        changed = False
        for section in ('eevee', 'render', 'lights'):
            backup.setdefault(section, {})
            for key, value in current[section].items():
                if key not in backup[section]:
                    backup[section][key] = value
                    changed = True
        if changed:
            scene[BACKUP_KEY] = json.dumps(backup)
    scene.render.engine = 'BLENDER_EEVEE'  # 3.5.x EEVEE, not EEVEE Next
    _apply_values(scene.eevee, eve)
    _apply_values(scene.render, render)
    snapshot = json.loads(scene[BACKUP_KEY])
    _apply_light_shadows(scene, snapshot.get('lights', {}),
                         disable=mode != 'balanced')


def _forest_source_materials(collection):
    """Unique materials actually assigned to source tree object slots."""
    if collection is None:
        return []
    found = {}
    for obj in collection.objects:
        if obj.type != 'MESH':
            continue
        for slot in obj.material_slots:
            material = slot.material
            if material is not None:
                found[material.name] = material
    return [found[name] for name in sorted(found)]


def _apply_foliage_alpha_clip(scene, source_collection, threshold):
    """Optional EEVEE 3.5 alpha-sorting reduction, with persistent rollback.

    Intentional shared-material change: other scenes/objects using the same
    datablock are affected until restore. Never touches nodes or mesh geometry.
    Only BLEND is converted; OPAQUE, CLIP and HASHED are untouched.
    """
    if not 0.0 <= threshold <= 1.0:
        raise ValueError('Alpha threshold must be between 0 and 1')
    backups = json.loads(scene[MATERIAL_BACKUP_KEY]) if MATERIAL_BACKUP_KEY in scene else {}
    modified = 0
    for material in _forest_source_materials(source_collection):
        if not hasattr(material, 'blend_method') or material.blend_method != 'BLEND':
            continue
        if material.name not in backups:
            backups[material.name] = {
                'blend_method': material.blend_method,
                'alpha_threshold': getattr(material, 'alpha_threshold', 0.5),
            }
        # Write backup BEFORE making changes, so partial failures are reversible.
        scene[MATERIAL_BACKUP_KEY] = json.dumps(backups)
        material.blend_method = 'CLIP'
        if hasattr(material, 'alpha_threshold'):
            material.alpha_threshold = threshold
        modified += 1
    return modified


def _restore_foliage_materials(scene, material_lookup):
    """Return (restored, missing), preserving missing entries for later recovery."""
    if MATERIAL_BACKUP_KEY not in scene:
        return 0, []
    backups = json.loads(scene[MATERIAL_BACKUP_KEY])
    missing = []
    restored = 0
    for name, state in list(backups.items()):
        material = material_lookup.get(name)
        if material is None:
            missing.append(name)
            continue
        try:
            if hasattr(material, 'blend_method'):
                material.blend_method = state['blend_method']
            if hasattr(material, 'alpha_threshold'):
                material.alpha_threshold = float(state['alpha_threshold'])
        except (AttributeError, RuntimeError, TypeError, ValueError):
            missing.append(name)
            continue
        restored += 1
        del backups[name]
    if backups:
        scene[MATERIAL_BACKUP_KEY] = json.dumps(backups)
    else:
        del scene[MATERIAL_BACKUP_KEY]
    return restored, missing


class FT_OT_FoliageClip(bpy.types.Operator):
    bl_idname = 'forest_turbo.foliage_alpha_clip'
    bl_label = 'Foliage: Alpha Blend -> Clip'
    bl_description = 'Opt-in: use alpha clip for tree BLEND materials. Quality changes; affects shared material users. Reversible'
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        settings = context.scene.forest_turbo
        if settings.ft_sources is None:
            self.report({'ERROR'}, 'Choose a Tree Source Collection first')
            return {'CANCELLED'}
        try:
            count = _apply_foliage_alpha_clip(
                context.scene, settings.ft_sources, settings.ft_alpha_clip_threshold)
        except Exception as exc:
            self.report({'ERROR'}, 'Alpha conversion failed, use Restore Foliage: %s' % exc)
            return {'CANCELLED'}
        self.report({'INFO'}, 'Converted %d BLEND materials to CLIP (shared materials affected)' % count)
        return {'FINISHED'}


class FT_OT_FoliageRestore(bpy.types.Operator):
    bl_idname = 'forest_turbo.foliage_restore'
    bl_label = 'Restore Foliage Materials'
    bl_description = 'Restore tree material blend settings from the persistent backup'
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        try:
            restored, missing = _restore_foliage_materials(
                context.scene, bpy.data.materials)
        except Exception as exc:
            self.report({'ERROR'}, 'Cannot restore foliage: %s' % exc)
            return {'CANCELLED'}
        if missing:
            self.report({'WARNING'}, '%d restored, %d missing materials; backup retained' %
                        (restored, len(missing)))
        else:
            self.report({'INFO'}, 'Restored %d foliage materials' % restored)
        return {'FINISHED'}


VIEWPORT_SHADE_KEYS = ('type', 'light', 'color_type', 'show_shadows',
                       'show_cavity', 'show_specular_highlight')
VIEWPORT_OVERLAY_KEYS = ('show_overlays',)


def _viewport_snapshot(space):
    """JSON serializable view settings, not mesh/render engine settings."""
    return {
        'shading': {key: getattr(space.shading, key) for key in VIEWPORT_SHADE_KEYS
                    if hasattr(space.shading, key)},
        'overlay': {key: getattr(space.overlay, key) for key in VIEWPORT_OVERLAY_KEYS
                    if hasattr(space.overlay, key)},
    }


def _viewport_apply(space, snapshot):
    # Set the shading type first so all remaining properties refer to its mode.
    _apply_values(space.shading, snapshot.get('shading', {}))
    _apply_values(space.overlay, snapshot.get('overlay', {}))


def _viewport_key(screen, area):
    if screen is None or area is None or area.type != 'VIEW_3D':
        raise ValueError('Run from a 3D View sidebar')
    for index, candidate in enumerate(screen.areas):
        if candidate.as_pointer() == area.as_pointer():
            return '%s|%d' % (screen.name, index)
    raise ValueError('3D View not found in current Screen')


def _viewport_enable(scene, screen, area, hide_overlays=True, preview_samples=4):
    """Preserve ALL editor-specific view settings in .blend for restoration.

    The area is identified by its screen/index; changing Blender workspaces or
    rearranging areas after enabling requires restoring/re-enabling the profile.
    """
    key = _viewport_key(screen, area)
    space = area.spaces.active
    if space.type != 'VIEW_3D':
        raise ValueError('Active space is not a 3D View')
    backup = (json.loads(scene[VIEWPORT_BACKUP_KEY])
              if VIEWPORT_BACKUP_KEY in scene else {'areas': {}})
    backup.setdefault('areas', {})
    if 'taa_samples' not in backup and hasattr(scene.eevee, 'taa_samples'):
        backup['taa_samples'] = scene.eevee.taa_samples
    if key not in backup['areas']:
        backup['areas'][key] = _viewport_snapshot(space)
    scene[VIEWPORT_BACKUP_KEY] = json.dumps(backup)
    _viewport_apply(space, {
        'shading': {'type': 'SOLID', 'light': 'STUDIO',
                    'color_type': 'MATERIAL', 'show_shadows': False,
                    'show_cavity': False, 'show_specular_highlight': False},
        'overlay': {'show_overlays': False if hide_overlays else
                    space.overlay.show_overlays},
    })
    if hasattr(scene.eevee, 'taa_samples'):
        scene.eevee.taa_samples = preview_samples
    return key


def _viewport_restore(scene, screens):
    """Restore editor settings; leave unresolved backups for recovery.

    Also restores original Eevee viewport TAA (never F12 samples).
    """
    if VIEWPORT_BACKUP_KEY not in scene:
        return 0, []
    backup = json.loads(scene[VIEWPORT_BACKUP_KEY])
    remaining = {}
    restored = 0
    for key, snapshot in backup.get('areas', {}).items():
        try:
            screen_name, index_text = key.rsplit('|', 1)
            index = int(index_text)
            screen = next(s for s in screens if s.name == screen_name)
            area = screen.areas[index]
            if area.type != 'VIEW_3D' or area.spaces.active.type != 'VIEW_3D':
                raise ValueError('Screen layout changed')
            _viewport_apply(area.spaces.active, snapshot)
            restored += 1
        except (StopIteration, IndexError, ValueError, AttributeError,
                TypeError, RuntimeError) as exc:
            remaining[key] = snapshot
            print('[Forest Turbo] Could not restore viewport %s: %s' %
                  (key, exc))
    if 'taa_samples' in backup and hasattr(scene.eevee, 'taa_samples'):
        scene.eevee.taa_samples = backup['taa_samples']
    if remaining:
        backup['areas'] = remaining
        scene[VIEWPORT_BACKUP_KEY] = json.dumps(backup)
    else:
        del scene[VIEWPORT_BACKUP_KEY]
    return restored, sorted(remaining)


class FT_OT_ViewportTurbo(bpy.types.Operator):
    bl_idname = 'forest_turbo.viewport_turbo'
    bl_label = 'Enable Viewport Turbo'
    bl_description = 'Switch 3D View to light SOLID shading; lower viewport samples only; no F12 render change'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return bool(context.area and context.area.type == 'VIEW_3D')

    def execute(self, context):
        try:
            _viewport_enable(
                context.scene, context.screen, context.area,
                hide_overlays=context.scene.forest_turbo.ft_viewport_hide_overlays,
                preview_samples=context.scene.forest_turbo.ft_viewport_samples)
        except Exception as exc:
            self.report({'ERROR'}, 'Viewport Turbo failed: %s' % exc)
            return {'CANCELLED'}
        self.report({'INFO'}, 'Viewport Turbo on: F12 rendering remains unchanged')
        return {'FINISHED'}


class FT_OT_ViewportRestore(bpy.types.Operator):
    bl_idname = 'forest_turbo.viewport_restore'
    bl_label = 'Restore 3D Views'
    bl_description = 'Restore original 3D View shading, overlays and Eevee viewport samples'
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        try:
            count, missing = _viewport_restore(context.scene, bpy.data.screens)
        except Exception as exc:
            self.report({'ERROR'}, 'Cannot restore 3D Views: %s' % exc)
            return {'CANCELLED'}
        if missing:
            self.report({'WARNING'}, '%d restored, %d views need manual recovery' %
                        (count, len(missing)))
        else:
            self.report({'INFO'}, '%d view(s) restored' % count)
        return {'FINISHED'}


def _segment_usage(masks, segments=16):
    """Count potential visible instances per animation segment (not FPS)."""
    return [sum(1 for mask in masks if mask & (1 << index))
            for index in range(segments)]


def _scene_diagnostic_text(scene, settings):
    """Only factual mesh counts and transparent *estimates*, not timing claims."""
    output = settings.ft_output
    if output is None or not output.get(FOREST_MARKER) or output.type != 'MESH':
        raise ValueError('Generate the forest first')
    n = len(output.data.vertices)
    source = settings.ft_sources
    high = [obj for obj in source.objects if obj.type == 'MESH'] if source else []
    proxy_source = settings.ft_lod_collection
    low = ([obj for obj in proxy_source.objects if obj.type == 'MESH']
           if proxy_source is not None else [])
    avg_high = (sum(len(obj.data.polygons) for obj in high) / len(high)
                if high else 0)
    avg_low = (sum(len(obj.data.polygons) for obj in low) / len(low)
               if low else avg_high)
    lod_attr = output.data.attributes.get('ft_lod_far')
    far = (sum(1 for row in lod_attr.data if row.value)
           if lod_attr is not None else 0)
    near = n - far
    estimated_faces = int(near * avg_high + far * avg_low)
    ids = output.data.attributes.get('ft_tree_id')
    stride = max(1, settings.ft_preview_stride)
    viewport_points = (sum(1 for row in ids.data if row.value % stride == 0)
                       if ids is not None else (n + stride - 1) // stride)
    masks = output.data.attributes.get('ft_chunk_mask')
    segments = (_segment_usage([row.value for row in masks.data])
                if masks is not None else None)
    materials = _forest_source_materials(source)
    blend = sum(1 for mat in materials
                if getattr(mat, 'blend_method', None) == 'BLEND')
    source_modifiers = sum(len(obj.modifiers) for obj in high)
    lines = [
        'FOREST TURBO — DIAGNOSTICS (snapshot, not a measured benchmark)',
        'Scene: %s | Frame range: %d–%d' % (
            scene.name, scene.frame_start, scene.frame_end),
        'Stored tree positions: %d' % n,
        '3D View visible point budget (stable IDs): %d / %d (stride %d)' %
        (viewport_points, n, stride),
        'Source species: %d | Distinct shared materials: %d' %
        (len(high), len(materials)),
        'Estimated raw-source faces / tree: %.1f' % avg_high,
        'Estimated low-LOD faces / tree: %.1f' % avg_low,
        'Near high-LOD point count: %d | Low-LOD point count: %d' %
        (near, far),
        'APPROXIMATE face-instance count / final frame: %d' % estimated_faces,
        'Source modifier stacks: %d (may affect real evaluated geometry)' %
        source_modifiers,
        'Alpha Blend source materials: %d (possible transparency bottleneck)' %
        blend,
        'Viewport proxy-only: %s' %
        bool(output.get('ft_lod_enabled') and settings.ft_viewport_proxy_only),
        'Final EEVEE samples: %s | Viewport EEVEE samples: %s' %
        (getattr(scene.eevee, 'taa_render_samples', '?'),
         getattr(scene.eevee, 'taa_samples', '?')),
    ]
    if segments is not None:
        used_segments = [number for number in segments if number]
        lines.extend([
            'Temporal masks: ENABLED',
            'Candidates per used segment: min=%d, max=%d, mean=%.1f' %
            (min(used_segments), max(used_segments),
             sum(used_segments) / len(used_segments))
            if used_segments else 'No tree visible in any temporal segment',
            'Potentially visible point counts by segment: %s' % segments,
        ])
    else:
        lines.append('Temporal masks: DISABLED (all retained points used)')
    lines.extend([
        'IMPORTANT: face counts are estimates based on raw source mesh polygons,',
        'not evaluated tris, alpha overdraw, draw calls, VRAM, GPU occupancy,',
        'actual render times, or guaranteed saved frames.',
        'Use the two benchmark scripts for real timing comparisons.',
    ])
    return '\n'.join(lines) + '\n'


class FT_OT_Diagnostics(bpy.types.Operator):
    bl_idname = 'forest_turbo.diagnostics'
    bl_label = 'Analyze Forest Workload'
    bl_description = 'Generate a read-only estimated scene workload report (not a GPU benchmark)'
    bl_options = {'REGISTER'}

    def execute(self, context):
        try:
            content = _scene_diagnostic_text(
                context.scene, context.scene.forest_turbo)
            datablock = bpy.data.texts.get('Forest Turbo | Workload Report')
            if datablock is None:
                datablock = bpy.data.texts.new('Forest Turbo | Workload Report')
            datablock.clear()
            datablock.write(content)
        except Exception as exc:
            self.report({'ERROR'}, 'Cannot analyze forest: %s' % exc)
            return {'CANCELLED'}
        print(content)
        self.report({'INFO'}, 'Workload report written to Text datablock / system console')
        return {'FINISHED'}


def _enable_persistent_only(scene):
    """Reusable final-render cache without lowering F12 image quality.

    Stored in the same profile backup so Restore EEVEE Settings recovers it.
    """
    if scene.render.engine != 'BLENDER_EEVEE':
        raise ValueError('Select the legacy BLENDER_EEVEE engine first')
    if not hasattr(scene.render, 'use_persistent_data'):
        raise ValueError('The current Blender API has no Persistent Data option')
    if BACKUP_KEY not in scene:
        scene[BACKUP_KEY] = json.dumps(_snapshot(scene))
    else:
        backup = json.loads(scene[BACKUP_KEY])
        render_backup = backup.setdefault('render', {})
        if 'use_persistent_data' not in render_backup:
            render_backup['use_persistent_data'] = scene.render.use_persistent_data
            scene[BACKUP_KEY] = json.dumps(backup)
    scene.render.use_persistent_data = True


class FT_OT_PersistentOnly(bpy.types.Operator):
    bl_idname = 'forest_turbo.persistent_only'
    bl_label = 'Enable Persistent Cache Only'
    bl_description = 'Keep EEVEE render data between animation frames without altering resolution, samples, lights or materials; may use more memory'
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        try:
            _enable_persistent_only(context.scene)
        except Exception as exc:
            self.report({'ERROR'}, 'Cannot enable persistent cache: %s' % exc)
            return {'CANCELLED'}
        self.report({'INFO'}, 'Persistent render data enabled; samples/lights unchanged. Monitor RAM/VRAM')
        return {'FINISHED'}


class FT_OT_Generate(bpy.types.Operator):
    bl_idname = 'forest_turbo.generate'
    bl_label = 'Generate / Update Forest'
    bl_description = 'Build shared instanced forest and optional decimated distant LOD'
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        t0 = time.perf_counter()
        s = context.scene.forest_turbo
        scene = context.scene
        terrain, sources = s.ft_terrain, s.ft_sources
        if not _eligible_mesh(terrain):
            self.report({'ERROR'}, 'Choose a mesh terrain first')
            return {'CANCELLED'}
        if sources is None or len(sources.objects) < 1:
            self.report({'ERROR'}, 'Choose a collection containing at least one tree mesh')
            return {'CANCELLED'}
        if len(sources.children) > 0 or any(o.type != 'MESH' for o in sources.objects):
            self.report({'ERROR'}, 'Tree collection: direct mesh objects only, no nested collections')
            return {'CANCELLED'}
        if terrain in sources.objects or (s.ft_output and s.ft_output in sources.objects):
            self.report({'ERROR'}, 'Terrain/output cannot also be a source tree')
            return {'CANCELLED'}
        if s.ft_scale_min > s.ft_scale_max:
            self.report({'ERROR'}, 'Minimum scale exceeds maximum scale')
            return {'CANCELLED'}
        need_camera = (s.ft_camera_cull or s.ft_min_pixels_enabled or
                       s.ft_render_distance_enabled or s.ft_lod_enabled)
        if need_camera and scene.camera is None:
            self.report({'ERROR'}, 'Assign an active camera for LOD/culling, or disable these options')
            return {'CANCELLED'}
        if (s.ft_camera_cull or s.ft_min_pixels_enabled) and scene.camera.data.type not in {'PERSP', 'ORTHO'}:
            self.report({'ERROR'}, 'Culling supports perspective and orthographic cameras only')
            return {'CANCELLED'}

        new_proxy = None
        old_proxy = s.ft_lod_collection
        # Already-low-poly trees gain little from an extra LOD render branch.
        lod_worthwhile = (s.ft_lod_enabled and
                         any(len(obj.data.polygons) > 250 for obj in sources.objects))
        try:
            points = _sample_points(s, terrain, context.evaluated_depsgraph_get())
            if not points:
                raise ValueError('No trees placed: reduce spacing or slope constraint')
            before = len(points)
            counts = dict(outside=0, tiny=0, distant=0)
            point_ids = list(range(len(points)))
            fixed_flags = None
            segment_masks = None
            segment_span = 0
            if s.ft_animation_enabled:
                need_pruning = (s.ft_camera_cull or s.ft_min_pixels_enabled or
                                s.ft_render_distance_enabled)
                if need_pruning or lod_worthwhile:
                    if need_pruning:
                        allowed, reason = _animation_culling_policy(
                            scene, allow_shadow_culling=s.ft_allow_shadow_culling)
                        if not allowed:
                            need_pruning = False
                            self.report({'WARNING'}, 'Camera pruning skipped: %s' % reason)
                    use_segments = (s.ft_animation_segmented and need_pruning and
                                    s.ft_animation_step == 1)
                    points, point_ids, fixed_flags, counts, sampled, segment_masks, segment_span = _animation_plan(
                        scene, points, sources, s, need_pruning, use_segments,
                        compute_lod=lod_worthwhile)
                    print('[Forest Turbo] Animation inspected %d frames; %d preserved trees' %
                          (sampled, len(points)))
                # No camera-path walk is needed when all points stay visible
                # and no expensive geometry needs LOD classification.
            elif s.ft_camera_cull or s.ft_min_pixels_enabled or s.ft_render_distance_enabled:
                point_ids, counts = _camera_cull(
                    scene, points, sources, s, return_indices=True)
                points = [points[index] for index in point_ids]
            if lod_worthwhile:
                new_proxy = _build_proxy_collection(context, sources, s)
            result = _create_or_update_forest(context, points, sources, s, new_proxy,
                                              counts, point_ids,
                                              fixed_flags if lod_worthwhile else None,
                                              segment_masks, segment_span)
            s.ft_lod_collection = new_proxy
            if old_proxy and old_proxy != new_proxy:
                _cleanup_proxy_collection(old_proxy)
        except Exception as exc:
            if new_proxy is not None and new_proxy != s.ft_lod_collection:
                _cleanup_proxy_collection(new_proxy)
            self.report({'ERROR'}, 'Forest generation failed: %s' % exc)
            return {'CANCELLED'}

        seconds = time.perf_counter() - t0
        self.report({'INFO'}, 'Forest: %d / %d trees, %d pruned; generated in %.2fs' %
                    (len(points), before, before - len(points), seconds))
        if s.ft_lod_enabled and not lod_worthwhile:
            self.report({'INFO'}, 'LOD skipped: original trees are already low-poly')
        print('[Forest Turbo] %d trees; %d pruned; LOD=%s; %.3f seconds' %
              (len(points), before - len(points), bool(new_proxy), seconds))
        return {'FINISHED'}


class FT_OT_ProfileSuper(bpy.types.Operator):
    bl_idname = 'forest_turbo.profile_super'
    bl_label = 'SUPER TURBO EEVEE'
    bl_description = '50% image width/height (25% pixel count), 8 samples, no shadows/AO/SSR'
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        _profile(context.scene, 'super')
        self.report({'INFO'}, 'SUPER TURBO enabled (50% resolution, 8 samples); original settings saved')
        return {'FINISHED'}


class FT_OT_OptimizeShot(bpy.types.Operator):
    bl_idname = 'forest_turbo.optimize_shot'
    bl_label = 'Optimize Current Camera Shot'
    bl_description = 'Prune invisible/tiny trees for active camera and apply SUPER TURBO preset'
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        s = context.scene.forest_turbo
        if s.ft_animation_enabled:
            self.report({'ERROR'}, 'Use Optimize Animation, not static shot, while animation mode is on')
            return {'CANCELLED'}
        if context.scene.camera is None:
            self.report({'ERROR'}, 'A camera is required')
            return {'CANCELLED'}
        old_cull, old_pixels = s.ft_camera_cull, s.ft_min_pixels_enabled
        s.ft_camera_cull = True
        s.ft_min_pixels_enabled = True
        result = bpy.ops.forest_turbo.generate()
        if 'FINISHED' not in result:
            s.ft_camera_cull = old_cull
            s.ft_min_pixels_enabled = old_pixels
            return {'CANCELLED'}
        _profile(context.scene, 'super')
        self.report({'INFO'}, 'Current camera optimized; regenerate if camera moves')
        return {'FINISHED'}


class FT_OT_OptimizeAnimation(bpy.types.Operator):
    bl_idname = 'forest_turbo.optimize_animation'
    bl_label = 'Optimize Entire Animation'
    bl_description = 'Conservative camera-path union; fixed LOD; optional faster EEVEE preset'
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        scene = context.scene
        settings = scene.forest_turbo
        if scene.camera is None:
            self.report({'ERROR'}, 'Assign a camera before optimizing animation')
            return {'CANCELLED'}
        previous = (settings.ft_animation_enabled, settings.ft_camera_cull)
        settings.ft_animation_enabled = True
        settings.ft_camera_cull = True
        try:
            result = bpy.ops.forest_turbo.generate()
            if 'FINISHED' not in result:
                settings.ft_animation_enabled, settings.ft_camera_cull = previous
                return {'CANCELLED'}
            if settings.ft_auto_animation_profile:
                _profile(scene, 'animation')
        except Exception as exc:
            settings.ft_animation_enabled, settings.ft_camera_cull = previous
            self.report({'ERROR'}, 'Animation optimization failed: %s' % exc)
            return {'CANCELLED'}
        self.report({'INFO'}, 'Whole animation optimized with fixed LOD; rerun after editing camera path')
        return {'FINISHED'}


class FT_OT_RestoreAllTrees(bpy.types.Operator):
    bl_idname = 'forest_turbo.restore_all_trees'
    bl_label = 'Regenerate All Trees'
    bl_description = 'Remove camera, tiny-tree and render-distance pruning; regenerate full forest'
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        s = context.scene.forest_turbo
        old = (s.ft_camera_cull, s.ft_min_pixels_enabled, s.ft_render_distance_enabled)
        s.ft_camera_cull = False
        s.ft_min_pixels_enabled = False
        s.ft_render_distance_enabled = False
        result = bpy.ops.forest_turbo.generate()
        if 'FINISHED' not in result:
            s.ft_camera_cull, s.ft_min_pixels_enabled, s.ft_render_distance_enabled = old
            return {'CANCELLED'}
        self.report({'INFO'}, 'Full forest regenerated; EEVEE profile unchanged')
        return {'FINISHED'}


class FT_OT_ProfileAnimation(bpy.types.Operator):
    bl_idname = 'forest_turbo.profile_animation'
    bl_label = 'Animation Fast EEVEE'
    bl_description = 'Full resolution, 24 samples; shadows/AO/reflections disabled; restore supported'
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        _profile(context.scene, 'animation')
        self.report({'INFO'}, 'Animation profile applied; original EEVEE settings saved')
        return {'FINISHED'}


class FT_OT_ProfileFast(bpy.types.Operator):
    bl_idname = 'forest_turbo.profile_fast'
    bl_label = 'Turbo EEVEE'
    bl_description = 'Fast EEVEE: no shadows/AO/reflections; 70% resolution, 16 samples'
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        _profile(context.scene, "fast")
        self.report({'INFO'}, 'Turbo EEVEE enabled. Original values saved for Restore.')
        return {'FINISHED'}


class FT_OT_ProfileBalanced(bpy.types.Operator):
    bl_idname = 'forest_turbo.profile_balanced'
    bl_label = 'Balanced EEVEE'
    bl_description = 'Keeps economical shadows and SSAO but turns off expensive effects'
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        _profile(context.scene, "balanced")
        self.report({'INFO'}, 'Balanced EEVEE enabled. Original values saved for Restore.')
        return {'FINISHED'}


class FT_OT_ProfileRestore(bpy.types.Operator):
    bl_idname = 'forest_turbo.profile_restore'
    bl_label = 'Restore EEVEE Settings'
    bl_description = 'Restore settings recorded before the first Forest Turbo EEVEE preset'
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        scene = context.scene
        if BACKUP_KEY not in scene:
            self.report({'WARNING'}, 'No saved EEVEE settings')
            return {'CANCELLED'}
        try:
            backup = json.loads(scene[BACKUP_KEY])
            scene.render.engine = backup['render_engine']
            _apply_values(scene.eevee, backup['eevee'])
            _apply_values(scene.render, backup['render'])
            _apply_light_shadows(scene, backup.get('lights', {}), disable=False)
            del scene[BACKUP_KEY]
        except Exception as exc:
            self.report({'ERROR'}, 'Cannot restore saved settings: %s' % exc)
            return {'CANCELLED'}
        self.report({'INFO'}, 'Original render settings restored')
        return {'FINISHED'}


# Small, self-contained demonstration assets: no downloads or external models.
def _build_tree_mesh(name, trunk_height, crown_height, crown_radius, wood, leaves):
    vertices, faces, face_mats = [], [], []

    def cone(radius_bottom, radius_top, zbottom, ztop, segments, material_index):
        first = len(vertices)
        for z, rad in ((zbottom, radius_bottom), (ztop, radius_top)):
            for i in range(segments):
                phi = math.tau * i / segments
                vertices.append((rad * math.cos(phi), rad * math.sin(phi), z))
        for i in range(segments):
            j = (i + 1) % segments
            faces.append((first + i, first + j,
                          first + segments + j, first + segments + i))
            face_mats.append(material_index)
        faces.append(tuple(first + i for i in range(segments - 1, -1, -1)))
        face_mats.append(material_index)
        faces.append(tuple(first + segments + i for i in range(segments)))
        face_mats.append(material_index)

    cone(0.16, 0.11, 0.0, trunk_height, 7, 0)
    for i in range(3):
        bottom = trunk_height * (0.45 + i * 0.25)
        cone(crown_radius * (1.0 - 0.18 * i), 0.015,
             bottom, bottom + crown_height * 0.72, 9, 1)
    mesh = bpy.data.meshes.new(name + ' Mesh')
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    mesh.materials.append(wood)
    mesh.materials.append(leaves)
    for i, index in enumerate(face_mats):
        mesh.polygons[i].material_index = index
    return mesh


def _material(name, diffuse_rgba):
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = diffuse_rgba
    mat.use_nodes = True
    shader = mat.node_tree.nodes.get('Principled BSDF')
    if shader:
        shader.inputs['Base Color'].default_value = diffuse_rgba
        shader.inputs['Roughness'].default_value = 0.9
    return mat


class FT_OT_Demo(bpy.types.Operator):
    bl_idname = 'forest_turbo.demo'
    bl_label = 'Create Demo Terrain + 3 Trees'
    bl_description = 'Creates a simple mesh terrain and three low-poly sample trees'
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        from mathutils import Euler
        scene = context.scene
        demo = bpy.data.collections.new('Forest Turbo | Demo')
        scene.collection.children.link(demo)
        sources = bpy.data.collections.new('Forest Turbo | Demo Tree Sources')
        demo.children.link(sources)
        resolution = 55
        verts, faces = [], []
        for y in range(resolution + 1):
            for x in range(resolution + 1):
                xx = -100.0 + 200.0 * x / resolution
                yy = -100.0 + 200.0 * y / resolution
                zz = 1.8 * math.sin(xx / 22) * math.cos(yy / 27)
                verts.append((xx, yy, zz))
        for y in range(resolution):
            for x in range(resolution):
                i = y * (resolution + 1) + x
                faces.append((i, i + 1, i + resolution + 2, i + resolution + 1))
        ground_mesh = bpy.data.meshes.new('Forest Turbo | Demo Ground Mesh')
        ground_mesh.from_pydata(verts, [], faces)
        ground_mesh.update()
        ground_mesh.materials.append(_material('Forest Turbo | Earth', (0.13, 0.22, 0.10, 1)))
        ground = bpy.data.objects.new('Forest Turbo | Demo Ground', ground_mesh)
        demo.objects.link(ground)

        wood = _material('Forest Turbo | Wood', (0.19, 0.10, 0.04, 1))
        greens = [(0.035, 0.16, 0.055, 1),
                  (0.08, 0.23, 0.055, 1),
                  (0.035, 0.12, 0.10, 1)]
        for i, col in enumerate(greens):
            leaves = _material('Forest Turbo | Foliage %d' % (i + 1), col)
            mesh = _build_tree_mesh('Demo Tree %d' % (i + 1),
                                    4.2 + i * 0.8, 3.6 + i * 0.4,
                                    1.8 + i * 0.2, wood, leaves)
            tree = bpy.data.objects.new('Forest Turbo | Prototype %d' % (i + 1), mesh)
            sources.objects.link(tree)
            # Keep raw prototypes outside the shot. Collection Info -> Reset Children
            # removes their world placement from the scattered instances.
            tree.location = (250.0 + i * 7.0, 250.0, 0.0)
        if scene.camera is None:
            camera_data = bpy.data.cameras.new('Forest Turbo | Demo Camera')
            camera = bpy.data.objects.new('Forest Turbo | Demo Camera', camera_data)
            demo.objects.link(camera)
            camera.location = (120, -160, 115)
            target = Vector((0, 0, 0))
            direction = target - camera.location
            camera.rotation_euler = direction.to_track_quat('-Z', 'Y').to_euler()
            camera_data.type = 'ORTHO'
            camera_data.ortho_scale = 180.0
            scene.camera = camera
        if not any(o.type == 'LIGHT' for o in scene.objects):
            light = bpy.data.lights.new('Forest Turbo | Sun', 'SUN')
            sun = bpy.data.objects.new('Forest Turbo | Sun', light)
            demo.objects.link(sun)
            sun.rotation_euler = Euler((math.radians(30), math.radians(-20), math.radians(25)))
            light.energy = 2.0
        props = scene.forest_turbo
        props.ft_terrain = ground
        props.ft_sources = sources
        self.report({'INFO'}, 'Demo ready. Click Generate / Update Forest.')
        return {'FINISHED'}


def _update_viewport_stride(self, context):
    """Update just the GN math-node input; don't regenerate all tree points."""
    obj = getattr(self, 'ft_output', None)
    if obj is None or not obj.get(FOREST_MARKER):
        return
    for modifier in obj.modifiers:
        if modifier.type != 'NODES' or not modifier.get('forest_turbo_modifier'):
            continue
        group = modifier.node_group
        if group is not None:
            node = group.nodes.get('FT_VIEWPORT_STRIDE')
            if node is not None and node.bl_idname == 'ShaderNodeMath':
                node.inputs[1].default_value = max(1, self.ft_preview_stride)


class FT_PG_Properties(bpy.types.PropertyGroup):
    ft_terrain: PointerProperty(
        name='Terrain', type=bpy.types.Object,
        description='Mesh surface on which the tree bases are placed',
        poll=lambda self, obj: obj.type == 'MESH')
    ft_sources: PointerProperty(
        name='Tree Source Collection', type=bpy.types.Collection,
        description='One or more mesh tree prototypes with origins at trunk bases')
    ft_output: PointerProperty(name='Generated Forest', type=bpy.types.Object)
    ft_lod_collection: PointerProperty(name='Generated LOD Sources', type=bpy.types.Collection)
    ft_tree_count: IntProperty(name='Trees', default=3000, min=1, max=200000)
    ft_seed: IntProperty(name='Seed', default=42, min=0, max=1000000)
    ft_scale_min: FloatProperty(name='Smallest Scale', default=0.75, min=0.01, max=100.0)
    ft_scale_max: FloatProperty(name='Largest Scale', default=1.30, min=0.01, max=100.0)
    ft_spacing: FloatProperty(name='Min XY Distance', default=1.7, min=0.0,
                              max=100.0, subtype='DISTANCE')
    ft_max_slope: FloatProperty(name='Max Slope (degrees)', default=48.0, min=0.0,
                                max=90.0, description='Maximum terrain slope in degrees')
    ft_preview_stride: IntProperty(name='Preview Every Nth', default=8, min=1, max=100,
                                   update=_update_viewport_stride,
                                   description='LIVE: show every Nth stable-ID tree in viewport, without affecting F12')
    ft_viewport_proxy_only: BoolProperty(
        name='Viewport: Always Use Low LOD', default=True,
        description='Show low-poly instanced tree models in 3D View when LOD proxies exist, without changing F12 rendering')
    ft_viewport_hide_overlays: BoolProperty(
        name='Hide Overlays in Turbo View', default=True,
        description='Toggle overlay visibility while fast Solid shading is active, then restore it')
    ft_viewport_samples: IntProperty(
        name='EEVEE View Samples', default=4, min=1, max=32,
        description='Viewport-only EEVEE samples. Final rendering uses taa_render_samples unchanged')
    ft_alpha_clip_threshold: FloatProperty(
        name='Foliage Clip Threshold', default=0.5,
        min=0.0, max=1.0, subtype='FACTOR',
        description='BLEND -> CLIP material conversion threshold, affects shared material users')
    ft_lod_enabled: BoolProperty(name='Distant LOD', default=True,
                                 description='Render distant trees with automatically decimated proxy meshes')
    ft_lod_distance: FloatProperty(name='Full-detail Distance', default=100.0,
                                   min=1.0, max=100000.0, subtype='DISTANCE')
    ft_lod_ratio: FloatProperty(name='Distant Mesh Ratio', default=0.15,
                                min=0.02, max=0.90, subtype='FACTOR',
                                description='Decimate distant models to this approximate face ratio')
    ft_min_pixels_enabled: BoolProperty(name='Cull Tiny Trees', default=False,
                                        description='Remove trees whose projected bounding sphere is smaller than the threshold; static')
    ft_min_pixel_height: FloatProperty(name='Tiny Threshold (px)', default=3.0,
                                       min=0.1, max=50.0,
                                       description='Minimum projected sphere diameter in image pixels')
    ft_render_distance_enabled: BoolProperty(name='Limit Render Distance', default=False,
                                             description='Hard distance cutoff; can remove distant forest and shadows')
    ft_render_max_distance: FloatProperty(name='Maximum Depth', default=500.0,
                                          min=1.0, max=100000.0, subtype='DISTANCE')
    ft_camera_cull: BoolProperty(name='Camera Path Culling', default=False,
                                 description='Animation: union across all sampled frames; still: current frame only')
    ft_animation_enabled: BoolProperty(name='Animation-safe Mode', default=True,
                                       description='Sample camera path; preserve tree IDs and use fixed LOD for all frames')
    ft_auto_animation_profile: BoolProperty(
        name='Apply Animation Fast EEVEE', default=False,
        description='Opt in to lighting/sample changes; OFF keeps your existing final-render quality for fair geometry benchmarks')
    ft_allow_shadow_culling: BoolProperty(
        name='Allow Shadow-loss Culling', default=False,
        description='Opt in to pruning even with shadow-casting lights: offscreen tree shadows may disappear')
    ft_animation_segmented: BoolProperty(
        name='Temporal Culling (16 Segments)', default=True,
        description='Render only tree instances potentially visible in the current time segment')
    ft_animation_step: IntProperty(name='Sample Every Nth Frame', default=1, min=1, max=200,
                                   description='1 is safest. Larger values may miss trees during fast camera motion')
    ft_animation_lod_guard: FloatProperty(name='LOD Transition Guard', default=10.0,
                                          min=0.0, max=1000.0, subtype='DISTANCE',
                                          description='Keep full detail within this extra radius of LOD threshold')
    ft_cull_margin: FloatProperty(name='Culling Margin', default=0.15, min=0.0, max=2.0,
                                  description='Extra normalized screen margin to retain edge trees and nearby shadows')


class FT_PT_Panel(bpy.types.Panel):
    bl_label = 'Forest Turbo 2 | BFA 3.5.1'
    bl_idname = 'FT_PT_forest_turbo'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Forest Turbo'

    def draw(self, context):
        layout = self.layout
        s = context.scene.forest_turbo
        layout.label(text='Shared instanced tree geometry', icon='OUTLINER_OB_MESH')
        layout.prop(s, 'ft_terrain')
        layout.prop(s, 'ft_sources')
        row = layout.row(align=True)
        row.prop(s, 'ft_tree_count')
        row.prop(s, 'ft_seed')
        row = layout.row(align=True)
        row.prop(s, 'ft_scale_min')
        row.prop(s, 'ft_scale_max')
        row = layout.row(align=True)
        row.prop(s, 'ft_spacing')
        row.prop(s, 'ft_max_slope')
        viewport_box = layout.box()
        viewport_box.label(text='3D View instancing controls', icon='RESTRICT_VIEW_OFF')
        viewport_box.prop(s, 'ft_preview_stride')
        viewport_box.prop(s, 'ft_viewport_proxy_only')
        viewport_box.label(text='Density slider updates live; proxy toggle needs rebuild.')
        viewport_box.prop(s, 'ft_viewport_samples')
        viewport_box.prop(s, 'ft_viewport_hide_overlays')
        viewport_box.operator('forest_turbo.viewport_turbo', icon='SHADING_SOLID')
        viewport_box.operator('forest_turbo.viewport_restore', icon='LOOP_BACK')
        viewport_box.label(text='SOLID Turbo changes only the 3D editor.')
        layout.prop(s, 'ft_animation_enabled')
        if s.ft_animation_enabled:
            row = layout.row(align=True)
            row.prop(s, 'ft_animation_step')
            row.prop(s, 'ft_animation_lod_guard')
            layout.prop(s, 'ft_animation_segmented')
            layout.prop(s, 'ft_allow_shadow_culling')
            layout.prop(s, 'ft_auto_animation_profile')
            if s.ft_animation_step != 1 and s.ft_animation_segmented:
                layout.label(text='Temporal segments require step 1; falling back to whole clip.', icon='INFO')
            if s.ft_animation_step != 1:
                layout.label(text='Warning: frame skipping may miss moving camera views!', icon='ERROR')

        lod_box = layout.box()
        lod_box.label(text='Real final-render acceleration', icon='MOD_DECIM')
        lod_box.prop(s, 'ft_lod_enabled')
        if s.ft_lod_enabled:
            lod_box.prop(s, 'ft_lod_distance')
            lod_box.prop(s, 'ft_lod_ratio')
        lod_box.prop(s, 'ft_camera_cull')
        if s.ft_camera_cull:
            lod_box.prop(s, 'ft_cull_margin')
        lod_box.prop(s, 'ft_min_pixels_enabled')
        if s.ft_min_pixels_enabled:
            lod_box.prop(s, 'ft_min_pixel_height')
        lod_box.prop(s, 'ft_render_distance_enabled')
        if s.ft_render_distance_enabled:
            lod_box.prop(s, 'ft_render_max_distance')
        layout.operator('forest_turbo.generate', icon='PARTICLES')
        if s.ft_output and s.ft_output.get(FOREST_MARKER):
            layout.label(text='Generated: %d trees' % s.ft_output.get('ft_instances', 0), icon='CHECKMARK')
            if s.ft_output.get('ft_temporal_culling'):
                layout.label(text='Temporal Geometry Nodes culling active (16 masks)')
            layout.prop(s, 'ft_output')
            if s.ft_camera_cull or s.ft_min_pixels_enabled or s.ft_render_distance_enabled:
                removed = sum(s.ft_output.get('ft_cull_' + key, 0) for key in ('outside', 'tiny', 'distant'))
                layout.label(text='Pruned at generation: %d' % removed)
        layout.operator('forest_turbo.restore_all_trees', icon='LOOP_BACK')
        layout.operator('forest_turbo.diagnostics', icon='TEXT')

        box = layout.box()
        box.label(text='EEVEE 3.5 profiles (restore available)', icon='RENDER_STILL')
        if s.ft_animation_enabled:
            box.operator('forest_turbo.optimize_animation', icon='CAMERA_DATA')
        else:
            box.operator('forest_turbo.optimize_shot', icon='CAMERA_DATA')
        box.operator('forest_turbo.persistent_only', icon='MEMORY')
        box.operator('forest_turbo.profile_animation', icon='RENDER_ANIMATION')
        box.operator('forest_turbo.profile_super', icon='PLAY')
        row = box.row(align=True)
        row.operator('forest_turbo.profile_fast', icon='PLAY')
        row.operator('forest_turbo.profile_balanced', icon='SHADING_RENDERED')
        box.operator('forest_turbo.profile_restore', icon='LOOP_BACK')
        box.label(text='Animation: full resolution, persistent data on.')
        box.label(text='Persistent data uses more RAM/VRAM; monitor memory.')
        box.label(text='With cast shadows: culling OFF unless opt-in.')
        box.label(text='Motion blur ON: culling disabled for safety.')
        foliage_box = layout.box()
        foliage_box.label(text='Foliage transparency (optional)', icon='MATERIAL')
        foliage_box.prop(s, 'ft_alpha_clip_threshold')
        foliage_box.operator('forest_turbo.foliage_alpha_clip', icon='MODIFIER')
        foliage_box.operator('forest_turbo.foliage_restore', icon='LOOP_BACK')
        foliage_box.label(text='Clip changes silhouettes and shared materials.')
        box.label(text='Animation: 100% size, 24 samples, shadows off.')
        box.label(text='SUPER: 50% size, 8 samples, no shadows.')
        box.label(text='Re-optimize after camera path / frame range changes.')
        if s.ft_animation_enabled:
            box.label(text='Fixed LOD across the whole animation; no mesh popping.')
        layout.separator()
        layout.operator('forest_turbo.demo', icon='MESH_GRID')
        layout.label(text='Full geometry near; simplified LOD far.')
        layout.label(text='Viewport subset only; render uses all KEPT trees.')


CLASSES = (
    FT_PG_Properties, FT_OT_Generate, FT_OT_ProfileSuper, FT_OT_OptimizeShot,
    FT_OT_OptimizeAnimation, FT_OT_RestoreAllTrees, FT_OT_ProfileAnimation,
    FT_OT_FoliageClip, FT_OT_FoliageRestore, FT_OT_ViewportTurbo,
    FT_OT_ViewportRestore, FT_OT_Diagnostics, FT_OT_PersistentOnly,
    FT_OT_ProfileFast,
    FT_OT_ProfileBalanced, FT_OT_ProfileRestore, FT_OT_Demo,
    FT_PT_Panel,
)


def register():
    if bpy.app.version[:2] != (3, 5):
        print('[Forest Turbo] Designed for Bforartists/Blender 3.5.x, got %s' %
              (bpy.app.version_string,))
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.forest_turbo = PointerProperty(type=FT_PG_Properties)


def unregister():
    del bpy.types.Scene.forest_turbo
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)


if __name__ == '__main__':
    register()