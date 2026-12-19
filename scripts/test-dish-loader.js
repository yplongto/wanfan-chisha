const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const { createRequire } = require('node:module')
const vm = require('node:vm')

function fixture(t, votes, load, schedule = setTimeout) {
  const filename = require.resolve('../miniprogram/vision/scene')
  const local = createRequire(filename)
  const pixels = new Uint8ClampedArray(160 * 160 * 4).fill(243)
  const wx = { createOffscreenCanvas: () => ({
    createImage: () => ({ width: 160, height: 160, set src(_) { this.onload() } }),
    getContext: () => ({ clearRect() {}, drawImage() {}, getImageData: () => ({ data: pixels }) })
  }) }
  const mockLoad = t.mock.fn(load)
  const module = { exports: {} }
  vm.runInNewContext(fs.readFileSync(filename, 'utf8'), {
    module, wx, setTimeout: schedule, clearTimeout,
    require(id, ready, fail) {
      if (id === '../dishmodel/classifier.js') return mockLoad(ready, fail)
      if (id === './mobile') return {
        infer(_input, _cooperative, _compact, _cancelled, feature) {
          feature(new Float32Array(512))
          return Object.assign(Array(1001).fill(.0001), votes.shift())
        }
      }
      return local(id)
    }
  })
  return { read: opts => module.exports.read('photo', { dish: true, ...opts }), mockLoad }
}

const head = {
  rank: () => ({ affinity: .8 }),
  choose: () => ({ kind: '食物', name: '宫保鸡丁', source: 'semantic', tentative: false })
}

test('first shot accepts late weights, subsequent shots reuse the same subpackage', async t => {
  const { read, mockLoad } = fixture(t, [{}, {}], ready => { setImmediate(() => ready(head)) })
  assert.equal((await read()).name, '宫保鸡丁')
  assert.equal((await read()).name, '宫保鸡丁')
  assert.equal(mockLoad.mock.callCount(), 1)
})

test('loader failure preserves the object model and permits a later retry', async t => {
  const { read, mockLoad } = fixture(t, [{ 733: .89 }, {}], (_ready, fail) => fail())
  assert.equal((await read()).name, '相机')
  mockLoad.mock.mockImplementationOnce(ready => ready(head))
  assert.equal((await read()).name, '宫保鸡丁')
})

test('a cancelled capture cannot apply delayed weights', async t => {
  let stopped = false
  const { read } = fixture(t, [{}], ready => { setImmediate(() => { stopped = true; ready(head) }) })
  assert.equal(await read({ cancelled: () => stopped }), null)
})

test('disagreeing animal votes cannot become a dish', async t => {
  const { read } = fixture(t, [{ 282: .5 }, { 153: .53 }], ready => ready(head))
  assert.equal(await read(), null)
})

test('the second crop can use the dish model that missed the first crop deadline', async t => {
  let deliver, waits = 0
  const delayed = fixture(t, [{}, {}], callback => { deliver = callback }, (fn, ms) => {
    if (ms !== 65) return setTimeout(fn, ms)
    if (++waits === 1) return setTimeout(fn, 0)
    deliver(head)
    return setTimeout(fn, 0)
  })
  assert.equal((await delayed.read())?.name, '宫保鸡丁')
  assert.equal(waits, 2)
  assert.equal(delayed.mockLoad.mock.callCount(), 1)
})
