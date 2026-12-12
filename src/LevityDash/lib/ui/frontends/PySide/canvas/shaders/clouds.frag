#version 440

QC_INCLUDE "customfrag.glsl"

// Volumetric cloud sky (spike). Three layers, each with its own cover and cloud type:
//   low  (raymarched): 0 cumulus, 1 stratocumulus, 2 stratus, 3 cumulonimbus
//   mid  (raymarched): 0 altocumulus, 1 altostratus
//   high (thin sheet): 0 cirrus, 1 cirrostratus, 2 cirrocumulus
// Plus sun glow, 22 degree halo and lens ghosts. Time comes from the host (data4.w), not iTime.
//
// data1 = (width px, height px, wispiness 0..2, view: round(span km * 10) * 1000 + tilt deg + 100)
// data2 = (sun azimuth rad from the view direction, sun elevation rad, wind direction rad, wind speed)
// data3 = (low cover, mid cover, high cover, storm 0..1)
// data4 = (low type + 4 * mid type + 8 * high type + 100 * mode, a, b, time s)
//
// Mode 0 draws the sky; mode 2 only the clouds, premultiplied over nothing (the app draws its own sky under
// them). Mode 1 draws one straight contrail segment as a stroke over it: data4.y and .z are
// its ends in pixels ((x + 1024) * 4096 + y + 1024, head first), data1.z the seconds since the aircraft
// passed each end (head * 4096 + tail), data2.w the contrail life and wind (life s * 1000 + speed * 100).
// The clouds below the contrail are marched cheaply so they // hide it.

float hash13(vec3 p) {
    p = fract(p * 0.1031);
    p += dot(p, p.zyx + 31.32);
    return fract((p.x + p.y) * p.z);
}

float vnoise(vec3 x) {
    vec3 i = floor(x);
    vec3 f = fract(x);
    f = f * f * (3.0 - 2.0 * f);
    return mix(mix(mix(hash13(i), hash13(i + vec3(1, 0, 0)), f.x),
                   mix(hash13(i + vec3(0, 1, 0)), hash13(i + vec3(1, 1, 0)), f.x), f.y),
               mix(mix(hash13(i + vec3(0, 0, 1)), hash13(i + vec3(1, 0, 1)), f.x),
                   mix(hash13(i + vec3(0, 1, 1)), hash13(i + vec3(1, 1, 1)), f.x), f.y), f.z);
}

float fbm(vec3 p, int octaves) {
    float a = 0.5, t = 0.0, n = 0.0;
    for (int i = 0; i < 6; i++) {
        if (i >= octaves) break;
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
        if (i >= octaves) break;
        t += a * (1.0 - abs(vnoise(p) * 2.0 - 1.0));
        n += a;
        p = p * 2.13 + vec3(5.3, 11.9, 1.7);
        a *= 0.5;
    }
    return t / n;
}

