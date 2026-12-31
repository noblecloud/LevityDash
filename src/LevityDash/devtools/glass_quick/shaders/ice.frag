#version 440
// Window frost over a glass card: a full matte crystalline cover that grows in from the card's edges and corners until the
// whole pane is frosted over. The feathery plumes themselves were grown once (make_frost.py) into edge and corner strips; the
// dense fine-grain texture and sparkle come from a tiled grain sheet, and the growth is measured from the card's own border so
// no card stretches it. `ice` (0..1) is how far the growth has got. Ice scatters light: what is seen through it is the ground
// blurred and lifted toward the sky's white, thicker ice whiter, thin tips at the growing front clear. It is drawn into the
// card's cached picture, so still frost costs nothing per frame.
layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;

layout(std140, binding = 0) uniform buf {
	mat4 qt_Matrix;
	float qt_Opacity;
	vec2 viewSize;
	vec2 light;
	vec4 color;
	float radius;
	float squircle;
	float ice;
	float iceScale;
	float iceSeed;
	float iceSun;     // 0..1 the sun on the pane: the frost retreats from the side facing it first
};

layout(binding = 1) uniform sampler2D source;
layout(binding = 2) uniform sampler2D edgeMap;
layout(binding = 3) uniform sampler2D cornerMap;
layout(binding = 4) uniform sampler2D grainMap;

const vec3 LUMA = vec3(0.2126, 0.7152, 0.0722);
const vec2 EDGE_SIZE = vec2(2048.0, 512.0);   // texels, as make_frost.py wrote them
const float CORNER_SIZE = 1024.0;
const float TEXEL = 0.42;                     // logical px a texel covers at iceScale 1

float boxDistance(vec2 f, vec2 half_, float r, float sq) {
	vec2 q = abs(f) - half_ + r;
	vec2 m = max(q, 0.0);
	float rounded = (sq > 0.5 && r < min(half_.x, half_.y)) ? 1.0 : 0.0;
	float outer = rounded > 0.5 ? sqrt(sqrt(m.x * m.x * m.x * m.x + m.y * m.y * m.y * m.y)) : length(m);
	return outer + min(max(q.x, q.y), 0.0) - r;
}

float hash11(float p) {
	p = fract(p * 0.1031);
	p *= p + 33.33;
	return fract(p * (p + p));
}

float hash21(vec2 p) {
	vec3 q = fract(vec3(p.xyx) * vec3(0.1031, 0.1030, 0.0973));
	q += dot(q, q.yzx + 33.33);
	return fract((q.x + q.y) * q.z);
}

float noise2(vec2 p) {
	vec2 i = floor(p);
	vec2 f = p - i;
	f = f * f * (3.0 - 2.0 * f);
	return mix(mix(hash21(i), hash21(i + vec2(1.0, 0.0)), f.x), mix(hash21(i + vec2(0.0, 1.0)), hash21(i + 1.0), f.x), f.y);
}

// One reading of the ice: x how thick it is here now, y which way it faces, z when it came.
vec3 grown(vec3 t, float late, float reach) {
	// young ice is thin: a frond fades out toward its growing tips, its veins reaching further than the film between them
	float age = reach - t.r - late + 0.22 * t.g - 0.06;
	return vec3(t.g * smoothstep(0.0, 0.34, age), t.b, t.r + late);
}

// The ice that came first has the glass; what comes later stops at it, so growth from two sides meets and never overlaps.
vec3 first(vec3 a, vec3 b) {
	return (b.x > 0.012 && (a.x <= 0.012 || b.z < a.z)) ? b : a;
}

// One edge's strip: `along` the edge and `inward` from it, in logical px.
vec3 fromEdge(float along, float len, float inward, float side, float late, float reach) {
	float k = TEXEL * iceScale;
	// each edge starts a little earlier or later, so no one side's plumes always claim the whole pane
	late += (hash11(iceSeed * 11.3 + side * 4.1) - 0.5) * 0.14;
	// a stretch of the strip as long as the edge, from anywhere it fits
	float u = (along / k + hash11(iceSeed * 7.13 + side * 3.7) * max(EDGE_SIZE.x - len / k, 0.0)) / EDGE_SIZE.x;
	u = 1.0 - abs(mod(u, 2.0) - 1.0);      // there and back, so a long edge has no seam
	if (hash11(iceSeed * 3.31 + side * 9.1) > 0.5) u = 1.0 - u;
	float v = inward / k / EDGE_SIZE.y;
	vec3 g = grown(texture(edgeMap, vec2(u, clamp(v, 0.0, 1.0))).rgb, late, reach);
	g.x *= 1.0 - smoothstep(0.9, 1.0, v);
	return g;
}

