#version 440
#extension GL_GOOGLE_include_directive : enable
// Rain over a glass card, drawn every frame: the baked drops (rain_beads.frag) and the running ones, lit and see-through. Only the
// drops are drawn; dry glass is left alone. Each is a wide-angle lens showing the ground upside down (technique after MetalForge's
// Rain Glass demo; our own code).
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
	float rain;
	float rainTime;
	float rainScale;
	float rainQuality;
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

// The body: an egg, heavy end down, a little longer the bigger it is; it leans into a jog but does not bend.
void drawBody(inout Drop w, vec2 p, Run k) {
	if (k.on < 0.5) return;
	float up = k.y - p.y;
	if (up < -1.6 * k.r || up > 2.2 * k.r || abs(p.x - k.x) > 6.0 * rainScale + 2.0 * k.r) return;
	float v = up / (up < 0.0 ? 1.05 * k.r : bodyLength(k));
	if (v >= 1.1) return;
	float width = k.r * (up < 0.0 ? 1.0 : 1.0 - 0.08 * v);
	surface(w, vec2((p.x - mix(pathX(k, k.y), pathX(k, p.y), 0.35)) / width, -v), width);
}

void main() {
	vec2 p = qt_TexCoord0 * viewSize;
	vec4 baked = texture(beads, qt_TexCoord0);
	Drop w = Drop((baked.rg - 0.5) * 2.6, baked.b * DEEP_SPAN + DEEP_MIN, baked.a * R_SPAN);
	Drop body = Drop(vec2(0.0), DEEP_MIN, 0.0);
	if (rainQuality >= 1.0) {
		float I = clamp(rain, 0.0, 1.0);
		float heavy = smoothstep(0.45, 1.0, I);
		float a = floor(p.x / (RUN_A.x * rainScale));
		float b = floor(p.x / (RUN_B.x * rainScale));
		for (int d = -1; d <= 1; d++) {
			drawBody(body, p, runA(a + float(d), I, heavy));
			if (rainQuality >= 2.0) drawBody(body, p, runB(b + float(d), I, heavy));
		}
	}
	// a runner swallows any bead smaller than itself; a bigger drop it touches joins it
	if (body.deep > w.deep || (body.deep > -0.5 && body.r > w.r)) w = body;
	float mask = clamp(w.deep + 0.5, 0.0, 1.0);   // one px of antialiasing, whatever the size
	if (mask <= 0.0) discard;

	vec2 half_ = viewSize * 0.5;
	vec2 f = p - half_;
	float shortSide = min(viewSize.x, viewSize.y);
	float rad = min(radius, shortSide * 0.5);
	float sq = squircle > 0.5 ? 1.0 : 0.0;
	float sdf = boxDistance(f, half_, sq > 0.5 ? min(rad * 1.25, shortSide * 0.5) : rad, sq);
	mask *= clamp(-sdf / 6.0, 0.0, 1.0);          // dry at the very rim, where the bevel does the work
	if (mask <= 0.0) discard;

	vec2 l = length(light) > 1e-6 ? normalize(light) : vec2(0.0, -1.0);
	vec2 n = w.n;
	float t = length(n);
	vec2 shift = -n * 0.30 * shortSide * (0.35 + 0.65 * t * t);
	float dark = smoothstep(0.62, 1.0, t) * (0.42 - 0.22 * n.y) + 0.10 * smoothstep(0.1, -0.9, n.y);   // the top looks at the ground: darker
	float gathered = smoothstep(0.25, 0.85, dot(n, -l)) * (1.0 - smoothstep(0.80, 1.0, t));            // light focused on the far side
	vec2 g = n - l * 0.50;
	float glint = exp(-dot(g, g) * 38.0) * smoothstep(1.2, 3.0, w.r);
	float lit = clamp(0.30 * gathered + 0.75 * glint, 0.0, 1.0);

	// the ground through the drop, in the pane's own colours (the same steps as glass.frag)
	vec2 s = half_ + f / max(0.25, zoom);
	vec3 shown = vec3(groundAt(s + shift * (1.0 + 0.05 * dispersion)).r, groundAt(s + shift).g, groundAt(s + shift * (1.0 - 0.05 * dispersion)).b);
	float grey = dot(shown, LUMA);
	shown = clamp(vec3(grey) + (shown - vec3(grey)) * saturate, 0.0, 1.0);
	shown = mix(shown, tint.rgb, tintAmount * (0.85 + 0.15 * exp(min(sdf, 0.0) / (0.18 * shortSide))));
	float side = dot(f, l) / (0.5 * length(viewSize));
	shown = clamp(shown * (1.0 + 0.10 * side) + 0.04 * max(side, 0.0), 0.0, 1.0);
	shown *= 1.0 - dark;
	shown = mix(shown, mix(color.rgb, vec3(1.0), 0.5), lit * clamp(0.35 + 0.65 * shine, 0.0, 1.0));
	shown = mix(shown, vec3(0.62), haze * (0.16 + 0.10 * clamp(0.5 - f.y / viewSize.y, 0.0, 1.0)));
	fragColor = vec4(clamp(shown, 0.0, 1.0), 1.0) * mask * qt_Opacity;
}
