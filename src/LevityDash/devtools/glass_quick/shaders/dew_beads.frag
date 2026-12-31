#version 440
#extension GL_GOOGLE_include_directive : enable
// Morning dew on a glass card: the beads on the film (`film.frag`). Four layers of packed beads in fixed logical px — micro,
// fine, medium and large — cover first and coarsen later; a bead can sit anywhere in its cell and the 3 x 3 neighbours are
// checked. It is baked into a texture (ShaderEffectSource, live: false) rebuilt when the amount, sun, light, scale or seed
// changes. Where on its bead each pixel is (rg), how far in from its edge (b) and its size (a). dew_drops.frag lights them.
// The bead shapes are rain.glsl's, from the rain's resting drops.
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

// One layer of packed beads, in fixed logical px (never scaled by the card): a cell grid where a bead may sit anywhere
// in its cell, so the 3 x 3 neighbouring cells are checked; 9 checks per layer per pixel, only while baking. Some cells
// are empty (density). Beads in touching cells overlap and `surface` keeps the deeper one, so neighbours read as merged.
void packed(inout Drop w, vec2 p, float cell, float density, float seed, float rMin, float rMax) {
	vec2 g0 = floor(p / cell);
	for (int j = -1; j <= 1; j++) for (int i = -1; i <= 1; i++) {
		vec2 g = g0 + vec2(i, j);
		if (hash21(g + seed) >= density) continue;
		float s = hash21(g + seed + 11.0);
		float r = mix(rMin, rMax, s);
		vec2 c = (g + vec2(hash21(g + seed + 5.0), hash21(g + seed + 8.0))) * cell;
		bead(w, p, c, r, hash21(g + seed + 21.0), hash21(g + seed + 31.0));
	}
}

void main() {
	vec2 p = qt_TexCoord0 * viewSize;
	vec2 l = length(light) > 1e-6 ? normalize(light) : vec2(0.0, -1.0);
	float sunny = clamp(0.5 + 0.5 * dot(p - viewSize * 0.5, l) / max(0.5 * length(viewSize), 1.0), 0.0, 1.0);
	// the sunny side has lost much of its water, the shaded side keeps a little more
	float local = clamp(dew - dewSun * 0.78 * pow(sunny, 1.6), 0.0, 1.0);
	Drop w = Drop(vec2(0.0), DEEP_MIN, 0.0);
	if (local > 0.008) {
		float c = smoothstep(0.0, 0.45, local);    // cover first: micro and fine beads fill in
		float k = smoothstep(0.25, 1.0, local);    // then coarsen: medium and large drops grow
		packed(w, p, 2.4, 0.75 * c, dewSeed + 400.0, 0.50, 0.95);
		packed(w, p, 4.6, 0.62 * c, dewSeed + 500.0, 0.80, 1.90);
		packed(w, p, 9.0, 0.45 * k, dewSeed + 600.0, 1.30, 1.3 + 2.1 * k);
		packed(w, p, 24.0, 0.40 * k, dewSeed + 700.0, 2.20, 2.2 + 3.2 * k);
	}
	fragColor = vec4(clamp(w.n / 2.6 + 0.5, 0.0, 1.0), clamp((w.deep - DEEP_MIN) / DEEP_SPAN, 0.0, 1.0), clamp(w.r / R_SPAN, 0.0, 1.0));
}
