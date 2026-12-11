#include <stdlib.h>
/* Per-pixel kernels, mirrored from the numpy code they replace. Plain C99, no intrinsics, no fast-math. */
#include <math.h>

static inline double clampd(double v, double lo, double hi) { return v < lo ? lo : (v > hi ? hi : v); }

/* The tail of glass._liquid: everything after the shape maps and the blurred picture are known.
   p[]: depth bend dispersion zoom saturate tintAmount haze shine short
        tint(3) color(3) light(2) hazeColor veilFactor */
void glass_liquid(int w, int h, int pad, int bigW, int bigH,
                  const float *big, const float *soft,
                  const float *fx, const float *fy, const float *bev, const float *ox, const float *oy,
                  const float *into, const float *sdf, const float *rimLight, const float *hairline,
                  const double *p, float *out, long rowStart, long rowEnd)
{
	const double depth = p[0], bend = p[1], disp = p[2], zoom = p[3], saturate = p[4], tintAmount = p[5];
	const double haze = p[6], shine = p[7], shortSide = p[8];
	const double *tint = p + 9, *color = p + 12;
	const double lx = p[15], ly = p[16], hazeColor = p[17];
	const int snell = p[18] > .5;       /* 1: pull from the Snell lookup (p[19..19+n), n = p[18]) instead of the polynomial */
	const int lutN = snell ? (int)p[18] : 0;
	const double midDisp = p[19];       /* scales the colour split across the flat middle */
	const double *lut = p + 20;
	const double norm = hypot(lx, ly) != 0 ? hypot(lx, ly) : 1.0;
	const double halfDiag = .5 * hypot((double)w, (double)h);
	const double ks[3] = {1.0, 0.0, -1.0};
	const double maxX = bigW - 1.001, maxY = bigH - 1.001;
	double veil[3];
	for (int c = 0; c < 3; c++) veil[c] = .62 * (1 + (color[c] - 1) * hazeColor);

	for (long y = rowStart; y < rowEnd; y++) {
		for (int x = 0; x < w; x++) {
			const long i = (long)y * w + x;
			const double u = 1.0 - bev[i];
			double pull;
			if (snell) {
				const double fpos = clampd(bev[i], 0, 1) * (lutN - 1);
				const int k0 = (int)fpos < lutN - 2 ? (int)fpos : lutN - 2;
				const double fk = fpos - k0;
				pull = (bend < 1.0 ? bend : 1.0) * depth * (lut[k0] * (1 - fk) + lut[k0 + 1] * fk);
			} else {
				pull = 1.5 * (bend < 1.0 ? bend : 1.0) * depth * u * u * (1 + u);
			}
			const double inTo = into[i];
			if (!snell) pull *= (1.0 + 0.55 * inTo);   /* Snell's pull already comes from the profile: no extra corner boost */
			const double frost = bev[i];
			double rgb[3];
			for (int c = 0; c < 3; c++) {
				const double k = ks[c];
				const double zk = zoom * (1.0 + .03 * midDisp * disp * k * (1.0 - inTo));
				const double cx = pad + w / 2.0 + fx[i] / zk - .5;
				const double cy = pad + h / 2.0 + fy[i] / zk - .5;
				const double reach = pull * (1 + .08 * disp * k * (1 - inTo));
				double sx = clampd(cx - ox[i] * reach, 0, maxX);
				double sy = clampd(cy - oy[i] * reach, 0, maxY);
				const int x0 = (int)sx, y0 = (int)sy;
				const double tx = sx - x0, ty = sy - y0;
				const long a = ((long)y0 * bigW + x0) * 3 + c;
				const long b = a + 3, d = a + (long)bigW * 3, e = d + 3;
				const double sharp = (big[a] * (1 - tx) + big[b] * tx) * (1 - ty) + (big[d] * (1 - tx) + big[e] * tx) * ty;
				const double fuzzy = (soft[a] * (1 - tx) + soft[b] * tx) * (1 - ty) + (soft[d] * (1 - tx) + soft[e] * tx) * ty;
				rgb[c] = sharp * (1 - frost) + fuzzy * frost;
			}
			const double grey = rgb[0] * .2126 + rgb[1] * .7152 + rgb[2] * .0722;
			const double inner = exp((sdf[i] < 0 ? sdf[i] : 0.0) / (.18 * shortSide));
			const double amount = tintAmount * ((1 - bev[i]) * 0.85 + bev[i] * (0.85 + 0.15 * inner));
			const double side = (fx[i] * lx + fy[i] * ly) / (norm * halfDiag);
			const double top = clampd(.5 - fy[i] / h, 0, 1);
			const double mist = haze * (.16 * bev[i] * bev[i] + .10 * top * bev[i]);
			const double lit1 = clampd(rimLight[i] * shine, 0, 1);
			const double lit2 = hairline[i] * shine;
			for (int c = 0; c < 3; c++) {
				double v = clampd(grey + (rgb[c] - grey) * saturate, 0, 1);
				v = v * (1 - amount) + tint[c] * amount;
				v = clampd(v * (1 + .10 * side) + .04 * (side > 0 ? side : 0.0), 0, 1);
				if (haze > 0) v = v * (1 - mist) + veil[c] * mist;
				if (shine > 0) {
					v = v * (1 - lit1) + color[c] * lit1;
					v = v * (1 - lit2) + color[c] * lit2;
				}
				out[i * 3 + c] = (float)v;
			}
		}
	}
}

