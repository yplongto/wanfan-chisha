// Use scripts/build-vision-kernels.sh flags plus -Wl,-z,stack-size=65536 with Zig
// (all large arrays are static). No WASI, imports, files or network.
// Every invocation is synchronous. JS owns the state between cooperative slices.
#include <wasm_simd128.h>
typedef unsigned char byte;
typedef signed char i8;
typedef short i16;
typedef int i32;

// -------- Legacy MobileNetV1 0.5/160 kernels (vision/mobile.js & dishmodel fallback) --------
#define MAX_VALUES (80*80*32)
static byte model[1400000];
static i16 input[MAX_VALUES], output[MAX_VALUES];
static int sums[512];
#define API(name) __attribute__((export_name(#name))) name
byte *API(weights)(void) { return model; }
i16 *API(src)(void) { return input; }
i16 *API(dst)(void) { return output; }
static inline int rounded(int x, double scale) {
  return (int)__builtin_floor((double)x * scale + 0.5);
}
static inline i16 quantize(int x, double scale) {
  int val = rounded(x, scale);
  return val < 0 ? 0 : val > 255 ? 255 : val;
}
static inline int reduce(v128_t x) {
  return wasm_i32x4_extract_lane(x,0)+wasm_i32x4_extract_lane(x,1)+
         wasm_i32x4_extract_lane(x,2)+wasm_i32x4_extract_lane(x,3);
}
static inline v128_t calc(v128_t sum, const i16 *x, v128_t w) {
  return wasm_i32x4_add(sum, wasm_i32x4_dot_i16x8(wasm_v128_load(x),w));
}
void API(point)(int n,int c,int out,int offset,int zero,int bias,double scale,int logits) {
  const int *b = (const int *)(model + bias);
  const v128_t z = wasm_i16x8_splat(zero);
  int p=0;
  for (; p+4<=n; p+=4) {
    for (int k=0;k<out;k++) {
      v128_t a=wasm_i32x4_splat(0),d=a,e=a,f=a;
      for(int j=0;j<c;j+=8){
        const i16 *x=input+p*c+j;
        v128_t w=wasm_i16x8_sub(wasm_u16x8_load8x8(model+offset+k*c+j),z);
        a=calc(a,x,w); d=calc(d,x+c,w); e=calc(e,x+c*2,w); f=calc(f,x+c*3,w);
      }
      i16 *y=output+p*out+k;
      y[0]=quantize(reduce(a)+b[k],scale); y[out]=quantize(reduce(d)+b[k],scale);
      y[2*out]=quantize(reduce(e)+b[k],scale); y[3*out]=quantize(reduce(f)+b[k],scale);
    }
  }
  for (;p<n;p++) for(int k=0;k<out;k++) {
    v128_t a=wasm_i32x4_splat(0);
    for (int j=0;j<c;j+=8) {
      v128_t w=wasm_i16x8_sub(wasm_u16x8_load8x8(model+offset+k*c+j),z);
      a=calc(a,input+p*c+j,w);
    }
    int value=reduce(a)+b[k];
    output[p*out+k]=logits ? rounded(value,scale) : quantize(value,scale);
  }
}
void API(spatial)(int side,int c,int out,int offset,int zero,int bias,double scale,int stride) {
  const int *b=(const int *)(model+bias);
  int pos=0;
  for(int y=stride-2;y<side-1;y+=stride) for(int x=stride-2;x<side-1;x+=stride) {
    for(int k=0;k<out;k++) sums[k]=b[k];
    for(int r=0;r<3;r++) for(int s=0;s<3;s++) {
      if (y+r<0 || x+s<0 || y+r>=side || x+s>=side) continue;
      const i16 *v=input+((y+r)*side+x+s)*c;
      const byte *w=model+offset+(r*3+s)*c;
      if(c==3) {
        for(int k=0;k<out;k++,w+=27)
          sums[k]+=v[0]*(w[0]-zero)+v[1]*(w[1]-zero)+v[2]*(w[2]-zero);
      } else {
        for(int k=0;k<out;k++) sums[k]+=v[k]*(w[k]-zero);
      }
    }
    for(int k=0;k<out;k++) output[pos++]=quantize(sums[k],scale);
  }
}

