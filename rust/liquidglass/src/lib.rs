// SPDX-License-Identifier: GPL-3.0-or-later
// LevityDash liquid-glass kernels. Copyright (C) LevityDash contributors.
// This program is free software: you can redistribute it and/or modify it under the terms of the GNU General
// Public License as published by the Free Software Foundation, either version 3 of the License, or (at your
// option) any later version. It is distributed WITHOUT ANY WARRANTY; see <https://www.gnu.org/licenses/>.
//
// A port of src/LevityDash/lib/native/kernels.c (`glass_liquid`, `box_pass`): same formulas, f64 inside, the same
// clamps and bilinear reads, float32 rounding where the C rounds. Parallel over rows with rayon, GIL released.

use numpy::{PyArray3, PyArrayDyn, PyArrayMethods, PyReadonlyArray1, PyReadonlyArray2, PyReadonlyArray3,
            PyReadonlyArrayDyn, PyUntypedArrayMethods};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use rayon::prelude::*;

#[inline(always)]
fn clampd(v: f64, lo: f64, hi: f64) -> f64 {
	if v < lo { lo } else if v > hi { hi } else { v }
}

fn slice2<'a>(a: &'a PyReadonlyArray2<'_, f32>, name: &str) -> PyResult<&'a [f32]> {
	a.as_slice().map_err(|_| PyValueError::new_err(format!("{name} must be C-contiguous float32")))
}

