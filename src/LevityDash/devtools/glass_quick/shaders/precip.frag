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
	float heft;     // what kind of rain: 0 drizzle, 0.5 steady rain, 1 a storm's fat drops
	float shutter;  // seconds a flake's movement is smeared over
	float grain;    // pixels drawn per logical px
	float pace;     // how fast the snow goes, 1 a lazy fall
	float fallen;   // time * pace, added up as the pace changes
	float swing;    // how much quicker the flakes tumble in a strong wind, 1 in an ordinary fall
	float swung;    // time * swing, added up as it changes
	float gale;     // 0 an ordinary fall .. 1 a blizzard
	vec2 aim;       // the way the snow goes: cosine and sine of its angle from straight down, + to the right
	float dry;      // 0 wet snow near freezing, 1 dry snow in hard frost: which kinds fall
};

layout(binding = 1) uniform sampler2D atlas;   // not `noise`: a sampler of that name binds the wrong texture

// Snow's grid of cells lies along the way the snow goes, turned about the middle of the screen, so that each column of it is a lane
// with a speed of its own whichever way the wind blows.
vec2 along(vec2 p, float lean) {
	float s = lean * (1.0 - 0.7 * gale), c = sqrt(1.0 - s * s);
	vec2 cs = vec2(aim.x * c - aim.y * s, aim.y * c + aim.x * s);
	p -= viewSize * 0.5;
	return vec2(p.x * cs.x - p.y * cs.y, p.x * cs.y + p.y * cs.x);
}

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

// One depth of rain. No two drops are the same kind: most are plain streaks blurred by their fall, brightest near the lower end;
// some are fat and short; some wobble as they fall, so their streak is a string of bright beads. `fat` is the share that is fat.
// Returns how much of the pixel they cover, and in `tone` whether this one shows light or dark against the sky.
float rainLayer(vec2 p, vec2 cell, float speed, vec2 len, float halfWidth, float density, float layer, float fat, out float tone) {
	tone = 0.0;
	if (density <= 0.0) return 0.0;
	float col = floor(p.x / cell.x);
	vec4 c = hash4(vec2(col, layer * 17.0 + seed));
	float y = p.y - time * speed * (0.86 + 0.28 * c.x) + c.y * 4096.0;
	float row = mod(floor(y / cell.y), 509.0);
	vec4 h = hash4(vec2(col + layer * 71.0, row + seed * 13.0));
	if (h.x > density) return 0.0;
	vec4 g = hash4(vec2(row + layer * 29.0, col + 191.0));
	vec4 k = hash4(vec2(col + layer * 13.0 + 57.0, row + 401.0));
	float big = step(k.x, fat), beaded = (1.0 - big) * step(k.y, 0.22) * step(100.0, len.y);   // on a short streak it would only be a dotted line
	float l = mix(len.x, len.y, h.y * h.y) * mix(1.0, 0.62, big) * (1.0 + 0.35 * beaded);
	l = min(l, cell.y);
	float w = min(halfWidth * (0.7 + 0.6 * g.x) * mix(1.0, 1.6, big), cell.x * 0.5);
	float along = (fract(y / cell.y) * cell.y - h.z * (cell.y - l)) / l;       // 0 the tail, 1 the head
	if (along <= 0.0 || along >= 1.0) return 0.0;
	float lean = (g.y - 0.5) * 0.035;                                         // no two quite parallel
	float x = fract(p.x / cell.x) * cell.x - (w + h.w * (cell.x - 2.0 * w)) - (along - 0.5) * l * lean;
	// a fat drop's streak is as wide all the way and round in front; never a teardrop
	float front = clamp(1.0 - (1.0 - along) * l / (1.6 * w), 0.0, 1.0);
	float wide = max(w * mix(1.0, sqrt(1.0 - front * front), big), 0.05);
	float across = max(0.0, 1.0 - x * x / (wide * wide));
	tone = fract(g.w * 13.0);
	float profile = smoothstep(0.0, 0.65, along) * (1.0 - smoothstep(0.86, 1.0, along) * (1.0 - big));
	profile *= 1.0 - beaded * 0.8 * (0.5 + 0.5 * cos(6.2832 * (along * (3.0 + floor(k.z * 3.0)) + k.w)));
	// light goes round the outside of a big drop, and its middle shows the sky
	if (big > 0.5) across = mix(across, across * (1.35 - 0.75 * across), smoothstep(1.4, 3.0, w));
	return across * profile * smoothstep(0.0, 0.06, density - h.x) * (0.35 + 0.65 * g.z * g.z) * mix(1.0, 1.1, big);
}

