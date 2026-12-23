#version 440
// Rain and snow falling behind the glass cards (glass_quick/Precipitation.qml), over the whole window.
//
// Each depth is a grid of cells that falls as one, with at most one streak or flake in a cell. What is in a cell (whether there is
// anything, how big, how bright, where, and how it sways) comes from a hash of the cell, and each column falls at its own speed from
// its own height, so there is no tile to repeat and no row to see. A pixel looks in one cell per depth: the cost does not rise with
// the number of drops. Flake shapes and the gust noise are baked (precip_atlas.png, devtools/make_precip_atlas.py).
// Sizes and speeds are logical px.
layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;

layout(std140, binding = 0) uniform buf {
	mat4 qt_Matrix;
	float qt_Opacity;
	vec2 viewSize;
	vec4 color;
	float amount;
	float snow;
	float wind;
	float night;
	float quality;
	float seed;
	float time;
	float drift;    // time * wind, added up as the wind changes
	float grain;    // pixels drawn per logical px
	float dry;      // 0 wet snow near freezing, 1 dry snow in hard frost: which kinds fall
};

layout(binding = 1) uniform sampler2D atlas;   // not `noise`: a sampler of that name binds the wrong texture

vec4 hash4(vec2 p) {
	vec4 q = fract(vec4(p.xyxy) * vec4(0.1031, 0.1030, 0.0973, 0.1099));
	q += dot(q, q.wzxy + 33.33);
	return fract((q.xxyz + q.yzzw) * q.zywx);
}

float mirrored(float v) {
	return 1.0 - abs(1.0 - 2.0 * fract(v * 0.5));
}

float gustAt(vec2 uv) {
	return texture(atlas, vec2(mirrored(uv.x), mirrored(uv.y))).g - 0.5;
}

// One depth of rain: thin streaks blurred by their fall, brightest near the lower end. Returns how much of the pixel they cover, and
// in `tone` whether this one shows light or dark against the sky.
float rainLayer(vec2 p, vec2 cell, float speed, vec2 len, float halfWidth, float density, float layer, out float tone) {
	float col = floor(p.x / cell.x);
	vec4 c = hash4(vec2(col, layer * 17.0 + seed));
	float y = p.y - time * speed * (0.86 + 0.28 * c.x) + c.y * 4096.0;
	float row = mod(floor(y / cell.y), 509.0);
	vec4 h = hash4(vec2(col + layer * 71.0, row + seed * 13.0));
	vec4 g = hash4(vec2(row + layer * 29.0, col + 191.0));
	float l = mix(len.x, len.y, h.y * h.y);
	float w = halfWidth * (0.75 + 0.5 * g.x);
	float along = (fract(y / cell.y) * cell.y - h.z * (cell.y - l)) / l;       // 0 the tail, 1 the head
	float lean = (g.y - 0.5) * 0.035;                                         // no two quite parallel
	float x = fract(p.x / cell.x) * cell.x - (w + h.w * (cell.x - 2.0 * w)) - (along - 0.5) * l * lean;
	float across = max(0.0, 1.0 - x * x / (w * w));
	tone = fract(g.w * 13.0);
	float profile = smoothstep(0.0, 0.65, along) * (1.0 - smoothstep(0.86, 1.0, along));
	return across * profile * step(h.x, density) * (0.35 + 0.65 * g.z * g.z);
}

