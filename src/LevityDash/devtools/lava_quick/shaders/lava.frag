#version 440
// Lava digits in one pass: round glowing liquid with a sun-like grain, cooled crust, one running drip per digit, the light it spills
// and the hot air above it bending what is behind. Everything that only changes with the number is baked into `shape` and `light`
// (two halves each, see ../README.md), so a frame costs a dozen texture reads and no blur.
layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;

layout(std140, binding = 0) uniform buf {
	mat4 qt_Matrix;
	float qt_Opacity;
	float time;       // seconds, for the grain
	float rise;       // 0..1, repeating: how far the hot air has risen
	float shimmer;    // strength of the bend, 0 = off
	float heat;       // 0..1 brightness of the core
	vec4 roots;       // x, y of the two drips' roots, in field units (field = 2.5 x 1.7)
	vec4 dripA;       // length, bead radius, neck radius, pinch
	vec4 dripB;
	vec4 drops;       // distance fallen and stretch of the two loose drops (stretch 0 = none)
	vec2 beads;       // radius of the loose drops
	vec4 edgeLight;   // colour (sRGB) and strength of the light that wraps round every silhouette, 0 = off
	float churn;      // how fast the skin flows, 0 = still, 1 = the look
	float relief;     // height of the bumps, 0 = smooth
	float melt;       // 0..1 on the way from one number to the next
};
layout(binding = 1) uniform sampler2D ground;
layout(binding = 2) uniform sampler2D shape;
layout(binding = 3) uniform sampler2D light;
layout(binding = 4) uniform sampler2D ripples;
layout(binding = 7) uniform sampler2D bumps;
layout(binding = 5) uniform sampler2D nextShape;
layout(binding = 6) uniform sampler2D nextLight;

const vec2 FIELD = vec2(2.5, 1.7);

vec3 tile(vec2 uv) { return texture(ripples, (fract(uv) * 256.0 + 8.0) / 272.0).rgb; }   // 256 px that repeat, with 8 px of border for the filter
vec3 skinAt(vec2 uv) { return texture(bumps, (fract(uv) * 512.0 + 8.0) / 528.0).rgb; }                 // slope x, slope y, height
vec3 upper(sampler2D t, vec2 uv) { return texture(t, vec2(uv.x, clamp(uv.y, 0.002, 0.998) * 0.5)).rgb; }
vec3 lower(sampler2D t, vec2 uv) { return texture(t, vec2(uv.x, clamp(uv.y, 0.002, 0.998) * 0.5 + 0.5)).rgb; }

// The skin flows: it runs slowly down and turns in wide eddies. Following a flow for long would smear the pattern to threads, so two copies
// of it each follow for one LAP, fade out and start over somewhere else, half a lap apart. Every rate here fits a whole number of times into an hour.
const float LAP = 8.0;
struct Flow { vec2 a, b; float mixed, sharp; };
Flow flowing(vec2 skin) {
	float laps = time / LAP;
	float turn = time * 6.2831853 / 3600.0;
	// Along the contours of a few crossing waves, so nothing piles up. Sines, because a flow read from an 8 bit picture shows its pixels.
	vec4 way = cos(vec4(dot(skin, vec2(8.1, 5.3)) + turn * 90.0, dot(skin, vec2(-6.2, 9.4)) - turn * 71.0, dot(skin, vec2(13.7, -4.1)) + turn * 113.0, dot(skin, vec2(3.9, 14.9)) + turn * 127.0 + 1.7));
	vec2 eddy = way.x * vec2(0.55, -0.84) * 0.022 + way.y * vec2(0.83, 0.55) * 0.022 + way.z * vec2(-0.29, -0.96) * 0.015 + way.w * vec2(0.97, -0.25) * 0.015;
	vec2 speed = (eddy + vec2(0.0, 0.010)) * churn;
	float pa = fract(laps), pb = fract(laps + 0.5);
	Flow f;
	f.a = -speed * (pa - 0.5) * LAP + fract(floor(laps) * vec2(0.38, 0.62));
	f.b = -speed * (pb - 0.5) * LAP + fract(floor(laps + 0.5) * vec2(0.38, 0.62) + 0.31);
	f.mixed = abs(2.0 * pa - 1.0);
	f.mixed = f.mixed * f.mixed * (3.0 - 2.0 * f.mixed);                                                // 0 shows a, 1 shows b
	f.sharp = 1.0 / sqrt(f.mixed * f.mixed + (1.0 - f.mixed) * (1.0 - f.mixed));                        // two patterns averaged are flatter than one
	return f;
}
vec3 skinFlow(Flow f, vec2 on, float scale) {
	return (mix(skinAt(on + f.a * scale), skinAt(on + f.b * scale), f.mixed) - 0.5) * mix(1.0, f.sharp, 0.85) + 0.5;
}