static float cells[38400], result[38400], matrix[384*320];
float *API(cells_ptr)(void) { return cells; }
float *API(result_ptr)(void) { return result; }
float *API(matrix_ptr)(void) { return matrix; }
void API(project)(int n,int width,int rows) {
  for(int r=0;r<rows;r+=8) for(int p=0;p<n;p++){
    v128_t a=wasm_f32x4_splat(0),b=a;
    const float *w=matrix+r*width;
    for(int j=0;j<width;j++,w+=8) {
      v128_t x=wasm_f32x4_splat(cells[p*width+j]);
      a=wasm_f32x4_add(a,wasm_f32x4_mul(x,wasm_v128_load(w)));
      b=wasm_f32x4_add(b,wasm_f32x4_mul(x,wasm_v128_load(w+4)));
    }
    wasm_v128_store(result+p*rows+r,a);
    wasm_v128_store(result+p*rows+r+4,b);
  }
}

// -------- Single-Call FoodNet Engine (MobileOne-S0 INT8 + FPN Matte + Linear Heads) --------
enum { FN_CLS = 256, FN_CLIP = 128, FN_DIM = 1024 };
static byte fn_rgba_buf[160 * 160 * 4];
static i16 fn_a[80 * 80 * 48];
static i16 fn_b[80 * 80 * 48];
static i8 fn_w_buf[1200000];
static i32 fn_bi_buf[10240];
static float fn_sc_buf[10240];
static i32 fn_meta_buf[64 * 6];
static byte fn_tap0_buf[40 * 40 * 48];
static byte fn_tap1_buf[20 * 20 * 128];
static byte fn_tap2_buf[10 * 10 * 256];
static float fn_gap_buf[FN_DIM];
static byte fn_mask_buf[40 * 40];

// Matte FPN parameter & scratch buffers
static i8 fn_mw_buf[16384];
static float fn_msb_buf[256]; // [lat2_s(16), lat2_b(16), lat1_s(16), lat1_b(16), lat0_s(16), lat0_b(16), sm_s(16), sm_b(16), out(17)]
static float fn_mp2[10 * 10 * 16];
static float fn_mp1[20 * 20 * 16];
static float fn_mp0[40 * 40 * 18];
static float fn_smooth[9 * 18][16];

// Both heads stay resident and read the same GAP vector.
static i8 fn_lw_buf[FN_CLS * FN_DIM], fn_clip_w_buf[FN_CLIP * FN_DIM];
static float fn_ls_buf[FN_CLS], fn_lb_buf[FN_CLS];
static float fn_clip_s_buf[FN_CLIP], fn_clip_b_buf[FN_CLIP];
static float fn_ly_buf[FN_CLS];

byte *API(fn_rgba)(void) { return fn_rgba_buf; }
i8 *API(fn_w)(void) { return fn_w_buf; }
i32 *API(fn_bi)(void) { return fn_bi_buf; }
float *API(fn_sc)(void) { return fn_sc_buf; }
i32 *API(fn_meta)(void) { return fn_meta_buf; }
float *API(fn_gap)(void) { return fn_gap_buf; }
byte *API(fn_mask)(void) { return fn_mask_buf; }
i8 *API(fn_mw)(void) { return fn_mw_buf; }
float *API(fn_msb)(void) { return fn_msb_buf; }
i8 *API(fn_lw)(void) { return fn_lw_buf; }
float *API(fn_ls)(void) { return fn_ls_buf; }
float *API(fn_lb)(void) { return fn_lb_buf; }
i8 *API(fn_clip_w)(void) { return fn_clip_w_buf; }
float *API(fn_clip_s)(void) { return fn_clip_s_buf; }
float *API(fn_clip_b)(void) { return fn_clip_b_buf; }
float *API(fn_lx)(void) { return fn_gap_buf; }
float *API(fn_ly)(void) { return fn_ly_buf; }

static inline i16 fn_clamp_u8(float v) {
  if (v <= 0.0f) return 0;
  if (v >= 255.0f) return 255;
  return (i16)(v + 0.5f);
}

static inline int fn_hsum(v128_t v) {
  v128_t t = wasm_i32x4_add(v, wasm_i32x4_shuffle(v, v, 2, 3, 0, 1));
  t = wasm_i32x4_add(t, wasm_i32x4_shuffle(t, t, 1, 0, 3, 2));
  return wasm_i32x4_extract_lane(t, 0);
}

