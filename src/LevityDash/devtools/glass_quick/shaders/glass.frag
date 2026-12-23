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
// no simulation state: resting beads that swell and vanish on a per-cell clock, and drops that run down a column leaving a
// wet trail. Each drop is a small lens that shows the ground behind it upside down (after the technique of MetalForge's
// Rain Glass demo; the code is our own). Sizes are in logical px times `rainScale`.
struct Wet {
	vec2 shift;   // where to read the ground, relative to where the pixel is, through a drop
	float mask;   // 1 inside a drop, 0 on dry glass
	float lit;    // a bright catch on the side facing the light
	float dark;   // the shaded edge away from it
};

float hash21(vec2 p) {
	return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453);
}
float hash11(float p) {
	return fract(sin(p * 127.1) * 43758.5453);
}

void dropLens(inout Wet w, vec2 p, vec2 c, float r, vec2 l, float stretch) {
	vec2 d = p - c;
	d.y /= stretch;
	float dist = length(d);
	if (dist >= r) return;
	float t = dist / r;
	float inside = 1.0 - smoothstep(0.80, 1.0, t);
	if (inside <= w.mask) return;
	w.mask = inside;
	w.shift = -2.1 * d * vec2(1.0, stretch);   // the picture is inverted and magnified
	vec2 n = d / max(dist, 1e-4);
	float rim = smoothstep(0.55, 0.95, t);
	w.dark = rim * (0.25 + 0.35 * max(-dot(n, l), 0.0));
	float spot = exp(-dot(d + l * r * 0.45, d + l * r * 0.45) / (0.018 * r * r));
	w.lit = clamp(0.55 * spot + 0.5 * rim * pow(max(dot(n, l), 0.0), 3.0), 0.0, 1.0);
}

// A run's trail wanders a little, thins and breaks toward the top, and leaves small beads where it hesitated.
float wander(float y, float cs, float r) {
	return sin(y * 0.031 + cs * 6.0) * r * 0.35 + sin(y * 0.011 + cs * 3.0) * r * 0.55;
}

void trailMark(inout Wet w, vec2 p, float x, float yHead, float r, float len, float cs, float pass, vec2 l) {
	float dy = yHead - p.y;
	if (dy <= 0.0 || dy >= len) return;
	float along = dy / len;
	float fade = pow(1.0 - along, 1.3);
	// small beads left behind, one to a stretch of the trail, smaller and rarer the further up
	float spacing = 17.0 * rainScale + 10.0 * rainScale * cs;
	float seg = floor(dy / spacing);
	float hs = hash21(vec2(seg, pass));
	if (hs > 0.25 + 0.5 * fade) {
		float yb = yHead - (seg + 0.3 + 0.4 * hs) * spacing;
		float rb = r * (0.16 + 0.16 * hash21(vec2(pass, seg + 4.0))) * (0.5 + 0.5 * fade);
		dropLens(w, p, vec2(x + wander(yb, cs, r), yb), rb, l, 1.0);
	}
	float wd = r * 0.55 * (1.0 - 0.65 * along);
	float dx = p.x - (x + wander(p.y, cs, r));
	float ax = abs(dx) / wd;
	if (ax >= 1.0) return;
	// the streak breaks into pieces further up
	float piece = floor(dy / (9.0 * rainScale));
	if (hash21(vec2(piece, pass + 2.0)) < 0.45 * along) return;
	float m = (1.0 - smoothstep(0.55, 1.0, ax)) * (0.30 + 0.70 * fade);
	if (m > w.mask) {
		w.mask = m;
		w.shift = vec2(-dx * 1.6, 0.0);
		float edge = smoothstep(0.45, 0.9, ax);
		w.dark = 0.10 * m + 0.30 * edge * (dx * l.x < 0.0 ? 1.0 : 0.3);
		w.lit = 0.35 * edge * (dx * l.x > 0.0 ? 1.0 : 0.0) * fade;
	}
}