static inline int clampi(int v, int lo, int hi) { return v < lo ? lo : (v > hi ? hi : v); }

/* One pass of glass.boxBlur's clamped-edge box blur, `in` to `out` (H x W x C float32): the window is 2r+1 long, the
   picture repeats at its edges, and each result is rounded to float32 before the next pass. axis 0 blurs down the
   rows, axis 1 along them. Returns 0, or -1 when memory ran out. */
int box_pass(const float *in, float *out, int H, int W, int C, int axis, int r)
{
	const double inv = 1.0 / (2 * r + 1);
	const long rowLen = (long)W * C;
	if (axis == 0) {
		double *sum = (double *)calloc((size_t)rowLen, sizeof(double));
		if (!sum) return -1;
		for (int j = -r; j <= r; j++) {
			const float *row = in + (long)clampi(j, 0, H - 1) * rowLen;
			for (long k = 0; k < rowLen; k++) sum[k] += row[k];
		}
		for (int y = 0; y < H; y++) {
			float *o = out + (long)y * rowLen;
			for (long k = 0; k < rowLen; k++) o[k] = (float)(sum[k] * inv);
			const float *add = in + (long)clampi(y + r + 1, 0, H - 1) * rowLen;
			const float *sub = in + (long)clampi(y - r, 0, H - 1) * rowLen;
			for (long k = 0; k < rowLen; k++) sum[k] += (double)add[k] - (double)sub[k];
		}
		free(sum);
		return 0;
	}
	for (int y = 0; y < H; y++) {
		const float *row = in + (long)y * rowLen;
		float *o = out + (long)y * rowLen;
		for (int c = 0; c < C; c++) {
			double sum = 0;
			for (int j = -r; j <= r; j++) sum += row[(long)clampi(j, 0, W - 1) * C + c];
			for (int x = 0; x < W; x++) {
				o[(long)x * C + c] = (float)(sum * inv);
				sum += (double)row[(long)clampi(x + r + 1, 0, W - 1) * C + c] - (double)row[(long)clampi(x - r, 0, W - 1) * C + c];
			}
		}
	}
	return 0;
}

/* ---- goo text effect kernels (lib/ui/goonative) ---- */
#include <stdint.h>
#include <string.h>
#define INF 1e20

/* Felzenszwalb & Huttenlocher 1D squared distance transform of f[0..n): the lower envelope of the parabolas rising
 * from each finite f[q] (scratch v, z). Entries at or past INF/2 have no parabola; a line with none stays INF. */
static void dt1d(const double *f, int n, int *v, double *z, double *out) {
	int k = -1;
	for (int q = 0; q < n; q++) {
		if (f[q] >= INF / 2) continue;
		if (k < 0) { k = 0; v[0] = q; z[0] = -INF; z[1] = INF; continue; }
		double s;
		for (;;) {
			int p = v[k];
			s = ((f[q] + (double)q * q) - (f[p] + (double)p * p)) / (2.0 * q - 2.0 * p);
			if (s <= z[k] && k > 0) k--; else break;
		}
		k++;
		v[k] = q;
		z[k] = s;
		z[k + 1] = INF;
	}
	if (k < 0) { for (int q = 0; q < n; q++) out[q] = INF; return; }
	k = 0;
	for (int q = 0; q < n; q++) {
		while (z[k + 1] < q) k++;
		double d = (double)(q - v[k]);
		out[q] = d * d + f[v[k]];
	}
}

