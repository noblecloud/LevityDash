#version 440
// One block of stone between lava and ice: lit from the pictures `rock.py` traced once per number.
// `rock`  upper: normal x, normal y, occlusion;                lower: albedo tone, depth (1 at the front), coverage.
// `seams` upper: distance to the crack (root), running water, film of water;   lower: sunlight, how far the ice has come, unevenness.
layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;

layout(std140, binding = 0) uniform buf {
	mat4 qt_Matrix;
	float qt_Opacity;
	float hot;           // 0..1: how much the melt inside shines through the cracks
	float rising;        // 0 it is cooling (a wide dull glow, the skin closes over it) .. 1 it is warming up (bright threads deep in the cracks)
	float flow;          // 0..1: how much water runs
	float time;          // seconds, for the glow and the running water
	float alone;         // 1: only the block, premultiplied, without what is behind it (what the ice shows inside)
	vec4 sunDir;         // xyz: direction to the key light; w: strength
	vec4 sunTint;        // rgb: warm key colour; a: unused
	vec4 skyTint;        // rgb: cool sky fill colour; a: strength
	vec4 darkStone;      // rgb: albedo low end
	vec4 lightStone;     // rgb: albedo high end
};
layout(binding = 1) uniform sampler2D ground;
layout(binding = 2) uniform sampler2D rock;
layout(binding = 3) uniform sampler2D seams;

const vec2 FIELD = vec2(2.5, 1.7);
const float SEAM = 0.16;        // full scale of the crack distance, in field units (rock.py)

vec3 upper(sampler2D t, vec2 uv) { return texture(t, vec2(uv.x, clamp(uv.y, 0.002, 0.998) * 0.5)).rgb; }
vec3 lower(sampler2D t, vec2 uv) { return texture(t, vec2(uv.x, clamp(uv.y, 0.002, 0.998) * 0.5 + 0.5)).rgb; }

// What something looks like that glows: dull orange, honey, then nearly white. Never plain red.
vec3 glowing(float t) {
	vec3 c = mix(vec3(0.0), vec3(0.42, 0.105, 0.018), smoothstep(0.0, 0.30, t));
	c = mix(c, vec3(0.96, 0.36, 0.055), smoothstep(0.25, 0.58, t));
	c = mix(c, vec3(1.0, 0.68, 0.22), smoothstep(0.52, 0.82, t));
	return mix(c, vec3(1.0, 0.92, 0.66), smoothstep(0.80, 1.0, t));
}

vec3 sky(vec3 r) { return mix(vec3(0.20, 0.23, 0.27), vec3(0.62, 0.74, 0.90), smoothstep(-0.25, 0.75, r.y)); }