// Deep orange at the rim through orange to a soft yellow core, as the picture shows it (sRGB).
vec3 glowColour(float t) {
	t = clamp(t, 0.0, 1.0);
	vec3 c = mix(vec3(0.70, 0.16, 0.035), vec3(0.93, 0.33, 0.085), smoothstep(0.0, 0.18, t));
	c = mix(c, vec3(0.990, 0.475, 0.140), smoothstep(0.12, 0.34, t));
	c = mix(c, vec3(1.0, 0.635, 0.265), smoothstep(0.30, 0.62, t));
	return mix(c, vec3(1.0, 0.850, 0.560), smoothstep(0.60, 1.0, t));
}

// One drip: height squared of the thread and its bead (xy: gradient/2, z: height squared), and the distance to it in w.
vec4 drip(vec2 p, vec4 d, vec2 loose, float bead) {
	float s = p.y;
	float L = d.x;
	float over = max(L, 0.0);
	float neck = d.z * (1.0 + 0.6 * exp(-max(s, 0.0) / 0.07));
	float b = (s - L) / (2.1 * d.y);
	float run = neck + (d.y - neck) * exp(-b * b) + 0.050 * smoothstep(-0.02, 0.05, L) * exp(-max(s, 0.0) / 0.026);
	float q = (s - 0.66 * L) / 0.045;
	run = max(run - (d.z + 0.004) * d.w * exp(-q * q), 0.0);
	vec4 thread = vec4(p.x, 0.0, run * run - p.x * p.x, abs(p.x) - run);
	if (s > L) {
		float r = length(vec2(p.x, s - L));
		thread = vec4(p.x, s - L, d.y * d.y - r * r, r - d.y);
	}
	thread.z -= 0.1 * (1.0 - smoothstep(-0.14, -0.06, s));
	if (loose.y > 0.0) {
		vec2 o = vec2(p.x * sqrt(loose.y), s - loose.x);
		if (o.y < 0.0) o.y /= loose.y * 1.15;
		float r = length(o);
		if (r - bead < thread.w) thread = vec4(o, bead * bead - r * r, r - bead);
	}
	thread.w = max(thread.w, -0.04 - s);
	return thread;
}

