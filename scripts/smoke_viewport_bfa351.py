"""Interactive Bforartists 3.5.1 regression test for fast 3D View controls.

Run from Bforartists Text Editor (Run Script), not headless -b.
This uses a temporary demo in the currently open scene: create a separate
disposable project and do not save over your original .blend.
"""
import pathlib
import sys

import bpy


def main():
    if bpy.app.background:
        raise RuntimeError('Test needs an interactive 3D View, not background mode')
    if bpy.app.version[:2] != (3, 5):
        raise AssertionError('Expected Bforartists/Blender 3.5 API')
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
    import forest_turbo_bfa351 as addon
    if not hasattr(bpy.types.Scene, 'forest_turbo'):
        addon.register()
    window_area = next(
        ((window, area) for window in bpy.context.window_manager.windows
         for area in window.screen.areas if area.type == 'VIEW_3D'),
        None)
    if window_area is None:
        raise RuntimeError('No VIEW_3D area found')
    window, area = window_area
    region = next((r for r in area.regions if r.type == 'WINDOW'), None)
    scene = window.scene
    orig_frame = scene.frame_current
    orig_sub = scene.frame_subframe
    try:
        # A low-poly source still verifies live stride and viewport profile;
        # separate heavy-source tests are required for low-LOD proxy fidelity.
        with bpy.context.temp_override(window=window, area=area, region=region):
            bpy.ops.forest_turbo.demo()
            props = scene.forest_turbo
            props.ft_tree_count = 3000
            props.ft_animation_enabled = False
            props.ft_camera_cull = False
            props.ft_lod_enabled = False
            assert 'FINISHED' in bpy.ops.forest_turbo.generate()
            output = props.ft_output
            assert len(output.data.vertices) == 3000
            mod = next(m for m in output.modifiers if m.type == 'NODES')
            group = mod.node_group
            node = group.nodes.get('FT_VIEWPORT_STRIDE')
            assert node is not None, 'Live density control missing'
            props.ft_preview_stride = 23
            assert node.inputs[1].default_value == 23
            original_shading = area.spaces.active.shading.type
            original_render_samples = scene.eevee.taa_render_samples
            original_view_samples = scene.eevee.taa_samples
            try:
                assert 'FINISHED' in bpy.ops.forest_turbo.viewport_turbo()
                assert area.spaces.active.shading.type == 'SOLID'
                assert scene.eevee.taa_render_samples == original_render_samples
            finally:
                bpy.ops.forest_turbo.viewport_restore()
            assert area.spaces.active.shading.type == original_shading
            assert scene.eevee.taa_samples == original_view_samples
            assert scene.eevee.taa_render_samples == original_render_samples
        print('[Fast_Render] Interactive 3D View profile/stride smoke PASS')
    finally:
        scene.frame_set(orig_frame, subframe=orig_sub)


if __name__ == '__main__':
    main()
