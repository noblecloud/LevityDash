#version 440
// Dry stone digits: a carved solid block, lit from the pictures `rock.py` traced once per number.
// `rock` upper: normal x, normal y, occlusion; lower: albedo tone, depth (1 at the front), coverage.
layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;

layout(std140, binding = 0) uniform buf {
	mat4 qt_Matrix;
	float qt_Opacity;
	vec4 sunDir;         // xyz: direction to the key light; w: strength
	vec4 sunTint;        // rgb: warm key colour; a: unused
	vec4 skyTint;        // rgb: cool sky fill colour; a: strength
	vec4 darkStone;      // rgb: albedo low end #404145
	vec4 lightStone;     // rgb: albedo high end #858078
};
layout(binding = 1) uniform sampler2D ground;
layout(binding = 2) uniform sampler2D rock;

const vec2 FIELD = vec2(2.5, 1.7);
const float DEPTH_MAX = 0.42;   // the depth channel's full scale, in field units (rock.py)

vec3 upper(vec2 uv) { return texture(rock, vec2(uv.x, uv.y * 0.5)).rgb; }
vec3 lower(vec2 uv) { return texture(rock, vec2(uv.x, uv.y * 0.5 + 0.5)).rgb; }

// Soft sun shadow marched over the depth picture: the block's own height stops the key light.
float marchShadow(vec2 uv, float z, vec3 L) {
	float lh = max(length(L.xy), 1e-4);
	vec2 dir = vec2(L.x, -L.y) / lh;              // picture y points down
	float slope = L.z / lh;
	float shadow = 1.0;
	for (int i = 1; i <= 16; i++) {
		float s = 0.32 * pow(float(i) / 16.0, 1.3);
		vec2 at = uv + dir * s / FIELD;
		vec3 low = lower(at);
		float height = (low.g - 1.0) * DEPTH_MAX;
		float gap = (z + slope * s) - height - (0.002 + 0.025 * s);
		float blocked = step(0.5, low.b) * (1.0 - smoothstep(0.0, 0.008, gap));
		shadow = min(shadow, 1.0 - blocked);
	}
	return shadow;
}

void main() {
	vec2 uv = qt_TexCoord0;
	vec3 bg = texture(ground, uv).rgb;
	// Stacked soft shadow under the block, falling away from the upper-left key.
	float under = 0.0;
	under = max(under, lower(uv + vec2(0.002, 0.004)).b);
	under = max(under, lower(uv + vec2(0.005, 0.010)).b * 0.90);
	under = max(under, lower(uv + vec2(0.011, 0.020)).b * 0.68);
	under = max(under, lower(uv + vec2(0.019, 0.034)).b * 0.45);
	bg *= 1.0 - 0.24 * under;

	vec3 u = upper(uv), l = lower(uv);
	float cover = smoothstep(0.12, 0.55, l.b);
	if (cover > 0.0) {
		vec3 L = normalize(sunDir.xyz);
		vec2 nxy = vec2(u.r, u.g) * 2.0 - 1.0;
		vec3 n = normalize(vec3(nxy, sqrt(max(1.0 - dot(nxy, nxy), 0.03))));
		float z = (l.g - 1.0) * DEPTH_MAX;
		float shadow = marchShadow(uv, z, L);
		float occ = u.b;
		vec3 alb = mix(darkStone.rgb, lightStone.rgb, clamp(l.r, 0.0, 1.0));
		float ndl = max(dot(n, L), 0.0);
		// Warm key from the upper left, cool sky fill that never reaches shadowed faces through the stone.
		float skyv = (0.55 + 0.45 * (0.5 + 0.5 * n.y)) * (0.50 + 0.50 * pow(occ, 1.1));
		vec3 col = alb * (sunTint.rgb * sunDir.w * ndl * shadow * 2.55 + skyTint.rgb * skyTint.a * skyv * 1.25);
		col += alb * vec3(0.32, 0.29, 0.26) * 0.30 * (0.5 - 0.5 * n.y) * occ * sunDir.w;
		// Almost no specular when dry: a breath of sheen only on the planes facing the key.
		vec3 H = normalize(L + vec3(0.0, 0.0, 1.0));
		col += sunTint.rgb * sunDir.w * pow(max(dot(n, H), 0.0), 18.0) * 0.05 * shadow;
		// Shoulder only, like the prototype's tone().
		col = mix(col, 0.7 + 0.3 * (1.0 - exp(-(col - 0.7) / 0.3)), step(vec3(0.7), col));
		bg = mix(bg, col, cover);
	}
	fragColor = vec4(bg, 1.0) * qt_Opacity;
}
