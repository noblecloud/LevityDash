#version 440
// Falling snow (glass_quick/Precipitation.qml): every flake is a small rectangle of its own, and this moves it.
//
// Where a flake is, how it lies and what it looks like is all worked out here from its number, four corners a flake a frame, so its
// path can be as irregular as it likes at no cost to the pixels, and only the pixels under a flake are drawn (flakes.frag).
// Nothing is stored and nothing is worked out on the CPU: a flake that has left the screen comes back in as another one.
//
// The mesh is one strip. Each flake has four columns of it: its left and right edge, then two folded up on a corner of this one and
// of the next, so that what joins two flakes has no area. Far flakes come first, so near ones are drawn over them.
// Sizes and speeds are logical px.
layout(location = 0) in vec4 qt_Vertex;
layout(location = 1) in vec2 qt_MultiTexCoord0;

layout(location = 0) out vec4 place;    // -1..1 over the rectangle, along the way it goes in y; cosine and sine of its turn
layout(location = 1) out vec4 look;     // its shape's column and row in the atlas, the mipmap, how much its lumps show
layout(location = 2) out vec4 light;    // its colour and how much it covers
layout(location = 4) out float loose_;  // how far out of focus it is, in its own radii
layout(location = 3) out vec4 cast_;    // the step toward the light in the atlas; how thin it is seen from the side; how smeared it is

layout(std140, binding = 0) uniform buf {
	mat4 qt_Matrix;
	float qt_Opacity;
	float count;    // flakes in the mesh
	vec2 viewSize;
	vec4 color;     // the sky's light
	vec2 aim;       // the way the snow goes: cosine and sine of its angle from straight down, + to the right
	float white;    // how heavily it snows, 0..1
	float night;
	float quality;
	float seed;
	float dry;      // 0 wet snow near freezing, 1 dry snow in hard frost: which kinds fall
	float gale;     // 0 an ordinary fall .. 1 a blizzard
	float pace;     // how fast the snow goes, 1 a lazy fall
	float fallen;   // time * pace, added up as the pace changes
	float swing;    // how much quicker the flakes tumble in a strong wind, 1 in an ordinary fall
	float swung;    // time * swing, added up as it changes
	float shutter;  // seconds a flake's movement is smeared over
	float grain;    // pixels drawn per logical px
	float dof;      // depth of field: 0 all sharp, 1 slight
};

vec4 hash4(vec2 p) {
	vec4 q = fract(vec4(p.xyxy) * vec4(0.1031, 0.1030, 0.0973, 0.1099));
	q += dot(q, q.wzxy + 33.33);
	return fract((q.xxyz + q.yzzw) * q.zywx);
}

// Four numbers that drift about in -1..1 as `t` goes on, smoothly and never the same way twice: a spline through one throw of the dice
// per unit of `t`.
vec4 wander(vec2 who, float t) {
	float i = floor(t), f = t - i, o = 1.0 - f;
	who *= vec2(911.0, 773.0);
	vec4 v = hash4(who + vec2(i, 0.0)) * o * o * o + hash4(who + vec2(i + 1.0, 0.0)) * (3.0 * f * f * f - 6.0 * f * f + 4.0)
		+ hash4(who + vec2(i + 2.0, 0.0)) * (3.0 * o * o * o - 6.0 * o * o + 4.0) + hash4(who + vec2(i + 3.0, 0.0)) * f * f * f;
	v = v / 3.0 - 1.0;
	return v * (1.5 - 0.5 * v * v);
}

// The air's own unevenness at a place, -1..1 across and along: smooth in every direction.
vec2 eddy(vec2 p) {
	vec2 i = floor(p), f = p - i;
	f = f * f * f * (f * (f * 6.0 - 15.0) + 10.0);
	return mix(mix(hash4(i).xy, hash4(i + vec2(1.0, 0.0)).xy, f.x), mix(hash4(i + vec2(0.0, 1.0)).xy, hash4(i + vec2(1.0, 1.0)).xy, f.x), f.y) * 2.0 - 1.0;
}

