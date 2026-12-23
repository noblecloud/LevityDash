#version 440
// Borosilicate QML GPU path: liquid glass over a backdrop texture (ShaderEffectSource).
// Port of gpu.py's GLASS shader (Snell pull, per-channel zoom and dispersion, saturate, tint, haze, rims, edge bleed,
// fill) to a ShaderEffect fragment shader in logical pixels, with a 25-tap disc blur instead of mip-mapped taps and
// the squircle Snell table computed analytically (identical to `edgeTable('squircle')` to 1e-6).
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
	float even;
	float rain;
	float rainTime;
	float rainScale;
	float rainQuality;
	float rainSeed;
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

// The bevel height: clip(-sdf / depth), smoothed the way model._geometry does it (three box passes).
float bevelHeight(float d, float depth) {
	float r = max(1.0, floor(max(1.5, depth * 0.22)));
	float sigma = sqrt(r * (r + 1.0));
	float acc = 0.0;
	float wsum = 0.0;
	for (int i = -4; i <= 4; i++) {
		float z = float(i) * 0.6;
		float w = exp(-0.5 * z * z);
		acc += w * clamp(-(d + sigma * z) / depth, 0.0, 1.0);
		wsum += w;
	}
	return acc / wsum;
}

// Snell through the squircle bevel (model.snellProfile, glass index 1.5, slab base 0.3): landing offset in bevel widths.
float snell(float x) {
	float u = 1.0 - clamp(x, 0.0, 1.0);
	float u4 = u * u * u * u;
	float height = pow(max(1.0 - u4, 0.0), 0.25);
	float slope = (u * u * u) / max(pow(max(1.0 - u4, 0.0), 0.75), 1e-6);
	float a = atan(slope);
	float b = asin(clamp(sin(a) / 1.5, -1.0, 1.0));
	return tan(a - b) * (0.3 + height);
}


// ---- rain on the pane ------------------------------------------------------------------------------------------------
// Drops are drawn procedurally in the card's own pixels, so they move with the card, cost nothing when `rain` is 0 and need
// no simulation state. Three things make up a wet pane: resting drops (many fine, few fat), runners (a heavy blunt body that
// sticks and slips down the glass) and what a runner leaves: a path wiped clean of drops, with a broken row of small beads
// that stay where they were shed. There is deliberately no drawn tail: a line behind a round head reads as a tadpole.
// Each drop is a wide-angle lens showing the ground upside down (technique after MetalForge's Rain Glass demo; our own code).
// Sizes are in logical px times `rainScale`.
struct Wet {
	vec2 shift;   // where to read the ground, relative to where the pixel is, through a drop
	float mask;   // 1 inside a drop, 0 on dry glass
	float lit;    // light gathered or mirrored by the drop
	float dark;   // the edge, where the ray is bent out of the scene
	float clear_; // how freshly a runner wiped the glass here
	float deep;   // px in from the edge of the drop this pixel belongs to: where drops touch, the deeper one has it, so they join
};

struct Run {
	float on;     // 0: nothing in this column now
	float x;
	float y;      // the head
	float r;
	float len;    // how far behind the head the shed beads last
	float id;
};

float hash21(vec2 p) {
	vec3 q = fract(vec3(p.xyx) * vec3(0.1031, 0.1030, 0.0973));
	q += dot(q, q.yzx + 33.33);
	return fract((q.x + q.y) * q.z);
}

// `n` is where on the drop we are: 0 in the middle, length 1 at its edge. `r` its size in px.
void surface(inout Wet w, vec2 n, float r, vec2 l) {
	float t = length(n);
	float inside = clamp((1.0 - t) * r + 0.5, 0.0, 1.0);   // one px of antialiasing, whatever the size
	float deep = (1.0 - t) * r;
	if (inside <= 0.0 || deep <= w.deep) return;
	w.deep = deep;
	w.mask = inside;
	float wide = 0.30 * min(viewSize.x, viewSize.y);
	w.shift = -n * wide * (0.35 + 0.65 * t * t);
	float edge = smoothstep(0.62, 1.0, t);
	w.dark = edge * (0.42 - 0.22 * n.y) + 0.10 * smoothstep(0.1, -0.9, n.y);     // the top looks at the ground: darker
	float across = dot(n, -l);
	float gathered = smoothstep(0.25, 0.85, across) * (1.0 - smoothstep(0.80, 1.0, t));   // light focused on the far side
	vec2 g = n - l * 0.50;
	float glint = exp(-dot(g, g) * 38.0) * smoothstep(1.2, 3.0, r);
	w.lit = clamp(0.30 * gathered + 0.75 * glint, 0.0, 1.0);
}