// SIMD128 3x3 RGB stem: w packed as [kh, kw, 3, out] where out is multiple of 8 (48)!
static void fn_stem3x3(const i16 *src, i16 *dst, int h, int out, int stride,
                       const i8 *w, const i32 *b, const float *sc) {
  int oh = h / stride;
  const v128_t z = wasm_f32x4_splat(0.0f);
  const v128_t hi_lim = wasm_f32x4_splat(255.0f);
  const v128_t half = wasm_f32x4_splat(0.5f);
  for (int oy = 0; oy < oh; oy++) {
    int iy0 = oy * stride - 1;
    for (int ox = 0; ox < oh; ox++) {
      int ix0 = ox * stride - 1;
      i16 *y = dst + (oy * oh + ox) * out;
      for (int k = 0; k < out; k += 8) {
        v128_t acc0 = wasm_v128_load(b + k);
        v128_t acc1 = wasm_v128_load(b + k + 4);
        for (int ky = 0; ky < 3; ky++) {
          int iy = iy0 + ky;
          if ((unsigned)iy >= (unsigned)h) continue;
          for (int kx = 0; kx < 3; kx++) {
            int ix = ix0 + kx;
            if ((unsigned)ix >= (unsigned)h) continue;
            const i16 *px = src + (iy * h + ix) * 3;
            const i8 *wt = w + ((ky * 3 + kx) * 3) * out + k;
            v128_t r = wasm_i16x8_splat(px[0]);
            v128_t g = wasm_i16x8_splat(px[1]);
            v128_t bl = wasm_i16x8_splat(px[2]);
            v128_t wr = wasm_i16x8_load8x8(wt);
            v128_t wg = wasm_i16x8_load8x8(wt + out);
            v128_t wb = wasm_i16x8_load8x8(wt + out * 2);
            acc0 = wasm_i32x4_add(acc0, wasm_i32x4_extmul_low_i16x8(r, wr));
            acc1 = wasm_i32x4_add(acc1, wasm_i32x4_extmul_high_i16x8(r, wr));
            acc0 = wasm_i32x4_add(acc0, wasm_i32x4_extmul_low_i16x8(g, wg));
            acc1 = wasm_i32x4_add(acc1, wasm_i32x4_extmul_high_i16x8(g, wg));
            acc0 = wasm_i32x4_add(acc0, wasm_i32x4_extmul_low_i16x8(bl, wb));
            acc1 = wasm_i32x4_add(acc1, wasm_i32x4_extmul_high_i16x8(bl, wb));
          }
        }
        v128_t f0 = wasm_f32x4_mul(wasm_f32x4_convert_i32x4(acc0), wasm_v128_load(sc + k));
        v128_t f1 = wasm_f32x4_mul(wasm_f32x4_convert_i32x4(acc1), wasm_v128_load(sc + k + 4));
        f0 = wasm_f32x4_min(wasm_f32x4_max(f0, z), hi_lim);
        f1 = wasm_f32x4_min(wasm_f32x4_max(f1, z), hi_lim);
        v128_t q0 = wasm_i32x4_trunc_sat_f32x4(wasm_f32x4_add(f0, half));
        v128_t q1 = wasm_i32x4_trunc_sat_f32x4(wasm_f32x4_add(f1, half));
        wasm_v128_store(y + k, wasm_i16x8_narrow_i32x4(q0, q1));
      }
    }
  }
}

static void fn_dw3x3(const i16 *src, i16 *dst, int h, int c, int stride,
                     const i8 *w, const i32 *b, const float *sc) {
  int oh = h / stride;
  const v128_t z = wasm_f32x4_splat(0.0f);
  const v128_t hi_lim = wasm_f32x4_splat(255.0f);
  const v128_t half = wasm_f32x4_splat(0.5f);
  for (int oy = 0; oy < oh; oy++) {
    int iy0 = oy * stride - 1;
    for (int ox = 0; ox < oh; ox++) {
      int ix0 = ox * stride - 1;
      i16 *out = dst + (oy * oh + ox) * c;
      for (int ch = 0; ch < c; ch += 8) {
        v128_t acc0 = wasm_v128_load(b + ch);
        v128_t acc1 = wasm_v128_load(b + ch + 4);
        for (int ky = 0; ky < 3; ky++) {
          int iy = iy0 + ky;
          if ((unsigned)iy >= (unsigned)h) continue;
          for (int kx = 0; kx < 3; kx++) {
            int ix = ix0 + kx;
            if ((unsigned)ix >= (unsigned)h) continue;
            v128_t x = wasm_v128_load(src + (iy * h + ix) * c + ch);
            v128_t wv = wasm_i16x8_load8x8(w + ((ky * 3 + kx) * c) + ch);
            acc0 = wasm_i32x4_add(acc0, wasm_i32x4_extmul_low_i16x8(x, wv));
            acc1 = wasm_i32x4_add(acc1, wasm_i32x4_extmul_high_i16x8(x, wv));
          }
        }
        v128_t f0 = wasm_f32x4_mul(wasm_f32x4_convert_i32x4(acc0), wasm_v128_load(sc + ch));
        v128_t f1 = wasm_f32x4_mul(wasm_f32x4_convert_i32x4(acc1), wasm_v128_load(sc + ch + 4));
        f0 = wasm_f32x4_min(wasm_f32x4_max(f0, z), hi_lim);
        f1 = wasm_f32x4_min(wasm_f32x4_max(f1, z), hi_lim);
        v128_t q0 = wasm_i32x4_trunc_sat_f32x4(wasm_f32x4_add(f0, half));
        v128_t q1 = wasm_i32x4_trunc_sat_f32x4(wasm_f32x4_add(f1, half));
        wasm_v128_store(out + ch, wasm_i16x8_narrow_i32x4(q0, q1));
      }
    }
  }
}

