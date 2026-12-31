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
	float pale;       // 0 deep blue .. 1 light blue
	float clear;      // 0 cloudy .. 1 like glass
	float veins;      // 0..1, fur and roots growing in from the edges
	float wet;        // 0..1, a film of meltwater
	float bevel;      // width of the rounded edge between the front and the sides, in field units
	float gloss;      // how brightly the round edge shines
	float inner;      // 0..1, light that the ice gives off itself
	float shade;      // how dark the undersides are
	float rim;        // 0..1, how white and solid the edges are
	float powder;     // 0..1, dry white frost that has settled on it
	float holds;      // 1: something is frozen into it, `held`
	float reach;      // below 1 the ice is only where `grown` says
	float bend;       // how strongly the ice bends what is behind
	vec2 deep;        // from the front of the block to its back, in field units on the screen (0, 0 = flat)
	vec4 edgeLight;   // colour (sRGB) and strength of the light that wraps round every silhouette
};
layout(binding = 1) uniform sampler2D ground;
layout(binding = 2) uniform sampler2D shape;
layout(binding = 3) uniform sampler2D light;
layout(binding = 4) uniform sampler2D rime;
layout(binding = 5) uniform sampler2D lines;
layout(binding = 6) uniform sampler2D strands;
layout(binding = 7) uniform sampler2D curve;
layout(binding = 8) uniform sampler2D broken;
layout(binding = 9) uniform sampler2D held;      // premultiplied, the same box
layout(binding = 10) uniform sampler2D grown;

const vec2 FIELD = vec2(2.5, 1.7);

vec3 crystals(vec2 uv) { return texture(rime, (fract(uv) * 512.0 + 8.0) / 528.0).rgb; }    // feathers, grain, cracks
vec3 drawn(vec2 at) { return texture(lines, (fract(at) * 1024.0 + 8.0) / 1040.0).rgb; }     // frost plumes
vec3 upper(sampler2D t, vec2 uv) { return texture(t, vec2(uv.x, clamp(uv.y, 0.002, 0.998) * 0.5)).rgb; }
vec3 lower(sampler2D t, vec2 uv) { return texture(t, vec2(uv.x, clamp(uv.y, 0.002, 0.998) * 0.5 + 0.5)).rgb; }

float away(vec2 at) { return (upper(shape, at / FIELD).g - 0.5) * 0.16; }                  // distance to the outline, inside < 0
vec2 facing(vec2 at) {                                                                    // which way the outline faces there, y up
	vec2 v = vec2(upper(shape, at / FIELD).b, lower(shape, at / FIELD).r) * 2.0 - 1.0;
	return v / max(length(v), 1e-3);
}

// Light through the block. Here x goes right, y down and z away from us; the block is `body` thick and what we see behind it hangs `GAP` further back.
// We look a little from the side or from below, along `deep`: that is what makes the walls visible.
const float ICE = 1.31, GAP = 0.16, LENS = 0.70;
float body() { return max(length(deep) * 1.7, 0.15); }      // seen nearly straight on it is still a thick block
vec3 looking() { return normalize(vec3(-deep, body())); }
// Follow a ray that is inside the ice, from `p` at `s` (0 front .. 1 back), until it is out again. Returns where on the ground it ends, as an offset
// from `at`; `way` is how far it went through ice, `s` where it left, `lost` whether it was thrown back by a wall first.
vec2 through(vec2 at, vec2 p, inout float s, vec3 r, out float way, out float lost) {
	float thick = body(), start = s;
	lost = 0.0; way = 0.0;
	vec3 o = vec3(0.0);
	for (int turn = 0; turn < 2; turn++) {
		vec2 slope = r.xy / max(r.z, 0.12) * thick;
		float speed = max(length(slope), 1e-4), from = s;
		bool wall = false;
		for (int i = 0; i < 14; i++) {
			float gap = -away(p + slope * (s - from));
			if (i > 1 && gap < 0.0010) { wall = true; break; }
			if (s >= 1.0) break;
			s = min(s + max(gap * 0.9, 0.004) / speed, 1.0);
		}
		p += slope * (s - from);
		way += (s - from) * thick / max(r.z, 0.12);
		if (!wall) { o = refract(r, vec3(0.0, 0.0, -1.0), ICE); break; }
		vec2 side = facing(p);
		vec3 into = vec3(-side.x, side.y, 0.0);
		o = refract(r, into, ICE);
		if (dot(o, o) > 0.01 || turn == 1) break;
		r = reflect(r, into);                                    // too shallow to get out: the wall is a mirror
		lost = smoothstep(0.0, 0.30, 1.0 - s);                   // none right at the back edge, so there is no seam
	}
	if (dot(o, o) < 0.01) o = r;
	vec2 end = p + o.xy / max(o.z, 0.30) * ((1.0 - s) * thick + GAP);
	return clamp(end + deep * (1.0 + GAP / thick) - at, -0.45, 0.45);
}
vec3 bent(vec2 at, vec2 off) {                                   // blue bends a little more than red
	return vec3(texture(ground, (at + off * 0.995) / FIELD).r, texture(ground, (at + off) / FIELD).g, texture(ground, (at + off * 1.005) / FIELD).b);
}

