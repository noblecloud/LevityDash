#version 440

QC_INCLUDE "customfrag.glsl"

// Volumetric cloud sky (spike). Three layers, each with its own cover and cloud type:
//   low  (raymarched): 0 cumulus, 1 stratocumulus, 2 stratus, 3 cumulonimbus
//   mid  (raymarched): 0 altocumulus, 1 altostratus
//   high (thin sheet): 0 cirrus, 1 cirrostratus, 2 cirrocumulus
// Plus sun glow, 22 degree halo and lens ghosts. Time comes from the host (data4.w), not iTime.
//
// data1 = (width px, height px, field of view deg, view pitch deg)
// data2 = (sun azimuth rad from the view direction, sun elevation rad, wind direction rad, wind speed)
// data3 = (low cover, mid cover, high cover, storm 0..1)
// data4 = (low type, mid type, high type, time s)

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

float remap(float v, float l0, float h0, float l1, float h1) {
    return l1 + (clamp(v, l0, h0) - l0) / (h0 - l0) * (h1 - l1);
}

float hg(float c, float g) {
    float g2 = g * g;
    return (1.0 - g2) / (4.0 * 3.14159265 * pow(1.0 + g2 - 2.0 * g * c, 1.5));
}

const float PI4 = 12.5663706;

float T;
vec2 WINDV;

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