// A resting drop: never quite round.
void restingDrop(inout Wet w, vec2 p, vec2 c, float r, float h, float sag, vec2 l) {
	vec2 d = p - c;
	if (dot(d, d) > r * r * 1.7) return;
	vec2 u = d / max(length(d), 1e-4);
	float a = h * 6.2832;
	float lumps = (u.x * u.x - u.y * u.y) * cos(a) + 2.0 * u.x * u.y * sin(a);
	float three = u.x * (u.x * u.x - 3.0 * u.y * u.y);
	float uneven = smoothstep(1.5, 5.0, r);
	float rr = r * (1.0 + uneven * (0.10 * lumps + 0.06 * three * cos(a * 3.0) + sag * 0.10 * u.y));
	surface(w, d / rr, rr, l);
}

// Down a pane a runner goes straight, then jogs sideways as it finds the next wet spot. A function of the height alone, so
// what it left behind stays put.
float pathX(Run k, float y) {
	float s = y / (46.0 * rainScale) + hash21(vec2(k.id, 1.3)) * 7.0;
	float i = floor(s);
	float a = hash21(vec2(i, k.id + 2.7)) - 0.5;
	float b = hash21(vec2(i + 1.0, k.id + 2.7)) - 0.5;
	return k.x + mix(a, b, smoothstep(0.45, 1.0, s - i)) * 9.0 * rainScale;
}

Run runner(float i, float cellW, float speed, float density, float seed, float heavy) {
	Run k = Run(0.0, 0.0, 0.0, 0.0, 0.0, 0.0);
	float cs = hash21(vec2(i, seed));
	k.len = (150.0 + 170.0 * cs) * rainScale;
	float margin = 30.0 * rainScale;
	float travel = viewSize.y + 2.0 * margin + k.len;       // on past the bottom until its beads have dried
	float tt = rainTime * speed * (0.55 + 0.9 * cs) / travel + cs * 17.0;
	float n = floor(tt);
	k.id = i * 3.17 + n * 11.3 + seed;
	if (hash21(vec2(k.id, 3.1)) > density) return k;
	float f = tt - n;
	float ph = hash21(vec2(k.id, 6.1)) * 6.2832;
	f += 0.016 * sin(f * 35.0 + ph) + 0.0050 * sin(f * 81.0 + ph * 2.0) - 0.016 * sin(ph) - 0.0050 * sin(ph * 2.0);   // sticks and slips, never climbs
	float fat = hash21(vec2(k.id, 9.7));
	k.on = 1.0;
	k.r = (3.6 + 2.6 * fat + heavy * 4.0 * fat * fat) * rainScale;
	k.x = (i + 0.3 + 0.4 * hash21(vec2(k.id, 5.5))) * cellW;
	k.y = f * travel - margin;
	return k;
}

void drawRun(inout Wet w, vec2 p, Run k, vec2 l) {
	float up = k.y - p.y;                                     // how far behind the head
	if (up < -1.6 * k.r || up > k.len || abs(p.x - k.x) > 6.0 * rainScale + 2.0 * k.r) return;
	float dx = p.x - pathX(k, p.y);
	// the body: an egg, heavy end down, a little longer the bigger it is; it leans into a jog but does not bend
	float body = k.r * (1.25 + 0.6 * hash21(vec2(k.id, 12.0)));
	float v = up / (up < 0.0 ? 1.05 * k.r : body);
	if (v < 1.1) {
		float width = k.r * (up < 0.0 ? 1.0 : 1.0 - 0.08 * v);
		float bx = p.x - mix(pathX(k, k.y), pathX(k, p.y), 0.35);
		surface(w, vec2(bx / width, -v), width, l);
	}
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
		restingDrop(w, p, vec2(pathX(k, yb) + (h / 0.78 - 0.5) * 0.8 * k.r, yb), rb, h2, 0.0, l);
	}
	// the wiped path: no edge of its own, just clearer glass
	if (up > 0.0) w.clear_ = max(w.clear_, (1.0 - smoothstep(0.35, 0.95, abs(dx) / k.r)) * pow(1.0 - up / k.len, 2.0));
}

const vec2 RUN_A = vec2(34.0, 0.0);
const vec2 RUN_B = vec2(57.0, 100.0);