// The front, its rounded edge and the sides are one skin, so one light falls on all of it: only the way the skin faces counts (x right, y up, z to us).
// Everything is relative to the flat front, which stays as it is.
const vec3 LAMP = vec3(-0.40, 0.68, 0.614);
vec3 lit(vec3 colour, vec3 face, float gloss) {
	float up = face.y, turned = 1.0 - face.z;
	colour *= 1.0 + 0.34 * up * (up < 0.0 ? shade : 1.0) - 0.10 * turned * shade;                                              // open sky above, dark below
	colour = mix(colour, vec3(0.74, 0.88, 0.97), clamp(0.07 * turned + 0.26 * max(up, 0.0), 0.0, 1.0));   // turned away it mirrors more
	float key = max(dot(face, LAMP), 0.0);
	return colour + vec3(0.92, 0.97, 1.0) * gloss * (0.34 * max(pow(key, 9.0) - 0.0124, 0.0) + 0.62 * pow(key, 60.0));
}
// Clear ice is as dark as the night behind it, so at night a little light comes from inside: it gathers along the edges like in a lit block.
vec3 lantern(vec3 colour, float strength) { return 1.0 - (1.0 - clamp(colour, 0.0, 1.0)) * (1.0 - vec3(0.36, 0.66, 0.86) * inner * strength); }
// What the skin shows where the front has turned into the side: the same on both, so there is no seam.
vec3 turning(vec2 uv, vec2 side) {
	vec3 far = texture(ground, uv + vec2(side.x, -side.y) * 0.020).rgb;
	return lit(mix(far * 0.84, vec3(0.50, 0.74, 0.90), 0.13 + 0.14 * rim), vec3(side, 0.0), gloss);
}

// Drops of meltwater that hang from the block's lower back edge. Each is a small ball lens: it shows what is behind it upside down, with a bright foot and one glint.
float hanging(vec2 at) { return (upper(curve, at / FIELD).b - 0.5) * 0.16; }
vec3 drops(vec2 at, vec3 colour) {
	vec2 p = at - deep, e = vec2(0.009, 0.0);
	float w = hanging(p);
	if (w > 0.004) return colour;
	vec2 g = vec2(hanging(p + e) - hanging(p - e), hanging(p + e.yx) - hanging(p - e.yx));
	g /= max(length(g), 1e-4);
	float side = clamp(1.0 + w / 0.024, 0.0, 1.0);                                            // 0 in the middle of the drop, 1 at its outline
	vec2 lean = g * side;
	vec3 inside = texture(ground, (at - lean * 0.13) / FIELD).rgb * (0.95 - 0.30 * side * smoothstep(0.4, -0.8, g.y));
	inside = mix(inside, vec3(0.62, 0.82, 0.95), 0.16 + 0.22 * side * side);
	inside += vec3(0.34, 0.42, 0.46) * smoothstep(0.45, 1.0, dot(lean, normalize(vec2(0.35, 0.94))));
	inside += vec3(0.95) * smoothstep(0.24, 0.08, length(lean - vec2(-0.42, -0.30)));
	return mix(colour, clamp(inside, 0.0, 1.0), (1.0 - smoothstep(-0.0012, 0.0012, w)) * smoothstep(-0.016, 0.004, away(p)));   // it melts into the wall it hangs from
}