Layer layerFor(int which) {
    Layer L;
    float storm = data3.w;
    if (which == 0) {
        int k = int(data4.x + 0.5);
        L.cover = data3.x;
        L.offset = vec2(13.7, 41.3);
        L.kind = k;
        L.extinction = 9.0;
        L.grey = 1.0;
        if (k == 1) { L.base = 0.9; L.top = 1.9; L.cell = 0.35; }
        else if (k == 2) { L.base = 0.5; L.top = 1.1; L.cell = 0.12; L.extinction = 7.0; L.grey = 0.35; }
        else if (k == 3) { L.base = 1.0; L.top = 9.0; L.cell = 0.10; L.extinction = 11.0; L.grey = 0.7; }
        else { L.kind = 0; L.base = 1.5; L.top = 3.3; L.cell = 0.22; }
    } else {
        int k = int(data4.y + 0.5);
        L.cover = data3.y;
        L.offset = vec2(71.1, 5.9);
        L.kind = k == 1 ? 5 : 4;
        L.grey = k == 1 ? 0.6 : 1.0;
        if (L.kind == 4) { L.base = 3.8; L.top = 4.5; L.cell = 0.9; L.extinction = 8.0; }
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

float density(vec3 p, Layer L, bool cheap) {
    float h = (p.y - L.base) / (L.top - L.base);
    if (h < 0.0 || h > 1.0) return 0.0;
    float cov = coverage(p.xz, L);
    if (cov <= 0.0) return 0.0;
    vec3 q = p + vec3(WINDV.x, 0.0, WINDV.y) * T * 0.05 + vec3(0.0, -T * 0.01, 0.0);
    float d;
    if (L.kind == 0) {
        // Cumulus: tower height follows the local coverage, flat base, rounded tops.
        float top = mix(0.25, 1.0, cov);
        d = smoothstep(0.0, 0.35, cov) * smoothstep(0.0, 0.08, h) * smoothstep(top, top * 0.45, h);
        if (d <= 0.0) return 0.0;
        d = remap(d, (1.0 - billow(q * 1.7, cheap ? 2 : 4)) * 0.9, 1.0, 0.0, 1.0);
        if (!cheap && d > 0.0) d = remap(d, (1.0 - billow(q * 7.0, 2)) * 0.35 * (1.0 - h * 0.5), 1.0, 0.0, 1.0);
    } else if (L.kind == 1) {
        // Stratocumulus: a lumpy, mostly joined deck with darker gaps between rolls.
        d = smoothstep(0.0, 0.25, cov) * smoothstep(0.0, 0.15, h) * smoothstep(1.0, 0.55, h);
        if (d <= 0.0) return 0.0;
        d = remap(d, (1.0 - billow(q * vec3(1.1, 1.6, 2.2), cheap ? 2 : 3)) * 0.8, 1.0, 0.0, 1.0);
        if (!cheap && d > 0.0) d = remap(d, (1.0 - billow(q * 5.0, 2)) * 0.25, 1.0, 0.0, 1.0);
    } else if (L.kind == 2) {
        // Stratus: a soft, nearly featureless grey sheet.
        d = smoothstep(0.0, 0.5, cov) * smoothstep(0.0, 0.25, h) * smoothstep(1.0, 0.4, h);
        if (d <= 0.0) return 0.0;
        d *= mix(0.55, 1.0, fbm(q * 0.6, cheap ? 1 : 3));
    } else if (L.kind == 3) {
        // Cumulonimbus: towers to the tropopause with an anvil that spreads out on top.
        float top = mix(0.15, 1.0, smoothstep(0.1, 0.7, cov));
        float anvil = smoothstep(0.78, 0.92, h) * smoothstep(1.0, 0.94, h) * smoothstep(0.0, 0.25, cov);
        float body = smoothstep(0.2, 0.5, cov) * smoothstep(0.0, 0.03, h) * smoothstep(top, top * 0.7, h);
        d = max(body, anvil * 0.8);
        if (d <= 0.0) return 0.0;
        d = remap(d, (1.0 - billow(q * vec3(0.9, 0.6, 0.9), cheap ? 2 : 4)) * 0.85, 1.0, 0.0, 1.0);
        if (!cheap && d > 0.0) d = remap(d, (1.0 - billow(q * 5.0, 2)) * 0.3, 1.0, 0.0, 1.0);
    } else if (L.kind == 4) {
        // Altocumulus: rows of small puffs ("mackerel sky").
        vec3 r = q * vec3(3.0, 3.0, 3.0);
        r.x += 0.6 * sin(q.z * 2.5);
        d = smoothstep(0.0, 0.3, cov) * smoothstep(0.0, 0.3, h) * smoothstep(1.0, 0.6, h);
        if (d <= 0.0) return 0.0;
        d = remap(d, (1.0 - billow(r, cheap ? 2 : 3)) * 1.05, 1.0, 0.0, 1.0);
    } else {
        // Altostratus: a thin, grey-blue veil the sun shows through as through ground glass.
        d = smoothstep(0.0, 0.6, cov) * smoothstep(0.0, 0.3, h) * smoothstep(1.0, 0.5, h);
        if (d <= 0.0) return 0.0;
        d *= mix(0.4, 1.0, fbm(q * vec3(0.5, 1.0, 1.5), cheap ? 1 : 3));
    }
    return clamp(d, 0.0, 1.0);
}

// Raymarch one layer from below; returns colour added, updates transmittance.
vec3 march(vec3 rd, Layer L, int steps, float mu, vec3 sunDir, vec3 sunCol, vec3 ambTop, vec3 ambBot, float phase, inout float transmit) {
    vec3 acc = vec3(0.0);
    if (L.cover <= 0.0 || rd.y <= 0.02) return acc;
    float t0 = L.base / rd.y;
    float t1 = min(L.top / rd.y, t0 + (L.kind == 3 ? 70.0 : 30.0));
    if (t0 > 80.0) return acc;
    float dt = (t1 - t0) / float(steps);
    float jitter = hash13(vec3(fragCoord, L.base * 7.0));
    float before = transmit;
    for (int i = 0; i < 96; i++) {
        if (i >= steps) break;
        float t = t0 + (float(i) + jitter) * dt;
        vec3 p = rd * t;
        float d = density(p, L, false);
        if (d > 0.002) {
            float od = 0.0;
            float ls = 0.12 * (L.top - L.base) / 1.8;
            vec3 lp = p;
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
            Ls += mix(ambBot, ambTop, h) * (0.55 + 0.45 * h) * mix(0.75, 1.0, L.grey);
            float s = exp(-d * L.extinction * dt);
            acc += transmit * Ls * (1.0 - s);
            transmit *= s;
            if (transmit < 0.01) break;
        }
    }
    // Far clouds fade into the horizon haze.
    float haze = exp(-t0 * 0.025);
    float gained = before - transmit;
    transmit = before - gained * haze;
    return acc * haze;
}

void main()
{
    vec2 res = data1.xy;
    T = data4.w;
    WINDV = vec2(cos(data2.z), sin(data2.z)) * (0.3 + data2.w);
    float storm = data3.w;
    int highKind = int(data4.z + 0.5);
    float highCover = data3.z;

    vec2 uv = (fragCoord - 0.5 * res) / res.y;
    uv.y = -uv.y;
    float fov = tan(radians(data1.z) * 0.5) * 2.0;
    float pitch = radians(data1.w);
    vec3 fwd = vec3(0.0, sin(pitch), cos(pitch));
    vec3 up = vec3(0.0, cos(pitch), -sin(pitch));
    vec3 right = vec3(1.0, 0.0, 0.0);
    vec3 rd = normalize(fwd + (uv.x * right + uv.y * up) * fov);

    vec3 sunDir = normalize(vec3(sin(data2.x) * cos(data2.y), sin(data2.y), cos(data2.x) * cos(data2.y)));
    float mu = dot(rd, sunDir);
    float sunAngle = acos(clamp(mu, -1.0, 1.0));
    float day = smoothstep(-0.10, 0.15, sunDir.y);

    // Sky.
    float el = max(rd.y, 0.0);
    vec3 sky = mix(vec3(0.60, 0.74, 0.90), vec3(0.10, 0.27, 0.62), pow(el, 0.5));
    sky += vec3(1.0, 0.85, 0.65) * pow(max(mu, 0.0), 6.0) * 0.30;
    sky = mix(sky, vec3(0.38, 0.42, 0.48) * (0.75 + 0.35 * el), storm * 0.9);
    sky *= mix(0.06, 1.0, day);
    vec3 col = sky;

    // High layer: a thin sheet at ~9 km, drawn first (furthest away).
    float veil = 0.0;
    if (highCover > 0.0 && rd.y > 0.01) {
        vec2 pc = rd.xz / rd.y * 9.0;
        float ca = data2.z;
        mat2 rot = mat2(cos(ca), -sin(ca), sin(ca), cos(ca));
        vec2 w = rot * pc + vec2(T * 0.01 * (0.3 + data2.w), 0.0);
        float m;
        float fade = smoothstep(0.08, 0.45, rd.y);
        if (highKind == 1) {
            // Cirrostratus: smooth milky veil (the classic halo cloud).
            float c = fbm(vec3(w * 0.08, 7.0 + T * 0.002), 4);
            m = highCover * (0.25 + 0.35 * smoothstep(0.3, 0.7, c)) * smoothstep(0.02, 0.3, rd.y);
            veil = m;
        } else if (highKind == 2) {
            // Cirrocumulus: fine ripples of tiny grains.
            vec2 r = w * vec2(1.2, 1.2);
            float grain = billow(vec3(r * 2.2, 1.0), 2);
            float ripple = 0.5 + 0.5 * sin(r.y * 9.0 + fbm(vec3(r * 0.6, 3.0), 2) * 14.0);
            float patches = smoothstep(1.0 - highCover, 1.0, fbm(vec3(w * 0.15, 2.0), 3) / 0.7);
            m = smoothstep(0.55, 0.8, grain * (0.75 + 0.35 * ripple)) * patches * fade * 0.9;
        } else {
            // Cirrus: wind-stretched, warped streaks.
            vec2 s = w * vec2(0.12, 0.5);
            vec3 q = vec3(s, 3.0);
            vec2 warp = vec2(fbm(q * 1.7, 3), fbm(q * 1.7 + 5.2, 3)) - 0.5;
            float c = fbm(vec3(q.xy + warp * 0.9, q.z + T * 0.003) * vec3(1.0, 3.5, 1.0), 5);
            m = smoothstep(0.62 - 0.22 * highCover, 0.82, c) * highCover * fade;
        }
        vec3 cc = vec3(0.98, 0.98, 1.0) * (0.85 + 2.0 * pow(max(mu, 0.0), 8.0)) * mix(0.08, 1.0, day);
        col = mix(col, cc, clamp(m * 0.8, 0.0, 1.0));
    }

    // Mid then low layer, raymarched. Mid is behind low, so it is drawn first and dimmed by low.
    vec3 sunCol = vec3(1.0, 0.95, 0.86) * mix(5.0, 1.4, storm) * day;
    vec3 ambTop = mix(vec3(0.60, 0.72, 0.95), vec3(0.42, 0.46, 0.52), storm) * mix(0.05, 1.0, day);
    vec3 ambBot = ambTop * vec3(0.72, 0.75, 0.82);
    float phase = mix(hg(mu, 0.6) * 0.6 + hg(mu, -0.25) * 0.4, 1.0 / PI4, storm);

    float tMid = 1.0;
    vec3 midCol = march(rd, layerFor(1), 24, mu, sunDir, sunCol, ambTop, ambBot, phase, tMid);
    col = col * tMid + midCol;
    Layer low = layerFor(0);
    float tLow = 1.0;
    vec3 lowCol = march(rd, low, low.kind == 3 ? 64 : 40, mu, sunDir, sunCol, ambTop, ambBot, phase, tLow);
    col = col * tLow + lowCol;
    float transmit = tMid * tLow;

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
