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
                  const double *p, float *out)
{
	const double depth = p[0], bend = p[1], disp = p[2], zoom = p[3], saturate = p[4], tintAmount = p[5];
	const double haze = p[6], shine = p[7], shortSide = p[8];
	const double *tint = p + 9, *color = p + 12;
	const double lx = p[15], ly = p[16], hazeColor = p[17];
	const double norm = hypot(lx, ly) != 0 ? hypot(lx, ly) : 1.0;
	const double halfDiag = .5 * hypot((double)w, (double)h);
	const double ks[3] = {1.0, 0.0, -1.0};
	const double maxX = bigW - 1.001, maxY = bigH - 1.001;
	double veil[3];
	for (int c = 0; c < 3; c++) veil[c] = .62 * (1 + (color[c] - 1) * hazeColor);

	for (int y = 0; y < h; y++) {
		for (int x = 0; x < w; x++) {
			const long i = (long)y * w + x;
			const double u = 1.0 - bev[i];
			double pull = 1.5 * (bend < 1.0 ? bend : 1.0) * depth * u * u * (1 + u);
			const double inTo = into[i];
			pull *= (1.0 + 0.55 * inTo);
			const double frost = bev[i];
			double rgb[3];
			for (int c = 0; c < 3; c++) {
				const double k = ks[c];
				const double zk = zoom * (1.0 + .03 * disp * k * (1.0 - inTo));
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
