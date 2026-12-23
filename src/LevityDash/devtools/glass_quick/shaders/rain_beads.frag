#version 440
#extension GL_GOOGLE_include_directive : enable
// The drops that sit still on a rainy pane, baked a few times a second into a texture: where on its drop each pixel is (rg), how
// far in from the edge (b) and the drop's size (a). rain_drops.frag lights them. See rain.glsl.
layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;

layout(std140, binding = 0) uniform buf {
	mat4 qt_Matrix;
	float qt_Opacity;
	vec2 viewSize;
	float rain;
	float rainTime;
	float rainScale;
	float rainQuality;
	float rainSeed;
};

#include "rain.glsl"

// A resting drop: never quite round.
void restingDrop(inout Drop w, vec2 p, vec2 c, float r, float h, float sag) {
	vec2 d = p - c;
	float near = 1.2 * r - DEEP_MIN;
	if (dot(d, d) > near * near) return;
	vec2 u = d / max(length(d), 1e-4);
	float a = h * 6.2832;
	float lumps = (u.x * u.x - u.y * u.y) * cos(a) + 2.0 * u.x * u.y * sin(a);
	float three = u.x * (u.x * u.x - 3.0 * u.y * u.y);
	float uneven = smoothstep(1.5, 5.0, r);
	float rr = r * (1.0 + uneven * (0.10 * lumps + 0.06 * three * cos(a * 3.0) + sag * 0.10 * u.y));
	surface(w, d / rr, rr);
}

// The beads a runner shed.
void shed(inout Drop w, vec2 p, Run k) {
	float up = k.y - p.y;                                     // how far behind the head
	if (up < 0.0 || up > k.len || abs(p.x - k.x) > 6.0 * rainScale + 2.0 * k.r) return;
	float body = bodyLength(k);
	// beads it shed: fixed to the glass, uneven, drying from the oldest
	float step_ = 8.5 * rainScale;
	float seg = floor(p.y / step_);
	float h = hash21(vec2(seg, k.id + 4.0));
	float h2 = hash21(vec2(seg, k.id + 8.0));
	float yb = (seg + 0.35 + 0.3 * h2) * step_;
	float behind = k.y - yb - body * 0.9;
	float dry = 1.0 - behind / (k.len - body);
	if (h < 0.78 && behind > 0.0 && dry > 0.0) {
		float rb = min(k.r * (0.20 + 0.45 * h2 * h2) * sqrt(dry), 0.40 * step_);
		restingDrop(w, p, vec2(pathX(k, yb) + (h / 0.78 - 0.5) * 0.8 * k.r, yb), rb, h2, 0.0);
	}
}

bool swept(vec2 c, float r, Run k) {
	if (k.on < 0.5) return false;
	float up = k.y - c.y;
	return up > -k.r && up < k.len * 0.85 && abs(c.x - pathX(k, c.y)) < k.r + r;
}

// Asked about a drop's centre, so a runner takes the whole drop and never slices it.
bool wiped(vec2 c, float r, float I, float heavy) {
	if (rainQuality < 1.0) return false;
	float a = floor(c.x / (RUN_A.x * rainScale));
	float b = floor(c.x / (RUN_B.x * rainScale));
	for (int d = -1; d <= 1; d++) {
		if (swept(c, r, runA(a + float(d), I, heavy))) return true;
		if (rainQuality >= 2.0 && swept(c, r, runB(b + float(d), I, heavy))) return true;
	}
	return false;
}

// One resting drop to a cell, some cells empty. It lands at once, sits, and dries.
void resting(inout Drop w, vec2 p, float cell, float density, float seed, float rMin, float rMax, float I, float heavy) {
	float row = floor(p.y / cell);
	vec2 q = vec2(p.x + hash21(vec2(row, seed)) * cell, p.y);   // rows slide against each other: no grid
	vec2 g = vec2(floor(q.x / cell), row);
	float life = 16.0 + 22.0 * hash21(g + seed + 1.7);
	float tt = rainTime / life + hash21(g + seed + 3.1);
	float cyc = floor(tt);
	float ph = tt - cyc;
	vec2 key = g + seed + cyc * 1.37;
	if (hash21(key) > density) return;
	float size = hash21(key + 11.0);
	float r = mix(rMin, rMax, size * size * size) * rainScale;
	r = min(r, 0.44 * cell) * smoothstep(0.0, 0.012, ph) * sqrt(clamp((1.0 - ph) / 0.35, 0.0, 1.0));
	float m = 1.12 * r / cell;
	vec2 at = mix(vec2(m), vec2(1.0 - m), vec2(hash21(key + 5.0), hash21(key + 8.0)));
	vec2 c = (g + at) * cell + (p - q);
	vec2 d = p - c;
	float near = 1.2 * r - DEEP_MIN;
	if (r < 0.35 || dot(d, d) > near * near) return;
	if (wiped(c, r, I, heavy)) return;
	restingDrop(w, p, c, r, hash21(key + 14.0), 1.0);
}

void main() {
	vec2 p = qt_TexCoord0 * viewSize;
	Drop w = Drop(vec2(0.0), DEEP_MIN, 0.0);
	float I = clamp(rain, 0.0, 1.0);
	float heavy = smoothstep(0.45, 1.0, I);
	float rs = max(rainScale, 0.25);
	if (rainQuality >= 1.0) {
		float a = floor(p.x / (RUN_A.x * rainScale));
		float b = floor(p.x / (RUN_B.x * rainScale));
		for (int d = -1; d <= 1; d++) {
			Run k = runA(a + float(d), I, heavy);
			if (k.on > 0.5) shed(w, p, k);
			if (rainQuality >= 2.0) {
				k = runB(b + float(d), I, heavy);
				if (k.on > 0.5) shed(w, p, k);
			}
		}
	}
	resting(w, p, 13.0 * rs, 0.20 + 0.50 * I, rainSeed + 200.0, 1.0, 5.0, I, heavy);
	if (rainQuality >= 1.0) resting(w, p, 29.0 * rs, 0.10 + 0.45 * I, rainSeed + 300.0, 2.2, 7.0 + 5.0 * heavy, I, heavy);
	if (rainQuality >= 2.0) resting(w, p, 6.0 * rs, 0.18 + 0.42 * I, rainSeed + 400.0, 0.5, 1.7, I, heavy);
	fragColor = vec4(clamp(w.n / 2.6 + 0.5, 0.0, 1.0), clamp((w.deep - DEEP_MIN) / DEEP_SPAN, 0.0, 1.0), clamp(w.r / R_SPAN, 0.0, 1.0));
}
