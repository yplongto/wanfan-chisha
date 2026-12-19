// Optional SIMD acceleration. Use the packaged module only and keep the
// original JS implementation available during startup and on older devices.
let loading, kernel
function warmup() {
  if (!loading && typeof WXWebAssembly !== 'undefined') {
    loading = Promise.resolve().then(() => WXWebAssembly.instantiate('/utils/vision-kernels.wasm', {}))
      .catch(() => WXWebAssembly.instantiate('utils/vision-kernels.wasm', {}))
      .then(({ instance }) => {
        const { exports: f } = instance
        const { buffer } = f.memory
        kernel = { f, weights: new Uint8Array(buffer, f.weights(), 1400000),
          x: new Int16Array(buffer, f.src(), 204800), y: new Int16Array(buffer, f.dst(), 204800) }
        return true
      }).catch(() => false)
  }
  return loading
}

function convolve(model, layer, x, y, side, channels, index) {
  if (!kernel) return false
  try {
    const { f, weights } = kernel
    if (kernel.source !== model) {
      weights.set(new Uint8Array(model))
      kernel.source = model
    }
    const [offset, zero, bias, count, stride, scale] = layer
    kernel.x.set(x)
    if (index === 0 || (index % 2 === 1 && index !== 27)) {
      f.spatial(side, channels, count, offset, zero, bias, scale, stride)
    } else {
      f.point(side * side, channels, count, offset, zero, bias, scale, index === 27)
    }
    y.set(kernel.y.subarray(0, y.length))
    return true
  } catch (_) {
    kernel = null
    return false
  }
}

const packed = new WeakMap()
// Return independent storage. The next invocation can reuse the module's
// scratch area as soon as this function returns.
function project(x, width, weights, rows) {
  if (!kernel || rows % 8 || width * rows !== weights.length || weights.length > 122880 ||
      x.length % width || x.length > 38400 || x.length / width * rows > 38400) return null
  try {
    const { f } = kernel
    let filters = packed.get(weights)
    if (!filters) {
      filters = new Float32Array(weights.length)
      let k = 0
      for (let i = 0; i < rows; i += 8) {
        for (let j = 0; j < width; j++) {
          for (let a = 0; a < 8; a++) filters[k++] = weights[(i + a) * width + j]
        }
      }
      packed.set(weights, filters)
    }
    const memory = f.memory.buffer
    new Float32Array(memory, f.cells_ptr(), x.length).set(x)
    new Float32Array(memory, f.matrix_ptr(), filters.length).set(filters)
    f.project(x.length / width, width, rows)
    return new Float32Array(memory, f.result_ptr(), x.length / width * rows).slice()
  } catch (_) { return null }
}
module.exports = { warmup, convolve, project, active: () => !!kernel }
