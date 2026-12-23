// Rain on the pane, shared by rain_beads.frag and rain_drops.frag (include after the uniform block).
// Drops are drawn procedurally in the card's own pixels, so they move with the card and need no simulation state. A wet pane is
// resting drops (many fine, few fat), runners (a heavy blunt body that sticks and slips down the glass) and what a runner leaves:
// a path wiped clean of drops, with a broken row of small beads that stay where they were shed. There is deliberately no drawn
// tail: a line behind a round head reads as a tadpole. Sizes are in logical px times `rainScale`.
//
// What sits still is baked a few times a second into a small texture (rain_beads.frag); what moves is drawn over it every
// frame (rain_drops.frag). The glass itself is not redrawn for either.
struct Run {
	float on;     // 0: nothing in this column now
	float x;
	float y;      // the head
	float r;
	float len;    // how far behind the head the shed beads last
	float id;
};

// The drop a pixel belongs to. Where drops touch, the deeper one has the pixel, so they join.
struct Drop {
	vec2 n;       // where on the drop: 0 in the middle, length 1 at its edge
	float deep;   // px in from its edge, below 0 outside
	float r;      // its size in px
};
const float DEEP_MIN = -2.0;    // how far outside a drop its edge is still known: the texture is smoothed, this keeps the edge sharp
const float DEEP_SPAN = 18.0;
const float R_SPAN = 24.0;

void surface(inout Drop w, vec2 n, float r) {
	float deep = (1.0 - length(n)) * r;
	if (deep <= w.deep) return;
	w = Drop(n, deep, r);
}

float hash21(vec2 p) {
	vec3 q = fract(vec3(p.xyx) * vec3(0.1031, 0.1030, 0.0973));
	q += dot(q, q.yzx + 33.33);
	return fract((q.x + q.y) * q.z);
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

// How long a runner's body is, behind its head.
float bodyLength(Run k) {
	return k.r * (1.25 + 0.6 * hash21(vec2(k.id, 12.0)));
}

const vec2 RUN_A = vec2(34.0, 0.0);
const vec2 RUN_B = vec2(57.0, 100.0);

Run runA(float i, float I, float heavy) {
	return runner(i, RUN_A.x * rainScale, 62.0 * (0.6 + 0.9 * I) * rainScale, 0.06 + 0.62 * I, rainSeed + RUN_A.y, heavy);
}
Run runB(float i, float I, float heavy) {
	return runner(i, RUN_B.x * rainScale, 48.0 * (0.6 + 0.9 * I) * rainScale, 0.04 + 0.66 * I, rainSeed + RUN_B.y, heavy);
}