// Drizzle: fine drops too light to fall straight. They drift down slowly, each column at its own pace, and the air moves them about.
float drizzleLayer(vec2 p, vec2 cell, vec2 speed, vec2 len, float halfWidth, float density, float layer) {
	if (density <= 0.0) return 0.0;
	float unused;
	p.x -= drift * speed.x;
	p.x += 5.0 * sin(p.y / 61.0 + time * 0.9 + layer * 2.0) + 3.0 * sin(p.y / 23.0 - time * 1.3 + p.x / 90.0);
	return rainLayer(p, cell, speed.y, len, halfWidth, density, layer, 0.0, unused);
}

// One depth of snow: a flake per cell that sways, turns and tips over on its own. `speed` is px a second: across at full wind, and
// down. `soft` is how far out of focus it is, in mipmaps. Returns coverage, in `tone` how much of the light this flake catches and in
// `relief` how the light falls on its lumps, -1 to 1. `detail` is what a flake this far off can show: 0 its shape, 1 its lumps too, 2 the blur of its movement.
// What falls is one of four kinds (a row each of the atlas): fat clumps, loose clumps, long tufts and small pellets. Wet snow is
// mostly fat clumps; the dryer it is the more it is loose, small and hard.
// The grid is turned by `lean` (its sine), a little differently per depth, so its columns never line up with the screen or each other.
// A flake's own random walk: four numbers that drift about in -1..1, smoothly and never the same way twice, and how fast each is
// going. A spline through one throw of the dice per unit of `t`.
vec4 wander(vec2 who, float t, out vec4 going) {
	float i = floor(t), f = t - i, o = 1.0 - f;
	who *= vec2(911.0, 773.0);
	vec4 a = hash4(who + vec2(i, 0.0)), b = hash4(who + vec2(i + 1.0, 0.0)), c = hash4(who + vec2(i + 2.0, 0.0)), d = hash4(who + vec2(i + 3.0, 0.0));
	vec4 v = (a * o * o * o + b * (3.0 * f * f * f - 6.0 * f * f + 4.0) + c * (3.0 * o * o * o - 6.0 * o * o + 4.0) + d * f * f * f) / 3.0 - 1.0;
	going = -a * o * o + b * (3.0 * f * f - 4.0 * f) - c * (3.0 * o * o - 4.0 * o) + d * f * f;
	going *= 1.5 - 1.5 * v * v;
	return v * (1.5 - 0.5 * v * v);
}