vec3 fromCorner(vec2 d, float corner, float late, float reach) {
	d /= TEXEL * iceScale * CORNER_SIZE;   // the fan starts in the very corner; a rounded card just has its root cut off
	if (hash11(iceSeed * 5.77 + corner * 2.3) > 0.5) d = d.yx;
	vec3 g = grown(texture(cornerMap, clamp(d, 0.0, 1.0)).rgb, late + (hash11(iceSeed * 2.9 + corner * 5.1) - 0.35) * 0.35, reach);   // some corners freeze first, others are taken by the edges
	g.x *= (1.0 - smoothstep(0.85, 1.0, max(d.x, d.y)));
	return g;
}

vec3 groundAt(vec2 s) {
	return texture(source, clamp(s / viewSize, 0.0, 1.0)).rgb;
}

vec3 scattered(vec2 s, float r) {
	vec3 acc = groundAt(s) * 0.2;
	for (int i = 0; i < 8; i++) {
		float a = float(i) * 0.7853982;
		float rr = (mod(float(i), 2.0) < 0.5) ? r : 2.2 * r;
		acc += groundAt(s + vec2(cos(a), sin(a)) * rr) * 0.1;
	}
	return acc;
}

void main() {
	vec2 px = qt_TexCoord0 * viewSize;
	vec2 half_ = viewSize * 0.5;
	vec2 f = px - half_;
	float shortSide = min(viewSize.x, viewSize.y);
	if (shortSide <= 0.0 || ice <= 0.0) discard;
	float rad = min(radius, shortSide * 0.5);
	float sq = squircle > 0.5 ? 1.0 : 0.0;
	float sdf = boxDistance(f, half_, sq > 0.5 ? min(rad * 1.25, shortSide * 0.5) : rad, sq);
	float cover = clamp(0.5 - sdf, 0.0, 1.0);
	if (cover <= 0.0) discard;
	float inside = max(-sdf, 0.0);
	float rdist = clamp(inside / (0.5 * shortSide), 0.0, 1.5);   // 0 at the border .. 1 at the middle of the short side

	// Frost is patchy: some stretches get it late. The further in, the later, so the growth spreads in from the whole border.
	float patchy = noise2(px / (62.0 * iceScale) + iceSeed * 13.7);
	float deep = max(inside / shortSide - 0.05, 0.0);
	float middle = 1.0 - smoothstep(0.30, 0.75, length(f / half_));
	float late = (patchy - 0.42) * 0.50 + deep * (0.42 + 1.55 * deep) + 0.14 * middle;
	vec2 l = length(light) > 1e-6 ? normalize(light) : vec2(0.0, -1.0);
	float side = dot(f, l) / (0.5 * length(viewSize));
	// A sunny morning takes the frost from the side facing the sun first: on that edge the same `ice` has less to show.
	late += iceSun * (0.55 * clamp(0.5 + 0.5 * side, 0.0, 1.0) - 0.10);
	float reach = ice * 1.35 - 0.02;

	vec3 g = fromEdge(px.x, viewSize.x, px.y, 0.0, late, reach);
	g = first(g, fromEdge(px.x, viewSize.x, viewSize.y - px.y, 1.0, late, reach));
	g = first(g, fromEdge(px.y, viewSize.y, px.x, 2.0, late, reach));
	g = first(g, fromEdge(px.y, viewSize.y, viewSize.x - px.x, 3.0, late, reach));
	g = first(g, fromCorner(px, 0.0, late, reach));
	g = first(g, fromCorner(vec2(viewSize.x - px.x, px.y), 1.0, late, reach));
	g = first(g, fromCorner(vec2(px.x, viewSize.y - px.y), 2.0, late, reach));
	g = first(g, fromCorner(viewSize - px, 3.0, late, reach));
	float thick = g.x;

	// the dense fine crystal texture, two scales of the tiled grain sheet (blended so the tile never reads as a grid)
	vec3 grain = texture(grainMap, px / (210.0 * iceScale) + vec2(iceSeed * 0.137, iceSeed * 0.291)).rgb;
	vec3 grainB = texture(grainMap, px / (91.0 * iceScale) + vec2(iceSeed * 0.517, iceSeed * 0.073)).rgb;
	float fineGrain = grain.r * 0.62 + grainB.r * 0.38;
	float mottle = grainB.g;

	// the matte sheet: fills in from the whole border as `ice` rises, the feathery thickness pushing its front ahead of the gaps
	float fill = smoothstep(0.0, 0.24, reach - 0.86 * rdist - (patchy - 0.42) * 0.20 + 0.30 * (thick - 0.35));
	// the long plumes make the feathery front; under a full frosting they give way to the dense grain
	float front = fill * (1.0 - smoothstep(0.30, 0.82, fill));
	float veins = thick * front;
	float body = fill * (0.50 + 0.50 * fineGrain) * (0.82 + 0.18 * mottle);
	// the veins stand a little thicker than the film between them
	float frost = clamp(max(veins * (0.85 + 0.15 * fineGrain), body), 0.0, 1.0);

	vec2 slope = vec2(dFdx(veins), dFdy(veins));
	vec3 behind = scattered(px - slope * 9.0, 1.5 + 5.0 * frost);
	vec3 white = mix(color.rgb, vec3(1.0), 0.78);   // ice is white first: under a low sun the full colour of its light turned it to copper
	float relief = clamp(dot(slope, -l) * 1.6, -0.25, 0.35);        // the side of a vein facing the light catches it
	float lift = clamp(0.22 + 0.52 * frost + 0.08 * side + relief + 0.32 * (fineGrain - 0.5) + 0.18 * (mottle - 0.5), 0.0, 1.0);
	vec3 col = mix(behind, white, lift);
	// now and then a crystal face throws the light straight back: the mapped faces of the plumes and the tiled facets
	float turn = atan(l.y, l.x) / 6.2831853;
	float glint = pow(0.5 + 0.5 * cos(6.2831853 * (g.y - turn)), 40.0) * smoothstep(0.20, 0.75, veins) * step(0.72, noise2(px / (3.0 * iceScale) + 7.0));
	float facets = grain.b * (0.45 + 0.55 * grainB.b);
	float sparkle = smoothstep(0.30, 0.88, facets) * smoothstep(0.12, 0.65, frost) * (0.35 + 0.65 * clamp(0.5 + 0.5 * side, 0.0, 1.0));
	col = mix(col, vec3(1.0), clamp(glint * 0.75 + sparkle * 0.70, 0.0, 0.94));

	// the matte cover is translucent white: a little ground still shows through its grain, thicker ice whiter
	float alpha = clamp(1.42 * frost * (0.62 + 0.38 * fineGrain) / (0.55 + frost), 0.0, 0.90);
	// the thick granular rime lies along the border, wider the heavier the frost
	float grainN = noise2(px / (1.6 * iceScale) + iceSeed);
	float rim = exp(-inside / ((2.4 + 13.0 * ice * patchy) * iceScale)) * smoothstep(0.02, 0.28, ice) * (0.55 + 0.45 * grainN);
	// and at the very last, a thin veil settles into any gaps left in the middle
	float veil = smoothstep(0.80, 1.0, ice) * (0.06 + 0.10 * fineGrain);
	// the rim and the veil lie under the fronds
	float under = 1.0 - (1.0 - rim * 0.80) * (1.0 - veil);
	vec3 underColor = mix(mix(behind, white, 0.40), white, rim);
	float total = alpha + under * (1.0 - alpha);
	if (total <= 0.001) discard;
	col = (col * alpha + underColor * under * (1.0 - alpha)) / total;
	fragColor = vec4(clamp(col, 0.0, 1.0) * total, total) * cover * qt_Opacity;
}
