#version 440
// Stone digits in one pass: one material the temperature walks through. Layers back to front: ground, hewn basalt
// body (relief, flecks, recessed seam grooves), molten seams, damp film, beads and runners, frost and opened cracks,
// the ice skin (the ice.frag code), and the stone core breaking up into specks. All driven by the `State` channels.
layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;

layout(std140, binding = 0) uniform buf {
	mat4 qt_Matrix;
	float qt_Opacity;
	float clock;         // seconds, for the ember breathe, the shimmer, runners and sparkles
	float shimmer;       // strength of the hot shimmer, 0 off
	float relief;        // height of the stone bumps, 0 = smooth
	float beadScale;     // beads per field unit
	float reach;         // how far the frost reaches from the seams
	float moss;          // 0..1, optional matte green-grey stipple in the pits (default 0)
	float stoneScale;    // stone tile repeats per field unit
	float molten;        // State: seam glow
	float crust;         // State: plate cover
	float matte;         // State: 1 dry stone .. 0 wet
	float damp;          // State: film of water
	float beads;         // State: droplet threshold
	float drip;          // State: runners allowed
	float rime;          // State: frost on beads and seams
	float crackWiden;    // State: white cracks opening
	float skin;          // State: how far the ice has grown in
	float core;          // State: 1 stone .. 0 gone
	float clarity;       // State: ice clearness
	float thaw;          // State: round/wet ice near 32 F
	// Ice.qml's own uniforms (the ice skin runs the ice code unchanged).
	float frost;
	float ferns;
	float cracks;
	float pale;
	float clear;
	float veins;
	float wet;
	float bevel;
	float gloss;
	float inner;
	float shade;
	float rim;
	float powder;
	float bend;
	vec2 deep;
	vec4 edgeLight;
	vec4 seamColour;     // rgb: molten seam light (#ff932c)
	// Light and stone colours.
	vec4 sunDir;         // xyz: direction to the sun, y up; w: strength
	vec4 sunTint;        // rgb: key light colour; a: ambient level
	vec4 skyTint;        // rgb: ambient sky colour; a: ambient strength
	vec4 darkStone;      // rgb: dark basalt #25272b
	vec4 lightStone;     // rgb: lighter grey #4b4e54
	// Number change and runners.
	float swap;          // 0..1 crumble dissolve to `next`
	vec4 runner;         // x, y, radius, alpha (field units)
	vec4 trail;          // x, yTop, yBottom, alpha (field units)
	vec4 inkBox;         // x0, x1, y0, y1 of the digits, field units
};
layout(binding = 1) uniform sampler2D ground;
layout(binding = 2) uniform sampler2D shape;
layout(binding = 3) uniform sampler2D light;
layout(binding = 4) uniform sampler2D frostTile;
layout(binding = 5) uniform sampler2D lines;
layout(binding = 6) uniform sampler2D strands;
layout(binding = 7) uniform sampler2D curve;
layout(binding = 8) uniform sampler2D broken;
layout(binding = 9) uniform sampler2D stoneShape;
layout(binding = 10) uniform sampler2D stoneLight;
layout(binding = 11) uniform sampler2D stoneseams;
layout(binding = 12) uniform sampler2D stone;
layout(binding = 13) uniform sampler2D beadTile;
layout(binding = 14) uniform sampler2D noise;
layout(binding = 15) uniform sampler2D nextShape;
layout(binding = 16) uniform sampler2D nextLight;
layout(binding = 17) uniform sampler2D nextSeams;

// What lies behind the ice: the ground, or the stone embedded in it when there is a stone core left.
vec3 gEmbedded = vec3(0.0);
float gEmbed = 0.0;
vec3 beneath(vec2 uv) {
	vec3 bg = texture(ground, uv).rgb;
	if (gEmbed > 0.0) bg = mix(bg, gEmbedded, gEmbed);
	return bg;
}

const vec2 FIELD = vec2(2.5, 1.7);

vec3 crystals(vec2 uv) { return texture(frostTile, (fract(uv) * 512.0 + 8.0) / 528.0).rgb; }    // feathers, grain, cracks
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
	return vec3(beneath( (at + off * 0.995) / FIELD).r, beneath( (at + off) / FIELD).g, beneath( (at + off * 1.005) / FIELD).b);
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
	vec3 far = beneath( uv + vec2(side.x, -side.y) * 0.020).rgb;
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
	vec3 inside = beneath( (at - lean * 0.13) / FIELD).rgb * (0.95 - 0.30 * side * smoothstep(0.4, -0.8, g.y));
	inside = mix(inside, vec3(0.62, 0.82, 0.95), 0.16 + 0.22 * side * side);
	inside += vec3(0.34, 0.42, 0.46) * smoothstep(0.45, 1.0, dot(lean, normalize(vec2(0.35, 0.94))));
	inside += vec3(0.95) * smoothstep(0.24, 0.08, length(lean - vec2(-0.42, -0.30)));
	return mix(colour, clamp(inside, 0.0, 1.0), (1.0 - smoothstep(-0.0012, 0.0012, w)) * smoothstep(-0.016, 0.004, away(p)));   // it melts into the wall it hangs from
}


