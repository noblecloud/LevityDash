## Resume point — 2026-12-03

Claimed by Hermes (Blask) after picking up from Claude.

- Task brief: `.tasks/15-sky-brightness-finish/task.md` (authoritative).
- Fixed the malformed frontmatter (a stray `version: 2` line before `---` blocked `tasks claim`).
- Code: `src/LevityDash/lib/ui/colors/starsky.py`; history #398/#399/#400 in the brief.
- Next: render loop (luminosity 1/2/4, Venus + moon in view) before touching numbers; then fix whitening scope, bloom growth law, planet size cap, moon disc.
- Delivery: branch `fix/sky-brightness-cores` off `dev`, PR, squash-merge once green, then redeploy to the display.
