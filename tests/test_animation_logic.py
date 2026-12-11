"""Pure Python tests extracted from the real add-on; no bpy runtime assumed."""
import ast
from array import array
import json
import pathlib
import unittest
from types import SimpleNamespace

SOURCE = pathlib.Path(__file__).resolve().parents[1] / 'forest_turbo_bfa351.py'
TREE = ast.parse(SOURCE.read_text(encoding='utf-8'), filename=str(SOURCE))
FUNCS = {node.name: node for node in TREE.body if isinstance(node, ast.FunctionDef)}
selected = [FUNCS[name] for name in (
    '_animation_frames', '_animation_plan',
    '_snapshot', '_apply_light_shadows', '_forest_source_materials',
    '_apply_foliage_alpha_clip', '_restore_foliage_materials',
    '_animation_culling_policy', '_viewport_snapshot', '_viewport_apply',
    '_viewport_key', '_viewport_enable', '_viewport_restore',
    '_apply_values', '_update_viewport_stride', '_segment_usage',
    '_enable_persistent_only', '_write_point_vertices',
    '_write_int_point_attribute')]
ns = {}
exec(compile(ast.Module(body=selected, type_ignores=[]), str(SOURCE), 'exec'), ns)


class Vec:
    def __init__(self, x):
        self.x = x
    def __sub__(self, other):
        return Vec(self.x - other.x)
    @property
    def length(self):
        return abs(self.x)
    def __iter__(self):
        yield self.x


class Scene:
    def __init__(self):
        self.frame_start = 1
        self.frame_end = 3
        self.frame_current = 42
        self.frame_subframe = 0.25
        self.camera = SimpleNamespace(
            matrix_world=SimpleNamespace(translation=Vec(0.0)),
            data=SimpleNamespace(type='PERSP'))
    def frame_set(self, frame, subframe=0.0):
        self.frame_current = frame
        self.frame_subframe = subframe
        self.camera.matrix_world.translation = Vec(10.0 * frame)


