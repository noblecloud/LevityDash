# 41-plugin-base-class

## Inputs
- Brief: `.tasks/41-plugin-base-class/task.md`

## Done
- `lib/plugins/api.py`: `Key`, `SourcePlugin`, `PollingPlugin`, `Http`; Host, Mock, Astronomy and Aircraft moved onto it.
- `None` clears a reading on every display (text, gauge, bars, polar, radar, map conditions, remote frontends). A bad value costs one log line.
- Host published percentages as fractions, so 45.8 % showed as 0 %. Fixed.
