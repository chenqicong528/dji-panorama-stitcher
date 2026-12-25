"""CUDA GPU acceleration for panorama projection, blending and Jacobi hole filling.

Uses CuPy (cupy-cuda11x) with NVIDIA wheel DLLs loaded explicitly on Windows so no
system CUDA toolkit or CUDA_PATH environment variable is required. Works on GTX 16xx
and newer with R452+ drivers (CUDA 11.x minor-version compatibility). If GPU or DLL
initialization fails at any step, get_gpu() returns None and the pipeline falls back
to the CPU path seamlessly.
"""
from __future__ import annotations

import glob
import math
import os
import sysconfig
import threading
import warnings

import numpy as np

_DLL_HANDLES: list = []
_PRELOAD_HANDLES: list = []
_GPU_SINGLETON = None
_GPU_INIT_LOCK = threading.Lock()

_CUDA_SRC = r"""
extern "C" __device__ inline float s2l_lookup(const float* lut, float v) {
    float s = fminf(fmaxf(v, 0.0f), 255.0f);
    int idx = (int)(s * (8192.0f / 255.0f) + 0.5f);
    if (idx > 8192) idx = 8192;
    return lut[idx];
}

extern "C" __device__ inline float l2s_lookup(const float* lut, float v) {
    float l = fminf(fmaxf(v, 0.0f), 255.0f);
    int idx = (int)(l * (8192.0f / 255.0f) + 0.5f);
    if (idx > 8192) idx = 8192;
    return lut[idx];
}

extern "C" __device__ inline void ray_to_uv(
    float gx, float gy, float lon_left, float lon_step, float lat_top, float lat_step,
    float r00, float r01, float r02, float r10, float r11, float r12, float r20, float r21, float r22,
    float focal, float cx, float cy, float k1, float k2, float cw, float ch,
    float& u, float& v, int& valid, float& w_ang, float& fade, float power)
{
    float lon = lon_left + (gx + 0.5f) * lon_step;
    float lat = lat_top - (gy + 0.5f) * lat_step;
    float cl = cosf(lat);
    float sl = sinf(lat);
    float sn = sinf(lon);
    float cs = cosf(lon);
    float wx = cl * sn, wy = sl, wz = cl * cs;
    float dx = r00 * wx + r01 * wy + r02 * wz;
    float dy = r10 * wx + r11 * wy + r12 * wz;
    float dz = r20 * wx + r21 * wy + r22 * wz;
    int front = dz > 1e-6f;
    float zs = front ? dz : 1.0f;
    float xu = dx / zs, yu = dy / zs;
    float ct = fminf(fmaxf(1.0f / sqrtf(xu * xu + yu * yu + 1.0f), 0.0f), 1.0f);
    float r2 = fminf(xu * xu + yu * yu, 4.0f);
    float radial = 1.0f + k1 * r2 + k2 * r2 * r2;
    u = cx + focal * (xu * radial);
    v = cy + focal * (yu * radial);
    valid = (front && u >= 1.0f && u <= cw - 2.0f && v >= 1.0f && v <= ch - 2.0f) ? 1 : 0;
    float mind = fminf(cw, ch);
    float edge_d = fminf(fminf(u, cw - 1.0f - u), fminf(v, ch - 1.0f - v));
    float ts = fminf(fmaxf(edge_d / (mind * 0.12f), 0.0f), 1.0f);
    float taper = ts * ts * (3.0f - 2.0f * ts);
    w_ang = powf(ct, 2.0f * power) * (0.15f + 0.85f * taper);
    if (!valid) w_ang = 0.0f;
    // Smooth C1 fade to zero at frame valid border (never a hard binary cut)
    float tf = fminf(fmaxf(edge_d / (mind * 0.08f), 0.0f), 1.0f);
    fade = valid ? (tf * tf * (3.0f - 2.0f * tf)) : 0.0f;
}

extern "C" __device__ inline void sample_linear(const unsigned char* src, int sw, int sh,
    float u, float v, const float* lut_s2l, float& lr, float& lg, float& lb)
{
    if (u < 0.0f) u = 0.0f;
    if (u > sw - 1.001f) u = sw - 1.001f;
    if (v < 0.0f) v = 0.0f;
    if (v > sh - 1.001f) v = sh - 1.001f;
    int x0 = (int)floorf(u); float fx = u - x0; int x1 = x0 + 1; if (x1 > sw - 1) x1 = sw - 1;
    int y0 = (int)floorf(v); float fy = v - y0; int y1 = y0 + 1; if (y1 > sh - 1) y1 = sh - 1;
    const unsigned char* p00 = src + (y0 * sw + x0) * 3;
    const unsigned char* p10 = src + (y0 * sw + x1) * 3;
    const unsigned char* p01 = src + (y1 * sw + x0) * 3;
    const unsigned char* p11 = src + (y1 * sw + x1) * 3;
    float w00 = (1.0f - fx) * (1.0f - fy), w10 = fx * (1.0f - fy), w01 = (1.0f - fx) * fy, w11 = fx * fy;
    float r = w00 * p00[0] + w10 * p10[0] + w01 * p01[0] + w11 * p11[0];
    float g = w00 * p00[1] + w10 * p10[1] + w01 * p01[1] + w11 * p11[1];
    float b = w00 * p00[2] + w10 * p10[2] + w01 * p01[2] + w11 * p11[2];
    lr = s2l_lookup(lut_s2l, r);
    lg = s2l_lookup(lut_s2l, g);
    lb = s2l_lookup(lut_s2l, b);
}

extern "C" __device__ inline void bilinear_map(const float* mp, int pw, int ph, int nch,
    float gx, float gy, float Wc, float Hc, float& out0, float& out1, float& out2)
{
    float px = (gx + 0.5f) * pw / Wc - 0.5f;
    float py = (gy + 0.5f) * ph / Hc - 0.5f;
    if (px < 0.0f) px = 0.0f; if (px > pw - 1.001f) px = pw - 1.001f;
    if (py < 0.0f) py = 0.0f; if (py > ph - 1.001f) py = ph - 1.001f;
    int x0 = (int)floorf(px); float fx = px - x0; int x1 = x0 + 1; if (x1 > pw - 1) x1 = pw - 1;
    int y0 = (int)floorf(py); float fy = py - y0; int y1 = y0 + 1; if (y1 > ph - 1) y1 = ph - 1;
    float w00 = (1.0f - fx) * (1.0f - fy), w10 = fx * (1.0f - fy), w01 = (1.0f - fx) * fy, w11 = fx * fy;
    int i00 = (y0 * pw + x0) * nch, i10 = (y0 * pw + x1) * nch, i01 = (y1 * pw + x0) * nch, i11 = (y1 * pw + x1) * nch;
    out0 = w00 * mp[i00] + w10 * mp[i10] + w01 * mp[i01] + w11 * mp[i11];
    if (nch == 3) {
        out1 = w00 * mp[i00 + 1] + w10 * mp[i10 + 1] + w01 * mp[i01 + 1] + w11 * mp[i11 + 1];
        out2 = w00 * mp[i00 + 2] + w10 * mp[i10 + 2] + w01 * mp[i01 + 2] + w11 * mp[i11 + 2];
    } else {
        out1 = out0; out2 = out0;
    }
}

extern "C" __global__ void probe_kernel(
    float* acc_lw, float* acc_w, float* acc_cov, float* acc_rgbw,
    const unsigned char* src, int sw, int sh, int want_rgb,
    float r00, float r01, float r02, float r10, float r11, float r12, float r20, float r21, float r22,
    float focal, float cx, float cy, float k1, float k2, float cw_s, float ch_s,
    float lon_left, float lon_step, float lat_top, float lat_step,
    int x0, int y0, int tw, int th, int full_w, int full_h, float power,
    const float* lut_s2l)
{
    int tx = blockIdx.x * blockDim.x + threadIdx.x;
    int ty = blockIdx.y * blockDim.y + threadIdx.y;
    if (tx >= tw || ty >= th) return;
    int gx = x0 + tx, gy = y0 + ty;
    float u, v, wa, fd; int valid;
    ray_to_uv(gx, gy, lon_left, lon_step, lat_top, lat_step, r00, r01, r02, r10, r11, r12, r20, r21, r22,
              focal, cx, cy, k1, k2, cw_s, ch_s, u, v, valid, wa, fd, power);
    long idx = (long)gy * full_w + gx;
    float lr = 0, lg = 0, lb = 0;
    if (valid) sample_linear(src, sw, sh, u, v, lut_s2l, lr, lg, lb);
    float lum = (0.2126f * lr + 0.7152f * lg + 0.0722f * lb) * wa;
    acc_lw[idx] += lum;
    acc_w[idx] += wa;
    if (acc_cov[idx] < (valid ? 1.0f : 0.0f)) acc_cov[idx] = valid ? 1.0f : 0.0f;
    if (want_rgb) {
        acc_rgbw[idx * 3] += lr * wa;
        acc_rgbw[idx * 3 + 1] += lg * wa;
        acc_rgbw[idx * 3 + 2] += lb * wa;
    }
}

extern "C" __global__ void warp_linear_kernel(
    float* out_lin, float* out_w, float* out_fade, unsigned char* out_valid,
    const unsigned char* src, int sw, int sh,
    float r00, float r01, float r02, float r10, float r11, float r12, float r20, float r21, float r22,
    float focal, float cx, float cy, float k1, float k2, float cw_s, float ch_s,
    float lon_left, float lon_step, float lat_top, float lat_step,
    int x0, int y0, int tw, int th, float power, const float* lut_s2l)
{
    int tx = blockIdx.x * blockDim.x + threadIdx.x;
    int ty = blockIdx.y * blockDim.y + threadIdx.y;
    if (tx >= tw || ty >= th) return;
    int gx = x0 + tx, gy = y0 + ty;
    float u, v, wa, fd; int valid;
    ray_to_uv(gx, gy, lon_left, lon_step, lat_top, lat_step, r00, r01, r02, r10, r11, r12, r20, r21, r22,
              focal, cx, cy, k1, k2, cw_s, ch_s, u, v, valid, wa, fd, power);
    long idx = (long)ty * tw + tx;
    float lr = 0, lg = 0, lb = 0;
    if (valid) sample_linear(src, sw, sh, u, v, lut_s2l, lr, lg, lb);
    out_lin[idx * 3] = lr; out_lin[idx * 3 + 1] = lg; out_lin[idx * 3 + 2] = lb;
    out_w[idx] = wa;
    out_fade[idx] = fd;
    out_valid[idx] = valid ? 1 : 0;
}

extern "C" __global__ void owner_mask_kernel(
    float* m_out, float* u_out, float* v_out,
    const int* owner, int owner_w,
    float r00, float r01, float r02, float r10, float r11, float r12, float r20, float r21, float r22,
    float focal, float cx, float cy, float k1, float k2, float cw_s, float ch_s,
    float lon_left, float lon_step, float lat_top, float lat_step,
    int x0, int y0, int tw, int th, float power, int frame_id)
{
    int tx = blockIdx.x * blockDim.x + threadIdx.x;
    int ty = blockIdx.y * blockDim.y + threadIdx.y;
    if (tx >= tw || ty >= th) return;
    int gx = x0 + tx, gy = y0 + ty;
    float u, v, wa, fd; int valid;
    ray_to_uv(gx, gy, lon_left, lon_step, lat_top, lat_step, r00, r01, r02, r10, r11, r12, r20, r21, r22,
              focal, cx, cy, k1, k2, cw_s, ch_s, u, v, valid, wa, fd, power);
    long i = (long)ty * tw + tx;
    long oi = (long)gy * owner_w + gx;
    int own = owner[oi];
    float w = (own == frame_id) ? fd : 0.0f;
    m_out[i] = w;
    u_out[i] = u; v_out[i] = v;
}

extern "C" __global__ void gauss_h_kernel(const float* in, float* out, int w, int h, int rad, const float* kc, int wrap_x) {
    int x = blockIdx.x * blockDim.x + threadIdx.x;
    int y = blockIdx.y * blockDim.y + threadIdx.y;
    if (x >= w || y >= h) return;
    float s = 0.0f;
    for (int k = -rad; k <= rad; k++) {
        int xx = x + k;
        if (wrap_x) {
            xx = xx % w; if (xx < 0) xx += w;
        } else {
            if (xx < 0) xx = 0; if (xx >= w) xx = w - 1;
        }
        s += in[(long)y * w + xx] * kc[k + rad];
    }
    out[(long)y * w + x] = s;
}

extern "C" __global__ void gauss_v_kernel(const float* in, float* out, int w, int h, int rad, const float* kc, int wrap_y) {
    int x = blockIdx.x * blockDim.x + threadIdx.x;
    int y = blockIdx.y * blockDim.y + threadIdx.y;
    if (x >= w || y >= h) return;
    float s = 0.0f;
    for (int k = -rad; k <= rad; k++) {
        int yy = y + k;
        if (wrap_y) {
            yy = yy % h; if (yy < 0) yy += h;
        } else {
            if (yy < 0) yy = 0; if (yy >= h) yy = h - 1;
        }
        s += in[(long)yy * w + x] * kc[k + rad];
    }
    out[(long)y * w + x] = s;
}

extern "C" __global__ void blend_accum_kernel(
    float* acc_srgb, float* acc_w, float* acc_cov,
    const float* bmap, const float* u_in, const float* v_in,
    const unsigned char* src, int sw, int sh,
    const float* gmap, int gpw, int gph, int gnch, int has_gm,
    const float* omap, int opw, int oph, int has_om, float scalar,
    const float* lut_s2l, const float* lut_l2s,
    float lon_left, float lon_step, float lat_top, float lat_step,
    float r00, float r01, float r02, float r10, float r11, float r12, float r20, float r21, float r22,
    float focal, float cx, float cy, float k1, float k2, float cw_s, float ch_s,
    int x0, int y0, int tw, int th, int full_w, int full_h, float power, int mode)
{
    int tx = blockIdx.x * blockDim.x + threadIdx.x;
    int ty = blockIdx.y * blockDim.y + threadIdx.y;
    if (tx >= tw || ty >= th) return;
    long ti = (long)ty * tw + tx;
    float u = u_in[ti], v = v_in[ti];
    float uu, vv, wa, fd; int valid;
    ray_to_uv(x0 + tx, y0 + ty, lon_left, lon_step, lat_top, lat_step, r00, r01, r02, r10, r11, r12, r20, r21, r22,
              focal, cx, cy, k1, k2, cw_s, ch_s, uu, vv, valid, wa, fd, power);
    if (!valid) return;
    long oi = (long)(y0 + ty) * full_w + (x0 + tx);
    float sr = s2l_lookup(lut_l2s, 0.0f), sg = sr, sb = sr;
    float lr, lg, lb;
    sample_linear(src, sw, sh, u, v, lut_s2l, lr, lg, lb);
    float g0 = scalar, g1 = scalar, g2 = scalar;
    if (has_gm) {
        bilinear_map(gmap, gpw, gph, gnch, (float)(x0 + tx), (float)(y0 + ty), (float)full_w, (float)full_h, g0, g1, g2);
    }
    float o0 = 0, o1 = 0, o2 = 0;
    if (has_om) {
        bilinear_map(omap, opw, oph, 3, (float)(x0 + tx), (float)(y0 + ty), (float)full_w, (float)full_h, o0, o1, o2);
    }
    lr = lr * g0 + o0; lg = lg * g1 + o1; lb = lb * g2 + o2;
    sr = l2s_lookup(lut_l2s, lr); sg = l2s_lookup(lut_l2s, lg); sb = l2s_lookup(lut_l2s, lb);

    float w = bmap[ti] * fd;
    if (mode == 0) {
        // angular weight mode: use w_ang directly
        w = wa;
    }
    acc_srgb[oi * 3] += sr * w;
    acc_srgb[oi * 3 + 1] += sg * w;
    acc_srgb[oi * 3 + 2] += sb * w;
    acc_w[oi] += w;
    acc_cov[oi] = 1.0f;
}


extern "C" __global__ void warp_srgb_for_twoband_kernel(
    float* out_srgb, float* out_fade, unsigned char* out_valid,
    const unsigned char* src, int sw, int sh,
    const float* gmap, int gpw, int gph, int gnch, int has_gm, float scalar,
    float r00, float r01, float r02, float r10, float r11, float r12, float r20, float r21, float r22,
    float focal, float cx, float cy, float k1, float k2, float cw_s, float ch_s,
    float lon_left, float lon_step, float lat_top, float lat_step,
    int x0, int y0, int tw, int th, int full_w, int full_h, float power, const float* lut_s2l, const float* lut_l2s)
{
    int tx = blockIdx.x * blockDim.x + threadIdx.x;
    int ty = blockIdx.y * blockDim.y + threadIdx.y;
    if (tx >= tw || ty >= th) return;
    int gx = x0 + tx, gy = y0 + ty;
    float u, v, wa, fd; int valid;
    ray_to_uv(gx, gy, lon_left, lon_step, lat_top, lat_step, r00, r01, r02, r10, r11, r12, r20, r21, r22,
              focal, cx, cy, k1, k2, cw_s, ch_s, u, v, valid, wa, fd, power);
    long i = (long)ty * tw + tx;
    float lr = 0, lg = 0, lb = 0;
    if (!valid) {
        out_srgb[i * 3] = 0; out_srgb[i * 3 + 1] = 0; out_srgb[i * 3 + 2] = 0;
        out_fade[i] = 0.0f; out_valid[i] = 0;
        return;
    }
    sample_linear(src, sw, sh, u, v, lut_s2l, lr, lg, lb);
    float g0 = scalar, g1 = scalar, g2 = scalar;
    if (has_gm) {
        bilinear_map(gmap, gpw, gph, gnch, (float)gx, (float)gy, (float)full_w, (float)full_h, g0, g1, g2);
    }
    lr = lr * g0; lg = lg * g1; lb = lb * g2;
    out_srgb[i * 3] = l2s_lookup(lut_l2s, lr);
    out_srgb[i * 3 + 1] = l2s_lookup(lut_l2s, lg);
    out_srgb[i * 3 + 2] = l2s_lookup(lut_l2s, lb);
    out_fade[i] = fd;
    out_valid[i] = 1;
}

extern "C" __global__ void gauss_h_rgb_kernel(const float* in, float* out, int w, int h, int rad, const float* kc) {
    int x = blockIdx.x * blockDim.x + threadIdx.x;
    int y = blockIdx.y * blockDim.y + threadIdx.y;
    if (x >= w || y >= h) return;
    float r = 0.0f, g = 0.0f, b = 0.0f;
    for (int k = -rad; k <= rad; k++) {
        int xx = x + k;
        if (xx < 0) xx = 0; if (xx >= w) xx = w - 1;
        long j = ((long)y * w + xx) * 3;
        float wk = kc[k + rad];
        r += in[j] * wk; g += in[j + 1] * wk; b += in[j + 2] * wk;
    }
    long o = ((long)y * w + x) * 3;
    out[o] = r; out[o + 1] = g; out[o + 2] = b;
}

extern "C" __global__ void gauss_v_rgb_kernel(const float* in, float* out, int w, int h, int rad, const float* kc) {
    int x = blockIdx.x * blockDim.x + threadIdx.x;
    int y = blockIdx.y * blockDim.y + threadIdx.y;
    if (x >= w || y >= h) return;
    float r = 0.0f, g = 0.0f, b = 0.0f;
    for (int k = -rad; k <= rad; k++) {
        int yy = y + k;
        if (yy < 0) yy = 0; if (yy >= h) yy = h - 1;
        long j = ((long)yy * w + x) * 3;
        float wk = kc[k + rad];
        r += in[j] * wk; g += in[j + 1] * wk; b += in[j + 2] * wk;
    }
    long o = ((long)y * w + x) * 3;
    out[o] = r; out[o + 1] = g; out[o + 2] = b;
}

extern "C" __global__ void twoband_accum_kernel(
    float* acc_det, float* acc_wn, float* acc_bas, float* acc_wb, float* acc_cov,
    const float* srgb, const float* base, const float* fade, const unsigned char* valid,
    const float* bn, const float* bw,
    int x0, int y0, int tw, int th, int full_w, int full_h)
{
    int tx = blockIdx.x * blockDim.x + threadIdx.x;
    int ty = blockIdx.y * blockDim.y + threadIdx.y;
    if (tx >= tw || ty >= th) return;
    long ti = (long)ty * tw + tx;
    if (!valid[ti]) return;
    long oi = (long)(y0 + ty) * full_w + (x0 + tx);
    float wn = bn[ti] * fade[ti];
    float wb = bw[ti] * fade[ti];
    acc_det[oi * 3]     += (srgb[ti * 3] - base[ti * 3]) * wn;
    acc_det[oi * 3 + 1] += (srgb[ti * 3 + 1] - base[ti * 3 + 1]) * wn;
    acc_det[oi * 3 + 2] += (srgb[ti * 3 + 2] - base[ti * 3 + 2]) * wn;
    acc_wn[oi] += wn;
    acc_bas[oi * 3]     += base[ti * 3] * wb;
    acc_bas[oi * 3 + 1] += base[ti * 3 + 1] * wb;
    acc_bas[oi * 3 + 2] += base[ti * 3 + 2] * wb;
    acc_wb[oi] += wb;
    acc_cov[oi] = 1.0f;
}

extern "C" __global__ void jacobi_step(const float* in, float* out, const float* bound, const unsigned char* mask, int w, int h) {
    int x = blockIdx.x * blockDim.x + threadIdx.x;
    int y = blockIdx.y * blockDim.y + threadIdx.y;
    if (x >= w || y >= h) return;
    long i = (long)y * w + x;
    if (!mask[i]) {
        out[i * 3] = bound[i * 3]; out[i * 3 + 1] = bound[i * 3 + 1]; out[i * 3 + 2] = bound[i * 3 + 2];
        return;
    }
    int xl = x > 0 ? x - 1 : 0, xr = x < w - 1 ? x + 1 : w - 1;
    int yu = y > 0 ? y - 1 : 0, yd = y < h - 1 ? y + 1 : h - 1;
    out[i * 3]     = 0.25f * (in[((long)y * w + xl) * 3] + in[((long)y * w + xr) * 3] + in[((long)yu * w + x) * 3] + in[((long)yd * w + x) * 3]);
    out[i * 3 + 1] = 0.25f * (in[((long)y * w + xl) * 3 + 1] + in[((long)y * w + xr) * 3 + 1] + in[((long)yu * w + x) * 3 + 1] + in[((long)yd * w + x) * 3 + 1]);
    out[i * 3 + 2] = 0.25f * (in[((long)y * w + xl) * 3 + 2] + in[((long)y * w + xr) * 3 + 2] + in[((long)yu * w + x) * 3 + 2] + in[((long)yd * w + x) * 3 + 2]);
}
"""


