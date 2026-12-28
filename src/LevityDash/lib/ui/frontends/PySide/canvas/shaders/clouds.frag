#version 440

QC_INCLUDE "customfrag.glsl"

// Volumetric cloud sky (spike). Three layers, each with its own cover and cloud type:
//   low  (raymarched): 0 cumulus, 1 stratocumulus, 2 stratus, 3 cumulonimbus
//   mid  (raymarched): 0 altocumulus, 1 altostratus
//   high (thin sheet): 0 cirrus, 1 cirrostratus, 2 cirrocumulus
// Plus sun glow, 22 degree halo and lens ghosts. Time comes from the host (data4.w), not iTime.
//
// data1 = (width px, height px, wispiness 0..2, view: round(span km * 10) * 1000 + tilt deg + 100)
// data2 = (sun azimuth rad from the view direction, sun elevation rad, wind direction rad (+ 8 pi per tenth of `cloud-atmosphere`, see ATMOS), wind speed)
// data3 = (low cover, mid cover, high cover, storm 0..1)
// data4 = (low type + 4 * mid type + 8 * high type + 100 * mode, a, b, time s)
//
// Mode 0 draws the sky; mode 2 only the clouds, premultiplied over nothing (the app draws its own sky under
// them). Mode 1 draws one straight contrail segment as a stroke over it: data4.y and .z are
// its ends in pixels ((x + 1024) * 4096 + y + 1024, head first), data1.z the seconds since the aircraft
// passed each end (head * 4096 + tail), data2.w the contrail life and wind (life s * 1000 + speed * 100).
// The clouds below the contrail are marched cheaply so they hide it. A contrail is lit as a small cloud (see `contrail` below): data3.w
// also carries flags above 2 (bit 0 the trail's head segment, bit 1 its tail), strokes overlap by CT_E km and cross-fade.
//
// Light cache (opt-in, `[Sky] cloud-light-cache`): modes 3 (overlay) and 4 (full sky) do not draw the sky but bake it a
// volume of per-cell light for each raymarched layer, into a 1152 x 768 picture (a 96 x 48 x 96 voxel grid per layer, the
// slices tiled 12 across; layer 1 below layer 0): R = optical depth towards the sun as 1 / (1 + 0.24 tau) (tau includes the
// extinction; nonlinear, so thick interiors keep their detail), G = how much sky is visible
// upwards, B = how open the cell is to its neighbours, A = the densest of the cell and its neighbours (the march skips cells
// where it is 0). The next frame sets that picture as the fill's image pattern before this brush (so it is `tex`) and the march
// reads it instead of tracing a ray to the sun at every step. Mode 5 bakes a tileable noise tile (96 slices of 96 x 96, tiled 12
// across and 8 down, 16 lattice cells per tile; R value noise, G Worley, B and A the same two one slice further on, so a read is one fetch); the host puts it under
// the light in one 1152 x 2304 picture (light rows 0..767, noise rows 768..1535, second light page rows 1536..2303) and `worley` reads
// the noise instead of hashing (27 hashes a call) when the cache is on (`vnoise` too in the NOISE_TILE build, flag bit 6).
// The second page (modes 6 and 7, the same grid, baked with the first): R the illuminated mass of the cell and its surroundings (sunlit
// density, for light from neighbours), G the light from below (how much open ground the cell sees, for the ground bounce),
// B the crease probe (density a little towards the viewer and up, one fetch instead of a density sample in the march). During a light bake (modes 3 and 4) `tex` is the noise picture alone. In modes 0 and 2, data1.w / 100000 carries the flags (bit 0 cache
// on, bit 1 picture stored bottom up, realism * 10 from bit 2 up) and data1.z / 4 the seconds-ish since the bake (1/1000 T).
// Parts switched OFF (modes 0 and 2 and the bakes, never contrails): data3.w = storm + 2 * F, F = the sum of DIS_ bits below (0: everything on, the
// shader's behaviour before the switches existed). Float32 holds F exactly; the storm loses precision only once a bit is set (F = 511: 6e-5).

// Fluid tile (opt-in, side view only, `[Sky] cloud-fluid` 0..1): data2.w = wind speed (0..3) + 4 * round(cloud-fluid * 10), so the speed keeps its
// place and the strength rides on whole units of 4 (modes 0 and 2 and the bakes; never contrail strokes, whose data2.w is packed another way). 0 is
// the old shader, byte for byte. `tex` then holds a 512 x 512 tile at canvas rows 0..511 (the side view uses nothing else of the light picture's top
// page): a periodic 3D field, 64 slices of 64 x 64 in 8 x 8 cells (`devtools/sky_clouds/make_fluid_tile.py`: a small Navier-Stokes run folded a scalar
// into filaments), R the scalar (0..1, uniform), GBA a smooth divergence-free vector. It shapes DENSITY only (`fluidAt`): it warps the sampling
// of the billows and erodes the thin edge of a heap, and gives the high sheet fibres; the light reads the same density, nothing is painted on it.

// Quality knobs (compile time). Every Q_ name below keeps the value the shader has always had unless the host defines it before this
// file: Qt never does (so its output is unchanged), the wgpu engine (tools/skyrender) defines the set of a `[Sky] cloud-quality` preset.
// The first group is the cost of a march, the second the detail it keeps. See README of tools/skyrender and CLAUDE.md "Sky quality".
#ifndef Q_MARCH_MAX
#define Q_MARCH_MAX 320      // iteration cap of one layer's march
#endif
#ifndef Q_STEPS_MID
#define Q_STEPS_MID 48       // march steps over the mid layer's slab (the step is the slab length / steps, between Q_DT_MIN and Q_DT_MAX km)
#endif
#ifndef Q_STEPS_LOW
#define Q_STEPS_LOW 64       // the same for cumulus and cumulonimbus
#endif
#ifndef Q_STEPS_LOW_FLAT
#define Q_STEPS_LOW_FLAT 40  // and for stratocumulus and stratus
#endif
#ifndef Q_DT_MIN
#define Q_DT_MIN 0.04
#endif
#ifndef Q_DT_MAX
#define Q_DT_MAX 0.15
#endif
#ifndef Q_COARSE
#define Q_COARSE 3.0         // stride multiplier through empty air (no light cache)
#endif
#ifndef Q_SHADOW_STEPS
#define Q_SHADOW_STEPS 5     // density samples along the ray to the sun (no light cache)
#endif
#ifndef Q_CHEAP_FAR
#define Q_CHEAP_FAR 0.85     // beyond this FAR (0 near .. 1 far) the density is the cheap one; lower = more cheap samples
#endif
#ifndef Q_FBM_MAX
#define Q_FBM_MAX 6          // octave caps of fbm and billow
#endif
#ifndef Q_BILLOW_MAX
#define Q_BILLOW_MAX 5
#endif
#ifndef Q_CU_OCT
#define Q_CU_OCT 3           // octaves of the cumulus body's billow (full density)
#endif
#ifndef Q_CU_FINE
#define Q_CU_FINE 1          // 1: the two finer lump scales of cumulus; 0: skip them
#endif
#ifndef Q_ERODE
#define Q_ERODE 1            // 1: edge erosion with Worley fbm (wispy, torn edges); 0: none
#endif
#ifndef Q_NAT
#define Q_NAT 0              // 1/2: the natural cumulus build below (2: billows at several sizes, each carrying smaller ones) (needs Q_NATURAL strength > 0)
#endif
#ifndef Q_EDGE
#define Q_EDGE 0.0           // natural cumulus: > 0 drops the thin density fringe so clumps get a crisp outline (strength; ~1 normal)
#endif
#ifndef Q_BODY
#define Q_BODY 0.0           // natural cumulus: > 0 breaks the whole body into denser and thinner lumps so light and shadow have texture to catch (strength, ~1)
#endif
#ifndef Q_BODY_FREQ
#define Q_BODY_FREQ 6.0      // size of the body's lumps (lower = bigger)
#endif
#ifndef Q_COV_TURN
#define Q_COV_TURN 0       // 1: turn each octave of the coverage field (no lattice line through a mass); moves every cloud, so it is opt-in
#endif
#ifndef Q_HYB
#define Q_HYB 0.0           // old cumulus kept as it is, plus a few big soft folds, a little billow at the lit edges and creases inside the body (strength; ~1)
#endif
#ifndef Q_HYB_FREQ
#define Q_HYB_FREQ 4.2      // size of the middle folds of Q_HYB (lower = bigger); the fine chunks are about 2x and 3.7x this
#endif
#ifndef Q_AMB
#define Q_AMB 1.0            // multiplier of the sky light inside clouds: lower = darker shadow sides, more light-to-shadow contrast
#endif
#ifndef Q_FINE_TOP
#define Q_FINE_TOP 0.0   // with Q_NAT=2: strength of the fine solid-clump texture laid over the billows
#endif
#ifndef Q_BUMP
#define Q_BUMP 0.0    // lobes that displace the cumulus surface (needs Q_TALL for the height); 1.0 = full
#endif
#ifndef Q_STEEP
#define Q_STEEP 10.0  // with Q_BUMP: how steeply density rises just inside the surface
#endif
#ifndef Q_SPH
#define Q_SPH 0.0     // cumulus as a union of spheres at three sizes (a real 3D lumpy surface); replaces the dome density
#endif
#ifndef Q_SPH_CELL
#define Q_SPH_CELL 1.9   // with Q_SPH: size in km of the grid the big heaps sit on (smaller = more, smaller heaps)
#endif
#ifndef Q_SPH_W1
#define Q_SPH_W1 1.6     // with Q_SPH: frequency of the largest billow octave
#endif
#ifndef Q_DBG
#define Q_DBG 0
#endif
#ifndef Q_EXT
#define Q_EXT 1.0       // with Q_SPH: extinction multiplier (more = a thinner skin the light and the eye stop in)
#endif
#ifndef Q_SPH_WM
#define Q_SPH_WM 1.1     // with Q_SPH: frequency of the medium heaps (1/freq = their size in km)
#endif
#ifndef Q_SPH_MED
#define Q_SPH_MED 0.5    // with Q_SPH: how far the medium heaps push the surface (km)
#endif
#ifndef Q_SPH_GAPS
#define Q_SPH_GAPS 0.0   // with Q_SPH: depth of the valleys between the medium heaps (km); 0 = none
#endif
#ifndef Q_SPH_CALM
#define Q_SPH_CALM 1.0   // with Q_SPH: share of the fine octaves left in the calm patches (1 = same everywhere)
#endif
#ifndef Q_HEAP
#define Q_HEAP 0          // 1: the heaped cumulus of `marchHeap` in place of the usual one (for a leaned-over view)
#endif
#ifndef Q_HEAP_CELL
#define Q_HEAP_CELL 8.5   // km between clouds
#endif
#ifndef Q_HEAP_REACH
#define Q_HEAP_REACH 0.75 // km the billows can push out of the bare puffs
#endif
#ifndef Q_HEAP_SOFT
#define Q_HEAP_SOFT 0.16  // km over which a surface goes from air to full cloud
#endif
#ifndef Q_HEAP_OUT
#define Q_HEAP_OUT 0.09    // km a fully soft edge starts further out, so the cover stays what the forecast says
#endif
#ifndef Q_HEAP_EDGE
#define Q_HEAP_EDGE 0.0   // 0..2: how softly the edges melt into the sky (`[Sky] cloud-side-edge`): a wider, thinner rim around the same shapes
#endif
#ifndef Q_HEAP_EXT
#define Q_HEAP_EXT 18.0   // extinction per km
#endif
#ifndef Q_HEAP_SUN
#define Q_HEAP_SUN 1.0
#endif
#ifndef Q_HEAP_SMOOTH
#define Q_HEAP_SMOOTH 0.5  // 0..1: how smooth the surface is (`[Sky] cloud-side-smooth`): the small billows and the folds of the underside fade, the big shapes stay
#endif
#ifndef Q_FLUID_FREQ
#define Q_FLUID_FREQ 0.13    // with `cloud-fluid`: tile periods per heap unit (0.13: one period every ~7.7 units, so the tile does not repeat inside a cloud)
#endif
#ifndef Q_FLUID_WARP
#define Q_FLUID_WARP 0.22    // with `cloud-fluid`: how far (heap units) the tile's vector moves the billows' sampling at a thin edge
#endif
#ifndef Q_FLUID_ERODE
#define Q_FLUID_ERODE 0.20   // with `cloud-fluid`: depth (heap units) the tile carves out of a thin edge where its scalar is low
#endif
#ifndef Q_FLUID_ADD
#define Q_FLUID_ADD 0.36     // with `cloud-fluid`: depth (heap units) of the soft filaments the tile's high values draw out of the rim
#endif
#ifndef Q_FLUID_DECK
#define Q_FLUID_DECK 0.3     // with `cloud-fluid`: the share of the filaments a deck (stratocumulus, altocumulus) takes; more grows its patches and moves the approved layout
#endif
#ifndef Q_FLUID_CIRRUS
#define Q_FLUID_CIRRUS 0.85  // with `cloud-fluid`: how far the tile breaks the high sheet into fibres (0..1 of its thin part)
#endif
#ifndef Q_HEAP_LITE
#define Q_HEAP_LITE 0     // 1: the same shapes and light from far fewer samples, for an old GPU (`[Sky] cloud-side-quality = light`)
#endif
#ifndef Q_HEAP_RELIEF
#define Q_HEAP_RELIEF 1.8  // how much light the lumps of a shaded storm wall catch against its hollows
#endif
#ifndef Q_HEAP_TEAR
#define Q_HEAP_TEAR 0.45  // km the dry air bites out of the thin parts (gaps, torn edges)
#endif
#ifndef Q_HEAP_BELLY
#define Q_HEAP_BELLY 1.0  // how far the underside hangs in lobes
#endif
#ifndef Q_HEAP_FOLD
#define Q_HEAP_FOLD 0.48  // how dark the folds of the underside go
#endif
#ifndef Q_HEAP_SKY
#define Q_HEAP_SKY 1.0
#endif
#ifndef Q_LOBES
#define Q_LOBES 1.0      // with Q_SPH: shading of the small lobes (an even layer of it reads as a texture filter, so keep it low)
#endif
#ifndef Q_HEAPS
#define Q_HEAPS 0.0      // with Q_SPH: how much shading the medium heaps get from their own facing (0 = none, 1 = full)
#endif
#ifndef Q_SPH_FINE
#define Q_SPH_FINE 1.0  // with Q_SPH: strength of the three finer billow octaves (0 = only the big heaps, much cheaper)
#endif
#ifndef Q_STEEP2
#define Q_STEEP2 7.0  // with Q_SPH: density rise per km just inside the surface
#endif
#ifndef Q_TALL
#define Q_TALL 0.0   // tall stacked-billow cumulus (1.2 is about a third taller); for side-on views
#endif
#ifndef Q_HYB_SOLID
#define Q_HYB_SOLID 0
#endif
#ifndef Q_HYB_FINE
#define Q_HYB_FINE 0.55     // strength of the fine chunks of Q_HYB (they read as fur when too strong)
#endif
#ifndef Q_HYB_CREASE
#define Q_HYB_CREASE 0.17   // how dark the creases between the folds get inside the body (too much reads as splotches)
#endif
#ifndef Q_HYB_FOLD
#define Q_HYB_FOLD 0.16     // how deep the big soft folds carve
#endif
#ifndef Q_MOT_V
#define Q_MOT_V 0.2
#endif
#ifndef Q_MOT_W
#define Q_MOT_W vec4(0.15, 0.2, 0.25, 0.2)   // weights of the five mottling scales of Q_HYB (big .. small)
#endif
#ifndef Q_NATURAL
#define Q_NATURAL 1.0        // >0: Perlin-Worley base, curl-like warp and an edge-weighted Worley carve for cumulus (strength; 0 = the old value-noise build)
#endif
#ifndef Q_CLUMP
#define Q_CLUMP 0.0          // >0: the fringe of cumulus breaks into small, semi-detached clumps (strength; 0 = off, the old look)
#endif
#ifndef Q_CLUMP_FREQ
#define Q_CLUMP_FREQ 11.0    // size of those clumps (higher = smaller)
#endif
#ifndef Q_TEX_OCT
#define Q_TEX_OCT 3          // octaves of the texture inside cumulus and stratocumulus
#endif
#ifndef Q_CT_VIS
#define Q_CT_VIS 7           // samples the contrail's "clouds below hide it" walk takes per layer
#endif
#ifndef Q_CT_SUN
#define Q_CT_SUN 3           // samples of a contrail's optical depth towards the sun
#endif

float hash13(vec3 p) {
    p = fract(p * 0.1031);
    p += dot(p, p.zyx + 31.32);
    return fract((p.x + p.y) * p.z);
}

float vnoiseP(vec3 x) {
    vec3 i = floor(x);
    vec3 f = fract(x);
    f = f * f * (3.0 - 2.0 * f);
    return mix(mix(mix(hash13(i), hash13(i + vec3(1, 0, 0)), f.x),
                   mix(hash13(i + vec3(0, 1, 0)), hash13(i + vec3(1, 1, 0)), f.x), f.y),
               mix(mix(hash13(i + vec3(0, 0, 1)), hash13(i + vec3(1, 0, 1)), f.x),
                   mix(hash13(i + vec3(0, 1, 1)), hash13(i + vec3(1, 1, 1)), f.x), f.y), f.z);
}

// Light cache and noise tile state (see the header). Set in main().
int CACHE = 0;
bool CFLIP = false;
float CDT = 0.0;      // T since the bake
const int DIS_SILVER = 1, DIS_ORDERS = 2, DIS_NEIGH = 4, DIS_OCCL = 8, DIS_BOUNCE = 16, DIS_RELIEF = 32, DIS_SELF = 64, DIS_GRAIN = 128, DIS_HALO = 256;
float ATMOS = 0.0;    // `cloud-atmosphere` 0..1, from the wind angle's turns (main; see the atmosphere block before main)
float WINDA = 0.0;    // the wind's own angle
int DIS = 0;          // parts turned off (data3.w, see the header): realism's parts, the grain, the sun and halo
bool off(int bit) { return (DIS & bit) != 0; }
float R_SILVER = 0.0, R_ORDERS = 0.0, R_NEIGH = 0.0, R_OCCL = 0.0, R_BOUNCE = 0.0, R_RELIEF = 0.0;  // REAL, or 0 for a part that is off
bool SELFSH = false;  // near-field self-shadow: realism on and the part not off
float REAL = 0.0;     // realism 0..1: scattering orders, forward lobe, neighbour light, ground bounce, back-lit relief (no air shafts: world-space ones drew as parallel streaks in the upward view; a screen-space pass is planned)
float FLUID = 0.0;    // `cloud-fluid` strength 0..1 (data2.w, see the header); only read where Q_HEAP is 1
bool NTILE = false;   // value noise from the noise tile too (flag bit 6, `[Sky] cloud-noise-tile`)
vec2 CRES = vec2(1.0);
float CSPAN = 5.0, CTILT = 0.0;
vec3 CLO = vec3(0.0), CHI = vec3(1.0);  // the current layer's cache box, km
const float CNX = 96.0, CNY = 48.0, CNZ = 96.0, CCOLS = 12.0, CLAYER_ROWS = 384.0;
const float NT = 96.0, NP = 16.0;  // the noise tile: texels a side, lattice cells a side
vec2 TEXSZ = vec2(1152.0, 2304.0);  // the picture `tex` is
float NOFF = 768.0;                 // the row where the noise tile starts in it
const float PAGE2 = 1536.0;         // the row where the second light page starts in it

// One texel of the noise tile, by integer coordinates; the tile wraps.
vec4 noiseTexel(int k, ivec2 t) {
    int kk = (k + 96) % 96;
    ivec2 w = ivec2((t.x + 96) % 96, (t.y + 96) % 96);
    int x = (kk % 12) * 96 + w.x;
    int y = (kk / 12) * 96 + w.y + int(NOFF);
    if (CFLIP) y = int(TEXSZ.y) - 1 - y;
    return texelFetch(tex, ivec2(x, y), 0);
}

// One slice, bilinear, at texel coordinates u (texel i has its centre at i). Inside the slice the hardware filter does it; across
// the slice's edge the four texels are fetched and wrapped by hand, so a tile never bleeds into its neighbour in the picture.
vec4 noiseSlice(int k, vec2 u) {
    if (u.x >= 0.0 && u.y >= 0.0 && u.x < NT - 1.0 && u.y < NT - 1.0) {
        int kk = (k + 96) % 96;
        vec2 px = vec2(float(kk % 12) * NT, float(kk / 12) * NT + NOFF) + u + 0.5;
        vec2 uv = px / TEXSZ;
        if (CFLIP) uv.y = 1.0 - uv.y;
        return texture(tex, uv);
    }
    vec2 f = floor(u);
    vec2 w = u - f;
    ivec2 i = ivec2(f);
    return mix(mix(noiseTexel(k, i), noiseTexel(k, i + ivec2(1, 0)), w.x),
               mix(noiseTexel(k, i + ivec2(0, 1)), noiseTexel(k, i + ivec2(1, 1)), w.x), w.y);
}

