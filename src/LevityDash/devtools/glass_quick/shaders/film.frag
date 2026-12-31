#version 440
// Morning dew's film: the mist of droplets too small to resolve covers the pane as a matte, milky layer over the ground.
// It is drawn into the card's kept picture beside the frost, so still dew costs nothing per frame while the ground stays.
// The ground is blurred in a 20 px disc (24 taps), lifted a quarter to a third toward the sky's white, with a very fine
// static grain and low-frequency unevenness. `dew` (0..1) is the water on the glass: the film fills in by dew 0.5.
layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;

layout(std140, binding = 0) uniform buf {
	mat4 qt_Matrix;
	float qt_Opacity;
	vec2 viewSize;
	vec4 color;
	float radius;
	float squircle;
	float dew;
	float dewSeed;
};

layout(binding = 1) uniform sampler2D source;

float boxDistance(vec2 f, vec2 half_, float r, float sq) {
	vec2 q = abs(f) - half_ + r;
	vec2 m = max(q, 0.0);
	float rounded = (sq > 0.5 && r < min(half_.x, half_.y)) ? 1.0 : 0.0;
	float outer = rounded > 0.5 ? sqrt(sqrt(m.x * m.x * m.x * m.x + m.y * m.y * m.y * m.y)) : length(m);
	return outer + min(max(q.x, q.y), 0.0) - r;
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

vec3 groundAt(vec2 s) {
	return texture(source, clamp(s / viewSize, 0.0, 1.0)).rgb;
}

void main() {
	vec2 px = qt_TexCoord0 * viewSize;
	float shortSide = min(viewSize.x, viewSize.y);
	if (shortSide <= 0.0 || dew <= 0.0) discard;
	vec2 half_ = viewSize * 0.5;
	vec2 f = px - half_;
	float rad = min(radius, shortSide * 0.5);
	float sq = squircle > 0.5 ? 1.0 : 0.0;
	float sdf = boxDistance(f, half_, sq > 0.5 ? min(rad * 1.25, shortSide * 0.5) : rad, sq);
	float cover = clamp(0.5 - sdf, 0.0, 1.0);
	if (cover <= 0.0) discard;
	float inside = max(-sdf, 0.0);

	float amount = smoothstep(0.0, 0.5, dew);
	vec3 acc = vec3(0.0);
	for (int i = 0; i < 24; i++) {
		float a = float(i) * 2.399963;
		float rr = 20.0 * sqrt((float(i) + 0.5) / 24.0);
		acc += groundAt(px + vec2(cos(a), sin(a)) * rr);
	}
	vec3 white = mix(color.rgb, vec3(1.0), 0.6);
	float patchy = noise2(px / 70.0 + dewSeed * 13.7) * 0.7 + noise2(px / 23.0 + dewSeed) * 0.3;
	float grain = hash21(floor(px * 2.0)) - 0.5;
	float lift = clamp((0.26 + 0.08 * grain) * amount * (0.85 + 0.30 * patchy), 0.0, 0.45);
	vec3 col = mix(acc / 24.0, white, lift);
	float total = amount * smoothstep(0.0, 6.0, inside);
	fragColor = vec4(col, 1.0) * total * cover * qt_Opacity;
}
