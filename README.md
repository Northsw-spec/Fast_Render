# Fast_Render – Forest Turbo 2.4 (animation + 3D View in EEVEE)

**Target:** Bforartists **3.5.1**, Blender **3.5.1 Python API**, **EEVEE (BLENDER_EEVEE)**. The source is in `forest_turbo_bfa351.py`. Swedish project governance: [MASTERPROMPT.md](MASTERPROMPT.md) and [STYRDOKUMENT.md](STYRDOKUMENT.md). Technical research and primary-source links: [TECHNICAL_RESEARCH.md](TECHNICAL_RESEARCH.md).

**ONLY ACTIVE PR:** [#1 – animation-safe EEVEE](https://github.com/Northsw-spec/Fast_Render/pull/1). Development remains in that PR; no merge without explicit user approval.

## Install / update

1. Download `forest_turbo_bfa351.py` from **PR #1's branch** (not `main`).
2. In Bforartists 3.5.1: Edit → Preferences → Add-ons → Install → choose the Python file, then enable **Forest Turbo**.
3. In the 3D viewport press **N** → **Forest Turbo**.
4. Save a separate copy of your `.blend` before first use.

## 3,000-tree animated forest

1. Select the ground mesh in **Terrain** and a source Collection containing **direct mesh tree objects** in **Tree Source Collection**. Objects should have their origin at the base of their trunk; source tree objects should not appear visibly in shot.
2. Choose **Trees = 3000**. Set **Animation-safe Mode ON**.
3. Assign the active scene camera. Set `scene.frame_start` / `scene.frame_end` before generating. Start with **Sample Every Nth Frame = 1**.
4. Set **Distant LOD ON** if your trees have significant polygon counts. Set distance and ratio, for example distance 100 m and ratio 0.15; test visual fidelity.
5. Keep **Temporal Culling (16 Segments) ON**. Press **Optimize Entire Animation** to compute the camera-path/LOD plan. By default this does **not** change EEVEE settings; enable **Apply Animation Fast EEVEE** if you explicitly accept a faster lighting/sampling preset.
6. When EEVEE shadow-casting lights are enabled, camera pruning is **skipped** by default so out-of-frame tree shadows are not lost. To use camera pruning, first apply **Animation Fast EEVEE** (which disables light shadows) then optimize again; or choose **Allow Shadow-loss Culling** and accept the shadow risk.
7. For leaf cards that use expensive `BLEND` materials, optionally click **Foliage: Alpha Blend -> Clip**. This changes their visible silhouettes and also affects other users of those shared materials until you click **Restore Foliage Materials**.
8. Render a short preview (3–10 frames) first. Then use **Render → Render Animation**. Regenerate after camera-path, camera, sample interval or frame range changes.

**Optimize Current Camera Shot is deliberately blocked in animation mode** because still-image-only pruning can remove trees from later frames.

## Fast interactive 3D View (NEW in 2.4)

This is **independent of final F12 rendering** and can be enabled in combination with the animation features.

1. In the **3D View instancing controls** panel set **Preview Every Nth** to 8, 16, 32, or larger. This is a **live slider**—no resampling or rebuilding the forest is necessary. It uses permanent source-point IDs, so surviving trees do not randomly change when the forest is camera-pruned.
2. Keep **Viewport: Always Use Low LOD** ON when a generated LOD source collection exists. Click **Generate / Update Forest** once after changing this toggle; the low-poly branch applies exclusively to 3D View. In the final render, the original high/low LOD decisions remain intact.
3. For the fastest working view, press **Enable Viewport Turbo**. It switches the current 3D View editor to `SOLID` studio shading, disables expensive cavity/shadows/specular highlights, and optionally hides overlays. It also lowers **viewport-only EEVEE TAA samples** (default 4). Final F12 `taa_render_samples`, render resolution, lights and materials are **not changed**.
4. To return to the previous settings, press **Restore 3D Views**. Editor snapshots are stored in the scene for recovery; do not rearrange or remove screen areas between enabling and restoring, because area identification is based on Screen name + area index.
5. Press **Analyze Forest Workload** to create the `Forest Turbo | Workload Report` text datablock and print diagnostic counts (points, source polygons, temporal visibility counts, approximate instanced faces and alpha BLEND materials). These are **estimates, not frame timings**.

The best interactive profile depends on the work: Solid-shading is fast for placement and camera staging, whereas Material Preview and Rendered modes remain necessary to inspect foliage alpha and lighting.

### Tests and measurement

- `scripts/smoke_viewport_bfa351.py`: **interactive GUI-only** functional smoke for 3,000 trees, live density and reversible shading.
- `scripts/benchmark_viewport.py`: **interactive GUI-only** timed redraw requests and dependency updates. This is a wall-clock approximation, **not an authoritative GPU FPS counter**. Run the same view at the same resolution before and after each change.
- `scripts/benchmark_animation.py`: actual final-render elapsed times per frame. Run with the **same samples/resolution/shadows** to isolate geometry optimizations.
- In **quality-neutral A/B tests** enable **Persistent Cache Only** separately, holding F12 samples and materials constant. Disable it if increased memory usage causes swapping.

## Animation optimization pipeline

- **One deterministic point cloud:** no per-frame tree generation, no `Realize Instances`. Index-based pruning also correctly handles two separately identified trees occupying the same location. The point mesh and integer attributes are bulk-written with Blender 3.5 `foreach_set` instead of per-point Python/RNA loops for faster forest building.
- **Persistent tree IDs:** source variant, scale and rotation randomness uses `ft_tree_id`, not reindexed position after culling.
- **Temporally stable LOD:** for each tree, the shortest distance to the camera over all sampled frames determines one high/low-poly choice for the complete animation; no distance-threshold model swaps mid-shot. A user-configurable guard band retains full detail near the limit.
- **Temporal Geometry Nodes selection:** for 16 consecutive animation *segments*, a 16-bit per-tree `ft_chunk_mask` represents whether the tree is potentially visible in that segment. The Geometry Nodes `Scene Time` node selects the active segment during playback/render. This is evaluated as Geometry Nodes work (typically CPU-side in Blender 3.5), not a guaranteed GPU compute acceleration. No Python frame-change handler, and **no per-frame point-mesh rebuild**.
- **Conservative frustum:** bounding sphere, camera type, view framing and configurable screen margin. Trees potentially visible in **any frame in a segment** remain present in that segment.
- **Subsample caution:** if Sample Every Nth Frame > 1, temporal GPU segmentation switches off; whole-animation union still works but can miss fast camera movements between sampled frames. Use step 1 for production.
- **Render-distance and tiny-pixel culling:** optional but may cause visible disappearance or missing shadows. Disabled by default.
- **LOD proxies:** create an automatically decimated mesh for each heavy prototype once; originals untouched. Proxy geometry does **not** copy source deformation/wind modifier stacks.

For very wide or orbiting camera paths the 16-segment mask can lose its benefit: many trees may be needed in each segment. Enable/disable it and benchmark on the real scene.

## Render profiles

| Profile | Output resolution | Samples | Shadows / SSAO / SSR | Intended use |
|---|---:|---:|---|---|
| Animation Fast | 100% | 24 | Off | Opt-in full-size animation, persistent render data enabled; higher memory use |
| Turbo | 70% | 16 | Off | Fast preview |
| SUPER TURBO | 50% | 8 | Off | Extremely fast but noticeably lower quality |
| Balanced | 100% | 32 | Shadows and AO on, SSR off | Quality comparison |

For a final-render optimization with **no intentional image-quality change**, click **Enable Persistent Cache Only**. This changes only `RenderSettings.use_persistent_data` and is reversed by **Restore EEVEE Settings**. It can consume more RAM/VRAM. The Animation Fast profile also enables `RenderSettings.use_persistent_data` and disables `use_high_quality_normals`. The user must monitor memory. Geometry-only optimization does not apply the lighting profile automatically. The add-on only sets settings available in the 3.5 EEVEE API. **Restore EEVEE Settings** restores the pre-profile settings, while **Regenerate All Trees** reverses geometry pruning. Profiles may significantly change lighting, silhouettes and temporal aliasing: compare frames, not just wall-clock time.

## Test status

- A fast GitHub Actions workflow compiles the add-on and runs standard-library tests for animation frame selection, LOD stability, 16-bit masks, exception-safe frame restoration and structural invariants.
- **NOT YET RUNTIME-VERIFIED in Bforartists 3.5.1.** Python syntax/logic tests are not a Blender geometry-node API or GPU render test.
- **NO measured final-render speedup** is available yet. Do not confuse lower resolution or fewer EEVEE samples with an apples-to-apples algorithmic performance gain.

## Reproducible tests in Bforartists 3.5.1

The repository includes two scripts that **must be run locally inside the actual application**:

```bash
# Use a new/disposable .blend; does not need a saved scene
bforartists -b --python scripts/smoke_bfa351.py

# With GPU rendering also checked
FT_SMOKE_RENDER=1 bforartists -b --python scripts/smoke_bfa351.py

# Open your actual forest file and measure 10 frames
bforartists -b forest.blend --python scripts/benchmark_animation.py

# Optional custom output and frame count
FT_BENCH_FRAMES=20 FT_BENCH_OUT=/tmp/fast.json bforartists -b forest.blend --python scripts/benchmark_animation.py
```

On Windows use the Bforartists executable path and set environment variables accordingly. `smoke_bfa351.py` creates temporary demo objects in memory; run it only against a disposable project. `benchmark_animation.py` restores the starting frame and produces a JSON containing per-frame elapsed times, median, p95 and render settings.

A meaningful **algorithmic** speedup test uses identical EEVEE samples, resolution, shadows and effects before/after, with the same camera movement and GPU. Lowering samples/resolution is a separate **quality-for-speed** comparison. Neither test has yet been run in real Bforartists during this development session.

## Known limitations

- Animated/source mesh deformation (e.g. wind modifiers) is not propagated to automatically decimated proxies; source `Collection Info` can still be animated, but check visually.
- Frustum planning samples actual integer camera frames; subframe motion blur is not covered. The animation profile disables motion blur. Camera switches and panorama projection are not supported by the culling path.
- Re-run Optimize Entire Animation when changing camera movement, lens, render range, tree positions or source scale.
- With EEVEE motion blur ON, integer-frame-only camera pruning is automatically skipped. To prune, switch motion blur OFF before optimizing.
- With shadow-casting lights ON, pruning is automatically skipped unless you explicitly accept shadow loss. If you disable shadows via the Animation Fast profile, re-run Optimize Entire Animation.
- The opt-in foliage material operation modifies **shared Material datablocks**, not only generated forest geometry. Restore from its dedicated button; renamed/deleted material names can require manual recovery.
- For sequences outside the configured render range the temporal mask may hide trees unexpectedly. Rebuild for the desired interval.
- Transparent leaves, alphablending, shadows and shaders can dominate GPU time even when instancing reduces memory.
- A viewport profile does not make F12 faster by itself. Independent final render optimization is controlled by LOD, culling and opt-in EEVEE/material presets.
- A Blender 3.5 GPU test has not yet been executed in this session. Python syntax checks do not prove the Blender nodes render as expected.
- A tree group composed of multiple objects must be joined into one mesh before using it as a source variant.

### Technical references

- Technical research: [TECHNICAL_RESEARCH.md](TECHNICAL_RESEARCH.md)
- Bforartists 3.5.1: https://www.bforartists.de/bforartists-3-version-3-5-1/
- Blender 3.5 EEVEE API: https://docs.blender.org/api/3.5/bpy.types.SceneEEVEE.html
- Blender 3.5 Named Attribute API: https://docs.blender.org/api/3.5/bpy.types.GeometryNodeInputNamedAttribute.html