// The noise tile at a point: trilinear, wrapping on all three axes (period NP lattice cells). One fetch does it: a texel holds its
// slice's value noise (R) and Worley (G) and the next slice's (B, A), so the blend along the slice axis happens in registers.
vec4 noiseAt(vec3 x) {
    vec3 u = fract(x * (1.0 / NP)) * NT - 0.5;
    float z0 = floor(u.z);
    vec4 t = noiseSlice(int(z0), u.xy);
    return vec4(mix(t.rg, t.ba, u.z - z0), 0.0, 0.0);
}

// Value noise from the tile too? On Mesa llvmpipe (software) a fetch costs more than the 8 hashes it replaces (fbm and billow call
// it dozens of times: cumulus-low-sun 75 -> 165 ms), and it changes the weather map (the coverage noise reads it). Worley, 27 hashes
// a call, does win there (89 -> 75 ms) and only erodes the edges. A GPU may prefer the fetch: `[Sky] cloud-noise-tile` turns it on
// (flag bit 6), and the bake reads the same noise as the march. That branch is only compiled into the NOISE_TILE build
// (`clouds-tile.frag.qsb`, which the render thread loads for those frames): vnoise is inlined into every density sample, and carrying both
// paths in one shader made the first compile three times as long (10 s -> 33 s on llvmpipe).
float vnoise(vec3 x) {
#ifdef NOISE_TILE
    return (NTILE && CACHE == 1) ? noiseAt(x).r : vnoiseP(x);
#else
    return vnoiseP(x);
#endif
}

float fbm(vec3 p, int octaves) {
    float a = 0.5, t = 0.0, n = 0.0;
    for (int i = 0; i < 6; i++) {
        if (i >= octaves || i >= Q_FBM_MAX) break;
        t += a * vnoise(p);
        n += a;
        p = p * 2.02 + vec3(17.1, 3.7, 9.3);
        a *= 0.5;
    }
    return t / n;
}

// Billowy noise: rounded lumps, the cauliflower edges of cumulus.
float billow(vec3 p, int octaves) {
    float a = 0.5, t = 0.0, n = 0.0;
    for (int i = 0; i < 5; i++) {
        if (i >= octaves || i >= Q_BILLOW_MAX) break;
        t += a * (1.0 - abs(vnoise(p) * 2.0 - 1.0));
        n += a;
        p = p * 2.13 + vec3(5.3, 11.9, 1.7);
        a *= 0.5;
    }
    return t / n;
}

// Worley (cellular) noise, inverted so cell centres are 1: round, packed lumps.
float worleyP(vec3 p) {
    vec3 i = floor(p);
    vec3 f = fract(p);
    float best = 1.0;
    for (int z = -1; z <= 1; z++)
    for (int y = -1; y <= 1; y++)
    for (int x = -1; x <= 1; x++) {
        vec3 o = vec3(x, y, z);
        vec3 c = o + vec3(hash13(i + o), hash13(i + o + 19.1), hash13(i + o + 47.3));
        vec3 dd = c - f;
        best = min(best, dot(dd, dd));
    }
    return 1.0 - sqrt(best);
}

float worley(vec3 p) {
    return CACHE == 1 ? noiseAt(p).g : worleyP(p);
}

// A hash for the tile's lattice (PCG3D, Jarzynski and Olano 2020): hash13 is weak on the small whole numbers a 16 cell lattice has
// (rows of equal values show up as streaks), and the tile is baked once so its cost does not matter.
vec3 pcg3(ivec3 c, int seed) {
    uvec3 v = uvec3(c + ivec3(seed * 7919, seed * 104729, seed * 1299709)) * 1664525u + 1013904223u;
    v.x += v.y * v.z; v.y += v.z * v.x; v.z += v.x * v.y;
    v ^= v >> 16u;
    v.x += v.y * v.z; v.y += v.z * v.x; v.z += v.x * v.y;
    return vec3(v) * (1.0 / 4294967295.0);
}

ivec3 wrapCell(ivec3 c) {
    int P = int(NP);
    return ivec3((c.x % P + P) % P, (c.y % P + P) % P, (c.z % P + P) % P);
}

// The two noises as the tile stores them: the lattice wraps every NP cells and `seed` picks another set of hashes.
float vnoiseTile(vec3 x, int seed) {
    ivec3 i = ivec3(floor(x));
    vec3 f = fract(x);
    f = f * f * (3.0 - 2.0 * f);
    #define H(a, b, c) pcg3(wrapCell(i + ivec3(a, b, c)), seed).x
    return mix(mix(mix(H(0, 0, 0), H(1, 0, 0), f.x), mix(H(0, 1, 0), H(1, 1, 0), f.x), f.y),
               mix(mix(H(0, 0, 1), H(1, 0, 1), f.x), mix(H(0, 1, 1), H(1, 1, 1), f.x), f.y), f.z);
    #undef H
}

float worleyTile(vec3 p, int seed) {
    ivec3 i = ivec3(floor(p));
    vec3 f = fract(p);
    float best = 1.0;
    for (int z = -1; z <= 1; z++)
    for (int y = -1; y <= 1; y++)
    for (int x = -1; x <= 1; x++) {
        vec3 o = vec3(x, y, z);
        vec3 c = o + pcg3(wrapCell(i + ivec3(x, y, z)), seed + 3);
        vec3 dd = c - f;
        best = min(best, dot(dd, dd));
    }
    return 1.0 - sqrt(best);
}

// One texel of the noise tile (mode 5): `f` is a pixel of the noise region, 96 slices of 96 x 96 tiled 12 across.
vec4 bakeNoise(vec2 f) {
    float col = floor(f.x / NT);
    float row = floor(f.y / NT);
    float k = row * 12.0 + col;
    if (k >= 96.0 || col >= 12.0) return vec4(0.0);
    vec3 p = (vec3(f.x - col * NT, f.y - row * NT, k) + 0.5) / NT * NP;  // texel centres
    vec3 q = p + vec3(0.0, 0.0, NP / NT);  // the next slice (the lattice wraps, so slice 95 is followed by slice 0)
    return clamp(vec4(vnoiseTile(p, 0), worleyTile(p, 0), vnoiseTile(q, 0), worleyTile(q, 0)), 0.0, 1.0);
}

// smoothstep with edges in either order, and no division by zero when they meet. GLSL leaves smoothstep undefined for
// edge0 >= edge1: Mesa computes the clamped ramp (so a reversed pair falls off), another compiler may not, or may give NaN.
float ssafe(float e0, float e1, float x) {
    float d = e1 - e0;
    d = abs(d) < 1e-6 ? (d < 0.0 ? -1e-6 : 1e-6) : d;
    float t = clamp((x - e0) / d, 0.0, 1.0);
    return t * t * (3.0 - 2.0 * t);
}

float remap(float v, float l0, float h0, float l1, float h1) {
    float span = h0 - l0;
    span = abs(span) < 1e-6 ? 1e-6 : span;  // a cover so small that 1 - cover is 1: 0 / 0 is NaN, and a NaN is a black pixel
    return l1 + (clamp(v, l0, h0) - l0) / span * (h1 - l1);
}

float hg(float c, float g) {
    float g2 = g * g;
    return (1.0 - g2) / (4.0 * 3.14159265 * pow(1.0 + g2 - 2.0 * g * c, 1.5));
}

const float PI4 = 12.5663706;

// Every global starts at a value: an uninitialised global is zero on some compilers and anything on others.
float T = 0.0;
float WISP = 0.0;
float LIFE = 0.0, FLUFF = 0.3, SPREAD = 1.0;
#ifdef FORCE_MODE
// A host that compiles one pipeline per pass kind (skyrender) defines FORCE_MODE: MODE is then a constant and the other modes' code drops out.
// Qt never defines it, so this is the plain global below.
#define MODE FORCE_MODE
int LOWK = 0, MIDK = 0, HIGHK = 0, ENGINES = 1;
#else
int MODE = 0, LOWK = 0, MIDK = 0, HIGHK = 0, ENGINES = 1;
#endif
float WINGSPAN = 0.0, CALT = 0.0;
vec2 WINDV = vec2(0.0);
vec3 RO = vec3(0.0);  // camera position, km (y = altitude)
float FAR = 0.0;  // 0 near .. 1 far: drops fine detail that would only alias into grain at a distance
float TEXV = 1.0;
float EXTX = 1.0;   // extinction multiplier the sphere cumulus sets: a denser skin, so the first lobes hide what is behind them
vec3 SUNL = vec3(0.0, 1.0, 0.0);   // the direction the cumulus' small lobes are shaded against: the sun and the sky overhead, mixed    // light multiplier the natural cumulus sets inside its body: dark creases between billows even where the cloud is too thick for the light cache to show them

// One raymarched layer: altitude slab, cover, type and the size of its cloud cells.
struct Layer {
    float base;
    float top;
    float cover;
    int kind;     // 0 cumulus, 1 stratocumulus, 2 stratus, 3 cumulonimbus, 4 altocumulus, 5 altostratus
    float cell;   // coverage noise frequency, 1/km
    vec2 offset;  // decorrelates the layers' weather maps
    float extinction;
    float grey;   // share of sunlight a thick, flat deck passes to its underside
};

float CLEAR = 1.0;  // 0 at the camera, 1 outside the clear window (set in main)

Layer layerFor(int which) {
    Layer L;
    float storm = data3.w - 2.0 * floor(data3.w * 0.5);  // (contrail strokes carry flags above 2: bit 0 the head segment, bit 1 the tail)
    if (which == 0) {
        int k = LOWK;
        L.cover = data3.x;
        L.offset = vec2(13.7, 41.3);
        L.kind = k;
        L.extinction = 9.0;
        L.grey = 1.0;
        if (k == 1) { L.base = 0.9; L.top = 1.9; L.cell = 0.35; }
        else if (k == 2) { L.base = 0.5; L.top = 1.1; L.cell = 0.12; L.extinction = 7.0; L.grey = 0.35; }
        else if (k == 3) { L.base = 1.0; L.top = 9.0; L.cell = 0.10; L.extinction = 11.0; L.grey = 0.7; }
        else { L.kind = 0; L.base = 1.4; L.top = 4.6; L.cell = 0.16; }
    } else {
        int k = MIDK;
        L.cover = data3.y;
        L.offset = vec2(71.1, 5.9);
        L.kind = k == 1 ? 5 : 4;
        L.grey = k == 1 ? 0.6 : 1.0;
        if (L.kind == 4) { L.base = 3.4; L.top = 5.6; L.cell = 0.9; L.extinction = 8.0; }
        else { L.base = 3.6; L.top = 5.2; L.cell = 0.15; L.extinction = 2.5; }
    }
    L.extinction *= mix(1.0, 1.6, storm);
    return L;
}

// The box of sky a layer's cache covers: every point the view rays pass through inside the layer's slab, a little padded.
void cacheBox(Layer L, out vec3 lo, out vec3 hi) {
    float aspect = CRES.x / CRES.y;
    vec3 fwd = vec3(0.0, cos(CTILT), sin(CTILT));
    vec3 up = vec3(0.0, -sin(CTILT), cos(CTILT));
    vec2 mn = vec2(1e9), mx = vec2(-1e9);
    for (int i = 0; i < 8; i++) {
        float ux = (float(i % 2) - 0.5) * aspect;
        float uy = float((i / 2) % 2) - 0.5;
        float plane = (i / 4 == 0) ? L.base : L.top;
        vec3 ro = (vec3(ux, 0.0, 0.0) + uy * up) * CSPAN;
        float t = max((plane - ro.y) / max(fwd.y, 0.05), 0.0);
#if Q_HEAP == 1
        t = (plane - ro.y) / max(fwd.y, 0.05);  // (rays start below every layer, see main)
#endif
        vec2 xz = (ro + fwd * t).xz;
        mn = min(mn, xz);
        mx = max(mx, xz);
    }
    vec2 pad = (mx - mn) * 0.03 + 0.1;
    lo = vec3(mn.x - pad.x, L.base, mn.y - pad.y);
    hi = vec3(mx.x + pad.x, L.top, mx.y + pad.y);
}

// The optical depth (extinction included) the cache's R channel stores as 1 / (1 + 0.24 tau).
float decodeTau(float r) {
    return (1.0 / max(r, 1.0 / 255.0) - 1.0) / 0.24;
}

vec4 cacheTile(int li, vec2 xy, float k, float page) {
    float col = mod(k, CCOLS);
    float row = floor(k / CCOLS);
    vec2 uv = (vec2(col * CNX, row * CNY + float(li) * CLAYER_ROWS + page) + xy + 0.5) / TEXSZ;
    if (CFLIP) uv.y = 1.0 - uv.y;
    return texture(tex, uv);
}

// Trilinear read of the layer's cache at a world point (CLO/CHI must hold that layer's box).
vec4 cacheAt(int li, vec3 p) {
    p.xz += WINDV * (0.06 * CDT);
    vec3 c = (p - CLO) / (CHI - CLO) * vec3(CNX, CNY, CNZ) - 0.5;
    c = clamp(c, vec3(0.0), vec3(CNX - 1.0, CNY - 1.0, CNZ - 1.0));
    float z0 = floor(c.z);
    float z1 = min(z0 + 1.0, CNZ - 1.0);
    return mix(cacheTile(li, c.xy, z0, 0.0), cacheTile(li, c.xy, z1, 0.0), c.z - z0);
}

// The second page (illuminated mass, light from below, see the header): trilinear at the point, or with `near` one fetch from the nearest slice (a
// blur taken at a distance does not need the second).
vec4 cache2At(int li, vec3 p, bool near) {
    p.xz += WINDV * (0.06 * CDT);
    vec3 c = (p - CLO) / (CHI - CLO) * vec3(CNX, CNY, CNZ) - 0.5;
    c = clamp(c, vec3(0.0), vec3(CNX - 1.0, CNY - 1.0, CNZ - 1.0));
    if (near) return cacheTile(li, c.xy, floor(c.z + 0.5), PAGE2);
    float z0 = floor(c.z);
    float z1 = min(z0 + 1.0, CNZ - 1.0);
    return mix(cacheTile(li, c.xy, z0, PAGE2), cacheTile(li, c.xy, z1, PAGE2), c.z - z0);
}

// Gradient (Perlin) noise: no lattice-aligned blobs like the value noise has. Used by the Q_NATURAL cumulus.
vec3 ghash(vec3 i) { return normalize(vec3(hash13(i), hash13(i + 17.3), hash13(i + 41.7)) * 2.0 - 1.0 + 1e-4); }
float gnoise(vec3 x) {
    vec3 i = floor(x);
    vec3 f = fract(x);
    vec3 u = f * f * f * (f * (f * 6.0 - 15.0) + 10.0);
    float n000 = dot(ghash(i), f);
    float n100 = dot(ghash(i + vec3(1, 0, 0)), f - vec3(1, 0, 0));
    float n010 = dot(ghash(i + vec3(0, 1, 0)), f - vec3(0, 1, 0));
    float n110 = dot(ghash(i + vec3(1, 1, 0)), f - vec3(1, 1, 0));
    float n001 = dot(ghash(i + vec3(0, 0, 1)), f - vec3(0, 0, 1));
    float n101 = dot(ghash(i + vec3(1, 0, 1)), f - vec3(1, 0, 1));
    float n011 = dot(ghash(i + vec3(0, 1, 1)), f - vec3(0, 1, 1));
    float n111 = dot(ghash(i + vec3(1, 1, 1)), f - vec3(1, 1, 1));
    float n = mix(mix(mix(n000, n100, u.x), mix(n010, n110, u.x), u.y), mix(mix(n001, n101, u.x), mix(n011, n111, u.x), u.y), u.z);
    return clamp(n * 0.8 + 0.5, 0.0, 1.0);
}
float coverage(vec2 xz, Layer L) {
#if Q_COV_TURN == 1 || Q_HEAP == 1
    // Value-noise fbm as before, but each octave turned: one lattice line used to run straight through a mass (a cut along a cell edge).
    vec3 pc = vec3(xz * L.cell + WINDV * T * 0.02 * (L.cell / 0.22) + L.offset, 0.5);
    float c = 0.0, a = 0.5, an = 0.0;
    mat2 rot = mat2(0.8, -0.6, 0.6, 0.8);
    for (int i = 0; i < 4; i++) {
        c += a * vnoise(pc);
        an += a;
        pc = vec3(rot * pc.xy * 2.02 + vec2(17.1, 3.7), pc.z + 9.3);
        a *= 0.5;
    }
    c /= an;
    c = clamp((c - 0.28) / 0.44, 0.0, 1.0);
    return remap(c, 1.0 - L.cover, 1.0, 0.0, 1.0);
#else
    float c = fbm(vec3(xz * L.cell + WINDV * T * 0.02 * (L.cell / 0.22) + L.offset, 0.5), 4);
    c = clamp((c - 0.28) / 0.44, 0.0, 1.0);  // value-noise fbm sits around 0.3..0.7: stretch it to 0..1
    return remap(c, 1.0 - L.cover, 1.0, 0.0, 1.0);
#endif
}

// Perlin-Worley (the Nubis base): Perlin fbm lifted by Worley cells, round billows without the lattice look.
float perlinWorley(vec3 p) {
    float perl = gnoise(p) * 0.6 + gnoise(p * 2.03 + 5.1) * 0.3 + gnoise(p * 4.1 + 9.7) * 0.1;
    float w = worley(p * 1.6);
    return clamp(w * (1.0 - perl * 0.55) * 0.5 + perl * (1.0 - w * 0.5) * 0.7, 0.0, 1.0);
}

// Edge detail in the manner of Nubis and bevy_atmos (MIT/Apache, technique only): Worley fbm erodes the
// thin edges; it is inverted with height (wispy underneath, billowy on top), its sample point is pushed
// along a flow field so edges tear into strands, and a fringe term thins the outermost shell into wisps.
float erode(float d, vec3 q, float h, float cov, float scale) {
    if (Q_ERODE == 0) return d;
    float wisp = WISP;
    float deck = smoothstep(0.5, 0.9, cov) * 0.6;
    vec2 flow = vec2(fbm(vec3(q.xz * 0.33, 1.3), 2), fbm(vec3(q.xz * 0.33 + 7.7, 4.1), 2)) * 2.0 - 1.0;
    vec3 qd = q + vec3(flow.x, 0.0, flow.y) * (1.0 - h * 0.6) * (0.06 + 0.25 * wisp);
    qd *= scale;
    float dfbm = worley(qd * 4.0) * 0.625 + worley(qd * 8.0) * 0.25 + vnoise(qd * 24.0) * 0.125;
    float modifier = mix(dfbm, 1.0 - dfbm, clamp(h * 6.0, 0.0, 1.0));
    d = clamp(remap(d, modifier * (0.35 + 0.2 * wisp) * (1.0 - 0.8 * deck), 1.0, 0.0, 1.0), 0.0, 1.0);
    const float sharp = 2.8;
    float fringe = 1.0 - smoothstep(0.0, 0.5 / sharp, d);
    float strands = smoothstep(0.42, 0.62, modifier);
    return clamp(d - fringe * strands * wisp * 0.7 / sharp * (1.0 - 0.8 * deck), 0.0, 1.0);
}

// Cumulus as real 3D heaps: the sky is cut into cells, and a cell holds a cloud when its hash is under the
// cover. A cloud is a flat-based main bubble with a few smaller bubbles stacked on its shoulders and top,
// so it reads round from below, from the side and from above. Returns 0..1 (1 deep inside).
const float CU_CELL = 2.6;  // km between cloud centres
float cumulusShape(vec3 p, float base, float cover, float towerTop) {
    vec2 g = p.xz / CU_CELL;
    vec2 gi = floor(g);
    float best = 0.0;
    for (int y = -1; y <= 1; y++)
    for (int x = -1; x <= 1; x++) {
        vec2 c = gi + vec2(x, y);
        float present = hash13(vec3(c, 3.1));
        if (present > cover) continue;
        vec3 h = vec3(hash13(vec3(c, 7.7)), hash13(vec3(c, 11.3)), hash13(vec3(c, 17.9)));
        float r = mix(0.25, 1.0, h.z * h.z) * CU_CELL * 0.5 * mix(0.8, 1.25, cover);
        float grow = mix(0.25, 0.65, pow(hash13(vec3(c, 23.5)), 1.5)) * towerTop;  // how tall this one gets
        vec2 cxz = (c + 0.1 + 0.8 * h.xy) * CU_CELL;
        vec3 ctr = vec3(cxz.x, base, cxz.y);
        vec3 d = p - ctr;
        if (dot(d.xz, d.xz) > (r * 2.0) * (r * 2.0)) continue;
        // Main body: wide ellipsoid sitting on the base.
        float body = 1.0 - length(d / vec3(r * 1.25, max(grow * 0.55, r * 0.7), r * 1.25));
        float v = body;
        // Bubbles stacked up the middle and out on the shoulders.
        for (int k = 0; k < 6; k++) {
            float fk = float(k);
            vec3 hk = vec3(hash13(vec3(c, 31.0 + fk)), hash13(vec3(c, 41.0 + fk)), hash13(vec3(c, 51.0 + fk)));
            float up = mix(0.2, 0.95, (fk + hk.z) / 6.0) * grow;
            vec3 off = vec3((hk.x - 0.5) * r * 1.7, up, (hk.y - 0.5) * r * 1.7);
            float br = r * mix(0.35, 0.75, hk.z) * mix(1.0, 0.6, fk / 5.0);
            v = max(v, 1.0 - length(d - off) / br);
        }
        best = max(best, v);
    }
    // Flat base.
    return best * smoothstep(base, base + 0.06, p.y);
}

