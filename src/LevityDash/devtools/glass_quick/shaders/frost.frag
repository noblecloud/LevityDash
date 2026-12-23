#version 440
// Borosilicate QML GPU path: frost glass over a backdrop texture (ShaderEffectSource).
// Mirrors the frost branch of model.render / gpu.py's FROST shader, in logical pixels.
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
	float blur;
	float depth;
	float bend;
	float dispersion;
	float middleDispersion;
	float saturate;
	float zoom;
	float haze;
	float shine;
	float fill;
	float vibrancy;
	float edgeBleed;
	float blurRim;
	float blurFalloff;
};

layout(binding = 1) uniform sampler2D source;

const vec3 LUMA = vec3(0.2126, 0.7152, 0.0722);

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

vec3 vibrant(vec3 c, float v) {
	if (v <= 0.0) return c;
	float y = dot(c, LUMA);
	vec3 chroma = c - vec3(y);
	float y2 = mix(y, smoothstep(0.0, 1.0, y), 0.5 * v);
	return clamp(vec3(y2) + chroma * (1.0 + 1.2 * v), 0.0, 1.0);
}

// A 25-tap disc blur approximating a Gaussian of standard deviation sigma (logical px): one centre tap and three
// rings of eight taps at 0.85, 1.65 and 2.7 sigma, rotated against each other.
vec3 blurDisc(vec2 s, float sigma) {
	if (sigma < 0.5) return groundAt(s);
	vec3 acc = groundAt(s) * 0.118;
	float wsum = 0.118;
	for (int k = 0; k < 3; k++) {
		float rr = ((k == 0) ? 0.85 : (k == 1) ? 1.65 : 2.7) * sigma;
		float w = (k == 0) ? 0.0531 : ((k == 1) ? 0.0473 : 0.0097);
		float turn = (k == 0) ? 0.0 : ((k == 1) ? 0.3926991 : 0.7853982);
		for (int i = 0; i < 8; i++) {
			float a = float(i) * 0.7853982 + turn;
			acc += groundAt(s + vec2(cos(a), sin(a)) * rr) * w;
			wsum += w;
		}
	}
	return acc / wsum;
}

void main() {
	vec2 px = qt_TexCoord0 * viewSize;
	vec2 half_ = viewSize * 0.5;
	vec2 f = px - half_;
	float shortSide = min(viewSize.x, viewSize.y);
	if (shortSide <= 0.0) discard;
	float rad = min(radius, shortSide * 0.5);
	float sq = squircle > 0.5 ? 1.0 : 0.0;
	float sharpRad = (sq > 0.5) ? min(rad * 1.25, shortSide * 0.5) : rad;
	float sdf = boxDistance(f, half_, sharpRad, sq);
	float cover = clamp(0.5 - sdf, 0.0, 1.0);
	if (cover <= 0.0) discard;

	float rimW = exp(min(sdf, 0.0) / max(1.0, blurFalloff * shortSide));
	// The CPU's frost blur is three box passes of radius max(1, blur * short side): a Gaussian of sigma sqrt(r (r + 1)).
	float r = max(1.0, floor(blur * shortSide));
	float sigma = sqrt(r * (r + 1.0)) + 0.35 * blurRim * 0.1 * shortSide * rimW;
	vec3 blurred = vibrant(blurDisc(px, sigma), vibrancy);
	vec3 outc = mix(blurred, tint.rgb, tintAmount);
	outc = 1.12 * (outc - 0.5) + 0.53;
	float inside = -min(sdf, 0.0);
	float rim = exp(-inside / (0.008 * shortSide));
	float top = clamp(0.5 - f.y / viewSize.y, 0.0, 1.0);
	outc += rim * (0.18 + 0.30 * top) * shine;
	fragColor = vec4(clamp(outc, 0.0, 1.0) * cover, cover) * qt_Opacity;
}
