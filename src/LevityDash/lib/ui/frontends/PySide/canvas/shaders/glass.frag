#version 440

QC_INCLUDE "customfrag.glsl"

// Liquid glass over the cloud sky: one card's face, drawn by the cloud layer (`cloudsky.py`) every frame, over its
// own picture of the sky, which the host sets as the fill's image pattern just before this brush (so it is `tex`).
//
// A port of the CPU face, `lib/ui/glass.py` (`render` -> `_liquid` + `_geometry`), pixel for pixel where a shader can:
// the bevel height is a clamped distance, smoothed (the CPU's three box passes become one Gaussian of the same
// variance, summed on a 9 x 9 grid, whose derivative gives the way out through the rim), the ground is bent by
// `pull` along it with red, green and blue a little apart, saturated, tinted, hazed and lit. The shader works in the
// card's *device* pixels (logical px * dpr), because that is where the CPU's fixed constants (1.5 px, 1.25 px) live.
//
// data1 = (layer width, layer height, card left, card top) in logical px; a negative height means the sky picture is
//         stored bottom up (an offscreen canvas on OpenGL), so it is read flipped.
// data2 = (card width, card height, corner radius, corners + 2 * dpr * 100 + 2048 * light colour (4 bits each, r g b))
//         in logical px; corners 0 round, 1 squircle
// data3 = (depth share, bend, dispersion, zoom * 1000 * 4096 + saturate * 1000)
// data4 = (blur share, tint amount * 1000 * 8192 + light angle * 1000, haze * 1000 * 4096 + shine * 100,
//          tint as r*65536 + g*256 + b, each 0..255)

const vec3 LUMA = vec3(0.2126, 0.7152, 0.0722);

// Signed distance to the rounded rectangle (negative inside); shape = (half width, half height, radius, squircle).
float boxDistance(vec2 f, vec4 shape) {
    vec2 q = abs(f) - shape.xy + shape.z;
    vec2 m = max(q, 0.0);
    float outer;
    if (shape.w > 0.5) {
        vec2 m2 = m * m;
        outer = sqrt(sqrt(m2.x * m2.x + m2.y * m2.y));
    } else {
        outer = length(m);
    }
    return outer + min(max(q.x, q.y), 0.0) - shape.z;
}

float bevelHeight(vec2 f, vec4 shape, float depth) {
    return clamp(-boxDistance(f, shape) / depth, 0.0, 1.0);
}

// The CPU's three box passes of width n are a quadratic B-spline of support 1.5 n each side: its value and the
// (negated) slope of it, at distance t = |d| / n.
float splineValue(float t) {
    return t < 0.5 ? 0.75 - t * t : (t < 1.5 ? 0.5 * (1.5 - t) * (1.5 - t) : 0.0);
}

float splineSlope(float t) {
    return t < 0.5 ? 2.0 * t : (t < 1.5 ? 1.5 - t : 0.0);
}

vec2 step_(vec2 edge, vec2 x) {
    return vec2(x.x > edge.x ? 1.0 : 0.0, x.y > edge.y ? 1.0 : 0.0);
}

// (x, ox, oy): the smoothed bevel height and the unit vector pointing out through the rim.
vec3 bevel(vec2 f, vec4 shape, float depth, float n) {
    float here = boxDistance(f, shape);
    if (-here > depth + 1.5 * n)
        return vec3(1.0, 0.0, 0.0);
    float step = n * 0.125;
    float sum = 0.0;
    float weights = 0.0;
    vec2 slope = vec2(0.0);
    for (int j = -12; j <= 12; j++) {
        float ty = abs(float(j)) * 0.125;
        float wy = splineValue(ty);
        float gy = sign(float(j)) * splineSlope(ty);
        for (int i = -12; i <= 12; i++) {
            float tx = abs(float(i)) * 0.125;
            float wx = splineValue(tx);
            float gx = sign(float(i)) * splineSlope(tx);
            // The CPU blurs the card's own array with its edges clamped, three times over, which feeds the edge value
            // back in: past an edge the field reads about 0.04 (0.02 past a corner), fitted against the CPU.
            vec2 sp = f + vec2(float(i), float(j)) * step;
            vec2 off = step_(shape.xy - 0.5, abs(sp));
            float v = off.x + off.y > 1.5 ? 0.02 : (off.x + off.y > 0.5 ? 0.04 : bevelHeight(sp, shape, depth));
            sum += v * wx * wy;
            weights += wx * wy;
            slope += v * vec2(gx * wy, gy * wx);
        }
    }
    vec2 outward = -slope;
    float len = max(length(outward), 1e-6 * weights);
    return vec3(sum / weights, outward / len);
}