// One depth of snow: a flake per cell that sways, turns and tips over on its own. `speed` is px a second: across at full wind, and
// down. `soft` is how far out of focus it is, in mipmaps. Returns coverage, in `tone` how much of the light this flake catches and in
// `relief` how the light falls on its lumps, -1 to 1.
// What falls is one of four kinds (a row each of the atlas): fat clumps, loose clumps, long tufts and small pellets. Wet snow is
// mostly fat clumps; the dryer it is the more it is loose, small and hard.
// The grid is turned by `lean` (its sine), a little differently per depth, so its columns never line up with the screen or each other.
float snowLayer(vec2 p, float cell, vec2 speed, vec2 radius, float sway, float density, float layer, float lean, vec2 soft, out float tone, out float relief) {
	float upright = sqrt(1.0 - lean * lean);
	p = vec2(p.x * upright - p.y * lean, p.y * upright + p.x * lean);
	p.x -= drift * speed.x;
	float col = floor(p.x / cell);
	vec4 c = hash4(vec2(col, layer * 23.0 + seed + 5.0));
	float y = p.y - time * speed.y * (0.78 + 0.44 * c.x) + c.y * 4096.0;
	float row = mod(floor(y / cell), 509.0);
	vec4 h = hash4(vec2(col + layer * 53.0, row + seed * 7.0));
	tone = 0.0;
	relief = 0.0;
	if (h.x > density) return 0.0;      // most cells are empty and most of the rest is sky: leave before the dear part
	vec4 g = hash4(vec2(row + layer * 37.0, col + 97.0));
	vec4 k = hash4(vec2(col + layer * 11.0 + 311.0, row + 173.0));
	float fat = mix(0.50, 0.12, dry), loose = fat + mix(0.26, 0.34, dry), tuft = loose + mix(0.16, 0.24, dry);
	float kind = step(fat, k.x) + step(loose, k.x) + step(tuft, k.x);
	float r = mix(radius.x, radius.y, h.y * h.y) * (kind > 2.5 ? 0.42 : 1.0) * mix(1.0, 0.8, dry);
	float a = min(sway * (0.4 + 0.6 * g.x), max(0.0, cell * 0.5 - r));
	float room = max(0.0, cell - 2.0 * (r + a));
	float turn = time * (0.5 + 1.1 * g.y) + 6.2832 * g.z;
	vec2 centre = vec2(r + a + h.z * room + a * sin(turn), r + h.w * max(0.0, cell - 2.0 * r));
	vec2 d = (vec2(fract(p.x / cell), fract(y / cell)) * cell - centre) / r;
	if (dot(d, d) >= 1.0) return 0.0;
	// it leans into its own sway, turns slowly either way, and tips so that now and then it is seen from the side
	float spin = 6.2832 * k.y + time * (k.z - 0.5) * 0.9 + 0.35 * cos(turn);
	vec2 cs = vec2(cos(spin), sin(spin));
	vec2 e = vec2(d.x * cs.x + d.y * cs.y, d.y * cs.x - d.x * cs.y);
	e.x /= 0.84 + 0.16 * cos(turn * 0.7 + 6.2832 * k.w);
	float in_ = 1.0 - smoothstep(0.72, 1.0, max(dot(d, d), dot(e, e)));   // out of focus, a flake may reach its cell's rim
	vec2 uv = clamp(e * 0.5 + 0.5, 0.0, 1.0);
	vec2 up = clamp(uv - vec2(0.45 * cs.x + 0.89 * cs.y, 0.89 * cs.x - 0.45 * cs.y) * 0.07, 0.0, 1.0);   // a step toward the light, above and to the left
	vec2 at = vec2(floor(g.w * 7.999), kind);
	float blur = max(0.0, log2(64.0 / (r * grain)) + mix(soft.x, soft.y, fract(k.w * 7.0)));   // the mipmap, worked out here: past an early return there are no derivatives
	vec3 t = textureLod(atlas, (at + uv) * vec2(0.125, 0.25), blur).rgb;
	relief = clamp((t.b - textureLod(atlas, (at + up) * vec2(0.125, 0.25), blur + 1.0).b) * 2.2, -0.6, 1.0) * t.r * in_;
	tone = fract(g.w * 61.0);
	in_ *= smoothstep(0.0, 0.08, density - h.x);   // `density` drifts with the gusts: a flake fades in and out with it, it is never cut in two
	return t.r * in_ * (0.70 + 0.30 * fract(g.w * 7.0)) * (0.55 + 0.60 * t.b);
}

// Over, premultiplied.
void lay(inout vec4 under, vec3 c, float a) {
	a = clamp(a, 0.0, 1.0);
	under = vec4(c * a, a) + under * (1.0 - a);
}

