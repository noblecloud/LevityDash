## JSON

Turns any web address that answers in JSON into keys. You say which part of the answer is which key, and no code is needed. It suits a router, a NAS, a status page, a home server or a small device that nobody has written a plugin for.

The plugin is off until you turn it on. Everything is in one file, with a section for each address you want asked:

```toml
# CONFIG_DIR/plugins/JSON.toml
[plugin]
enabled = true

[sources.cpython]
url = "https://api.github.com/repos/python/cpython"
interval = 900

[sources.cpython.keys]
"github.cpython.stars"  = { path = "stargazers_count", unit = "number", title = "Stars" }
"github.cpython.issues" = { path = "open_issues_count", unit = "number", title = "Open issues" }
"github.cpython.pushed" = { path = "pushed_at", unit = "time", title = "Last push" }
```

A board can use `github.cpython.stars` like any other key.

An address that wants a token, here one sensor of a Home Assistant on the same network. The token is read from the environment, so it is not in the file:

```toml
[sources.freezer]
url = "http://homeassistant.local:8123/api/states/sensor.freezer_temperature"
interval = 60
bearer = "env:HOME_ASSISTANT_TOKEN"

[sources.freezer.keys]
"home.freezer.temperature" = { path = "state", unit = "c", title = "Freezer" }
```

If the sensor is away, Home Assistant answers `unavailable`. That does not fit a temperature, so the board shows no reading until a number comes back.

### Settings of a source

| Setting | Default | |
| --- | --- | --- |
| `url` | none | starts with `http://` or `https://` |
| `interval` | `300` | seconds between two requests, 1 or more |
| `keys` | none | the keys in the answer, below |
| `query` | none | `{ limit = 5 }`, added to the address |
| `headers` | none | `{ X-Api-Key = "env:NAS_KEY" }` |
| `bearer` | none | a token, sent as `Authorization: Bearer ...` |
| `username`, `password` | none | basic login |
| `method` | `GET` | `POST` when there is a `body` |
| `body` | none | a table is sent as JSON, text as it is |
| `timeout` | `15` | seconds to wait for an answer |
| `verify-tls` | `true` | `false` accepts a certificate a device on your network signed itself |
| `history` | `true` | `false` keeps the raw answers out of the saved history |
| `answer` | `"json"` | `"text"` reads a page with patterns, below |
| `enabled` | `true` | `false` skips this source |

Any text in the file may be `env:NAME`, which reads the environment variable `NAME`. Neither a token nor the part of an address after the `?` is ever written to the log.

### Settings of a key

The name is words with dots between them. A name that weather plugins use too, such as `environment.temperature.temperature`, makes this one more source for that key.

| Setting | |
| --- | --- |
| `path` | where the value is in the answer |
| `unit` | `"c"`, `"W"`, `"%"`, `"kWh"`, `["mi", "hr"]`, or `"number"` (no unit), `"text"`, `"time"`, `"bool"` |
| `title` | the name a board shows |
| `scale`, `offset` | the value times `scale`, plus `offset`: `scale = 0.001` for milliwatts |
| `map` | words into values: `{ running = true, stopped = false }` with `unit = "bool"` |
| `fraction` | `true` when a percentage comes as 0.458 rather than 45.8 |
| `type`, `description` | rarely needed: the kind of measurement, and a note |

Paths:

| Path | Finds |
| --- | --- |
| `status` | a field |
| `data.items[0].temp` | fields and places in a list; `[-1]` is the last |
| `disks[name=root].used` | the first item of a list whose `name` is `root` |
| `load["1.min"]` | a field with a dot or a space in its name |
| `jobs[#]` | how many items there are |

To find a path, open the address in a browser or with `curl` and follow the names down.

### Pages that are not JSON

With `answer = "text"`, each key has a `pattern` (a regular expression) instead of a `path`. The first group in brackets is the value:

```toml
[sources.printer]
url = "http://printer.local/status.html"
answer = "text"

[sources.printer.keys]
"printer.toner" = { pattern = 'Black toner:\s*(\d+)', unit = "%", title = "Toner" }
```

A page can change its layout at any time, so prefer JSON where there is any.

### When something is wrong

A source or key that is written wrong is named in the log and left out, and the others run. A path that finds nothing, or a value that does not fit its unit, shows as no reading and is logged once. When an address does not answer, the last readings stay and the plugin tries again, waiting longer each time up to five minutes. Changes to the file are read when the plugin starts: turn it off and on in the Plugins menu, or restart.
