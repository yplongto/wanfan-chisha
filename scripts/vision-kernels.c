// Build with scripts/build-vision-kernels.sh. No WASI, imports, files or network.
// Every invocation is synchronous. JS owns the state between cooperative slices.
#include <wasm_simd128.h>
typedef unsigned char byte;
typedef short i16;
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
// NHWC MobileNet 1x1. Adjacent positions share filters. Keep accumulators
// in int32: even 512 * 255 * 255 fits without saturation.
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

// The regional and context heads share a floating-point projection. Use
// four independent rows per SIMD vector rather than reducing products
// in a different order. Quantized weights are unpacked once in JS.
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