/* Distance from every nonzero pixel of `mask` to the nearest zero pixel, like scipy's distance_transform_edt.
 * The vertical pass is two sweeps (distance since the last zero, going down and then up), row by row so memory is
 * read in order; the horizontal pass is the parabola envelope per row. `work` is H*W floats of scratch. */
void goo_edt(const uint8_t *mask, int H, int W, float *work, float *out) {
	int n = H > W ? H : W;
	double *f = malloc(sizeof(double) * n), *o = malloc(sizeof(double) * n), *z = malloc(sizeof(double) * (n + 1));
	int *v = malloc(sizeof(int) * n);
	float *run = malloc(sizeof(float) * W);
	const float far = 1e9f;
	for (int x = 0; x < W; x++) run[x] = far;
	for (int y = 0; y < H; y++) {
		const uint8_t *m = mask + (size_t)y * W;
		float *w = work + (size_t)y * W;
		for (int x = 0; x < W; x++) { run[x] = m[x] ? run[x] + 1.0f : 0.0f; w[x] = run[x]; }
	}
	for (int x = 0; x < W; x++) run[x] = far;
	for (int y = H - 1; y >= 0; y--) {
		const uint8_t *m = mask + (size_t)y * W;
		float *w = work + (size_t)y * W;
		for (int x = 0; x < W; x++) {
			run[x] = m[x] ? run[x] + 1.0f : 0.0f;
			float d = run[x] < w[x] ? run[x] : w[x];
			w[x] = d >= far / 2 ? (float)INF : d * d;
		}
	}
	for (int y = 0; y < H; y++) {
		const float *row = work + (size_t)y * W;
		for (int x = 0; x < W; x++) f[x] = row[x];
		dt1d(f, W, v, z, o);
		float *dst = out + (size_t)y * W;
		for (int x = 0; x < W; x++) dst[x] = (float)sqrt(o[x]);
	}
	free(f); free(o); free(z); free(v); free(run);
}

/* One centred box blur pass of width 2r+1 along rows (axis 1) or columns (axis 0), zero outside, in place via tmp. */
static void goo_box_pass(float *a, int H, int W, int r, int axis, double *line) {
	double norm = 1.0 / (2 * r + 1);
	if (axis == 1) {
		for (int y = 0; y < H; y++) {
			float *row = a + (size_t)y * W;
			double acc = 0;
			for (int i = 0; i < W; i++) line[i] = row[i];
			for (int i = 0; i <= r && i < W; i++) acc += line[i];
			for (int i = 0; i < W; i++) {
				row[i] = (float)(acc * norm);
				int add = i + r + 1, drop = i - r;
				if (add < W) acc += line[add];
				if (drop >= 0) acc -= line[drop];
			}
		}
	} else {
		for (int x = 0; x < W; x++) {
			double acc = 0;
			for (int i = 0; i < H; i++) line[i] = a[(size_t)i * W + x];
			for (int i = 0; i <= r && i < H; i++) acc += line[i];
			for (int i = 0; i < H; i++) {
				a[(size_t)i * W + x] = (float)(acc * norm);
				int add = i + r + 1, drop = i - r;
				if (add < H) acc += line[add];
				if (drop >= 0) acc -= line[drop];
			}
		}
	}
}

/* raised._blur: three box passes down the columns, then three along the rows. In place. */
void goo_boxblur(float *a, int H, int W, int r) {
	int n = H > W ? H : W;
	double *line = malloc(sizeof(double) * n);
	for (int axis = 0; axis < 2; axis++)
		for (int pass = 0; pass < 3; pass++) goo_box_pass(a, H, W, r, axis, line);
	free(line);
}

static inline float clampf(float v, float lo, float hi) { return v < lo ? lo : (v > hi ? hi : v); }

/* The dome's height field: relief * dome * sqrt(1 - (1 - u)^2), u = clip(inside / dome). */
void goo_dome(const float *inside, float *z, size_t n, float dome, float relief) {
	float scale = relief * dome, inv = 1.0f / dome;
	for (size_t i = 0; i < n; i++) {
		float u = clampf(inside[i] * inv, 0.0f, 1.0f), v = 1.0f - u;
		z[i] = scale * sqrtf(clampf(1.0f - v * v, 0.0f, 1.0f));
	}
}