void beads(inout Wet w, vec2 p, float cell, float density, float seed, float heavy, vec2 l) {
	vec2 g = floor(p / cell);
	float h = hash21(g + seed);
	if (h > density) return;
	float life = 7.0 + 12.0 * hash21(g + seed + 1.7);
	float tt = rainTime / life + hash21(g + seed + 3.1);
	float cyc = floor(tt);
	float ph = tt - cyc;
	float grow = smoothstep(0.0, 0.18, ph) * (1.0 - smoothstep(0.8, 1.0, ph));
	vec2 hh = vec2(hash21(g + seed + cyc * 1.3 + 5.0), hash21(g + seed + cyc * 1.7 + 8.0));
	float size = hash21(g + seed + cyc * 2.1 + 11.0);
	float r = (1.8 + (4.2 + 4.0 * heavy) * size * size) * rainScale * grow;
	vec2 c = (g + 0.3 + 0.4 * hh) * cell;
	dropLens(w, p, c, r, l, 1.0);
}

void sliders(inout Wet w, vec2 p, float cellW, float speed, float density, float seed, float heavy, vec2 l, vec2 size) {
	float margin = 80.0 * rainScale;
	float travel = size.y + 2.0 * margin;
	float i0 = floor(p.x / cellW);
	for (int di = -1; di <= 1; di++) {
		float i = i0 + float(di);
		float cs = hash11(i * 17.3 + seed);
		float period = travel / (speed * (0.6 + 0.8 * cs));
		float tt = rainTime + cs * period * 3.0;
		float k = floor(tt / period);
		float f = tt / period - k;
		float pass = i * 31.7 + k * 7.13 + seed;
		if (hash21(vec2(pass, 3.1)) > density) continue;
		float fat = hash21(vec2(pass, 9.7));
		float r = (4.5 + 4.5 * fat + heavy * 7.0 * fat * fat) * rainScale;   // a downpour has a few fat merged drops
		float x = (i + 0.3 + 0.4 * hash21(vec2(pass, 5.5))) * cellW;
		float ff = f + 0.025 * sin(f * 37.0 + cs * 20.0);   // it hesitates and goes on
		float yHead = -margin + ff * travel;
		x += wander(yHead, cs, r) * 0.0 + sin(yHead * 0.045 + cs * 9.0) * r * 0.1;
		float len = min(yHead + margin, (110.0 + 150.0 * cs) * rainScale * (1.0 + 0.5 * heavy));
		trailMark(w, p, x, yHead, r, len, cs, pass, l);
		dropLens(w, p, vec2(x + wander(yHead, cs, r), yHead), r, l, 1.25);
	}
}

Wet rainOn(vec2 p, vec2 size, vec2 l) {
	Wet w = Wet(vec2(0.0), 0.0, 0.0, 0.0);
	float I = clamp(rain, 0.0, 1.0);
	float rs = max(rainScale, 0.25);
	float heavy = smoothstep(0.45, 1.0, I);
	float spd = 55.0 * (0.7 + 1.0 * I) * rs;
	if (rainQuality >= 1.0) sliders(w, p, 34.0 * rs, spd, 0.08 + 0.60 * I, rainSeed, heavy, l, size);
	if (rainQuality >= 2.0) sliders(w, p, 52.0 * rs, spd * 0.8, 0.04 + 0.50 * I, rainSeed + 100.0, heavy, l, size);
	beads(w, p, 15.0 * rs, 0.14 + 0.45 * I, rainSeed + 200.0, heavy, l);
	if (rainQuality >= 2.0) beads(w, p, 26.0 * rs, 0.06 + 0.28 * I, rainSeed + 300.0, heavy, l);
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
	Wet wet = Wet(vec2(0.0), 0.0, 0.0, 0.0);
	if (rain > 0.0) {
		wet = rainOn(px, viewSize, l);
		float inPane = clamp(-sdfN / 6.0, 0.0, 1.0);   // dry at the very rim, where the bevel does the work
		wet.mask *= inPane; wet.lit *= inPane; wet.dark *= inPane;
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
		if (wet.mask > 0.0) {
			// through a drop the ground is sharp and inverted; the trails only bend it a little
			vec2 sw = s + wet.shift * (1.0 + 0.03 * dispersion * k);
			v = mix(v, groundAt(sw), clamp(wet.mask * 1.2, 0.0, 1.0));
		}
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
		shown = shown * (1.0 - wet.dark * 0.7) * (1.0 + 0.06 * wet.mask);
		shown = mix(shown, vec3(1.0), wet.lit);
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
