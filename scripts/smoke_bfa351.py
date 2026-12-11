"""Real Bforartists 3.5.1 bpy/Geometry Nodes smoke test.

Run on a disposable .blend file, NOT on your production project:
    bforartists -b --python scripts/smoke_bfa351.py

Optional GPU render (needs a working EEVEE GPU context):
    FT_SMOKE_RENDER=1 bforartists -b --python scripts/smoke_bfa351.py
"""
import os
import pathlib
import sys

import bpy


def main():
    if bpy.app.version[:2] != (3, 5):
        raise AssertionError('Expected Blender/Bforartists 3.5.x API, got ' +
                             bpy.app.version_string)
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
    import forest_turbo_bfa351 as addon
    if not hasattr(bpy.types.Scene, 'forest_turbo'):
        addon.register()
    scene = bpy.context.scene
    result = bpy.ops.forest_turbo.demo()
    assert 'FINISHED' in result, result
    scene.frame_start = 1
    scene.frame_end = 8
    scene.frame_set(1)
    scene.camera.location.x -= 25.0
    scene.camera.keyframe_insert(data_path='location', frame=1)
    scene.camera.location.x += 50.0
    scene.camera.keyframe_insert(data_path='location', frame=8)
    props = scene.forest_turbo
    props.ft_tree_count = 3000
    props.ft_animation_enabled = True
    props.ft_animation_step = 1
    props.ft_animation_segmented = True
    props.ft_camera_cull = True
    # Deliberately test the shadow-risk opt-in to exercise the 16-bit path.
    # This is a throwaway demo scene, not a recommended user default.
    props.ft_allow_shadow_culling = True
    assert 'FINISHED' in bpy.ops.forest_turbo.optimize_animation()
    output = props.ft_output
    assert output and output.get('forest_turbo_generated_v1')
    assert 0 < len(output.data.vertices) <= 3000
    assert 'ft_tree_id' in output.data.attributes
    assert 'ft_chunk_mask' in output.data.attributes
    assert output.get('ft_temporal_culling')
    modifier = next(m for m in output.modifiers if m.type == 'NODES')
    assert modifier.node_group is not None
    ids = [p.value for p in output.data.attributes['ft_tree_id'].data]
    assert len(ids) == len(set(ids))  # stable source-point IDs
    mask_values = [v.value for v in output.data.attributes['ft_chunk_mask'].data]
    assert all(1 <= v <= 65535 for v in mask_values)
    assert any(n.bl_idname == 'GeometryNodeInputSceneTime'
               for n in modifier.node_group.nodes)
    for frame in (1, 4, 8):
        scene.frame_set(frame)
        depsgraph = bpy.context.evaluated_depsgraph_get()
        evaluated = output.evaluated_get(depsgraph)
        assert evaluated is not None
        print('[BFA 3.5.1 smoke] frame=%d, stored trees=%d' %
              (frame, len(output.data.vertices)))
        if os.environ.get('FT_SMOKE_RENDER') == '1':
            scene.render.resolution_x = 320
            scene.render.resolution_y = 180
            bpy.ops.render.render(write_still=False)
    assert 'FINISHED' in bpy.ops.forest_turbo.profile_restore()
    print('[BFA 3.5.1 smoke] PASSED (GPU render performed: %s)' %
          (os.environ.get('FT_SMOKE_RENDER') == '1'))


if __name__ == '__main__':
    main()