/* Central differences like numpy.gradient (one-sided at the edges): gx along x, gy along y, at pixel (y, x). */
static inline void grad(const float *z, int H, int W, int y, int x, float *gx, float *gy) {
	const float *row = z + (size_t)y * W;
	if (W < 2) *gx = 0; else if (x == 0) *gx = row[1] - row[0]; else if (x == W - 1) *gx = row[x] - row[x - 1];
	else *gx = (row[x + 1] - row[x - 1]) * 0.5f;
	if (H < 2) *gy = 0; else if (y == 0) *gy = z[W + x] - z[x]; else if (y == H - 1) *gy = z[(size_t)y * W + x] - z[(size_t)(y - 1) * W + x];
	else *gy = (z[(size_t)(y + 1) * W + x] - z[(size_t)(y - 1) * W + x]) * 0.5f;
}

/* Index of each pixel's normal into an n-by-n table of (nx, ny): iy * n + ix (the goo's lit-table bake). */
void goo_normal_index(const float *z, int H, int W, int n, uint16_t *index) {
	for (int y = 0; y < H; y++)
		for (int x = 0; x < W; x++) {
			float gx, gy;
			grad(z, H, W, y, x, &gx, &gy);
			float norm = sqrtf(gx * gx + gy * gy + 1.0f);
			float nx = -gx / norm, ny = -gy / norm;
			int ix = (int)nearbyintf((clampf(nx, -1, 1) * 0.5f + 0.5f) * (n - 1));
			int iy = (int)nearbyintf((clampf(ny, -1, 1) * 0.5f + 0.5f) * (n - 1));
			index[(size_t)y * W + x] = (uint16_t)(iy * n + ix);
		}
}

/* `_gooShade` for every pixel straight from the height field: the normals, diffuse light and dark, specular, rim.
 * p: lx ly lz amount darkAmount(= amount * (1 - ambient)) gloss(= gloss * strength) shine rim tintMix;
 * tone[3], light[3]. `rgb` is H*W*3 (the ink, or the ink turned toward a core), `out` the same. */
void goo_shade(const float *z, const float *rgb, int H, int W, const float *p, const float *tone, const float *light, float *out) {
	float lx = p[0], ly = p[1], lz = p[2], amount = p[3], darkAmount = p[4], gloss = p[5], shine = p[6], rim = p[7], mix = p[8];
	float litDen = fmaxf(1e-3f, 1.0f - lz), darkDen = lz + 0.35f;
	float hx = lx, hy = ly, hz = lz + 1.0f, hn = sqrtf(hx * hx + hy * hy + hz * hz);
	float power = 4.0f + 300.0f * shine * shine, specK = gloss * (0.5f + 0.5f * shine);
	float keep[3] = {1.0f - mix + mix * light[0], 1.0f - mix + mix * light[1], 1.0f - mix + mix * light[2]};
	for (int y = 0; y < H; y++)
		for (int x = 0; x < W; x++) {
			size_t i = (size_t)y * W + x;
			float gx, gy;
			grad(z, H, W, y, x, &gx, &gy);
			float norm = sqrtf(gx * gx + gy * gy + 1.0f);
			float nx = -gx / norm, ny = -gy / norm, nz = 1.0f / norm;
			float shade = (nx * lx + ny * ly + nz * lz) - lz;
			float lit = clampf(shade / litDen, 0, 1) * amount;
			float dark = clampf(-shade / darkDen, 0, 1) * darkAmount;
			float spec = 0, fres = 0;
			if (gloss > 0) {
				float nh = clampf((nx * hx + ny * hy + nz * hz) / hn, 0, 1);
				spec = nh > 0 ? clampf(specK * powf(nh, power), 0, 1) : 0;
			}
			if (rim > 0) { float f = 1.0f - nz; fres = clampf(rim * f * f * f, 0, 1); }
			for (int c = 0; c < 3; c++) {
				float v = rgb[i * 3 + c] * keep[c];
				v = v + (light[c] - v) * (0.6f * lit);
				v = v + (tone[c] - v) * (0.85f * dark);
				if (gloss > 0) v = v + (light[c] - v) * spec;
				if (rim > 0) v = v + (light[c] - v) * fres;
				out[i * 3 + c] = clampf(v, 0, 1);
			}
		}
}

/* `_gooCompose`: lit colour (rgb H*W*3, or table[index] rows of 3), blob, and the shadow's strength `cast` (NULL for none,
 * scaled by castScale) as premultiplied RGBA over each other, times `alpha`. With split the body (no shadow) goes to
 * `body` and the shadow alone, unscaled by alpha, to `ground`. */