class AnimationTests(unittest.TestCase):
    def setUp(self):
        self.scene = Scene()
        self.points = [Vec(10.0), Vec(100.0), Vec(300.0)]
        self.settings = SimpleNamespace(
            ft_animation_step=1, ft_scale_max=1.0,
            ft_lod_distance=50.0, ft_animation_lod_guard=10.0)
        ns['_max_tree_radius'] = lambda *_: 5.0

    def test_end_frame_always_included(self):
        self.assertEqual(ns['_animation_frames'](1, 10, 4), [1, 5, 9, 10])
        self.assertEqual(ns['_animation_frames'](1, 10, 3), [1, 4, 7, 10])
        self.assertEqual(ns['_animation_frames'](4, 4, 1), [4])
        with self.assertRaises(ValueError):
            ns['_animation_frames'](5, 4, 1)

    def test_union_and_fixed_lod(self):
        def camera_cull(scene, points, *_, **kwargs):
            idx = scene.frame_current - 1
            self.assertTrue(kwargs.get('return_indices'))
            return [idx], {}
        ns['_camera_cull'] = camera_cull
        points, ids, flags, counts, frames, masks, span = ns['_animation_plan'](
            self.scene, self.points, None, self.settings, True)
        self.assertEqual([p.x for p in points], [10, 100, 300])
        self.assertEqual(ids, [0, 1, 2])
        self.assertEqual(flags, [False, True, True])
        self.assertEqual(frames, 3)
        self.assertIsNone(masks)
        self.assertEqual(span, 0)
        self.assertEqual(counts['outside'], 0)
        self.assertEqual(self.scene.frame_current, 42)
        self.assertEqual(self.scene.frame_subframe, 0.25)

    def test_pruning_is_union_not_intersection(self):
        ns['_camera_cull'] = lambda sc, pts, *_, **kwargs: (
            [0] if sc.frame_current == 1 else [], {})
        _, ids, flags, counts, _, _, _ = ns['_animation_plan'](
            self.scene, self.points, None, self.settings, True)
        self.assertEqual(ids, [0])
        self.assertEqual(counts['outside'], 2)
        self.assertEqual(flags, [False])

    def test_restores_frame_when_culling_fails(self):
        def fail(*_, **kwargs):
            raise RuntimeError('simulated Bforartists evaluation failure')
        ns['_camera_cull'] = fail
        with self.assertRaisesRegex(RuntimeError, 'simulated'):
            ns['_animation_plan'](self.scene, self.points, None, self.settings, True)
        self.assertEqual((self.scene.frame_current, self.scene.frame_subframe), (42, 0.25))

    def test_guard_does_not_prune_when_disabled(self):
        ns['_camera_cull'] = lambda *_: self.fail('unexpected camera cull')
        _, ids, flags, _, _, _, _ = ns['_animation_plan'](
            self.scene, self.points, None, self.settings, False)
        self.assertEqual(ids, [0, 1, 2])
        self.assertEqual(flags, [False, True, True])

    def test_temporal_segment_masks_track_each_frame(self):
        def camera_cull(scene, points, *_, **kwargs):
            return [scene.frame_current - 1], {}
        ns['_camera_cull'] = camera_cull
        _, ids, _, _, _, masks, span = ns['_animation_plan'](
            self.scene, self.points, None, self.settings, True, segmented=True)
        self.assertEqual(ids, [0, 1, 2])
        self.assertEqual(masks, [1, 2, 4])
        self.assertEqual(span, 1)

    def test_temporal_mask_fits_exactly_sixteen_bits(self):
        self.scene.frame_end = 250
        ns['_camera_cull'] = lambda sc, pts, *_, **kwargs: ([0], {})
        _, ids, _, _, _, masks, span = ns['_animation_plan'](
            self.scene, self.points, None, self.settings, True, segmented=True)
        self.assertEqual(ids, [0])
        self.assertEqual(span, 16)
        self.assertEqual(masks, [65535])  # 16 segment bits set

    def test_temporal_step_must_be_one(self):
        self.settings.ft_animation_step = 2
        with self.assertRaisesRegex(ValueError, 'frame step 1'):
            ns['_animation_plan'](
                self.scene, self.points, None, self.settings, True, segmented=True)

    def test_anti_hang_limit(self):
        self.scene.frame_end = 200000
        with self.assertRaisesRegex(ValueError, '12M'):
            ns['_animation_plan'](self.scene, self.points * 30, None,
                                  self.settings, True)

    def test_eevee_35_light_shadow_backup_and_restore(self):
        data = SimpleNamespace(
            name='SunShared', use_shadow=True, use_contact_shadow=True)
        light = SimpleNamespace(type='LIGHT', data=data)
        scene = SimpleNamespace(
            objects=[light, light], render=SimpleNamespace(engine='BLENDER_EEVEE'),
            eevee=SimpleNamespace(taa_render_samples=64))
        ns['EEVEE_KEYS'] = ('taa_render_samples',)
        ns['RENDER_KEYS'] = ('resolution_percentage',)
        snapshot = ns['_snapshot'](scene)
        self.assertEqual(snapshot['lights']['SunShared'],
                         {'use_shadow': True, 'use_contact_shadow': True})
        ns['_apply_light_shadows'](scene, snapshot['lights'], disable=True)
        self.assertFalse(data.use_shadow)
        self.assertFalse(data.use_contact_shadow)
        ns['_apply_light_shadows'](scene, snapshot['lights'], disable=False)
        self.assertTrue(data.use_shadow)
        self.assertTrue(data.use_contact_shadow)

    def test_reversible_alpha_clip_on_source_materials(self):
        transparent = SimpleNamespace(
            name='FoliageBLEND', blend_method='BLEND', alpha_threshold=0.25)
        opaque = SimpleNamespace(
            name='TrunkOPAQUE', blend_method='OPAQUE', alpha_threshold=0.8)
        collection = SimpleNamespace(objects=[
            SimpleNamespace(type='MESH', material_slots=[
                SimpleNamespace(material=transparent),
                SimpleNamespace(material=opaque)]),
            SimpleNamespace(type='MESH', material_slots=[
                SimpleNamespace(material=transparent)])])
        scene = {}
        ns['MATERIAL_BACKUP_KEY'] = '_fake_foliage_backup'
        ns['json'] = json
        self.assertEqual(ns['_apply_foliage_alpha_clip'](
            scene, collection, 0.62), 1)
        self.assertEqual(transparent.blend_method, 'CLIP')
        self.assertEqual(transparent.alpha_threshold, 0.62)
        self.assertEqual(opaque.blend_method, 'OPAQUE')
        backup = json.loads(scene['_fake_foliage_backup'])
        self.assertEqual(backup['FoliageBLEND']['blend_method'], 'BLEND')
        # Converting twice must not overwrite original values.
        self.assertEqual(ns['_apply_foliage_alpha_clip'](
            scene, collection, 0.3), 0)
        restored, missing = ns['_restore_foliage_materials'](
            scene, {'FoliageBLEND': transparent})
        self.assertEqual((restored, missing), (1, []))
        self.assertEqual(transparent.blend_method, 'BLEND')
        self.assertEqual(transparent.alpha_threshold, 0.25)
        self.assertNotIn('_fake_foliage_backup', scene)

    def test_foliage_missing_material_keeps_rollback(self):
        material = SimpleNamespace(
            name='FoliageBLEND', blend_method='BLEND', alpha_threshold=0.5)
        collection = SimpleNamespace(objects=[SimpleNamespace(
            type='MESH', material_slots=[SimpleNamespace(material=material)])])
        scene = {}
        ns['MATERIAL_BACKUP_KEY'] = '_fake_foliage_backup'
        ns['json'] = json
        ns['_apply_foliage_alpha_clip'](scene, collection, 0.75)
        restored, missing = ns['_restore_foliage_materials'](scene, {})
        self.assertEqual(restored, 0)
        self.assertEqual(missing, ['FoliageBLEND'])
        self.assertIn('_fake_foliage_backup', scene)
        restored, missing = ns['_restore_foliage_materials'](
            scene, {'FoliageBLEND': material})
        self.assertEqual((restored, missing), (1, []))

    def test_shadow_and_motion_blur_safety_policy(self):
        light_data = SimpleNamespace(use_shadow=True)
        light = SimpleNamespace(
            type='LIGHT', data=light_data, hide_render=False)
        scene = SimpleNamespace(
            objects=[light],
            render=SimpleNamespace(use_motion_blur=False),
            eevee=SimpleNamespace(use_motion_blur=False))
        self.assertFalse(ns['_animation_culling_policy'](scene)[0])
        self.assertIn('shadows', ns['_animation_culling_policy'](scene)[1])
        self.assertEqual(ns['_animation_culling_policy'](
            scene, allow_shadow_culling=True), (True, None))
        light_data.use_shadow = False
        self.assertEqual(ns['_animation_culling_policy'](scene), (True, None))
        scene.eevee.use_motion_blur = True
        self.assertFalse(ns['_animation_culling_policy'](
            scene, allow_shadow_culling=True)[0])
        scene.eevee.use_motion_blur = False
        scene.render.use_motion_blur = True
        self.assertFalse(ns['_animation_culling_policy'](
            scene, allow_shadow_culling=True)[0])
        scene.render.use_motion_blur = False
        self.assertEqual(ns['_animation_culling_policy'](scene), (True, None))

    def test_temporal_pruning_preserves_duplicate_location_ids(self):
        points = [Vec(10.0), Vec(10.0), Vec(20.0)]
        def indices(scene, pts, *_, **kwargs):
            return ([0, 1] if scene.frame_current == 1 else [2]), {}
        ns['_camera_cull'] = indices
        filtered, ids, _, counts, frames, masks, span = ns['_animation_plan'](
            self.scene, points, None, self.settings, True, segmented=True)
        self.assertEqual(ids, [0, 1, 2])
        self.assertEqual([p.x for p in filtered], [10.0, 10.0, 20.0])
        self.assertEqual(masks, [1, 1, 6])
        self.assertEqual(counts['outside'], 0)

    def test_skips_lod_calculation_when_proxies_are_not_used(self):
        ns['_camera_cull'] = lambda sc, pts, *_, **kw: ([0], {})
        _, ids, lod, _, _, _, _ = ns['_animation_plan'](
            self.scene, self.points, None, self.settings, True,
            compute_lod=False)
        self.assertEqual(ids, [0])
        self.assertIsNone(lod)

    def test_viewport_stride_updates_node_without_tree_regeneration(self):
        class FakeObject(dict):
            def __init__(self, modifiers):
                super().__init__(forest_turbo_generated_v1=True)
                self.modifiers = modifiers
        input_socket = SimpleNamespace(default_value=8)
        node = SimpleNamespace(bl_idname='ShaderNodeMath',
                               inputs=[None, input_socket])
        group = SimpleNamespace(nodes={'FT_VIEWPORT_STRIDE': node})
        modifier = {'forest_turbo_modifier': True}
        class FakeMod(dict):
            type = 'NODES'
            node_group = group
        mod = FakeMod(modifier)
        owner = SimpleNamespace(ft_output=FakeObject([mod]),
                                ft_preview_stride=17)
        ns['FOREST_MARKER'] = 'forest_turbo_generated_v1'
        ns['_update_viewport_stride'](owner, None)
        self.assertEqual(input_socket.default_value, 17)
        owner.ft_preview_stride = 1
        ns['_update_viewport_stride'](owner, None)
        self.assertEqual(input_socket.default_value, 1)

    def test_segment_usage_is_exact_and_handles_empty_masks(self):
        self.assertEqual(ns['_segment_usage']([], segments=3), [0, 0, 0])
        self.assertEqual(ns['_segment_usage']([1, 3, 5], segments=3),
                         [3, 1, 1])

    def test_workload_report_and_interactive_smoke_are_present(self):
        source = SOURCE.read_text(encoding='utf-8')
        self.assertIn("forest_turbo.diagnostics", source)
        self.assertIn("_scene_diagnostic_text(", source)
        self.assertTrue((SOURCE.parent / 'scripts' / 'benchmark_viewport.py').exists())
        self.assertTrue((SOURCE.parent / 'scripts' / 'smoke_viewport_bfa351.py').exists())

    def test_viewport_profile_is_reversible_and_does_not_change_f12(self):
        class SceneDict(dict):
            def __init__(self):
                super().__init__()
                self.eevee = SimpleNamespace(taa_samples=16, taa_render_samples=64)
        class Area:
            type = 'VIEW_3D'
            def __init__(self, shading_type):
                self.spaces = SimpleNamespace(active=SimpleNamespace(
                    type='VIEW_3D',
                    shading=SimpleNamespace(type=shading_type, light='MATCAP',
                                            color_type='RANDOM', show_shadows=True,
                                            show_cavity=True,
                                            show_specular_highlight=True),
                    overlay=SimpleNamespace(show_overlays=True)))
            def as_pointer(self):
                return id(self)
        scene = SceneDict()
        area = Area('MATERIAL')
        screen = SimpleNamespace(name='Layout', areas=[area])
        ns['VIEWPORT_BACKUP_KEY'] = '_view_test'
        ns['VIEWPORT_SHADE_KEYS'] = ('type', 'light', 'color_type',
                                     'show_shadows', 'show_cavity',
                                     'show_specular_highlight')
        ns['VIEWPORT_OVERLAY_KEYS'] = ('show_overlays',)
        ns['json'] = json
        self.assertEqual(ns['_viewport_enable'](
            scene, screen, area, preview_samples=4), 'Layout|0')
        space = area.spaces.active
        self.assertEqual(space.shading.type, 'SOLID')
        self.assertFalse(space.overlay.show_overlays)
        self.assertEqual(scene.eevee.taa_samples, 4)
        self.assertEqual(scene.eevee.taa_render_samples, 64)
        self.assertEqual(ns['_viewport_enable'](
            scene, screen, area, preview_samples=2), 'Layout|0')
        self.assertEqual(ns['_viewport_restore'](scene, [screen]), (1, []))
        self.assertEqual(space.shading.type, 'MATERIAL')
        self.assertEqual(space.shading.light, 'MATCAP')
        self.assertEqual(space.shading.color_type, 'RANDOM')
        self.assertTrue(space.shading.show_shadows)
        self.assertTrue(space.overlay.show_overlays)
        self.assertEqual(scene.eevee.taa_samples, 16)
        self.assertEqual(scene.eevee.taa_render_samples, 64)
        self.assertNotIn('_view_test', scene)

    def test_viewport_restore_retains_missing_layout_backup(self):
        class SceneDict(dict):
            eevee = SimpleNamespace(taa_samples=2)
        scene = SceneDict()
        ns['VIEWPORT_BACKUP_KEY'] = '_view_test'
        ns['json'] = json
        scene['_view_test'] = json.dumps({
            'areas': {'OldLayout|0': {'shading': {'type': 'MATERIAL'},
                                      'overlay': {'show_overlays': True}}},
            'taa_samples': 32})
        restored, missing = ns['_viewport_restore'](scene, [])
        self.assertEqual((restored, missing), (0, ['OldLayout|0']))
        self.assertEqual(scene.eevee.taa_samples, 32)
        self.assertIn('_view_test', scene)

    def test_viewport_proxy_render_separation_structural(self):
        source = SOURCE.read_text(encoding='utf-8')
        self.assertIn("ft_viewport_proxy_only", source)
        self.assertIn("is_viewport.outputs['Is Viewport']", source)
        self.assertIn("not_viewport.operation = 'NOT'", source)
        self.assertIn("near_gate.operation = 'AND'", source)
        self.assertIn("far_gate.operation = 'OR'", source)
        self.assertIn("links.new(viewport_id.outputs['Attribute'], mod.inputs[0])", source)

    def test_bulk_mesh_and_point_attributes_use_foreach_set(self):
        class FakeCollection:
            def __init__(self):
                self.values = []
                self.attribute_name = None
                self.size = None
            def foreach_set(self, field, values):
                self.attribute_name = field
                self.values = list(values)
            def add(self, n):
                self.size = n
        class FakeAttributes:
            def __init__(self):
                self.created = {}
            def new(self, name, data_type, domain):
                assert data_type == 'INT' and domain == 'POINT'
                result = SimpleNamespace(data=FakeCollection())
                self.created[name] = result
                return result
        mesh = SimpleNamespace(vertices=FakeCollection(),
                               attributes=FakeAttributes())
        ns['array'] = array
        ns['_write_point_vertices'](
            mesh, [(1.0, 2.0, 3.0), (4.0, 5.0, 6.0)])
        self.assertEqual(mesh.vertices.size, 2)
        self.assertEqual(mesh.vertices.attribute_name, 'co')
        self.assertEqual(mesh.vertices.values, [1, 2, 3, 4, 5, 6])
        ns['_write_int_point_attribute'](
            mesh, 'ft_tree_id', iter([5, 7]))
        self.assertEqual(mesh.attributes.created['ft_tree_id'].data.values,
                         [5, 7])
        self.assertEqual(
            mesh.attributes.created['ft_tree_id'].data.attribute_name, 'value')

    def test_persistent_only_keeps_f12_quality_and_restores_backup(self):
        class FakeScene(dict):
            def __init__(self):
                super().__init__()
                self.objects = []
                self.eevee = SimpleNamespace(taa_render_samples=64)
                self.render = SimpleNamespace(engine='BLENDER_EEVEE',
                                              use_persistent_data=False,
                                              resolution_percentage=100)
        scene = FakeScene()
        ns['BACKUP_KEY'] = '_cache_backup'
        ns['EEVEE_KEYS'] = ('taa_render_samples',)
        ns['RENDER_KEYS'] = ('resolution_percentage', 'use_persistent_data')
        ns['json'] = json
        ns['_enable_persistent_only'](scene)
        self.assertTrue(scene.render.use_persistent_data)
        self.assertEqual(scene.render.resolution_percentage, 100)
        self.assertEqual(scene.eevee.taa_render_samples, 64)
        backup = json.loads(scene['_cache_backup'])
        self.assertFalse(backup['render']['use_persistent_data'])
        self.assertEqual(backup['render']['resolution_percentage'], 100)
        ns['_enable_persistent_only'](scene)
        self.assertFalse(json.loads(scene['_cache_backup'])['render']['use_persistent_data'])

    def test_persistent_only_rejects_non_eevee(self):
        scene = SimpleNamespace(render=SimpleNamespace(
            engine='CYCLES', use_persistent_data=False))
        with self.assertRaisesRegex(ValueError, 'BLENDER_EEVEE'):
            ns['_enable_persistent_only'](scene)

    def test_animation_profile_has_persistent_data(self):
        source = SOURCE.read_text(encoding='utf-8')
        self.assertIn('use_persistent_data=True', source)
        self.assertIn("'use_persistent_data'", source)
        self.assertIn("'use_high_quality_normals'", source)
        self.assertIn('forest_turbo.foliage_alpha_clip', source)
        self.assertIn('forest_turbo.foliage_restore', source)

    def test_expected_nodes_and_guard_are_in_source(self):
        source = SOURCE.read_text(encoding='utf-8')
        self.assertIn("tree_id.outputs['Attribute'], node.inputs['ID']", source)
        self.assertIn("'ft_lod_far'", source)
        self.assertIn("'ft_chunk_mask'", source)
        self.assertIn("GeometryNodeInputSceneTime", source)
        self.assertIn("'forest_turbo.optimize_animation'", source)
        self.assertIn('fixed_lod=fixed_lod_flags is not None', source)
        self.assertIn('Use Optimize Animation, not static shot', source)
        self.assertIn("'BLENDER_EEVEE'", source)


if __name__ == '__main__':
    unittest.main()