void main() {
	vec2 uv = qt_TexCoord0;
	vec3 u = upper(rock, uv), l = lower(rock, uv), s = upper(seams, uv), t = lower(seams, uv);
	float cover = smoothstep(0.35, 0.65, l.b);
	vec3 L = normalize(sunDir.xyz);

	// Stacked soft shadow under the block, falling away from the light, and the glow it throws on what is behind it.
	vec3 bg = alone > 0.5 ? vec3(0.0) : texture(ground, uv).rgb;
	if (alone < 0.5 && cover < 1.0) {
		vec2 off = vec2(-L.x, L.y) * 0.030;
		float under = lower(rock, uv - off * 0.15 / FIELD).b;
		under = max(under, lower(rock, uv - off * 0.40 / FIELD).b * 0.85);
		under = max(under, lower(rock, uv - off * 0.80 / FIELD).b * 0.62);
		under = max(under, lower(rock, uv - off * 1.35 / FIELD).b * 0.40);
		bg *= 1.0 - 0.30 * under;
	}

	// Water: a film that darkens the stone, and runs that stand up from it.
	vec2 e = vec2(0.0030, 0.0);
	float run = s.g;
	vec2 lean = vec2(0.0);
	if (flow > 0.0) lean = vec2(upper(seams, uv + e / FIELD).g - upper(seams, uv - e / FIELD).g, upper(seams, uv + e.yx / FIELD).g - upper(seams, uv - e.yx / FIELD).g);
	float film = alone > 0.5 ? 0.0 : clamp(max(s.b, 0.9 * smoothstep(0.0, 0.4, run)), 0.0, 1.0);

	vec3 col = vec3(0.0);
	if (cover > 0.0) {
		vec2 nxy = u.rg * 2.0 - 1.0;
		vec3 n = normalize(vec3(nxy, sqrt(max(1.0 - dot(nxy, nxy), 0.03))));
		float sun = t.r, occ = u.b, far = s.r * s.r * SEAM;
		float tone = l.r;
		if (run > 0.02) tone = lower(rock, uv - lean * 0.006).r;              // a run is a lens
		float dark = smoothstep(0.010, 0.0, far) * (0.42 + 0.45 * hot);        // little light gets down a crack
		vec3 alb = mix(darkStone.rgb, lightStone.rgb, clamp(tone, 0.0, 1.0));
		alb = mix(alb, vec3(0.105, 0.092, 0.088) * (0.6 + 0.8 * tone), 0.80 * smoothstep(0.35, 1.0, hot + 0.25 * smoothstep(0.09, 0.0, far) * hot));      // near the melt it is fresh basalt
		alb *= mix(vec3(1.0), vec3(0.56, 0.58, 0.61), film);
		alb *= 1.0 - dark;
		vec3 wetn = normalize(vec3(mix(n.xy, n.xy * 0.75, film) + vec2(-lean.x, lean.y) * 1.1, n.z));
		float ndl = max(dot(mix(n, wetn, film), L), 0.0);
		// Warm key from the upper left, cool sky fill that never reaches shadowed faces through the stone.
		float skyv = (0.55 + 0.45 * (0.5 + 0.5 * n.y)) * (0.50 + 0.50 * pow(occ, 1.1));
		col = alb * (sunTint.rgb * sunDir.w * ndl * sun * 2.55 + skyTint.rgb * skyTint.a * skyv * 1.25);
		col += alb * vec3(0.32, 0.29, 0.26) * 0.30 * (0.5 - 0.5 * n.y) * occ * sunDir.w;
		// Almost no shine when dry; water mirrors the sky and glints.
		vec3 H = normalize(L + vec3(0.0, 0.0, 1.0));
		col += sunTint.rgb * sunDir.w * pow(max(dot(n, H), 0.0), 18.0) * 0.05 * sun * (1.0 - film);
		if (film > 0.0) {
			vec3 grainy = normalize(vec3(wetn.xy + (t.b - 0.5) * 0.10, wetn.z));
			float fresnel = 0.06 + 0.60 * pow(1.0 - max(grainy.z, 0.0), 3.0);
			col += film * (1.0 - 0.6 * dark) * occ * skyTint.a * 1.6 * fresnel * sky(reflect(vec3(0.0, 0.0, -1.0), grainy));
			float moving = 1.0 + 0.7 * run * sin(uv.y * 150.0 - time * 5.0 + uv.x * 60.0);
			col += film * sunTint.rgb * sunDir.w * sun * (0.85 * pow(max(dot(grainy, H), 0.0), 60.0) + 1.3 * smoothstep(0.1, 0.8, run) * pow(max(dot(grainy, H), 0.0), 40.0) * moving);
			col = mix(col, col * 0.9 + vec3(0.11, 0.15, 0.18) * sunDir.w, smoothstep(0.15, 0.9, run));
		}
		if (hot > 0.0) {
			// The melt: brightest at the bottom of the cracks, its light on their walls and on the stone beside them.
			float breath = 0.94 + 0.06 * sin(time * 0.9 + 9.0 * t.b + uv.x * 7.0);
			float patch_ = smoothstep(0.15, 0.75, t.b + 0.9 * hot - 0.32);                  // it does not show everywhere at first
			float wide = mix(0.0045, 0.0150, hot) * mix(1.15, 0.80, rising) * mix(0.35, 1.75, smoothstep(0.25, 0.80, t.b));
			float core = exp(-pow(far / wide, 1.5)) * mix(0.62, 1.0, max(hot, 0.65 * rising));
			float skin = exp(-far / (0.018 + 0.036 * hot)) * mix(0.55, 0.38, rising) * hot;
			float heat = clamp((core * (0.35 + 0.75 * hot) + 0.55 * skin) * patch_ * breath, 0.0, 1.0);
			vec3 glow = glowing(heat);
			col = col * (1.0 - 0.8 * smoothstep(0.2, 0.7, heat)) + glow * smoothstep(0.02, 0.25, heat);
			float spill = exp(-far / 0.060) * hot * hot * patch_ * breath;
			col += (alb * 2.2 + 0.03) * vec3(1.0, 0.42, 0.10) * spill * (0.45 + 0.55 * occ);
			col += vec3(0.30, 0.075, 0.012) * hot * hot * (1.0 - occ) * 0.9;                // what is deep inside is still hot
		}
		// Shoulder only, like the prototype's tone().
		col = mix(col, 0.7 + 0.3 * (1.0 - exp(-(col - 0.7) / 0.3)), step(vec3(0.7), col));
	}
	// A drop that hangs below the block shows what is behind it upside down.
	if (run > 0.02 && cover < 1.0 && alone < 0.5) {
		vec3 lens = texture(ground, uv + lean * vec2(0.05, 0.07)).rgb * (0.80 - 0.30 * smoothstep(0.0, 0.6, lean.y));
		lens += vec3(0.9, 0.95, 1.0) * sunDir.w * smoothstep(0.10, 0.5, dot(lean, normalize(vec2(0.6, 1.0)))) * 0.35;
		bg = mix(bg, lens, smoothstep(0.05, 0.45, run));
	}
	fragColor = (alone > 0.5 ? vec4(col * cover, cover) : vec4(mix(bg, col, cover), 1.0)) * qt_Opacity;
}