// What is frozen into the block, seen from the point `p` on its skin in the direction `slope`: dimmer and bluer the deeper it sits.
float solid = 0.0;                                                                        // how much of it is in the way here
vec3 inside_(vec2 p, vec2 slope, vec3 colour) {
	if (holds <= 0.0) return colour;
	vec4 thing = texture(held, clamp((p + slope * 0.25) / FIELD, 0.001, 0.999));
	solid = thing.a;
	return colour * (1.0 - thing.a) + thing.rgb * vec3(0.84, 0.95, 1.02) + vec3(0.018, 0.034, 0.046) * thing.a;
}
float there(vec2 uv) { return reach >= 1.0 ? 1.0 : texture(grown, vec2(uv.x, clamp(uv.y, 0.002, 0.998) * 0.5 + 0.5)).g; }

void main() {
	float here = there(qt_TexCoord0);
	if (here <= 0.0) { fragColor = vec4(0.0); return; }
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

	float wallHit = 0.0;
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
			float up = side.y * mix(1.0, 0.35, veins);                                   // clear ice hands light on to its undersides too
			vec3 wallColour = mix(vec3(0.010, 0.170, 0.360), vec3(0.200, 0.500, 0.760), clamp(0.40 + 0.55 * up + 0.10 * (mark.r - 0.5) * 6.2, 0.0, 1.0));
			wallColour = mix(wallColour, texture(ground, uv + side * vec2(1.0, -1.0) * 0.012).rgb, 0.18);
			wallColour = mix(wallColour, vec3(0.52, 0.76, 0.92) * (0.78 + 0.22 * up), 0.62 * pale);
			if (clear > 0.0) {
				vec2 even = normalize(lower(curve, q / FIELD).rg * 2.0 - 1.0 + 1e-4);        // the wall without its small wobbles, or it would tear what is behind
				vec3 outward = vec3(even, 0.0);
				float t = s, way, lost;
				vec2 off = through(at, q - outward.xy * 0.004, t, refract(looking(), outward, 1.0 / ICE), way, lost);
				vec3 glass = bent(at, off) * exp(-way * vec3(1.9, 0.55, 0.20)) * (0.86 + 0.20 * up) + vec3(0.03, 0.06, 0.08) + vec3(0.10, 0.13, 0.15) * max(up, 0.0);
				glass = inside_(at, vec2(0.0), glass);
				wallColour = mix(wallColour, glass, clear);
			}
			if (veins > 0.0) {                                                           // white along both edges of the wall, thin in between
				float rims = (bevel > 0.0005 ? 0.0 : 0.85) * exp(-s / 0.16) + 1.15 * exp(-(1.0 - s) / 0.13) + 0.20;
				rims *= 0.72 + 0.16 * (mark.r - 0.5) * 6.2;
				wallColour = mix(wallColour, vec3(0.80, 0.93, 0.98) * (0.84 + 0.16 * up), clamp(rims, 0.0, 1.0) * 0.95 * (0.15 + 0.85 * rim) * veins);
			}
			float white = smoothstep(0.30, 0.95, 0.62 * up + 0.34 * cloudy + 0.24 * (mark.r - 0.5) * 6.2 + (frost - 0.5) * 1.4) * (1.0 - veins);
			wallColour = mix(wallColour, mix(vec3(0.46, 0.60, 0.78), vec3(0.90, 0.95, 1.0), clamp(0.55 + 0.45 * up, 0.0, 1.0)), white * 0.92);
			vec3 scored = drawn(skin * 0.80 + 0.21) * smoothstep(0.45, 0.85, abs(dot(vec2(side.x, -side.y), deep)) / size);   // too fine to draw on a wall seen edge on
			wallColour = mix(wallColour, vec3(0.80, 0.92, 1.0), smoothstep(0.10, 0.62, scored.r) * ferns * 0.75);
			wallColour *= 1.0 - 0.34 * s * (1.0 - 0.7 * veins);                                                    // less light reaches the back
			wallColour += vec3(0.42, 0.60, 0.70) * (smoothstep(0.86, 0.98, s) * 0.45);       // the far edge catches it again
			if (veins > 0.0) {                                                           // the edge is rounded: the front's light rolls over it onto the wall, and off again at the back
				float turned = 1.0 - smoothstep(0.0, bevel > 0.0005 ? 0.75 : 0.42, s), leaving = smoothstep(0.80, 1.0, s);
				if (bevel > 0.0005) {
					vec2 even = normalize(lower(curve, q / FIELD).rg * 2.0 - 1.0 + 1e-4);
					wallColour = mix(wallColour, turning(uv, vec2(even.x, -even.y)), turned * 0.9 * veins);
				} else wallColour = mix(wallColour, mix(texture(ground, uv).rgb, vec3(0.70, 0.87, 0.96), 0.34 + 0.40 * rim), turned * turned * 0.90 * veins);
				wallColour *= 1.0 - 0.22 * leaving * veins;
			}
			if (inner > 0.0) wallColour = lantern(wallColour, (1.0 - 0.80 * solid) * 0.55 - 0.20 * s);
			back = mix(back, wallColour, hit);
			wallHit = hit;
		}
	}
	if (cover < 1.0) back = mix(inside_(at, vec2(0.0), back), back, wallHit);       // what still sticks out of it
	if (cover <= 0.0) { fragColor = vec4(wet > 0.0 ? drops(at, back) : back, 1.0) * qt_Opacity * here; return; }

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
	// A crack is a sheet, not a scratch: sharp edges, and the broken faces between them slanting into the block. A chip is a face at the edge.
	vec3 hurt = texture(broken, uv).rgb * cracks;
	float crack = hurt.r * (1.0 - 0.6 * coat), sheet = hurt.g * (1.0 - 0.8 * coat);
	float chipped = smoothstep(0.02, 0.10, hurt.b);

	// The front edge is a quarter of a round bar: flat where it leaves the face, square to it where it reaches the side.
	float roll = 0.0;                                                                         // 0 on the face .. 1 at the outline
	if (bevel > 0.0005) {
		float depth = mix(-d, lower(curve, uv).b * 0.2, smoothstep(0.045, 0.070, -d));             // the fine distance stops at 0.08
		roll = clamp(1.0 - depth / bevel, 0.0, 1.0);
		vec2 wide = vec2(0.036, 0.0) / FIELD;                                                  // looked at widely, so the turn from one side to the other is a curve and not a crease
		vec2 up_ = vec2(lower(curve, uv + wide).b - lower(curve, uv - wide).b, lower(curve, uv + wide.yx * FIELD.x / FIELD.y).b - lower(curve, uv - wide.yx * FIELD.x / FIELD.y).b) * 0.2 / 0.072;
		roll *= mix(1.0, smoothstep(0.0, 0.95, length(up_)), smoothstep(0.004, 0.030, depth));     // where the two sides of a wide edge meet, they meet flat
		roll = sin(1.5707963 * roll * roll * (1.7 - 0.7 * roll));                                  // it begins to turn gently, so no line shows where the round starts
	}
	vec2 over = normalize(lower(curve, uv).rg * 2.0 - 1.0 + 1e-4);                            // the way it turns, without the small wobbles; y down
	vec3 round_ = vec3(over * roll, sqrt(max(1.0 - roll * roll, 0.0)));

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
	vec3 passed = seen * exp(-thick * (0.45 + 0.55 * s) * vec3(1.2, 0.30, 0.02));
	float wayOut = 0.0, mirror = 0.0, leaves = 0.0;
	vec3 lens = vec3(0.0);
	if (clear > 0.0 && size > 0.001) {
		vec3 front = normalize(vec3((upper(curve, uv).rg * 2.0 - 1.0) * LENS * (1.0 - roll) + round_.xy * mix(1.1, 0.45, smoothstep(0.056, 0.120, bevel)), -max(round_.z, 0.25)));      // the front bulges, so the block works as a lens, and its edge bends more
		vec2 to = through(at, at, leaves, refract(looking(), front, 1.0 / ICE), wayOut, mirror);
		to += (sheet * vec2(0.055, -0.035) + chipped * (hurt.b - 0.5) * vec2(0.05, 0.06));           // broken faces bend it their own way
		lens = bent(at, to) * exp(-wayOut * vec3(1.6, 0.42, 0.12));
		lens = mix(lens * 1.12 + vec3(0.005, 0.022, 0.032), vec3(0.52, 0.76, 0.92), 0.30 * mirror);     // walls that throw the light back shine
		lens = inside_(at, front.xy * 0.045 * vec2(1.0, 1.0) + (sheet * vec2(0.055, -0.035) + chipped * (hurt.b - 0.5) * vec2(0.05, 0.06)), lens);
		lens *= 1.0 - 0.42 * (smoothstep(0.90, 0.985, leaves) - smoothstep(0.985, 1.0, leaves));      // the back edge, seen through the front
	}
	vec3 core = mix(vec3(0.015, 0.370, 0.660), vec3(0.440, 0.700, 0.900), smoothstep(-0.8, 1.0, -(crystals(at * 0.31 + 0.6).r - 0.5) * 5.0 + 0.7 * thin));
	vec3 ice = mix(passed, core, 0.44 + 0.30 * thick * (0.5 + 0.5 * s));
	ice = mix(ice, vec3(0.60, 0.82, 0.95), 0.55 * pale);
	ice = mix(ice, vec3(0.36, 0.64, 0.86), smoothstep(0.0, 0.7, inside) * 0.42);
	ice += vec3(0.07, 0.11, 0.13) * corner;
	ice *= mix(1.0, 0.88, smoothstep(0.96, 1.0, s));
	ice += vec3(0.14, 0.15, 0.12) * thin;
	ice *= 1.0 - 0.22 * smoothstep(0.35, 0.05, wall) * (1.0 - thin) + 0.10 * smoothstep(0.2, 0.6, wall);

	ice = mix(ice, lens + vec3(0.035, 0.045, 0.05) * thin, clear);

	// Clear ice is white only where it has been hurt or frozen fast: from the edges in, as fur and roots, and again fainter on layers further back.
	if (veins > 0.0) {
		vec3 near = texture(strands, uv).rgb, web = near;
		vec2 slope = refract(looking(), vec3(0.0, 0.0, -1.0), 1.0 / ICE).xy;
		float white = 0.0, deepest = 0.0;
		for (int i = 1; i <= 3; i++) {
			float t = float(i) / 3.0;
			vec2 q = at + slope * body() * t * 1.1;
			vec3 far = texture(strands, q / FIELD).rgb * step(away(q), 0.0);
			white = max(white, (far.g * 0.75 + far.r * 0.35) * (1.0 - 0.45 * t));
			deepest = max(deepest, far.b * (1.0 - 0.4 * t));
		}
		float glow = exp(min(d, 0.0) / 0.026), halo = exp(min(d, 0.0) / 0.052);
		ice = mix(ice, ice * 0.66, (1.0 - halo) * veins);                                                  // the open middle stays darker than the sky
		float milk = clamp(glow * 0.66 + halo * (0.08 + 0.30 * near.b + 0.22 * deepest) + 0.03 * near.b, 0.0, 1.0) * (1.0 - 0.85 * smoothstep(0.0, 0.8, roll));
		ice = mix(ice, vec3(0.66, 0.86, 0.95), milk * 0.85 * rim * veins);
		ice = mix(ice, vec3(0.72, 0.89, 0.96), white * 0.42 * (0.35 + 0.65 * rim) * veins);
		ice = mix(ice, vec3(0.95, 0.99, 1.0), clamp(max(near.r * (1.0 - 0.55 * wet) * (0.20 + 0.75 * halo) * (0.12 + 0.88 * rim), near.g * 0.95), 0.0, 1.0) * veins * (1.0 - 0.72 * smoothstep(0.05, 0.55, roll)));      // the rounded edge is polished: the fur stays under it
	}

	// Frost is a rough white coat, lit from the upper left.
	vec2 fine = vec2(crystals(at * 1.35 + e.xy * 0.4).g - crystals(at * 1.35 - e.xy * 0.4).g, crystals(at * 1.35 - e.yx * 0.4).g - crystals(at * 1.35 + e.yx * 0.4).g);
	vec3 f = normalize(vec3(n.xy - fine * 1.1 - wave * 0.6, n.z + 0.25));
	float key = clamp(dot(f, normalize(vec3(-0.45, 0.65, 0.62))) * 0.55 + 0.45, 0.0, 1.0);
	vec3 white = mix(vec3(0.42, 0.56, 0.74), vec3(0.95, 0.98, 1.0), key);
	ice = mix(ice, white, coat * (0.88 + 0.05 * clamp(grain, -2.0, 2.0)));
	ice = mix(ice, vec3(0.94, 0.985, 1.0), fern * 0.95);
	ice = mix(ice, vec3(0.70, 0.90, 0.99), sheet * 0.62);
	ice = mix(ice, mix(lens * clear + vec3(0.12, 0.19, 0.23), vec3(0.86, 0.96, 1.0), smoothstep(0.30, 0.90, hurt.b)), chipped * 0.72);      // a clean break: no fur on it
	ice = mix(ice, vec3(0.97, 1.0, 1.0), crack * 0.95);

	// Powder is grains, not a film: it lies thick where it is caught and thins out into single specks.
	if (powder > 0.0) {
		vec2 g = at * 1.9 + 0.37;
		float speck = (crystals(g).g - 0.5) * 6.2, finer = (crystals(g * 2.3 + 0.4).g - 0.5) * 6.2;
		float lies = 0.95 * rim * exp(min(d, 0.0) / 0.045) * (0.55 + 0.45 * facing(at).y) + 0.80 * cloud + 0.20 * feather + (powder - 0.5) * 2.2 - 0.42;
		float bed = smoothstep(-0.15, 1.10, lies + 0.10 * finer) * (0.80 + 0.10 * speck + 0.08 * finer);          // the soft heap, and loose grains at its edge
		float dust = clamp(max(bed, 0.75 * smoothstep(0.35, 0.95, lies + 0.34 * speck + 0.30 * finer)), 0.0, 1.0) * (1.0 - 0.75 * chipped);
		float relief = (crystals(g + vec2(0.004, 0.004)).g - crystals(g - vec2(0.004, 0.004)).g) * 6.2;
		ice = mix(ice, vec3(0.90, 0.955, 1.0) * clamp(0.90 + 0.10 * relief + 0.05 * finer, 0.62, 1.06), dust * 0.90);
	}

	if (roll > 0.0) {                                                         // what faces up catches the sky, what faces down goes dark, and it ends as the side begins
		vec2 side = vec2(over.x, -over.y);
		ice = lit(ice, vec3(round_.x - wave.x * 0.12, -round_.y - wave.y * 0.12, round_.z), gloss * (1.0 - 0.6 * coat));
		ice = mix(ice, turning(uv, side), smoothstep(0.62, 1.0, roll) * 0.9 * veins);
	}

	// Light: a broad soft gleam on the upper left shoulder, and the bright edge all round.
	vec3 gleam = normalize(vec3(-0.50, 0.62, 0.60));
	float shine = pow(max(dot(m, gleam), 0.0), 26.0) * (1.0 - 0.8 * coat);
	float edge = smoothstep(0.24, 0.86, wall) * (0.62 + 0.38 * n.y) * edgeLight.a * mix(1.0, 0.12 + 0.88 * rim, veins);
	edge *= 1.0 - smoothstep(0.0, 0.5, roll);                                  // the round edge has its own light
	if (wet > 0.0) {                                                          // water smooths the face, so the light collects in small hard glints and a line along the shoulder
		vec2 lean = upper(curve, uv).rg * 2.0 - 1.0;
		vec3 film = normalize(vec3(lean.x * 0.95, -lean.y * 0.95, 0.62));
		float glint = pow(max(dot(film, normalize(vec3(-0.50, 0.70, 0.52))), 0.0), 160.0) * 0.75 + pow(max(dot(film, normalize(vec3(0.60, -0.45, 0.66))), 0.0), 90.0) * 0.16;
		shine += glint * wet * 1.2;
		ice = mix(ice, ice * vec3(0.90, 0.97, 1.02), wet * 0.6);
	}
	if (inner > 0.0) ice = lantern(ice, (1.0 - 0.80 * solid) * 0.42 + 0.58 * exp(min(d, 0.0) / 0.050) * (1.0 - 0.5 * roll));
	vec3 lamp = clamp(vec3(0.92, 0.97, 1.0) * shine * 0.55 + edgeLight.rgb * edge, 0.0, 1.0);
	ice = 1.0 - (1.0 - clamp(ice, 0.0, 1.0)) * (1.0 - lamp);
	fragColor = vec4(mix(back, ice, cover), 1.0) * qt_Opacity * here;
}
