// A missing subpackage or unsupported Canvas must never block photo editing.
function subject(path) {
  if (!path || typeof wx === 'undefined' || !wx.createOffscreenCanvas) return Promise.resolve(null)
  return new Promise(resolve => {
    let done = false
    const finish = value => { done = true; clearTimeout(timer); resolve(value) }
    const timer = setTimeout(() => finish(null), 5000)
    try {
      require('../vision/scene.js', async scene => {
        if (done) return
        try { finish(await scene.read(path)) } catch (_) { finish(null) }
      }, () => finish(null))
    } catch (_) { finish(null) }
  })
}

const kinds = [
  [/酱|醋|蚝油|生抽|老抽|调味|底料|食用油|香油|料酒|蜂蜜|盐|白糖/, '调味品', '看一眼开封后的储存说明，可以在备注里记下开封日期。'],
  [/纸巾|湿巾|抽纸|保鲜膜|锡纸|烘焙纸|洗洁|洗衣|洗发|牙膏|手套|垃圾袋|密封袋|保鲜盒|调料罐|筷|勺|盘子|水杯|保温杯|^锅$|菜板|厨房纸|碗/, '生活用品', '与食品分开记录，核对包装用途。'],
  [/鱼|虾|蟹|蛤|贝|蚝|鱿/, '水产', '记下是鲜品还是冻品，做饭时更容易安排解冻。'],
  [/肉|鸡胸|排骨|牛腩|牛肋条|里脊|牛排|鸡腿|鸡翅|香肠|培根/, '肉禽', '按一顿的用量分装，备注里写上份数。'],
  [/牛奶|酸奶|奶酪|鸡蛋|鸭蛋|豆腐|豆浆|芝士|奶油/, '蛋奶豆品', '核对包装日期和储存条件，开封时间可以记在备注里。'],
  [/苹果|香蕉|橙|柠檬|草莓|葡萄|芒果|蓝莓|桃|梨|西瓜|火龙果|菠萝|猕猴桃|樱桃|柚|石榴|牛油果/, '水果', '可按个数记录，切开或已熟的单独备注。'],
  [/菜饼|面包|吐司|饺|包子|馒头|面条|大米|汤圆|年糕|燕麦|粉丝|意面/, '主食', '按份或按袋记录，方便下次备餐。'],
  [/菜|瓜|茄|豆芽|蒜|葱|芹|姜|椒|玉米|菇|藕|笋|西兰花|豆角|萝卜|土豆|薯|山药/, '蔬菜菌菇', '按剩余数量记录，已切好的可以在备注中标明。'],
  [/茶|可乐|饮料|咖啡|果汁|饼干|巧克力|薯片|蛋糕|冰淇淋|矿泉水|气泡水|苏打水/, '饮品零食', '区分单份规格和整包净含量。']
]

function describe(name) {
  const [, kind, tip] = kinds.find(([re]) => re.test(name)) || [null, '待分类', '请确认名称和数量，包装上的净含量不一定是剩余量。']
  return { kind, tip }
}

module.exports = { subject, describe }
