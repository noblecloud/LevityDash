# Image

`type: image` draws a picture: album art, a camera snapshot, a diagram, a logo or a floor plan. It can follow a key (the picture changes with what the plugin publishes) or be fixed to a file in the board's folder.

```yaml
- type: image
  source: media.now.art        # a key holding a URL or path, or a literal URL/path
  fit: cover                   # cover | contain | fill
  focus: [0.5, 0.5]            # cover: the point to keep in frame, 0..1 of the picture
  align: center                # where the focus (or the picture, for contain) sits in the box
  radius: 6%                   # round the corners: pixels or a share of the shorter side
  refresh: 10m                 # re-check a URL (or re-read a local file) this often
  tint: none                   # none | mono | duotone, in the theme's colours
  credit: true                 # show `<key>.credit` when the plugin publishes it
  caption: Now playing         # small text over the bottom edge
  stale-after: 30m             # dim the last picture after this long without a good fetch
  change-animation: fade       # cross-fade on change, or `none` to swap at once
  when: media.now.art
```

`source` is a key that holds an `https://` URL or a file path, or a URL or path written directly. A relative file is looked for in the board file's folder first, then in an add-on's (pack) folder and the config's `images/` folder. A plugin that only has a picture as bytes (embedded album art, a camera frame) cannot publish it yet; it must give a URL or a file path. `text` keys holding a URL work today.

## Fit and focus

| `fit` | What it does |
|---|---|
| `cover` (default) | Fills the box, cropping the rest. `focus: [x, y]` (0 to 1 of the picture) is the point kept in frame; `align` says where that point sits in the box (default centre). Faces and subjects in album art are rarely centred. |
| `contain` | Shows the whole picture, with bars around it, placed by `align`. |
| `fill` | Stretches the picture to the box. |

`align` is `center` (default), `top`, `bottom`, `left`, `right` or a corner such as `top-right`. `radius` rounds the corners like the map's `radius`; a percent is a share of the shorter side.

The arithmetic lives in `image/fit.py` (`fitGeometry`): it gives the destination rectangle and the source crop, and `pictureFit` / `imageRect` / `sourcePoint` on the item expose the same box model for anything laid on top of the picture (the pin layer belongs to a later task).

SVG pictures are drawn through `QSvgRenderer` at the item's device resolution, so floor plans and diagrams stay crisp. Raster pictures are decoded once, EXIF-rotated and converted to sRGB, then fitted to the box's size times the device pixel ratio and kept; a repaint is one blit inside the rounded box.

## Two sizes

Pictures look the same across a room and up close. Only the text riding on the picture changes: `credit` and `caption` show at the normal size and hide when the dashboard's `density` is `near` (up close). `focus` keeps the subject in frame at any box shape.

## Empty, failed and stale

- **Before any value**, or after a failed fetch with no earlier picture: the theme's loading placeholder glyph (`[Icons] placeholder`), or nothing if `when:` hides the item.
- **A failed fetch** never clears a picture already shown. Update the source's file or URL as usual; the old picture stays.
- **Stale:** while refreshing or after a failed fetch, if `stale-after` passes without a good answer the last picture dims slightly and its age is written small in the corner. `stale-after: null` or `0` never dims.
- **Undecodable, too large or too many pixels:** an error tile naming the path (never a URL's query string or credentials). A local file over 8 MB, or a raster picture over 32 megapixels (a 40 MP file, say), is refused this way.
- **Change:** a new picture cross-fades in; the first one after loading does not animate. `change-animation: none` swaps at once, `fade 600ms` sets the time, and `wipe`, `slide` and `pop` have their own looks; the other text styles cross-fade with their duration.

## Cache, requests and privacy

Pictures fetched from URLs are kept on disk under the weather map's cache directory (`<cache>/images/`, overridden by `LEVITY_IMAGE_CACHE`), keyed by a hash of the URL rather than the URL itself. A refresh sends `If-None-Match` and `If-Modified-Since`; a `304 Not Modified` reuses the cached bytes. Only `http(s)` URLs and local files are read. A download is capped at 8 MB and a raster picture at 32 megapixels; the byte cap is checked against `Content-Length` and while reading. Fetching, decoding and fitting run on a worker thread (`image/load.py`, the weather map's `Loader`), so the dashboard never waits.

Logs name a URL without its query string or credentials (camera snapshots often carry a token in the query), and a bad URL is logged once.

## Tint

`tint: mono` maps the picture's brightness through the theme's `background`, `muted` and `text` colours; `tint: duotone` maps it through `background` and `accent`, ordered dark to light. Both keep the picture readable on an Ink or e-paper board. `tint: none` is the default.

## Trying it

The scenario `docs/design-references/scenarios/image-demo.yaml` supplies `media.now.art` and `media.now.art.credit`. The board `docs/design-references/image-fits.levity` shows all three fit modes and a tall picture with and without `focus`; its two gradient SVGs are made up and sit next to it in `docs/design-references/images/`.

```bash
poetry run LevityDash --dashboard docs/design-references/image-fits.levity
```

The code is `Modules/Displays/image/`: `item.py` reads the settings and paints, `fit.py` is the fit arithmetic and source/logging helpers (no Qt), `load.py` fetches, caches, decodes and tints.