static void fn_pw1x1(const i16 *src, i16 *dst, int n, int c, int out,
                     const i8 *w, const i32 *b, const float *sc) {
  int p = 0;
  for (; p + 4 <= n; p += 4) {
    const i16 *x0 = src + p * c, *x1 = x0 + c, *x2 = x1 + c, *x3 = x2 + c;
    i16 *y0 = dst + p * out, *y1 = y0 + out, *y2 = y1 + out, *y3 = y2 + out;
    for (int k = 0; k < out; k++) {
      const i8 *wk = w + k * c;
      v128_t a0 = wasm_i32x4_splat(0), a1 = a0, a2 = a0, a3 = a0;
      for (int j = 0; j < c; j += 8) {
        v128_t wv = wasm_i16x8_load8x8(wk + j);
        a0 = wasm_i32x4_add(a0, wasm_i32x4_dot_i16x8(wasm_v128_load(x0 + j), wv));
        a1 = wasm_i32x4_add(a1, wasm_i32x4_dot_i16x8(wasm_v128_load(x1 + j), wv));
        a2 = wasm_i32x4_add(a2, wasm_i32x4_dot_i16x8(wasm_v128_load(x2 + j), wv));
        a3 = wasm_i32x4_add(a3, wasm_i32x4_dot_i16x8(wasm_v128_load(x3 + j), wv));
      }
      int bk = b[k];
      float sk = sc[k];
      y0[k] = fn_clamp_u8((float)(fn_hsum(a0) + bk) * sk);
      y1[k] = fn_clamp_u8((float)(fn_hsum(a1) + bk) * sk);
      y2[k] = fn_clamp_u8((float)(fn_hsum(a2) + bk) * sk);
      y3[k] = fn_clamp_u8((float)(fn_hsum(a3) + bk) * sk);
    }
  }
  for (; p < n; p++) {
    const i16 *x0 = src + p * c;
    i16 *y0 = dst + p * out;
    for (int k = 0; k < out; k++) {
      const i8 *wk = w + k * c;
      v128_t a0 = wasm_i32x4_splat(0);
      for (int j = 0; j < c; j += 8) {
        v128_t wv = wasm_i16x8_load8x8(wk + j);
        a0 = wasm_i32x4_add(a0, wasm_i32x4_dot_i16x8(wasm_v128_load(x0 + j), wv));
      }
      y0[k] = fn_clamp_u8((float)(fn_hsum(a0) + b[k]) * sc[k]);
    }
  }
}

static void save_u8(const i16 *src, byte *dst, int n) {
  for (int i = 0; i < n; i++) dst[i] = (byte)src[i];
}

