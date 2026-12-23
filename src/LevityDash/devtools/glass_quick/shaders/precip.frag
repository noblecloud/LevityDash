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

// `speed` is px a second: across at full wind, and down.
// One depth of snow: a flake per cell that sways on its own. Its shape is baked; scaled up it is the soft blur of a flake too near to be sharp.
// Returns coverage, and in `tone` how much of the light this flake catches.
// The grid is turned by `lean` (its sine), a little differently per depth, so its columns never line up with the screen or each other.
float snowLayer(vec2 p, float cell, vec2 speed, vec2 radius, float sway, float density, float layer, float lean, out float tone) {
	float upright = sqrt(1.0 - lean * lean);
	p = vec2(p.x * upright - p.y * lean, p.y * upright + p.x * lean);
	p.x -= drift * speed.x;
	float col = floor(p.x / cell);
	vec4 c = hash4(vec2(col, layer * 23.0 + seed + 5.0));
	float y = p.y - time * speed.y * (0.78 + 0.44 * c.x) + c.y * 4096.0;
	float row = mod(floor(y / cell), 509.0);
	vec4 h = hash4(vec2(col + layer * 53.0, row + seed * 7.0));
	vec4 g = hash4(vec2(row + layer * 37.0, col + 97.0));
	float r = mix(radius.x, radius.y, h.y * h.y);
	float a = min(sway * (0.4 + 0.6 * g.x), max(0.0, cell * 0.5 - r));
	float room = max(0.0, cell - 2.0 * (r + a));
	float turn = time * (0.5 + 1.1 * g.y) + 6.2832 * g.z;
	vec2 centre = vec2(r + a + h.z * room + a * sin(turn), r + h.w * max(0.0, cell - 2.0 * r));
	vec2 d = (vec2(fract(p.x / cell), fract(y / cell)) * cell - centre) / r;
	float shape;
	float variant = floor(g.w * 15.999);
	vec2 uv = clamp(d * 0.5 + 0.5, 0.0, 1.0);
	if (h.z > 0.5) uv.x = 1.0 - uv.x;
	shape = texture(atlas, (vec2(mod(variant, 8.0), floor(variant / 8.0)) + uv) * vec2(0.125, 0.5)).r
		* (1.0 - step(1.0, max(abs(d.x), abs(d.y))));
	tone = g.w;
	return shape * step(h.x, density) * (0.45 + 0.55 * fract(g.w * 7.0));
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
		float far = snowLayer(q, 17.0, vec2(52.0, 26.0), vec2(0.9, 2.3), 2.0, 0.04 + 0.60 * n * n + 0.10 * n, 1.0, 0.30, tone);
		lay(sum, mix(lit * (0.76 + 0.16 * tone), dull, sunny * step(tone, 0.45)), far * 1.1 * gain);
		if (quality >= 1.0) {
			float far2 = snowLayer(q + vec2(613.0, 0.0), 27.0, vec2(74.0, 40.0), vec2(1.5, 3.8), 4.0, 0.62 * n * n + 0.14 * n, 2.0, -0.21, tone);
			lay(sum, mix(lit * (0.80 + 0.16 * tone), dull, sunny * step(tone, 0.45)), far2 * gain);
		}
		float mid = snowLayer(p + vec2(gust * 60.0, gust * 18.0), 40.0, vec2(115.0, 66.0), vec2(3.4, 9.5), 9.0, 0.03 + 0.85 * n, 3.0, 0.12, tone);
		lay(sum, mix(lit * (0.84 + 0.16 * tone), dull, sunny * step(tone, 0.35)), mid * 0.95 * gain);
		if (quality >= 1.0) {
			float near = snowLayer(p + vec2(gust * 80.0, 0.0), 230.0, vec2(260.0, 165.0), vec2(14.0, 46.0), 34.0, 0.04 + 0.60 * n, 4.0, -0.08, tone);
			lay(sum, lit * (0.90 + 0.10 * tone), near * mix(0.30, 0.40, sunny));
		}
	}

	fragColor = sum * qt_Opacity;
}