float COVHINT = -1.0;  // >= 0: the coverage to use instead of working it out (`cloudsBelow` takes it from two points of the ray)

// Heaped cumulus as a union of spheres: a jittered 3D grid, a sphere in most cells, blended with a polynomial smooth minimum. Returns the distance
// to the surface in km (negative inside). Several grid sizes stack bigger heaps carrying smaller ones, so the surface itself is lumpy.
float smin(float a, float b, float k) {
    float h = max(k - abs(a - b), 0.0) / k;
    return min(a, b) - h * h * k * 0.25;
}
float sphereSDF(vec3 p, float cell, float rmul, float prob) {
    vec3 g = p / cell;
    vec3 ic = floor(g);
    float best = 1e3;
    for (int z = -1; z <= 1; z++) for (int y = -1; y <= 1; y++) for (int x = -1; x <= 1; x++) {
        vec3 id = ic + vec3(float(x), float(y), float(z));
        if (hash13(id + 7.7) > prob) continue;
        vec3 c = id + 0.15 + 0.7 * vec3(hash13(id + 1.3), hash13(id + 2.9), hash13(id + 4.1));
        float r = cell * rmul * (0.55 + 0.45 * hash13(id + 3.3));
        best = smin(best, length(g - c) * cell - r, cell * 0.3);
    }
    return best;
}

float sphDisp(vec3 q, float amp, float up) {
    float w1 = clamp(worley(q * Q_SPH_W1 + 3.7), 0.0, 1.0);
    float w2 = clamp(worley(q * 4.2 + 9.1), 0.0, 1.0);
    float w3 = clamp(worley(q * 9.5 + 2.2), 0.0, 1.0);
    float w4 = clamp(worley(q * 21.0 + 6.6), 0.0, 1.0);
    w1 = sqrt(w1 * (2.0 - w1)); w2 = sqrt(w2 * (2.0 - w2)); w3 = sqrt(w3 * (2.0 - w3)); w4 = sqrt(w4 * (2.0 - w4));
    float wm = clamp(worley(q * Q_SPH_WM + 8.3), 0.0, 1.0);
    wm = sqrt(wm * (2.0 - wm));
    return (wm - 0.5) * Q_SPH_MED * up + (w1 - 0.5) * 0.32 * up + ((w2 - 0.5) * 0.3 + (w3 - 0.5) * 0.17 + (w4 - 0.5) * 0.09) * amp;
}

float density(vec3 p, Layer L, bool cheap) {
    float h = (p.y - L.base) / (L.top - L.base);
    if (h < 0.0 || h > 1.0) return 0.0;
    float cov = COVHINT >= 0.0 ? COVHINT : coverage(p.xz, L);
#if Q_HEAP == 1
    float solid = L.kind == 2 || L.kind == 5 ? smoothstep(0.88, 0.97, L.cover) : 0.0;  // a full cover closes the sheets' holes
    cov = max(cov, 0.4 * solid);
#endif
    if (cov <= 0.0) return 0.0;
    vec3 q = p + vec3(WINDV.x, 0.0, WINDV.y) * T * 0.05 + vec3(0.0, -T * 0.01, 0.0);
    float d;
    if (L.kind == 0) {
        // Cumulus: big masses from the coverage field. Each mass is a dome whose height follows the field
        // (some low, some tall), with a flat, slightly ragged base; two scales of billow noise break the
        // surface into the heaped, cauliflower lumps that catch the sun.
        float tower = mix(0.35, 1.0, smoothstep(0.25, 0.75, fbm(vec3(p.xz * 0.06 + L.offset, 9.0), 2)));
        float hb = h - 0.02 * (fbm(vec3(p.xz * 0.8, 4.0), 2) - 0.5);
        float hmax = pow(cov, 0.6) * tower;
        if (Q_TALL > 0.0) {
            // Tall cumulus: the flat top becomes stacked billows. Big heaps (about 2 km) carry smaller ones (about 0.7 km); the middle of each mass rises, the rim stays low.
            // Dome profile (sqrt of a circle) so the heaps are round and piled, not cones.
            float hw = clamp(worley(vec3(p.x * 0.5, 2.0, p.z * 0.5)), 0.0, 1.0);
            float sw = clamp(worley(vec3(p.x * 1.4, 6.0, p.z * 1.4)), 0.0, 1.0);
            float heap = sqrt(clamp(hw * (2.0 - hw), 0.0, 1.0));
            float sub = sqrt(clamp(sw * (2.0 - sw), 0.0, 1.0));
            hmax = pow(cov, 0.6) * mix(0.55, 1.0, smoothstep(0.25, 0.75, fbm(vec3(p.xz * 0.06 + L.offset, 9.0), 2)));
            hmax *= Q_TALL * (0.5 + 0.38 * heap + 0.12 * sub) * mix(0.6, 1.0, smoothstep(0.2, 0.9, cov));
        }
        float bumpTex = 1.0;
        if (Q_BUMP > 0.0) {
            // Lobes that move the surface itself (not only the density inside it): three sizes of round dome on the height, so each heap is a real
            // bump with a valley between, then a steep rise of density just inside so light stops at the surface and every lobe shades itself.
            float b1 = worley(q * 0.9 + vec3(1.7, 0.0, 3.1));
            float b2 = worley(q * 2.4 + vec3(5.3, 2.0, 0.7));
            float b3 = worley(q * 6.0 + vec3(9.1, 4.0, 6.3));
            b1 = sqrt(clamp(b1 * (2.0 - b1), 0.0, 1.0)); b2 = sqrt(clamp(b2 * (2.0 - b2), 0.0, 1.0)); b3 = sqrt(clamp(b3 * (2.0 - b3), 0.0, 1.0));
            float bump = b1 * 0.5 + b2 * 0.32 + b3 * 0.18;
            hmax += (bump - 0.62) * Q_BUMP * 0.9;
            bumpTex = mix(1.0 - 0.35 * min(Q_BUMP, 1.0), 1.0, smoothstep(0.3, 0.7, bump));
        }
        float wisp = WISP;
        // A thin veil around each mass: an inflated dome filled with wind-stretched streaks. Low density,
        // so it reads as translucent wisps torn off the edges rather than more solid cloud.
        #if Q_NAT == 2
        float veilShape = clamp((hmax + 0.09 - hb) * 3.5, 0.0, 1.0) * smoothstep(0.0, 0.05, hb);  // the natural build: wisps reach further round the billows
#else
        float veilShape = clamp((hmax + 0.06 - hb) * 4.0, 0.0, 1.0) * smoothstep(0.0, 0.05, hb);
#endif
        float veil = 0.0;
        if (veilShape > 0.0 && wisp > 0.0) {
            float ca = WINDA;
            vec2 w = mat2(cos(ca), -sin(ca), sin(ca), cos(ca)) * q.xz;
            float streak = fbm(vec3(w.x * 1.6, q.y * 3.0, w.y * 3.0) + vec3(0.0, 0.0, T * 0.02), cheap ? 2 : 4);
            #if Q_NAT == 2
            veil = veilShape * smoothstep(0.55, 0.8, streak) * 0.11 * wisp;
#else
            veil = veilShape * smoothstep(0.55, 0.8, streak) * 0.07 * wisp;
#endif
        }
        d = clamp((hmax - hb) * (Q_BUMP > 0.0 ? Q_STEEP : 4.0), 0.0, 1.0) * smoothstep(0.0, 0.05, hb);
        if (Q_SPH > 0.0) {
            float thick = L.top - L.base;
            float s0 = sphereSDF(q, Q_SPH_CELL, 0.78, 0.8);
            s0 += (0.62 - cov) * 1.3;                                  // thin cover shrinks the heaps
            // A wide flat base under the mass, as wide as the cover is thick: cumulus sit on a level floor, not on a stack of balls.
            float slab = (0.55 - cov) * 1.6 + max(abs(p.y - (L.base + 0.38)) - 0.32, 0.0);
            s0 = smin(s0, slab, 0.45);
            s0 += max(hb - hmax, 0.0) * thick * 1.6;                   // nothing above the mass's height
            float lob = 0.5, lob2 = 0.6;
            if (!cheap && Q_SPH_FINE > 0.0) {
                // Billows at four sizes, round domes pushing the surface out where they are high and in where they are low. The small ones act mostly
                // on the sunlit upper sides and fade towards the flat base; the finest tears the outer shell into loose clumps.
                float up = smoothstep(0.02, 0.5, h);
                float w1 = clamp(worley(q * Q_SPH_W1 + 3.7), 0.0, 1.0);
                float w2 = clamp(worley(q * 4.2 + 9.1), 0.0, 1.0);
                float w3 = clamp(worley(q * 9.5 + 2.2), 0.0, 1.0);
                float w4 = clamp(worley(q * 21.0 + 6.6), 0.0, 1.0);
                w1 = sqrt(w1 * (2.0 - w1)); w2 = sqrt(w2 * (2.0 - w2)); w3 = sqrt(w3 * (2.0 - w3)); w4 = sqrt(w4 * (2.0 - w4));
                float crown = mix(Q_SPH_CALM, 1.0, smoothstep(0.45, 0.85, clamp(worley(q * Q_SPH_WM + 8.3), 0.0, 1.0)));
                float amp = Q_SPH_FINE * crown * mix(0.8, 1.0, up) * mix(Q_SPH_CALM, 1.0, smoothstep(0.3, 0.7, gnoise(q * 0.7 + 11.0)));  // crisp in some places, soft in others
                s0 -= sphDisp(q, amp, 1.0) * Q_SPH;
                // Deep valleys between the medium heaps: along the edges of their cells the surface is pushed in, and now and then right through.
                float wg = clamp(worley(q * Q_SPH_WM + 8.3), 0.0, 1.0);
                s0 += pow(1.0 - wg, 3.0) * Q_SPH_GAPS * smoothstep(0.35, 0.65, gnoise(q * 0.45 + 2.0)) * smoothstep(-0.6, 0.0, s0);
                s0 += (1.0 - w4) * (1.0 - w3) * 0.07 * smoothstep(-0.12, 0.0, s0) * Q_SPH_FINE;  // clumps torn off the outer shell
                lob = w1 * 0.25 + w2 * 0.35 + w3 * 0.28 + w4 * 0.12;
                lob2 = w3 * 0.55 + w4 * 0.45;
            }
            float lobeLit = 0.5;
            if (!cheap && Q_SPH_FINE > 0.0 && s0 < 0.1) {
                // Which way each small lobe faces: its displacement falls towards the light = its surface looks at the light. Even in the shade of the whole mass the
                // lobes then show a lit and a dark side, the way the sky lights a real cumulus' underside.
                float ampL = Q_SPH_FINE * mix(0.8, 1.0, smoothstep(0.02, 0.5, h)) * mix(Q_SPH_CALM, 1.0, smoothstep(0.3, 0.7, gnoise(q * 0.7 + 11.0)));
                float dd = sphDisp(q, ampL, 0.0) - sphDisp(q + SUNL * 0.03, ampL, 0.0);  // the big octave is left out: only the small lobes shade themselves
                lobeLit = smoothstep(-0.012, 0.012, dd);
            }
            EXTX = Q_EXT;
            float heapLit = 0.5;
            if (!cheap && s0 < 0.2) {
                // The same for the medium heaps: each has a lit top and a shaded underside, which is what makes them read as heaps and not as texture.
                float dm = sphDisp(q, 0.0, 1.0) - sphDisp(q + SUNL * 0.12, 0.0, 1.0);
                heapLit = smoothstep(-0.07, 0.07, dm);
            }
            float fineTex = mix(0.75, 1.0, smoothstep(0.42, 0.66, lob)) * mix(0.86, 1.0, smoothstep(0.4, 0.7, lob2)) * mix(0.8, 1.12, lobeLit);
            bumpTex = mix(1.0 - 0.22 * min(Q_SPH, 1.0), 1.0, smoothstep(-0.35, -0.02, s0)) * mix(1.0, fineTex, Q_LOBES)
                * mix(1.0 - 0.45 * Q_HEAPS, 1.0 + 0.15 * Q_HEAPS, heapLit);  // light stops at the surface; heaps shade themselves, small lobes only as much as Q_LOBES
            d = clamp(-s0 * Q_STEEP2, 0.0, 1.0) * smoothstep(0.0, 0.05, hb);
        }
        if (d <= 0.0) return veil;
        TEXV = bumpTex;
#if Q_NAT == 2
        // Billows at several sizes, each carving only where the one above left a thin shell, so the outline and the body share one structure:
        // big lobes, then mid billows on their surfaces, then small ones on those, and a faint fine grain on the thinnest edge only.
        vec3 qw = q + (vec3(gnoise(q * 1.4), gnoise(q * 1.4 + 31.0), gnoise(q * 1.4 + 67.0)) * 2.0 - 1.0) * 0.16;
        d = remap(d, (1.0 - perlinWorley(qw * 0.9)) * 0.5, 1.0, 0.0, 1.0);
        if (!cheap && d > 0.0) {
            // The soft dappled lumps of the old build, kept under the billows: they give the body its patches of light and shade.
            d = remap(d, (1.0 - billow(q * 0.9, Q_CU_OCT)) * 0.3, 1.0, 0.0, 1.0);
            d = remap(d, (1.0 - billow(q * 3.2, 2)) * 0.3, 1.0, 0.0, 1.0);
            float s1 = smoothstep(0.3, 0.8, worley(qw * 1.9 + 1.3));
            d = remap(d, (1.0 - s1) * 0.9 * Q_NATURAL, 1.0, 0.0, 1.0);
            float sh1 = 1.0 - smoothstep(0.1, 0.8, d);
            float s2 = smoothstep(0.3, 0.8, worley(qw * 4.4 + 3.3));
            d = remap(d, (1.0 - s2) * 0.85 * (0.3 + 0.7 * sh1) * Q_NATURAL, 1.0, 0.0, 1.0);
            float sh2 = 1.0 - smoothstep(0.1, 0.7, d);
            float s3 = smoothstep(0.3, 0.8, worley(qw * Q_BODY_FREQ * 0.75 + 7.1));
            d = remap(d, (1.0 - s3) * 0.6 * (0.2 + 0.8 * sh2) * Q_NATURAL, 1.0, 0.0, 1.0);
            // Folds of very different size: a few big deep creases, some calm stretches between them, the small ones only here and there.
            float fold = smoothstep(0.25, 0.75, gnoise(qw * 0.8 + 21.0));
            float calm = smoothstep(0.2, 0.7, gnoise(qw * 1.6 + 5.0));
            TEXV = mix(1.0 - 0.34 * min(Q_BODY, 1.0) * mix(0.35, 1.0, fold), 1.0, smoothstep(0.1, 0.9, mix(s1 * 0.6 + s2 * 0.4, s1, calm * 0.6)));
            float thin = 1.0 - smoothstep(0.03, 0.3, d);
            float s4 = smoothstep(0.3, 0.8, worley(qw * Q_BODY_FREQ * 2.0 + 11.7) * 0.6 + worley(qw * Q_BODY_FREQ * 3.1 + 2.1) * 0.4);
            d = remap(d, (1.0 - s4) * 0.3 * thin * min(Q_BODY, 1.0), 1.0, 0.0, 1.0);
            d = erode(d, q, h, cov, 1.0);
            d *= mix(0.5, 1.0, fbm(q * 5.0, Q_TEX_OCT));
            if (Q_EDGE > 0.0) d *= smoothstep(0.015, 0.015 + 0.16 * Q_EDGE, d);
            if (Q_FINE_TOP > 0.0) {
                // The fine texture of Q_HYB_SOLID on top of the billows: crisp small gaps near the surface, a light dip in each.
                float f3 = smoothstep(0.42, 0.58, worley(qw * Q_HYB_FREQ * 2.1 + 9.1) * 0.65 + worley(qw * Q_HYB_FREQ * 3.7 + 2.3) * 0.35);
                float shell = 1.0 - smoothstep(0.1, 0.7, d);
                d *= mix(1.0 - Q_FINE_TOP * mix(0.25, 1.0, shell), 1.0, f3);
                TEXV *= mix(1.0 - 0.22 * min(Q_FINE_TOP, 1.0), 1.0, f3);
            }
        }
#elif Q_NAT == 1
        vec3 qw = q + (vec3(gnoise(q * 1.7), gnoise(q * 1.7 + 31.0), gnoise(q * 1.7 + 67.0)) * 2.0 - 1.0) * 0.08 * min(Q_NATURAL, 1.2);
        d = remap(d, (1.0 - perlinWorley(qw * 0.9)) * 0.55, 1.0, 0.0, 1.0);
        if (!cheap && d > 0.0) {
            // Worley carve, strongest at the thin edge: the fringe breaks along cell borders into clumps and shreds.
            float edge = 1.0 - smoothstep(0.05, 0.85, d);
            float det = worley(qw * 2.6) * 0.5 + worley(qw * 6.0 + 3.3) * 0.32 + worley(qw * 13.0 + 7.1) * 0.18;
            d = remap(d, (1.0 - smoothstep(0.3, 0.85, det)) * (0.1 + 0.6 * edge) * Q_NATURAL, 1.0, 0.0, 1.0);
            d = erode(d, q, h, cov, 1.0);
            d *= mix(0.55, 1.0, fbm(q * 5.0, Q_TEX_OCT));
            if (Q_EDGE > 0.0) d *= smoothstep(0.015, 0.015 + 0.16 * Q_EDGE, d);
            if (Q_BODY > 0.0) {
                float bt = worley(qw * Q_BODY_FREQ + 2.9) * 0.7 + worley(qw * Q_BODY_FREQ * 2.3 + 8.3) * 0.3;
                // The fine puffs live on the surface shell and fade in the thick heart; a few big lobes carry the shape there, so the
                // light (self-shadow, relief) shades bulges and the lit tops carry the grain instead of one even speckle.
                float shell = 1.0 - smoothstep(0.3, 0.95, d);
                float amp = min(Q_BODY, 1.0) * (0.25 + 0.75 * shell);
                d *= mix(1.0 - 0.85 * amp, 1.0, smoothstep(0.35, 0.8, bt));
                d *= mix(1.0 - 0.45 * min(Q_BODY, 1.0), 1.0, smoothstep(0.3, 0.75, worley(qw * 1.7 + 5.0)));
            }
        }
#else
        d = remap(d, (1.0 - billow(q * 0.9, cheap ? 1 : Q_CU_OCT)) * 0.45, 1.0, 0.0, 1.0);
        if (!cheap && d > 0.0) {
            // Finer lumps on the surface (two more scales), then torn, wispy edges.
            if (Q_CU_FINE != 0) {
                d = remap(d, (1.0 - billow(q * 3.2, 2)) * 0.42, 1.0, 0.0, 1.0);
                d = remap(d, (1.0 - billow(q * 7.0, 1)) * 0.1, 1.0, 0.0, 1.0);
            }
            if (Q_CLUMP > 0.0) {
                // Ragged fringe: the thin shell is eaten by small billowy lumps (two scales), so the edge reads as
                // clumps and shreds thinning out into clear sky while the heart of the cloud keeps its body.
                float edge = 1.0 - smoothstep(0.08, 0.7, d);
                d = remap(d, (1.0 - billow(q * Q_CLUMP_FREQ, 2)) * 0.85 * Q_CLUMP * edge, 1.0, 0.0, 1.0);
                if (d > 0.0) d = remap(d, (1.0 - billow(q * Q_CLUMP_FREQ * 2.3 + 3.1, 1)) * 0.5 * Q_CLUMP * edge, 1.0, 0.0, 1.0);
            }
            d = erode(d, q, h, cov, 1.0);
            // Texture inside: denser and thinner patches, so light and shadow break up across the face.
            d *= mix(0.55, 1.0, fbm(q * 5.0, Q_TEX_OCT));
            if (Q_HYB > 0.0) {
                // The old shape and edges stay. Added: a few big soft folds, a little billow where the shell is thin (the lit edges), and
                // a light multiplier that darkens the creases between folds, so the heart shows form once the light is cheap enough to show it.
                vec3 qh = q + (vec3(gnoise(q * 1.4), gnoise(q * 1.4 + 31.0), gnoise(q * 1.4 + 67.0)) * 2.0 - 1.0) * 0.12;
                float f1 = smoothstep(0.3, 0.8, worley(qh * 1.7 + 1.3));
                float f2 = smoothstep(0.3, 0.8, worley(qh * Q_HYB_FREQ + 3.3));
                // Finer, less round chunks over the whole body (warped harder so they are not balls): the texture of the chunky build, smaller.
                vec3 qf = qh + (vec3(gnoise(q * 3.1 + 5.0), gnoise(q * 3.1 + 41.0), gnoise(q * 3.1 + 77.0)) * 2.0 - 1.0) * 0.1;
                float f3 = smoothstep(0.25, 0.8, worley(qf * Q_HYB_FREQ * 2.1 + 9.1) * 0.65 + worley(qf * Q_HYB_FREQ * 3.7 + 2.3) * 0.35);
                float shellH = 1.0 - smoothstep(0.1, 0.7, d);
                d = remap(d, (1.0 - f1) * Q_HYB_FOLD * min(Q_HYB, 1.5), 1.0, 0.0, 1.0);
                d = remap(d, (1.0 - f2) * 0.3 * shellH * min(Q_HYB, 1.5), 1.0, 0.0, 1.0);
#if Q_HYB_SOLID > 0
                // Solid clumps: crisp small gaps mostly near the surface, so the body stays opaque and the fine texture is light and shadow.
                f3 = smoothstep(0.42, 0.58, worley(qf * Q_HYB_FREQ * 2.1 + 9.1) * 0.65 + worley(qf * Q_HYB_FREQ * 3.7 + 2.3) * 0.35);
                d *= mix(1.0 - Q_HYB_FINE * min(Q_HYB, 1.0) * mix(0.25, 1.0, shellH), 1.0, f3);
#else
                d *= mix(1.0 - Q_HYB_FINE * min(Q_HYB, 1.0), 1.0, f3);  // the chunk texture, across body and edge alike
#endif
                float fold = smoothstep(0.25, 0.75, gnoise(qh * 0.8 + 21.0));
                // Mottling from five scales at once, the big ones weak and the small ones many: no single splotch size dominates.
                float f4 = smoothstep(0.3, 0.8, worley(qf * Q_HYB_FREQ * 5.0 + 4.7));
                float f5 = smoothstep(0.3, 0.8, worley(qf * Q_HYB_FREQ * 8.5 + 13.3));
                float mot = f1 * Q_MOT_W.x + f2 * Q_MOT_W.y + f3 * Q_MOT_W.z + f4 * Q_MOT_W.w + f5 * Q_MOT_V;
                TEXV = bumpTex * mix(1.0 - Q_HYB_CREASE * min(Q_HYB, 1.0) * mix(0.4, 1.0, fold), 1.0, smoothstep(0.15, 0.85, mot / (Q_MOT_W.x + Q_MOT_W.y + Q_MOT_W.z + Q_MOT_W.w + Q_MOT_V)));
            }
        }
#endif
        d = max(d, veil);
    } else if (L.kind == 1) {
        // Stratocumulus: a lumpy, mostly joined deck with darker gaps between rolls.
        // Domed rolls: each lump has its own height, so the deck has lit tops and shaded troughs.
        float roll = (1.0 - billow(q * vec3(1.1, 1.6, 2.2), cheap ? 2 : 3)) * smoothstep(0.0, 0.35, cov);
        float hb = h - 0.05 * (fbm(q * 2.5, 2) - 0.5);
        d = clamp((roll * 1.25 - 0.05 - hb * 0.85) * 3.5, 0.0, 1.0) * smoothstep(0.0, 0.08, hb);
        if (d <= 0.0) return 0.0;
        if (!cheap) {
            d = remap(d, (1.0 - billow(q * 6.0, 2)) * 0.35, 1.0, 0.0, 1.0);
            if (d > 0.0) d = erode(d, q, h, cov, 1.0);
            d *= mix(0.5, 1.0, fbm(q * 5.0, Q_TEX_OCT));
        }
    } else if (L.kind == 2) {
        // Stratus: a soft, nearly featureless grey sheet.
#if Q_HEAP == 1
        // Seen from the side its edge shows, so it is torn into shreds there, and the sheet has slow swells and thin spots.
        vec3 qs = q + (vec3(vnoise(q * 0.9), 0.0, vnoise(q * 0.9 + 31.0)) - 0.5) * 0.8;
        float shred = fbm(qs * vec3(0.8, 2.2, 0.8), cheap ? 2 : 4);
        cov = clamp(cov + (shred - 0.5) * 1.3 * (1.0 - smoothstep(0.3, 0.9, cov)), 0.0, 1.0);
        h += (vnoise(q * 0.7 + 13.0) - 0.5) * 0.35;
        cov = max(cov, 0.4 * solid);
#endif
        d = smoothstep(0.0, 0.5, cov) * smoothstep(0.0, 0.25, h) * ssafe(1.0, 0.4, h);
        if (d <= 0.0) return 0.0;
#if Q_HEAP == 1
        d *= mix(mix(0.2, 0.6, solid), 1.0, smoothstep(0.3, 0.68, shred));
#else
        d *= mix(0.55, 1.0, fbm(q * 0.6, cheap ? 1 : 3));
#endif
    } else if (L.kind == 3) {
        // Cumulonimbus: towers to the tropopause with an anvil that spreads out on top.
        float top = mix(0.15, 1.0, smoothstep(0.1, 0.7, cov));
        float anvil = smoothstep(0.78, 0.92, h) * ssafe(1.0, 0.94, h) * smoothstep(0.0, 0.25, cov);
        float body = smoothstep(0.2, 0.5, cov) * smoothstep(0.0, 0.03, h) * ssafe(top, top * 0.7, h);
        d = max(body, anvil * 0.8);
        if (d <= 0.0) return 0.0;
        d = remap(d, (1.0 - billow(q * vec3(0.9, 0.6, 0.9), cheap ? 2 : 4)) * 0.85, 1.0, 0.0, 1.0);
        if (!cheap && d > 0.0) d = erode(d, q, h, cov, 0.7);
    } else if (L.kind == 4) {
        // Altocumulus: rows of small puffs ("mackerel sky").
        vec3 r = q * vec3(3.0, 3.0, 3.0);
        r.x += 0.6 * sin(q.z * 2.5);
        // Each puff is a dome: its own height from the lumps, so tops catch the sun and bases shade.
        // Depth: the puffs sit at different heights in a thick slab (a slow field lifts whole groups),
        // so near puffs overlap and shade the ones behind. A fractal mask clumps them into fields.
        float lift = smoothstep(0.25, 0.75, fbm(vec3(q.xz * 0.35, 21.0), 3)) * 0.55;
        float clump = smoothstep(0.3, 0.65, fbm(vec3(q.xz * 0.18 + 3.0, 31.0), 4));
        // A heavier cover packs the puffs into a joined deck with small gaps (80% should look like 80%), not
        // more scattered puffs: the clump floor and the puffs' size both rise with the layer's cover.
        float packed = smoothstep(0.45, 1.0, L.cover);
        float puff = (1.0 - billow(r, cheap ? 2 : 3)) * smoothstep(0.0, 0.6, cov) * mix(mix(0.55, 1.0, packed), 1.15, clump) * mix(1.0, 1.35, packed);
        float hb = (h - lift) / 0.45 - 0.1 * (fbm(r * 2.0, 2) - 0.5);
        d = clamp((puff * 1.35 - 0.05 - hb * 0.9) * 4.0, 0.0, 1.0) * smoothstep(0.0, 0.08, hb);
        if (d <= 0.0) return 0.0;
        if (!cheap) {
            d = remap(d, (1.0 - billow(q * 9.0, 2)) * 0.35, 1.0, 0.0, 1.0);
            if (d > 0.0) d = erode(d, q, h, cov, 2.5);
            d *= mix(0.5, 1.0, fbm(q * 8.0, 2));
        }
    } else {
        // Altostratus: a thin, grey-blue veil the sun shows through as through ground glass.
#if Q_HEAP == 1
        vec3 qs = q + (vec3(vnoise(q * 0.6), 0.0, vnoise(q * 0.6 + 31.0)) - 0.5) * 1.4;
        float shred = fbm(qs * vec3(0.35, 1.6, 0.9), cheap ? 2 : 4);  // drawn out along the wind
        cov = clamp(cov + (shred - 0.5) * 1.3 * (1.0 - smoothstep(0.3, 0.9, cov)), 0.0, 1.0);
        h += (vnoise(q * 0.5 + 13.0) - 0.5) * 0.35;
        cov = max(cov, 0.4 * solid);
#endif
        d = smoothstep(0.0, 0.6, cov) * smoothstep(0.0, 0.3, h) * ssafe(1.0, 0.5, h);
        if (d <= 0.0) return 0.0;
#if Q_HEAP == 1
        d *= mix(mix(0.12, 0.5, solid), 1.0, smoothstep(0.3, 0.68, shred));
#else
        d *= mix(0.4, 1.0, fbm(q * vec3(0.5, 1.0, 1.5), cheap ? 1 : 3));
#endif
    }
    return clamp(d, 0.0, 1.0);
}

