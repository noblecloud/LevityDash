# List or feed

`preset: feed` shows the first rows of a list that a plugin publishes as numbered slots: a title, an optional second line, a time and a small mark. It follows a source that has twelve things now and three later: each row hides itself when the count no longer reaches it or its title slot is cleared.

![A build queue: twelve queued builds up close, three upcoming, an empty queue and a queue that has not loaded](../../design-references/feed.png)

```yaml
- preset: feed
  geometry: {x: 4%, y: 8%, width: 44%, height: 60%}
  props:
    prefix: queue            # reads queue.1.title, queue.1.detail, queue.1.time, queue.1.kind ... plus queue.count
    rows: 6                  # most rows drawn at once
    title: Build queue
    time: ago                # ago | clock | until | none
    mark: kind               # a dot when the kind slot is set, or none
    more: true               # "+4 more" row when count > rows
    cycle: 8s                # optional: when count > rows, step through pages with a band
```

A full board is `docs/design-references/feed.levity` (scenario `build-queue`; `build-queue-old` for old times).

## Slots

A source publishes one key per field for each slot, and one count:

| Key | Meaning |
| --- | --- |
| `<prefix>.N.title` | The row's first line. Required: a row with no title slot is hidden. |
| `<prefix>.N.detail` | The optional second line, shown up close. |
| `<prefix>.N.time` | A timestamp (any key whose value is a time/date, such as `unit: epoch, type: datetime`). |
| `<prefix>.N.kind` | A word or mark for the row; with `mark: kind` a dot is shown when the slot has a value. |
| `<prefix>.N.url` | Reserved for a later click-through; not drawn. |
| `<prefix>.count` | How many slots are filled. `0` shows the empty line; missing means the list has not loaded. |

Slots past `count` are not blank: their rows are hidden with `when:` (so a stack closes up and a band leaves them out of its ring). A cleared slot (`None`) also hides its row. The preset reads the first `rows` slots in this step; a future real list value changes only the one slot-reading function in `lib/feed.py`.

## States

- **Rows** (`count > 0`): the list, with the rows the count reaches.
- **Empty** (`count == 0`): one muted line, `empty: Nothing new` by default, or the card's content is left empty with `hide-when-empty: true`.
- **Never loaded** (`count` missing): the theme's loading placeholder glyph (the same ellipsis a missing reading draws), not the empty line. Empty and not-arrived are different states.
- **More**: when `count > rows`, a quiet `+N more` row (`N = count - rows`) is added after the rows; `more: false` removes it.
- **Old values**: the rows are ordinary readings, so the app's own staleness rule dims them when the source stops publishing; they keep their last values (a failed poll does not clear the list). `time: ago` shows how old each row's own timestamp is. `stale-after` is accepted for the future list value; a title-bar "12 min ago" needs the source's publish time, which a numbered slot does not carry yet.

## Two sizes

| Size | What it looks like | Rows |
| --- | --- | --- |
| `close` (default) | Title and detail line, with a right-aligned time column and dots; titles fit their own row. | 6 to 10 (`rows`, default 6) |
| `room` | Title only, big, one accent dot, no detail or time; row titles join the dashboard-wide `global.title` size group. | 3 to 4 (`rows`, default 4, at most 4) |

Sizes are shares of the card (and theme tokens such as `$space_3`), never pixels. A title too long for its row is fitted down to the row's width; wrapping to a second line is not available to a preset yet.

## Paging with a band

With `cycle:` set (such as `8s`), a list longer than `rows` pages with a vertical [band](band.md): one page of rows every `cycle` seconds. A shorter list stays a plain stack, so rows that disappear close up and the last page never shows an empty gap. In this step only the first `rows` slots are built, so paging steps between them and the `+N more` row; when the list value arrives, the same band pages the real list.

## Properties

| Property | Default | Meaning |
| --- | --- | --- |
| `prefix` | `feed` | The slot prefix, such as `queue` or `feed.news`. |
| `rows` | unset | Most rows drawn at once (slots `1..rows`); unset is 6 close and 4 room. |
| `title` | unset | Header line; unset draws no header. |
| `time` | `ago` | `ago`, `until`, `clock` or `none`. Relative times are written as `12 mins ago` / `in 12 mins`; `clock` uses `timeFormat` (strftime, default `%-I:%M`). |
| `timeFormat` | `%-I:%M` | strftime format of the time column when `time: clock`. |
| `mark` | `kind` | `kind` shows a small accent dot on a row whose `.kind` slot is set; `none` leaves the mark column out. |
| `more` | `true` | Add the `+N more` row when `count > rows`. |
| `cycle` | unset | Page a long list with a band every this duration (for example `8s`); unset never cycles. |
| `empty` | `Nothing new` | Muted line when `count == 0`. |
| `hide-when-empty` | `false` | Leave the card's content empty when `count == 0`; a never-loaded card still shows its placeholder. A border added on the use stays. |
| `stale-after` | unset | Reserved for the list value; see **States**. |
| `size` | `close` | `close` or `room`. |
| `spacing` | `1.5%` | Space between rows, as a share of the card. |
| `padding` | `$space_3` | Padding between the card edge and its content. |
| `titleHeight` | `0.55cm` | Height of the card header line. |
| `titleGroup` | `global.title` | Size group of the row titles across the room. |
| `titleColor`, `rowColor` | `$muted`, `$text` | Colours of the header and row titles. |
| `detailColor`, `timeColor`, `markColor` | `$muted`, `$faint`, `$accent` | Colours of the detail line, time column and mark. |
| `titleFont`, `detailFont` | `$display`, `$body` | Fonts of the title and of the detail/time columns. |

## Writing the source

A plugin clears the slots it no longer fills by publishing `None` for them and lowers `<prefix>.count`; never publish `0` or a word for a missing reading. `docs/config/plugins/` documents each plugin's keys, and a scenario with made-up values is in `docs/design-references/scenarios/build-queue.yaml`. A real list value is planned in `docs/tasks/data-model-multi-domain.md`; the board file does not need to change when it lands.