int API(fn_run)(int n_layers, float last_scale) {
  // Convert 160x160 RGBA -> RGB i16 centered at 128 (blend alpha on white)
  for (int i = 0, j = 0; i < 160 * 160 * 4; i += 4) {
    int a = fn_rgba_buf[i + 3];
    if (a == 255) {
      fn_a[j++] = (i16)((int)fn_rgba_buf[i] - 128);
      fn_a[j++] = (i16)((int)fn_rgba_buf[i + 1] - 128);
      fn_a[j++] = (i16)((int)fn_rgba_buf[i + 2] - 128);
    } else {
      for (int c = 0; c < 3; c++) {
        int blended = 255 + (((int)fn_rgba_buf[i + c] - 255) * a) / 255;
        fn_a[j++] = (i16)(blended - 128);
      }
    }
  }
  int side = 160;
  i16 *cur = fn_a, *nxt = fn_b;
  for (int l = 0; l < n_layers; l++) {
    int kind = fn_meta_buf[l * 6 + 0];
    int in_c = fn_meta_buf[l * 6 + 1];
    int out_c = fn_meta_buf[l * 6 + 2];
    int stride = fn_meta_buf[l * 6 + 3];
    int w_off = fn_meta_buf[l * 6 + 4];
    int b_off = fn_meta_buf[l * 6 + 5];
    const i8 *w = fn_w_buf + w_off;
    const i32 *b = fn_bi_buf + b_off;
    const float *sc = fn_sc_buf + b_off;
    if (kind == 0) {
      fn_stem3x3(cur, nxt, side, out_c, stride, w, b, sc);
      side /= stride;
    } else if (kind == 1) {
      fn_dw3x3(cur, nxt, side, in_c, stride, w, b, sc);
      side /= stride;
    } else {
      fn_pw1x1(cur, nxt, side * side, in_c, out_c, w, b, sc);
    }
    i16 *tmp = cur; cur = nxt; nxt = tmp;
    if (l == 4 && side == 40 && out_c == 48) save_u8(cur, fn_tap0_buf, 40 * 40 * 48);
    if (l == 20 && side == 20 && out_c == 128) save_u8(cur, fn_tap1_buf, 20 * 20 * 128);
    if (l == 40 && side == 10 && out_c == 256) save_u8(cur, fn_tap2_buf, 10 * 10 * 256);
  }
  // Global Average Pool: side x side x 1024 -> 1024 floats
  int n_cells = side * side;
  int out_c = fn_meta_buf[(n_layers - 1) * 6 + 2];
  float inv = last_scale / (float)n_cells;
  for (int c = 0; c < out_c; c++) {
    int sum = 0;
    for (int p = 0; p < n_cells; p++) sum += cur[p * out_c + c];
    fn_gap_buf[c] = (float)sum * inv;
  }
  return out_c;
}

// Fast FPN Matte Decoder on saved taps (tap0 40x40x48, tap1 20x20x128, tap2 10x10x256)
static inline v128_t fn_pair_sums(v128_t a, v128_t b) {
  return wasm_i32x4_add(wasm_i32x4_shuffle(a, b, 0, 2, 4, 6),
                        wasm_i32x4_shuffle(a, b, 1, 3, 5, 7));
}

static void fpn_1x1_u8(const byte *src, float *dst, int n, int in_c, float x_scale,
                       const i8 *w, const float *s, const float *b, int add_up_side, const float *up, int dst_stride) {
  for (int p = 0; p < n; p++) {
    const byte *x = src + p * in_c;
    float *y = dst + p * dst_stride;
    const float *u_ptr = 0;
    if (up) {
      int oy = p / add_up_side, ox = p % add_up_side;
      u_ptr = up + ((oy >> 1) * (add_up_side >> 1) + (ox >> 1)) * 16;
    }
    for (int k = 0; k < 16; k += 4) {
      const i8 *wk = w + k * in_c;
      v128_t a0 = wasm_i32x4_splat(0), a1 = a0, a2 = a0, a3 = a0;
      for (int j = 0; j < in_c; j += 8) {
        v128_t xv = wasm_u16x8_load8x8(x + j);
        a0 = wasm_i32x4_add(a0, wasm_i32x4_dot_i16x8(xv, wasm_i16x8_load8x8(wk + j)));
        a1 = wasm_i32x4_add(a1, wasm_i32x4_dot_i16x8(xv, wasm_i16x8_load8x8(wk + in_c + j)));
        a2 = wasm_i32x4_add(a2, wasm_i32x4_dot_i16x8(xv, wasm_i16x8_load8x8(wk + 2 * in_c + j)));
        a3 = wasm_i32x4_add(a3, wasm_i32x4_dot_i16x8(xv, wasm_i16x8_load8x8(wk + 3 * in_c + j)));
      }
      // Reduce the four dot products into one lane per output channel.
      v128_t sum = fn_pair_sums(fn_pair_sums(a0, a1), fn_pair_sums(a2, a3));
      v128_t v = wasm_f32x4_mul(wasm_f32x4_convert_i32x4(sum), wasm_f32x4_splat(x_scale));
      v = wasm_f32x4_add(wasm_f32x4_mul(v, wasm_v128_load(s + k)), wasm_v128_load(b + k));
      v = wasm_f32x4_pmax(v, wasm_f32x4_splat(0.0f));
      if (u_ptr) v = wasm_f32x4_add(v, wasm_v128_load(u_ptr + k));
      wasm_v128_store(y + k, v);
    }
  }
}