// Where the view ray is inside a layer's altitude slab, from any camera height. x > y means no hit.
vec2 slab(vec3 rd, float base, float top) {
    float y = RO.y;
    if (abs(rd.y) < 1e-4) return (y >= base && y <= top) ? vec2(0.0, 80.0) : vec2(1.0, 0.0);
    float a = (base - y) / rd.y, b = (top - y) / rd.y;
    float t0 = max(min(a, b), 0.0), t1 = max(a, b);
    return vec2(t0, t1);
}

// One voxel of the light cache. `second` selects the page (see the header): modes 3 and 4 bake the first, 6 and 7 the second. Both are the
// same loop over sample points with one density call in it, where each point has a role, so the shader holds one copy of the (large)
// density function for the whole bake and not one per sample site.
vec4 bakeVoxel(vec2 f, vec3 sunDir, bool second) {
    int li = f.y >= CLAYER_ROWS ? 1 : 0;
    vec2 loc = vec2(f.x, f.y - float(li) * CLAYER_ROWS);
    float col = floor(loc.x / CNX);
    float row = floor(loc.y / CNY);
    float k = row * CCOLS + col;
    if (k >= CNZ || col >= CCOLS) return vec4(0.0);
    vec3 ijk = vec3(floor(loc.x) - col * CNX, floor(loc.y) - row * CNY, k);
    Layer L = layerFor(li);
    if (L.cover <= 0.0) return second ? vec4(0.0, 1.0, 1.0, 1.0) : vec4(1.0, 0.0, 0.0, 0.0);
    cacheBox(L, CLO, CHI);
    vec3 cell = (CHI - CLO) / vec3(CNX, CNY, CNZ);
    vec3 p = CLO + (ijk + 0.5) * cell;
    float thick = L.top - L.base;
    float unit = 0.1 * thick / 1.8;  // the old march's sample spacing: its light steps, the cache's up and sideways reaches
    float stp0 = 0.12 * thick / 1.8 * 0.65;  // towards the sun, the same reach as the old per-sample march (about 4-5 km), 8 steps instead of 5
    float own = 0.0, od = 0.0, up = 0.0, occ = 0.0, around = 0.0, below = 0.0, toward = 0.0;
    int n = second ? 13 : 30;
    for (int i = 0; i < 30; i++) {
        if (i >= n) break;
        vec3 q = p;
        float w = 1.0;
        int role = 0;
        bool cheap = true;
        if (i >= 1 && i < 9) {
            // Towards the sun: steps growing by 1.35.
            float g = pow(1.35, float(i - 1));
            float stp = stp0 * g;
            q = p + sunDir * (stp0 * (g - 1.0) / 0.35 + stp * 0.5);
            w = stp; role = 1; cheap = i > 2;
        } else if (i >= 9) {
            int j = i - 9;
            if (!second && j < 3) {
                // Sky above: how much cloud lies straight up (steps growing by 1.8).
                float g = pow(1.8, float(j));
                float stp = unit * g;
                q = p + vec3(0.0, unit * (g - 1.0) / 0.8 + stp * 0.5, 0.0);
                w = stp; role = 2;
            } else if (!second && j < 9) {
                // Occupancy: the cell's six neighbours at half a cell.
                int m = j - 3;
                vec3 dir = vec3(0.0);
                dir[m / 2] = (m % 2 == 0) ? 1.0 : -1.0;
                q = p + dir * cell * 0.5;
                role = 3;
            } else if (!second) {
                // Openness: the six sides at two reaches.
                int m = j - 9;
                vec3 dir = vec3(0.0);
                int axis = m / 2;
                dir[axis / 2] = (axis % 2 == 0) ? 1.0 : -1.0;
                bool far = (m % 2) == 1;
                q = p + dir * (far ? 0.36 : 0.12) * thick / 1.8;
                w = far ? 0.24 : 0.12; role = 4;
            } else if (j < 3) {
                // Light from below (steps growing by 2).
                float g = pow(2.0, float(j));
                float stp = unit * 0.5 * g;
                q = p - vec3(0.0, unit * 0.5 * (g - 1.0) + stp * 0.5, 0.0);
                w = stp; role = 5;
            } else {
                // The crease probe of the per-sample march: a little towards the viewer and up (the view is parallel, so it is one offset for all).
                float po = 0.16 * thick;
                q = p - vec3(0.0, cos(CTILT), sin(CTILT)) * po + vec3(0.0, po * 0.4, 0.0);
                role = 6;
            }
        } else {
            cheap = false;
        }
        float d = density(q, L, cheap);
        if (role == 0) own = d;
        else if (role == 1) od += d * w;
        else if (role == 2) up += d * w;
        else if (role == 3) occ = max(occ, d);
        else if (role == 4) around += d * w;
        else if (role == 5) below += d * w;
        else toward = d;
    }
    if (second) {
        float mass = 0.0;
        if (own > 0.0) {
            float tau = od * L.extinction;
            mass = own * (0.67 * exp(-0.21 * tau) + 0.33 * exp(-0.047 * tau));
        }
        return vec4(mass, exp(-below * L.extinction * 0.7), exp(-toward * 1.4), 1.0);
    }
    float odSun = 1.0 / (1.0 + 0.24 * od * L.extinction);  // nonlinear: thick interiors keep their steps
    float vis = exp(-up * L.extinction * 0.6);
    // Openness: the cloud within a few hundred metres on all six sides. A fold between lumps (dense all round) is dark, a bulge is open.
    float open = exp(-around / 6.0 * L.extinction * 1.2);
    return vec4(odSun, vis, open, clamp(max(own, occ) * 4.0, 0.0, 1.0));
}

// Calibration of the cached march.
const float FARTAU = 0.8;      // scale on the baked optical depth (it reads a little denser than the per-sample march)
const float NEARCELLS = 1.5;   // cells along the sun the cache read is moved, and the length of the fresh-density stretch before it
const float NEARMAX = 14.0;    // beyond this baked optical depth the sun is gone and the near stretch is skipped
const float NEIGH1 = 0.31;     // weight of the neighbour light from the near ring
const float NEIGH2 = 0.52;     // weight of the neighbour light from the wider ring
const float BOUNCE = 0.12;     // warm light thrown back up from the ground onto undersides

// Interleaved gradient noise (0..1) turned by the golden ratio each frame: the dither that keeps 8 bits from banding.
float grain(vec2 f) {
    float frame = floor(fract(T * 61.7) * 64.0);
    return fract(52.9829189 * fract(dot(f, vec2(0.06711056, 0.00583715)) + frame * 0.6180339887 * 5.588238));
}

