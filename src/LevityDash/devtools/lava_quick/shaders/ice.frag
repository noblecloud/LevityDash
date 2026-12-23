#version 440
// Ice digits in one pass: a clear slab that bends and blurs what is behind it, deep blue where it is thick, white where it turns away,
// with frost creeping in from the walls and a few cracks. Reads the same baked pictures as lava.frag (bake.py --ice).
layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;

layout(std140, binding = 0) uniform buf {
	mat4 qt_Matrix;
	float qt_Opacity;
	float frost;      // 0..1, how far the frost has crept in
	float ferns;      // 0..1, the feathery lines of the frost
	float cracks;     // 0..1
	float bend;       // how strongly the ice bends what is behind
	vec2 deep;        // from the front of the block to its back, in field units on the screen (0, 0 = flat)
	vec4 edgeLight;   // colour (sRGB) and strength of the light that wraps round every silhouette
};
layout(binding = 1) uniform sampler2D ground;
layout(binding = 2) uniform sampler2D shape;
layout(binding = 3) uniform sampler2D light;
layout(binding = 4) uniform sampler2D rime;
layout(binding = 5) uniform sampler2D lines;

const vec2 FIELD = vec2(2.5, 1.7);

vec3 crystals(vec2 uv) { return texture(rime, (fract(uv) * 512.0 + 8.0) / 528.0).rgb; }    // feathers, grain, cracks
vec3 drawn(vec2 at) { return texture(lines, (fract(at) * 1024.0 + 8.0) / 1040.0).rgb; }     // frost plumes, cracks, the broken walls behind them
vec3 upper(sampler2D t, vec2 uv) { return texture(t, vec2(uv.x, clamp(uv.y, 0.002, 0.998) * 0.5)).rgb; }
vec3 lower(sampler2D t, vec2 uv) { return texture(t, vec2(uv.x, clamp(uv.y, 0.002, 0.998) * 0.5 + 0.5)).rgb; }

float away(vec2 at) { return (upper(shape, at / FIELD).g - 0.5) * 0.16; }                  // distance to the outline, inside < 0
vec2 facing(vec2 at) {                                                                    // which way the outline faces there, y up
	vec2 v = vec2(upper(shape, at / FIELD).b, lower(shape, at / FIELD).r) * 2.0 - 1.0;
	return v / max(length(v), 1e-3);
}