void main() {
	vec2 uv = qt_TexCoord0;
	vec2 at = uv * FIELD;
	vec3 airy = lower(light, uv);                         // near light, hot air, light from round about
	float flow = smoothstep(0.0, 1.0, melt);
	if (melt > 0.0) airy = mix(airy, lower(nextLight, uv), flow);

	// Hot air: ripples rise and bend what is behind, each colour a hair apart, as in the glass shader.
	vec3 behind;
	vec2 shift = vec2(0.0);
	if (shimmer > 0.0 && airy.g > 0.004) {
		vec2 a = vec2(at.x * 0.52, at.y * 0.80 + rise * 2.0);
		vec2 b = vec2(at.x * 1.13 + 0.37, at.y * 1.70 + rise * 5.0);
		vec2 ea = vec2(0.012, 0.0);
		float gx = tile(a + ea).b - tile(a - ea).b + 0.5 * (tile(b + ea).b - tile(b - ea).b);
		float gy = tile(a + ea.yx).b - tile(a - ea.yx).b;
		shift = vec2(gx, gy * 0.5) * shimmer * airy.g;
	}
	if (shift == vec2(0.0)) behind = texture(ground, uv).rgb;
	else behind = vec3(texture(ground, uv + shift * 0.94).r, texture(ground, uv + shift).g, texture(ground, uv + shift * 1.06).b);

	uv += shift * 0.22;                                   // the digits themselves only quiver
	at = uv * FIELD;
	vec3 s0 = upper(shape, uv), s1 = lower(shape, uv), l0 = upper(light, uv);
	float h = s0.r * 0.22, d = (s0.g - 0.5) * 0.16;
	vec3 n = vec3(s0.b * 2.0 - 1.0, s1.r * 2.0 - 1.0, 0.0);
	float h2 = d < 0.0 ? h * h : -0.09 * d;
	float rock = s1.g;
	vec2 crustTilt = l0.rg;
	float crustLeft = 1.0;                                // goes to 0 as the crust sinks back into the liquid

	// Between two numbers the liquid of one drains into the other: their heights squared flow over, with a little extra on the way so the
	// strokes stay joined. The crust sinks first and a new one forms at the end.
	if (melt > 0.0) {
		vec3 t0 = upper(nextShape, uv), t1 = lower(nextShape, uv), m0 = upper(nextLight, uv);
		float g = t0.r * 0.22, e = (t0.g - 0.5) * 0.16;
		float g2 = e < 0.0 ? g * g : -0.09 * e;
		vec2 m = vec2(t0.b * 2.0 - 1.0, t1.r * 2.0 - 1.0);
		float between = 4.0 * flow * (1.0 - flow);
		// weights for the direction: whichever number holds more of the liquid here
		float ha = max(h2, 0.0) * (1.0 - flow), hb = max(g2, 0.0) * flow;
		float share = hb / max(ha + hb, 1e-6);
		h2 = mix(h2, g2, flow) - 0.0008 * between;
		n.xy = mix(n.xy, m, share) * (1.0 - 0.35 * between);
		d = h2 > 0.0 ? -sqrt(h2) * 0.5 : -h2 / 0.09;
		airy.r = mix(airy.r, 0.85 * max(exp(-max(d, 0.0) / 0.026) - 0.07, 0.0), min(between * 1.6, 1.0));
		bool old = melt < 0.5;
		if (!old) { s1 = t1; crustTilt = m0.rg; }
		crustLeft = old ? 1.0 - smoothstep(0.0, 0.34, melt) : smoothstep(0.68, 1.0, melt);
		rock = s1.g * smoothstep(0.0, 0.25, crustLeft);
		l0.b = mix(l0.b, m0.b, flow);
	}

	// The drips flow out of the digit: a smooth maximum of the two heights, squared.
	vec4 a = drip(at - roots.xy, dripA, drops.xy, beads.x), b = drip(at - roots.zw, dripB, drops.zw, beads.y);
	vec4 r = a.w < b.w ? a : b;
	float K = 0.0075;
	float w = clamp(0.5 + 0.5 * (r.z - h2) / K, 0.0, 1.0);
	float H2 = max(max(h2, r.z), mix(h2, r.z, w) + K * w * (1.0 - w) * smoothstep(0.045, 0.0, d));
	h = sqrt(max(H2, 0.0));
	vec2 slope = mix(n.xy, vec2(r.x, -r.y) / max(sqrt(max(r.z, 0.0) + dot(r.xy, r.xy)), 1e-4), w);
	n = vec3(slope, sqrt(max(1.0 - dot(slope, slope), 0.0)));
	// Where this point lies on the skin of the tube, not on the picture: distances are measured round the curve, so the pattern crowds together
	// towards the edges and turns out of sight there.
	float lean = min(length(n.xy), 0.985);
	float bend = asin(lean);
	float tube = mix(0.150, 0.040, w * smoothstep(-0.03, 0.03, d));              // radius of a stroke, or of a drip
	vec2 skin = at + vec2(n.x, -n.y) / max(lean, 1e-4) * tube * 1.6 * (bend - lean);
	Flow f = flowing(skin);
	float slow = (tile(skin * 0.80 - vec2(time * 13.0 / 3600.0, 0.0) * churn).g - 0.5) * 6.2;
	// Heat wells up from below in broad patches that come and go.
	float well = (tile(skin * 0.55 + vec2(time * 31.0, -time * 47.0) / 3600.0 * churn).g + tile(skin * 0.47 + vec2(-time * 37.0, -time * 23.0) / 3600.0 * churn + 0.4).g - 1.0) * 4.4;

	// Real bumps on that skin. They tilt the surface, push the outline in and out, sit in each other's shadow and gather darkness between them.
	const float SCALE = 1.30;                                                    // tiles per unit
	const float TALL = 0.010;                                                      // units
	vec2 on = skin * SCALE;
	vec3 lump = skinFlow(f, on, SCALE);
	float high = lump.b * 2.0 - 1.0;
	float strength = relief * mix(1.0, 0.25, w * smoothstep(-0.03, 0.03, d));    // drips are nearly smooth
	H2 += high * TALL * 0.32 * tube * strength * smoothstep(-0.03, 0.0, H2);
	float grad = max(length(vec2(dFdx(H2), dFdy(H2))), 1e-6);
	float cover = clamp(0.5 + H2 / grad, 0.0, 1.0);
	float rim = smoothstep(0.0, 0.035, h);
	vec2 tilt = (lump.rg * 2.0 - 1.0) * 40.0 * SCALE * TALL * strength;
	vec3 bump = normalize(vec3(n.x - tilt.x * max(n.z, 0.35), n.y + tilt.y * max(n.z, 0.35), n.z + 0.02));
	float shade = 0.0;
	for (int i = 1; i <= 4; i++) {
		float far = float(i) * 0.011;
		shade = max(shade, (skinFlow(f, on + vec2(-0.45, -0.89) * SCALE * far, SCALE).b * 2.0 - 1.0 - high) * TALL - far * 0.42);
	}
	shade = smoothstep(0.0, 0.008, shade) * min(strength, 1.0);
	float hollow = smoothstep(0.25, -0.85, high) * min(strength, 1.0);

	// A round tube: hottest along the top of the stroke, a little towards the upper left, cooling steadily to both sides, most underneath.
	float hh = min(h / 0.158, 1.0);
	float form = pow(clamp(dot(bump, vec3(-0.20, 0.40, 0.894)), 0.0, 1.0), 5.0);
	float turned = pow(clamp(dot(n, vec3(-0.20, 0.40, 0.894)), 0.0, 1.0), 3.0);
	float t = 0.15 + 0.74 * form * (0.55 + 0.45 * hh) - 0.20 * clamp(-n.y * 1.2 - 0.1, 0.0, 1.0);
	t += slow * 0.030 + high * 0.085 * strength + (mix(tile(skin * 1.9 + f.a * 1.9).r, tile(skin * 1.9 + f.b * 1.9).r, f.mixed) - 0.5) * 0.40 * f.sharp + well * 0.075 * churn;
	t += clamp(dot(bump - n, vec3(-0.45, 0.80, 0.40)), -0.55, 0.45) * 0.45;      // light from the upper left rakes over the lumps
	t -= shade * 0.22 + hollow * 0.13;
	t = t * 0.92 + 0.045 + 0.16 * w * smoothstep(-0.02, 0.02, d);
	t = t < 0.17 ? 0.17 + (t - 0.17) * 0.40 : t;            // the coolest parts keep their pattern and never go plain red
	vec3 lava = glowColour(t * heat) * mix(vec3(0.94, 0.72, 0.60), vec3(1.0), rim);

	// Crust: rough dark rock lit from the upper left, still hot where it is thin (cracks and broken edges) and lit by the liquid round it.
	// It stands proud of the liquid, so it throws a soft shadow down and to the right.
	float under = 0.0;
	if (melt <= 0.0) for (int i = 1; i <= 6; i++) under += lower(shape, uv - vec2(0.0042, 0.0072) * float(i) / FIELD).g * (1.25 - 0.16 * float(i));
	under = smoothstep(0.0, 1.0, under / 3.4);
	lava *= mix(vec3(1.0), vec3(0.66, 0.42, 0.34), under * (1.0 - rock));
	if (rock > 0.0) {
		vec3 cn = vec3(crustTilt * 2.0 - 1.0, 0.0);
		cn.z = sqrt(max(1.0 - dot(cn.xy, cn.xy), 0.0));
		float lift = max(s1.b * 0.06 - 0.040 * (1.0 - crustLeft), 0.0);
		float key = max(dot(cn, vec3(-0.62, 0.55, 0.56)), 0.0), cool = max(dot(cn, vec3(0.75, -0.30, 0.55)), 0.0);
		float speck = tile(at * 4.7).r;
		vec3 stone = vec3(0.150, 0.096, 0.078) + key * vec3(0.225, 0.158, 0.125) + cool * vec3(0.030, 0.034, 0.048);
		stone *= (0.80 + 0.40 * speck) * (0.42 + 0.95 * turned);
		stone += vec3(0.62, 0.17, 0.03) * airy.b * (0.72 - 0.60 * cn.z);
		float ember = 1.0 - smoothstep(0.004, 0.021, lift);
		stone = mix(stone, mix(lava, vec3(0.98, 0.42, 0.12), 0.45 * crustLeft), ember * ember);
		lava = mix(lava, stone, rock);
		bump = normalize(mix(bump, cn, rock * crustLeft));
		cover = max(cover, rock * smoothstep(0.6, 1.0, crustLeft));   // it stands out from the outline
	}

	// Edge light: as if a wide soft light stood behind the digit. Where the surface turns away from us it catches it, the top more than the bottom.
	if (edgeLight.a > 0.0) {
		float turn = 1.0 - clamp(bump.z, 0.0, 1.0);
		float wrap = smoothstep(0.42, 0.97, turn) * (0.60 + 0.40 * bump.y) * (1.0 - 0.7 * smoothstep(-0.004, 0.003, d) * (1.0 - w));
		vec3 lamp = edgeLight.rgb * wrap * edgeLight.a;
		lava = 1.0 - (1.0 - clamp(lava, 0.0, 1.0)) * (1.0 - clamp(lamp, 0.0, 1.0));
	}

	// Light spilled on what is behind. The film curve keeps it from ever clipping.
	float close = exp(-max(r.w, 0.0) / 0.030) * 0.10;
	vec3 spill = l0.b * vec3(0.95, 0.150, 0.010) * heat + (airy.r + close) * vec3(0.80, 0.190, 0.012) * heat;
	vec3 back = behind + (1.0 - behind) * (1.0 - exp(-spill * 1.7));
	vec3 c = mix(back, lava, cover);
	fragColor = vec4(c, 1.0) * qt_Opacity;
}
