#version 440
#extension GL_GOOGLE_include_directive : enable
// Morning dew on a glass card: fine beads that sit still, baked into a texture (ShaderEffectSource, live: false) that is
// only rebuilt when the amount or the sun changes. Where on its bead each pixel is (rg), how far in from its edge (b) and
// its size (a). dew_drops.frag lights them. The bead shapes are rain.glsl's, from the rain's resting drops.
//
// `dew` (0..1) is how much water the model says has condensed: more and the beads are larger and more numerous, each
// appearing from nothing and growing. `dewSun` (0..1) is the sun on them: the side facing it dries first, so the
// beads shrink and thin out from the sunny edge rather than the whole picture fading.
layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;

layout(std140, binding = 0) uniform buf {
	mat4 qt_Matrix;
	float qt_Opacity;
	vec2 viewSize;
	vec2 light;
	float dew;
	float dewSun;
	float dewScale;
	float dewSeed;
	float rainScale;    // rain.glsl's helpers mention these; the dew never runs a runner
	float rainTime;
	float rainSeed;
};

#include "rain.glsl"

// A resting bead: never quite round, and the bigger ones sag a little as if about to run.
void bead(inout Drop w, vec2 p, vec2 c, float r, float h, float sag) {
	vec2 d = p - c;
	float near = 1.2 * r - DEEP_MIN;
	if (dot(d, d) > near * near) return;
	vec2 u = d / max(length(d), 1e-4);
	float a = h * 6.2832;
	float lumps = (u.x * u.x - u.y * u.y) * cos(a) + 2.0 * u.x * u.y * sin(a);
	float uneven = smoothstep(0.8, 4.0, r);
	float rr = r * (1.0 + uneven * (0.09 * lumps + sag * 0.12 * u.y));
	surface(w, d / rr, rr);
}

// One layer of beads: a cell grid with its rows slid against each other, so no grid shows. Some cells are empty (density),
// sizes follow a power law (a few fat among many fine). Beads in touching cells overlap and `surface` keeps the deeper
// one, so neighbours read as merged drops.
void layer(inout Drop w, vec2 p, float cell, float density, float seed, float rMin, float rMax, float grow) {
	float row = floor(p.y / cell);
	vec2 q = vec2(p.x + hash21(vec2(row, seed)) * cell, p.y);
	vec2 g = vec2(floor(q.x / cell), row);
	if (hash21(g + seed) > density) return;
	float size = hash21(g + seed + 11.0);
	float r = mix(rMin, rMax, size * size) * grow;
	r = min(r, 0.46 * cell);
	if (r < 0.35) return;
	float m = 1.10 * r / cell;
	vec2 at = mix(vec2(m), vec2(1.0 - m), vec2(hash21(g + seed + 5.0), hash21(g + seed + 8.0)));
	vec2 c = (g + at) * cell + (p - q);
	vec2 d = p - c;
	float near = 1.2 * r - DEEP_MIN;
	if (dot(d, d) > near * near) return;
	bead(w, p, c, r, hash21(g + seed + 14.0), 0.25 + 0.35 * smoothstep(0.75, 1.0, size));
}

void main() {
	vec2 p = qt_TexCoord0 * viewSize;
	vec2 l = length(light) > 1e-6 ? normalize(light) : vec2(0.0, -1.0);
	float side = dot(p - viewSize * 0.5, l) / max(0.5 * length(viewSize), 1.0);
	float sunny = clamp(0.5 + 0.5 * side, 0.0, 1.0);
	// the sunny side has lost up to ~0.4 of the water, the shaded side keeps a little more
	float local = clamp(dew - dewSun * 0.55 * (sunny - 0.25), 0.0, 1.0);
	Drop w = Drop(vec2(0.0), DEEP_MIN, 0.0);
	if (local > 0.012) {
		float rs = max(dewScale, 0.25);
		float grow = 0.35 + 0.65 * local;
		layer(w, p, 8.0 * rs, 0.10 + 0.52 * local, dewSeed + 500.0, 0.7, 2.2, grow);
		layer(w, p, 15.0 * rs, 0.04 + 0.40 * local, dewSeed + 600.0, 1.4, 3.8, grow);
		layer(w, p, 27.0 * rs, 0.02 + 0.24 * local, dewSeed + 700.0, 2.4, 5.6, grow);
	}
	fragColor = vec4(clamp(w.n / 2.6 + 0.5, 0.0, 1.0), clamp((w.deep - DEEP_MIN) / DEEP_SPAN, 0.0, 1.0), clamp(w.r / R_SPAN, 0.0, 1.0));
}
