# Research: EEVEE 3.5 animation final-render performance

Date: 2026-12-11. Scope: **Bforartists 3.5.1**, not EEVEE Next/Blender 4.x+. These sources were checked before implementation. This is a technical evidence log, **not benchmark results**.

## Verified capabilities and trade-offs

| Finding | Official evidence | Implemented in PR #1 | Limitations |
|---|---|---|---|
| RenderSettings.use_persistent_data retains render data across re-renders and animation frames | [Blender 3.5 RenderSettings API](https://docs.blender.org/api/3.5/bpy.types.RenderSettings.html) | Animation Fast preset sets `use_persistent_data=True`; initial state backed up and restorable | Increased RAM/VRAM usage, possible diminishing returns if geometry updates aggressively |
| EEVEE `Alpha Blend` uses per-object transparency sorting; `Alpha Clip` avoids a transparent overlay | [Blender 3.5 EEVEE Material Settings](https://docs.blender.org/manual/en/3.5/render/eevee/materials/settings.html) | Explicit `Foliage: Alpha Blend -> Clip` operator; only materials assigned to source tree object slots, only `BLEND`; persistent backup and Restore | Hard alpha silhouette can look worse; original shared material datablocks temporarily change, including usages outside the forest |
| Material `blend_method` and `alpha_threshold` exist in the 3.5 API | [Blender 3.5 Material API](https://docs.blender.org/api/3.5/bpy.types.Material.html) | Uses exactly these 3.5 properties; does not use 4.x `surface_render_method` | Read-only or linked assets may reject changes; restore backup retained if material missing |
| Geometry Nodes `Collection Info → Separate Children` + `Instance on Points → Pick Instance` shares geometries for variants | [3.5 Collection Info manual](https://docs.blender.org/manual/en/3.5/modeling/geometry_nodes/input/scene/collection_info.html), [3.5 Instance on Points manual](https://docs.blender.org/manual/en/3.5/modeling/geometry_nodes/instances/instance_on_points.html) | Maintains a single point mesh, stable IDs and shared source and LOD instance collections, no `Realize Instances` | GPU still renders visible polygons and foliage transparency; instancing does not make drawing free |
| Eevee 3.5 motion blur can involve temporal samples, not only integer frames | [3.5 EEVEE Motion Blur manual](https://docs.blender.org/manual/en/3.5/render/eevee/render_settings/motion_blur.html) | Disables temporal camera pruning if motion blur is enabled, to avoid missing subframe trees | No motion-blurred camera trajectory support in conservative pruning yet |
| EEVEE shadow maps depend on scene casters, potentially outside the main camera image | [3.3 EEVEE shadows manual](https://docs.blender.org/manual/en/3.3/render/eevee/render_settings/shadows.html) | Camera pruning automatically skipped when any active shadow-casting light exists unless opt-in override enabled | Allow Shadow-loss Culling can remove contributions to in-frame shadows |
| 3.5 EEVEE improvements are not equal to EEVEE Next features | [Blender 3.5 EEVEE release notes](https://archive.blender.org/wiki/2024/wiki/Reference/Release_Notes/3.5/EEVEE.html) | Uses 3.5-specific attributes and node APIs | No claim about performance of newer versions |

## Verified Blender 3.5.1 viewport features (research addendum)

| Source | Relevant capability | Use in Forest Turbo 2.4 |
|---|---|---|
| [GeometryNodeIsViewport API 3.5](https://docs.blender.org/api/3.5/bpy.types.GeometryNodeIsViewport.html) and [3.5 manual](https://docs.blender.org/manual/en/3.5/modeling/geometry_nodes/input/scene/is_viewport.html) | `Is Viewport` reports whether Geometry Nodes is evaluated for 3D View, rather than F12 render | Viewport-only low-poly geometry path, stable-ID instance thinning |
| [GeometryNodeInputID API 3.5](https://docs.blender.org/api/3.5/bpy.types.GeometryNodeInputID.html) and [Set ID manual 3.5](https://docs.blender.org/manual/id/3.5/modeling/geometry_nodes/geometry/write/set_id.html) | Stable IDs control randomized Geometry Nodes operations even if point indices change | Forest Turbo explicitly records permanent `ft_tree_id` and uses it for variance and preview selection |
| [View3DShading API 3.5](https://docs.blender.org/api/3.5/bpy.types.View3DShading.html) | `type=SOLID`, `light=STUDIO`, `show_shadows`, `show_cavity`, `show_specular_highlight` | Explicit reversible `Viewport Turbo` shading profile |
| [SpaceView3D API 3.5](https://docs.blender.org/api/3.5/bpy.types.SpaceView3D.html) and [View3DOverlay API](https://docs.blender.org/api/3.5/bpy.types.View3DOverlay.html) | Shading and overlays are per-3D View settings | Per-area snapshot restoration, optional overlays OFF |
| [SceneEEVEE API 3.5](https://docs.blender.org/api/3.5/bpy.types.SceneEEVEE.html) | `taa_samples` is viewport sampling, `taa_render_samples` is final-render sampling | Only viewport samples are lowered by Viewport Turbo |
| [Blender 3.5 Geometry Nodes instances manual](https://docs.blender.org/manual/en/3.5/modeling/geometry_nodes/instances.html) | Instanced geometry can share source instead of duplicating all polygons | No `Realize Instances`, low-poly source variants remain shared |
| [Blender 3.5 Simplify manual](https://docs.blender.org/manual/id/3.5/render/cycles/render_settings/simplify.html) | Simplify can reduce subdivision and other scene-wide rendering complexity | **Not activated** automatically by a viewport-only profile because it may change F12 quality |

### Efficient point-cloud construction in Blender 3.5

Blender 3.5's official [`bpy_prop_collection.foreach_set` documentation](https://docs.blender.org/api/3.5/bpy.types.bpy_prop_collection.html) describes fast bulk access to numeric mesh attributes, and [MeshVertices.add](https://docs.blender.org/api/3.0/bpy.types.MeshVertices.html) can allocate vertices without looping through object operators. In PR #1 the forest point-mesh builder now:

- Allocates a vertex-only mesh using `mesh.vertices.add(count)`.
- Writes flat single-precision coordinates with `mesh.vertices.foreach_set('co', array('f', ...))`.
- Writes `ft_tree_id`, `ft_lod_far` and `ft_chunk_mask` integer attributes through `attr.data.foreach_set('value', ...)`.

This removes hundreds or thousands of Python→RNA boundary calls during regeneration, especially relevant to tens of thousands of points. It optimizes **construction and data transfer**, not a proven decrease in per-frame EEVEE GPU rendering time. Blender 3.5.1 runtime validation remains required.

**Important:** switching to Solid shading is an intentional *interactive visual-mode change*, not proof that Eevee Rendered viewport has itself become faster. The Geometry Nodes preview-only LOD and density path also works while navigating rendered preview, but its actual impact needs a GUI benchmark. The `Is Viewport` node only reports evaluation context; it is not GPU frustum-culling hardware.

### Diagnostic and benchmark distinction
- `Analyze Forest Workload` computes source-mesh face averages, surviving point counts, far-tier counts, per-segment mask counts and alpha BLEND material counts. These are inspectable estimates, **not render timings**.
- `scripts/benchmark_viewport.py` times `scene.frame_set` and `bpy.ops.wm.redraw_timer` inside interactive Bforartists; the numbers may include Python, dependency graph, editor drawing and synchronization overhead. They are **not exact hardware FPS or isolated GPU time**.
- `scripts/benchmark_animation.py` measures wall-time for actual F12-style frame rendering; compare with same lighting, camera and sample count.

## Implementation choices

1. **Quality-preserving by default.** `Optimize Entire Animation` rebuilds geometry and plans camera/LOD; it does not lower samples or resolution unless the explicit `Apply Animation Fast EEVEE` option is enabled. Users can also click Animation Fast EEVEE separately.
2. **Temporal invariance.** Static tree IDs and whole-sequence LOD classifications make tree type, scale and mesh selection constant over time. 16-segment visibility culling is evaluated in Geometry Nodes from scene time; no Python frame-change handlers.
3. **Shadow protection.** Camera-path visibility cannot account for arbitrarily long shadows cast by excluded objects. Therefore shadowed camera pruning is an opt-in visual-risk choice. For maximum speed, explicitly apply Animation Fast EEVEE (which disables light casting shadows) before optimizing.
4. **Material reversibility.** No mesh faces, UVs, textures, material nodes or source modifier stacks are modified by the alpha operator. The original `blend_method` and `alpha_threshold` are written as JSON to scene metadata *before* mutation. Restore works across file saves as long as material names remain unchanged.
5. **Persistent data and VRAM.** Enabled only as part of the opt-in Animation Fast preset. This deliberately exchanges memory for possible reduced render setup.
6. **Never claim performance without measuring** the same forest animation on the same GPU, resolution, sample count, camera and effects. Profile changes and geometry changes must be reported separately.

## Proposed real Bforartists tests

- Load a saved forest scene with e.g. 3,000 trees and leaf-card `BLEND` materials.
- Render 10–30 camera-animated frames without changes. Record with `scripts/benchmark_animation.py`.
- Repeat with **only geometry optimizations** (same samples, shadows and resolution). Measure total, median, p95 per frame, and inspect frames.
- Repeat with **only Alpha Clip**, restoring source materials after, and inspect foliage edges.
- Repeat with **only Animation Fast**, compare speed/quality and monitor RAM/VRAM when persistent data is on.
- Compare full combined settings with original. No made-up percentages or benchmark PASS status.

## Known technical risks remaining

- EEVEE 3.5 and Bforartists 3.5.1 `bpy` runtime not executed in this session. Script syntax/unit tests are not runtime validation.
- Blender's alpha clip rendering quality depends on actual texture alpha values. Generic transparent gradients cannot be accurately replaced by binary clip.
- A shared material datablock may be used by other objects/scenes; the user must accept that scope during opt-in.
- 16 fixed temporal segments are an approximation of the camera path at integer frames. New camera keyframes, changes to FPS/time mapping, motion blur, new modifier deformation, or frame-range changes need re-optimization.
- Available memory may be a more severe bottleneck than render setup; disable persistent data if it pushes the GPU into swapping.