def _bootstrap_dlls() -> None:
    if os.name != "nt":
        return
    purelib = sysconfig.get_path("purelib")
    nvd_root = os.path.join(purelib, "nvidia")
    for bdir in glob.glob(os.path.join(nvd_root, "*", "bin")):
        if os.path.isdir(bdir):
            _DLL_HANDLES.append(os.add_dll_directory(bdir))
            if bdir not in os.environ.get("PATH", ""):
                os.environ["PATH"] = bdir + os.pathsep + os.environ.get("PATH", "")
    rt_bin = os.path.join(nvd_root, "cuda_runtime", "bin")
    nvrtc_bin = os.path.join(nvd_root, "cuda_nvrtc", "bin")
    for pat in ("cudart64_*.dll",):
        for p in sorted(glob.glob(os.path.join(rt_bin, pat))):
            _PRELOAD_HANDLES.append(__import__("ctypes").CDLL(p))
    # Preload nvrtc-builtins before nvrtc itself so NVRTC finds builtins at runtime
    for p in sorted(glob.glob(os.path.join(nvrtc_bin, "nvrtc-builtins64_*.dll"))):
        _PRELOAD_HANDLES.append(__import__("ctypes").CDLL(p))
    for p in sorted(glob.glob(os.path.join(nvrtc_bin, "nvrtc64_*.dll"))):
        _PRELOAD_HANDLES.append(__import__("ctypes").CDLL(p))


