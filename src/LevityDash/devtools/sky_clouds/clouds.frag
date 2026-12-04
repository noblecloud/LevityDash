#version 440

QC_INCLUDE "customfrag.glsl"

// Volumetric cloud sky (spike). Raymarched cumulus slab + cirrus plane + sun glow, halo and ghosts.
// data1 = (width px, height px, cumulus cover 0..1, cirrus cover 0..1)
// data2 = (sun azimuth rad relative to view, sun elevation rad, wind dir rad, wind speed)
// data3 = (storm 0..1, march steps, field of view deg, view pitch deg)
// data4 = (time scale, exposure, seed, time offset s)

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

// Billowy noise: rounded lumps, what gives cumulus its cauliflower edges.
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

const float BASE = 1.5;   // cloud base, km
const float TOP = 3.3;    // tallest tops, km

float T;
vec2 WINDV;

// Coverage (weather map) at a point of the ground plane.
float coverage(vec2 xz) {
    float c = fbm(vec3(xz * 0.22 + WINDV * T * 0.02 + vec2(13.7, 41.3) * data4.z, 0.5), 4);
    c = clamp((c - 0.28) / 0.44, 0.0, 1.0);  // value-noise fbm sits around 0.3..0.7: stretch it to 0..1
    return remap(c, 1.0 - data1.z, 1.0, 0.0, 1.0);
}

float density(vec3 p, bool cheap) {
    float cov = coverage(p.xz);
    if (cov <= 0.0) return 0.0;
    float h = (p.y - BASE) / (TOP - BASE);
    // Tower height follows the local coverage: thick spots grow tall rounded tops.
    float top = mix(0.25, 1.0, cov);
    float prof = smoothstep(0.0, 0.08, h) * smoothstep(top, top * 0.45, h);
    float d = smoothstep(0.0, 0.35, cov) * prof;
    if (d <= 0.0) return 0.0;
    vec3 q = p + vec3(WINDV.x, 0.0, WINDV.y) * T * 0.05 + vec3(0.0, -T * 0.01, 0.0);
    float shape = billow(q * 1.7, cheap ? 2 : 4);
    d = remap(d, (1.0 - shape) * 0.9, 1.0, 0.0, 1.0);
    if (!cheap && d > 0.0) {
        float detail = billow(q * 7.0, 2);
        d = remap(d, (1.0 - detail) * 0.35 * (1.0 - h * 0.5), 1.0, 0.0, 1.0);
    }
    return clamp(d, 0.0, 1.0) * mix(1.0, 1.8, data3.x);
}