Run runA(float i, float I, float heavy) {
	return runner(i, RUN_A.x * rainScale, 62.0 * (0.6 + 0.9 * I) * rainScale, 0.06 + 0.62 * I, rainSeed + RUN_A.y, heavy);
}
Run runB(float i, float I, float heavy) {
	return runner(i, RUN_B.x * rainScale, 48.0 * (0.6 + 0.9 * I) * rainScale, 0.04 + 0.66 * I, rainSeed + RUN_B.y, heavy);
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
void resting(inout Wet w, vec2 p, float cell, float density, float seed, float rMin, float rMax, float I, float heavy, vec2 l) {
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
	if (r < 0.35 || dot(d, d) > r * r * 1.7) return;
	if (wiped(c, r, I, heavy)) return;
	restingDrop(w, p, c, r, hash21(key + 14.0), 1.0, l);
}

Wet rainOn(vec2 p, vec2 l) {
	Wet w = Wet(vec2(0.0), 0.0, 0.0, 0.0, 0.0, -1.0);
	float I = clamp(rain, 0.0, 1.0);
	float heavy = smoothstep(0.45, 1.0, I);
	float rs = max(rainScale, 0.25);
	if (rainQuality >= 1.0) {
		float a = floor(p.x / (RUN_A.x * rainScale));
		float b = floor(p.x / (RUN_B.x * rainScale));
		for (int d = -1; d <= 1; d++) {
			Run k = runA(a + float(d), I, heavy);
			if (k.on > 0.5) drawRun(w, p, k, l);
			if (rainQuality >= 2.0) {
				k = runB(b + float(d), I, heavy);
				if (k.on > 0.5) drawRun(w, p, k, l);
			}
		}
	}
	resting(w, p, 13.0 * rs, 0.20 + 0.50 * I, rainSeed + 200.0, 1.0, 5.0, I, heavy, l);
	if (rainQuality >= 1.0) resting(w, p, 29.0 * rs, 0.10 + 0.45 * I, rainSeed + 300.0, 2.2, 7.0 + 5.0 * heavy, I, heavy, l);
	if (rainQuality >= 2.0) resting(w, p, 6.0 * rs, 0.18 + 0.42 * I, rainSeed + 400.0, 0.5, 1.7, I, heavy, l);
	return w;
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

	// The squircle's norm is not a distance (its gradient is 0.84 long on the diagonal), so the rim bands, written
	// in px from the edge, grow in the corners. Dividing by the gradient's length makes them even.
	float sdfN = sdf;
	if (sq > 0.5) {
		vec2 gs = vec2(boxDistance(f + vec2(1.0, 0.0), half_, sharpRad, 1.0) - boxDistance(f - vec2(1.0, 0.0), half_, sharpRad, 1.0),
		               boxDistance(f + vec2(0.0, 1.0), half_, sharpRad, 1.0) - boxDistance(f - vec2(0.0, 1.0), half_, sharpRad, 1.0));
		sdfN = sdf / max(0.5 * length(gs), 0.5);
	}

	float d = max(2.0, depth * shortSide);
	// The bevel reads a shape whose corners are at least as round as it is wide, so its contours never crease.
	float turn = min(max(rad, d), shortSide * 0.5);
	float d0 = boxDistance(f, half_, turn, sq);
	vec2 grad = vec2(boxDistance(f + vec2(1.0, 0.0), half_, turn, sq) - boxDistance(f - vec2(1.0, 0.0), half_, turn, sq),
	                 boxDistance(f + vec2(0.0, 1.0), half_, turn, sq) - boxDistance(f - vec2(0.0, 1.0), half_, turn, sq));
	vec2 o = grad / max(length(grad), 1e-6);           // the way out through the rim
	float x = bevelHeight(d0, d);
	vec2 q = abs(f) - half_ + turn;
	float into = smoothstep(0.0, 0.5 * turn, min(q.x, q.y));

	vec2 l = length(light) > 1e-6 ? normalize(light) : vec2(0.0, -1.0);
	Wet wet = Wet(vec2(0.0), 0.0, 0.0, 0.0, 0.0, -1.0);
	if (rain > 0.0) {
		wet = rainOn(px, l);
		float inPane = clamp(-sdfN / 6.0, 0.0, 1.0);   // dry at the very rim, where the bevel does the work
		wet.mask *= inPane; wet.lit *= inPane; wet.dark *= inPane; wet.clear_ *= inPane;
	}

	float bendClamped = min(bend, 1.0);
	float pull = bendClamped * d * snell(x);
	float z = max(0.25, zoom);
	float rimW = exp(min(sdfN, 0.0) / max(1.0, blurFalloff * shortSide));
	// The CPU's soft picture is three box passes of radius max(1, blur * short / 2): sigma sqrt(r (r + 1)); blur-rim widens it toward the rim.
	float boxR = max(1.0, floor(blur * shortSide * 0.5));
	float sigma = sqrt(boxR * (boxR + 1.0)) + 0.3 * blurRim * 0.05 * shortSide * rimW;
	float softMix = mix(x, 1.0, min(blurRim, 1.0) * rimW);
	vec3 shown;
	for (int c = 0; c < 3; c++) {
		float k = 1.0 - float(c);
		float zk = z * (1.0 + 0.03 * middleDispersion * dispersion * k * (1.0 - into));
		float reach = pull * (1.0 + 0.08 * dispersion * k * (1.0 - into));
		vec2 s = half_ + f / zk - o * reach;
		vec3 v = mix(groundAt(s), blurDisc(s, sigma), softMix);
		if (wet.clear_ > 0.0) v = mix(v, groundAt(s), 0.8 * wet.clear_);
		if (wet.mask > 0.0) v = mix(v, groundAt(s + wet.shift * (1.0 + 0.05 * dispersion * k)), wet.mask);
		v = vibrant(v, vibrancy);
		if (c == 0) shown.r = v.r; else if (c == 1) shown.g = v.g; else shown.b = v.b;
	}
	float grey = dot(shown, LUMA);
	shown = clamp(vec3(grey) + (shown - vec3(grey)) * saturate, 0.0, 1.0);
	float inner = exp(min(sdfN, 0.0) / (0.18 * shortSide));
	shown = mix(shown, tint.rgb, tintAmount * ((1.0 - x) * 0.85 + x * (0.85 + 0.15 * inner)));
	float side = dot(f, l) / (0.5 * length(viewSize));
	shown = clamp(shown * (1.0 + 0.10 * side) + 0.04 * max(side, 0.0), 0.0, 1.0);
	if (wet.mask > 0.0) {
		shown *= 1.0 - wet.dark * wet.mask;
		shown = mix(shown, mix(color.rgb, vec3(1.0), 0.5), wet.lit * wet.mask * clamp(0.35 + 0.65 * shine, 0.0, 1.0));
	}
	if (edgeBleed > 0.0) {
		// edge bleed: the backdrop just outside the pane (not bent) seeps into the rim
		float outR = 0.03 * shortSide + 3.0;
		vec3 beyond = blurDisc(px + o * (outR - d0), 0.35 * outR);
		shown = mix(shown, vibrant(beyond, vibrancy), clamp(edgeBleed * 0.75 * exp(min(sdfN, 0.0) / max(2.0, 0.05 * shortSide)), 0.0, 1.0));
	}
	if (haze > 0.0) {
		float top = clamp(0.5 - f.y / viewSize.y, 0.0, 1.0);
		shown = mix(shown, vec3(0.62), haze * (0.16 * x * x + 0.10 * top * x));
	}
	if (shine > 0.0) {
		vec2 rr = abs(f) - half_ + rad;
		vec2 n;
		if (rr.x > 0.0 && rr.y > 0.0) n = sign(f) * rr / max(length(rr), 1e-4);
		else if (rr.x > rr.y) n = vec2(sign(f.x), 0.0);
		else n = vec2(0.0, sign(f.y));
		float band = exp(min(sdfN, 0.0) / max(1.5, 0.014 * shortSide));
		float towards = dot(n, l);
		float facing = pow(max(towards, 0.0), 2.0) * 0.9 + pow(max(-towards, 0.0), 2.0) * 0.35 + 0.12;
		facing = mix(facing, 0.4, even);   // haze and cloud: no side outshines the rest (glass.py `even`)
		shown = mix(shown, vec3(1.0), clamp(band * facing * shine, 0.0, 1.0));
		if (fill > 0.0) {
			// the fill: the sky's light, softer and wider, on the sides the key does not reach
			float bandF = exp(min(sdfN, 0.0) / max(3.0, 0.045 * shortSide));
			float away = 0.3 + 0.7 * max(-towards, 0.0);
			shown = mix(shown, mix(color.rgb, vec3(1.0), 0.3), clamp(bandF * away * shine * fill * 0.45, 0.0, 1.0));
		}
		float hair = clamp(1.0 + sdfN / 1.25, 0.0, 1.0) * (0.08 + 0.13 * o.y * o.y);
		shown = mix(shown, vec3(1.0), hair * shine);
	}
	fragColor = vec4(clamp(shown, 0.0, 1.0) * cover, cover) * qt_Opacity;
}