// Worley (cellular) noise, inverted so cell centres are 1: round, packed lumps.
float worley(vec3 p) {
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
int MODE = 0, LOWK = 0, MIDK = 0, HIGHK = 0, ENGINES = 1;
float WINGSPAN = 0.0, CALT = 0.0;
vec2 WINDV = vec2(0.0);
vec3 RO = vec3(0.0);  // camera position, km (y = altitude)
float FAR = 0.0;  // 0 near .. 1 far: drops fine detail that would only alias into grain at a distance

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
    float storm = data3.w;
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

float coverage(vec2 xz, Layer L) {
    float c = fbm(vec3(xz * L.cell + WINDV * T * 0.02 * (L.cell / 0.22) + L.offset, 0.5), 4);
    c = clamp((c - 0.28) / 0.44, 0.0, 1.0);  // value-noise fbm sits around 0.3..0.7: stretch it to 0..1
    return remap(c, 1.0 - L.cover, 1.0, 0.0, 1.0);
}

// Edge detail in the manner of Nubis and bevy_atmos (MIT/Apache, technique only): Worley fbm erodes the
// thin edges; it is inverted with height (wispy underneath, billowy on top), its sample point is pushed
// along a flow field so edges tear into strands, and a fringe term thins the outermost shell into wisps.
float erode(float d, vec3 q, float h, float cov, float scale) {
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

float density(vec3 p, Layer L, bool cheap) {
    float h = (p.y - L.base) / (L.top - L.base);
    if (h < 0.0 || h > 1.0) return 0.0;
    float cov = coverage(p.xz, L);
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
        float wisp = WISP;
        // A thin veil around each mass: an inflated dome filled with wind-stretched streaks. Low density,
        // so it reads as translucent wisps torn off the edges rather than more solid cloud.
        float veilShape = clamp((hmax + 0.06 - hb) * 4.0, 0.0, 1.0) * smoothstep(0.0, 0.05, hb);
        float veil = 0.0;
        if (veilShape > 0.0 && wisp > 0.0) {
            float ca = data2.z;
            vec2 w = mat2(cos(ca), -sin(ca), sin(ca), cos(ca)) * q.xz;
            float streak = fbm(vec3(w.x * 1.6, q.y * 3.0, w.y * 3.0) + vec3(0.0, 0.0, T * 0.02), cheap ? 2 : 4);
            veil = veilShape * smoothstep(0.55, 0.8, streak) * 0.07 * wisp;
        }
        d = clamp((hmax - hb) * 4.0, 0.0, 1.0) * smoothstep(0.0, 0.05, hb);
        if (d <= 0.0) return veil;
        d = remap(d, (1.0 - billow(q * 0.9, cheap ? 1 : 3)) * 0.45, 1.0, 0.0, 1.0);
        if (!cheap && d > 0.0) {
            // Finer lumps on the surface (two more scales), then torn, wispy edges.
            d = remap(d, (1.0 - billow(q * 3.2, 2)) * 0.42, 1.0, 0.0, 1.0);
            d = remap(d, (1.0 - billow(q * 7.0, 1)) * 0.1, 1.0, 0.0, 1.0);
            d = erode(d, q, h, cov, 1.0);
            // Texture inside: denser and thinner patches, so light and shadow break up across the face.
            d *= mix(0.55, 1.0, fbm(q * 5.0, 3));
        }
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
            d *= mix(0.5, 1.0, fbm(q * 5.0, 3));
        }
    } else if (L.kind == 2) {
        // Stratus: a soft, nearly featureless grey sheet.
        d = smoothstep(0.0, 0.5, cov) * smoothstep(0.0, 0.25, h) * ssafe(1.0, 0.4, h);
        if (d <= 0.0) return 0.0;
        d *= mix(0.55, 1.0, fbm(q * 0.6, cheap ? 1 : 3));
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
        d = smoothstep(0.0, 0.6, cov) * smoothstep(0.0, 0.3, h) * ssafe(1.0, 0.5, h);
        if (d <= 0.0) return 0.0;
        d *= mix(0.4, 1.0, fbm(q * vec3(0.5, 1.0, 1.5), cheap ? 1 : 3));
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

// Raymarch one layer; returns colour added, updates transmittance.
vec3 march(vec3 rd, Layer L, int steps, float mu, vec3 sunDir, vec3 sunCol, vec3 ambTop, vec3 ambBot, float phase, inout float transmit) {
    vec3 acc = vec3(0.0);
    if (L.cover <= 0.0) return acc;
    vec2 span = slab(rd, L.base, L.top);
    float t0 = span.x;
    if (span.x >= span.y || t0 > 80.0) return acc;
    float t1 = min(span.y, t0 + (L.kind == 3 ? 70.0 : 30.0));
    // Steps no longer than ~300 m so small clouds are not stepped over; empty air is crossed at double stride.
    float dt = clamp((t1 - t0) / float(steps), 0.04, 0.15);
    // Interleaved gradient noise, rotated every frame by the golden ratio: an even spread of start offsets
    // that temporal accumulation averages away (the bevy_atmos choice; a plain hash leaves banding).
    float ign = fract(52.9829189 * fract(dot(fragCoord, vec2(0.06711056, 0.00583715))));
    float jitter = fract(ign + floor(fract(T * 61.7) * 64.0) * 0.6180339887 + L.base * 0.37);
    float before = transmit;
    float t = t0 + jitter * dt;
    bool coarse = true;
    int empty = 0;
    for (int i = 0; i < 320; i++) {
        if (t > t1) break;
        vec3 p = RO + rd * t;
        FAR = smoothstep(3.0, 14.0, t);
        float d = density(p, L, FAR > 0.85);
        // Crossing empty air at a coarse stride: on the first hit, step back and come in at the fine stride.
        if (d > 0.002 && coarse) { coarse = false; empty = 0; t = max(t0, t - dt * 2.5); continue; }
        if (d > 0.002) {
            empty = 0;
            float od = 0.0;
            float ls = 0.12 * (L.top - L.base) / 1.8;
            // The light ray starts at a jittered place too: with a low sun its fixed steps lie almost flat across
            // the layer and printed the same lumps' shadows as diagonal streaks (Neal, 12-06 "weird dark folds").
            float lj = fract(jitter * 1.618 + float(i) * 0.38196);
            vec3 lp = p - sunDir * ls * lj;
            for (int k = 0; k < 5; k++) {
                lp += sunDir * ls;
                od += density(lp, L, true) * ls;
                ls *= 1.7;
            }
            float h = clamp((p.y - L.base) / (L.top - L.base), 0.0, 1.0);
            vec3 Ls = vec3(0.0);
            float a = 1.0, b = 1.0, c = 1.0;
            for (int o = 0; o < 3; o++) {
                Ls += sunCol * a * exp(-od * L.extinction * 0.45 * b) * mix(1.0 / PI4, phase, c);
                a *= 0.5; b *= 0.35; c *= 0.5;
            }
            Ls *= mix(0.55, 1.0, 1.0 - exp(-d * 6.0)) * L.grey;
            // Crease occlusion (after cloud-surfing, MIT): one coarse density probe a little towards the viewer
            // and up. Dense there means cloud on several sides, a fold between lumps: its sky light dims to a
            // blue-grey. Thin there means a bulge: it keeps its light and catches a brighter rim of sun.
            float occ = 1.0;
            if (L.kind != 2 && L.kind != 5) {
                float po = 0.16 * (L.top - L.base);
                float dB = density(p - rd * po + vec3(0.0, po * 0.4, 0.0), L, true);
                occ = mix(0.6, 1.0, exp(-dB * 1.4));  // a soft dimming: at 0.28 the folds read as dark cuts (Neal, 12-06)
                Ls *= mix(0.85, 1.08, occ);
            }
            Ls += mix(ambBot, ambTop, h) * (0.55 + 0.45 * h) * mix(0.75, 1.0, L.grey) * occ;
            float s = exp(-d * L.extinction * dt);
            acc += transmit * Ls * (1.0 - s);
            transmit *= s;
            if (transmit < 0.01) break;
            t += dt;
        } else {
            t += coarse ? dt * 3.0 : dt;
            // Back to the coarse stride only after a run of empty fine samples: one empty sample inside an
            // eroded cloud used to send the ray striding over the thin shell beyond it, leaving pinholes.
            if (!coarse && d <= 0.0 && ++empty >= 4) coarse = true;
        }
    }
    // Far clouds fade into the horizon haze.
    float haze = exp(-t0 * 0.012);
    float gained = before - transmit;
    transmit = before - gained * haze;
    return acc * haze;
}

// Transmittance of the low and mid layers between the camera and altitude `top`, cheaply (no jitter, so
// it does not flicker without accumulation).
float cloudsBelow(vec3 rd, float top) {
    float od = 0.0;
    for (int w = 0; w < 2; w++) {
        Layer L = layerFor(w);
        if (L.cover <= 0.0) continue;
        vec2 s = slab(rd, L.base, min(L.top, top));
        if (s.x >= s.y) continue;
        float dt = (s.y - s.x) / 14.0;
        for (int i = 0; i < 14; i++) {
            vec3 p = RO + rd * (s.x + (float(i) + 0.5) * dt);
            od += density(p, L, true) * L.extinction * dt;
        }
    }
    return exp(-od);
}

vec2 unpackPx(float v) {
    float a = floor(v / 4096.0);
    return vec2(a, v - a * 4096.0) - 1024.0;
}

// One contrail segment. A fresh trail is two thin bright lines (the engines) that merge within seconds,
// then spreads into a soft band; lumps and fibres grow along it as it ages, and it fades at the end of its
// life. Noise is in world space and drifts with the wind, like the trail itself.
vec4 contrail(vec2 res, float span, vec3 rd, vec3 sunDir, vec3 sunCol, vec3 ambTop, float mu, float golden, float day) {
    float ALT = CALT;
    vec2 a = unpackPx(data4.y), b = unpackPx(data4.z);
    float fa = floor(data1.z / 4096.0);
    float fb = data1.z - fa * 4096.0;
    vec2 f = fragCoord;
    vec2 ab = b - a;
    float s0 = dot(f - a, ab) / max(dot(ab, ab), 1e-3);
    float s = clamp(s0, 0.0, 1.0);
    float ends = 1.0 - smoothstep(0.0, 0.02, s0 - 1.0);  // no round cap at the old end
    vec2 side = f - (a + ab * s);
    float across = length(side) / res.y * span;  // km
    float sgn = sign(ab.x * side.y - ab.y * side.x);
    float age = mix(fa, fb, s);  // seconds since the aircraft passed this point
    if (age >= LIFE) return vec4(0.0);
    float t = (ALT - RO.y) / rd.y;
    vec3 P = RO + rd * t;
    vec2 w = P.xz + WINDV * T * 0.03;
    // Two parallel lines, one from each side of the aircraft (the wingtip vortices keep them apart). Each
    // spreads with age and they drift slowly apart, so they blur into one band only late in the trail.
    vec2 dir = normalize(vec2(ab.x, -ab.y));
    float along = dot(w, dir);
    float xs = across * sgn;
    // The exhaust starts as one line per engine (engines along ~0.7 of the span) and is wound into the two
    // wingtip vortices, pi/4 of the span apart, within ~15 s. From then on each vortex line is its own
    // cloud: it puffs out on its own (its own width, wobble and lumps), and the two drift slowly apart, so
    // the trail stays two lines with sky between them rather than one band spreading as a whole.
    float roll = smoothstep(0.0, 15.0, age);
    float gap = WINGSPAN * 0.785 * 0.5 + 0.00035 * age;
    float heft = mix(0.75, 1.15, smoothstep(20.0, 70.0, WINGSPAN * 1000.0)) * mix(1.1, 0.85, smoothstep(9.0, 12.5, ALT));
    float erode = (0.6 * smoothstep(5.0, 90.0, age) + 0.35 * smoothstep(0.5 * LIFE, LIFE, age)) * mix(0.35, 1.2, FLUFF);
    int lines = (ENGINES >= 3 && roll < 1.0) ? 4 : 2;
    float dens = 0.0;
    for (int e = 0; e < 4; e++) {
        if (e >= lines) break;
        float side = (e % 2 == 0) ? 1.0 : -1.0;
        float id = float(e % 2) * 17.3;  // the two vortex lines differ; engine lines on one side share
        float start = lines == 4 ? (e < 2 ? 0.13 : 0.3) * WINGSPAN : (ENGINES == 1 ? 0.0 : 0.15 * WINGSPAN);
        float centre = side * mix(start, gap, roll);
        // Each line wobbles and swells along its length with its own noise.
        float wob = (fbm(vec3(along * 3.0, id, 1.0), 3) - 0.5) * 0.9;
        float swell = 0.55 + 0.9 * fbm(vec3(along * 4.0, id + 5.0, 2.0), 3);
        float lw = (0.002 + 0.0011 * pow(age, 0.72) + 0.00012 * max(age - 40.0, 0.0)) * SPREAD * mix(1.0, swell, smoothstep(5.0, 60.0, age));
        centre += wob * lw * smoothstep(5.0, 60.0, age);
        // A fresh line is thinner than a pixel: widen it to one and dim it to match, or the pixel grid
        // samples it into dots.
        float px = span / res.y;
        float lwDraw = max(lw, px * 0.8);
        float x = (xs - centre) / lwDraw;
        float core = exp(-x * x * mix(3.0, 1.4, smoothstep(0.0, 30.0, age)));
        // Lumps along each line (the beads of an ageing vortex), then its edge eroded by fine noise.
        float lumps = fbm(vec3(along * 18.0, x * 0.6 + id, 4.2), 3);
        core *= mix(1.0, 0.65 + 0.6 * lumps, smoothstep(3.0, 40.0, age));
        float n = fbm(vec3(w * 9.0 + id, 1.7), 4);
        float k = erode * (1.0 - n);
        core = clamp((core - k) / max(1.0 - k, 0.05), 0.0, 1.0);
        // A soft, ragged halo of ice around each line, growing as it ages.
        float halo = exp(-abs(x) * mix(1.4, 0.55, FLUFF)) * smoothstep(0.35, 0.75, fbm(vec3(w * 16.0 + id, 9.0), 3));
        core = max(core, halo * mix(0.05, 0.9, FLUFF) * smoothstep(5.0, 60.0, age));
        float thin = pow(0.002 / lw, 0.35) * (lw / lwDraw);
        dens += core * thin * (lines == 4 ? 0.65 : 1.0);
    }
    dens = min(dens, 1.0) * 1.1 * heft * ends;
    // Forms ~100 m behind the aircraft, fades over the last half of its life.
    dens *= smoothstep(0.0, 0.45, age) * (1.0 - smoothstep(0.2 * LIFE, LIFE, age));
    dens *= cloudsBelow(rd, ALT);
    float alpha = clamp(dens, 0.0, 1.0);
    vec3 lit = sunCol * 0.16 * (0.8 + 2.5 * pow(max(mu, 0.0), 8.0)) + ambTop * 0.75;
    vec3 c = vec3(1.0) - exp(-lit * 1.4);
    c = pow(c, vec3(1.0 / 1.1));
    return vec4(c * alpha, alpha);
}

void main()
{
    vec2 res = data1.xy;
    T = data4.w;
    int pk = int(data4.x + 0.5);
    MODE = (pk / 100) % 10;
    ENGINES = max(1, (pk / 1000) % 10);
    WINGSPAN = float(pk / 10000) / 1000.0;  // km
    CALT = floor(data1.w / 100000.0) / 10.0;  // contrail altitude, km
    float view = mod(data1.w, 100000.0);
    LOWK = pk % 4;
    MIDK = (pk % 100 / 4) % 2;
    HIGHK = (pk % 100 / 8) % 4;
    WISP = MODE == 0 ? data1.z : 0.0;
    // In contrail mode data2.w also carries the contrail life, fluffiness, spread and wind (see below).
    // Packed as life s * 10000 + fluff 0..9 * 1000 + spread 0..9 * 100 + wind speed * 30.
    float windSpeed = MODE == 1 ? mod(data2.w, 100.0) / 30.0 : data2.w;
    LIFE = floor(data2.w / 10000.0);
    FLUFF = floor(mod(data2.w, 10000.0) / 1000.0) / 9.0;
    SPREAD = 0.6 + 0.3 * floor(mod(data2.w, 1000.0) / 100.0);
    WINDV = vec2(cos(data2.z), sin(data2.z)) * (0.3 + windSpeed);
    float storm = data3.w;
    int highKind = HIGHK;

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
    vec3 fwd = vec3(0.0, cos(tilt), sin(tilt));
    vec3 up = vec3(0.0, -sin(tilt), cos(tilt));
    vec3 right = vec3(1.0, 0.0, 0.0);
    vec3 rd = fwd;
    RO = (uv.x * right + uv.y * up) * span;
    // A virtual perspective ray only for sky colour, sun glow, halo and phase, so they sit in the frame.
    float fov = tan(radians(70.0) * 0.5) * 2.0;
    vec3 vrd = normalize(fwd + (uv.x * right + uv.y * up) * fov);
    float alt = RO.y;
    vec3 sunDir = normalize(vec3(sin(data2.x) * cos(data2.y), sin(data2.y), cos(data2.x) * cos(data2.y)));
    float mu = dot(vrd, sunDir);
    float sunAngle = acos(clamp(mu, -1.0, 1.0));
    float day = smoothstep(-0.10, 0.15, sunDir.y);
    // Low sun: the light crosses more air, so it reddens and the sky near it warms.
    float golden = 1.0 - smoothstep(0.03, 0.35, sunDir.y);
    vec3 sunTint = mix(vec3(1.0, 0.95, 0.86), vec3(1.0, 0.55, 0.28), golden);

    // How much of the sky's own light is up: it outlasts the sun through civil twilight.
    float skyDay = smoothstep(-0.20, 0.06, sunDir.y);

    // Sky.
    float el = clamp(vrd.y, 0.0, 1.0);
    vec3 sky = mix(vec3(0.60, 0.74, 0.90), vec3(0.10, 0.27, 0.62), pow(el, 0.5));
    sky += vec3(1.0, 0.85, 0.65) * pow(max(mu, 0.0), 6.0) * 0.30;
    sky = mix(sky, vec3(0.38, 0.42, 0.48) * (0.75 + 0.35 * el), storm * 0.9);
    sky = mix(sky, mix(vec3(0.98, 0.62, 0.42), vec3(0.30, 0.36, 0.62), pow(el, 0.4)) * (0.55 + 0.6 * pow(max(mu, 0.0), 3.0)), golden * (1.0 - storm));
    sky *= mix(0.06, 1.0, skyDay);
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
    vec3 ambBot = ambTop * vec3(0.80, 0.83, 0.90);
    float phase = mix(hg(mu, 0.6) * 0.6 + hg(mu, -0.25) * 0.4, 1.0 / PI4, storm);
    const float HIGH_ALT = 9.0;
    if (MODE == 1) {
        fragColor = contrail(res, span, rd, sunDir, sunCol, ambTop, mu, golden, day) * globalAlpha;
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
    float transmit = 1.0;
    float transmitLow = 1.0;  // the raymarched layers only (the high sheet keeps its own cover)
    float veil = 0.0;
    for (int pass = 0; pass < 3; pass++) {
        int pick = -1;
        float far = -0.5;
        for (int j = 0; j < 3; j++) if (dist[j] > far) { far = dist[j]; pick = j; }
        if (pick < 0) break;
        dist[pick] = -1.0;
        if (pick == 1) {
            float t = 1.0;
            vec3 c = march(rd, mid, 48, mu, sunDir, sunCol, ambTop, ambBot, phase, t);
            col = col * t + c; transmit *= t; transmitLow *= t;
        } else if (pick == 2) {
            float t = 1.0;
            vec3 c = march(rd, low, low.kind == 3 || low.kind == 0 ? 64 : 40, mu, sunDir, sunCol, ambTop, ambBot, phase, t);
            col = col * t + c; transmit *= t; transmitLow *= t;
        } else {
    // High layer: a thin sheet at ~9 km.
    {
        vec2 pc = RO.xz + rd.xz * tHigh;
        float ca = data2.z;
        mat2 rot = mat2(cos(ca), -sin(ca), sin(ca), cos(ca));
        vec2 w = rot * pc + vec2(T * 0.01 * (0.3 + data2.w), 0.0);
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
            float g = ssafe(mix(0.9, 0.42, dens), 0.8, grain * (0.75 + 0.35 * ripple));
            m = g * patches * dens * fade * 0.9;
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
        }
        vec3 cc = mix(vec3(0.98, 0.98, 1.0), vec3(1.0, 0.62, 0.52), golden * (1.0 - storm)) * (0.85 + 2.0 * pow(max(mu, 0.0), 8.0)) * mix(0.08, 1.0, day);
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
        fragColor = vec4(c * cover, cover) * globalAlpha;
        return;
    }
    // Sun disc, glow, 22-degree halo and lens ghosts, dimmed by the clouds in front.
    float vis = day * (1.0 - storm) * transmit;
    col += vec3(1.0, 0.95, 0.85) * (exp(-sunAngle * sunAngle * 9000.0) * 6.0 + exp(-sunAngle * 18.0) * 0.45) * vis;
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

    col = vec3(1.0) - exp(-col * 1.4);
    col = pow(col, vec3(1.0 / 1.1));
    fragColor = vec4(col, 1.0) * globalAlpha;
}
