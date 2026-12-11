"""Interactive-only 3D View microbenchmark for Bforartists 3.5.1.

Use WITH THE GRAPHICAL APPLICATION (not -b):
    bpy.execfile('/path/to/Fast_Render/scripts/benchmark_viewport.py')
Or from Bforartists Text Editor: open and Run Script.

This measures wall time for frame dependency updates and synchronous redraw
requests. It is NOT a hardware GPU FPS counter or a substitute for user-
perceived smoothness. The same view, tree count, window size and render
mode must be used for A/B comparisons.

Environment options:
    FT_VIEW_FRAMES=16     number of consecutive scene frames to evaluate
    FT_VIEW_OUTPUT=...    optional JSON output path
"""
import json
import os
import pathlib
import platform
import statistics
import time

import bpy


def _find_3d_view():
    wm = bpy.context.window_manager
    for win in wm.windows:
        for area in win.screen.areas:
            if area.type == 'VIEW_3D':
                region = next((r for r in area.regions if r.type == 'WINDOW'), None)
                if region:
                    return win, area, region
    raise RuntimeError('No interactive 3D View found; run this script in Bforartists GUI')


def run():
    if bpy.app.background:
        raise RuntimeError('Viewport benchmark requires graphical Bforartists 3.5.1')
    scene = bpy.context.scene
    win, area, region = _find_3d_view()
    frames_requested = max(3, min(30, int(os.environ.get('FT_VIEW_FRAMES', '12'))))
    frames = list(range(scene.frame_start, min(
        scene.frame_end, scene.frame_start + frames_requested - 1) + 1))
    original_frame, original_subframe = scene.frame_current, scene.frame_subframe
    redraw = []
    evaluation = []
    try:
        # One untimed warmup to reduce shader initialization distortions.
        with bpy.context.temp_override(window=win, area=area, region=region):
            bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=1)
        for frame in frames:
            start = time.perf_counter()
            scene.frame_set(frame)
            evaluation.append(round(time.perf_counter() - start, 5))
            with bpy.context.temp_override(window=win, area=area, region=region):
                start = time.perf_counter()
                result = bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=1)
                if 'FINISHED' not in result:
                    raise RuntimeError('Viewport redraw operation failed')
                redraw.append(round(time.perf_counter() - start, 5))
    finally:
        scene.frame_set(original_frame, subframe=original_subframe)
    sorted_draw = sorted(redraw)
    p95_index = max(0, min(len(sorted_draw) - 1,
                            int(0.95 * len(sorted_draw) + 0.99999) - 1))
    data = {
        'application': bpy.app.version_string,
        'system': platform.platform(),
        'gpu': 'Not identified via bpy; record card/driver manually',
        'samples': len(redraw),
        'method': 'Sync bpy.ops.wm.redraw_timer + scene.frame_set timing, NOT GPU FPS',
        'scene': scene.name,
        'viewport_shading': area.spaces.active.shading.type,
        'viewport_taa_samples': getattr(scene.eevee, 'taa_samples', None),
        'forest_point_count': sum(
            len(obj.data.vertices) for obj in scene.objects
            if obj.get('forest_turbo_generated_v1') and obj.type == 'MESH'),
        'frame_evaluation_seconds': evaluation,
        'redraw_seconds': redraw,
        'median_redraw_seconds': round(statistics.median(redraw), 5),
        'p95_redraw_seconds': sorted_draw[p95_index],
        'total_wall_seconds': round(sum(redraw) + sum(evaluation), 5),
    }
    out = pathlib.Path(os.environ.get(
        'FT_VIEW_OUTPUT', bpy.path.abspath('//fast_render_viewport_benchmark.json')))
    out.write_text(json.dumps(data, indent=2), encoding='utf-8')
    print('[Forest Turbo] Approximate 3D View benchmark saved:', str(out))
    print('[Forest Turbo] redraw median=%.4fs / p95=%.4fs (not FPS)' %
          (data['median_redraw_seconds'], data['p95_redraw_seconds']))
    return data


if __name__ == '__main__':
    run()
