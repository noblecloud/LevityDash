# Moon

`type: moon` draws the Moon at today's phase, turned as it looks from where you are. `look` picks how it is drawn.

```yaml
- type: moon
  look: realistic      # flat (default) | realistic
  brightness: 1.0
  fade: 0.7
```

`flat` is the plain lit disc. `realistic` is NASA's surface (CGI Moon Kit, public domain) with the real crater relief,
lit from the sun's direction, with a soft terminator and blue earthshine on a thin crescent. The settings below only
apply to `realistic`.

| property | range | default | what it does |
|---|---|---|---|
| `brightness` | 0.5 to 1.5 | 1.0 | gain on the lit face |
| `contrast` | 0.5 to 1.8 | 1.0 | how far the dark seas and bright highlands are pulled apart |
| `warmth` | -1 to 1 | 0 | cool (blue) to warm (cream) |
| `softness` | 0 to 2 | 1.5 | how gradually the surface turns dark towards the terminator |
| `fade` | 0.2 to 1.5 | 0.7 | how gently the lit face fades into the sky; higher is longer and softer |
| `earthshine` | 0 to 3 | 1.0 | the blue glow of the dark side, visible on thin phases over a dark sky |
| `detail` | 0 to 2 | 1.0 | crater relief |

The picture is made at the screen's own resolution once for each phase, size and look, so drawing it costs one image
paint. The code is `lib/moonrealistic.py` (Qt-free, numpy); the texture is `resources/data/moon_realistic.npz`,
baked by `devtools/make_moon_realistic.py`.