// The sky at `s`, device pixels from the card's top left.
vec3 skyAt(vec2 s, vec4 d1, float dpr) {
    vec2 size = abs(d1.xy);
    vec2 uv = (d1.zw + s / dpr) / size;
    if (d1.y < 0.0)
        uv.y = 1.0 - uv.y;
    return texture(tex, uv).rgb;
}

// The sky at `s` blurred like the CPU's `soft` (a Gaussian of `sigma` device pixels, on a 3 x 3 grid).
vec3 skyBlur(vec2 s, vec4 d1, float dpr, float sigma) {
    vec3 sum = vec3(0.0);
    float weights = 0.0;
    for (int j = -1; j <= 1; j++) {
        for (int i = -1; i <= 1; i++) {
            float w = exp(-0.5 * float(i * i + j * j));
            sum += skyAt(s + vec2(float(i), float(j)) * sigma, d1, dpr) * w;
            weights += w;
        }
    }
    return sum / weights;
}

// Snell through a convex squircle bevel, as high as it is wide, on a slab 0.3 bevel widths thick (glass.snellProfile):
// where a ray straight down lands, in bevel widths, at x (0 the rim .. 1 the flat).
float snell(float x) {
    float u = 1.0 - clamp(x, 0.0, 1.0);
    float u4 = u * u * u * u;
    float slope = u * u * u * pow(max(1.0 - u4, 1e-9), -0.75);
    float a = atan(slope);
    float b = asin(sin(a) / 1.5);
    return tan(a - b) * (0.3 + pow(max(1.0 - u4, 0.0), 0.25));
}

vec3 unpackTint(float packed) {
    // In integers: float division puts 16777215 / 65536 at 256.0.
    uint v = uint(packed);
    return vec3(float((v >> 16u) & 255u), float((v >> 8u) & 255u), float(v & 255u)) / 255.0;
}

