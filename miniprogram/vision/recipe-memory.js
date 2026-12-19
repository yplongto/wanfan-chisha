// A scope is replaced on menu/account changes. Store only descriptors of
// successful saves in RAM, and only suggest titles still in that library.
const quick = require('./quick')
const memories = new WeakMap()

function recall(pixels, { scope, recipes, onFeatures }) {
  if (!scope || !Array.isArray(recipes) || !onFeatures) return null
  const query = quick.descriptor(pixels, true)
  if (!query) return null
  const rows = memories.get(scope) || []
  onFeatures(name => {
    if (!name) return
    const recent = memories.get(scope) || []
    memories.set(scope, [{ name, query }, ...recent.filter(row => row.name !== name)].slice(0, 24))
  })
  let best, score = 0, runner = 0
  for (const row of rows) {
    const recipe = recipes.find(d => d.title === row.name)
    if (!recipe) continue
    let color = 0, light = 0
    for (let i = 0; i < query.v.length; i++) color += row.query.v[i] * query.v[i]
    for (let i = 0; i < query.light.length; i++) light += row.query.light[i] * query.light[i]
    if (color / 6 < .93 || light < .85) continue
    const similarity = .7 * color / 6 + .3 * light
    if (similarity > score) {
      runner = score
      score = similarity
      best = recipe
    } else runner = Math.max(runner, similarity)
  }
  if (!best || score < .935 || score - runner < .025) return null
  return { name: best.title, source: 'dish', kind: '食物', tentative: score < .97,
    items: (best.ingredients || []).map(row => row.name).filter(Boolean).slice(0, 5),
    tip: '与本次使用中保存过的拿手菜相似，请核对菜名。' }
}

module.exports = { recall }
