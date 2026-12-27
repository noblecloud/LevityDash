# Liquid clock

The time in goopy ferrofluid digits. There is no font: each digit is a string of liquid balls, so the liquid can pool and
run into the next number when the minute changes.

```yaml
- type: liquid-clock
  geometry: {x: 3%, y: 3%, width: 40%, height: 20%}
  fluid: black
```

The item draws the fluid and its contact shadow and nothing else (the shadow reaches a little past the item's rectangle). Put it on a card (a `group` with a `border`) to give it
a dish to lie in, and name the card's colour in `ground` so the liquid reflects it. The digits keep their proportion (3 to 1)
and are centred in the item.

| Key | Default | What it does |
|---|---|---|
| `fluid` | `black` | `black` (a near mirror), `white` (porcelain), `orange` (enamel), or a colour or `$token` for an enamel of that colour. `$liquid` is the theme's choice (the `ceramic` themes: black by day, white at night; a dashboard's `vars: {liquid: orange}` changes it). |
| `ground` | by theme | The colour of the dish the liquid reflects. Unset: `#e0e4eb` on a light theme, `#14171e` on a dark one. |
| `format` | `%-I:%M` | A `strftime` format; digits and `:` are drawn. `%H:%M` for 24 hours. No seconds. |
| `change` | `true` | The liquid moves into the new time. `false` switches at once. |
| `duration` | `2.4` | Seconds the change takes (0.5 to 8). |
| `light` | `sun` | `sun`: the lamp the ceramic cards cast their shadows from, in steps of 10 degrees and kept above the horizontal; a low lamp at night. A number is the direction of the light on the screen in degrees: 225 is top left, 270 straight above. |

The time is the system's local time, as for `type: clock`.

## What it costs

Nothing runs between minutes. A few seconds after a change the next one is made on a low-priority thread and kept as
pictures of the digits that move; at the minute they are copied to the screen, 30 a second. If they are not ready (a slow
machine, a window just resized) the old time cross-fades into the new one instead. The pictures are dropped after they are
shown.

For a clock 760 by 240 pixels on the screen: a still takes about 0.15 s on one core, one changing digit about 40 ms a
frame (3 s for the change, 16 MB held until played), and 9:59 to 10:00, where every digit moves, about 12 s and 50 MB. A
larger clock gets fewer frames so it holds no more than about 100 MB, and past 1630 pixels wide the picture is stretched.