void API(fn_run_matte)(float s0, float s1, float s2) {
  // Offsets in fn_mw_buf: lat2(16*256=4096), lat1(16*128=2048), lat0(16*48=768), smooth(16*9*18=2592)
  const i8 *w2 = fn_mw_buf;
  const i8 *w1 = w2 + 4096;
  const i8 *w0 = w1 + 2048;
  const i8 *ws = w0 + 768;
  // Transpose once per decode, outside the 1600-pixel loop. Each SIMD lane
  // then accumulates one channel in the original ky, kx, j order.
  for (int k = 0; k < 16; k++)
    for (int j = 0; j < 162; j++) fn_smooth[j][k] = (float)ws[k * 162 + j];
  // Offsets in fn_msb_buf (each 16 floats): s2(0), b2(16), s1(32), b1(48), s0(64), b0(80), ss(96), bs(112), out(128..144)
  fpn_1x1_u8(fn_tap2_buf, fn_mp2, 100, 256, s2, w2, fn_msb_buf + 0, fn_msb_buf + 16, 0, 0, 16);
  fpn_1x1_u8(fn_tap1_buf, fn_mp1, 400, 128, s1, w1, fn_msb_buf + 32, fn_msb_buf + 48, 20, fn_mp2, 16);
  fpn_1x1_u8(fn_tap0_buf, fn_mp0, 1600, 48, s0, w0, fn_msb_buf + 64, fn_msb_buf + 80, 40, fn_mp1, 18);
  // Append 2 radial coords to fn_mp0 (stride 18)
  for (int y = 0; y < 40; y++) {
    float cy = (float)y / 19.5f - 1.0f;
    if (cy < 0.0f) cy = -cy;
    for (int x = 0; x < 40; x++) {
      float cx = (float)x / 19.5f - 1.0f;
      if (cx < 0.0f) cx = -cx;
      float *p = fn_mp0 + (y * 40 + x) * 18;
      p[16] = cx;
      p[17] = cy;
    }
  }
  // Smooth 3x3 conv (18 -> 16, pad=1, ReLU) + 1x1 out (16 -> 1) + sigmoid -> u8
  const float *ss = fn_msb_buf + 96;
  const float *bs = fn_msb_buf + 112;
  const float *ow = fn_msb_buf + 128;
  float ob = ow[16];
  for (int y = 0; y < 40; y++) {
    for (int x = 0; x < 40; x++) {
      v128_t a0 = wasm_f32x4_splat(0.0f), a1 = a0, a2 = a0, a3 = a0;
      for (int ky = -1; ky <= 1; ky++) {
        int iy = y + ky;
        if ((unsigned)iy >= 40u) continue;
        for (int kx = -1; kx <= 1; kx++) {
          int ix = x + kx;
          if ((unsigned)ix >= 40u) continue;
          const float *src = fn_mp0 + (iy * 40 + ix) * 18;
          int offset = ((ky + 1) * 3 + kx + 1) * 18;
          for (int j = 0; j < 18; j++) {
            const float *wt = fn_smooth[offset + j];
            v128_t v = wasm_f32x4_splat(src[j]);
            a0 = wasm_f32x4_add(a0, wasm_f32x4_mul(v, wasm_v128_load(wt)));
            a1 = wasm_f32x4_add(a1, wasm_f32x4_mul(v, wasm_v128_load(wt + 4)));
            a2 = wasm_f32x4_add(a2, wasm_f32x4_mul(v, wasm_v128_load(wt + 8)));
            a3 = wasm_f32x4_add(a3, wasm_f32x4_mul(v, wasm_v128_load(wt + 12)));
          }
        }
      }
      // Keep the final 16-way reduction scalar to preserve f32 rounding.
      float acc[16];
      wasm_v128_store(acc, a0);
      wasm_v128_store(acc + 4, a1);
      wasm_v128_store(acc + 8, a2);
      wasm_v128_store(acc + 12, a3);
      float logit = ob;
      for (int k = 0; k < 16; k++) {
        float v = acc[k] * ss[k] + bs[k];
        if (v > 0.0f) logit += v * ow[k];
      }
      // Fast rational sigmoid approximation (error < 0.002) or exact exp via polynomial
      // Use exact minimax exp(-x) or clamp [-10, 10]
      if (logit < -10.0f) { fn_mask_buf[y * 40 + x] = 0; continue; }
      if (logit > 10.0f) { fn_mask_buf[y * 40 + x] = 255; continue; }
      // Standard Padé / Taylor for exp(-logit) with range reduction
      float z = -logit * 0.0625f; // / 16
      float e = 1.0f + z * (1.0f + z * (0.5f + z * (0.16666667f + z * 0.04166667f)));
      e *= e; e *= e; e *= e; e *= e; // e^16
      float p = 255.0f / (1.0f + e);
      fn_mask_buf[y * 40 + x] = (byte)(p + 0.5f);
    }
  }
}

