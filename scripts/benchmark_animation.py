"""Benchmark an OPEN Bforartists 3.5.1 scene. Run from Bforartists, not CI.

Example:
  bforartists -b forest.blend --python scripts/benchmark_animation.py

Before/after tests must keep render resolution/samples/effects identical when
claiming a geometric speedup. This script reports timing only; image quality
and actual GPU memory must be checked separately.
"""
import json
import os
import platform
import statistics
import time
from datetime import datetime, timezone

import bpy


def run():
    scene = bpy.context.scene
    if scene.render.engine != 'BLENDER_EEVEE':
        raise RuntimeError('This benchmark requires BLENDER_EEVEE in Bforartists 3.5.1')
    limit = max(1, min(30, int(os.environ.get('FT_BENCH_FRAMES', '10'))))
    frames = list(range(scene.frame_start, min(scene.frame_end, scene.frame_start + limit - 1) + 1))
    original_frame, original_subframe = scene.frame_current, scene.frame_subframe
    times = []
    try:
        # First complete F12-style render is included; cold-start effects matter.
        for frame in frames:
            start = time.perf_counter()
            scene.frame_set(frame)
            bpy.ops.render.render(write_still=False)
            seconds = time.perf_counter() - start
            times.append(round(seconds, 4))
            print('[Fast_Render benchmark] frame=%d seconds=%.3f' % (frame, seconds))
    finally:
        scene.frame_set(original_frame, subframe=original_subframe)
    sorted_times = sorted(times)
    p95_index = min(len(times) - 1, max(0, int(0.95 * len(times) + 0.999999) - 1))
    eevee = scene.eevee
    output = {
        'timestamp_utc': datetime.now(timezone.utc).isoformat(),
        'status': 'Bforartists/Blender GPU render timings measured locally',
        'software': bpy.app.version_string,
        'blend_file': bpy.data.filepath,
        'platform': platform.platform(),
        'cpu': platform.processor(),
        'gpu': 'Log GPU model and driver manually: not reliably exposed by bpy',
        'engine': scene.render.engine,
        'frames': frames,
        'elapsed_seconds_per_frame': times,
        'total_seconds': round(sum(times), 4),
        'median_seconds': round(statistics.median(times), 4),
        'p95_seconds': sorted_times[p95_index],
        'first_frame_seconds': times[0],
        'resolution_xy': [scene.render.resolution_x, scene.render.resolution_y],
        'resolution_percentage': scene.render.resolution_percentage,
        'taa_render_samples': getattr(eevee, 'taa_render_samples', None),
        'use_gtao': getattr(eevee, 'use_gtao', None),
        'use_ssr': getattr(eevee, 'use_ssr', None),
        'forest': [{
            'name': o.name,
            'instances': o.get('ft_instances'),
            'temporal_culling': o.get('ft_temporal_culling'),
            'segment_span': o.get('ft_temporal_segment_span'),
            'fixed_lod': o.get('ft_temporally_fixed_lod'),
        } for o in scene.objects if o.get('forest_turbo_generated_v1')],
    }
    path = os.environ.get('FT_BENCH_OUT', bpy.path.abspath('//fast_render_benchmark.json'))
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(output, f, indent=2, ensure_ascii=False)
    print('[Fast_Render benchmark] Wrote %s' % path)
    return output


if __name__ == '__main__':
    run()