#[pyfunction]
#[pyo3(signature = (big, soft, pad, fx, fy, bev, ox, oy, into, sdf, rim_light, hairline, params))]
#[allow(clippy::too_many_arguments)]
fn liquid_face<'py>(
	py: Python<'py>,
	big: PyReadonlyArray3<'py, f32>,
	soft: PyReadonlyArray3<'py, f32>,
	pad: i64,
	fx: PyReadonlyArray2<'py, f32>,
	fy: PyReadonlyArray2<'py, f32>,
	bev: PyReadonlyArray2<'py, f32>,
	ox: PyReadonlyArray2<'py, f32>,
	oy: PyReadonlyArray2<'py, f32>,
	into: PyReadonlyArray2<'py, f32>,
	sdf: PyReadonlyArray2<'py, f32>,
	rim_light: PyReadonlyArray2<'py, f32>,
	hairline: PyReadonlyArray2<'py, f32>,
	params: PyReadonlyArray1<'py, f64>,
) -> PyResult<Bound<'py, PyArray3<f32>>> {
	let [h, w] = *fx.shape() else { return Err(PyValueError::new_err("fx must be 2D")) };
	let [big_h, big_w, _] = *big.shape() else { unreachable!() };
	if big.shape() != soft.shape() || big.shape()[2] != 3 {
		return Err(PyValueError::new_err("big and soft must be the same H x W x 3 shape"));
	}
	for (n, a) in [("fy", &fy), ("bev", &bev), ("ox", &ox), ("oy", &oy), ("into", &into), ("sdf", &sdf),
	               ("rim_light", &rim_light), ("hairline", &hairline)] {
		if a.shape() != [h, w] {
			return Err(PyValueError::new_err(format!("{n} must be {h} x {w}")));
		}
	}
	let big_s = big.as_slice().map_err(|_| PyValueError::new_err("big must be C-contiguous float32"))?;
	let soft_s = soft.as_slice().map_err(|_| PyValueError::new_err("soft must be C-contiguous float32"))?;
	let (fx_s, fy_s, bev_s, ox_s, oy_s) = (slice2(&fx, "fx")?, slice2(&fy, "fy")?, slice2(&bev, "bev")?,
	                                       slice2(&ox, "ox")?, slice2(&oy, "oy")?);
	let (into_s, sdf_s, rim_s, hair_s) = (slice2(&into, "into")?, slice2(&sdf, "sdf")?,
	                                      slice2(&rim_light, "rim_light")?, slice2(&hairline, "hairline")?);
	let p = params.as_slice().map_err(|_| PyValueError::new_err("params must be contiguous float64"))?;
	if p.len() < 20 {
		return Err(PyValueError::new_err("params too short"));
	}
	let lut_n = if p[18] > 0.5 { p[18] as usize } else { 0 };
	if lut_n > 0 && p.len() < 20 + lut_n {
		return Err(PyValueError::new_err("params shorter than its lookup table"));
	}
	if lut_n == 1 {
		return Err(PyValueError::new_err("lookup table needs at least 2 entries"));
	}
	if big_h < 2 || big_w < 2 {
		return Err(PyValueError::new_err("big is too small"));
	}

	let (depth, bend, disp, zoom, saturate, tint_amount) = (p[0], p[1], p[2], p[3], p[4], p[5]);
	let (haze, shine, short_side) = (p[6], p[7], p[8]);
	let tint = [p[9], p[10], p[11]];
	let color = [p[12], p[13], p[14]];
	let (lx, ly, haze_color) = (p[15], p[16], p[17]);
	let snell = p[18] > 0.5;
	let mid_disp = p[19];
	let lut: &[f64] = &p[20..];
	let norm = if lx.hypot(ly) != 0.0 { lx.hypot(ly) } else { 1.0 };
	let half_diag = 0.5 * (w as f64).hypot(h as f64);
	let max_x = big_w as f64 - 1.001;
	let max_y = big_h as f64 - 1.001;
	let ks = [1.0f64, 0.0, -1.0];
	let mut veil = [0.0f64; 3];
	for c in 0..3 {
		veil[c] = 0.62 * (1.0 + (color[c] - 1.0) * haze_color);
	}
	let (wi, hi, big_wi) = (w as i64, h as i64, big_w as i64);
	let _ = hi;

	let out: Vec<f32> = py.allow_threads(|| {
		let mut out = vec![0.0f32; h * w * 3];
		out.par_chunks_mut(w * 3).enumerate().for_each(|(y, row)| {
			for x in 0..w {
				let i = y * w + x;
				let b = bev_s[i] as f64;
				let u = 1.0 - b;
				let mut pull;
				if snell {
					let fpos = clampd(b, 0.0, 1.0) * (lut_n - 1) as f64;
					let k0 = if (fpos as i64) < lut_n as i64 - 2 { fpos as i64 } else { lut_n as i64 - 2 } as usize;
					let fk = fpos - k0 as f64;
					pull = (if bend < 1.0 { bend } else { 1.0 }) * depth * (lut[k0] * (1.0 - fk) + lut[k0 + 1] * fk);
				} else {
					pull = 1.5 * (if bend < 1.0 { bend } else { 1.0 }) * depth * u * u * (1.0 + u);
				}
				let in_to = into_s[i] as f64;
				if !snell {
					pull *= 1.0 + 0.55 * in_to;
				}
				let frost = b;
				let mut rgb = [0.0f64; 3];
				for c in 0..3 {
					let k = ks[c];
					let zk = zoom * (1.0 + 0.03 * mid_disp * disp * k * (1.0 - in_to));
					let cx = pad as f64 + w as f64 / 2.0 + fx_s[i] as f64 / zk - 0.5;
					let cy = pad as f64 + h as f64 / 2.0 + fy_s[i] as f64 / zk - 0.5;
					let reach = pull * (1.0 + 0.08 * disp * k * (1.0 - in_to));
					let sx = clampd(cx - ox_s[i] as f64 * reach, 0.0, max_x);
					let sy = clampd(cy - oy_s[i] as f64 * reach, 0.0, max_y);
					let x0 = sx as i64;
					let y0 = sy as i64;
					let tx = sx - x0 as f64;
					let ty = sy - y0 as f64;
					let a = ((y0 * big_wi + x0) * 3) as usize + c;
					let bb = a + 3;
					let d = a + (big_wi * 3) as usize;
					let e = d + 3;
					let sharp = (big_s[a] as f64 * (1.0 - tx) + big_s[bb] as f64 * tx) * (1.0 - ty)
						+ (big_s[d] as f64 * (1.0 - tx) + big_s[e] as f64 * tx) * ty;
					let fuzzy = (soft_s[a] as f64 * (1.0 - tx) + soft_s[bb] as f64 * tx) * (1.0 - ty)
						+ (soft_s[d] as f64 * (1.0 - tx) + soft_s[e] as f64 * tx) * ty;
					rgb[c] = sharp * (1.0 - frost) + fuzzy * frost;
				}
				let grey = rgb[0] * 0.2126 + rgb[1] * 0.7152 + rgb[2] * 0.0722;
				let sd = sdf_s[i] as f64;
				let inner = ((if sd < 0.0 { sd } else { 0.0 }) / (0.18 * short_side)).exp();
				let amount = tint_amount * ((1.0 - b) * 0.85 + b * (0.85 + 0.15 * inner));
				let fxv = fx_s[i] as f64;
				let fyv = fy_s[i] as f64;
				let side = (fxv * lx + fyv * ly) / (norm * half_diag);
				let top = clampd(0.5 - fyv / h as f64, 0.0, 1.0);
				let mist = haze * (0.16 * b * b + 0.10 * top * b);
				let lit1 = clampd(rim_s[i] as f64 * shine, 0.0, 1.0);
				let lit2 = hair_s[i] as f64 * shine;
				for c in 0..3 {
					let mut v = clampd(grey + (rgb[c] - grey) * saturate, 0.0, 1.0);
					v = v * (1.0 - amount) + tint[c] * amount;
					v = clampd(v * (1.0 + 0.10 * side) + 0.04 * (if side > 0.0 { side } else { 0.0 }), 0.0, 1.0);
					if haze > 0.0 {
						v = v * (1.0 - mist) + veil[c] * mist;
					}
					if shine > 0.0 {
						v = v * (1.0 - lit1) + color[c] * lit1;
						v = v * (1.0 - lit2) + color[c] * lit2;
					}
					row[x * 3 + c] = v as f32;
				}
			}
		});
		out
	});
	let _ = wi;
	let arr = numpy::PyArray1::from_vec(py, out);
	arr.reshape([h, w, 3])
}