void API(fn_linear)(int in_dim, int out_dim, int use_bias, int clip) {
  if (in_dim <= 0 || in_dim > FN_DIM || out_dim <= 0 || out_dim > (clip ? FN_CLIP : FN_CLS)) return;
  const i8 *w = clip ? fn_clip_w_buf : fn_lw_buf;
  const float *s = clip ? fn_clip_s_buf : fn_ls_buf;
  const float *b = clip ? fn_clip_b_buf : fn_lb_buf;
  for (int k = 0; k < out_dim; k++) {
    const i8 *wk = w + k * in_dim;
    v128_t acc = wasm_f32x4_splat(0.0f);
    int j = 0;
    for (; j + 4 <= in_dim; j += 4) {
      v128_t xv = wasm_v128_load(fn_gap_buf + j);
      v128_t wv = wasm_f32x4_convert_i32x4(wasm_i32x4_extend_low_i16x8(wasm_i16x8_extend_low_i8x16(wasm_v128_load32_zero(wk + j))));
      acc = wasm_f32x4_add(acc, wasm_f32x4_mul(xv, wv));
    }
    float sum = wasm_f32x4_extract_lane(acc, 0) + wasm_f32x4_extract_lane(acc, 1) +
                wasm_f32x4_extract_lane(acc, 2) + wasm_f32x4_extract_lane(acc, 3);
    for (; j < in_dim; j++) sum += fn_gap_buf[j] * (float)wk[j];
    fn_ly_buf[k] = sum * s[k] + (use_bias ? b[k] : 0.0f);
  }
}

// Private, persistent dishvocab storage. JS packs the four matrices, scales,
// biases and activation vectors here, checking each allocation against the end.
static byte vocab[1400000] __attribute__((aligned(16)));
byte *API(fn_vocab_ptr)(void) { return vocab; }
byte *API(fn_vocab_end)(void) { return vocab + sizeof(vocab); }

// op: 0 linear, 1 ReLU, 2 add the equally sized input. Prototypes omit b.
void API(fn_mlp_step)(const float *x, const i8 *w, const float *s, const float *b,
                      float *out, int in_dim, int rows, int op) {
  for (int k = 0; k < rows; k++, w += in_dim) {
    v128_t a = wasm_f32x4_splat(0), d = a;
    int j = 0;
    for (; j + 8 <= in_dim; j += 8) {
      v128_t q = wasm_i16x8_load8x8(w + j);
      v128_t lo = wasm_f32x4_convert_i32x4(wasm_i32x4_extend_low_i16x8(q));
      v128_t hi = wasm_f32x4_convert_i32x4(wasm_i32x4_extend_high_i16x8(q));
      a = wasm_f32x4_add(a, wasm_f32x4_mul(wasm_v128_load(x + j), lo));
      d = wasm_f32x4_add(d, wasm_f32x4_mul(wasm_v128_load(x + j + 4), hi));
    }
    a = wasm_f32x4_add(a, d);
    float sum = wasm_f32x4_extract_lane(a, 0) + wasm_f32x4_extract_lane(a, 1) +
                wasm_f32x4_extract_lane(a, 2) + wasm_f32x4_extract_lane(a, 3);
    for (; j < in_dim; j++) sum += x[j] * w[j];
    float v = sum * s[k] + (b ? b[k] : 0);
    if (op == 2) v += x[k];
    out[k] = op == 1 && v < 0 ? 0 : v;
  }
}