// Raymarch one layer; returns colour added, updates transmittance.
vec3 march(vec3 rd, Layer L, int steps, float mu, vec3 sunDir, vec3 sunCol, vec3 ambTop, vec3 ambBot, float phase, inout float transmit) {
    vec3 acc = vec3(0.0);
    if (L.cover <= 0.0) return acc;
    vec2 span = slab(rd, L.base, L.top);
    float t0 = span.x;
    if (span.x >= span.y || t0 > 80.0) return acc;
    float t1 = min(span.y, t0 + (L.kind == 3 ? 70.0 : 30.0));
    // Steps no longer than ~300 m so small clouds are not stepped over; empty air is crossed at double stride.
    float dt = clamp((t1 - t0) / float(steps), Q_DT_MIN, Q_DT_MAX);
    // Interleaved gradient noise, rotated every frame by the golden ratio: an even spread of start offsets
    // that temporal accumulation averages away (the bevy_atmos choice; a plain hash leaves banding).
    float ign = fract(52.9829189 * fract(dot(fragCoord, vec2(0.06711056, 0.00583715))));
    float jitter = fract(ign + floor(fract(T * 61.7) * 64.0) * 0.6180339887 + L.base * 0.37);
    float before = transmit;
    float t = t0 + jitter * dt;
    // With the light cache the march keeps its fine stride through empty air (a cell's occupancy tells it where to skip the
    // density, so a thin, backlit filament is never stepped over) and reads the light per step instead of tracing to the sun.
    bool useCache = CACHE == 1;
    int li = L.kind >= 4 ? 1 : 0;
    if (useCache) cacheBox(L, CLO, CHI);
    // The cache is a grid of cells ~85 m wide, so the shadow a small lump casts on itself is lost in it: the first stretch towards the sun
    // is taken from fresh density samples instead (sOff, a cell and a half along the sun) and the cache is read beyond it.
    vec3 cellSz = (CHI - CLO) / vec3(CNX, CNY, CNZ);
    float sOff = NEARCELLS * length(sunDir * cellSz);
    bool coarse = !useCache;
    int empty = 0;
    for (int i = 0; i < Q_MARCH_MAX; i++) {
        if (t > t1) break;
        vec3 p = RO + rd * t;
        FAR = smoothstep(3.0, 14.0, t);
        vec4 cv = vec4(0.0);
        if (useCache) cv = cacheAt(li, p);
        TEXV = 1.0;
        EXTX = 1.0;
        float d = (useCache && cv.a < 0.002) ? 0.0 : density(p, L, FAR > Q_CHEAP_FAR);
        // The light and crease probes below call density too and would overwrite these two: keep this sample's own.
        float texvKeep = TEXV, extxKeep = EXTX;
        // Crossing empty air at a coarse stride: on the first hit, step back and come in at the fine stride.
        if (d > 0.002 && coarse) { coarse = false; empty = 0; t = max(t0, t - dt * 2.5); continue; }
        if (d > 0.002) {
            empty = 0;
            float h = clamp((p.y - L.base) / (L.top - L.base), 0.0, 1.0);
            // Optical depth towards the sun, extinction included: the per-sample march's own trace, or with the cache its read at the point;
            // with realism the first stretch from fresh samples instead (the lump's shadow on itself) and the cache read beyond it, a cell and
            // a half along the sun. One loop and one `density` call for both: the function
            // is large, and a copy for every call site made the shader compile three times as long.
            float lj = fract(jitter * 1.618 + float(i) * 0.38196);
            float ls = 0.12 * (L.top - L.base) / 1.8;
            vec3 lp = p - sunDir * ls * lj;
            float od = 0.0;
            float farTau = 0.0;
            bool near = false;
            if (useCache) {
                farTau = decodeTau(cacheAt(li, SELFSH ? p + sunDir * sOff : p).r) * FARTAU;
                near = SELFSH && farTau < NEARMAX;  // deep in a cloud the sun is gone whatever the first stretch adds
            }
            for (int k = 0; k < 8; k++) {
                if (k >= Q_SHADOW_STEPS && !useCache) break;
                vec3 q;
                float w;
                bool ch = true;
                if (useCache) {
                    if (k >= 2 || !near) break;
                    q = p + sunDir * ((k == 0 ? 0.3 : 1.0) * sOff);
                    w = (k == 0 ? 0.5 : 0.35) * sOff;
                } else {
                    // The light ray starts at a jittered place too: with a low sun its fixed steps lie almost flat across
                    // the layer and printed the same lumps' shadows as diagonal streaks (Neal, 12-06 "weird dark folds").
                    lp += sunDir * ls;
                    q = lp;
                    w = ls;
                    ls *= 1.7;
                }
                od += density(q, L, ch) * w;
            }
            float odE = od * L.extinction;
            if (useCache) odE += near ? 0.15 * sOff * d * L.extinction + farTau : farTau;
            vec3 Ls = vec3(0.0);
            float a = 1.0, b = 1.0, c = 1.0;
            for (int o = 0; o < 3; o++) {
                Ls += sunCol * a * exp(-odE * 0.45 * b) * mix(1.0 / PI4, phase, c);
                a *= 0.5; b *= 0.35; c *= 0.5;
            }
            vec4 c2 = useCache ? cache2At(li, p, true) : vec4(0.0, 1.0, 1.0, 1.0);  // second page: G light from below, B the crease probe
            if (useCache && R_ORDERS > 0.0) {
                // Scattering in orders: the first keeps our phase (with an isotropic floor, as a real cloud has), the later ones lose
                // optical depth and gain a broader, flatter lobe, so a thick cloud keeps a soft light well inside it.
                float ms = (0.40 + 0.10 * mu) * exp(-0.30 * odE) + (0.22 + 0.02 * mu) * exp(-0.10 * odE) + 0.07 * exp(-0.03 * odE);
                vec3 Lr = sunCol * mix(phase, 1.0 / PI4, 0.2) * exp(-odE * 0.45) + sunCol * (0.9 / PI4) * ms;
                Ls = mix(Ls, Lr, R_ORDERS);
            }
            if (useCache && R_SILVER > 0.0) {
                // Silver lining: a narrow forward lobe, strongest where the cloud is thin and the sun behind it.
                float edge = exp(-d * L.extinction * 0.35);
                Ls += sunCol * exp(-odE * 0.3) * hg(mu, 0.88) * 0.3 * R_SILVER * edge;
            }
            if (useCache && R_NEIGH > 0.0) {
                // Light from lit neighbours: the illuminated mass of the cells around, two fetches along x at the near radius and two along z at the
                // wider one (a little up), stands in for the light a bright lump throws on the next one.
                vec3 r1 = 2.0 * cellSz, r2 = 5.0 * cellSz;
                float m1 = cache2At(li, p + vec3(r1.x, 0.0, 0.0), true).r + cache2At(li, p - vec3(r1.x, 0.0, 0.0), true).r;
                float m2 = cache2At(li, p + vec3(0.0, r1.y, r2.z), true).r + cache2At(li, p + vec3(0.0, r1.y, -r2.z), true).r;
                Ls += sunCol * (1.0 / PI4) * R_NEIGH * (m1 * 0.5 * NEIGH1 + m2 * 0.5 * NEIGH2);
            }
            Ls *= mix(0.55, 1.0, 1.0 - exp(-d * 6.0)) * L.grey;
            // Crease occlusion (after cloud-surfing, MIT): one coarse density probe a little towards the viewer
            // and up. Dense there means cloud on several sides, a fold between lumps: its sky light dims to a
            // blue-grey. Thin there means a bulge: it keeps its light and catches a brighter rim of sun.
            float occ = 1.0;
            if (L.kind != 2 && L.kind != 5 && useCache) {
                occ = mix(0.6, 1.0, c2.b);  // the baked probe (the same offset for every sample: the view is parallel)
                Ls *= mix(0.85, 1.08, occ);
            } else if (L.kind != 2 && L.kind != 5) {
                float po = 0.16 * (L.top - L.base);
                float dB = density(p - rd * po + vec3(0.0, po * 0.4, 0.0), L, true);
                occ = mix(0.6, 1.0, exp(-dB * 1.4));  // a soft dimming: at 0.28 the folds read as dark cuts (Neal, 12-06)
                Ls *= mix(0.85, 1.08, occ);
            }
            vec3 amb = mix(ambBot, ambTop, h) * (0.55 + 0.45 * h) * mix(0.75, 1.0, L.grey) * occ * Q_AMB;
            if (useCache && R_OCCL > 0.0) amb *= mix(1.0, 0.7 + 0.3 * cv.g, R_OCCL);  // cloud overhead blocks the sky's own light
            if (useCache && R_BOUNCE > 0.0) {
                // The ground's bounce: sunlit earth lights the underside of the cloud with its own warm grey-green, where nothing
                // sits between (c2.g) and the nearer the base the stronger.
                float belly = c2.g * (1.0 - smoothstep(0.0, 0.6, h));
                vec3 bounce = sunCol * max(sunDir.y, 0.0) * vec3(0.25, 0.22, 0.17) * BOUNCE + ambBot * vec3(1.0, 0.97, 0.88) * 0.25;
                amb += bounce * belly * R_BOUNCE * mix(0.75, 1.0, L.grey);
            }
            Ls += amb;
            if (useCache && R_RELIEF > 0.0) {
                // Back-lit relief: with the sun behind the cloud the pockets that see little sky go darker than the ridges.
                float back = smoothstep(0.03, 0.91, -mu);
                float relief = mix(0.42, 1.0, cv.g);
                Ls *= mix(1.0, 0.49 * relief + 0.06, back * R_RELIEF);
            }
            TEXV = texvKeep; EXTX = extxKeep;
            Ls *= TEXV;
#if Q_DBG == 1
            Ls = vec3(TEXV * 0.5);
#endif
            float s = exp(-d * L.extinction * EXTX * dt);
            acc += transmit * Ls * (1.0 - s);
            transmit *= s;
            if (transmit < 0.01) break;
            t += dt;
        } else {
            t += coarse ? dt * Q_COARSE : dt;
            // Back to the coarse stride only after a run of empty fine samples: one empty sample inside an
            // eroded cloud used to send the ray striding over the thin shell beyond it, leaving pinholes.
            if (!useCache && !coarse && d <= 0.0 && ++empty >= 4) coarse = true;
        }
    }
    // Far clouds fade into the horizon haze.
    float haze = exp(-t0 * 0.012);
    float gained = before - transmit;
    transmit = before - gained * haze;
    return acc * haze;
}

#if Q_HEAP == 1
// The fluid tile (see the header): one lattice period of FLUID_PERIOD km-units in each axis comes from the caller's scaling of x. Trilinear, wrapping on all three
// axes; the slice's edge is wrapped by hand with texelFetch so a slice never bleeds into its neighbour in the picture (the noise tile's way).
vec4 fluidTexel(int k, ivec2 t) {
    int kk = (k + 64) % 64;
    ivec2 o = ivec2((kk % 8) * 64 + (t.x + 64) % 64, (kk / 8) * 64 + (t.y + 64) % 64);
    if (CFLIP) o.y = textureSize(tex, 0).y - 1 - o.y;
    return texelFetch(tex, o, 0);
}
vec4 fluidSlice(int k, vec2 u) {
    if (u.x >= 0.0 && u.y >= 0.0 && u.x < 63.0 && u.y < 63.0) {
        int kk = (k + 64) % 64;
        vec2 px = vec2(float(kk % 8) * 64.0, float(kk / 8) * 64.0) + u + 0.5;
        vec2 uv = px / vec2(textureSize(tex, 0));
        if (CFLIP) uv.y = 1.0 - uv.y;
        return texture(tex, uv);
    }
    vec2 f = floor(u);
    vec2 w = u - f;
    ivec2 i = ivec2(f);
    return mix(mix(fluidTexel(k, i), fluidTexel(k, i + ivec2(1, 0)), w.x), mix(fluidTexel(k, i + ivec2(0, 1)), fluidTexel(k, i + ivec2(1, 1)), w.x), w.y);
}
// x in lattice periods (the tile repeats every 1.0). Returns (scalar 0..1, vector -1..1 each).
vec4 fluidAt(vec3 x) {
    vec3 u = fract(x) * 64.0 - 0.5;
    float z0 = floor(u.z);
    vec4 t = mix(fluidSlice(int(z0), u.xy), fluidSlice(int(z0) + 1, u.xy), u.z - z0);
    return vec4(t.r, (t.gba - 0.5) * 2.0);
}
// How much of the fluid's tearing a point takes: 1 at a thin edge, 0 in a solid core (`s` = depth below the bare surface).
float fluidEdge(float s) { return FLUID * (1.0 - smoothstep(0.0, 0.4, s)); }
#endif

#if Q_HEAP == 1
// Heaped cumulus for a leaned-over view (wgpu only). Built so that all shading comes from light: whole clouds made of overlapping puffs with a flat
// base, their surface broken by billows of falling size, and sun rays that march through those same billows, so heaps shade each other. (The earlier
// builds traced the sun through a smooth stand-in and painted the lumps on afterwards, which read as a texture filter over a blob.)
// Every heaped type is the same build at another size (`heapKind`): all lengths below are in its own unit of HPS km.
float HPS = 1.0;              // km per unit
float HP_CELL = Q_HEAP_CELL;  // units between clouds
float HPFLAT = 1.0;           // how much the puffs are squashed
float HPTOW = 1.0;            // how high the towers pile up
float HPEXT = 1.0;             // extinction against Q_HEAP_EXT: thin high puffs let the light through
bool HPDECK = false;
vec2 HPOPEN = vec2(0.72, 0.22);  // the deck's threshold at no cover and at full cover
float HPGROW = 0.35;             // how much bigger whole clouds get towards a full cover
float HPCOVER = 0.0;
float HPFIELD = 0.30;           // patches of a deck per unit: lower gives fewer, wider patches with open sky between
float HPSOFT = 0.0;              // 0 billowing .. 1 a smooth sheet (stratus, altostratus): the small billows go, the sun only glows through
float HPFILL = 1.15;          // how much of the grid a given cover fills

void heapKind(int kind) {
    HPS = 1.0; HP_CELL = Q_HEAP_CELL; HPFLAT = 1.0; HPTOW = 1.0; HPFILL = 1.15; HPDECK = false; HPOPEN = vec2(0.72, 0.22); HPGROW = 0.35; HPEXT = 1.0; HPSOFT = 0.0; HPFIELD = 0.30;
    if (kind == 4) { HPS = 0.42; HPDECK = true; HPOPEN = vec2(0.75, 0.32); HPEXT = 0.45; HPFIELD = 0.13; }        // altocumulus: the same deck, small and high up
    else if (kind == 1) { HPS = 0.75; HPDECK = true; HPOPEN = vec2(0.95, 0.24); HPFIELD = 0.20; }   // stratocumulus: one lumpy deck with gaps, not whole clouds (`heapDeck`)
    else if (kind == 2) { HPS = 1.5; HPDECK = true; HPOPEN = vec2(0.95, -0.2); HPSOFT = 1.0; }    // stratus: a deck that closes, with a soft underside
    else if (kind == 5) { HPS = 1.8; HPDECK = true; HPOPEN = vec2(0.90, 0.05); HPSOFT = 1.0; HPEXT = 0.25; }  // altostratus: the same, thinner and higher
    else if (kind == 3) { HPS = 1.35; HP_CELL = 7.2; HPFLAT = 1.0; HPTOW = 1.5; HPFILL = 1.7; HPGROW = 0.5; }  // cumulonimbus: few, huge and tall
}

// The tile at a heap's thin edge (see `heapDetail`): moves `qw` (the billows' sampling point) along the tile's vector and gives the scalar `flv` that carves the density; returns the edge weight (0: nothing done).
float fluidTear(vec3 q, float s, inout vec3 qw, inout float flv) {
    float fe = fluidEdge(HPDECK ? s * 2.5 : s);  // (a deck's depth is thin everywhere: only its very rim counts)
    if (fe <= 0.0) return 0.0;
    vec4 ft = fluidAt(q * Q_FLUID_FREQ + vec3(0.0, 0.0, T * 0.0004));
    qw += ft.gba * (Q_FLUID_WARP * (HPDECK ? Q_FLUID_DECK : 1.0) * fe);
    flv = ft.r;
#if Q_HEAP_LITE == 0
    flv = mix(flv, fluidAt(qw * (Q_FLUID_FREQ * 2.9) + 0.37).r, 0.4);
#endif
    return fe;
}

// The clouds one pixel's ray can meet, worked out once per pixel (`heapGather`): a bounding sphere each, and the puffs they are made of. Hashing them
// again at every sample was half of the march.
const int HP_MAX = 8;
vec4 HPB[HP_MAX];       // centre, bounding radius
float HPK[HP_MAX];      // how softly its puffs melt together, km
vec4 HPP[HP_MAX * 9];   // centre, radius
int HPN = 0;

// Fills the list with the clouds within reach of the ground track a..b (xz) or of a sun ray leaving it.
void heapGather(vec2 a, vec2 b, float base, float cover) {
    HPN = 0;
    float far[HP_MAX];
    vec2 ab = b - a;
    vec2 lo = floor(min(a, b) / HP_CELL) - 1.0, hi = floor(max(a, b) / HP_CELL) + 1.0;
    hi = min(hi, lo + 9.0);
    for (float z = lo.y; z <= hi.y; z += 1.0) for (float x = lo.x; x <= hi.x; x += 1.0) {
        vec2 id = vec2(x, z);
        float h0 = hash13(vec3(id, 3.1));
        float size = smoothstep(h0 - 0.12, h0 + 0.55, cover * HPFILL);
        if (size < 0.05) continue;
        float R = HP_CELL * mix(0.16, 0.44, size) * mix(0.8, 1.1, hash13(vec3(id, 8.7))) * (1.0 + HPGROW * smoothstep(0.5, 0.95, cover));
        vec2 c = (id + 0.5 + 0.5 * (vec2(hash13(vec3(id, 1.7)), hash13(vec3(id, 5.3))) - 0.5)) * HP_CELL;
        float along = clamp(dot(c - a, ab) / max(dot(ab, ab), 1e-4), 0.0, 1.0);
        if (length(c - a - ab * along) > R * 1.9 + 2.6 / HPFLAT) continue;
        // A full list keeps the nearest.
        float d = length(c - a);
        int slot = HPN;
        if (HPN == HP_MAX) {
            slot = 0;
            for (int i = 1; i < HP_MAX; i++) if (far[i] > far[slot]) slot = i;
            if (far[slot] <= d) continue;
        } else HPN++;
        far[slot] = d;
        HPB[slot] = vec4(c.x, base, c.y, R * max(1.9, 1.5 * HPTOW));
        HPK[slot] = 0.22 * R;
        float ang = hash13(vec3(id, 6.1)) * 6.2832;
        vec2 ax = vec2(cos(ang), sin(ang));
        for (int j = 0; j < 9; j++) {
            float fj = float(j);
            float u = hash13(vec3(id, 20.0 + fj)), v = hash13(vec3(id, 40.0 + fj)), w = hash13(vec3(id, 60.0 + fj));
            // The first six spread along a long low body, the last three pile up into towers near its middle.
            bool tower = j >= 6;
            float al = tower ? (u - 0.5) * 0.9 : (fj + u) / 6.0 * 2.2 - 1.1;
            float side = (v - 0.5) * (tower ? 0.4 : 0.8);
            float r = R * (tower ? mix(0.28, 0.44, w) : mix(0.34, 0.52, w) * (1.0 - 0.35 * abs(al)));
            float y = tower ? R * HPTOW * mix(0.42, 0.85, fract(w * 7.3 + u)) : r * mix(0.15, 0.6, v);
            vec2 xz = c + (ax * al + vec2(-ax.y, ax.x) * side) * R;
            HPP[slot * 9 + j] = vec4(xz.x, base + y, xz.y, r);
        }
    }
}

// The same depth for a deck: a sheet whose thickness follows a slow field (each octave turned, so no lattice lines), gone where it runs out.
float heapField(vec2 xz) {
    vec2 g = xz * HPFIELD;
    float c = vnoise(vec3(g, 4.5)) * 0.62;
    g = mat2(0.8, -0.6, 0.6, 0.8) * g * 2.1 + 7.3;
    c += vnoise(vec3(g, 9.5)) * 0.28;
    g = mat2(0.8, -0.6, 0.6, 0.8) * g * 2.1 + 3.1;
    return c + vnoise(vec3(g, 2.5)) * 0.10;
}

float heapDeck(vec3 q) {
    float half_ = min((heapField(q.xz) - mix(HPOPEN.x, HPOPEN.y, HPCOVER)) * 3.2, 0.62);
    return (half_ - abs(q.y - HPB[0].y - 0.45)) * 0.7;
}

// Depth below the surface of the bare puffs in km (negative outside, and then never closer than the true distance, so empty air can be strided).
float heapShape(vec3 q) {
    if (HPDECK) return heapDeck(q);
    float best = 1e3;
    q.y = HPB[0].y + (q.y - HPB[0].y) * HPFLAT;
    for (int i = 0; i < HPN; i++) {
        float bound = length(q - HPB[i].xyz) - HPB[i].w;
        if (bound > best || bound > 1.5) { best = min(best, max(bound, 0.35)); continue; }
        float k = HPK[i], ik = 1.0 / k;
        // The long body (the first six puffs) and the towers (the last three) each have a bound of their own; one that is out of reach changes nothing.
        float R = k * 4.545, reach = best + k;
        vec3 away = q - HPB[i].xyz;
        bool body = away.y - 0.84 * R < reach && length(away.xz) - 1.95 * R < reach;
        bool towers = length(away - vec3(0.0, 0.635 * HPTOW * R, 0.0)) - 1.04 * R < reach;
        for (int j = i * 9 + (body ? 0 : 6); j < i * 9 + (towers ? 9 : 6); j++) {
            float dd = length(q - HPP[j].xyz) - HPP[j].w;
            float hh = max(k - abs(best - dd), 0.0) * ik;
            best = min(best, dd) - hh * hh * k * 0.25;
        }
    }
    return -best / max(HPFLAT, 1.0);
}

vec3 heapDrift(vec3 p) { return p + vec3(WINDV.x, 0.0, WINDV.y) * T * 0.05 / HPS; }

// Density 0..1 where the bare puffs are `s` deep. `lod` 0 is everything, 1 leaves out the crumbs, 2 keeps only the big billows (far along a sun ray).
// `room` gets the distance that is surely free (or, close to a surface, a step that closes in on it).
float heapDetail(vec3 p, float s, float base, int lod, out float room) {
    // A soft edge starts further out and takes longer to fill, so the outline stays about where it was.
    s += Q_HEAP_OUT * (Q_HEAP_EDGE + max(Q_HEAP_EDGE - 1.0, 0.0));
    room = -s - Q_HEAP_REACH;
    if (room > 0.0) return 0.0;
    float y = p.y - base;
    room = 0.03;
    if (y < -0.12) return 0.0;
    vec3 q = heapDrift(p);
#if Q_HEAP_LITE == 1
    // Too far out for even the biggest billow: known from one lookup, before the seven others.
    float most = s + (vnoise(q * 0.7 + 5.0) - 0.5) * 0.5 + 0.30 + (FLUID > 0.0 ? Q_FLUID_ADD * FLUID * (HPDECK ? Q_FLUID_DECK : 1.0) : 0.0);
    if (HPSOFT == 0.0 && most < -0.05) { room = max(-most * 0.6, 0.04); return 0.0; }
#endif
    vec3 wp = vec3(vnoise(q * 1.1), vnoise(q * 1.1 + 37.0), vnoise(q * 1.1 + 71.0)) - 0.5;
    vec3 qw = q + wp * 0.30 + vec3(0.0, -T * 0.004, 0.0);
    // The fluid tile (header): near a thin edge it folds the billows' sampling and carves the density where its scalar is low, so the rim is torn into
    // filaments by the same density the light marches through. Cores (deep `s`) take none of it.
    float flv = 1.0;
    float fe = fluidTear(q, s, qw, flv);
    float lift = smoothstep(0.0, 0.5, y);  // the base is calm, the crowns boil
    float b1 = worley(qw * 1.25) - 0.52;
    float f = s + (vnoise(q * 0.7 + 5.0) - 0.5) * 0.5 + b1 * 0.62 * (1.0 - 0.85 * HPSOFT);
    if (HPDECK) f += min(s, 0.0) * 1.6;  // crumbs only right at a deck's edges: the open sky between its patches stays open
    // Thin parts are torn: dry air eats gaps into them that the thick middle closes over.
    float thin = 1.0 - smoothstep(0.05, 0.75, s);
    if (HPSOFT > 0.0) {
        // A sheet has no billows: soft rags drawn out sideways, and an underside that sags where it is thick.
        vec3 qr = qw * vec3(0.8, 1.6, 1.5);
        float rag = (vnoise(qr) - 0.5) + (vnoise(qr * 2.3 + 17.0) - 0.5) * 0.55 + (lod < 2 ? (vnoise(qr * 5.1 + 31.0) - 0.5) * 0.3 : 0.0);
        f = min(f + rag * 0.25, y * 0.8 + 0.12 + rag * 0.55);
        f -= Q_FLUID_ERODE * fe * (1.0 - smoothstep(0.25, 0.75, flv));
        if (f <= 0.0) { room = max(-f * 0.5, 0.03); return 0.0; }
        float ds = clamp(f / 0.7, 0.0, 1.0);
        return ds * ds * (3.0 - 2.0 * ds);
    }
    f -= Q_HEAP_TEAR * thin * smoothstep(0.42, 0.72, vnoise(qw * 1.9 + 43.0));
    f -= Q_FLUID_ERODE * fe * (1.0 - smoothstep(0.25, 0.75, flv));
    f += Q_FLUID_ADD * (HPDECK ? Q_FLUID_DECK : 1.0) * fe * smoothstep(-0.7, -0.2, s) * smoothstep(0.62, 0.95, flv);  // and where it is high, soft filaments drawn out of the rim
    if (f > 0.7 && y > 0.9) return 1.0;
    if (f < -0.40) { room = max(-f * 0.4, 0.03); return 0.0; }
    const float FINE = mix(1.7, 0.3, Q_HEAP_SMOOTH), MEDIUM = mix(1.2, 0.8, Q_HEAP_SMOOTH);
    float b2 = worley(qw * 2.7 + 11.3) - 0.52;
    f += b2 * 0.36 * MEDIUM * mix(0.8, 1.0, lift);
    // The base: level from afar, hanging in lobes of every size close to.
    float floorY = y * 1.05 + (vnoise(q * 0.9 + 9.0) - 0.45) * 0.40 + b1 * 0.30 * Q_HEAP_BELLY + b2 * 0.27 * MEDIUM * Q_HEAP_BELLY;
    float rough = 0.8;
    if (lod < 2) {
        qw += (vec3(vnoise(q * 4.3), vnoise(q * 4.3 + 19.0), vnoise(q * 4.3 + 53.0)) - 0.5) * 0.06;
        rough = mix(0.4, 1.25, smoothstep(0.3, 0.7, vnoise(q * 0.9 + 23.0)));  // some faces crisp, some soft
        float b3 = worley(qw * 6.1 + 3.7) - 0.52;
        f += b3 * 0.15 * FINE * rough * (1.0 + 0.8 * thin);
        floorY += b3 * 0.07 * FINE * rough;
        if (lod < 1 && min(f, floorY) < 0.25) {
            float b4 = ((worley(qw * 13.5 + 7.9) - 0.52) * 0.085 + (vnoise(qw * 29.0) - 0.5) * 0.035) * rough * FINE;
            f += b4 * (1.0 + 0.9 * thin);
            floorY += b4 * 0.4;
        }
    }
    f = min(f, floorY + 0.06 * Q_HEAP_EDGE);
    if (f <= 0.0) { room = max(-f * 0.4, 0.012); return 0.0; }
    // Crowns are crisp; flanks and bases fray into thinner air.
    float d = clamp(f / ((Q_HEAP_SOFT + 0.44 * Q_HEAP_EDGE) * mix(2.0 - 0.7 * min(Q_HEAP_EDGE, 1.0), 0.85, smoothstep(0.1, 0.9, y + (vnoise(q * 0.8 + 61.0) - 0.5) * 1.2))), 0.0, 1.0);
    return d * d * mix(mix(3.0 - 2.0 * d, 1.0, min(Q_HEAP_EDGE, 1.0)), d, clamp(Q_HEAP_EDGE - 1.0, 0.0, 1.0));
}