void main() {
	vec2 p = qt_TexCoord0 * viewSize;
	float I = clamp(amount, 0.0, 1.0);
	float S = clamp(snow, 0.0, 1.0);
	float down = clamp(p.y / viewSize.y, 0.0, 1.0);
	// The sky's light, never plain white: a drop or flake is a greyer thing than a bright cloud and a lighter one than a blue or
	// dark sky. At night it has less light to catch.
	vec3 lit = mix(color.rgb, vec3(dot(color.rgb, vec3(0.2126, 0.7152, 0.0722))), 0.25) * mix(1.0, 0.84, night);
	float gust = gustAt(vec2(p.x / 2600.0 - (time * 0.008 + drift * 0.022), p.y / 2200.0 - time * 0.012));   // wide: a steep warp would smear flakes
	float sheet = gustAt(vec2((p.x - p.y * wind * 0.4) / 900.0 - (time * 0.07 + drift * 0.25), p.y / 1900.0 + 0.37));
	// by day part of what falls is darker than the sky (grey against a white cloud), the rest lighter (against blue)
	float sunny = 1.0 - night;
	vec3 shade = lit * mix(vec3(1.0), vec3(0.64, 0.67, 0.71), sunny);
	float gain = mix(1.0, 1.25, sunny);
	vec3 speck = mix(shade, lit, 0.2);              // a flake is never as dark as a drop
	float tone;
	vec4 sum = vec4(0.0);

	float wet = I * (1.0 - S);
	float white = I * S;

	// the veil first: what is too far to see one by one, thicker toward the bottom
	float veil = smoothstep(0.35, 1.0, I) * (0.10 + 0.30 * down * down + 0.13 * S) * (1.0 + 1.1 * gust + 1.6 * sheet * (1.0 - S));
	lay(sum, lit * mix(0.80, 0.92, S) * mix(1.0, 0.9, sunny), veil * mix(0.85, 1.0, S) * mix(1.0, 0.6, night));

	if (wet > 0.0) {
		float slant = wind * 0.34 + gust * 0.05;
		vec2 q = vec2(p.x - p.y * slant + gust * 10.0, p.y);
		float heavy = smoothstep(0.55, 1.0, I);
		float dense = 1.0 + heavy * (0.35 + 1.5 * sheet);
		float gusting = 1.0 + heavy * 1.3 * sheet;      // sheets drifting across
		float n = sqrt(wet) * sqrt(1.0 - S);
		float share = mix(wet, n, 0.3);
		float far = rainLayer(q, vec2(8.0, 66.0), 430.0, vec2(14.0, 36.0), 0.9, (0.05 + 0.90 * share * share) * dense * step(0.001, wet), 1.0, tone);
		lay(sum, mix(lit * 0.86, shade, sunny * step(tone, 0.65)), far * (0.36 + 0.30 * I) * gusting * gain);
		if (quality >= 1.0) {
			float far2 = rainLayer(q + vec2(371.0, 0.0), vec2(13.0, 118.0), 610.0, vec2(20.0, 52.0), 0.9, (0.03 + 0.80 * share * share) * dense, 2.0, tone);
			lay(sum, mix(lit * 0.93, shade, sunny * step(tone, 0.5)), far2 * 0.55 * gusting * gain);
		}
		float mid = rainLayer(q, vec2(27.0, 250.0), 960.0, vec2(46.0, 120.0), 1.1, (0.04 + 0.70 * share) * dense * step(0.001, wet), 3.0, tone);
		lay(sum, mix(lit, shade, sunny * step(tone, 0.35)), mid * (0.62 + 0.08 * night) * gusting * gain);
		if (quality >= 1.0 && I > 0.3) {
			float near = rainLayer(vec2(q.x - p.y * wind * 0.04, q.y), vec2(86.0, 560.0), 1750.0, vec2(130.0, 320.0), 2.8, 0.04 + 0.55 * share, 4.0, tone);
			lay(sum, lit, near * (0.30 + 0.14 * heavy) * gain);
		}
	}

	if (white > 0.0) {
		float n = white * (1.0 + 0.9 * smoothstep(0.55, 1.0, I) * sheet);
		vec2 q = p + vec2(gust * 40.0, gust * 12.0);
		// a flake against bright cloud is a shade greyer than it, never a dark speck, and there is less of it to see
		vec3 dull = mix(speck, lit, 0.55);
		float relief;
		float far = snowLayer(q, 22.0, vec2(52.0, 27.0), vec2(1.4, 3.8), 2.0, 0.03 + 0.50 * n * n + 0.10 * n, 1.0, 0.30, vec2(0.2), tone, relief);
		lay(sum, mix(lit * (0.76 + 0.16 * tone), dull, sunny * step(tone, 0.45)), far * 1.2 * gain);
		if (quality >= 1.0) {
			float far2 = snowLayer(q + vec2(613.0, 0.0), 43.0, vec2(74.0, 41.0), vec2(4.0, 11.0), 5.0, 0.66 * n * n + 0.16 * n, 2.0, -0.21, vec2(0.2, 0.6), tone, relief);
			lay(sum, mix(lit * (0.80 + 0.16 * tone), dull, sunny * step(tone, 0.45)) * (1.0 + 0.2 * relief), far2 * 1.2 * gain);
		}
		float mid = snowLayer(p + vec2(gust * 60.0, gust * 18.0), 96.0, vec2(115.0, 68.0), vec2(11.0, 32.0), 14.0, 0.04 + 0.86 * n, 3.0, 0.12, vec2(0.1, 0.9), tone, relief);
		lay(sum, mix(lit * (0.86 + 0.14 * tone), dull, sunny * step(tone, 0.35)) * (1.0 + 0.4 * relief), mid * 1.2 * gain);
		if (quality >= 1.0) {
			float near = snowLayer(p + vec2(gust * 80.0, 0.0), 216.0, vec2(230.0, 125.0), vec2(28.0, 70.0), 34.0, 0.04 + 0.56 * n, 4.0, -0.08, vec2(0.3, 2.2), tone, relief);
			lay(sum, lit * (0.90 + 0.10 * tone) * (1.0 + 0.45 * relief), near * mix(0.85, 0.95, sunny));
		}
	}

	fragColor = sum * qt_Opacity;
}
