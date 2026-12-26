# Spotlight

A spotlight shows one item big and the others small beside it, and they take turns being the big one. The small ones are
layouts of their own with less in them, not shrunken copies.

```yaml
- type: spotlight
  side: right         # where the small ones wait: right (default), left, top or bottom
  share: 68%          # how much of the length the big one takes
  gap: 1%             # space between tiles, a share of the spotlight's length
  slots: 4            # how many small ones are in view; the rest wait out of sight
  cycle: 14s          # how long each one stays big
  transition: 1.1s    # how long a change takes (0 changes at once)
  bounce: 0.35        # 0 to 1
  hold: 5s            # a `sticky:` must last this long before it takes the big place
  geometry: {x: 25%, y: 2%, width: 73%, height: 66%}
  items:
    - name: rain
      when: environment.precipitation.precipitation > 0
      sticky: environment.precipitation.precipitation > 0
      items:
        - {name: big, type: group, border: $tile, items: [...]}
        - {name: small, type: group, border: $tile, items: [...]}
    - name: wind
      items: [...]
```

## The two layouts

Give each item two children named `big` and `small`. The spotlight sets their size, so neither needs a `geometry`; lay
their contents out in shares of them. An item without a `small` is only ever seen big. Put the card (`border:`) on each
of the two rather than on the item: the change stretches the card and blends what is on it.

## Whose turn it is

The small ones stand in the order they come up, the next one first. The one that steps down goes to the end of the queue.

- `when:` on an item takes it out while it is false; the others close up.
- `sticky:` gives an item the big place out of turn and keeps it there while it holds. If several are sticky, they take turns among themselves.
- `cycle: 0` never rotates: the first item stays big until a `sticky:` one takes over.
- `cycle-offset` works as in a [switch](switch.md).

## Cost

Both layouts keep their size and are laid out once. A change draws each tile that moves into a picture and moves the
pictures, over the spotlight's own area; between changes it does nothing.

`HouseholdSpotlight` in the templates is a whole board built around one.
