#version 440
#extension GL_GOOGLE_include_directive : enable
// Morning dew on a glass card: a dense mist of microscopic beads covers the whole pane, with growing medium beads and a few
// coalesced large drops on top. It is baked into a texture (ShaderEffectSource, live: false) that is only rebuilt when the
// amount or the sun changes. Where on its bead each pixel is (rg), how far in from its edge (b) and its size (a). dew_drops.frag
// lights them. The bead shapes are rain.glsl's, from the rain's resting drops.
//
// `dew` (0..1) is how much water the model says has condensed: more and the mist is denser and the beads larger, each appearing
// from nothing and growing. `dewSun` (0..1) is the sun on them: the side facing it dries first, so the mist and beads shrink and
// thin out from the sunny edge rather than the whole picture fading.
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
	cell = max(cell, 1.4);
	float row = floor(p.y / cell);
	vec2 q = vec2(p.x + hash21(vec2(row, seed)) * cell, p.y);
	vec2 g = vec2(floor(q.x / cell), row);
	if (hash21(g + seed) > density) return;
	float size = hash21(g + seed + 11.0);
	float r = mix(rMin, rMax, size * size) * grow;
	r = min(r, 0.46 * cell);
	if (r < 0.30) return;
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
	// the sunny side has lost much of its water, the shaded side keeps a little more
	float local = clamp(dew - dewSun * 0.78 * pow(sunny, 1.6), 0.0, 1.0);
	Drop w = Drop(vec2(0.0), DEEP_MIN, 0.0);
	if (local > 0.008) {
		float rs = max(dewScale, 0.25);
		float grow = 0.35 + 0.65 * local;
		// the mist: a dense field of microscopic droplets over the whole pane, nearly full at a strong dew
		float mist = smoothstep(0.0, 0.72, local);
		layer(w, p, 2.6 * rs, 0.04 + 0.94 * mist, dewSeed + 400.0, 0.34, 1.05, grow);
		// fine beads that grow out of the mist
		layer(w, p, 5.2 * rs, 0.05 + 0.76 * local, dewSeed + 500.0, 0.65, 1.9, grow);
		// medium beads
		layer(w, p, 11.0 * rs, 0.05 + 0.56 * local, dewSeed + 600.0, 1.2, 3.3, grow);
		// a few coalesced large drops
		layer(w, p, 23.0 * rs, 0.03 + 0.34 * local, dewSeed + 700.0, 2.2, 5.2, grow);
		layer(w, p, 40.0 * rs, 0.01 + 0.18 * local * local, dewSeed + 800.0, 3.2, 7.0, 0.3 + 0.7 * local);
	}
	fragColor = vec4(clamp(w.n / 2.6 + 0.5, 0.0, 1.0), clamp((w.deep - DEEP_MIN) / DEEP_SPAN, 0.0, 1.0), clamp(w.r / R_SPAN, 0.0, 1.0));
}
