# Keyline additions

The 10 glyphs in `kl:` that Keyline Icons does not have (`cloud-sun-snow`, `cloud-moon-snow`, `cloud-sun-sleet`, `cloud-moon-sleet`, `cloud-sun-fog`, `cloud-moon-fog`, `cloud-snow-wind`, `tornado`, `hurricane`, `ellipsis`), as centreline sources for the draw-icons skill (https://github.com/ronykax/skills, Apache-2.0).

`icons.yaml` holds the style rules (24 grid, stroke 2, round caps and joins, circular corners), matched to Keyline's own icons. The clouds and sun/moon arcs are copied from Keyline's `cloud-sun-rain` and `cloud-moon-rain` (MIT, see `../../LICENSES.md`).

To change one: edit its source, run the skill's `lint` and `render`, then regenerate the pack map:

	python src/LevityDash/devtools/import_svg_pack.py <built svg folder> src/LevityDash/resources/icons/maps/keyline-weather.toml --prefix kl --name "Levity Weather Vectors (Keyline Icons subset)" --style stroke --stroke 2

then re-append the `[kl.aliases]` table (the importer does not write it).