vec3 iceMain(vec2 uv) {
	vec2 at = uv * FIELD;
	vec2 e = vec2(0.012, 0.0);
	vec2 broad = at * 0.42 + 0.13;
	vec3 s0 = upper(shape, uv), s1 = lower(shape, uv);
	float h = s0.r * 0.22, d = (s0.g - 0.5) * 0.16;
	vec3 n = vec3(s0.b * 2.0 - 1.0, s1.r * 2.0 - 1.0, 0.0);
	n.z = sqrt(max(1.0 - dot(n.xy, n.xy), 0.0));
	float cover = clamp(0.5 - d / max(fwidth(d), 1e-5), 0.0, 1.0);

	// Behind the digit: its soft shadow, and the blue light it lets through in the middle of it.
	vec3 behind = beneath( uv).rgb;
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
			float up = side.y * mix(1.0, 0.35, veins);                                   // clear ice hands light on to its undersides too
			vec3 wallColour = mix(vec3(0.010, 0.170, 0.360), vec3(0.200, 0.500, 0.760), clamp(0.40 + 0.55 * up + 0.10 * (mark.r - 0.5) * 6.2, 0.0, 1.0));
			wallColour = mix(wallColour, beneath( uv + side * vec2(1.0, -1.0) * 0.012).rgb, 0.18);
			wallColour = mix(wallColour, vec3(0.52, 0.76, 0.92) * (0.78 + 0.22 * up), 0.62 * pale);
			if (clear > 0.0) {
				vec2 even = normalize(lower(curve, q / FIELD).rg * 2.0 - 1.0 + 1e-4);        // the wall without its small wobbles, or it would tear what is behind
				vec3 outward = vec3(even, 0.0);
				float t = s, way, lost;
				vec2 off = through(at, q - outward.xy * 0.004, t, refract(looking(), outward, 1.0 / ICE), way, lost);
				vec3 glass = bent(at, off) * exp(-way * vec3(1.9, 0.55, 0.20)) * (0.86 + 0.20 * up) + vec3(0.03, 0.06, 0.08) + vec3(0.10, 0.13, 0.15) * max(up, 0.0);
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
				} else wallColour = mix(wallColour, mix(beneath( uv).rgb, vec3(0.70, 0.87, 0.96), 0.34 + 0.40 * rim), turned * turned * 0.90 * veins);
				wallColour *= 1.0 - 0.22 * leaving * veins;
			}
			if (inner > 0.0) wallColour = lantern(wallColour, 0.55 - 0.20 * s);
			back = mix(back, wallColour, hit);
		}
	}
	if (cover <= 0.0) return wet > 0.0 ? drops(at, back) : back;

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
		seen += vec3(beneath( q + off * 0.05).r, beneath( q).g, beneath( q - off * 0.05).b);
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
	if (inner > 0.0) ice = lantern(ice, 0.42 + 0.58 * exp(min(d, 0.0) / 0.050) * (1.0 - 0.5 * roll));
	vec3 lamp = clamp(vec3(0.92, 0.97, 1.0) * shine * 0.55 + edgeLight.rgb * edge, 0.0, 1.0);
	ice = 1.0 - (1.0 - clamp(ice, 0.0, 1.0)) * (1.0 - lamp);
	return mix(back, ice, cover);

}

vec3 tileStone(vec2 p) { return texture(stone, (fract(p) * 512.0 + 8.0) / 528.0).rgb; }
vec3 tileBead(vec2 p) { return texture(beadTile, (fract(p) * 512.0 + 8.0) / 528.0).rgb; }
vec3 tileNoise(vec2 p) { return texture(noise, (fract(p) * 256.0 + 8.0) / 272.0).rgb; }

vec3 stoneAlbedo(vec3 t, float phash, float dampAmt) {
	float h = t.r;
	float tone = clamp(0.08 + 1.02 * h + 0.20 * (phash - 0.5) + 0.16 * (t.b - 0.32), 0.0, 1.0);
	vec3 base = mix(darkStone.rgb, lightStone.rgb, tone);
	base *= 0.86 + 0.28 * phash;                                 // each plate its own slight tone
	float pit = (1.0 - smoothstep(0.22, 0.62, h)) * smoothstep(0.20, 0.70, t.b);
	base *= 1.0 - 0.38 * pit;                                    // vesicle pits are deep and dark, not soft blotches
	float fleck = smoothstep(0.66, 0.96, t.g);
	vec3 warm = mix(vec3(0.74, 0.71, 0.64), vec3(0.66, 0.72, 0.79), phash);
	base = mix(base, warm, fleck * 0.48);
	base *= 1.0 - 0.42 * dampAmt * t.b;                          // wet stone is darker, most where porous
	base *= 1.0 - 0.16 * dampAmt;
	return base;
}

