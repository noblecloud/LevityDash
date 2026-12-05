#version 440

QC_INCLUDE "customfrag.glsl"

// Liquid glass over the cloud sky: one card's face, drawn by the cloud layer (`cloudsky.py`) every frame, over its
// own picture of the sky, which the host sets as the fill's image pattern just before this brush (so it is `tex`).
// The technique is Apple's as described by Glisse (github.com/0kzh/glisse), liquid-dom
// (github.com/AndrewPrifer/liquid-dom) and kube.io/blog/liquid-glass-css-svg (all MIT; no code copied):
// a clear, saturated middle; a rounded bevel at the rim whose height is a convex squircle, through which a ray
// straight down is bent by Snell's law and lands further in (most at the very rim), one index per colour; a thin rim
// lit from the upper left with an echo lower right; a reflection of what is just outside, where it is brighter.
//
// All lengths are in the layer's logical pixels.
// data1 = (layer width, layer height, card left, card top)
// data2 = (card width, card height, corner radius, corner exponent: 2 round, 4 squircle)
// data3 = (bevel depth, bend at the rim, dispersion, saturation)
// data4 = (frost radius, tint amount, shine, tint as r*65536 + g*256 + b, each 0..255)

const vec3 LUMA = vec3(0.2126, 0.7152, 0.0722);
const vec2 KEY = vec2(-0.70710678, -0.70710678);

float roundedBox(vec2 p, vec2 halfSize, float radius, float e) {
    vec2 q = abs(p) - halfSize + radius;
    vec2 m = max(q, 0.0);
    float outer = e > 2.5 ? pow(pow(m.x, 4.0) + pow(m.y, 4.0), 0.25) : length(m);
    return outer + min(max(q.x, q.y), 0.0) - radius;
}

// The way out through the rim, turned smoothly round each corner, so the bend has no crease where two sides meet.
vec2 outward(vec2 p, vec2 halfSize, float turn, float e) {
    vec2 q = abs(p) - halfSize + turn;
    if (q.x > 0.0 && q.y > 0.0) {
        float most = max(q.x, q.y);
        vec2 t = pow(q / most, vec2(e - 1.0));
        return sign(p) * normalize(t);
    }
    return q.x > q.y ? vec2(sign(p.x), 0.0) : vec2(0.0, sign(p.y));
}

// How far in a ray lands after the bevel at x (0 rim .. 1 flat), in bevel widths.
float bendOf(float x, float ior, float base) {
    float u = 1.0 - clamp(x, 0.0, 1.0);
    float inside = max(1.0 - u * u * u * u, 1e-4);
    float height = sqrt(inside);
    float slope = 2.0 * u * u * u / sqrt(inside);
    float incident = atan(slope);
    float refracted = asin(clamp(sin(incident) / ior, -1.0, 1.0));
    return tan(incident - refracted) * (base + height);
}

// The sky at a point, softened over a disc of `radius`.
vec3 sky(vec2 point, float radius) {
    vec2 size = data1.xy;
    vec3 sum = texture(tex, point / size).rgb * 2.0;
    if (radius < 0.5)
        return sum * 0.5;
    float weight = 2.0;
    for (int i = 0; i < 8; i++) {
        float a = float(i) * 0.78539816 + 0.3;
        vec2 o = vec2(cos(a), sin(a));
        sum += texture(tex, (point + o * radius) / size).rgb;
        sum += texture(tex, (point + o * radius * 0.5) / size).rgb;
        weight += 2.0;
    }
    return sum / weight;
}

vec3 unpackTint(float packed) {
    float v = floor(packed + 0.5);
    float r = floor(v / 65536.0);
    float g = floor((v - r * 65536.0) / 256.0);
    float b = v - r * 65536.0 - g * 256.0;
    return vec3(r, g, b) / 255.0;
}

void main() {
    vec2 halfSize = data2.xy * 0.5;
    vec2 p = fragCoord - (data1.zw + halfSize);
    float radius = min(data2.z, min(halfSize.x, halfSize.y));
    float e = data2.w;
    float edge = roundedBox(p, halfSize, radius, e);
    float cover = clamp(0.5 - edge, 0.0, 1.0);
    if (cover <= 0.0) {
        fragColor = vec4(0.0);
        return;
    }
    float depth = max(2.0, data3.x);
    float bend = data3.y;
    float spread = 0.06 * data3.z;
    float frost = data4.x;
    vec2 o = outward(p, halfSize, min(max(radius, depth), min(halfSize.x, halfSize.y)), e);
    float x = clamp(-edge / depth, 0.0, 1.0);
    float norm = bendOf(0.004, 1.5, 0.35);

    vec3 shown;
    shown.r = sky(fragCoord - o * bendOf(x, 1.5 + spread, 0.35) / norm * bend, frost).r;
    shown.g = sky(fragCoord - o * bendOf(x, 1.5, 0.35) / norm * bend, frost).g;
    shown.b = sky(fragCoord - o * bendOf(x, 1.5 - spread, 0.35) / norm * bend, frost).b;

    float grey = dot(shown, LUMA);
    shown = clamp(mix(vec3(grey), shown, data3.w), 0.0, 1.0);
    shown = mix(shown, unpackTint(data4.w), data4.y);

    float shine = data4.z;
    if (shine > 0.0) {
        float inward = max(-edge, 0.0);
        float band = max(1.5, 0.012 * min(data2.x, data2.y));
        float rim = clamp(1.0 - (inward - band), 0.0, 1.0);
        float facing = dot(o, KEY);
        float progress = clamp(inward / band, 0.0, 1.0);
        float strength = clamp(pow(max(facing, 0.0), 2.0) * (0.9 - 0.5 * progress * progress)
                             + pow(max(-facing, 0.0), 2.0) * (0.45 - 0.3 * progress * progress), 0.0, 1.0) * rim * shine;
        // What is just outside the rim, reflected, where it is bright and what shows through is dark.
        vec3 reflected = sky(fragCoord + o * 0.04 * min(data2.x, data2.y), frost);
        float presence = clamp((dot(reflected, LUMA) - 0.2) / 0.65, 0.0, 1.0);
        float accept = 1.0 - clamp((dot(shown, LUMA) - 0.35) / 0.5, 0.0, 1.0);
        shown = mix(shown, reflected, strength * presence * accept);
        shown += vec3(strength * 0.6);
        // A faint sheen inside the whole bevel, brightest facing the light: the glass has thickness.
        shown += vec3((1.0 - x) * (1.0 - x) * max(facing, 0.0) * 0.10 * shine);
    }
    shown = clamp(shown, 0.0, 1.0);
    float alpha = cover * globalAlpha * clipMask();
    fragColor = vec4(shown * alpha, alpha);
}