float snowLayer(vec2 p, float cell, float speed, vec2 radius, float sway, float density, float layer, float lean, vec2 soft, float detail, out float tone, out float relief) {
	p = along(p, lean);
	// Eddies: the air itself is uneven, so the lanes bend this way and that, and a flake follows its lane. They are carried along slower
	// than the snow, and are as big beside a flake at every depth. Wide across the lanes: a steeper one would pull the flakes out of shape.
	vec2 air = vec2((p.y - fallen * speed * 0.35) / (21.0 * cell) + layer * 0.37, p.x / (30.0 * cell) + layer * 0.23 + swung * 0.02);
	p.x += 1.05 * cell * (textureLod(atlas, vec2(mirrored(air.x), mirrored(air.y)), 0.0).g - 0.5);
	float col = floor(p.x / cell);
	vec4 c = hash4(vec2(col, layer * 23.0 + seed + 5.0));
	float y = p.y - fallen * speed * (0.78 + 0.44 * c.x) + c.y * 4096.0;
	float row = mod(floor(y / cell), 509.0);
	vec4 h = hash4(vec2(col + layer * 53.0, row + seed * 7.0));
	tone = 0.0;
	relief = 0.0;
	if (h.x > density) return 0.0;      // most cells are empty and most of the rest is sky: leave before the dear part
	float r = mix(radius.x, radius.y, h.y * h.y) * mix(1.0, 0.8, dry) * (1.0 - 0.28 * gale);      // strong wind breaks the big ones up
	vec2 in_cell = vec2(fract(p.x / cell), fract(y / cell)) * cell;
	// Motion blur: a flake is drawn out along its way by what it covers while the shutter is open. Across its way it stays sharp.
	float reach = min(r + pace * speed * (0.78 + 0.44 * c.x) * shutter * 0.5, cell * 0.5);
	float smear = 1.0 - r / reach;      // 0 none, toward 1 all streak
	float spare = max(0.0, cell - 2.0 * reach), stall = 0.16 * spare;
	float high = in_cell.y - reach - stall - h.w * (spare - 2.0 * stall);
	if (abs(high) >= reach + stall) return 0.0;     // above or below it wherever it is in its swing: known before any of the rest
	vec4 g = hash4(vec2(row + layer * 37.0, col + 97.0));
	// It tumbles, and the way it lies to the air steers it: it slips aside, stalls, slips on. There is no beat to it: where it is
	// pushed next is chance, and some are pushed about far more, and more often, than others.
	float rate = 1.0 + 3.6 * g.y * g.y;
	float a = min(sway * (0.25 + 0.75 * g.x), max(0.0, cell * 0.5 - r) * 0.95);
	float wide = in_cell.x - r - a - h.z * max(0.0, cell - 2.0 * (r + a));
	if (abs(wide) >= r + a + 0.4 * smear * reach) return 0.0;      // the same to either side
	vec4 going, at_ = wander(g.zw, swung * rate, going);
	float dy = (high - stall * at_.y) / reach;
	if (abs(dy) >= 1.0) return 0.0;
	float veer = smear * clamp(a * rate * swing * going.x / (pace * speed), -0.4, 0.4);      // a streak points the way the flake is going just then
	vec2 d = vec2((wide - a * at_.x - veer * dy * reach) / r, dy);
	if (dot(d, d) >= 1.0) return 0.0;
	vec4 k = hash4(vec2(col + layer * 11.0 + 311.0, row + 173.0));
	float fat = mix(0.50, 0.12, dry), loose = fat + mix(0.26, 0.34, dry), tuft = loose + mix(0.16, 0.24, dry);
	float kind = step(fat, k.x) + step(loose, k.x) + step(tuft, k.x);
	if (kind > 2.5) {                   // the small kinds
		float whole = reach;
		reach -= 0.58 * r;
		r *= 0.42;
		d *= vec2(1.0 / 0.42, whole / reach);
		smear = 1.0 - r / reach;
		if (dot(d, d) >= 1.0) return 0.0;
	}
	// it tips as it swings, so that now and then it is seen from the side
	float spin = 6.2832 * k.y + 2.2 * at_.z + (k.z < 0.5 ? 0.0 : (k.z - 0.75) * 8.0 * swung);      // half of them rock about, the rest go right over, unevenly
	vec2 cs = vec2(cos(spin), sin(spin));
	vec2 e = vec2(d.x * cs.x + d.y * cs.y, d.y * cs.x - d.x * cs.y);
	e.x /= 0.74 + 0.26 * at_.w;
	float in_ = 1.0 - smoothstep(0.90, 1.0, max(dot(d, d), dot(e, e)));   // out of focus, a flake may reach its cell's rim
	vec2 uv = clamp(e * 0.5 + 0.5, 0.0, 1.0);
	vec2 sun = vec2(0.45 * aim.x - 0.89 * aim.y, 0.45 * aim.y + 0.89 * aim.x);   // away from the light, which is above and to the left
	vec2 up = clamp(uv - vec2(sun.x * cs.x + sun.y * cs.y, sun.y * cs.x - sun.x * cs.y) * 0.045, 0.0, 1.0);
	vec2 at = vec2(floor(g.w * 7.999), kind);
	float blur = max(0.0, log2(64.0 / (r * grain)) + mix(soft.x, soft.y, fract(k.w * 7.0)));   // the mipmap, worked out here: past an early return there are no derivatives
	vec3 t = textureLod(atlas, (at + uv) * vec2(0.125, 0.25), blur + smear).rgb;
	if (detail > 0.5 && smear < 0.6) relief = clamp((t.b - textureLod(atlas, (at + up) * vec2(0.125, 0.25), blur + 0.5).b) * 2.0, -0.12, 1.0) * t.r * in_ * (1.0 - smear / 0.6);
	tone = fract(g.w * 61.0);
	in_ *= smoothstep(0.0, 0.02, density - h.x);   // as the snow gets heavier or lighter, flakes fade in and out one by one
	// a hard edge: the fluff around a clump is there in the atlas only so that this has something to cut
	float body = smoothstep(0.26 - 0.2 * smear, 0.70 + 0.2 * smear, t.r);
	// the ends of a streak are soft, and its light is spread over its length
	body *= mix(1.0, 1.0 - d.y * d.y, min(1.0, 1.6 * smear)) * mix(1.0, 0.55, smear);
	return min(1.0, body * in_ * (0.78 + 0.22 * fract(g.w * 7.0)) * (0.84 + 0.30 * t.b));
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
		float gusting = 1.0 + heavy * 1.3 * sheet;      // sheets drifting across
		float share = mix(wet, sqrt(wet) * sqrt(1.0 - S), 0.3);
		// `heft` is what kind of rain it is, and each kind has its own drops at its own speeds; between two, some of both
		float fine = 1.0 - smoothstep(0.05, 0.45, heft);
		float storm = smoothstep(0.55, 1.0, heft);
		float dense = (1.0 + heavy * (0.35 + 1.5 * sheet)) * (1.0 - 0.96 * fine) * (1.0 - 0.15 * storm) * step(0.001, wet);
		if (fine > 0.0) {
			float there = fine * (0.12 + 0.88 * share);
			vec2 m = vec2(p.x + gust * 90.0, p.y + gust * 30.0);
			lay(sum, lit * 0.92, fine * share * (0.10 + 0.10 * down + 0.25 * gust) * mix(1.0, 0.6, night));      // the haze of it
			float a = drizzleLayer(m, vec2(6.0, 23.0), vec2(120.0, 150.0), vec2(4.0, 9.0), 0.9, there * 0.95, 11.0);
			lay(sum, mix(lit * 0.9, shade, sunny * 0.4), a * 0.50 * gain);
			float b = drizzleLayer(m * vec2(1.0, 1.0) + vec2(211.0, 0.0), vec2(11.0, 38.0), vec2(170.0, 235.0), vec2(7.0, 16.0), 1.0, there * 0.80, 12.0);
			lay(sum, mix(lit, shade, sunny * 0.3), b * 0.60 * gain);
		}
		float far = rainLayer(q, vec2(8.0, 66.0), 430.0, vec2(14.0, 36.0), 0.9, (0.05 + 0.90 * share * share) * dense, 1.0, 0.0, tone);
		lay(sum, mix(lit * 0.86, shade, sunny * step(tone, 0.65)), far * (0.36 + 0.30 * I) * gusting * gain);
		if (quality >= 1.0) {
			float far2 = rainLayer(q + vec2(371.0, 0.0), vec2(13.0, 118.0), 610.0, vec2(20.0, 58.0), 0.9, (0.03 + 0.80 * share * share) * dense, 2.0, 0.12, tone);
			lay(sum, mix(lit * 0.93, shade, sunny * step(tone, 0.5)), far2 * 0.55 * gusting * gain);
		}
		float mid = rainLayer(q, vec2(27.0, 250.0), 960.0, vec2(40.0, 130.0), 1.15, (0.04 + 0.70 * share) * dense, 3.0, 0.22 + 0.25 * storm, tone);
		lay(sum, mix(lit, shade, sunny * step(tone, 0.35)), mid * (0.62 + 0.08 * night) * gusting * gain);
		if (quality >= 1.0 && I > 0.3) {
			float near = rainLayer(vec2(q.x - p.y * wind * 0.04, q.y), vec2(86.0, 560.0), 1750.0, vec2(130.0, 320.0), 2.8, (0.04 + 0.55 * share) * dense, 4.0, 0.15, tone);
			lay(sum, lit, near * (0.30 + 0.14 * heavy) * gain);
		}
		if (storm > 0.0) {
			// a storm's drops are fewer, fat and fast, and come in bursts
			float burst = clamp(0.55 + 1.5 * sheet, 0.0, 1.0);
			float a = rainLayer(q + vec2(97.0, 0.0), vec2(34.0, 210.0), 1240.0, vec2(60.0, 150.0), 1.5, storm * (0.12 + 0.78 * share) * burst, 5.0, 0.60, tone);
			lay(sum, mix(lit, shade, sunny * step(tone, 0.4)), a * 0.80 * gain);
			if (quality >= 1.0) {
				float b = rainLayer(q + vec2(531.0, 0.0), vec2(74.0, 400.0), 1650.0, vec2(120.0, 250.0), 2.3, storm * (0.08 + 0.62 * share) * burst, 6.0, 0.72, tone);
				lay(sum, mix(lit, shade, sunny * step(tone, 0.2)), b * 0.66 * gain);
			}
		}
	}

	if (white > 0.0) {
		float n = white;     // the same all over the screen: thinned by the gusts, flakes were faded on one side
		vec2 q = p + vec2(gust * 40.0, gust * 12.0);
		// a flake against bright cloud is a shade greyer than it, never a dark speck, and there is less of it to see
		vec3 dull = mix(speck, lit, 0.55);
		float relief;
		lit = min(lit * mix(1.0, 1.16, night), vec3(1.0));     // snow is white even at night; any greyer and the big ones pass for stones
		if (gale > 0.0) {
			// driven snow too fine and too fast to see as flakes: long pale sheets of it racing by
			vec2 s = along(p, 0.0);
			float blown = gustAt(vec2(s.x / 1100.0 + 0.21, (s.y - fallen * 45.0) / 2400.0)) + 0.5 * gustAt(vec2(s.x / 480.0 + 0.67, (s.y - fallen * 70.0) / 1300.0));
			lay(sum, lit * 0.95, gale * I * clamp(0.17 + 0.60 * blown, 0.0, 0.5) * (0.55 + 0.45 * down) * mix(1.0, 0.7, night));
		}
		float far = snowLayer(q, 22.0, 27.0, vec2(1.4, 3.8), 9.0, 0.03 + 0.50 * n * n + 0.10 * n, 1.0, 0.30, vec2(-0.3), 0.0, tone, relief);
		lay(sum, mix(lit * (0.76 + 0.16 * tone), dull, sunny * step(tone, 0.45)), far * 1.2 * gain);
		if (quality >= 1.0) {
			float far2 = snowLayer(q + vec2(613.0, 0.0), 43.0, 41.0, vec2(4.0, 11.0), 18.0, 0.66 * n * n + 0.16 * n, 2.0, -0.21, vec2(-0.5, -0.2), 1.0, tone, relief);
			lay(sum, mix(lit * (0.80 + 0.16 * tone), dull, sunny * step(tone, 0.45)) * (1.0 + 0.2 * relief), far2 * 1.2 * gain);
		}
		float mid = snowLayer(p + vec2(gust * 60.0, gust * 18.0), 96.0, 68.0, vec2(11.0, 32.0), 42.0, 0.04 + 0.86 * n, 3.0, 0.12, vec2(-0.5, -0.2), 2.0, tone, relief);
		lay(sum, mix(lit * (0.86 + 0.14 * tone), dull, sunny * step(tone, 0.35)) * (1.0 + 0.4 * relief), mid * 1.2 * gain);
		if (quality >= 1.0) {
			float near = snowLayer(p + vec2(gust * 80.0, 0.0), 216.0, 125.0, vec2(28.0, 70.0), 95.0, 0.04 + 0.56 * n, 4.0, -0.08, vec2(-0.4, 0.4), 2.0, tone, relief);
			lay(sum, lit * (0.90 + 0.10 * tone) * (1.0 + 0.45 * relief), near * 0.95);
		}
	}

	fragColor = sum * qt_Opacity;
}