void goo_compose(const float *blob, const float *cast, const float *rgb, const float *table, const uint16_t *index, size_t n,
                 float castScale, const float *sc, float alpha, int split, float *body, float *ground) {
	for (size_t i = 0; i < n; i++) {
		float b = blob[i], inv = 1.0f - b;
		const float *c = table ? table + 3 * (size_t)index[i] : rgb + 3 * i;
		float s = cast ? cast[i] * castScale : 0.0f;
		float sr = sc[0] * s, sg = sc[1] * s, sb = sc[2] * s;
		if (split) {
			if (ground) { ground[4 * i] = sr; ground[4 * i + 1] = sg; ground[4 * i + 2] = sb; ground[4 * i + 3] = s; }
			sr = sg = sb = s = 0;
			inv = 1.0f - b;
		}
		body[4 * i] = (c[0] * b + sr * inv) * alpha;
		body[4 * i + 1] = (c[1] * b + sg * inv) * alpha;
		body[4 * i + 2] = (c[2] * b + sb * inv) * alpha;
		body[4 * i + 3] = (b + s * inv) * alpha;
	}
}

/* `_gooPixmap`: average ss-by-ss blocks of premultiplied float RGBA (H*W*4, H = hh*ss) and quantise to 8 bits (hh*w*4). */
void goo_pixmap(const float *in, int hh, int w, int ss, uint8_t *out) {
	int W = w * ss;
	float inv = 1.0f / (float)(ss * ss);
	for (int y = 0; y < hh; y++)
		for (int x = 0; x < w; x++) {
			float acc[4] = {0, 0, 0, 0};
			for (int dy = 0; dy < ss; dy++) {
				const float *row = in + ((size_t)(y * ss + dy) * W + (size_t)x * ss) * 4;
				for (int dx = 0; dx < ss; dx++)
					for (int c = 0; c < 4; c++) acc[c] += row[dx * 4 + c];
			}
			for (int c = 0; c < 4; c++) {
				float v = clampf(acc[c] * inv, 0, 1) * 255.0f + 0.5f;
				out[((size_t)y * w + x) * 4 + c] = (uint8_t)v;
			}
		}
}

/* 1D convolution of a float32 image with a symmetric kernel k[0..2r] along `axis` (1: rows, 0: columns).
 * mode 0 mirrors at the edge like scipy's 'reflect' (d c b a | a b c d | d c b a), mode 1 is zero outside. */
static inline int mirror(int i, int n) {
	if (n == 1) return 0;
	int period = 2 * n;
	i %= period;
	if (i < 0) i += period;
	return i < n ? i : period - 1 - i;
}

#define TILE 256

void goo_conv1d(const float *in, float *out, int H, int W, const float *k, int r, int axis, int mode) {
	int taps = 2 * r + 1;
	float acc[TILE];
	if (axis == 1) {
		float *pad = malloc(sizeof(float) * (W + 2 * r));
		for (int y = 0; y < H; y++) {
			const float *row = in + (size_t)y * W;
			for (int i = -r; i < W + r; i++) pad[i + r] = (i >= 0 && i < W) ? row[i] : (mode == 0 ? row[mirror(i, W)] : 0.0f);
			float *dst = out + (size_t)y * W;
			for (int x0 = 0; x0 < W; x0 += TILE) {
				int n = W - x0 < TILE ? W - x0 : TILE;
				for (int i = 0; i < n; i++) acc[i] = 0.0f;
				for (int j = 0; j < taps; j++) {
					float w = k[j];
					const float *src = pad + x0 + j;
					for (int i = 0; i < n; i++) acc[i] += w * src[i];
				}
				for (int i = 0; i < n; i++) dst[x0 + i] = acc[i];
			}
		}
		free(pad);
	} else {
		for (int y = 0; y < H; y++) {
			float *dst = out + (size_t)y * W;
			for (int x0 = 0; x0 < W; x0 += TILE) {
				int n = W - x0 < TILE ? W - x0 : TILE;
				for (int i = 0; i < n; i++) acc[i] = 0.0f;
				for (int j = 0; j < taps; j++) {
					int sy = y + j - r;
					if (sy < 0 || sy >= H) { if (mode == 1) continue; sy = mirror(sy, H); }
					float w = k[j];
					const float *src = in + (size_t)sy * W + x0;
					for (int i = 0; i < n; i++) acc[i] += w * src[i];
				}
				for (int i = 0; i < n; i++) dst[x0 + i] = acc[i];
			}
		}
	}
}