// Sets the build up for layer L and lists its clouds along the view ray. Returns the stretch of the ray to walk, and puts L.base, in the build's units.
vec2 heapSetup(vec3 rd, inout Layer L, float ceiling) {
    HPN = 0;
    heapKind(L.kind);
    vec3 ro = RO / HPS;
    // Room for the tallest tower the puffs can make, so none is cut off flat.
    float tallest = HPDECK ? 1.9 : HP_CELL * 0.484 * (1.0 + HPGROW) * (HPTOW * 0.85 + 0.44) / HPFLAT + 0.4;
    vec2 span = slab(rd, L.base - 0.05 * HPS, min(L.base + tallest * HPS, ceiling)) / HPS;
    L.base /= HPS;
    if (L.cover <= 0.0 || span.x >= span.y) return vec2(1.0, 0.0);
    span.y = min(span.y, span.x + 45.0 / HPS);
    HPCOVER = L.cover;
    if (HPDECK) { HPB[0] = vec4(0.0, L.base, 0.0, 0.0); HPN = 1; }
    else heapGather(heapDrift(ro + rd * span.x).xz, heapDrift(ro + rd * span.y).xz, L.base, L.cover);
    return span;
}

vec3 marchHeap(vec3 rd, Layer L, vec3 sunDir, vec3 sunCol, vec3 ambTop, vec3 ambBot, vec3 air, float mu, inout float transmit) {
    vec3 acc = vec3(0.0);
    vec2 span = heapSetup(rd, L, 1e3);
    vec3 ro = RO / HPS;
    if (span.x >= span.y) return acc;
    if (HPN == 0) return acc;
    float before = transmit, t0 = -1.0;
    float ign = fract(52.9829189 * fract(dot(fragCoord, vec2(0.06711056, 0.00583715))));
    float jitter = fract(ign + floor(fract(T * 61.7) * 64.0) * 0.6180339887);
    float ext = Q_HEAP_EXT * HPEXT;
    sunCol *= mix(mix(vec3(1.12, 0.90, 0.66), vec3(1.0), smoothstep(0.06, 0.4, sunDir.y)), vec3(1.0), ATMOS);  // (with the physical sun the air has done it already)  // a low sun stays gold where bright cloud would wash it out
    // A low sun is let through a little more and the dome a little less, or golden hour goes grey.
    float high = smoothstep(0.16, 0.65, sunDir.y);
    float sunK = Q_HEAP_SUN * mix(2.2, 1.6, high), skyK = Q_HEAP_SKY * mix(0.9, 1.15, high);
    sunK *= 1.0 - 0.5 * HPSOFT;
    float t = span.x + jitter * 0.04;
    int lit = 0;
    vec3 Ls = vec3(0.0);
    for (int i = 0; i < 260; i++) {
        if (t > span.y) break;
        vec3 p = ro + rd * t;
        float room;
        float sh = heapShape(heapDrift(p));
#if Q_HEAP_LITE == 1
        float d = heapDetail(p, sh, L.base, 1, room);
        if (d < 0.003) { t += max(room * 0.95, 0.03); continue; }
#else
        float d = heapDetail(p, sh, L.base, 0, room);
        if (d < 0.003) { t += max(room * 0.9, 0.012); continue; }
#endif
        if (t0 < 0.0) t0 = t;
#if Q_HEAP_LITE == 1
        float dt = (0.045 + 0.06 * (1.0 - transmit)) * (1.0 + 0.5 * Q_HEAP_EDGE);  // (a wide rim needs no small steps)
#else
        float dt = (0.022 + 0.026 * (1.0 - transmit)) * (1.0 + 0.5 * Q_HEAP_EDGE);
#endif
        // The light changes slower than the density: work it out at every other sample, and at every one while the surface is still coming in.
        // (Nor in the thin rim of a soft edge, once lit: a sample there adds a few hundredths at most.)
        if (lit > 0 && transmit < 0.75) lit = 0;
        else if (Q_HEAP_EDGE > 0.0 && t0 < t && d * ext * dt < 0.04) {}
        else {
        lit = 1;
        // Towards the sun: short steps first, through the same billows the eye sees, then long ones through the bulk.
        // Close by, the bare puffs are as good as flat, so their depth is carried along a slope; only the billows on them are looked up again.
        float od = 0.0, a = 0.0, r2;
        if (sunCol.r > 0.0) {  // (after dark the depth towards the sun lights nothing, and it is half the cost)
#if Q_HEAP_LITE == 1
        const int RAYS = 4, NEAR = 3, FINER = 1;
        const float GROW = 2.6;
        float st = 0.07;
#else
        const int RAYS = 7, NEAR = 4, FINER = 3;
        const float GROW = 1.85;
        float st = 0.035;
#endif
        float slope = (heapShape(heapDrift(p + sunDir * 0.25)) - sh) * 4.0;
        for (int k = 0; k < RAYS; k++) {
            float m = a + st * 0.5;
            vec3 ps = p + sunDir * m;
            float s2 = k < NEAR ? sh + slope * m : heapShape(heapDrift(ps));
            if (k >= NEAR && -s2 - Q_HEAP_REACH > 2.6) break;  // open air the rest of the way
            od += heapDetail(ps, s2, L.base, k < FINER ? 1 : 2, r2) * st;
            a += st;
            st *= GROW;
        }
        }
        float tau = od * ext;
        // Orders of scattering: each later one sees less cloud in its way and forgets the direction.
        Ls = vec3(0.0);
        float aa = 1.0, bb = 1.0, cc = 1.0;
        for (int o = 0; o < 4; o++) {
            float ph = mix(1.0 / PI4, hg(mu, 0.55 * cc) * 0.6 + hg(mu, -0.2 * cc) * 0.4, cc);
            Ls += sunCol * sunK * aa * ph * exp(-tau * bb);
            aa *= 0.62; bb *= 0.32; cc *= 0.5;
        }
        // Sky light: what the cloud overhead and out towards the eye leaves of the dome. (The puffs' depth grows about as fast as one goes down.)
        float ups = heapShape(heapDrift(p + vec3(0.0, 0.34, 0.0) - rd * 0.12));
#if Q_HEAP_LITE == 1
        float up = heapDetail(p + vec3(0.0, 0.26, 0.0) - rd * 0.09, mix(sh, ups, 0.75), L.base, 2, r2) * 0.5;
#else
        float up = heapDetail(p + vec3(0.0, 0.10, 0.0) - rd * 0.05, mix(sh, ups, 0.3), L.base, 1, r2) * 0.16
                 + heapDetail(p + vec3(0.0, 0.34, 0.0) - rd * 0.12, ups, L.base, 2, r2) * 0.4;
#endif
        float h = clamp((p.y - L.base) / (2.2 * max(HPTOW, 0.6)), 0.0, 1.0);
        float vis = exp(-up * ext * 0.35);
        // The bases see the ground and the low sky instead: a probe down and towards the eye darkens the folds between their lumps,
        // and two out low over the ground on the sun's side, where the air is brightest, give each hanging lobe a light and a dark flank.
#if Q_HEAP_LITE == 0
        float dn = heapDetail(p + vec3(0.0, -0.08, 0.0) - rd * 0.07, sh, L.base, 1, r2);
#endif
        vec3 low = normalize(vec3(sunDir.x, -0.35 * length(sunDir.xz) - 0.05, sunDir.z));
#if Q_HEAP_LITE == 1
        float dn = heapDetail(p + low * 0.16 - rd * 0.05, sh, L.base, 2, r2), dn2 = dn * 0.95;
#else
        float dn2 = heapDetail(p + low * 0.10, sh, L.base, 1, r2) * 0.35 + heapDetail(p + low * 0.28, sh, L.base, 2, r2) * 0.9;
#endif
        float open = mix(1.0 - Q_HEAP_FOLD * mix(1.25, 0.75, Q_HEAP_SMOOTH), 1.0, exp(-dn * 1.2 - dn2 * 2.0));
        // Deep in a storm's shade both probes are fully blocked and a whole wall came out one flat grey. What light there is still reaches the lumps that stand
        // out of the bare puffs before the hollows between them.
        if (HPTOW > 1.2) open *= mix(mix(Q_HEAP_RELIEF, 0.7, smoothstep(-0.10, 0.50, sh)), 1.0, vis) * (1.0 + 0.5 * h * (1.0 - vis));  // (high up a wall also sees the horizon)
        if (HPSOFT > 0.0) open *= mix(1.45, 0.75, smoothstep(0.25, 0.75, heapField(heapDrift(p).xz * 0.6 + 40.0)));  // a sheet's thickness shows as slow light and dark
        Ls += mix(ambBot * 0.8, ambTop, 0.25 + 0.75 * h) * mix(0.45, 1.0, vis) * open * skyK;
        // Sunlit ground throws a little warm light back up onto the bases.
        Ls += sunCol * max(sunDir.y, 0.05) * vec3(0.036, 0.034, 0.030) * (1.0 - 0.7 * h) * open;
        }
        float s = exp(-d * ext * dt);
        acc += transmit * Ls * (1.0 - s);
        transmit *= s;
        if (transmit < 0.015) break;
        t += dt;
    }
    // Far clouds fade into the air in front of them, not away: as mere transparency it let the clouds behind show through as outlines.
    float haze = exp(-max(t0, 0.0) * HPS * 0.012);
    return acc * haze + air * (before - transmit) * (1.0 - haze);
}
#endif

#if Q_HEAP == 1
// Where the ray of window point uv starts, `span` km across the window's height, moved back below the lowest cloud base (see main).
vec3 windowPoint(vec2 uv, float span, vec3 rd) {
    vec3 up = vec3(0.0, -sin(CTILT), cos(CTILT));
    vec3 o = (vec3(uv.x, 0.0, 0.0) + uv.y * up) * span;
    if (rd.y > 0.05) o -= rd * max((0.5 * span * up.y - 0.4) / rd.y, 0.0);
    return o;
}
#endif

// Transmittance of the low and mid layers between the camera and altitude `top`, cheaply (no jitter, so
// it does not flicker without accumulation).
const int CT_VIS = Q_CT_VIS;
float cloudsBelow(vec3 rd, float top) {
    float od = 0.0;
    for (int w = 0; w < 2; w++) {
        Layer L = layerFor(w);
        if (L.cover <= 0.0) continue;
#if Q_HEAP == 1
        {
            // The heaps have their own shapes: walk those.
            vec2 hs = heapSetup(rd, L, top);
            if (HPN == 0 || hs.x >= hs.y) continue;
            float t = hs.x, room;
            for (int i = 0; i < 72 && t < hs.y; i++) {
                vec3 p = RO / HPS + rd * t;
                float d = heapDetail(p, heapShape(heapDrift(p)), L.base, 0, room);
                float dt = d > 0.0 ? 0.08 : max(room * 0.9, 0.03);
                od += d * Q_HEAP_EXT * HPEXT * 0.08;
                if (od > 4.0) return 0.0;
                t += dt;
            }
        }
#else
        vec2 s = slab(rd, L.base, min(L.top, top));
        if (s.x >= s.y) continue;
        float dt = (s.y - s.x) / float(CT_VIS);
        // The coverage field has features kilometres wide and a ray crosses a slab sideways by about a kilometre: two evaluations
        // (where it enters and leaves) stand in for one per step, which was most of this walk's cost.
        vec3 pa = RO + rd * s.x, pb = RO + rd * s.y;
        float ca = coverage(pa.xz, L), cb = coverage(pb.xz, L);
        if (ca <= 0.0 && cb <= 0.0) continue;
        for (int i = 0; i < CT_VIS; i++) {
            vec3 p = RO + rd * (s.x + (float(i) + 0.5) * dt);
            COVHINT = mix(ca, cb, (float(i) + 0.5) / float(CT_VIS));
            od += density(p, L, true) * L.extinction * dt;
            if (od > 4.0) { COVHINT = -1.0; return 0.0; }  // exp(-4) is under 2%: nothing shows through
        }
        COVHINT = -1.0;
#endif
    }
    return exp(-od);
}

vec2 unpackPx(float v) {
    float a = floor(v / 4096.0);
    return vec2(a, v - a * 4096.0) - 1024.0;
}

// One contrail segment, a small volumetric cloud. A trail is a tube: its column optical depth across the trail is the sum of
// the vortex cores (one soft Gaussian per engine early, the two wingtip vortices from ~15 s on, merging as they widen), swollen
// into rounded puffs along it by low-frequency noise whose coordinate is the trail's own age (so a segment's end and the next
// segment's start agree: no seams), and eroded at the edge by billowy noise (cauliflower, never hair). It is lit like the clouds:
// the optical depth towards the sun is taken from three samples of the same density along the sun's projected direction,
// then Beer, the three scattering orders, the isotropic phase floor, the narrow forward lobe (silver lining), sky light from above,
// the ground's bounce on the underside, the back-lit relief and the grain. Colour and alpha come apart as in the clouds'
// overlay pass: alpha = 1 - exp(-tau), colour = the tone-mapped light, so a thin trail keeps its colour.
vec2 CTA = vec2(0.0), CTB = vec2(0.0);
float CTFA = 0.0, CTFB = 0.0, CTK = 0.01;  // the stroke's ends (px), the seconds since the aircraft passed each, km per pixel
float CTHEFT = 1.0;
float CTMA = 1.0, CTMB = 1.0;  // the opacity left at the stroke's newer and older end (soft ends of a trail, `skysource` packs the fraction given up, in hundredths, in data3.w)
const float CT_E = 0.15;  // km each stroke runs past a joint (skysource.CROSSFADE)
// A trail is ~10 km up and the clouds' window is scaled for a layer of 1-3 km, so a trail's own kilometre is DIST of a window kilometre:
// its size on screen is (km / CTK) pixels with CTK = window km per pixel / DIST. (`skysource.CONTRAIL_DIST`, which sizes the strokes.)
const float CT_DIST = 0.25;

// Half-width scale of the plume, km, from its age: a few metres fresh, ~40 m a minute on, ~150 m after five. Only air that is ice
// supersaturated (SPREAD above 1.1, `upperair.look`/`airframes.spreadFrom`) lets it spread into a band, up to a km or two across.
// (`skysource.ctWidth` is the same formula and sizes the stroke.)
float ctWidth(float age) {
    return 0.004 + 0.0022 * pow(age, 0.72) * min(SPREAD, 1.0) + max(SPREAD - 1.1, 0.0) * 0.001 * pow(age, 0.9);
}

// Column optical depth of the trail at pixel f (fine: with the eroded edge and the wobble; the sun samples take the plain lumps).
float ctTau(vec2 f, bool fine) {
    vec2 ab = CTB - CTA;
    float s = clamp(dot(f - CTA, ab) / max(dot(ab, ab), 1e-3), 0.0, 1.0);
    vec2 sd = f - (CTA + ab * s);
    float xs = length(sd) * CTK * sign(ab.x * sd.y - ab.y * sd.x);
    float age = mix(CTFA, CTFB, s);
    float lw = ctWidth(age);
    float sig = max(lw * 0.75, CTK * 0.9);  // a core thinner than a pixel is widened to one and dimmed to match
    float roll = smoothstep(0.0, 15.0, age);
    float gap = WINGSPAN * 0.3925 + 0.00035 * age;  // the vortex pair's half gap
    // The beads and puffs sit in the trail's own frame: the noise runs on the moment each bit of air was laid down (T is the clock
    // now, age is how long ago), which does not change as the trail ages, so the whole pattern drifts as one rigid shape and only
    // widens and fades. Detail finer than the pixels can hold (`crisp`: the plume a few pixels across) is not drawn at all.
    float q = (T - age) * 0.045;
    float crisp = smoothstep(1.5, 7.0, lw / CTK);
    float u = xs / sig;
    int lines = (ENGINES >= 3 && roll < 1.0) ? 4 : 2;
    float prof = 0.0;
    float wob = fine ? (vnoise(vec3(q * 0.7, 2.0, 3.0)) - 0.5) * 0.5 * lw * smoothstep(5.0, 60.0, age) * crisp : 0.0;
    for (int e = 0; e < 4; e++) {
        if (e >= lines) break;
        float sideSign = (e % 2 == 0) ? 1.0 : -1.0;
        float start = lines == 4 ? (e < 2 ? 0.13 : 0.3) * WINGSPAN : (ENGINES == 1 ? 0.0 : 0.15 * WINGSPAN);
        float centre = sideSign * mix(start, gap, roll) + wob;
        float x = (xs - centre) / sig;
        prof += exp(-0.5 * x * x) * (lines == 4 ? 0.65 : 1.0);
    }
    // Forms ~100 m behind the aircraft, fades over the last four fifths of its life.
    float fade = smoothstep(0.0, 0.45, age) * (1.0 - smoothstep(0.2 * LIFE, LIFE, age));
    float thin = pow(0.004 / max(lw, 1e-4), 0.45) * (lw * 0.75 / sig);
    float k = 0.0;
    if (fine) {
        float erode = (0.6 * smoothstep(5.0, 90.0, age) + 0.35 * smoothstep(0.5 * LIFE, LIFE, age)) * mix(0.35, 1.0, FLUFF) * 0.6 * crisp;
        float bil = 1.0 - 0.6 * (1.0 - fbm(vec3(q * 1.3 + 4.0, u * 0.9, 5.3), 2));  // soft, never ridged: ridges read as hair or rings
        k = erode * (1.0 - bil) * 1.15;
        // The erosion is known before the puffs are (those cost three octaves): with the puffs at their largest, is anything left?
        float most = prof * mix(1.0, 1.6, smoothstep(3.0, 35.0, age) * crisp) * thin;
        if (most < 1.0 && max(most - k, 0.0) / max(1.0 - k, 0.25) * fade * 3.2 * CTHEFT < 0.004) return 0.0;
    }
    float bead = fbm(vec3(q, u * 0.8, 1.7), fine ? 2 : 1);
    float lump = mix(1.0, 0.55 + 0.9 * bead, smoothstep(3.0, 35.0, age) * crisp);
    float d = prof * lump * thin;
    if (fine) d = max(d - k, 0.0) / max(1.0 - k, 0.25);
    d *= fade * mix(CTMA, CTMB, s);
    return d * 3.2 * CTHEFT;
}