void main() {
	float column = floor(qt_MultiTexCoord0.x * (4.0 * count - 1.0) + 0.5);
	float n = floor(column / 4.0), part = column - 4.0 * n;
	vec2 corner = vec2(part < 0.5 ? -1.0 : 1.0, qt_MultiTexCoord0.y * 2.0 - 1.0);
	if (part > 1.5) corner.y = -1.0;
	if (part > 2.5) {                       // folded up on the next one
		corner.x = -1.0;
		n += 1.0;
	}

	// Which depth it is at: the mesh holds as many of each as there are in the heaviest fall.
	float share = (n + 0.5) / count;
	float cell, speed, sway, density, layer, detail, w = white;
	vec2 radius, soft;
	if (share < 0.7015) {
		cell = 22.0; speed = 27.0; radius = vec2(1.4, 3.8); sway = 9.0; layer = 1.0; detail = 0.0; soft = vec2(-0.3);
		density = (0.03 + 0.50 * w * w + 0.10 * w) / 0.63;
	} else if (share < 0.9404) {
		cell = 43.0; speed = 41.0; radius = vec2(4.0, 11.0); sway = 18.0; layer = 2.0; detail = 0.2; soft = vec2(-0.5, -0.2);
		density = step(1.0, quality) * (0.66 * w * w + 0.16 * w) / 0.82;
	} else if (share < 0.9931) {
		cell = 96.0; speed = 68.0; radius = vec2(11.0, 32.0); sway = 36.0; layer = 3.0; detail = 0.4; soft = vec2(-0.5, -0.2);
		density = (0.04 + 0.86 * w) / 0.90;
	} else {
		cell = 216.0; speed = 125.0; radius = vec2(28.0, 70.0); sway = 75.0; layer = 4.0; detail = 0.45; soft = vec2(-0.4, 0.4);
		density = step(1.0, quality) * (0.04 + 0.56 * w) / 0.60;
	}

	// It falls through a square as wide as the screen is from corner to corner, whichever way the snow goes, and comes in again at the
	// top as another flake: `born` counts that.
	float side = length(viewSize) + 360.0;
	vec4 c = hash4(vec2(n, seed + 5.0));
	float own = speed * (0.55 + 0.45 * c.x + 0.75 * c.z * c.z);
	float y = c.y * side + fallen * own;
	float born = floor(y / side);
	y -= born * side;
	vec2 who = vec2(n + 0.5, born + seed * 7.0);
	vec4 h = hash4(who), g = hash4(who + vec2(37.0, 97.0)), k = hash4(who + vec2(311.0, 173.0));

	// What falls is one of four kinds (a row each of the atlas): fat clumps, loose clumps, long tufts and small pellets. Wet snow is
	// mostly fat clumps; the dryer it is the more it is loose, small and hard.
	float fat = mix(0.50, 0.12, dry), loose = fat + mix(0.26, 0.34, dry), tuft = loose + mix(0.16, 0.24, dry);
	float kind = step(fat, k.x) + step(loose, k.x) + step(tuft, k.x);
	float r = mix(radius.x, radius.y, h.y * h.y) * mix(1.0, 0.8, dry) * (1.0 - 0.28 * gale);      // strong wind breaks the big ones up
	// Depth of field: the eye is on the middle distance. The nearest are the biggest, and the nearer the softer; the farthest are a touch soft.
	float unsharp = dof * (layer > 3.5 ? 0.10 + 0.30 * smoothstep(0.0, 0.5, h.y * h.y) : (layer < 1.5 ? 0.30 : 0.0));
	if (kind > 2.5) r *= 0.42;

	// Its path, worked out where it is now and where it was a moment ago. Nothing pulls it back to a line it came from, or it would be
	// seen to weave: it comes in on a heading of its own, and turns, gains or loses speed once or twice on its way across, and that is all.
	// The big slow swells of the air take neighbours along together, a bend as wide as the screen. Only in light wind does it also
	// flutter, some much more than others.
	vec4 m = hash4(who + vec2(531.0, 19.0));
	float heading = (h.w + m.x - 1.0) * mix(0.42, 0.54, gale), bend = (m.y - 0.5) * 1.1, twist = (g.w - 0.5) * mix(2.4, 1.5, gale), rush = (m.z - 0.5) * 0.36;
	float rate = 0.45 + 1.1 * g.y * g.y, push = sway * (0.3 + 1.5 * g.x * g.x) * (1.0 - smoothstep(0.3, 1.0, gale));
	float back = max(shutter, 0.008);
	vec2 at[2];
	for (int i = 1; i >= 0; i--) {
		float ago = float(i) * back;
		float s = (y - ago * pace * own) / side - 0.5;                 // how far across it is, -0.5..0.5
		vec2 q = vec2((h.z - 0.5) * 1.2 + s * (heading + s * (bend + s * twist)), s + rush * (s * s - 0.25)) * side;
		vec2 air = vec2(q.x, q.y - (fallen - ago * pace) * speed * 0.55) / (mix(620.0, 900.0, gale) + 2.0 * cell) + layer * 19.0;
		q += (110.0 + 0.8 * cell) * mix(1.0, 1.4, gale) * eddy(air);
		q += push * wander(g.zw, (swung - ago * swing) * rate).xy;
		at[i] = q;
	}
	vec2 gone = at[0] - at[1];
	float far_ = length(gone);
	vec2 way = far_ > 0.001 ? gone / far_ : vec2(0.0, 1.0);            // a streak points the way the flake is going just then
	float trail = shutter > 0.0 ? 0.5 * far_ : 0.0;
	// With no streak to draw it lies as it tumbles, whichever way it goes
	way = normalize(mix(vec2(0.0, 1.0), way, smoothstep(0.0, 0.25, trail / r)) + vec2(0.0, 0.0001));
	float reach = r + trail, smear = 1.0 - r / reach;                 // 0 no blur, toward 1 all streak

	// from the snow's way to the screen's
	vec2 middle = vec2(at[0].x * aim.x + at[0].y * aim.y, at[0].y * aim.x - at[0].x * aim.y) + 0.5 * viewSize;
	vec2 down = vec2(way.x * aim.x + way.y * aim.y, way.y * aim.x - way.x * aim.y), right = vec2(down.y, -down.x);
	// as the snow gets heavier or lighter, flakes come and go one by one
	float there = smoothstep(0.0, 0.006, density - h.x * 0.994);
	vec2 spot = middle;
	if (there > 0.0) spot += right * corner.x * r * (1.0 + unsharp) + down * corner.y * (reach + r * unsharp);
	gl_Position = qt_Matrix * vec4(spot, 0.0, 1.0);

	// It rolls over, slowly and at one rate, as a loose thing in the air does: round in the plane of the screen, and head over heels, so
	// that it is seen from the side in turn. It is a lump, not a disc: from the side it is still more than half as wide.
	float spin = 6.2832 * k.y + (k.z - 0.5) * 1.8 * swung;
	float over = 6.2832 * k.w + (0.35 + 1.1 * m.w) * swung;
	float narrow = sqrt(1.0 - 0.66 * sin(over) * sin(over));
	vec2 cs = vec2(cos(spin), sin(spin));
	place = vec4(corner * vec2(1.0 + unsharp, 1.0 + unsharp * r / reach), cs);
	loose_ = unsharp;
	vec2 sun = vec2(0.45 * right.x + 0.89 * right.y, 0.45 * down.x + 0.89 * down.y);      // away from the light, which is above and to the left
	cast_ = vec4(vec2(sun.x * cs.x + sun.y * cs.y, sun.y * cs.x - sun.x * cs.y) * 0.045, 1.0 / narrow, smear);
	look = vec4(floor(g.w * 7.999), kind, max(0.0, log2(64.0 / (r * grain)) + mix(soft.x, soft.y, fract(k.w * 7.0))), detail);

	// The sky's light, never plain white by day; at night snow is white all the same: any greyer and the big ones pass for stones.
	float sunny = 1.0 - night, tone = fract(g.w * 61.0);
	vec3 lit = mix(color.rgb, vec3(dot(color.rgb, vec3(0.2126, 0.7152, 0.0722))), 0.25) * mix(1.0, 0.84, night);
	// a flake against bright cloud is a shade greyer than it, never a dark speck, and there is less of it to see
	vec3 dull = lit * mix(vec3(1.0), mix(vec3(0.64, 0.67, 0.71), vec3(1.0), 0.64), sunny);
	lit = min(lit * mix(1.0, 1.16, night), vec3(1.0));
	float nearness = layer - 1.0;
	vec3 shade = lit * (0.76 + 0.05 * nearness + (0.16 - 0.02 * nearness) * tone);
	if (layer < 3.5 && sunny * step(tone, 0.4) > 0.0) shade = mix(shade, dull, sunny);
	light = vec4(shade, there * (layer > 3.5 ? 0.95 : 1.2 * mix(1.0, 1.25, sunny)) * (0.78 + 0.22 * fract(g.w * 7.0)));
}
