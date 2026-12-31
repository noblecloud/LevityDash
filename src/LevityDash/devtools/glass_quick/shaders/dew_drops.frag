#version 440
#extension GL_GOOGLE_include_directive : enable
// Dew on a glass card, drawn over the film and pane every frame but reading only the baked beads (dew_beads.frag) and the
// pane's ground: no per-frame search. Each bead is a small lens showing the ground, lit and see-through like the rain's
// resting drops (`rain_drops.frag`). The microscopic beads are mostly a tiny specular glint; bigger beads bend the ground
// more, showing the unblurred ground dark and clear against the film. While the beads are frozen (`dewFreeze`, 0..1) they
// are frosted pearls: opaque white with only a hint of the ground through them. Dry pixels are left transparent so the film
// shows through.
layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;

layout(std140, binding = 0) uniform buf {
	mat4 qt_Matrix;
	float qt_Opacity;
	vec2 viewSize;
	vec2 light;
	vec4 tint;
	vec4 color;
	float radius;
	float squircle;
	float tintAmount;
	float dispersion;
	float saturate;
	float zoom;
	float haze;
	float shine;
	float dew;
	float dewFreeze;
	float dewSun;
	float dewScale;
	float dewSeed;
	float rainScale;    // rain.glsl's helpers mention these; the dew never runs a runner
	float rainTime;
	float rainSeed;
};

layout(binding = 1) uniform sampler2D source;
layout(binding = 2) uniform sampler2D beads;

const vec3 LUMA = vec3(0.2126, 0.7152, 0.0722);

#include "rain.glsl"

float boxDistance(vec2 f, vec2 half_, float r, float sq) {
	vec2 q = abs(f) - half_ + r;
	vec2 m = max(q, 0.0);
	float rounded = (sq > 0.5 && r < min(half_.x, half_.y)) ? 1.0 : 0.0;
	float outer = rounded > 0.5 ? sqrt(sqrt(m.x * m.x * m.x * m.x + m.y * m.y * m.y * m.y)) : length(m);
	return outer + min(max(q.x, q.y), 0.0) - r;
}

vec3 groundAt(vec2 s) {
	return texture(source, clamp(s / viewSize, 0.0, 1.0)).rgb;
}

void main() {
	vec2 p = qt_TexCoord0 * viewSize;
	vec4 baked = texture(beads, qt_TexCoord0);
	Drop w = Drop((baked.rg - 0.5) * 2.6, baked.b * DEEP_SPAN + DEEP_MIN, baked.a * R_SPAN);
	float mask = clamp(w.deep + 0.5, 0.0, 1.0);   // one px of antialiasing, whatever the size
	// Dry pixels are not discarded: they are written with zero alpha, so the film in the card's kept picture shows
	// everywhere between the beads.

	vec2 half_ = viewSize * 0.5;
	vec2 f = p - half_;
	float shortSide = min(viewSize.x, viewSize.y);
	float rad = min(radius, shortSide * 0.5);
	float sq = squircle > 0.5 ? 1.0 : 0.0;
	float sdf = boxDistance(f, half_, sq > 0.5 ? min(rad * 1.25, shortSide * 0.5) : rad, sq);
	mask *= clamp(-sdf / 6.0, 0.0, 1.0);          // dry at the very rim, where the bevel does the work

	vec2 l = length(light) > 1e-6 ? normalize(light) : vec2(0.0, -1.0);
	vec2 n = w.n;
	float t = length(n);
	// 0 for the microscopic mist, 1 for the growing and coalesced beads
	float sizeMix = smoothstep(0.7, 2.4, w.r);
	// a thick bead is a stronger lens; a frozen one is mostly surface, so it bends the ground less. The shift follows the
	// bead's own size, so microscopic droplets show the ground behind them almost undistorted.
	float bendLen = min(shortSide * 0.28, w.r * 1.9);
	vec2 shift = -n * bendLen * (0.35 + 0.65 * t) * (1.0 - 0.75 * dewFreeze);
	float dark = (smoothstep(0.62, 1.0, t) * (0.42 - 0.22 * n.y) + 0.10 * smoothstep(0.1, -0.9, n.y)) * (0.30 + 0.70 * sizeMix);
	// a microscopic droplet still has a faint dark rim that makes it read on a bright pane
	dark += smoothstep(0.70, 1.0, t) * 0.14 * (1.0 - sizeMix);
	float gathered = smoothstep(0.25, 0.85, dot(n, -l)) * (1.0 - smoothstep(0.80, 1.0, t)) * (0.55 + 0.45 * sizeMix);   // light focused on the far side
	vec2 g = n - l * 0.50;
	// every droplet, mist included, catches a specular glint; bright mornings make the glints stronger
	float glint = exp(-dot(g, g) * mix(26.0, 38.0, sizeMix)) * mix(0.72, 1.0, sizeMix);
	float lit = clamp(0.30 * gathered + 0.80 * glint * mix(0.75, 1.35, clamp(dewSun, 0.0, 1.0)), 0.0, 1.0);

	// the ground through the drop, in the pane's own colours (the same steps as glass.frag)
	vec2 s = half_ + f / max(0.25, zoom);
	vec3 shown = vec3(groundAt(s + shift * (1.0 + 0.05 * dispersion)).r, groundAt(s + shift).g, groundAt(s + shift * (1.0 - 0.05 * dispersion)).b);
	float grey = dot(shown, LUMA);
	shown = clamp(vec3(grey) + (shown - vec3(grey)) * saturate, 0.0, 1.0);
	shown = mix(shown, tint.rgb, tintAmount * (0.85 + 0.15 * exp(min(sdf, 0.0) / (0.18 * shortSide))));
	float side = dot(f, l) / (0.5 * length(viewSize));
	shown = clamp(shown * (1.0 + 0.10 * side) + 0.04 * max(side, 0.0), 0.0, 1.0);
	shown *= 1.0 - dark;
	// the mist's film: a slight cool haze over the ground where the microscopic beads sit
	float veil = (1.0 - sizeMix) * (0.10 + 0.10 * clamp(dew, 0.0, 1.0)) * (1.0 - 0.6 * clamp(dewFreeze, 0.0, 1.0));
	shown = mix(shown, mix(color.rgb, vec3(1.0), 0.55), veil);
	shown = mix(shown, mix(color.rgb, vec3(1.0), 0.5), lit * clamp(0.35 + 0.65 * shine, 0.0, 1.0));
	shown = mix(shown, vec3(0.62), haze * (0.16 + 0.10 * clamp(0.5 - f.y / viewSize.y, 0.0, 1.0)));

	// frozen dew: a bead of ice, not a lens. It keeps a little of the ground, then is mostly an opaque frosted white pearl,
	// the light catching its crown.
	if (dewFreeze > 0.0) {
		float crown = smoothstep(0.15, 0.95, -n.y);                                   // toward the top of the bead
		vec3 frostWhite = mix(color.rgb, vec3(1.0), 0.78);
		vec3 pearl = mix(vec3(0.72, 0.80, 0.90), frostWhite, 0.42 + 0.46 * crown);
		pearl = mix(pearl, vec3(0.95, 0.97, 1.0), 0.28 * (1.0 - sizeMix));            // the frozen mist is white granular frost
		pearl += lit * 0.25;
		shown = mix(shown, pearl, clamp(dewFreeze, 0.0, 1.0) * mix(0.90, 0.84, sizeMix));
	}
	fragColor = vec4(clamp(shown, 0.0, 1.0), 1.0) * mask * qt_Opacity;
}