// The stroke's own numbers, set once per fragment before anything else: both the cull and the lighting read them.
void ctSetup(vec2 res, float span) {
    CTA = unpackPx(data4.y);
    CTB = unpackPx(data4.z);
    CTFA = floor(data1.z / 4096.0);
    CTFB = data1.z - CTFA * 4096.0;
    CTK = span / res.y / CT_DIST;
    CTHEFT = mix(0.75, 1.15, smoothstep(20.0, 70.0, WINGSPAN * 1000.0)) * mix(1.1, 0.85, smoothstep(9.0, 12.5, CALT));
    float soft = floor(data3.w / 16.0);  // 101 * (newer end's share given up) + (older end's), each in hundredths
    float softA = floor(soft / 101.0);
    CTMA = 1.0 - softA * 0.01;
    CTMB = 1.0 - (soft - softA * 101.0) * 0.01;
}

// True where the fragment is certainly too faint to draw (column optical depth under 0.004, which is under 1/255 of alpha), found
// from an upper bound that needs no noise: the Gaussian cores at their nearest (the wobble moves a core by at most 0.8 widths),
// the puffs at their largest (1.9) and the erosion not at all (it only takes density away). Most of a stroke's rectangle is such
// air: the stroke is cut as wide as the plume's reach, the plume is a few pixels wide while young.
bool ctCull(vec2 f) {
    if (CTFA >= LIFE && CTFB >= LIFE) return true;
    vec2 ab = CTB - CTA;
    float along = dot(f - CTA, ab);
    float s = clamp(along / max(dot(ab, ab), 1e-3), 0.0, 1.0);
    vec2 sd = f - (CTA + ab * s);
    float xs = length(sd) * CTK * sign(ab.x * sd.y - ab.y * sd.x);
    float age = mix(CTFA, CTFB, s);
    float fade = smoothstep(0.0, 0.45, age) * (1.0 - smoothstep(0.2 * LIFE, LIFE, age));
    if (fade <= 0.0) return true;
    float lw = ctWidth(age);
    float sig = max(lw * 0.75, CTK * 0.9);
    float roll = smoothstep(0.0, 15.0, age);
    float gap = WINGSPAN * 0.3925 + 0.00035 * age;
    float wobMax = 0.25 * lw * smoothstep(5.0, 60.0, age);
    int lines = (ENGINES >= 3 && roll < 1.0) ? 4 : 2;
    float prof = 0.0;
    for (int e = 0; e < 4; e++) {
        if (e >= lines) break;
        float sideSign = (e % 2 == 0) ? 1.0 : -1.0;
        float start = lines == 4 ? (e < 2 ? 0.13 : 0.3) * WINGSPAN : (ENGINES == 1 ? 0.0 : 0.15 * WINGSPAN);
        float centre = sideSign * mix(start, gap, roll);
        float x = max(abs(xs - centre) - wobMax, 0.0) / sig;
        prof += exp(-0.5 * x * x) * (lines == 4 ? 0.65 : 1.0);
    }
    float thin = pow(0.004 / max(lw, 1e-4), 0.45) * (lw * 0.75 / sig);
    float raw = prof * 1.8 * thin;
    return raw < 1.0 && raw * fade * 3.2 * CTHEFT < 0.004;
}

// ---------------------------------------------------------------------------------------------------------------------------
// Physical atmosphere (`[Sky] cloud-atmosphere`, ATMOS 0..1; off = the hand-tuned colours below, exactly). One model lights the sky, the clouds, the cirrus and the
// contrails: a spherical planet with an exponential atmosphere (Rayleigh, Mie, ozone), the sun's ray integrated through it from the altitude of the layer. A low sun
// reddens, and a layer that is high keeps the sun for a while after it has set on the ground, so the clouds glow orange and red from below and fade through twilight
// to the cool night.
// Our own derivation from the published physics, no code or data of another project: the single-scattering atmosphere of Bruneton and Neyret 2008 (Computer Graphics
// Forum 27(4), "Precomputed Atmospheric Scattering") and Hillaire 2020 (Computer Graphics Forum 39(4), "A Scalable and Production Ready Sky and Atmosphere Rendering
// Technique"): densities fall off exponentially with height, the sun's light is exp(-optical depth) along the ray to the sun, the sky is the single scattering of it
// (Rayleigh phase, Henyey-Greenstein lobe for Mie) plus multiple scattering as a share of an isotropic term. The derivations, with the numbers, are in
// `lib/atmosphere.py` (tested): that is the mirror of this block. Change one, change both. Units km, colours linear RGB.
// ---------------------------------------------------------------------------------------------------------------------------
const float AIR_R = 6360.0, AIR_TOP = 80.0;               // the planet's radius and the top of the air, km
const float AIR_PI = 3.14159265;
const vec3 AIR_RAYLEIGH = vec3(5.778e-3, 13.5e-3, 32.959e-3);  // 1/km at sea level at 680 / 550 / 440 nm: 13.5e-3 * (550 / wavelength)^4; scale height 8 km
const vec3 AIR_OZONE = vec3(0.65e-3, 1.881e-3, 0.085e-3); // absorption at the peak of a tent 15 km either side of 25 km
const float AIR_MIE_SCAT = 3.996e-3, AIR_MIE_EXT = 4.43556e-3;  // grey aerosols, 1/km at sea level (extinction = 1.11 x scattering), scale height 1.2 km
const float AIR_G = 0.8;                                  // the forward lobe of the Mie phase function
const float AIR_TURB = 1.0;                               // haziness: a multiplier on the Mie density
const float AIR_REACH = 0.0349066;                        // 2 degrees: the sun's lift for a cloud field spread towards it, and the air's bending of its rays (our fudge: SUN_REACH)
const float AIR_SOFT = 0.012;                             // the horizon's roughness, in sine of the angle
const float AIR_SUN_WHITE = 0.9416;                       // a clear sky at sea level with the sun overhead (the brightest channel): a high sun stays as bright as before
const float AIR_LAYER_ALT = 3.0, HIGH_ALT_KM = 9.0;       // the altitude the dome is taken at for every layer; the cirrus sheet
const float AIR_SKY_GAIN = 71.27;                         // sets the dome's luminance with the sun at 60 degrees to the hand-tuned one's (0.632)
const float AIR_MS = 0.3 / 0.7;                           // multiple scattering: f / (1 - f) with the transfer f = 0.3
const vec3 AIR_SKY_WHITE = vec3(0.4478, 0.6405, 1.0901);  // the dome at 3 km with the sun 60 degrees up

float airSmooth(float a, float b, float x) { float t = clamp((x - a) / (b - a), 0.0, 1.0); return t * t * (3.0 - 2.0 * t); }

// Extinction per channel at height h km, and the Rayleigh and Mie density shares there.
vec3 airExtinction(float h, out float rho_r, out float rho_m) {
    rho_r = exp(-h / 8.0);
    rho_m = exp(-h / 1.2) * AIR_TURB;
    return AIR_RAYLEIGH * rho_r + AIR_MIE_EXT * rho_m + AIR_OZONE * max(0.0, 1.0 - abs(h - 25.0) / 15.0);
}

// Height above the ground of the point s km along a ray that leaves height h going sine-elevation mu (the form that does not cancel).
float airHeightAt(float h, float mu, float s) {
    float r0 = AIR_R + h;
    return max((s * s + 2.0 * r0 * mu * s) / (sqrt(r0 * r0 + 2.0 * r0 * mu * s + s * s) + r0) + h, 0.0);
}

// Optical depth from height h to the top of the air along mu: midpoint rule, the piece ends at (k / n)^3 of the ray so the thick air at its start gets short pieces.
vec3 airOpticalDepth(float h, float mu, const int steps) {
    float r0 = AIR_R + h, rt = AIR_R + AIR_TOP;
    float len = -r0 * mu + sqrt(r0 * r0 * mu * mu + rt * rt - r0 * r0);
    vec3 od = vec3(0.0);
    for (int k = 0; k < steps; k++) {
        float u0 = float(k) / float(steps), u1 = float(k + 1) / float(steps);
        float s0 = len * u0 * u0 * u0, s1 = len * u1 * u1 * u1;
        float rr, rm;
        od += airExtinction(airHeightAt(h, mu, 0.5 * (s0 + s1)), rr, rm) * (s1 - s0);
    }
    return od;
}

// The share of the sun's light that reaches `alt` km when the sun stands at sine-elevation sunMu there; zero behind the Earth's limb, soft over the horizon.
vec3 airSun(float alt, float sunMu, const int steps) {
    float h = clamp(alt, 0.0, AIR_TOP - 0.01);
    float limb = -sqrt(h * (2.0 * AIR_R + h)) / (AIR_R + h);
    float seen = airSmooth(limb - AIR_SOFT, limb + AIR_SOFT, sunMu);
    if (seen <= 0.0) return vec3(0.0);
    return exp(-airOpticalDepth(h, max(sunMu, limb + 1e-4), steps)) * seen;
}

// The sun's colour on a layer at `alt` km for the sun `elev` radians up (normalised: about 1 for a clear sky and a high sun).
vec3 airSunColor(float alt, float elev) { return airSun(alt, sin(elev + AIR_REACH), 10) / AIR_SUN_WHITE; }

// What the air scatters towards a viewer at `alt` looking straight up (eq. 1 of Hillaire 2020 along the zenith column): the sun's light at each height, the view's
// own transmittance, the scattering coefficients and the phase functions, plus the multiple-scattering share (an isotropic term). The zenith is 90 degrees - elevation
// from the sun, so the cosine of the scattering angle is sunMu.
vec3 airZenith(float alt, float sunMu) {
    float phR = 3.0 / (16.0 * AIR_PI) * (1.0 + sunMu * sunMu);
    float phM = (1.0 - AIR_G * AIR_G) / (4.0 * AIR_PI * pow(1.0 + AIR_G * AIR_G - 2.0 * AIR_G * sunMu, 1.5));
    vec3 acc = vec3(0.0), view = vec3(1.0);
    float prev = alt;
    for (int i = 0; i < 5; i++) {
        float u = float(i + 1) / 5.0;
        float nxt = alt + (AIR_TOP - alt) * u * u;
        float h = 0.5 * (prev + nxt), ds = nxt - prev;
        prev = nxt;
        float rr, rm;
        vec3 e = airExtinction(h, rr, rm);
        vec3 sr = AIR_RAYLEIGH * rr, sm = vec3(AIR_MIE_SCAT * rm);
        vec3 step_ = exp(-e * ds);
        vec3 w = view * airSun(h, sunMu, 3) * (1.0 - step_) / max(e, vec3(1e-7));
        acc += w * (sr * phR + sm * phM + AIR_MS * (sr + sm) / (4.0 * AIR_PI));
        view *= step_;
    }
    return acc;
}

// The dome's colour on a layer at `alt`: the zenith column for this sun blended with one for a sun 6 degrees higher (the sky towards the sun is out of the Earth's shadow
// sooner; ours), then 45% of the way to its grey (the hemisphere's mean is whiter than the zenith; ours), scaled by AIR_SKY_GAIN.
vec3 airSkylight(float alt, float elev) {
    vec3 raw = mix(airZenith(alt, sin(elev + AIR_REACH)), airZenith(alt, sin(elev + AIR_REACH + 0.10472)), 0.3);
    float l = dot(raw, vec3(0.2126, 0.7152, 0.0722));
    return AIR_SKY_GAIN * mix(raw, vec3(l), 0.45);
}

vec4 contrail(vec2 res, float span, vec3 rd, vec3 sunDir, vec3 sunCol, vec3 ambTop, float mu, float golden, float day) {
    float ALT = CALT;
    vec2 f = fragCoord;
    if (CTFA >= LIFE && CTFB >= LIFE) return vec4(0.0);
    float tau = ctTau(f, true);
    if (tau < 0.004) return vec4(0.0);
    vec2 ab = CTB - CTA;
    float s = clamp(dot(f - CTA, ab) / max(dot(ab, ab), 1e-3), 0.0, 1.0);
    float age = mix(CTFA, CTFB, s);
    float lw = ctWidth(age);
    // Cross-fade with the neighbouring strokes (they overlap by CT_E km at each joint): this one's alpha is 1 - (1 - A)^w, so that the two
    // layers over each other give exactly A where the weights sum to 1. The trail's own head and tail ends do not fade.
    float flags = mod(floor(data3.w * 0.5), 8.0);
    float tAlong = dot(f - CTA, ab) / max(length(ab), 1e-3);
    float lenPx = length(ab), ePx = CT_E / CTK;
    float wt = ((mod(flags, 2.0) > 0.5) ? 1.0 : smoothstep(0.0, 2.0 * ePx, tAlong)) * ((flags > 1.5) ? 1.0 : 1.0 - smoothstep(lenPx - 2.0 * ePx, lenPx, tAlong));
    if (wt <= 0.0) return vec4(0.0);
#if Q_HEAP == 1
    // The clouds that hide it are the ones of the last sky frame, at that frame's clock, wind and span (a stroke's own span only sizes the trail).
    vec2 windKeep = WINDV;
    float tKeep = T;
    if (psky.z > 0.0) {
        WINDV = psky.xy;
        T = psky.z;
        CACHE = 1;
        vec2 at = (fragCoord - 0.5 * data1.xy) / data1.y;
        RO = windowPoint(vec2(at.x, -at.y), psky.w, rd);
    }
#endif
    float vis = cloudsBelow(rd, ALT);  // low clouds hide it
#if Q_HEAP == 1
    CACHE = 0;
    WINDV = windKeep;
    T = tKeep;
#endif
    if (vis < 0.01) return vec4(0.0);
    // Optical depth towards the sun: the ray leaves the tube after crossing half its thickness, which is a horizontal run of
    // cot(elevation) times that; three samples of the same density along the sun's projected direction.
    float sinE = max(sunDir.y, 0.0);
    float cotE = sqrt(max(1.0 - sinE * sinE, 0.0)) / max(sinE, 0.05);
    float D = min(1.1 * lw * cotE, 3.5 * lw) / CTK;  // px
    vec2 sdir = normalize(vec2(sunDir.x, -sunDir.z) + vec2(1e-4));
    float tS = 0.0;
    for (int i = 1; i <= Q_CT_SUN; i++) tS += ctTau(f + sdir * D * float(i) / float(Q_CT_SUN), false);
    tS = tS / float(Q_CT_SUN) * 0.75 / clamp(sinE, 0.25, 1.0);
    float storm = data3.w - 2.0 * floor(data3.w * 0.5);  // (contrail strokes carry flags above 2: bit 0 the head segment, bit 1 the tail)
    float phase = mix(hg(mu, 0.6) * 0.6 + hg(mu, -0.25) * 0.4, 1.0 / PI4, storm);
    float ms = (0.40 + 0.10 * mu) * exp(-0.30 * tS) + (0.22 + 0.02 * mu) * exp(-0.10 * tS) + 0.07 * exp(-0.03 * tS);
    vec3 Ls = sunCol * mix(phase, 1.0 / PI4, 0.2) * exp(-tS * 0.45) + sunCol * (0.9 / PI4) * ms;
    float edge = exp(-tau * 0.35);  // silver lining: a narrow forward lobe, where the trail is thin and the sun behind it
    Ls += sunCol * exp(-tS * 0.3) * hg(mu, 0.88) * 0.3 * edge;
    Ls *= 0.55 + 0.45 * (1.0 - exp(-tau * 6.0));
    float skySee = exp(-tau * 0.5);  // how much sky the point sees above it
    vec3 ambBot = ambTop * vec3(0.80, 0.83, 0.90);
    vec3 amb = mix(ambBot, ambTop, 0.6) * 0.82 * mix(0.7, 1.0, skySee);
    vec3 bounce = sunCol * max(sunDir.y, 0.0) * vec3(0.25, 0.22, 0.17) * 0.12 + ambBot * vec3(1.0, 0.97, 0.88) * 0.25;
    amb += bounce * (1.0 - 0.5 * skySee);  // the ground lights the underside, which is what we see
    Ls += amb;
    // Night: the sun and the sky's own light are gone, so Ls above is ~0 and the trail came out black over a navy sky (lev, 12-22 5:37 PM).
    // A trail at night is lit faintly by the moon, the stars and the glow of the ground: a little paler than the sky behind it, and thin.
    float nightK = 1.0 - mix(smoothstep(-0.20, 0.06, sunDir.y), airSmooth(0.02, 0.30, dot(ambTop, vec3(0.2126, 0.7152, 0.0722))), ATMOS);
    Ls += vec3(0.13, 0.16, 0.25) * nightK * mix(0.75, 1.0, skySee);
    float back = smoothstep(0.03, 0.91, -mu);  // back-lit relief: the pockets that see little sky go darker
    Ls *= mix(1.0, 0.49 * mix(0.42, 1.0, skySee) + 0.06, back);
    vec3 c = vec3(1.0) - exp(-Ls * 1.4);
    c = pow(c, vec3(1.0 / 1.1));
    float alpha = clamp((1.0 - exp(-tau)) * vis, 0.0, 1.0);
    alpha = 1.0 - pow(1.0 - alpha, wt);
    alpha *= 1.0 - 0.45 * nightK;  // fainter at night
    vec3 rgb = c * alpha;
    float n = grain(fragCoord) - 0.5;  // half a step of 8 bits either way, so a soft edge does not band
    alpha = clamp(alpha + n / 255.0, 0.0, 1.0);
    rgb = min(max(rgb + n / 255.0, vec3(0.0)), max(vec3(alpha), rgb));
    return vec4(rgb, alpha);
}