void main()
{
    vec2 res = data1.xy;
    T = iTime * data4.x + data4.w;
    WINDV = vec2(cos(data2.z), sin(data2.z)) * (0.3 + data2.w);
    float storm = data3.x;

    // Camera: looking out towards the horizon, pitched up.
    vec2 uv = (fragCoord - 0.5 * res) / res.y;
    uv.y = -uv.y;  // y up
    float fov = tan(radians(data3.z) * 0.5) * 2.0;
    float pitch = radians(data3.w);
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
    vec3 zenith = vec3(0.10, 0.27, 0.62);
    vec3 horizon = vec3(0.60, 0.74, 0.90);
    vec3 sky = mix(horizon, zenith, pow(el, 0.5));
    sky += vec3(1.0, 0.85, 0.65) * pow(max(mu, 0.0), 6.0) * 0.30;
    vec3 overcast = vec3(0.38, 0.42, 0.48) * (0.75 + 0.35 * el);
    sky = mix(sky, overcast, storm * 0.9);
    sky *= mix(0.06, 1.0, day);
    vec3 col = sky;

    // Cirrus: a thin, wind-stretched sheet at ~9 km.
    if (data1.w > 0.0 && rd.y > 0.01) {
        vec2 pc = rd.xz / rd.y * 9.0;
        float ca = data2.z;
        mat2 rot = mat2(cos(ca), -sin(ca), sin(ca), cos(ca));
        vec2 w = rot * pc;
        w.x *= 0.12; w.y *= 0.5;
        vec3 q = vec3(w + vec2(T * 0.01 * (0.3 + data2.w), 0.0), 3.0 + 0.2 * data4.z);
        vec2 warp = vec2(fbm(q * 1.7, 3), fbm(q * 1.7 + 5.2, 3)) - 0.5;
        float c = fbm(vec3(q.xy + warp * 0.9, q.z + T * 0.003) * vec3(1.0, 3.5, 1.0), 5);
        float m = smoothstep(0.62 - 0.22 * data1.w, 0.82, c) * data1.w * smoothstep(0.08, 0.45, rd.y);
        vec3 cc = vec3(0.98, 0.98, 1.0) * (0.85 + 2.0 * pow(max(mu, 0.0), 8.0)) * mix(0.08, 1.0, day);
        col = mix(col, cc, clamp(m * 0.8, 0.0, 1.0));
    }

    // Cumulus slab, raymarched.
    float transmit = 1.0;
    if (data1.z > 0.0 && rd.y > 0.02) {
        float t0 = BASE / rd.y;
        float t1 = min(TOP / rd.y, 60.0);
        int steps = int(data3.y);
        float dt = (t1 - t0) / float(steps);
        float jitter = hash13(vec3(fragCoord, fract(iTime) * 61.0));
        vec3 acc = vec3(0.0);
        vec3 sunCol = vec3(1.0, 0.95, 0.86) * mix(5.0, 1.4, storm) * day;
        vec3 ambTop = mix(vec3(0.60, 0.72, 0.95), vec3(0.42, 0.46, 0.52), storm) * mix(0.05, 1.0, day);
        vec3 ambBot = ambTop * vec3(0.72, 0.75, 0.82);
        float phase = mix(hg(mu, 0.6) * 0.6 + hg(mu, -0.25) * 0.4, 1.0 / (4.0 * 3.14159), storm);
        for (int i = 0; i < 128; i++) {
            if (i >= steps) break;
            float t = t0 + (float(i) + jitter) * dt;
            vec3 p = rd * t;
            float d = density(p, false);
            if (d > 0.002) {
                // Light: optical depth towards the sun, growing steps.
                float od = 0.0;
                float ls = 0.12;
                vec3 lp = p;
                for (int k = 0; k < 5; k++) {
                    lp += sunDir * ls;
                    od += density(lp, true) * ls;
                    ls *= 1.7;
                }
                float h = clamp((p.y - BASE) / (TOP - BASE), 0.0, 1.0);
                // Multiple scattering approximation (three octaves).
                vec3 L = vec3(0.0);
                float a = 1.0, b = 1.0, c = 1.0;
                for (int o = 0; o < 3; o++) {
                    L += sunCol * a * exp(-od * 4.0 * b) * mix(1.0 / (4.0 * 3.14159), phase, c);
                    a *= 0.5; b *= 0.35; c *= 0.5;
                }
                float powder = 1.0 - exp(-d * 6.0);
                L *= mix(0.55, 1.0, powder);
                L += mix(ambBot, ambTop, h) * (0.55 + 0.45 * h);
                float ext = d * 9.0;
                float s = exp(-ext * dt);
                acc += transmit * L * (1.0 - s);
                transmit *= s;
                if (transmit < 0.01) break;
            }
        }
        float haze = exp(-t0 * 0.025);  // far clouds fade into the horizon haze
        col = col * mix(1.0, transmit, haze) + acc * haze;
        transmit = mix(1.0, transmit, haze);
    }

    // Sun disc, glow, 22-degree halo and lens ghosts, dimmed by the cloud in front.
    float vis = day * (1.0 - storm) * transmit;
    col += vec3(1.0, 0.95, 0.85) * (exp(-sunAngle * sunAngle * 9000.0) * 6.0 + exp(-sunAngle * 18.0) * 0.45) * vis;
    float r22 = 0.3840;
    col += vec3(1.0, 0.45, 0.35) * exp(-pow((sunAngle - r22 + 0.008) / 0.007, 2.0)) * 0.05 * vis * (0.3 + data1.w);
    col += vec3(0.95, 0.95, 0.8) * exp(-pow((sunAngle - r22) / 0.010, 2.0)) * 0.05 * vis * (0.3 + data1.w);
    col += vec3(0.4, 0.55, 1.0) * exp(-pow((sunAngle - r22 - 0.010) / 0.010, 2.0)) * 0.06 * vis * (0.3 + data1.w);
    // Ghosts: project the sun to the screen, mirror through the centre.
    vec3 sv = sunDir;
    float sz = dot(sv, fwd);
    if (sz > 0.0) {
        vec2 sp = vec2(dot(sv, right), dot(sv, up)) / sz / fov;
        for (int g = 0; g < 5; g++) {
            float k = 0.35 + float(g) * 0.33;
            vec2 gp = sp * (1.0 - 2.0 * k);
            float rad = 0.012 + 0.010 * float((g * 7) % 3);
            col += vec3(0.75, 0.85, 1.0) * smoothstep(rad, rad * 0.4, length(uv - gp)) * 0.05 * vis;
        }
    }

    // Tone map and gamma.
    col *= data4.y;
    col = vec3(1.0) - exp(-col * 1.4);
    col = pow(col, vec3(1.0 / 1.1));
    fragColor = vec4(col, 1.0) * globalAlpha;
}
