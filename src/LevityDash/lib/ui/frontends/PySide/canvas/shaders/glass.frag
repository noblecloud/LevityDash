#version 440

QC_INCLUDE "customfrag.glsl"

// Liquid glass over the cloud sky: one card's face, drawn by the cloud layer (`cloudsky.py`) every frame, over its
// own picture of the sky, which the host sets as the fill's image pattern just before this brush (so it is `tex`).
// Matched against Glisse (github.com/0kzh/glisse, MIT; its "clear" glass on a dark page, measured 12-05): the middle
// shows the sky as it is, saturated 1.5x and washed with 12% white; a bevel `depth` wide at the rim shows what is
// further in, by a circle's profile, `bend * (1 - sqrt((2 - x) x))`, the colours read in seven steps along the bend
// so they fringe; a hairline edge and a faint light along the top and bottom.
//
// All lengths are in the layer's logical pixels.
// data1 = (layer width, layer height, card left, card top); a negative height means the sky picture is stored
// bottom up (an offscreen canvas on OpenGL), so it is read flipped.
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

// The sky at a point, softened over a disc of `radius`.
vec3 sky(vec2 point, float radius) {
    vec2 size = abs(data1.xy);
    if (data1.y < 0.0)
        point.y = size.y - point.y;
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
    // In integers: float division puts 16777215 / 65536 at 256.0.
    uint v = uint(packed + 0.5);
    return vec3(float((v >> 16u) & 255u), float((v >> 8u) & 255u), float(v & 255u)) / 255.0;
}

void main() {
    vec2 halfSize = data2.xy * 0.5;
    vec2 p = fragCoord - (data1.zw + halfSize);  // card space; data1.xy only sizes the sky
    float radius = min(data2.z, min(halfSize.x, halfSize.y));
    // data2.w packs the corner exponent (2 or 4) and the zoom in thousandths: zoom * 1000 * 8 + exponent.
    float e = mod(data2.w, 8.0);
    float zoom = max(0.25, floor(data2.w / 8.0) / 1000.0);
    float edge = roundedBox(p, halfSize, radius, e);
    float cover = clamp(0.5 - edge, 0.0, 1.0);
    if (cover <= 0.0) {
        fragColor = vec4(0.0);
        return;
    }
    float depth = max(2.0, data3.x);
    float frost = data4.x;
    float turn = min(max(radius, depth), min(halfSize.x, halfSize.y));
    vec2 o = outward(p, halfSize, turn, e);
    float x = clamp(-edge / depth, 0.0, 1.0);
    // The rim pulls the ground in from further inside, falling as (1-x)^2 (1 + (1-x)) to nothing at the
    // bevel's inner edge: the lines bend smoothly into the rim and pile up there, rather than one line being
    // smeared along it. `bend` 1 is the most (half the bevel at the rim's own pixel, before the curve).
    float u = 1.0 - x;
    float pull = 0.48 * min(data3.y, depth) * u * u * (1.0 + u);
    // In a corner every pixel pulls toward the same point and the ground gathers into a bright pillow there;
    // split into colours it reads as a rainbow blob, so the corners keep their colour together.
    vec2 q = abs(p) - halfSize + turn;
    float into = smoothstep(0.0, 0.5 * turn, min(q.x, q.y));
    vec2 centre = data1.zw + halfSize;
    vec2 base = centre + (fragCoord - centre) / zoom - o * pull;
    vec2 spread = o * pull * 0.08 * data3.z * (1.0 - into);

    // data4.z packs the shine and the haze in hundredths: haze * 100 * 100 + shine.
    float haze = floor(data4.z / 100.0) / 100.0;
    float shine = mod(data4.z, 100.0);
    // The haze also softens the rim, so the bent lines fade into it rather than ending sharp.
    frost = frost + haze * depth * 0.12 * u * u;

    vec3 shown;
    if (dot(spread, spread) < 0.04) {
        shown = sky(base, frost);
    } else {
        // Read as softly as the readings are apart, so the colours run into each other and don't band.
        float wide = max(frost, length(spread) / 3.0);
        vec3 a = sky(base + spread, wide);
        vec3 b = sky(base + spread * 0.6667, wide);
        vec3 c = sky(base + spread * 0.3333, wide);
        vec3 d = sky(base, wide);
        vec3 f = sky(base - spread * 0.3333, wide);
        vec3 g = sky(base - spread * 0.6667, wide);
        vec3 h = sky(base - spread, wide);
        shown = vec3((a.r + b.r * 0.6667 + c.r * 0.3333) * 0.5,
                     (b.g * 0.3333 + c.g * 0.6667 + d.g + f.g * 0.6667 + g.g * 0.3333) / 3.0,
                     (f.b * 0.3333 + g.b * 0.6667 + h.b) * 0.5);
    }

    float grey = dot(shown, LUMA);
    shown = clamp(mix(vec3(grey), shown, data3.w), 0.0, 1.0);
    // Chromatic aberration across the whole pane, not only where the rim bends: red and blue are read a little
    // apart along the radius from the centre, strongest at the edges and nothing at the very middle.
    if (data3.z > 0.0) {
        vec2 radial = fragCoord - centre;
        float span = max(1.0, length(radial));
        vec2 shift = radial / span * data3.z * min(halfSize.x, halfSize.y) * 0.006 * smoothstep(0.0, 0.25, span / max(halfSize.x, halfSize.y));
        vec2 size2 = abs(data1.xy);
        vec2 rp = base + shift, bp = base - shift;
        if (data1.y < 0.0) {
            rp.y = size2.y - rp.y;
            bp.y = size2.y - bp.y;
        }
        shown.r = texture(tex, rp / size2).r;
        shown.b = texture(tex, bp / size2).b;
    }
    shown = mix(shown, unpackTint(data4.w), data4.y);

    // A hairline edge, and a faint light along the top and bottom of the rim (as macOS lights its glass).
    if (haze > 0.0) {
        // A haze in the card's own tint (not white), thickest at the rim and toward the top and fading to clear in
        // the middle, so a tinted card hazes in its own colour.
        float top = clamp(0.5 - p.y / data2.y, 0.0, 1.0);
        shown = mix(shown, unpackTint(data4.w), haze * (0.06 + 0.30 * u * u + 0.10 * top));
    }
    if (shine > 0.0) {
        // Specular light: a bright line hugging the rim, fading inward over a few pixels, brightest where the
        // rim faces a key light from the upper left (a weaker one from the lower right), as macOS lights its glass.
        vec2 rimN = outward(p, halfSize, max(radius, 1.0), e);
        float band = exp(edge / max(1.5, 0.014 * min(data2.x, data2.y)));
        float facing = pow(max(dot(rimN, normalize(vec2(-1.0, -1.1))), 0.0), 2.0) * 0.9
                     + pow(max(dot(rimN, normalize(vec2(1.0, 1.1))), 0.0), 2.0) * 0.35 + 0.12;
        shown = mix(shown, vec3(1.0), clamp(band * facing * shine * cover, 0.0, 1.0));
        float line = clamp(1.0 + edge / 1.25, 0.0, 1.0);
        float along = abs(o.y);
        float lit = line * (0.08 + 0.13 * along * along) * shine;
        shown = mix(shown, vec3(1.0), lit);
    }
    shown = clamp(shown, 0.0, 1.0);
    float alpha = cover * globalAlpha * clipMask();
    fragColor = vec4(shown * alpha, alpha);
}