void main() {
    float dpr = float((uint(data2.w) >> 1u) & 1023u) / 100.0;
    uint packedColor = uint(data2.w) >> 11u;
    vec3 lightColor = vec3(float((packedColor >> 8u) & 15u), float((packedColor >> 4u) & 15u), float(packedColor & 15u)) / 15.0;
    float squircle = float(uint(data2.w) & 1u);
    vec2 card = data2.xy * dpr;
    vec2 half2 = card * 0.5;
    float shortSide = min(card.x, card.y);
    vec2 f = (fragCoord - data1.zw) * dpr - half2;
    float rad = min(data2.z * dpr, shortSide * 0.5);
    float sharpRad = squircle > 0.5 ? min(rad * 1.25, shortSide * 0.5) : rad;
    vec4 shape = vec4(half2, sharpRad, squircle);
    float sdf = boxDistance(f, shape);
    float cover = clamp(0.5 - sdf, 0.0, 1.0);
    if (cover <= 0.0) {
        fragColor = vec4(0.0);
        return;
    }

    uint zs = uint(data3.w);
    float zoom = max(0.25, float(zs >> 12u) / 1000.0);
    float saturation = float(zs & 4095u) / 1000.0;
    uint ta = uint(data4.y);
    float tintAmount = float(ta >> 13u) / 1000.0;
    float angle = float(ta & 8191u) / 1000.0;
    vec2 light = vec2(cos(angle), sin(angle));
    uint hs = uint(data4.z);
    float haze = float(hs >> 12u) / 1000.0;
    float shine = float(hs & 4095u) / 100.0;
    float dispersion = data3.z;
    vec3 tint = unpackTint(data4.w);

    float depth = max(2.0, data3.x * shortSide);
    float r = floor(max(1.5, depth * 0.22));
    vec3 b = bevel(f, shape, depth, 2.0 * r + 1.0);
    float x = b.x;
    vec2 o = b.yz;

    float turn = min(max(rad, depth), shortSide * 0.5);
    vec2 q = abs(f) - half2 + turn;
    float into = smoothstep(0.0, 0.5 * turn, min(q.x, q.y));
    float pull = min(data3.y, 1.0) * depth * snell(x);

    float r2 = max(1.0, floor(max(1.0, data4.x * shortSide * 0.5)));
    float soft = sqrt(r2 * (r2 + 1.0));
    bool split = dispersion > 0.0;
    vec3 shown = vec3(0.0);
    for (int c = 0; c < 3; c++) {
        float k = 1.0 - float(c);
        float zk = zoom * (1.0 + 0.03 * dispersion * k * (1.0 - into));
        float reach = pull * (1.0 + 0.08 * dispersion * k * (1.0 - into));
        vec2 s = half2 + f / zk - o * reach;
        vec3 sharp = skyAt(s, data1, dpr);
        vec3 fuzzy = x > 0.004 ? skyBlur(s, data1, dpr, soft) : sharp;
        vec3 v = mix(sharp, fuzzy, x);
        if (!split) {
            shown = v;
            break;
        }
        if (c == 0) shown.r = v.r;
        else if (c == 1) shown.g = v.g;
        else shown.b = v.b;
    }

    float grey = dot(shown, LUMA);
    shown = clamp(vec3(grey) + (shown - vec3(grey)) * saturation, 0.0, 1.0);
    // The bevel stays clearest, the colour is densest just inside it and thins toward the middle (`_liquid`).
    float inner = exp(min(sdf, 0.0) / (0.18 * shortSide));
    shown = mix(shown, tint, tintAmount * ((1.0 - x) * 0.85 + x * (0.85 + 0.15 * inner)));
    // Lit a little from the light's side, falling off away from it.
    float side = dot(f, normalize(light)) / (0.5 * length(card));
    shown = clamp(shown * (1.0 + 0.10 * side) + 0.04 * max(side, 0.0), 0.0, 1.0);
    if (haze > 0.0) {
        // A faint grey veil (smoky), a little more toward the top.
        float top = clamp(0.5 - f.y / card.y, 0.0, 1.0);
        shown = mix(shown, 0.62 * mix(vec3(1.0), lightColor, 0.35), haze * (0.16 * x * x + 0.10 * top * x));
    }
    if (shine > 0.0) {
        vec2 rr = abs(f) - half2 + rad;
        vec2 n;
        if (rr.x > 0.0 && rr.y > 0.0)
            n = sign(f) * rr / max(length(rr), 1e-4);
        else if (rr.x > rr.y)
            n = vec2(sign(f.x), 0.0);
        else
            n = vec2(0.0, sign(f.y));
        float band = exp(min(sdf, 0.0) / max(1.5, 0.014 * shortSide));
        float t = dot(n, normalize(light));
        float p = max(t, 0.0);
        float m = max(-t, 0.0);
        float facing = p * p * 0.9 + m * m * 0.35 + 0.12;
        shown = mix(shown, lightColor, clamp(band * facing * shine, 0.0, 1.0));
        float hairline = clamp(1.0 + sdf / 1.25, 0.0, 1.0) * (0.08 + 0.13 * o.y * o.y);
        shown = mix(shown, lightColor, hairline * shine);
    }
    shown = clamp(shown, 0.0, 1.0);
    float alpha = cover * globalAlpha * clipMask();
    fragColor = vec4(shown * alpha, alpha);
}
