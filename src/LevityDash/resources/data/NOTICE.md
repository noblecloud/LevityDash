# Sky data

## stars.npy

Every star of visual magnitude 8.0 and brighter (41,486 stars) from the **HYG database** v4.4 (Hipparcos, Yale Bright
Star and Gliese catalogues combined) by David Nash / astronexus, https://codeberg.org/astronexus/hyg, licensed under
the Creative Commons Attribution-ShareAlike 4.0 International licence (CC BY-SA 4.0,
https://creativecommons.org/licenses/by-sa/4.0/). This file is an adaptation, under the same licence: the Sun was
dropped and each star was reduced to J2000 right ascension, declination, V magnitude and B-V colour index, quantised
and packed into six bytes (see `catalog()` in `lib/skymap.py`), sorted brightest first.

## milkyway.jpg

The Milky Way from **Deep Star Maps 2020**, NASA/Goddard Space Flight Center Scientific Visualization Studio
(https://svs.gsfc.nasa.gov/4851), built from Gaia DR2 data: ESA/Gaia/DPAC. The 4k galactic-coordinate map
(`milkyway_2020_4k_gal.exr`) was cropped to galactic latitude +50 to -50 degrees and written as an 8-bit JPEG with an
asinh stretch (`MW_STRETCH`, `MW_TOP` in `lib/ui/colors/starsky.py` undo it). NASA imagery is not copyrighted; ESA
Gaia data is used under its terms of use with the credit above.

## moon.npz

The moon from NASA's **CGI Moon Kit**, NASA/Goddard Space Flight Center Scientific Visualization Studio
(https://svs.gsfc.nasa.gov/4720): the LRO/LROC colour mosaic (`lroc_color_2k.jpg`) and the LRO/LOLA elevation map
(`ldem_4.tif`). Both were reprojected to an azimuthal-equidistant picture about the sub-Earth point, 105 degrees out,
the colour turned into an illustrated albedo and the elevation band-passed to the scale of big craters
(`devtools/make_moon_texture.py`). NASA imagery is not copyrighted.

# Radar basemap

The aircraft radar's optional basemap (`plot: radar`, `basemap:` in a polar item) draws vector data fetched at run
time and cached under the user cache directory. No map data is committed to this repository, and no coordinates of a
real display are recorded here.

## Natural Earth

Land, coastline and admin-0/admin-1 boundary lines are **Natural Earth** 1:10m vectors, from
https://www.naturalearthdata.com/ (mirrored as GeoJSON by the `nvkelso/natural-earth-vector` project,
https://github.com/nvkelso/natural-earth-vector). Natural Earth is in the **public domain**: no permission is needed
and no credit is required, though "Made with Natural Earth" is the customary acknowledgement.

## OpenStreetMap

The `roads` level fetches major roads (motorway, trunk, primary and, at close range, secondary) from the
**OpenStreetMap** Overpass API. OpenStreetMap data is © OpenStreetMap contributors and is made available under the
**Open Database License (ODbL) 1.0**, https://www.openstreetmap.org/copyright. The radar prints
"© OpenStreetMap contributors" small in the corner whenever a road is drawn. The fetched ways are stored as geometry
in the user's own cache, not redistributed with this application.

Requests send a named `User-Agent` (`LevityDash-basemap/1.0`), fetch once per radar centre and range, and refresh at
most weekly. `LEVITY_BASEMAP_CACHE` moves the cache for a test or a read-only home.

## moon_realistic.npz

The moon the clock draws with `look: realistic` (`lib/moonrealistic.py`), from NASA's **CGI Moon Kit**, NASA/Goddard
Space Flight Center Scientific Visualization Studio (https://svs.gsfc.nasa.gov/4720): the LRO/LROC colour mosaic
(`lroc_color_16bit_srgb_4k.tif`) and the LRO/LOLA elevation map (`ldem_16_uint.tif`), reprojected to a 512 px
azimuthal-equidistant picture about the sub-Earth point and reduced to colour plus east and north slopes
(`devtools/make_moon_realistic.py`). NASA imagery is not copyrighted.