/// A raw pointer that may cross threads: every thread writes a distinct set of elements.
#[derive(Clone, Copy)]
struct SendPtr(*mut f32);
unsafe impl Send for SendPtr {}
unsafe impl Sync for SendPtr {}

#[inline(always)]
fn clampi(v: i64, lo: i64, hi: i64) -> i64 {
	if v < lo { lo } else if v > hi { hi } else { v }
}

/// One clamped-edge box pass, `inp` to `out` (h x w x c), as `box_pass` in the C: double running sum, float32 result.
fn box_pass(inp: &[f32], out: &mut [f32], h: usize, w: usize, c: usize, axis: usize, r: i64) {
	let inv = 1.0 / (2 * r + 1) as f64;
	let row_len = w * c;
	if axis == 0 {
		// blocks of columns, each thread owning its own columns of every row
		const BLOCK: usize = 64;
		let ptr = SendPtr(out.as_mut_ptr());
		let blocks = (row_len + BLOCK - 1) / BLOCK;
		(0..blocks).into_par_iter().for_each(|blk| {
			let ptr = ptr;
			let k0 = blk * BLOCK;
			let k1 = (k0 + BLOCK).min(row_len);
			let n = k1 - k0;
			let mut sum = vec![0.0f64; n];
			for j in -r..=r {
				let row = clampi(j, 0, h as i64 - 1) as usize * row_len;
				for k in 0..n {
					sum[k] += inp[row + k0 + k] as f64;
				}
			}
			for y in 0..h {
				let add = clampi(y as i64 + r + 1, 0, h as i64 - 1) as usize * row_len + k0;
				let sub = clampi(y as i64 - r, 0, h as i64 - 1) as usize * row_len + k0;
				let o = y * row_len + k0;
				for k in 0..n {
					// SAFETY: this block alone writes columns k0..k1 of each row
					unsafe { *ptr.0.add(o + k) = (sum[k] * inv) as f32 };
					sum[k] += inp[add + k] as f64 - inp[sub + k] as f64;
				}
			}
		});
		return;
	}
	out.par_chunks_mut(row_len).enumerate().for_each(|(y, o)| {
		let row = &inp[y * row_len..(y + 1) * row_len];
		for ch in 0..c {
			let mut sum = 0.0f64;
			for j in -r..=r {
				sum += row[clampi(j, 0, w as i64 - 1) as usize * c + ch] as f64;
			}
			for x in 0..w {
				o[x * c + ch] = (sum * inv) as f32;
				sum += row[clampi(x as i64 + r + 1, 0, w as i64 - 1) as usize * c + ch] as f64
					- row[clampi(x as i64 - r, 0, w as i64 - 1) as usize * c + ch] as f64;
			}
		}
	});
}

/// Three vertical then three horizontal clamped-edge box passes of half-width `radius`, over a 2D or 3D float32 array.
#[pyfunction]
fn box_blur<'py>(py: Python<'py>, a: PyReadonlyArrayDyn<'py, f32>, radius: i64) -> PyResult<Bound<'py, PyArrayDyn<f32>>> {
	let shape: Vec<usize> = a.shape().to_vec();
	if shape.len() != 2 && shape.len() != 3 {
		return Err(PyValueError::new_err("box_blur wants a 2D or 3D array"));
	}
	if radius < 0 {
		return Err(PyValueError::new_err("radius must not be negative"));
	}
	let (h, w) = (shape[0], shape[1]);
	let c = if shape.len() == 3 { shape[2] } else { 1 };
	let src = a.as_slice().map_err(|_| PyValueError::new_err("a must be C-contiguous float32"))?;
	let done: Vec<f32> = py.allow_threads(|| {
		if h == 0 || w == 0 || c == 0 {
			return src.to_vec();
		}
		let mut source = src.to_vec();
		let mut target = vec![0.0f32; source.len()];
		for axis in 0..2 {
			for _ in 0..3 {
				box_pass(&source, &mut target, h, w, c, axis, radius);
				std::mem::swap(&mut source, &mut target);
			}
		}
		source
	});
	let flat = numpy::PyArray1::from_vec(py, done);
	Ok(flat.reshape(shape)?.into_any().downcast_into::<PyArrayDyn<f32>>().map_err(|e| PyValueError::new_err(e.to_string()))?)
}

#[pymodule]
fn liquidglass(m: &Bound<'_, PyModule>) -> PyResult<()> {
	m.add_function(wrap_pyfunction!(liquid_face, m)?)?;
	m.add_function(wrap_pyfunction!(box_blur, m)?)?;
	m.add("__version__", env!("CARGO_PKG_VERSION"))?;
	Ok(())
}
