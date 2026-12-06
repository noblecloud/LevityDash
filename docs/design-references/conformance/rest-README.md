# Conformance boards: polar, maps, sky, layout, cards, themes

Master test set for comparing frontends (QPainter, Canvas Painter, Skia, ...). The boards exercise options; they do not
try to look good. Each cell has a caption saying what it tests. Every board is meant for a 1800x1100 scene:

    render_dashboard.py OUT.png --levity docs/design-references/conformance/X.levity \
        --scenario <see the board's "# Render:" line> --size 1800x1100 --freeze-time 2026-12-06T15:00:00 --settle 8

Scenarios (in `scenarios/`): `polar-board` (polar-day series plus 15 aircraft slots with `path` trails and two military
slots), `sky-day` / `sky-dusk` / `sky-night` (sky-clear with the sun at 40, 2 and -30 degrees). Other boards use the
shipped `hot-clear-day` and `house-day`. The `sky-*` boards that use `stars:` pin `star-time` and `star-place`, so they
render the same on any day; render them with `--freeze-time 2026-12-06T23:30:00` (their header says so).

## Boards

| Board | Covers |
|---|---|
| `polar-plots-a`, `polar-plots-b` | rose, trail, clock: sectors, rings, min/max, gradient (plain and unit-pinned), accent, style vivid, facing, window (today 24h 3d +24h), span, top, smooth, stamps, legend, marks, compass, expression keys (`speed:`, `key:`) |
| `polar-radar` | carousel (view, compass, legend, accent, facing); radar: sweep, glyphs, glyph-scale, trail, max-altitude, labels, altitudes, ceiling, gradient, rings, max, facing, slots, accent, basemap outline/roads, `when:` shown/hidden; the `polar-card` preset |
| `map-layers` | `type: map`: all layers, schemes, borders 0-3, picker (true and list), place, radius, basemap, legend/stamp/labels/marker, opacity, animate, speed, smooth flow/fade, zoom, `[Location]` fallback, range, hide-when-clear, custom tiles, refresh |
| `sky-moon` | Moon: glow, glowStrength, rotate, facing, alignment, interval, sizes (render again at 2026-12-16 and 2026-12-24 for other phases) |
| `sky-moon-tokens-{warm,cool,modifiers}` | `moon`, `moon-shade`, `moon-glow` tokens, with alpha, darken, lighten |
| `sky-bg-*` | one ground per file: flat hex / token / name, gradient dict at 180/90/45/200 degrees, `{at, color}` list, `$sky` scale, named scale, `by: astronomy.sun.elevation` (day, dusk, night, custom stops, haze, haze-strength), `sky`, `{sky: true, ...}`, `haze: false`, `sunset:` and `middle:` |
| `sky-stars-*` | `stars` (true, 5.5), `star-style: realistic`, `star-aberration`, `milky-way` (true, illustrated, gain), `star-view` (all-sky, north, bearing), `star-fov`, `star-moon: false`, `facing`, `by:` with stars |
| `sky-wallpaper-*` | `background: {image, fit (cover contain stretch), blur, dim, tint, tint-amount, fallback}`, a missing file, and glass cards over a wallpaper. Uses `sky-wallpaper.jpg` (copy of `resources/data/milkyway.jpg`) by absolute path |
| `sky-night-*` | `night:` true, with `{theme, dim, sun}`, by the clock `{from, to, fade}` inside and outside its window |
| `layout-flex-grid` | stack flex: justify (6), grow, shrink, basis, order, min/max, margin auto, cross, align-items, align-self, wrap, wrap-reverse, calc/clamp/min; grid: fr tracks, spans, areas (also with `.`), dense, auto-flow column, repeat(auto-fit, minmax), gap, justify-self, margins, auto-rows/columns |
| `layout-overflow-geometry` | overflow hidden/clip/scroll/auto/visible, spacing, padding, item-size, direction aliases, geometry in px/%/mm, margins, `align-to` (4 forms), `when:` hidden cards, `when:` expression, opacity |
| `layout-containers` | group, titled-group, value-stack (label-size, alignments), switch (when, default, fade, cycle), split (orientation, ratio 0/0.3/40%/1, nested), band (step, page, continuous, direction right/up/down, visible 2.5, gap, cache, fps, `when:` in the ring), table preset (columns, rows, per-row keys, hint, color, format, labelWidth, headHeight, gutter, rowGap, alignment, numberAlign, dividers, textHeight, fonts), metric-tile preset |
| `card-borders` | border radius (%, px, 50%), corners squircle/round, weight, colour forms, opacity, fill (hex, alpha), edges (top, bottom, left+right, top+left), offset, raised (soft classic rim, mapping), glow, theme card styles |
| `card-glass` | glass frost/liquid and every mapping key (tint, tint-amount, blur, shine, depth, bend, dispersion, saturate, zoom, haze, old `refraction`), `rain`, with raised, radius, corners round, nested glass |
| `card-beams` | beam size (5), variant (4), theme, color-space, strength, radius, duration, phase, path (6 named, 2 SVG), `active:`/`sweep:` expressions, glow, fill, beam plus border, beam on text |
| `theme-<name>` (10) | the same board in default, dusk, paper, neon, neon-day, mono, contrast, eink, ember and glass: every colour token swatch, fonts, card styles, quantity scales on text and gauges, bars, polar, moon |
| `theme-modifiers` | alpha, lighten, darken, chroma, hue-shift, mix (on fills, text, gauge arcs, gradient stops) and an inline theme token built from another |
| `theme-density-{default,room,near}` | `density:` on the same stack of cards |

## Not covered, or covered only partly

- **Drop shadows as an effect.** Only `raised` shadows and `text-effect: shadow` exist as options; no `QGraphicsDropShadowEffect` option is exposed to a `.levity`, so none is tested.
- **Dashed borders.** `Border` has no dash style, so none is tested.
- **Moon phase.** It follows the clock; one render shows one phase. Re-render `sky-moon` with other `--freeze-time` dates.
- **Maps and radar basemaps** need the network (RainViewer, Open-Meteo, Esri, Natural Earth). The renders here came from a warm tile cache; on a machine without one the map is empty and only the stamp, place, legend and picker draw.
- **Animation.** Radar sweep, beam rotation, band movement, switch `cycle` and `fade`, carousel slide and rain on glass are time-based: a render shows one frame (beams are held with `phase`). Compare animated behaviour live.
- **Clicking.** Radar blip details and the enlarged radar popover, the map click-to-pause and split divider dragging are interactive and not in a render.
- **Aircraft trails** are in the scenario (`aircraft.N.path`) but faint under the blip glow at this size.
- **Cloud sky** (`[Sky] clouds`) and GPU liquid glass are not in `render_dashboard.py`; use `glass_over_clouds.py` for those.
- **`night:` theme switching** is shown by the dim and the ember theme; it reloads the dashboard on the real clock, which a frozen render only approximates.
- **Error tiles**: none on purpose.
- **`calc()`** works only inside `flex:` and `grid:` lengths, not in `geometry:`.
- `$` in a text item's `text:` is read as a variable, so captions here avoid it where it would be replaced.