class GpuEngine:
    def __init__(self) -> None:
        _bootstrap_dlls()
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message="CUDA path could not be detected", category=UserWarning)
            import cupy as cp
        self.cp = cp
        if cp.cuda.runtime.getDeviceCount() < 1:
            raise RuntimeError("no CUDA device")
        cp.cuda.Device(0).use()
        props = cp.cuda.runtime.getDeviceProperties(0)
        self.name = props["name"].decode("utf-8", errors="replace")
        self.major = int(props["major"])
        self.minor = int(props["minor"])
        self.module = cp.RawModule(code=_CUDA_SRC)
        self.k_probe = self.module.get_function("probe_kernel")
        self.k_warp = self.module.get_function("warp_linear_kernel")
        self.k_mask = self.module.get_function("owner_mask_kernel")
        self.k_gh = self.module.get_function("gauss_h_kernel")
        self.k_gv = self.module.get_function("gauss_v_kernel")
        self.k_blend = self.module.get_function("blend_accum_kernel")
        self.k_jacobi = self.module.get_function("jacobi_step")
        self.k_warp_tb = self.module.get_function("warp_srgb_for_twoband_kernel")
        self.k_gh_rgb = self.module.get_function("gauss_h_rgb_kernel")
        self.k_gv_rgb = self.module.get_function("gauss_v_rgb_kernel")
        self.k_tb_accum = self.module.get_function("twoband_accum_kernel")

        from .color import LUT_S2L, LUT_L2S
        self.lut_s2l = cp.asarray(np.ascontiguousarray(LUT_S2L, dtype=np.float32))
        self.lut_l2s = cp.asarray(np.ascontiguousarray(LUT_L2S, dtype=np.float32))
        # Warm-up tiny probe run to validate kernel execution on device 0
        a = cp.zeros(16, dtype=cp.float32)
        a += 1.0
        assert float(cp.asnumpy(a)[0]) == 1.0
        self._kc_cache: dict[tuple[int, float], object] = {}
        self._buf_cache: dict[tuple, object] = {}

    def _kc(self, ks: int, sigma: float):
        key = (ks, round(float(sigma), 4))
        kc = self._kc_cache.get(key)
        if kc is None:
            import cv2
            k = cv2.getGaussianKernel(ks, float(sigma)).astype(np.float32).ravel()
            kc = self.cp.asarray(k)
            self._kc_cache[key] = kc
        return kc

    def _gauss_blur_gpu(self, m_gpu, ks: int, sigma: float, wrap_x: bool = True):
        cp = self.cp
        h, w = m_gpu.shape
        tmp = cp.empty_like(m_gpu)
        out = cp.empty_like(m_gpu)
        kc = self._kc(ks, sigma)
        rad = ks // 2
        block = (32, 8)
        grid = ((w + 31) // 32, (h + 7) // 8)
        self.k_gh(grid, block, (m_gpu, tmp, np.int32(w), np.int32(h), np.int32(rad), kc, np.int32(1 if wrap_x else 0)))
        self.k_gv(grid, block, (tmp, out, np.int32(w), np.int32(h), np.int32(rad), kc, np.int32(0)))
        return out

    def warp_tiles(self, fm, cam, R, canvas, power: float = 3.0):
        """GPU drop-in replacement for geometry.warp_tiles_to_linear (returns LTile list)."""
        from .geometry import frame_span, bbox_rects, LTile
        from .metadata import load_frame
        cp = self.cp

        fov_h = 2.0 * math.atan(cam.width / (2.0 * cam.focal))
        span_deg = max(1e-6, math.degrees(canvas.lon_span))
        tw_load = max(64, int(math.ceil(canvas.width * (fov_h / math.radians(span_deg)) * 1.05)))
        img, scale = load_frame(fm.path, cam.width, target_w=tw_load)
        cam_s = cam.scaled(scale)
        span = frame_span(cam)
        rects = bbox_rects(span, canvas)
        src_gpu = cp.asarray(np.ascontiguousarray(img))
        sw, sh = int(cam_s.width), int(cam_s.height)
        Rf = np.asarray(R, dtype=np.float32).ravel().tolist()
        lon_step = np.float32(canvas.lon_span / canvas.width)
        lat_step = np.float32(canvas.lat_span / canvas.height)
        lon_left = np.float32(canvas.lon_left)
        lat_top = np.float32(canvas.lat_top)
        mind = float(min(cam_s.width, cam_s.height))
        out: list = []
        for (x0, x1, y0, y1) in rects:
            tw, th = x1 - x0, y1 - y0
            if tw <= 0 or th <= 0:
                continue
            lin_gpu = cp.zeros((th, tw, 3), np.float32)
            w_gpu = cp.zeros((th, tw), np.float32)
            f_gpu = cp.zeros((th, tw), np.float32)
            v_gpu = cp.zeros((th, tw), np.uint8)
            block = (32, 8)
            grid = ((tw + 31) // 32, (th + 7) // 8)
            self.k_warp(grid, block, (
                lin_gpu, w_gpu, f_gpu, v_gpu, src_gpu, np.int32(sw), np.int32(sh),
                *[np.float32(v) for v in Rf],
                np.float32(cam_s.focal), np.float32(cam_s.cx), np.float32(cam_s.cy),
                np.float32(cam_s.k1), np.float32(cam_s.k2),
                np.float32(cam_s.width), np.float32(cam_s.height),
                lon_left, lon_step, lat_top, lat_step,
                np.int32(x0), np.int32(y0), np.int32(tw), np.int32(th), np.float32(power), self.lut_s2l,
            ))
            v_cpu = cp.asnumpy(v_gpu)
            if not v_cpu.any():
                continue
            lin_cpu = cp.asnumpy(lin_gpu)
            w_cpu = cp.asnumpy(w_gpu)
            f_cpu = cp.asnumpy(f_gpu)
            out.append(LTile(x0, x1, y0, y1, lin_cpu, w_cpu, v_cpu.astype(bool), fade=f_cpu))
        del src_gpu
        return out

    def probe_accumulate(self, metas, cams, rots, pw: int, ph: int, lon_left: float, lon_span: float, lat_top: float, lat_span: float, power: float):
        cp = self.cp
        lon_step = np.float32(lon_span / pw)
        lat_step = np.float32(lat_span / ph)
        l_w = cp.zeros((ph, pw), np.float32)
        w_a = cp.zeros((ph, pw), np.float32)
        c_v = cp.zeros((ph, pw), np.float32)
        block = (32, 8)
        grid = ((pw + 31) // 32, (ph + 7) // 8)
        n = len(metas)
        lum_all = np.zeros((n, ph, pw), np.float32)
        w_all = np.zeros((n, ph, pw), np.float32)
        c_all = np.zeros((n, ph, pw), np.float32)
        from .metadata import load_frame
        for i, m in enumerate(metas):
            l_w.fill(0); w_a.fill(0); c_v.fill(0)
            fov_h = 2.0 * math.atan(cams[i].width / (2.0 * cams[i].focal))
            span_deg = max(1e-6, math.degrees(lon_span))
            tw_load = max(64, int(math.ceil(pw * (fov_h / math.radians(span_deg)) * 1.05)))
            img, scale = load_frame(m.path, cams[i].width, target_w=tw_load)
            cs = cams[i].scaled(scale)
            src_gpu = cp.asarray(np.ascontiguousarray(img))
            Rf = np.asarray(rots[i], dtype=np.float32).ravel().tolist()
            # Launch on full probe grid (simple and exact per-pixel, no tile remap quantization)
            self.k_probe(grid, block, (
                l_w, w_a, c_v, None, src_gpu, np.int32(cs.width), np.int32(cs.height), np.int32(0),
                *[np.float32(v) for v in Rf],
                np.float32(cs.focal), np.float32(cs.cx), np.float32(cs.cy),
                np.float32(cs.k1), np.float32(cs.k2), np.float32(cs.width), np.float32(cs.height),
                np.float32(lon_left), lon_step, np.float32(lat_top), lat_step,
                np.int32(0), np.int32(0), np.int32(pw), np.int32(ph), np.int32(pw), np.int32(ph),
                np.float32(power), self.lut_s2l,
            ))
            lum_all[i] = cp.asnumpy(l_w)
            w_all[i] = cp.asnumpy(w_a)
            c_all[i] = cp.asnumpy(c_v)
            del src_gpu
        return lum_all, w_all, c_all

    def render_seam(self, metas, cams, rots, canvas, owner_full, gain_maps=None, scalar_alpha=None,
                    offset_maps=None, feather_sigma=None, wide_feather: bool = False):
        """GPU anti-ghosting seam blend with smooth edge fade (no hard t.valid cut).

        Wide_feather=False: pure narrow seam blend (single-owner interior, narrow seam feather).
        Returns (srgb float32 (H,W,3) on 0..255 scale, cov float32 (H,W)).
        """
        cp = self.cp
        H, W = canvas.height, canvas.width
        n = len(metas)
        owner_gpu = cp.asarray(np.asarray(owner_full, dtype=np.int32))
        if feather_sigma is None:
            feather_sigma = 3.0 * (W / 6144.0)
        sigma = max(0.0, float(feather_sigma))
        rad = int(math.ceil(3.0 * sigma)) + 1 if sigma > 1e-3 else 0
        ks = 2 * rad + 1 if rad > 0 else 1
        pad = rad + 2

        acc_srgb = cp.zeros((H, W, 3), np.float32)
        acc_w = cp.zeros((H, W), np.float32)
        acc_cov = cp.zeros((H, W), np.float32)

        from .metadata import load_frame
        for i in range(n):
            cams_i = cams[i]
            fov_h = 2.0 * math.atan(cams_i.width / (2.0 * cams_i.focal))
            span_deg = max(1e-6, math.degrees(canvas.lon_span))
            tw_load = max(64, int(math.ceil(W * (fov_h / math.radians(span_deg)) * 1.05)))
            img, scale = load_frame(metas[i].path, cams_i.width, target_w=tw_load)
            cs = cams_i.scaled(scale)
            src_gpu = cp.asarray(np.ascontiguousarray(img))
            sw, sh = int(cs.width), int(cs.height)
            Rf = [np.float32(v) for v in np.asarray(rots[i], dtype=np.float32).ravel().tolist()]
            lon_step = np.float32(canvas.lon_span / W)
            lat_step = np.float32(canvas.lat_span / H)
            lon_left = np.float32(canvas.lon_left)
            lat_top = np.float32(canvas.lat_top)

            # Union bbox of owner mask for frame i on full canvas (fast numpy slice on downsampled or full via search)
            own_i_rows = np.where((owner_full == i).any(axis=1))[0]
            if len(own_i_rows) == 0:
                del src_gpu
                continue
            by0 = max(0, int(own_i_rows.min()) - pad)
            by1 = min(H, int(own_i_rows.max()) + 1 + pad)
            own_sub_rows = owner_full[by0:by1]
            own_i_cols = np.where((own_sub_rows == i).any(axis=0))[0]
            if len(own_i_cols) == 0:
                del src_gpu
                continue
            bx0 = max(0, int(own_i_cols.min()) - pad)
            bx1 = min(W, int(own_i_cols.max()) + 1 + pad)
            # Expand bbox slightly so frame valid pixels just outside owner bbox also get faded (or rely on owner coverage)
            ex0, ey0, ex1, ey1 = max(0, bx0 - 64), max(0, by0 - 64), min(W, bx1 + 64), min(H, by1 + 64)
            ew, eh = ex1 - ex0, ey1 - ey0
            if ew <= 0 or eh <= 0:
                del src_gpu
                continue

            m_gpu = cp.zeros((eh, ew), np.float32)
            u_gpu = cp.empty((eh, ew), np.float32)
            v_gpu = cp.empty((eh, ew), np.float32)
            block = (32, 8)
            grid = ((ew + 31) // 32, (eh + 7) // 8)
            self.k_mask(grid, block, (
                m_gpu, u_gpu, v_gpu, owner_gpu, np.int32(W),
                *[np.float32(v) for v in Rf],
                np.float32(cs.focal), np.float32(cs.cx), np.float32(cs.cy),
                np.float32(cs.k1), np.float32(cs.k2), np.float32(cs.width), np.float32(cs.height),
                lon_left, lon_step, lat_top, lat_step,
                np.int32(ex0), np.int32(ey0), np.int32(ew), np.int32(eh), np.float32(3.0), np.int32(i),
            ))
            bmap = self._gauss_blur_gpu(m_gpu, ks, sigma, wrap_x=True) if sigma > 1e-3 else m_gpu

            has_gm = gain_maps is not None
            g_gpu = None
            gpw = gph = gnch = 0
            if has_gm:
                gm_arr = np.asarray(gain_maps[i], dtype=np.float32)
                if gm_arr.ndim == 2:
                    gnch = 1
                    gm_arr = gm_arr
                else:
                    gnch = 3
                gph, gpw = gm_arr.shape[:2]
                g_gpu = cp.asarray(np.ascontiguousarray(gm_arr))
            has_om = offset_maps is not None
            o_gpu = None
            opw = oph = 0
            if has_om:
                om_arr = np.asarray(offset_maps[i], dtype=np.float32)
                oph, opw = om_arr.shape[:2]
                o_gpu = cp.asarray(np.ascontiguousarray(om_arr))

            a_scalar = math.exp(float(scalar_alpha[i])) if scalar_alpha is not None else 1.0
            self.k_blend(grid, block, (
                acc_srgb, acc_w, acc_cov, bmap, u_gpu, v_gpu,
                src_gpu, np.int32(sw), np.int32(sh),
                g_gpu, np.int32(gpw), np.int32(gph), np.int32(gnch), np.int32(1 if has_gm else 0),
                o_gpu, np.int32(opw), np.int32(oph), np.int32(1 if has_om else 0),
                np.float32(a_scalar),
                self.lut_s2l, self.lut_l2s,
                lon_left, lon_step, lat_top, lat_step,
                *[np.float32(v) for v in Rf],
                np.float32(cs.focal), np.float32(cs.cx), np.float32(cs.cy),
                np.float32(cs.k1), np.float32(cs.k2), np.float32(cs.width), np.float32(cs.height),
                np.int32(ex0), np.int32(ey0), np.int32(ew), np.int32(eh), np.int32(W), np.int32(H),
                np.float32(3.0), np.int32(1),
            ))
            del src_gpu, m_gpu, u_gpu, v_gpu, bmap, g_gpu, o_gpu

        ok = (acc_w > 1e-6) & (acc_cov > 0.5)
        denom = cp.where(ok, acc_w, 1.0)
        out_gpu = cp.where(ok[..., None], acc_srgb / denom[..., None], 0.0)
        out = cp.asnumpy(out_gpu)
        cov = cp.asnumpy(acc_cov.astype(np.float32))
        return out, cov

    def _gauss_blur_rgb_gpu(self, m_gpu, ks: int, sigma: float):
        cp = self.cp
        h, w = m_gpu.shape[:2]
        tmp = cp.empty_like(m_gpu)
        out = cp.empty_like(m_gpu)
        kc = self._kc(ks, sigma)
        rad = ks // 2
        block = (32, 8)
        grid = ((w + 31) // 32, (h + 7) // 8)
        self.k_gh_rgb(grid, block, (m_gpu, tmp, np.int32(w), np.int32(h), np.int32(rad), kc))
        self.k_gv_rgb(grid, block, (tmp, out, np.int32(w), np.int32(h), np.int32(rad), kc))
        return out

    def render_twoband(self, metas, cams, rots, canvas, owner_full, gain_maps=None, scalar_alpha=None,
                       detail_sigma: float | None = None, base_sigma: float | None = None, base_feather_sigma: float | None = None):
        """GPU two-band (detail + base) anti-ghosting blend with contrast-owner seams.

        Detail band (fine textures, window edges) is blended with narrow seam weights
        (detail_sigma ~ 2.5-3 px at 6K) so windows come from one frame (no ghosting).
        Base band (low-frequency brightness / color tone) is blended with wide seam
        weights (base_feather_sigma ~ 40-60 px at 6K -> multi-hundred-px smooth ramps)
        so residual low-frequency tint differences on smooth ground / sky never form lines.
        """
        cp = self.cp
        H, W = canvas.height, canvas.width
        n = len(metas)
        scale_f = W / 6144.0
        dsig = float(detail_sigma) if detail_sigma is not None else 3.0 * scale_f
        bsig = float(base_sigma) if base_sigma is not None else 70.0 * scale_f
        bfsig = float(base_feather_sigma) if base_feather_sigma is not None else 45.0 * scale_f

        ks_d = 2 * int(math.ceil(3.0 * dsig)) + 3
        ks_bf = 2 * int(math.ceil(3.0 * bfsig)) + 3
        ks_b = max(9, int(round(bsig * 3.0)) | 1)

        acc_det = cp.zeros((H, W, 3), np.float32)
        acc_wn = cp.zeros((H, W), np.float32)
        acc_bas = cp.zeros((H, W, 3), np.float32)
        acc_wb = cp.zeros((H, W), np.float32)
        acc_cov = cp.zeros((H, W), np.float32)
        owner_gpu = cp.asarray(np.asarray(owner_full, dtype=np.int32))

        from .metadata import load_frame
        for i in range(n):
            cams_i = cams[i]
            fov_h = 2.0 * math.atan(cams_i.width / (2.0 * cams_i.focal))
            span_deg = max(1e-6, math.degrees(canvas.lon_span))
            tw_load = max(64, int(math.ceil(W * (fov_h / math.radians(span_deg)) * 1.05)))
            img, scale = load_frame(metas[i].path, cams_i.width, target_w=tw_load)
            cs = cams_i.scaled(scale)
            src_gpu = cp.asarray(np.ascontiguousarray(img))
            sw, sh = int(cs.width), int(cs.height)
            Rf = [np.float32(v) for v in np.asarray(rots[i], dtype=np.float32).ravel().tolist()]
            lon_step = np.float32(canvas.lon_span / W)
            lat_step = np.float32(canvas.lat_span / H)
            lon_left = np.float32(canvas.lon_left)
            lat_top = np.float32(canvas.lat_top)

            own_rows = np.where((owner_full == i).any(axis=1))[0]
            if len(own_rows) == 0:
                del src_gpu
                continue
            by0 = max(0, int(own_rows.min()) - int(bfsig * 4) - 64)
            by1 = min(H, int(own_rows.max()) + 1 + int(bfsig * 4) + 64)
            sub_rows = owner_full[by0:by1]
            own_cols = np.where((sub_rows == i).any(axis=0))[0]
            if len(own_cols) == 0:
                del src_gpu
                continue
            bx0 = max(0, int(own_cols.min()) - int(bfsig * 4) - 64)
            bx1 = min(W, int(own_cols.max()) + 1 + int(bfsig * 4) + 64)
            ex0, ey0, ex1, ey1 = bx0, by0, bx1, by1
            ew, eh = ex1 - ex0, ey1 - ey0

            # Reuse owner_mask_kernel to get m_mask (owner==i)*fd, u_gpu/v_gpu not used; write dedicated srgb warp:
            # Use k_warp_tb on expanded bbox then mask by (owner==i) via m_gpu from k_mask
            srgb_gpu = cp.zeros((eh, ew, 3), np.float32)
            fade_gpu = cp.zeros((eh, ew), np.float32)
            val_gpu = cp.zeros((eh, ew), np.uint8)
            m_gpu = cp.zeros((eh, ew), np.float32)
            u_tmp = cp.empty((eh, ew), np.float32)
            v_tmp = cp.empty((eh, ew), np.float32)
            block = (32, 8)
            grid = ((ew + 31) // 32, (eh + 7) // 8)

            g_gpu = None; gpw = gph = gnch = 0
            has_gm = gain_maps is not None
            if has_gm:
                gm_arr = np.asarray(gain_maps[i], dtype=np.float32)
                gnch = 1 if gm_arr.ndim == 2 else 3
                gph, gpw = gm_arr.shape[:2]
                g_gpu = cp.asarray(np.ascontiguousarray(gm_arr))
            a_scalar = math.exp(float(scalar_alpha[i])) if scalar_alpha is not None else 1.0

            self.k_warp_tb(grid, block, (
                srgb_gpu, fade_gpu, val_gpu, src_gpu, np.int32(sw), np.int32(sh),
                g_gpu, np.int32(gpw), np.int32(gph), np.int32(gnch), np.int32(1 if has_gm else 0), np.float32(a_scalar),
                *[np.float32(v) for v in Rf],
                np.float32(cs.focal), np.float32(cs.cx), np.float32(cs.cy),
                np.float32(cs.k1), np.float32(cs.k2), np.float32(cs.width), np.float32(cs.height),
                lon_left, lon_step, lat_top, lat_step,
                np.int32(ex0), np.int32(ey0), np.int32(ew), np.int32(eh), np.int32(W), np.int32(H),
                np.float32(3.0), self.lut_s2l, self.lut_l2s,
            ))
            self.k_mask(grid, block, (
                m_gpu, u_tmp, v_tmp, owner_gpu, np.int32(W),
                *[np.float32(v) for v in Rf],
                np.float32(cs.focal), np.float32(cs.cx), np.float32(cs.cy),
                np.float32(cs.k1), np.float32(cs.k2), np.float32(cs.width), np.float32(cs.height),
                lon_left, lon_step, lat_top, lat_step,
                np.int32(ex0), np.int32(ey0), np.int32(ew), np.int32(eh), np.float32(3.0), np.int32(i),
            ))
            # bn = narrow blur of m_mask (m_mask already includes smooth fade, so do not multiply by fade again in accum? k_tb_accum multiplies bn*fade -> okay product of smooth fades)
            bn = self._gauss_blur_gpu(m_gpu, ks_d, dsig, wrap_x=False) if dsig > 1e-3 else m_gpu
            bw = self._gauss_blur_gpu(m_gpu, ks_bf, bfsig, wrap_x=False) if bfsig > 1e-3 else m_gpu

            # Normalized base blur of srgb weighted by valid
            vf_f = val_gpu.astype(np.float32)
            b_num = self._gauss_blur_rgb_gpu(srgb_gpu * vf_f[..., None], ks_b, bsig)
            b_den = self._gauss_blur_gpu(vf_f, ks_b, bsig, wrap_x=False)
            base_gpu = cp.where(b_den[..., None] > 1e-4, b_num / cp.maximum(b_den[..., None], 1e-4), srgb_gpu)
            del b_num, b_den

            self.k_tb_accum(grid, block, (
                acc_det, acc_wn, acc_bas, acc_wb, acc_cov,
                srgb_gpu, base_gpu, fade_gpu, val_gpu, bn, bw,
                np.int32(ex0), np.int32(ey0), np.int32(ew), np.int32(eh), np.int32(W), np.int32(H),
            ))
            del src_gpu, srgb_gpu, fade_gpu, val_gpu, m_gpu, u_tmp, v_tmp, bn, bw, base_gpu, g_gpu

        dn = cp.maximum(acc_wn, 1e-6)
        db = cp.maximum(acc_wb, 1e-6)
        ok = (acc_cov > 0.5) & (acc_wn > 1e-6) & (acc_wb > 1e-6)
        det_o = cp.where(ok[..., None], acc_det / dn[..., None], 0.0)
        bas_o = cp.where(ok[..., None], acc_bas / db[..., None], 0.0)
        out_gpu = cp.where(ok[..., None], det_o + bas_o, 0.0)
        out = cp.asnumpy(out_gpu)
        cov = cp.asnumpy(acc_cov.astype(np.float32))
        return out, cov

    def batch_blur3_batch(self, arr_nhw: np.ndarray, sigma: float, n_pass: int = 3) -> np.ndarray:
        """Batched box blur (exactly matches cv2.blur(..., BORDER_REPLICATE) x n_pass).

        Uses explicit shifted-slice accumulation on GPU (no prefix-sum index pitfalls).
        """
        cp = self.cp
        wb = max(3, int(round(math.sqrt(4.0 * sigma * sigma + 1.0))) | 1)
        ks = wb
        rad = ks // 2
        x = cp.asarray(np.asarray(arr_nhw, dtype=np.float32))
        n, h, w = x.shape
        inv = np.float32(1.0 / ks)
        for _ in range(n_pass):
            p = cp.pad(x, ((0, 0), (0, 0), (rad, rad)), mode="edge")
            acc = cp.zeros_like(x)
            for k in range(ks):
                acc += p[:, :, k:k + w]
            x = acc * inv
            p = cp.pad(x, ((0, 0), (rad, rad), (0, 0)), mode="edge")
            acc = cp.zeros_like(x)
            for k in range(ks):
                acc += p[:, k:k + h, :]
            x = acc * inv
        return cp.asnumpy(x)

    def jacobi_solve(self, sol: np.ndarray, boundary: np.ndarray, mask: np.ndarray, iters: int) -> np.ndarray:
        cp = self.cp
        s_gpu = cp.asarray(np.ascontiguousarray(sol, dtype=np.float32))
        b_gpu = cp.asarray(np.ascontiguousarray(boundary, dtype=np.float32))
        m_gpu = cp.asarray(np.ascontiguousarray(mask, dtype=np.uint8)).astype(cp.uint8)
        out_gpu = cp.empty_like(s_gpu)
        h, w = s_gpu.shape[:2]
        block = (32, 8)
        grid = ((w + 31) // 32, (h + 7) // 8)
        for _ in range(iters):
            self.k_jacobi(grid, block, (s_gpu, out_gpu, b_gpu, m_gpu, np.int32(w), np.int32(h)))
            s_gpu, out_gpu = out_gpu, s_gpu
        return cp.asnumpy(s_gpu)


def get_gpu():
    """Return shared GpuEngine or None if unavailable (cached, thread-safe)."""
    global _GPU_SINGLETON
    if _GPU_SINGLETON is not None:
        return _GPU_SINGLETON if _GPU_SINGLETON != "FAILED" else None
    with _GPU_INIT_LOCK:
        if _GPU_SINGLETON is not None:
            return _GPU_SINGLETON if _GPU_SINGLETON != "FAILED" else None
        try:
            _GPU_SINGLETON = GpuEngine()
        except Exception as exc:
            _GPU_SINGLETON = "FAILED"
            import sys
            print(f"[AeroPano GPU] CUDA GPU unavailable, falling back to CPU: {exc}", file=sys.stderr, flush=True)
            return None
    return _GPU_SINGLETON