// A cheap plain stone colour under a lifted point, for beads, specks and the embedded stone behind the ice.
vec3 surfaceAt(vec2 p) {
	vec2 u = p / FIELD;
	vec3 g = texture(ground, u).rgb;
	vec3 s0 = upper(stoneShape, u);
	if ((s0.g - 0.5) * 0.16 >= 0.0) return g;
	vec3 t = tileStone(p * stoneScale);
	float phash = upper(stoneseams, u).b;
	vec3 alb = stoneAlbedo(t, phash, damp);
	vec3 L = normalize(sunDir.xyz);
	vec3 n = normalize(vec3(s0.b * 2.0 - 1.0, lower(stoneShape, u).r * 2.0 - 1.0, 0.75));
	float ndl = max(dot(n, L), 0.0);
	vec3 c = alb * (skyTint.rgb * skyTint.a * 1.15 + sunTint.rgb * sunDir.w * (0.25 + 0.75 * ndl) * 1.15);
	return mix(g, c, 1.0);
}

vec3 stoneBody(vec2 uv, vec2 at, vec3 s0, vec3 s1, float d, float sdist, float swidth, float phash, vec3 t, float cover, float wet) {
	// Height: the tile's R, with the seams cut in as recessed grooves, so the sun rakes and shades them.
	float groove = (1.0 - smoothstep(0.0, max(swidth, 0.0015), abs(sdist))) * 0.012 * clamp(crust, 0.0, 1.0);
	vec2 e = vec2(0.005, 0.0);
	vec2 stp = at * stoneScale;
	float amp = relief * 0.070;
	float h0 = t.r * amp - groove;
	float hx = tileStone(stp + e * stoneScale).r * amp;
	float hy = tileStone(stp + e.yx * stoneScale).r * amp;
	float s0x = (upper(stoneseams, uv + e / FIELD).r - 0.5) * 0.06;
	float s0y = (upper(stoneseams, uv + e.yx / FIELD).r - 0.5) * 0.06;
	float gx = (1.0 - smoothstep(0.0, max(swidth, 0.0015), abs(s0x))) * 0.012 * clamp(crust, 0.0, 1.0);
	float gy = (1.0 - smoothstep(0.0, max(swidth, 0.0015), abs(s0y))) * 0.012 * clamp(crust, 0.0, 1.0);
	hx -= gx; hy -= gy;
	vec3 n = normalize(vec3((h0 - hx) / e.x, -(h0 - hy) / e.x, 1.0));
	// Keep the digit's own rounded form underneath the grain.
	vec2 baseN = vec2(s0.b * 2.0 - 1.0, s1.r * 2.0 - 1.0);
	n = normalize(vec3(n.xy * 0.90 + baseN * 0.28, n.z));

	vec3 alb = stoneAlbedo(t, phash, wet);
	float grooveDark = 1.0 - smoothstep(0.0, max(swidth * 0.9, 0.002), abs(sdist));
	float occ = 1.0 - 0.42 * grooveDark;                          // the recessed seam is in its own shadow
	occ *= 0.68 + 0.32 * smoothstep(0.18, 0.62, t.r);             // pits and low spots hold less sky light
	occ *= 0.86 + 0.14 * (1.0 - smoothstep(0.30, 0.75, t.b));
	vec3 L = normalize(sunDir.xyz);
	float ndl = max(dot(n, L), 0.0);
	// A raking key light plus sky fill: the relief only reads if the dark and light faces differ.
	float key = 0.10 + 0.95 * ndl;
	vec3 col = alb * (skyTint.rgb * skyTint.a * (0.92 + 0.55 * max(n.y, 0.0)) * occ + sunTint.rgb * sunDir.w * key * 1.62 * occ);

	// Matte dry basalt has a very low specular; damp sharpens the lobe and adds a thin Fresnel rim (no clear coat).
	vec3 V = vec3(0.0, 0.0, 1.0);
	vec3 H = normalize(L + V);
	float wetness = clamp(wet, 0.0, 1.0) * (1.0 - 0.55 * clamp(rime, 0.0, 1.0));
	float shin = mix(9.0, 210.0, wetness);
	float spec = pow(max(dot(n, H), 0.0), shin) * mix(0.055, 0.85, wetness) * sunDir.w * (0.35 + 0.65 * occ);
	float fres = pow(1.0 - max(dot(n, V), 0.0), 4.0) * 0.46 * wetness;
	col += sunTint.rgb * (spec + fres) * mix(vec3(0.65), vec3(1.0), ndl);
	// The wet film mirrors the sky at grazing angles: a broad soft sheen, not a clear coat.
	vec3 skyMirror = mix(skyTint.rgb * skyTint.a, vec3(0.72, 0.82, 0.95), 0.25);
	col += skyMirror * wetness * 0.30 * pow(1.0 - max(dot(n, V), 0.0), 2.5) * (0.45 + 0.55 * max(n.y, 0.0));
	col += skyMirror * wetness * 0.10 * (0.35 + 0.65 * max(n.y, 0.0));

	// Molten seams: emissive from inside the groove, orange at the centre and darker at the walls, with the lava's grain and spill.
	if (molten > 0.0) {
		float centre = smoothstep(swidth * 1.15, 0.0, abs(sdist));
		float breathe = 1.0 + 0.08 * sin(clock * 6.2831853 / 9.0);          // period 9 s: divides the hour (3600/9 = 400)
		float grain = tileNoise(at * 4.7 + vec2(0.0, clock * 0.02)).r;
		float thickness = clamp(sdist * 0.0 + 1.0, 0.0, 1.0);
		vec3 wall = vec3(0.42, 0.085, 0.015);
		vec3 hot = seamColour.rgb * (0.55 + 0.45 * grain);
		vec3 glow = mix(wall, hot, pow(centre, 0.65)) * (0.25 + 0.95 * centre) * molten * breathe * (0.75 + 0.25 * thickness);
		float spill = lower(stoneLight, uv).r * 0.45 + upper(stoneLight, uv).b * 0.25;
		col += seamColour.rgb * spill * 0.45 * molten * breathe;
		col = mix(col, col + glow * 1.35, smoothstep(0.0, 0.8, centre * molten + 0.15 * spill));
	}

	// Moss: optional matte green-grey stipple in the pits, 0..0.6, not wired to data.
	if (moss > 0.0) {
		float visible = smoothstep(0.15, 0.5, matte) * smoothstep(0.9, 0.45, damp) * clamp(core, 0.0, 1.0);
		vec3 fz = crystals(at * 1.9 + 0.37);
		float lie = smoothstep(0.55, 0.9, t.b) * (0.5 + 0.5 * fz.g) * visible;
		vec3 green = mix(vec3(0.31, 0.42, 0.23), vec3(0.49, 0.60, 0.33), clamp(fz.r, 0.0, 1.0));
		col = mix(col, green, clamp(lie * moss, 0.0, 0.6));
	}
		return col;
	}

	// The basalt lit and textured as the solid stone, at a shifted point: what sits behind the ice skin (parallax).
	vec3 rockAt(vec2 p) {
		vec2 u = p / FIELD;
		vec3 s0 = upper(stoneShape, u), s1 = lower(stoneShape, u);
		vec3 se0 = upper(stoneseams, u), se1 = lower(stoneseams, u);
		float sdist = (se0.r - 0.5) * 0.06;
		float swidth = max(se0.g * 0.06, 0.0015);
		vec3 tile = tileStone(p * stoneScale);
		float wetRock = damp * (1.0 - 0.80 * clamp(rime, 0.0, 1.0));
		return stoneBody(u, p, s0, s1, (s0.g - 0.5) * 0.16, sdist, swidth, se0.b, tile, 1.0, wetRock);
	}

	// Clear ice over what is behind (the embedded stone, then the ground): the ice look's refraction without its pale
	// wash and full fur, so the bent grid and the dark rock inside stay readable in the half-frozen state.
	vec3 clearIce(vec2 uv) {
		vec2 at = uv * FIELD;
		vec2 e = vec2(0.012, 0.0);
		vec2 broad = at * 0.42 + 0.13;
		vec3 s0 = upper(shape, uv), s1 = lower(shape, uv);
		if ((s0.g - 0.5) * 0.16 >= 0.0) return beneath(uv);
		float h = s0.r * 0.22, d = (s0.g - 0.5) * 0.16;
		vec3 n = vec3(s0.b * 2.0 - 1.0, s1.r * 2.0 - 1.0, 0.0);
		n.z = sqrt(max(1.0 - dot(n.xy, n.xy), 0.0));
		float wall = 1.0 - n.z;
		float cloud = (crystals(broad).r - 0.5) * 6.2;
		vec2 wave = vec2(crystals(broad + e).r - crystals(broad - e).r, crystals(broad - e.yx).r - crystals(broad + e.yx).r);

		float roll = 0.0;
		if (bevel > 0.0005) {
			float depth = mix(-d, lower(curve, uv).b * 0.2, smoothstep(0.045, 0.070, -d));
			roll = clamp(1.0 - depth / bevel, 0.0, 1.0);
			vec2 wide = vec2(0.036, 0.0) / FIELD;
			vec2 up_ = vec2(lower(curve, uv + wide).b - lower(curve, uv - wide).b, lower(curve, uv + wide.yx * FIELD.x / FIELD.y).b - lower(curve, uv - wide.yx * FIELD.x / FIELD.y).b) * 0.2 / 0.072;
			roll *= mix(1.0, smoothstep(0.0, 0.95, length(up_)), smoothstep(0.004, 0.030, depth));
			roll = sin(1.5707963 * roll * roll * (1.7 - 0.7 * roll));
		}
		vec2 over = normalize(lower(curve, uv).rg * 2.0 - 1.0 + 1e-4);
		vec3 round_ = vec3(over * roll, sqrt(max(1.0 - roll * roll, 0.0)));
		vec3 front = normalize(vec3((upper(curve, uv).rg * 2.0 - 1.0) * LENS * (1.0 - roll) + round_.xy * mix(1.1, 0.45, smoothstep(0.056, 0.120, bevel)), -max(round_.z, 0.25)));
		float leaves = 0.0, wayOut = 0.0, mirror = 0.0;
		vec2 to = through(at, at, leaves, refract(looking(), front, 1.0 / ICE), wayOut, mirror);
		vec3 lens = bent(at, to) * exp(-wayOut * vec3(1.10, 0.28, 0.02));
		lens = mix(lens * 1.14 + vec3(0.008, 0.030, 0.045), vec3(0.52, 0.76, 0.92), 0.30 * mirror);
		lens *= 1.0 - 0.42 * (smoothstep(0.90, 0.985, leaves) - smoothstep(0.985, 1.0, leaves));
		// A breath of blue depth: far below the ice look's pale wash, so the rock and the grid stay legible.
		float thick = clamp(h / 0.12, 0.0, 1.0);
		lens *= mix(vec3(0.97, 0.99, 1.0), vec3(0.86, 0.94, 1.0), thick * 0.55);
		lens += vec3(0.012, 0.030, 0.045) * thick * 0.8;
		vec3 m = normalize(vec3(n.xy - wave * 0.9, n.z + 0.02));
		if (roll > 0.0) {
			vec2 side = vec2(over.x, -over.y);
			lens = lit(lens, vec3(round_.x - wave.x * 0.12, -round_.y - wave.y * 0.12, round_.z), gloss * 0.85);
			lens = mix(lens, turning(uv, side), smoothstep(0.62, 1.0, roll) * 0.8);
		}
		vec3 gleam = normalize(vec3(-0.50, 0.62, 0.60));
		float shine = pow(max(dot(m, gleam), 0.0), 30.0) * 0.55;
		float edge = smoothstep(0.24, 0.86, wall) * (0.62 + 0.38 * n.y) * edgeLight.a * 0.8;
		edge *= 1.0 - smoothstep(0.0, 0.5, roll);
		vec3 lamp = clamp(vec3(0.92, 0.97, 1.0) * shine + edgeLight.rgb * edge, 0.0, 1.0);
		lens = 1.0 - (1.0 - clamp(lens, 0.0, 1.0)) * (1.0 - lamp * 0.85);
		return lens;
	}

	// Simplified stone for the incoming number of a crumble: its body and seams only.