void main()
{
    vec2 res = data1.xy;
    T = data4.w;
    {  // data2.z is the wind's angle plus a whole number of turns of 8 pi, one for each tenth of `cloud-atmosphere` (skysource packs it; 0 turns = the plain angle)
        float turns = floor((data2.z + 12.566371) / 25.132741);
        ATMOS = clamp(turns * 0.1, 0.0, 1.0);
        WINDA = data2.z - turns * 25.132741;
    }
    int pk = int(data4.x + 0.5);
#ifndef FORCE_MODE
    MODE = (pk / 100) % 10;
#endif
    ENGINES = max(1, (pk / 1000) % 10);
    WINGSPAN = float(pk / 10000) / 1000.0;  // km
    CALT = floor(data1.w / 100000.0) / 10.0;  // contrail altitude, km
    float view = mod(data1.w, 100000.0);
    LOWK = pk % 4;
    MIDK = (pk % 100 / 4) % 2;
    HIGHK = (pk % 100 / 8) % 4;
    WISP = (MODE == 0 || MODE == 4 || MODE == 7) ? mod(data1.z, 4.0) : 0.0;
    CRES = res;
    if (MODE != 1) {
        float cf = floor(data1.w / 100000.0);
        CACHE = int(mod(cf, 2.0));
        CFLIP = mod(floor(cf / 2.0), 2.0) > 0.5;
        REAL = floor(mod(cf, 64.0) / 4.0) / 10.0;
        DIS = int(floor(data3.w * 0.5));  // parts switched off (header); 0 unless the host sets them
        R_SILVER = off(DIS_SILVER) ? 0.0 : REAL;
        R_ORDERS = off(DIS_ORDERS) ? 0.0 : REAL;
        R_NEIGH = off(DIS_NEIGH) ? 0.0 : REAL;
        R_OCCL = off(DIS_OCCL) ? 0.0 : REAL;
        R_BOUNCE = off(DIS_BOUNCE) ? 0.0 : REAL;
        R_RELIEF = off(DIS_RELIEF) ? 0.0 : REAL;
        SELFSH = REAL > 0.0 && !off(DIS_SELF);
        NTILE = floor(cf / 64.0) > 0.5;
        CDT = floor(data1.z / 4.0) * 0.001;
        if (MODE >= 3) { TEXSZ = vec2(1152.0, 768.0); NOFF = 0.0; }  // a light bake reads the noise picture alone
    }
    // In contrail mode data2.w also carries the contrail life, fluffiness, spread and wind (see below).
    // Packed as life s * 10000 + fluff 0..9 * 1000 + spread 0..9 * 100 + wind speed * 30.
    float windSpeed = MODE == 1 ? mod(data2.w, 100.0) / 30.0 : mod(data2.w, 4.0);
    FLUID = MODE == 1 ? 0.0 : floor(data2.w / 4.0) * 0.1;  // header
    LIFE = floor(data2.w / 10000.0);
    FLUFF = floor(mod(data2.w, 10000.0) / 1000.0) / 9.0;
    SPREAD = 0.6 + 0.3 * floor(mod(data2.w, 1000.0) / 100.0);
    WINDV = vec2(cos(WINDA), sin(WINDA)) * (0.3 + windSpeed);
    float storm = data3.w - 2.0 * floor(data3.w * 0.5);  // (contrail strokes carry flags above 2: bit 0 the head segment, bit 1 the tail)
    int highKind = HIGHK;
    if (MODE == 1) {
        // A contrail stroke: most of its rectangle is clear air. Decide that before the sky, the sun and the layers are worked out.
        ctSetup(res, floor(view / 1000.0) / 10.0);
        if (ctCull(fragCoord)) {
            fragColor = vec4(0.0);
            return;
        }
    }

    vec2 uv = (fragCoord - 0.5 * res) / res.y;
    uv.y = -uv.y;
    // A clear window around the camera: clouds thin out towards the middle of the view. Contrail strokes carry
    // their end points in data4.yz, so they keep the full deck (mode 1).
    if ((MODE == 0 || MODE == 2) && data4.y > 0.0) {
        float clearR = data4.y;
        float clearFade = max(0.02, data4.z);
        CLEAR = smoothstep(clearR, clearR + clearFade, length(uv));
    }
    float highCover = data3.z * CLEAR;
    // Orthographic camera looking up through the layers: parallel rays, so no horizon and no vanishing
    // point; the sky reads as a flat window, as a dashboard background should. `tilt` leans the view from
    // the zenith so cloud sides show; `span` is the width of sky across the screen height, in km.
    float span = floor(view / 1000.0) / 10.0;
    float tilt = radians(mod(view, 1000.0) - 100.0);
    CSPAN = span;
    CTILT = tilt;
    vec3 fwd = vec3(0.0, cos(tilt), sin(tilt));
    vec3 up = vec3(0.0, -sin(tilt), cos(tilt));
    vec3 right = vec3(1.0, 0.0, 0.0);
    vec3 rd = fwd;
    RO = (uv.x * right + uv.y * up) * span;
#if Q_HEAP == 1
    // Leaned over, the upper rows of the window would start above the low clouds and look past them (an overcast deck filled two thirds of the
    // picture). Start every ray below the lowest base instead; what a ray meets does not change, only that it now meets all of it.
    RO = windowPoint(uv, span, rd);
#endif
    // A virtual perspective ray only for sky colour, sun glow, halo and phase, so they sit in the frame.
    float fov = tan(radians(70.0) * 0.5) * 2.0;
    vec3 vrd = normalize(fwd + (uv.x * right + uv.y * up) * fov);
    float alt = RO.y;
    vec3 sunDir = normalize(vec3(sin(data2.x) * cos(data2.y), sin(data2.y), cos(data2.x) * cos(data2.y)));
    SUNL = normalize(sunDir + vec3(0.0, 0.7, 0.0));
    if (MODE == 5) {
        fragColor = bakeNoise(vec2(fragCoord.x, mod(fragCoord.y, 768.0)));
        return;
    }
    if (MODE >= 3) {
        fragColor = bakeVoxel(vec2(fragCoord.x, mod(fragCoord.y, 768.0)), sunDir, MODE >= 6);
        return;
    }
    float mu = dot(vrd, sunDir);
    float sunAngle = acos(clamp(mu, -1.0, 1.0));
    float day = smoothstep(-0.10, 0.15, sunDir.y);
    // Low sun: the light crosses more air, so it reddens and the sky near it warms.
    float golden = 1.0 - smoothstep(0.03, 0.35, sunDir.y);
    vec3 sunTint = mix(vec3(1.0, 0.95, 0.86), vec3(1.0, 0.55, 0.28), golden);

    // How much of the sky's own light is up: it outlasts the sun through civil twilight.
    float skyDay = smoothstep(-0.20, 0.06, sunDir.y);

    // Physical atmosphere (ATMOS > 0): the dome, the sun at the sea, and how red it is, from the same model that lights the clouds. They replace `golden`
    // and `skyDay` below (blended by ATMOS), so the sky, the cirrus and the ambient light all follow the one sun.
    float sunElev = data2.y;
    vec3 ambP = vec3(0.0), skyFrac = vec3(1.0), seaSun = vec3(1.0);
    float goldenP = 0.0;
    if (ATMOS > 0.0) {
        ambP = airSkylight(AIR_LAYER_ALT, sunElev);
        // The horizon's own sun: the air that glows at dusk is far off towards it, where the sun stands a few degrees higher.
        seaSun = airSunColor(0.0, sunElev + 0.05236);
        goldenP = airSmooth(0.25, 0.8, 1.0 - seaSun.b / max(seaSun.r, 1e-3));
        skyFrac = clamp(ambP / AIR_SKY_WHITE, 0.0, 1.3);
        skyDay = mix(skyDay, airSmooth(0.02, 0.30, dot(ambP, vec3(0.2126, 0.7152, 0.0722))), ATMOS);
        golden = mix(golden, goldenP, ATMOS);
    }

    // Sky.
    float el = clamp(vrd.y, 0.0, 1.0);
    vec3 sky = mix(vec3(0.60, 0.74, 0.90), vec3(0.10, 0.27, 0.62), pow(el, 0.5));
    sky += vec3(1.0, 0.85, 0.65) * pow(max(mu, 0.0), 6.0) * 0.30;
    sky = mix(sky, vec3(0.38, 0.42, 0.48) * (0.75 + 0.35 * el), storm * 0.9);
    sky = mix(sky, mix(vec3(0.98, 0.62, 0.42), vec3(0.30, 0.36, 0.62), pow(el, 0.4)) * (0.55 + 0.6 * pow(max(mu, 0.0), 3.0)), golden * (1.0 - storm));
    sky *= mix(0.06, 1.0, skyDay);
    if (ATMOS > 0.0) {
        // The day's gradient scaled by what is left of each colour of the dome (red goes first), plus the sunset's glow low towards the sun.
        vec3 s0 = mix(vec3(0.60, 0.74, 0.90), vec3(0.10, 0.27, 0.62), pow(el, 0.5));
        s0 += seaSun * vec3(1.0, 0.9, 0.756) * pow(max(mu, 0.0), 6.0) * 0.30;
        s0 = mix(s0, vec3(0.38, 0.42, 0.48) * (0.75 + 0.35 * el), storm * 0.9);
        vec3 sp = s0 * mix(skyFrac, vec3(1.0), storm * 0.9);
        sp += seaSun * vec3(0.98, 0.62, 0.42) * (1.0 - pow(el, 0.4)) * (0.55 + 0.6 * pow(max(mu, 0.0), 3.0)) * goldenP * (1.0 - storm);
        sp += s0 * 0.06 * (1.0 - skyDay);  // the night's floor, as before
        sky = mix(sky, sp, ATMOS);
    }
    // Mode 2 draws only the clouds, premultiplied over nothing, for the app's own sky to show through.
    bool overlay = MODE == 2;
    vec3 col = overlay ? vec3(0.0) : sky;
    float cover = 0.0;
    // Draw the high sheet and the two raymarched layers far to near, so any camera height composites right.
    vec3 sunCol = sunTint * mix(7.5, 1.4, storm) * day;
    // The sky's own light outlasts the sun: at sunrise, and through civil twilight, the whole dome is bright
    // and lights the cloud bodies from above, so they read soft grey with a cast of the sky, not dark lumps
    // lit only on the sun's side (Neal, 12-06 7 AM, against photos of an altocumulus deck at dawn).
    vec3 ambTop = mix(vec3(0.52, 0.64, 0.88), vec3(0.42, 0.46, 0.52), storm) * mix(0.008, 1.0, skyDay);
    ambTop = mix(ambTop, vec3(0.64, 0.63, 0.76) * mix(0.008, 1.0, skyDay), golden * (1.0 - storm));
#if Q_HEAP == 1
    ambTop += vec3(0.060, 0.072, 0.105) * (1.0 - skyDay);  // night: moon, stars and the glow of the ground, or whole clouds are black holes in the stars
#endif
    vec3 ambBot = ambTop * vec3(0.80, 0.83, 0.90);
    // Physical light (ATMOS): the sun's colour is worked out per layer, since a low layer loses the sun first; the dome is the same for all of them.
    float sunScale = mix(7.5, 1.4, storm);
    vec3 sunMid = sunCol, sunLow = sunCol, sunHigh = vec3(0.0), sunTrail = sunCol;
    if (ATMOS > 0.0) {
        vec3 ambStorm = vec3(0.91, 1.0, 1.13) * dot(ambP, vec3(0.2126, 0.7152, 0.0722)) * 0.73;
        vec3 ambPhys = mix(ambP, ambStorm, storm);
#if Q_HEAP == 1
        ambPhys += vec3(0.060, 0.072, 0.105) * (1.0 - skyDay);
#endif
        ambTop = mix(ambTop, ambPhys, ATMOS);
        ambBot = ambTop * vec3(0.80, 0.83, 0.90);
        Layer lowL = layerFor(0), midL = layerFor(1);
        sunLow = mix(sunCol, airSunColor(0.5 * (lowL.base + lowL.top), sunElev) * sunScale, ATMOS);
        sunMid = mix(sunCol, airSunColor(0.5 * (midL.base + midL.top), sunElev) * sunScale, ATMOS);
        if (data3.z > 0.0) sunHigh = airSunColor(HIGH_ALT_KM, sunElev);
        if (MODE == 1) sunTrail = mix(sunCol, airSunColor(max(CALT, 1.0), sunElev) * sunScale, ATMOS);
        // (a sun that is gone lights nothing, and the march then skips its rays)
        sunLow *= step(0.002, max(sunLow.r, max(sunLow.g, sunLow.b)));
        sunMid *= step(0.002, max(sunMid.r, max(sunMid.g, sunMid.b)));
        sunTrail *= step(0.002, max(sunTrail.r, max(sunTrail.g, sunTrail.b)));
    }
    float phase = mix(hg(mu, 0.6) * 0.6 + hg(mu, -0.25) * 0.4, 1.0 / PI4, storm);
    const float HIGH_ALT = 9.0;
    if (MODE == 1) {
        fragColor = contrail(res, span, rd, sunDir, sunTrail, ambTop, mu, golden, day) * globalAlpha;
        return;
    }
    Layer mid = layerFor(1);
    Layer low = layerFor(0);
    float dist[3];
    float tHigh = (HIGH_ALT - alt) / rd.y;
    dist[0] = (highCover > 0.0 && tHigh > 0.0 && abs(rd.y) > 0.01) ? tHigh : -1.0;
    vec2 sm = slab(rd, mid.base, mid.top);
    dist[1] = (mid.cover > 0.0 && sm.x < sm.y) ? sm.x : -1.0;
    vec2 sl = slab(rd, low.base, low.top);
    dist[2] = (low.cover > 0.0 && sl.x < sl.y) ? sl.x : -1.0;
#if Q_HEAP == 1
    // The low clouds come first, since where they are thick nothing behind them has to be worked out.
    float tFront = 1.0;
    vec3 front = dist[2] >= 0.0 ? marchHeap(rd, low, sunDir, sunLow, ambTop, ambBot, sky, mu, tFront) : vec3(0.0);
    if (tFront < 0.02) dist[0] = dist[1] = -1.0;
#endif
    float transmit = 1.0;
    float transmitLow = 1.0;  // the raymarched layers only (the high sheet keeps its own cover)
    float veil = 0.0;
    for (int pass = 0; pass < 3; pass++) {
        int pick = -1;
        float far = -0.5;
        for (int j = 0; j < 3; j++) if (dist[j] > far) { far = dist[j]; pick = j; }
        if (pick < 0) break;
        dist[pick] = -1.0;
#if Q_HEAP == 1
        if (pick > 0) {
            float t = pick == 2 ? tFront : 1.0;
            vec3 c = pick == 2 ? front : marchHeap(rd, mid, sunDir, sunMid, ambTop, ambBot, sky, mu, t);
            col = col * t + c; transmit *= t; transmitLow *= t;
#else
        if (pick == 1) {
            float t = 1.0;
            vec3 c = march(rd, mid, Q_STEPS_MID, mu, sunDir, sunMid, ambTop, ambBot, phase, t);
            col = col * t + c; transmit *= t; transmitLow *= t;
        } else if (pick == 2) {
            float t = 1.0;
            vec3 c = march(rd, low, low.kind == 3 || low.kind == 0 ? Q_STEPS_LOW : Q_STEPS_LOW_FLAT, mu, sunDir, sunLow, ambTop, ambBot, phase, t);
            col = col * t + c; transmit *= t; transmitLow *= t;
#endif
        } else {
    // High layer: a thin sheet at ~9 km.
    {
        vec2 pc = RO.xz + rd.xz * tHigh;
        float ca = WINDA;
        mat2 rot = mat2(cos(ca), -sin(ca), sin(ca), cos(ca));
        vec2 w = rot * pc + vec2(T * 0.01 * (0.3 + windSpeed), 0.0);
        float m;
        float fade = smoothstep(0.08, 0.45, abs(rd.y));
        if (highKind == 1) {
            // Cirrostratus: smooth milky veil (the classic halo cloud).
            float c = fbm(vec3(w * 0.08, 7.0 + T * 0.002), 4);
            m = highCover * (0.25 + 0.35 * smoothstep(0.3, 0.7, c)) * smoothstep(0.02, 0.3, abs(rd.y));
            veil = m;
        } else if (highKind == 2) {
            // Cirrocumulus: fine ripples of tiny grains.
            vec2 r = w * vec2(1.2, 1.2);
            float grain = worley(vec3(r * 4.0, 1.0)) * 0.75 + vnoise(vec3(r * 12.0, 3.0)) * 0.25;
            float ripple = 0.5 + 0.5 * sin(r.y * 9.0 + fbm(vec3(r * 0.6, 3.0), 2) * 14.0);
            float patches = ssafe(1.0 - highCover, 1.0, fbm(vec3(w * 0.15, 2.0), 3) / 0.7);
            // Secondary fractal density mask: domain-warped, so the sheet breaks into drifting
            // islands and clear lanes of different sizes instead of covering evenly.
            vec2 mw = w * 0.05 + (vec2(fbm(vec3(w * 0.03, 11.0), 3), fbm(vec3(w * 0.03, 17.0), 3)) - 0.5) * 2.5;
            float mask = fbm(vec3(mw, 5.0 + T * 0.001), 5);
            float cut = mix(0.6, 0.4, highCover);
            float dens = smoothstep(cut - 0.06, cut + 0.14, mask);
            // Thin the grains toward each island's edge rather than cutting them off.
#if Q_HEAP == 1
            // (Where the lower edge passes 0.8 the ramp below turns round and fills the clear sky, with a hard rim.)
            vec2 rw = r + (vec2(vnoise(vec3(r * 1.3, 21.0)), vnoise(vec3(r * 1.3, 27.0))) - 0.5) * 0.5;
            float fleece = worley(vec3(rw * 3.2, 1.0)) * 0.7 + worley(vec3(rw * 7.0, 4.0)) * 0.3;
            float g = mix(0.16, 1.0, smoothstep(mix(0.62, 0.38, dens), mix(0.85, 0.72, dens), fleece * (0.8 + 0.3 * ripple)));
            m = g * mix(0.5, 1.0, patches) * dens * fade * 0.85;
#else
            float g = ssafe(mix(0.9, 0.42, dens), 0.8, grain * (0.75 + 0.35 * ripple));
            m = g * patches * dens * fade * 0.9;
#endif
        } else {
            // Cirrus: wind-stretched, warped streaks.
            vec2 s = w * vec2(0.12, 0.5);
            vec3 q = vec3(s, 3.0);
            vec2 warp = vec2(fbm(q * 1.7, 3), fbm(q * 1.7 + 5.2, 3)) - 0.5;
            float c = fbm(vec3(q.xy + warp * 0.6, q.z + T * 0.003) * vec3(1.0, 3.5, 1.0), 5);
            m = smoothstep(0.60 - 0.22 * highCover, 0.90, c) * highCover * fade;
            // Fine fibres along the wind, a frayed falling edge, and a breakup mask so bands come and go.
            vec2 fw = w + warp * 3.0;
            float fib = fbm(vec3(fw.x * 0.35, fw.y * 9.0, 4.0), 4);
            float fray = fbm(vec3(fw.x * 1.5, fw.y * 4.0, 8.0), 3);
            float brk = smoothstep(0.3, 0.6, fbm(vec3(w * 0.04, 13.0 + T * 0.001), 4));
            m *= mix(0.25, 1.15, smoothstep(0.35, 0.7, fib)) * mix(0.6, 1.0, fray) * mix(0.15, 1.0, brk) * 1.3;
#if Q_HEAP == 1
            if (FLUID > 0.0) {
                // Fibres from the fluid tile: the wind-stretched coordinates are folded by its vector and the sheet's thin part is torn along them. The thick middle stays.
                vec3 fx = vec3(fw.x * 0.06, fw.y * 0.45, T * 0.0003);
                vec4 ft = fluidAt(fx);
                vec4 ft2 = fluidAt(vec3((fw.x + ft.g * 1.2) * 0.17, (fw.y + ft.b * 0.25) * 1.3, 0.5 + T * 0.0004));
                float wisp = smoothstep(0.22, 0.78, mix(ft.r, ft2.r, 0.55));
                m *= mix(1.0, mix(0.15, 1.25, wisp), Q_FLUID_CIRRUS * FLUID * (1.0 - smoothstep(0.2, 0.9, m)));
            }
#endif
        }
        vec3 cc = mix(vec3(0.98, 0.98, 1.0), vec3(1.0, 0.62, 0.52), golden * (1.0 - storm)) * (0.85 + 2.0 * pow(max(mu, 0.0), 8.0)) * mix(0.08, 1.0, day);
        if (ATMOS > 0.0) {  // cirrus is nine kilometres up: it keeps the sun, red, long after the low clouds have lost it
            vec3 ccP = (vec3(0.98, 0.98, 1.0) * min(sunHigh, vec3(1.0)) + vec3(0.04, 0.05, 0.08)) * (0.85 + 2.0 * pow(max(mu, 0.0), 8.0));
            cc = mix(cc, ccP, ATMOS * (1.0 - storm));
        }
        float a = clamp(m * 0.8, 0.0, 1.0);
        col = mix(col, cc, a);
        cover = cover * (1.0 - a) + a;
        transmit *= 1.0 - a * 0.5;
    }
        }
    }

    if (overlay) {
        cover = 1.0 - (1.0 - cover) * transmitLow;
        // The colour is normalised by the cover, so a thin cloud reads as its full colour; how bright that colour
        // is comes from the light alone (sun and the sky's own light, `ambTop`), so at night it is dark by itself.
        // (A forced night gate used to stand here: it darkened dawn too. Neal 12-06: let the lighting do it.)
        vec3 c = col / max(cover, 1e-4);
        c = vec3(1.0) - exp(-c * 1.4);
        c = pow(c, vec3(1.0 / 1.1));
        float alpha = cover;
        vec3 rgb = c * cover;
        if (CACHE == 1 && !off(DIS_GRAIN)) {
            // Grain: half a step of 8 bits either way, so smooth gradients do not band. The colour stays under the alpha it was under.
            float n = grain(fragCoord) - 0.5;
            if (alpha > 0.0) alpha = clamp(alpha + n / 255.0, 0.0, 1.0);
            rgb = min(max(rgb + n / 255.0, vec3(0.0)), max(vec3(alpha), rgb));
        }
        fragColor = vec4(rgb, alpha) * globalAlpha;
        return;
    }
    // Sun disc, glow, 22-degree halo and lens ghosts, dimmed by the clouds in front.
    if (!off(DIS_HALO)) {
        float vis = day * (1.0 - storm) * transmit;
        col += mix(vec3(1.0, 0.95, 0.85), min(seaSun * vec3(1.0, 1.0, 0.99), vec3(1.0)), ATMOS) * (exp(-sunAngle * sunAngle * 9000.0) * 6.0 + exp(-sunAngle * 18.0) * 0.45) * vis;
        float haloK = vis * (0.3 + highCover * (highKind == 1 ? 3.0 : 1.0));
        float r22 = 0.3840;
        col += vec3(1.0, 0.45, 0.35) * exp(-pow((sunAngle - r22 + 0.008) / 0.007, 2.0)) * 0.05 * haloK;
        col += vec3(0.95, 0.95, 0.8) * exp(-pow((sunAngle - r22) / 0.010, 2.0)) * 0.05 * haloK;
        col += vec3(0.4, 0.55, 1.0) * exp(-pow((sunAngle - r22 - 0.010) / 0.010, 2.0)) * 0.06 * haloK;
        float sz = dot(sunDir, fwd);
        if (sz > 0.0) {
            vec2 sp = vec2(dot(sunDir, right), dot(sunDir, up)) / sz / fov;
            for (int g = 0; g < 5; g++) {
                float k = 0.35 + float(g) * 0.33;
                vec2 gp = sp * (1.0 - 2.0 * k);
                float rad = 0.012 + 0.010 * float((g * 7) % 3);
                col += vec3(0.75, 0.85, 1.0) * smoothstep(rad, rad * 0.4, length(uv - gp)) * 0.05 * vis;
            }
        }
    }

    col = vec3(1.0) - exp(-col * 1.4);
    col = pow(col, vec3(1.0 / 1.1));
    if (CACHE == 1 && !off(DIS_GRAIN)) col = clamp(col + (grain(fragCoord) - 0.5) / 255.0, 0.0, 1.0);
    fragColor = vec4(col, 1.0) * globalAlpha;
}