void main() {
	vec2 uv = qt_TexCoord0, at = uv * FIELD;
	vec2 e = vec2(0.012, 0.0);
	vec2 broad = at * 0.42 + 0.13;
	vec3 s0 = upper(shape, uv), s1 = lower(shape, uv);
	float h = s0.r * 0.22, d = (s0.g - 0.5) * 0.16;
	vec3 n = vec3(s0.b * 2.0 - 1.0, s1.r * 2.0 - 1.0, 0.0);
	n.z = sqrt(max(1.0 - dot(n.xy, n.xy), 0.0));
	float cover = clamp(0.5 - d / max(fwidth(d), 1e-5), 0.0, 1.0);

	// Behind the digit: its soft shadow, and the blue light it lets through in the middle of it.
	vec3 behind = texture(ground, uv).rgb;
	float shadow = upper(light, uv - vec2(0.020, 0.034) / FIELD).b;
	vec3 back = behind * mix(vec3(1.0), vec3(0.50, 0.58, 0.72), clamp(shadow * 1.25, 0.0, 1.0));
	float size = length(deep);
	float px = max(fwidth(at.y), 1e-5);

	// The block goes back from the front face. Beside the face we look at its walls: walk back until the outline, moved along, covers this point.
	if (cover < 1.0 && size > 0.001) {
		float s = 0.0, least = 1.0;
		for (int i = 0; i < 32; i++) {
			float gap = away(at - deep * s);
			least = min(least, gap);
			if (gap < 0.0006 || s >= 1.0) break;
			s = min(s + max(gap * 0.9, 0.0012) / size, 1.0);
		}
		float hit = 1.0 - smoothstep(0.0, 1.5 * px, least);
		if (hit > 0.0) {
			vec2 q = at - deep * s, side = facing(q);
			vec2 skin = q + vec2(side.x, -side.y) * s * size * 1.4;                      // along the outline, and back
			vec3 mark = crystals(skin * 1.35 + 0.3);
			float cloudy = (crystals(q * 0.42 + 0.13).r - 0.5) * 6.2;
			float up = side.y;
			vec3 wallColour = mix(vec3(0.010, 0.170, 0.360), vec3(0.200, 0.500, 0.760), clamp(0.40 + 0.55 * up + 0.10 * (mark.r - 0.5) * 6.2, 0.0, 1.0));
			wallColour = mix(wallColour, texture(ground, uv + side * vec2(1.0, -1.0) * 0.012).rgb, 0.18);
			float white = smoothstep(0.30, 0.95, 0.62 * up + 0.34 * cloudy + 0.24 * (mark.r - 0.5) * 6.2 + (frost - 0.5) * 1.4);
			wallColour = mix(wallColour, mix(vec3(0.46, 0.60, 0.78), vec3(0.90, 0.95, 1.0), clamp(0.55 + 0.45 * up, 0.0, 1.0)), white * 0.92);
			vec3 scored = drawn(skin * 0.80 + 0.21) * smoothstep(0.45, 0.85, abs(dot(vec2(side.x, -side.y), deep)) / size);   // too fine to draw on a wall seen edge on
			wallColour = mix(wallColour, vec3(0.80, 0.92, 1.0), max(smoothstep(0.10, 0.62, scored.r) * ferns * 0.75, scored.g * cracks * 0.60));
			wallColour *= 1.0 - 0.34 * s;                                                    // less light reaches the back
			wallColour += vec3(0.42, 0.60, 0.70) * (smoothstep(0.86, 0.98, s) * 0.45);       // the far edge catches it again
			back = mix(back, wallColour, hit);
		}
	}
	if (cover <= 0.0) { fragColor = vec4(back, 1.0) * qt_Opacity; return; }

	// The surface is not machined: slow waves all over, crystals where it is frosted.
	float cloud = (crystals(broad).r - 0.5) * 6.2;
	vec2 wave = vec2(crystals(broad + e).r - crystals(broad - e).r, crystals(broad - e.yx).r - crystals(broad + e.yx).r);
	vec3 tex = crystals(at * 1.35);
	float feather = (tex.r - 0.5) * 6.2, grain = (tex.g - 0.5) * 6.2;

	// Frost holds on to the walls and to what faces up, and reaches in with a ragged front.
	float wall = 1.0 - n.z;
	float reach = wall * 0.42 + 0.26 * n.y + 0.66 * cloud + 0.20 * feather + 0.05 * grain + (frost - 0.5) * 1.6;
	float coat = smoothstep(0.42, 0.86, reach);
	float thin = smoothstep(-0.35, 0.75, reach - 0.10 * feather);          // a breath of it further in
	float plume = drawn(at * 0.80 + 0.21).r;
	float veil = smoothstep(-1.00, 0.10, reach);                                              // the ferns run ahead of the frost
	float fern = smoothstep(0.10, 0.62, plume) * veil * ferns;
	coat *= 1.0 - 0.45 * ferns * (1.0 - fern) * smoothstep(0.02, 0.10, plume);               // so the feathers still show where the frost is white
	// A crack is a sheet, not a scratch: a bright line on the face, and the broken wall behind it going back into the block.
	vec2 split = at * 0.95 + vec2(0.37, 0.10);
	float crack = max(drawn(split).g, tex.b * 0.5) * cracks * (1.0 - 0.6 * coat);
	float sheet = drawn(split).b * cracks * (1.0 - crack) * (1.0 - 0.8 * coat) * step(0.001, size);

	vec3 m = normalize(vec3(n.xy - wave * 0.9, n.z + 0.02));
	vec2 off = -(m.xy * vec2(1.0, -1.0)) * bend * (0.35 + h * 5.0) / FIELD + crack * 0.01;
	vec3 seen = vec3(0.0);
	float haze = 0.004 + 0.018 * thin;
	for (int i = 0; i < 6; i++) {
		float turn = float(i) * 2.4 + 0.6, far = haze * sqrt((float(i) + 0.5) / 6.0);
		vec2 q = uv + off + vec2(cos(turn), sin(turn)) * far / FIELD;
		seen += vec3(texture(ground, q + off * 0.05).r, texture(ground, q).g, texture(ground, q - off * 0.05).b);
	}
	seen /= 6.0;

	// Blue comes from depth: red goes first, then green. Clear parts are deepest, cloudy ones glow with the light caught in them.
	float thick = clamp(h / 0.12, 0.0, 1.0);
	// Looking in through the front, the far left and lower walls show from the inside: the way back is short there and more light comes through.
	float s = 0.0;
	if (size > 0.001) {
		vec2 from = at - n.xy * vec2(1.0, -1.0) * bend * 0.5;
		for (int i = 0; i < 16; i++) {
			float gap = -away(from - deep * 0.80 * s);
			if (gap < 0.0008 || s >= 1.0) break;
			s = min(s + max(gap * 0.85, 0.004) / (size * 0.80), 1.0);
		}
	} else s = 1.0;
	float inside = 1.0 - s;                                 // 0 where we look at the back, towards 1 at the walls
	float corner = smoothstep(0.72, 0.96, s) * (1.0 - smoothstep(0.96, 1.0, s));     // the edge where they meet
	vec3 through = seen * exp(-thick * (0.45 + 0.55 * s) * vec3(1.2, 0.30, 0.02));
	vec3 core = mix(vec3(0.015, 0.370, 0.660), vec3(0.440, 0.700, 0.900), smoothstep(-0.8, 1.0, -(crystals(at * 0.31 + 0.6).r - 0.5) * 5.0 + 0.7 * thin));
	vec3 ice = mix(through, core, 0.44 + 0.30 * thick * (0.5 + 0.5 * s));
	ice = mix(ice, vec3(0.36, 0.64, 0.86), smoothstep(0.0, 0.7, inside) * 0.42);
	ice += vec3(0.07, 0.11, 0.13) * corner;
	ice *= mix(1.0, 0.88, smoothstep(0.96, 1.0, s));
	ice += vec3(0.14, 0.15, 0.12) * thin;
	ice *= 1.0 - 0.22 * smoothstep(0.35, 0.05, wall) * (1.0 - thin) + 0.10 * smoothstep(0.2, 0.6, wall);

	// Frost is a rough white coat, lit from the upper left.
	vec2 fine = vec2(crystals(at * 1.35 + e.xy * 0.4).g - crystals(at * 1.35 - e.xy * 0.4).g, crystals(at * 1.35 - e.yx * 0.4).g - crystals(at * 1.35 + e.yx * 0.4).g);
	vec3 f = normalize(vec3(n.xy - fine * 1.1 - wave * 0.6, n.z + 0.25));
	float key = clamp(dot(f, normalize(vec3(-0.45, 0.65, 0.62))) * 0.55 + 0.45, 0.0, 1.0);
	vec3 white = mix(vec3(0.42, 0.56, 0.74), vec3(0.95, 0.98, 1.0), key);
	ice = mix(ice, white, coat * (0.88 + 0.05 * clamp(grain, -2.0, 2.0)));
	ice = mix(ice, vec3(0.62, 0.84, 0.97), sheet * 0.80);
	ice = mix(ice, vec3(0.94, 0.985, 1.0), max(crack * 0.92, fern * 0.95));

	// Light: a broad soft gleam on the upper left shoulder, and the bright edge all round.
	vec3 gleam = normalize(vec3(-0.50, 0.62, 0.60));
	float shine = pow(max(dot(m, gleam), 0.0), 26.0) * (1.0 - 0.8 * coat);
	float edge = smoothstep(0.24, 0.86, wall) * (0.62 + 0.38 * n.y) * edgeLight.a;
	vec3 lamp = clamp(vec3(0.92, 0.97, 1.0) * shine * 0.55 + edgeLight.rgb * edge, 0.0, 1.0);
	ice = 1.0 - (1.0 - clamp(ice, 0.0, 1.0)) * (1.0 - lamp);
	fragColor = vec4(mix(back, ice, cover), 1.0) * qt_Opacity;
}