vec3 nextStone(vec2 uv, vec2 at) {
	vec3 n0 = upper(nextShape, uv), n1 = lower(nextShape, uv);
	if ((n0.g - 0.5) * 0.16 >= 0.0) return texture(ground, uv).rgb;
	vec3 ns = upper(nextSeams, uv);
	float sd = (ns.r - 0.5) * 0.06;
	vec3 t = tileStone(at * stoneScale);
	vec3 alb = stoneAlbedo(t, ns.b, damp);
	vec3 L = normalize(sunDir.xyz);
	vec3 n = normalize(vec3(n0.b * 2.0 - 1.0, n1.r * 2.0 - 1.0, 0.78));
	float ndl = max(dot(n, L), 0.0);
	vec3 col = alb * (skyTint.rgb * skyTint.a + sunTint.rgb * sunDir.w * (0.25 + 0.75 * ndl));
	float centre = smoothstep((ns.g * 0.06) * 1.15, 0.0, abs(sd));
	col = mix(col, col + seamColour.rgb * centre * molten * (0.6 + 0.4 * tileNoise(at * 4.7).r), molten);
	return col;
}

void main() {
	vec2 uv = qt_TexCoord0, at = uv * FIELD;
	vec3 behind0 = texture(ground, uv).rgb;
	// A faint shimmer over the hot seams, like the lava's; only while it glows.
	if (molten > 0.05 && shimmer > 0.0) {
		vec2 a = vec2(at.x * 0.52, at.y * 0.80 + clock * 0.25);
		vec2 b = vec2(at.x * 1.13 + 0.37, at.y * 1.70 + clock * 0.55);
		vec2 ea = vec2(0.012, 0.0);
		float gx = tileNoise(a + ea).b - tileNoise(a - ea).b + 0.5 * (tileNoise(b + ea).b - tileNoise(b - ea).b);
		float gy = tileNoise(a + ea.yx).b - tileNoise(a - ea.yx).b;
		behind0 = texture(ground, uv + vec2(gx, gy * 0.5) * shimmer * 0.08 * molten).rgb;
	}

	vec3 s0 = upper(stoneShape, uv), s1 = lower(stoneShape, uv);
	float h = s0.r * 0.22, d = (s0.g - 0.5) * 0.16;
	float cover = clamp(0.5 - d / max(fwidth(d), 1e-5), 0.0, 1.0);
	vec3 n3 = vec3(s0.b * 2.0 - 1.0, s1.r * 2.0 - 1.0, 0.0);
	n3.z = sqrt(max(1.0 - dot(n3.xy, n3.xy), 0.0));

	vec3 se0 = upper(stoneseams, uv), se1 = lower(stoneseams, uv);
	float sdist = (se0.r - 0.5) * 0.06;
	float swidth = max(se0.g * 0.06, 0.0015);
	float phash = se0.b;
	float sthick = se1.r * 0.06;
	float reachv = se1.g;

	vec3 tile = tileStone(at * stoneScale);
	float stoneNoise = clamp(tile.r + 0.30 * smoothstep(0.70, 0.98, tile.g) + 0.10 * tile.b, 0.0, 1.2);
	// Core fade: not an alpha fade. Thick centres and plate middles survive longest and break into specks.
	float spec = clamp(core * 1.35 - (1.0 - reachv) * 0.65 - (1.0 - stoneNoise) * 0.38, 0.0, 1.0);
	float present = smoothstep(0.0, 0.12, spec);

		vec3 col = behind0;
		if (cover > 0.0 && core > 0.0) {
			vec3 stoneCol = stoneBody(uv, at, s0, s1, d, sdist, swidth, phash, tile, cover, damp);
			col = mix(behind0, stoneCol, cover * present);

			// Beads: a small lens in every spot whose threshold the temperature has passed.
			if (beads > 0.0 && present > 0.01) {
				vec3 L3 = normalize(sunDir.xyz);
				vec2 sunScreen = vec2(L3.x, -L3.y);
				float shadow = 0.0;
				for (int i = 1; i <= 3; i++) {
					float hb = tileBead((at + sunScreen * 0.011 * float(i)) * beadScale).r;
					shadow = max(shadow, hb * (1.0 - 0.24 * float(i)));
				}
				col *= 1.0 - 0.56 * shadow * (0.40 + 0.60 * sunDir.w) * present;
				vec3 bt = tileBead(at * beadScale);
				if (bt.r > 0.003) {
					float rdist = sqrt(max(1.0 - bt.r * bt.r, 0.0));
					float nearSeam = smoothstep(0.020, 0.0, abs(sdist));
					float gth = clamp(bt.g * (1.0 + 0.55 * (1.0 - nearSeam) + 0.40 * (1.0 - tile.b)), 0.0, 1.0);
					float grow = clamp((beads - gth) / 0.12, 0.0, 1.0);
					float mask = (1.0 - smoothstep(grow * 0.75, grow, rdist)) * step(0.001, grow) * present;
					if (mask > 0.001) {
						vec2 e = vec2(0.0020, 0.0);
						vec2 bq = at * beadScale;
						vec2 g = vec2(tileBead(bq + e).r - tileBead(bq - e).r, tileBead(bq + e.yx).r - tileBead(bq - e.yx).r);
						vec2 bn = clamp(-g * 20.0 * bt.r, -0.92, 0.92);
						vec3 bn3 = vec3(bn, sqrt(max(1.0 - dot(bn, bn), 0.0)));
						vec2 shift = bn * 0.038 * (0.35 + 0.65 * grow);
						vec3 below = surfaceAt(at + shift);
						float edge = smoothstep(0.70, 1.0, rdist);
						float rim = smoothstep(0.48, 0.86, rdist) * (1.0 - smoothstep(0.90, 1.0, rdist));
						vec3 lens = below * (0.90 + 0.20 * bt.r) * (1.0 - 0.62 * edge);
						lens = mix(lens, skyTint.rgb * (0.55 + 0.45 * sunDir.w), 0.08 + 0.34 * edge);
						float rimSun = pow(max(1.0 - bn3.z, 0.0), 1.5) * smoothstep(0.10, 0.80, dot(bn3, normalize(L3 + vec3(0.0, 0.0, 0.6))));
						lens += sunTint.rgb * (rim * rimSun * 0.75 + 0.16 * bt.r) * sunDir.w;
						float frozen = smoothstep(0.0, 0.16, rime * 0.85 - bt.b * 0.92 - 0.24 * (1.0 - nearSeam));
						vec3 white = vec3(0.88, 0.94, 0.98) * (0.72 + 0.34 * max(dot(bn3, L3), 0.0));
						vec3 beadCol = mix(lens, white, frozen);
						vec3 V = vec3(0.0, 0.0, 1.0);
						vec3 H = normalize(L3 + V);
						float dotSpec = pow(max(dot(bn3, H), 0.0), 80.0) * sunDir.w * 3.4 * (1.0 - 0.35 * frozen);
						dotSpec += pow(max(dot(bn3, H), 0.0), 12.0) * 0.10 * sunDir.w;
						beadCol += sunTint.rgb * dotSpec;
						col = mix(col, beadCol, mask);
					}
				}
			}

			// Runner: one bead creeping down a stroke, with its darker wet trail drying behind it.
			if (trail.w > 0.0) {
				float tx = abs(at.x - trail.x);
				float ty = smoothstep(trail.y - 0.02, trail.y + 0.01, at.y) * (1.0 - smoothstep(trail.z - 0.01, trail.z + 0.02, at.y));
				float band = smoothstep(0.040, 0.012, tx) * ty * trail.w * present * cover;
				col *= 1.0 - 0.74 * band;
				col += vec3(0.10, 0.14, 0.17) * band * smoothstep(0.25, 0.9, n3.y);
				float glint = smoothstep(0.018, 0.0, abs(at.x - trail.x + 0.007)) * ty * trail.w * present * cover;
				col += vec3(0.58, 0.70, 0.79) * glint * 0.42 * smoothstep(0.30, 0.95, n3.y);
			}
			if (runner.w > 0.0) {
				vec2 rp = at - runner.xy;
				float rr = length(rp) / max(runner.z, 1e-4);
				float m = (1.0 - smoothstep(0.80, 1.0, rr)) * runner.w * present;
				if (m > 0.001) {
					vec3 bn3 = vec3(normalize(rp + 1e-5) * clamp(rr, 0.0, 0.95), sqrt(max(1.0 - rr * rr, 0.0)));
					vec3 below = surfaceAt(at + bn3.xy * runner.z * 0.45);
					float dome = sqrt(max(1.0 - rr * rr, 0.0));
					vec3 bc = below * (0.50 + 0.20 * dome) + skyTint.rgb * skyTint.a * (0.30 + 0.45 * dome);
					bc += sunTint.rgb * pow(max(dot(bn3, normalize(normalize(sunDir.xyz) + vec3(0.0, 0.0, 1.0))), 0.0), 60.0) * sunDir.w * 3.2;
					float hl = smoothstep(0.30, 0.0, length(rp / max(runner.z, 1e-4) - vec2(-0.30, -0.34)));
					bc += vec3(1.0, 0.98, 0.95) * hl * 0.85;
					float ring = smoothstep(0.76, 0.96, rr) * (1.0 - smoothstep(0.94, 1.0, rr));
					col = mix(col, bc * 0.35, m * ring * 0.85);
					col = mix(col, bc, m);
				}
			}
		}

		// Sparkle: two or three glints an 8 s window, on flecks and frozen beads, driven by a hash so it needs no state.
		if (rime > 0.05 && core > 0.05) {
			float window = floor(clock / 8.0);
			float u = fract(clock / 8.0) * 8.0;
			float env = u < 0.6 ? sin(3.14159 * u / 0.6) : 0.0;
			if (env > 0.001) {
				float glint = 0.0;
				for (int k = 0; k < 3; k++) {
					float id = window * 3.0 + float(k);
					vec2 pos = vec2(mix(inkBox.x, inkBox.y, fract(sin(id * 127.1) * 43758.5)), mix(inkBox.z, inkBox.w, fract(sin(id * 311.7) * 24634.6)));
					float dr = length(at - pos);
					float spot = smoothstep(0.045, 0.0, dr);
					vec3 t = tileStone(at * stoneScale);
					float fleck = smoothstep(0.66, 0.96, t.g);
					float bb = tileBead(at * beadScale).r;
					float fz = crystals(at * 1.15 + 0.2).r;
					glint = max(glint, spot * env * (fleck + 0.45 * step(0.3, bb) * smoothstep(0.3, 0.7, rime) + 0.35 * smoothstep(0.55, 0.85, fz) * rime));
				}
				col += vec3(0.95, 0.98, 1.0) * glint * 0.65 * cover;
			}
		}

		// Ice skin: the ice code with the same weather, growing in from the edges and seams; while the stone core is
		// still there, a clearer lens over the embedded basalt takes over so the rock and the bent grid show through.
		if (skin > 0.0) {
			gEmbed = 0.0;
			gEmbedded = vec3(0.0);
			if (core > 0.0) {
				vec2 p = FIELD * 0.5 + (at - FIELD * 0.5 - deep * 1.15) * 1.45;
				float inside = 1.0 - smoothstep(-0.02, 0.03, (upper(stoneShape, p / FIELD).g - 0.5) * 0.16);
				if (inside > 0.0) {
					vec2 blur = vec2(0.004, 0.0);
					vec3 rock = rockAt(p) * 2.0 + rockAt(p + blur) + rockAt(p - blur) + rockAt(p + blur.yx) + rockAt(p - blur.yx);
					rock = rock / 6.0 * 0.94;                                                       // slightly soft, seen through ice
					vec3 tt = tileStone(p * stoneScale);
					float sn = clamp(tt.r * 0.80 + 0.35 * smoothstep(0.66, 0.96, tt.g) + 0.20 * tt.b, 0.0, 1.0);
					float rv = lower(stoneseams, p / FIELD).g;
					float keep = core * 1.45 - (1.0 - rv) * 0.40 - (1.0 - sn) * 1.00;
					gEmbedded = rock;
					gEmbed = smoothstep(0.0, 0.14, keep) * inside * (1.0 - smoothstep(-0.012, 0.012, d));
				}
			}
			vec3 iceCol = iceMain(uv);
			float clearAmt = smoothstep(0.08, 0.45, core) * smoothstep(0.02, 0.25, skin);
			iceCol = mix(iceCol, clearIce(uv), clearAmt);
			iceCol = mix(iceCol, vec3(0.62, 0.78, 0.90), (1.0 - clamp(clarity, 0.0, 1.0)) * 0.03 * smoothstep(0.0, 0.3, skin));
			vec3 v = texture(strands, uv).rgb;
			float fur = max(v.r * 0.55, v.g);
			float grow = pow(max(skin, 0.0), 0.80) * 2.60;
			float m = smoothstep(0.0, 0.10, grow - reachv + fur * 0.05 * rime);
			col = mix(col, iceCol, m);
		}

		// Frost fur and opened cracks, after the ice so they feather across both: needles from the edges (veins.png)
		// and along the seams (lines.png), never a uniform coat of dots. Off as the core goes, where the ice look takes over.
		if (rime > 0.0 && core > 0.02) {
			vec3 vv = texture(strands, uv).rgb;
			vec3 fz = crystals(at * 1.15 + 0.2);
			float plume = drawn(at * 0.82 + 0.21).r;
			float nearEdge = exp(min(d, 0.0) / 0.030);
			float fur = (smoothstep(0.08, 0.52, vv.r) * 1.00 + smoothstep(0.12, 0.60, vv.g) * 0.65) * nearEdge * 0.80;
			float seam = abs(sdist);
			float seamOn = smoothstep(0.42, 0.72, crystals(at * 0.55 + 0.37).r);
			float front = rime * (0.006 + 0.010 * reach) * (0.55 + 0.45 * fz.r) - seam;
			float seamFur = smoothstep(0.0, 0.007, front) * seamOn * smoothstep(0.20, 0.66, plume) * 0.40;
			float halfW = swidth * (0.85 + 0.60 * crackWiden) + 0.0012 * crackWiden;
			float crack = smoothstep(halfW, halfW * 0.30, seam) * crackWiden * seamOn * (0.15 + 0.45 * smoothstep(0.18, 0.62, plume));
			float upFace = smoothstep(0.55, 0.97, n3.y) * rime * 0.06 * (0.35 + 0.65 * plume);
			float amount = clamp(fur * smoothstep(0.08, 0.65, rime) + seamFur + crack + upFace, 0.0, 1.0);
			amount *= cover * smoothstep(0.03, 0.22, core);
			amount *= 0.55 + 0.45 * smoothstep(0.25, 0.75, fz.r + 0.35 * plume);
			float L3 = max(dot(n3, normalize(sunDir.xyz + vec3(0.0, 0.35, 0.25))), 0.0);
			vec3 frostCol = mix(vec3(0.72, 0.81, 0.89), vec3(0.96, 0.985, 1.0), clamp(0.30 + 0.70 * L3, 0.0, 1.0));
			col = mix(col, frostCol, amount * 0.92);
		}

	// Number change: a crumble dissolve, the old digit sinking below a threshold of its own height from the seams out
	// while the new one rises; the front is a thin wet dark line with a bright rim.
	if (swap > 0.0) {
		float frontOld = swap * 1.20 - 0.10;
		float frontNew = (1.0 - swap) * 1.20 - 0.10;
		float hOld = s0.r * 0.78 + phash * 0.22;
		float hNewRaw = upper(nextShape, uv).r * 0.78 + upper(nextSeams, uv).b * 0.22;
		float oldKeep = smoothstep(frontOld - 0.06, frontOld + 0.06, hOld);
		float newShow = smoothstep(frontNew - 0.06, frontNew + 0.06, hNewRaw);
		vec3 incoming = nextStone(uv, at);
		float line = smoothstep(0.055, 0.0, abs(hNewRaw - frontNew)) * newShow * (1.0 - oldKeep * 0.4);
		col = mix(col, incoming, newShow * (1.0 - oldKeep));
		col = mix(col, col * vec3(0.62, 0.64, 0.68), line * 0.7);                 // wet dark front
		col += vec3(0.9, 0.94, 0.98) * smoothstep(0.02, 0.0, abs(hNewRaw - frontNew - 0.03)) * newShow * 0.35;
		col = mix(col, col, oldKeep);                                   // old stays where oldKeep
		float onlyOld = oldKeep * (1.0 - newShow);
		col = mix(incoming, col, onlyOld + (1.0 - newShow) * oldKeep);
		// Where neither is present, fall back to the ground.
		float any = max(oldKeep * cover, newShow * clamp(0.5 - (upper(nextShape, uv).g - 0.5) * 0.16 / max(fwidth((upper(nextShape, uv).g - 0.5) * 0.16), 1e-5), 0.0, 1.0));
		if (any <= 0.0) col = behind0;
	}
	fragColor = vec4(col, 1.0) * qt_Opacity;
}
