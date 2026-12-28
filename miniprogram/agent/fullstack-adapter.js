const { ingredientSummary } = require('../utils/ingredients')
const { AVOID_CATEGORY_PATTERNS, parseTasteAvoidText } = require('../utils/onboarding')
const { checkoutTarget, money } = require('../utils/shopping')
const homeRows = require('../utils/home-recipes')

const SEED_TITLE_TO_BACKEND_ID = {
  "本帮红烧肉": "oss_hongshaorou", "番茄土豆炖牛腩": "oss_tudouniunan", "家常宫保鸡丁": "oss_gongbaojiding",
  "广式清蒸鲈鱼": "oss_qingzhengluyu", "私房柠香可乐鸡翅": "priv_kelejichi", "黑椒杏鲍菇牛肉粒": "oss_heizhaoniuliu",
  "蒜蓉粉丝蒸开背虾": "oss_suanrongfensixia", "国民番茄炒蛋": "oss_fanqiechaodan", "农家辣椒小炒肉": "oss_qingjiaorousi",
  "蒜香西兰花炒虾仁": "oss_xilanhuaxiaren", "地道家常木须肉": "oss_muxurou", "私房包菜鸡蛋火腿快手焖饭": "priv_huotuichaofan",
  "蒜蓉蚝油白灼生菜": "oss_suanrongshengcai", "干锅风味手撕包菜": "oss_shousibaocai", "鲜香家常麻婆豆腐": "oss_mapodoufu",
  "脆爽酸辣土豆丝": "oss_suanlatudousi", "清甜荷塘小炒": "oss_\u8377\u5858\u5c0f\u7092", "私房甜玉米胡萝卜排骨汤": "priv_yumipaigutang",
  "番茄白玉菇嫩豆腐汤": "oss_fanqiedoufujuntang", "虾皮紫菜蛋花汤": "oss_zicaidanhuatang", "农家一碗香": "oss_nongjiayiwxiang",
  "快手鱼香肉丝": "oss_yuxiangrousi", "西红柿炒花菜": "oss_fanqiehuacai", "虎皮青椒": "oss_hupiqingjiao",
  "蚂蚁上树·肉末粉条": "oss_mayishangshu", "干煸杏鲍菇": "oss_ganbianxingbaogu", "咖喱土豆鸡腿块": "oss_galijituikuai",
  "蒜蓉粉丝娃娃菜": "oss_suanrongwawacai", "少油酱茄子煲": "oss_shaoyouqiezi", "韭菜炒鸡蛋": "oss_jiucaichaodan",
  "酸汤金针菇肥牛": "oss_suantangfeiniu", "番茄滑蛋肥牛盖饭": "oss_fanqiehuadanfeiniu", "蚝油香菇油菜": "oss_haoyouxiangguyoucai",
  "茄汁脆皮嫩豆腐": "oss_qiezhidoufu", "葱油拌面": "oss_congyoubanmian", "电饭煲香菇滑鸡焖饭": "oss_menjifan",
  "肉末嫩蒸蛋": "oss_roumozhengdan", "冬瓜虾仁丸子汤": "oss_dongguatang", "泡菜五花肉豆腐汤": "oss_paocaidoufutang",
  "蒜蓉快炒油麦菜": "oss_youmaicai", "粤式滑蛋虾仁": "oss_huadanxiaren", "香煎黑椒鸡胸肉配时蔬": "oss_heijiaojixiong",
  "家常少油地三鲜": "oss_disanxian", "韩式辣白菜炒五花肉": "oss_labaicaiwuhuarou", "蒜香黄油煎口蘑": "oss_jiankoumo",
  "肉末豆角焖面": "oss_doujiaomenmian", "香煎柠檬巴沙鱼柳": "oss_bashayuliu", "白萝卜玉米排骨汤": "oss_luobupaigutang",
  "葱爆洋葱肥牛": "oss_yangcongfeiniu", "豉油皇白灼菜心": "oss_baizhuocaixin", "咸蛋黄嫩豆腐煲": "oss_xiandanhuangdoufu",
  "蒜蓉蒸金针菇": "oss_zhengjinzhengu", "青椒炒香干丝": "oss_qingjiaoxianggan", "番茄鸡蛋龙须汤面": "oss_fanqiejidanmian",
  "皮蛋瘦肉暖胃粥": "oss_pidanshourouzhou", "外婆菜炒散鸡蛋": "oss_waipocaichaodan", "嫩煎椒盐杏鲍菇鸡丁": "oss_jidingxingbaogu",
  "清炒丝瓜鸡蛋汤": "oss_siguadantang", "酱爆鸡腿肉洋葱盖饭": "oss_jituigaifan", "蚝油焖冬瓜虾皮": "oss_haoyoudonggua",
  "砂锅白菜豆腐煲": "oss_shaguobaicaidoufubao", "肉末粉丝豆腐煲": "oss_roumofensidoufubao", "番茄金针菇肥牛砂锅": "oss_fanqiejinzhengufeiniushaguo",
  "香菇滑鸡砂锅煲": "oss_xiangguhuajishaguobao", "榨菜肉丝粉丝煲": "oss_zhacairousifensibao", "山药枸杞排骨汤": "oss_shanyaogouqipaigutang",
  "萝卜丝奶白鲫鱼汤": "oss_luobosinaibaijiyutang", "广式腊肠砂锅煲仔饭": "oss_guangshilachangshaguobaozaifan", "虾皮煎老豆腐": "oss_xiapijianlaodoufu",
  "洋葱黑椒嫩炒鸡胸肉": "oss_yangcongheijiaojixiong", "黄瓜木耳炒虾仁": "oss_huangguamuerchaoxiaren", "洋葱黑椒炒牛肉": "oss_yangcongheijiaoniurou",
  "魔芋结烧鸡腿肉": "oss_moyujieshaojituirou", "番茄巴沙鱼嫩豆腐锅": "oss_fanqiebashayunendoufuguo", "金沙咸蛋黄豆腐": "oss_jinshaxiandanhuangdoufu",
  "韩式泡菜五花肉豆腐汤": "oss_hanshipaocaiwuhuaroudoufutang", "冬瓜海带小排煲": "oss_dongguahaidaixiaopaibao", "莲藕肉丸砂锅": "oss_lianourouwanshaguo",
  "青椒嫩炒鸡蛋干": "oss_qingjiaonenchaojidangan", "潮汕瘦肉干贝砂锅粥": "oss_chaoshanshourouganbeishaguozhou", "湘味擂辣椒皮蛋": "oss_leilajiaopidan",
  "湘味小炒黄牛肉": "oss_xiangweixiaochaohuangniurou", "湘式干锅花菜": "oss_xiangshiganguohuacai", "酸豆角炒肉末": "oss_suandoujiaoroumo",
  "家常剁椒蒸鱼块": "oss_duojiaozhengyukuai", "东北小鸡炖蘑菇": "oss_dongbeixiaojidunmogu", "尖椒焖干豆腐": "oss_jianjiaomengandoufu",
  "东北酸菜白肉砂锅": "oss_dongbeisuancaibairoushaguo", "糖醋脆皮锅包肉": "oss_tangcucuipiguobaorou", "蒜香溜肉段": "oss_suanxiangliurouduan",
  "杭式油焖春笋": "oss_hangshiyoumenchunsun", "本帮糖醋小排": "oss_benbangtangcuxiaopai", "雪菜炒毛豆": "oss_xuecaichaomaodou",
  "葱烤鲫鱼": "oss_congkaojiyu", "江南油爆虾": "oss_jiangnanyoubaoxia", "凉瓜炒牛肉": "oss_liangguachaoniurou",
  "广式梅菜蒸肉饼": "oss_guangshimeicaizhengroubing", "广式豉油皇炒面": "oss_guangshichiyouhuangchaomian", "豉汁排骨蒸芋头": "oss_chizhiyutouzhengpaigu",
  "广式啫啫鸡煲": "oss_guangshizhezhejibao", "虎皮青椒炒蛋": "oss_hupiqingjiaochaodan", "洋葱火腿炒香干": "oss_yangconghuotuichaoxianggan",
  "葱烧嫩豆腐": "oss_congshaonendoufu", "肉末茄子煲": "oss_roumoqiezibao", "酸辣手撕白菜": "oss_suanlashousibaicai",
  "萝卜丝煎蛋汤": "oss_luobosijiandantang", "榨菜肉丝蛋花汤": "oss_zhacairousidanhuatang", "青椒炒土豆片": "oss_qingjiaochaotudoupian",
  "酱爆鸡丁": "oss_jiangbaojiding", "鸡蛋炒黑木耳": "oss_jidanchaomuer", "蒜香鸡翅": "oss_suanxiangjichi",
  "凉拌拍黄瓜": "oss_liangbanpaihuanggua", "韭菜炒豆芽": "oss_jiucaichaodouya", "豉汁蒸鸡腿肉": "oss_chizhizhengjituirou",
  "香菇炒肉片": "oss_xiangguchaoroupian", "口蘑豆腐汤": "oss_koumodoufutang", "炝拌西兰花": "oss_qiangbanxilanhua",
  "酸辣凉拌海带结": "oss_suanlaliangbanhaidaijie", "蚝油杏鲍菇": "oss_haoyouxingbaogu", "冬瓜蒸肉末": "oss_dongguazhengroumo",
  "姜葱白萝卜鸡腿汤": "oss_jiangcongbailuobojituitang", "莲藕胡萝卜排骨汤": "oss_lianouhuluobopaigutang", "冬瓜白玉菇猪肉丸汤": "oss_dongguabaiyuguzhurouwantang",
  "海带白菜牛肉汤": "oss_haidaibaicainiuroutang", "山药玉米瘦肉汤": "oss_shanyaoyumishouroutang", "金针菇肥牛蒸豆腐": "oss_jinzhengufeiniuzhengdoufu",
  "蒜蓉粉丝蒸丝瓜": "oss_suanrongfensizhengsigua", "香菇蒸滑鸡": "oss_xiangguzhenghuaji", "虾仁蒸水蛋": "oss_xiarenzhengshuidan",
  "豆豉蒜香蒸排骨": "oss_chisuanzhengpaigu", "姜葱白菜巴沙鱼汤": "oss_jiangcongbaicaibashayutang", "虾仁滑蛋嫩豆腐": "oss_xiarenhuadannendoufu",
  "醋溜青椒鸡胸丝": "oss_culiuqingjiaojixiongsi", "蒜香口蘑煎鸡胸": "oss_suanxiangkoumojianjixiong", "清炒荷兰豆虾仁": "oss_qingchaohelandouxiaren",
  "凉拌手撕鸡胸黄瓜": "oss_liangbanshousijixionghuanggua", "蒜蓉西兰花炒鸡胸丁": "oss_suanrongxilanhuachaojixiongding", "白玉菇嫩豆腐里脊汤": "oss_baiyugunendoufulijitang",
  "黑椒菜心炒牛里脊": "oss_heijiaocaixinchaoniuliji", "清鲜丝瓜炒虾仁": "oss_siguachaoxiaren", "洋葱红烧老豆腐": "oss_yangconghongshaolaodoufu",
  "鸡蛋抱嫩豆腐": "oss_jidanbaonendoufu", "白菜酱爆香干": "oss_baicaijiangbaoxianggan", "蒜香生菜炒杏鲍菇": "oss_suanxiangshengcaichaoxingbaogu",
  "豆豉油麦菜炒豆芽": "oss_douchiyoumaicaichaodouya", "香菇素干煸四季豆": "oss_suganbiansijidou", "鱼香茄子（素版）": "oss_suyuxiangqiezi",
  "酸辣脆藕丁": "oss_suanlacuouding", "香菇青菜炒豆腐": "oss_xiangguqingcaichaodoufu", "番茄白玉菇炒蛋": "oss_fanqiebaiyuguchaodan",
  "家常香煎红烧鲈鱼": "oss_xiangjianhongshaoluyu", "金沙咸蛋黄虾仁": "oss_jinshaxiandanhuangxiaren", "家常水煮嫩牛肉": "oss_shuizhunenniurou",
  "香菇土豆焖鸡腿": "oss_xianggutudoumenjitui", "蒜香椒盐排骨": "oss_suanxiangjiaoyanpaigu", "家常薄切梅菜扣肉": "oss_baoqiemeicaikourou",
  "剁椒洋葱焖鸡翅": "oss_duojiaoyangcongmenjichi", "家常金黄煎藕夹": "oss_xiangjianlianoujia", "家常酸菜巴沙鱼片": "oss_suancaibashayupian",
  "家常京酱肉丝卷": "oss_jingjiangrousijuan", "滑蛋洋葱肥牛盖饭": "oss_huadanyangcongfeiniugaifan", "葱油肉丝拌面": "oss_congyourousibanmian",
  "番茄鸡蛋打卤面": "oss_fanqiejidandalumian", "照烧鸡腿盖饭": "oss_zhaoshaojituigaifan", "青椒肉丝炒面": "oss_qingjiaorousichaomian",
  "腊肠香菇焖饭": "oss_lachangxianggumenfan", "榨菜火腿蛋炒饭": "oss_zhacaihuotuijidanchaofan", "家常肉末炸酱拌面": "oss_roumozhajiangbanmian",
  "蒜香虾仁蛋炒饭": "oss_suanxiangxiarendanchaofan", "玉米鸡丁焖饭": "oss_yumijidingmenfan", "凉拌黄瓜香干": "oss_liangbanhuangguaxianggan",
  "酸辣凉拌金针菇": "oss_suanlaliangbanjinzhengu", "醋拌脆土豆丝": "oss_cubancuitudousi", "糖醋凉拌藕片": "oss_tangculiangbanoupian",
  "皮蛋拌嫩豆腐": "oss_pidanbannendoufu", "蒜香手撕茄子": "oss_suanxiangshousiqiezi", "香菜凉拌牛肉": "oss_xiangcailiangbanniurou",
  "柠香凉拌虾仁": "oss_ningxiangliangbanxiaren", "酸辣凉拌豆芽": "oss_suanlaliangbandouya", "糖醋白萝卜丝": "oss_tangcubailuobosi",
  "鱼香鸡蛋抱豆腐": "oss_yuxiangjidanbaodoufu", "丝瓜炒鸡蛋": "oss_siguachaojidan", "青椒洋葱炒鸡蛋": "oss_qingjiaoyangcongchaojidan",
  "香菇肉末烧老豆腐": "oss_xiangguroumoshaolaodoufu", "酸辣金针菇烩嫩豆腐": "oss_suanlajinzhenguhuinendoufu", "韭菜香干炒鸡蛋": "oss_jiucaixianganchaojidan",
  "葱烧虎皮鹌鹑蛋": "oss_congshaohupianchundan", "包菜炒鸡蛋": "oss_baocaichaojidan", "尖椒肉丝炒香干": "oss_jianjiaorousichaoxianggan",
  "番茄毛豆烩豆腐": "oss_fanqiemaodouhuidoufu", "白灼鲜基围虾配菜心": "oss_baizhuoxianjiweixia", "姜葱清炒河虾": "oss_jiangcongqingchaohexia",
  "蒜蓉金针菇蒸巴沙鱼片": "oss_suanrongjinzhenguzhengbashayupian", "干贝冬瓜蒸蛋": "oss_ganbeidongguazhengdan", "葱油清蒸草鱼块": "oss_congyouqingzhengcaoyukuai",
  "椒盐香煎基围虾": "oss_jiaoyanxiangjianjiweixia", "番茄玉米巴沙鱼汤": "oss_fanqieyumibashayutang", "家常红烧鲫鱼": "oss_jiachanghongshaojiyu",
  "干贝丝瓜滚汤": "oss_ganbeisiguaguntang", "青椒炒大虾仁": "oss_qingjiaochaodaxiaren", "蒜香蚝油杏鲍菇炒山药": "oss_suanxiangxingbaoguchaoshanyao",
  "青椒土豆片炒里脊": "oss_qingjiaotudoupianchaoliji", "黑椒蚝油杏鲍菇鸡丁": "oss_heijiaohaoyouxingbaogujiding", "香菇胡萝卜烧土豆": "oss_xianggu_huluobo_shaotudou",
  "姜香白玉菇炒肉丝": "oss_baiyuguchaorousi", "醋溜胡萝卜藕片": "oss_xiangcuhuluobochaooupian", "豉香白萝卜焖肉片": "oss_chixiangbailuobomenroupian",
  "芋头胡萝卜焖鸡丁": "oss_yutouhuluobomenjiding", "金针菇蚝油炒肉片": "oss_jinzhenguhaoyouchaoroupian", "春笋香菇烧香干": "oss_chunsunxianggu_shaoxianggan",
  "黑椒照烧嫩煎鸡胸配菜心": "oss_heijiaozhaoshaojixiongcaixin", "春笋胡萝卜炒牛里脊": "oss_chunsunhuluobochaoniuliji", "黑椒口蘑洋葱牛柳": "oss_heijiaokoumoyangcongniuliu",
  "荷兰豆滑炒鸡胸片": "oss_helandouhuachaojixiongpian", "香菇大葱滑炒鸡腿肉": "oss_xianggudaconghuachaojitui", "蒜香西兰花毛豆鸡胸丁": "oss_suanxiangxilanhuamaodoujixiongding",
  "番茄金针菇炒肥牛": "oss_fanqiejinzhenguchaofeiniu", "青椒杏鲍菇炒牛柳": "oss_qingjiaoxingbaoguchaoniuliu", "胡萝卜黄瓜少油宫保鸡丁": "oss_shaoyougongbaohuluobohuangguajiding",
  "白玉菇蚝油嫩炒鸡胸片": "oss_baiyuguhaoyouchaojixiongpian", "香菇嫩豆腐瘦肉蛋花汤": "oss_xianggunendoufushouroudanhuatang", "冬瓜海带虾皮汤": "oss_dongguahaidaixiapitang",
  "番茄金针菇鸡蛋汤": "oss_fanqiejinzhengujidantang", "口蘑鲜虾仁滚汤": "oss_koumoxianxiarenguntang", "山药胡萝卜鸡胸清汤": "oss_shanyaohuluobojixiongqingtang",
  "白萝卜丸子粉丝汤": "oss_bailuobowanzifensitang", "丝瓜白玉菇蛋花汤": "oss_siguabaiyugudanhuatang", "上海青嫩豆腐丸子砂锅": "oss_shanghaiqingnendoufuwanzishaguo",
  "干贝白萝卜清润汤": "oss_ganbeibailuoboqingruntang", "紫菜虾仁蛋花鲜汤": "oss_zicaixiarendanhuaxiantang", "川味水煮里脊嫩肉片": "oss_chuanweishuizhuliji",
  "川味鱼香杏鲍菇肉丝": "oss_chuanweiyuxiangxingbaogurousi", "家常宫保虾仁丁": "oss_jiachanggongbaoxiarending", "麻辣豆豉干煸四季豆": "oss_maladouchiganbiansijidou",
  "湘味小炒里脊肉片": "oss_xiangweixiaochaojiliroupian", "湘式剁椒蒸芋头肉片": "oss_xiangshiduojiaozhengyutouroupian", "湘味韭菜香干炒肉丝": "oss_xiangweijiucaixiangganrousi",
  "广式豉汁粉丝蒸牛柳": "oss_guangshichizhifensizhengniuliu", "粤式姜葱滑炒鸡腿肉": "oss_yueshijiangconghuachaojituirou", "广式蒜蓉蚝油生菜虾仁": "oss_guangshisuanronghaoyoushengcaixiaren",
  "本帮葱油焖河虾": "oss_benbangcongyoumenhexia", "江南糖醋里脊炒脆藕": "oss_jiangnantangculijicuiou", "本帮油焖春笋香菇": "oss_benbangyoumenchunsunxianggu",
  "葱油嫩豆腐鸡丝": "oss_congyounendoufujisi", "本帮青菜香干炒肉丝": "oss_benbangqingcaixiangganrousi", "东北蒜蓉烧茄子土豆": "oss_dongbeisuanrongshaoqiezitudou",
  "东北酱香豆角焖土豆": "oss_dongbeijiangxiangdoujiaomentudou", "东北酸菜粉丝炖丸子": "oss_dongbeisuancaifensidunwanzi", "东北尖椒干豆腐炒肉片": "oss_dongbeijianjiaogandoufuchaoroupian",
  "东北蒜香醋溜白菜木耳": "oss_dongbeisuanxiangculiubaicaimuer"
}
const SEED_RECIPE_IDS = new Set(Object.values(SEED_TITLE_TO_BACKEND_ID))
const LOCAL_CLASSIC_ID_MAP = {
  'braised-pork': 'oss_hongshaorou',
  'kung-pao-chicken': 'oss_gongbaojiding',
  'steamed-fish': 'oss_qingzhengluyu',
  'cola-wings': 'priv_kelejichi',
  'pepper-pork': 'oss_qingjiaorousi',
  'tomato-eggs': 'oss_fanqiechaodan',
  'broccoli-shrimp': 'oss_xilanhuaxiaren',
  'torn-cabbage': 'oss_shousibaocai',
  'corn-ribs-soup': 'priv_yumipaigutang',
  'egg-drop-soup': 'oss_zicaidanhuatang',
  'spicy-potato': 'oss_suanlatudousi'
}
const EXACT_TITLE_TO_BACKEND_ID = Object.assign(Object.create(null), {
  '柠香可乐鸡翅': 'priv_kelejichi',
  '青椒农家小炒肉': 'oss_qingjiaorousi',
  '番茄炒蛋': 'oss_fanqiechaodan',
  '手撕包菜': 'oss_shousibaocai',
  '玉米胡萝卜排骨汤': 'priv_yumipaigutang',
  '酸辣土豆丝': 'oss_suanlatudousi'
})
for (const row of Array.isArray(homeRows) ? homeRows : []) {
  const id = typeof row?.[0] === 'string' ? row[0].trim() : ''
  const title = typeof row?.[1] === 'string' ? row[1].trim() : ''
  if (id && title && SEED_RECIPE_IDS.has(id)) EXACT_TITLE_TO_BACKEND_ID[title] = id
}
Object.assign(EXACT_TITLE_TO_BACKEND_ID, SEED_TITLE_TO_BACKEND_ID)

const categoryLabels = { meat: '荤菜', mixed: '荤素搭配', veg: '素菜', soup: '汤煲', staple: '主食' }
const shoppingPlatforms = new Set(['xiaoxiang', 'dingdong', 'hema', 'pupu', 'qixian', 'duoduo'])
const list = value => Array.isArray(value) ? value : []
const text = value => typeof value === 'string' ? value.trim() : ''
const uniqueTexts = values => [...new Set(values.map(text).filter(Boolean))]
const priceText = cents => '¥' + money(cents)
const platformId = value => value === 'elephant' ? 'xiaoxiang' : text(value)
const platformIds = values => [...new Set(list(values).map(platformId).filter(id => shoppingPlatforms.has(id)))]

function number(value, fallback = 0) {
  if (typeof value !== 'number' && !text(value)) return fallback
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : fallback
}

function boundedInt(value, min, max, fallback) {
  return Math.min(max, Math.max(min, Math.round(number(value, fallback))))
}

function hashSeedToInt(seed) {
  const value = String(seed ?? '')
  let hash = 2166136261
  for (let i = 0; i < value.length; i += 1) {
    hash = Math.imul(hash ^ value.charCodeAt(i), 16777619)
  }
  return hash >>> 0
}

function yuanToCents(yuan) {
  const value = number(yuan)
  const amount = Math.abs(value)
  const cents = Math.round((amount + Number.EPSILON * amount) * 100)
  return Number.isSafeInteger(cents) && cents ? Math.sign(value) * cents : 0
}

function unitLabel(unit) {
  if (unit === 'g') return '克'
  if (unit === 'kg') return '千克'
  if (unit === 'ml') return '毫升'
  if (unit === 'l') return '升'
  return text(unit)
}

function adaptIngredient(item) {
  return {
    ingredientId: text(item.ingredient_id), name: text(item.name), category: text(item.category),
    amount: number(item.scaled_amount ?? item.amount), unit: unitLabel(item.unit),
    costCents: yuanToCents(item.estimated_cost), inFridge: item.in_fridge === true,
    pantry: item.is_pantry_staple === true, optional: item.is_optional === true,
    substitutes: list(item.substitutes)
  }
}

function adaptStep(step) {
  return {
    text: text(step.instruction), phase: step.is_marinate ? 'marinate' : text(step.phase),
    minutes: number(step.duration_minutes), timer: number(step.timer_seconds)
  }
}

function adaptDish(recipe) {
  const backendRecipeId = text(recipe.recipe_id ?? recipe.id)
  const ingredients = list(recipe.scaled_ingredients ?? recipe.ingredients).map(adaptIngredient)
  const steps = list(recipe.steps).map(adaptStep)
  const tips = text(recipe.tips)
  const notes = steps.map((step, index) => `${index + 1}. ${step.text}`)
  if (tips) notes.push(tips)
  const category = text(recipe.category)
  const referenceCost = list(recipe.ingredients).reduce((sum, item) => sum + number(item.amount) * number(item.ref_price_per_unit), 0)
  const costCents = yuanToCents(recipe.estimated_dish_cost ?? recipe.cheapest_dish_cost ?? referenceCost)
  const fridgeNames = list(recipe.fridge_matched_names ?? recipe.fridge_matched_items)
  const dish = {
    id: backendRecipeId, recipeId: backendRecipeId, backendRecipeId,
    title: text(recipe.name), cuisine: text(recipe.cuisine), photo: '', category,
    categoryLabel: Object.hasOwn(categoryLabels, category) ? categoryLabels[category] : category, catalogCategory: text(recipe.catalog_category),
    tags: list(recipe.flavor_tags), dietaryTags: list(recipe.dietary_tags),
    complexity: Math.max(number(recipe.prep_complexity), number(recipe.cook_complexity)),
    difficultyLabel: text(recipe.difficulty_label), tasteScore: number(recipe.taste_score),
    notes: notes.join('\n'), tips, steps, ingredients, hint: ingredientSummary(ingredients),
    costCents, priceText: priceText(costCents),
    servings: number(recipe.servings ?? recipe.base_servings, 2), baseServings: number(recipe.base_servings, 2),
    totalMinutes: number(recipe.total_minutes ?? recipe.total_time_minutes, steps.reduce((sum, step) => sum + step.minutes, 0)),
    lunchboxFriendly: recipe.lunchbox_friendly === true,
    caloriesPerServing: number(recipe.calories_per_serving ?? recipe.calories_per_base_serving),
    totalCalories: number(recipe.total_calories), estimatedProteinGrams: number(recipe.estimated_protein_grams),
    fridgeNames, fridgeMatches: fridgeNames.length, fridgeCoverageRatio: number(recipe.fridge_coverage_ratio),
    sourceLabel: text(recipe.source_label), sourceType: text(recipe.source_type), sourceUrl: text(recipe.source_url),
    familyTip: text(recipe.family_tip), wokWarning: text(recipe.wok_warning), seasonalTag: text(recipe.seasonal_tag),
    cheapestPlatformId: platformId(recipe.cheapest_platform_id), cheapestPlatformName: text(recipe.cheapest_platform_name)
  }
  const ready = recipe.ready_to_cook
  const selected = recipe.quickPack?.selected ?? recipe.quickPackSelected ?? recipe.use_ready_to_cook
  if (selected === true) dish.quickPackSelected = true
  if (ready?.sku_keyword) {
    const packs = Math.ceil(dish.servings / dish.baseServings)
    dish.quickPack = {
      keyword: ready.sku_keyword, packs, amount: packs, unit: '包',
      priceText: priceText(yuanToCents(number(ready.estimated_price) * packs)),
      selected: selected === true
    }
  } else if (recipe.quickPack?.keyword) {
    dish.quickPack = { ...recipe.quickPack, selected: selected === true }
  }
  return dish
}

function adaptRecipeListItem(recipe) {
  return {
    ...adaptDish(recipe),
    valueScore: number(recipe.value_score), valueLabel: text(recipe.value_label),
    socialRatings: list(recipe.social_ratings).map(rating => ({
      source: rating.source, sourceName: rating.source_name, score: rating.score,
      heatLabel: rating.heat_label, highlightTag: rating.highlight_tag
    }))
  }
}

function adaptRecipeDetail(detail) {
  return {
    ...adaptDish(detail),
    platformRatings: list(detail.platform_ratings).map(({ platform, score, badge, reason }) => ({ platform, score, badge, reason }))
  }
}

function adaptWeeklyBudget(summary) {
  if (!summary) return null
  return {
    totalDays: summary.total_days, totalDishes: summary.total_dishes, uniqueCuisinesCount: summary.unique_cuisines_count,
    cuisineVarietyLabel: summary.cuisine_variety_label, bestPlatformName: summary.best_platform_name,
    estimatedWeekCheckoutTotalCents: yuanToCents(summary.estimated_week_checkout_total),
    estimatedPerMealCostCents: yuanToCents(summary.estimated_per_meal_cost),
    estimatedPerPersonPerMealCents: yuanToCents(summary.estimated_per_person_per_meal),
    estimatedSavingsVsTakeoutCents: yuanToCents(summary.estimated_savings_vs_takeout),
    buyNowCount: summary.buy_now_count, buyNowTotalCents: yuanToCents(summary.buy_now_total), buyNowPreview: list(summary.buy_now_preview),
    midweekTopupCount: summary.midweek_topup_count, midweekTopupTotalCents: yuanToCents(summary.midweek_topup_total),
    midweekTopupPreview: list(summary.midweek_topup_preview), weeklySharePlanText: summary.weekly_share_plan_text,
    dailyEstimates: list(summary.daily_estimates).map(day => ({
      recipeDay: day.day_index, label: day.day_label, dishNames: list(day.dish_names),
      costCents: yuanToCents(day.estimated_cost), totalMinutes: day.total_minutes
    }))
  }
}

function adaptPlanResponse(planRes, fallbackMeta = {}) {
  const budgetCents = yuanToCents(fallbackMeta.budget ?? fallbackMeta.budget_per_meal)
  const days = list(planRes.days).map((day, index) => {
    const dayIndex = number(day.day_index, index)
    const recipeDay = dayIndex + 1
    const id = `dinner-${recipeDay}`
    const dishes = list(day.dishes).map((dish, dishIndex) => ({ ...adaptDish(dish), id: `${id}-dish-${dishIndex + 1}`, recipeDay }))
    const costCents = day.total_estimated_cost == null
      ? dishes.reduce((sum, dish) => sum + dish.costCents, 0) : yuanToCents(day.total_estimated_cost)
    return {
      id, dayIndex, label: text(day.day_label) || (index === 0 ? '今日晚餐' : `第 ${recipeDay} 天`), dishes,
      costCents, costText: priceText(costCents), overBudget: budgetCents > 0 && costCents > budgetCents,
      costPerPersonCents: yuanToCents(day.cost_per_person), totalCalories: day.total_calories,
      caloriesPerPerson: day.calories_per_person, serialMinutes: day.serial_time_minutes,
      orchestratedMinutes: day.orchestrated_time_minutes, fridgeHits: list(day.fridge_hits),
      algorithmSummary: text(day.algorithm_summary), weatherContext: text(day.weather_context)
    }
  })
  return {
    days, mode: planRes.mode ?? fallbackMeta.mode ?? 'daily', servings: planRes.servings ?? fallbackMeta.servings ?? 2,
    appliedPreset: planRes.applied_preset ?? null,
    totalCostCents: planRes.total_estimated_cost == null ? days.reduce((sum, day) => sum + day.costCents, 0) : yuanToCents(planRes.total_estimated_cost),
    weeklyBudgetSummary: adaptWeeklyBudget(planRes.weekly_budget_summary)
  }
}

function adaptTakeoutComparison(comparison) {
  if (!comparison) return null
  return {
    selfCookCostCents: yuanToCents(comparison.self_cook_cost), estimatedTakeoutCostCents: yuanToCents(comparison.estimated_takeout_cost),
    savedVsTakeoutCents: yuanToCents(comparison.saved_vs_takeout), savedPct: comparison.saved_pct,
    funEquivalent: comparison.fun_equivalent, selfCookCalories: comparison.self_cook_calories,
    estimatedTakeoutCalories: comparison.estimated_takeout_calories
  }
}

function adaptBlindBoxResponse(res) {
  return {
    theme: res.theme, themeLabel: res.theme_label, servings: res.servings, dishes: list(res.dishes).map(adaptDish),
    budgetCents: yuanToCents(res.budget), withinBudget: res.within_budget === true,
    budgetRemainingCents: yuanToCents(res.budget_remaining), funTagline: res.fun_tagline,
    cheapestPlatformId: platformId(res.cheapest_platform_id), cheapestPlatformName: res.cheapest_platform_name,
    cheapestPayableTotalCents: yuanToCents(res.cheapest_payable_total), savingsVsHighestCents: yuanToCents(res.savings_vs_highest_platform),
    takeoutComparison: adaptTakeoutComparison(res.takeout_comparison)
  }
}

function adaptBudgetOptimizeResponse(res) {
  return {
    city: res.city, servings: res.servings,
    currentRecipeIds: list(res.current_recipe_ids), optimizedRecipeIds: list(res.optimized_recipe_ids),
    currentPayableTotalCents: yuanToCents(res.current_payable_total), optimizedPayableTotalCents: yuanToCents(res.optimized_payable_total),
    estimatedSavingsCents: yuanToCents(res.estimated_savings), savingsPercent: res.savings_percent,
    currentPackCount: res.current_pack_count, optimizedPackCount: res.optimized_pack_count, packsSaved: res.packs_saved,
    currentBestPlatformName: res.current_best_platform_name, optimizedBestPlatformName: res.optimized_best_platform_name,
    sharedIngredientsReused: list(res.shared_ingredients_reused), alreadyOptimal: res.already_optimal === true, summaryNote: res.summary_note,
    swaps: list(res.swaps).map(swap => ({
      fromRecipeId: swap.from_recipe_id, fromName: swap.from_name, backendRecipeId: swap.to_recipe_id,
      toRecipeId: swap.to_recipe_id, toName: swap.to_name, toCuisine: swap.to_cuisine, toTotalMinutes: swap.to_total_minutes,
      sharedIngredients: list(swap.shared_ingredients), reason: swap.swap_reason
    }))
  }
}

function platformValues(values, convert) {
  return Object.fromEntries(Object.entries(values || {}).filter(([key]) => key !== 'elephant' || !Object.hasOwn(values, 'xiaoxiang'))
    .map(([key, value]) => [platformId(key), convert(value)]))
}

function adaptGroceryItem(item) {
  const name = text(item.name)
  const unit = unitLabel(item.unit)
  const totalAmount = number(item.total_amount)
  const deductedAmount = number(item.fridge_deducted_amount)
  const stockCovered = item.in_fridge === true
  const sourceTitles = list(item.used_in_dishes)
  return {
    key: JSON.stringify([name, unit]), ingredientId: text(item.ingredient_id), name, unit,
    amount: stockCovered ? null : totalAmount, quantity: totalAmount ? `${totalAmount}${unit}` : '适量',
    deducted: deductedAmount ? `${deductedAmount}${unit}` : '', stockCovered, inFridge: stockCovered || deductedAmount > 0,
    pantry: item.is_pantry_staple === true, optional: item.is_optional === true,
    sourceTitles, sourceLabel: sourceTitles.join(' · '), category: item.category,
    estimate: yuanToCents(item.estimated_cost), estimatedPackCostCents: yuanToCents(item.estimated_pack_cost),
    packsNeeded: item.packs_needed, packLabel: item.pack_label, priceSource: item.price_source, searchKeyword: item.search_keyword,
    substitutes: list(item.substitutes), substitutedFrom: item.substituted_from, buyBatch: item.buy_batch,
    aisleId: item.aisle_id, aisleLabel: item.aisle_label, aisleOrder: item.aisle_order,
    storageTip: item.storage_tip, unitPriceLabel: item.unit_price_label,
    platformPackCostsCents: platformValues(item.platform_pack_costs, yuanToCents),
    cheapestPlatformId: platformId(item.cheapest_platform_id), cheapestPlatformName: item.cheapest_platform_name
  }
}

function configuredTarget(targets, id) {
  if (Object.hasOwn(targets, id)) return checkoutTarget(targets[id])
  return id === 'xiaoxiang' && Object.hasOwn(targets, 'elephant') ? checkoutTarget(targets.elephant) : null
}

function adaptBestBuyStrategy(strategy, targets) {
  if (!strategy) return null
  return {
    mode: strategy.recommended_mode, headline: strategy.headline, reason: strategy.reason,
    bestSinglePlatformId: platformId(strategy.best_single_platform_id), bestSinglePlatformName: strategy.best_single_platform_name,
    bestSinglePayableTotalCents: yuanToCents(strategy.best_single_payable_total),
    highestSinglePayableTotalCents: yuanToCents(strategy.highest_single_payable_total), savingsVsHighestCents: yuanToCents(strategy.savings_vs_highest),
    splitTotalPayableCents: yuanToCents(strategy.split_total_payable), splitSavesVsSingleCents: yuanToCents(strategy.split_saves_vs_single),
    nextDayPlatformId: platformId(strategy.next_day_platform_id), nextDayPlatformName: strategy.next_day_platform_name,
    nextDayPayableTotalCents: yuanToCents(strategy.next_day_payable_total), nextDayExtraSavingsCents: yuanToCents(strategy.next_day_extra_savings),
    splitLegs: list(strategy.split_legs).map(leg => {
      const key = platformId(leg.platform_id)
      return {
        key, name: leg.platform_name, target: configuredTarget(targets, key),
        itemNames: list(leg.item_names), clipboardText: leg.clipboard_text,
        goodsCents: yuanToCents(leg.estimated_checkout_basket_total), feeCents: yuanToCents(leg.delivery_fee),
        totalCents: yuanToCents(leg.estimated_checkout_payable_total), freeShippingGapCents: yuanToCents(leg.free_shipping_gap),
        relayInstruction: leg.relay_instruction
      }
    })
  }
}

function adaptGroceryResponse(res, platformTargets = {}) {
  const bestBuyStrategy = adaptBestBuyStrategy(res.best_buy_strategy, platformTargets)
  const platformQuotes = list(res.platform_quotes).map(quote => {
    const key = platformId(quote.platform_id)
    const totalCents = yuanToCents(quote.estimated_checkout_payable_total ?? quote.estimated_payable_total)
    const available = quote.is_covered_in_city !== false && quote.is_disabled !== true
    const complete = available && quote.covers_full_order !== false
    const best = complete && key === bestBuyStrategy?.bestSinglePlatformId
    return {
      key, name: quote.platform_name, target: available ? configuredTarget(platformTargets, key) : null,
      totalCents, goodsCents: yuanToCents(quote.estimated_checkout_basket_total ?? quote.estimated_basket_total),
      freeShippingGapCents: yuanToCents(quote.checkout_free_shipping_gap ?? quote.free_shipping_gap),
      price: complete ? priceText(totalCents) : '—', best, complete, available,
      caption: best ? '最省' : text(quote.coverage_note) || text(quote.relay_instruction),
      pricing_mode: quote.pricing_mode, deliveryEtaLabel: quote.delivery_eta_label, fulfillmentMode: quote.fulfillment_mode,
      calibratedItemCount: quote.calibrated_item_count, totalBuyItemCount: quote.total_buy_item_count,
      couponDiscountCents: yuanToCents(quote.coupon_discount_amount), benefitSummary: quote.benefit_summary,
      dishQuotes: list(quote.dish_quotes).map(dish => ({
        backendRecipeId: dish.recipe_id, title: dish.dish_name,
        usageCostCents: yuanToCents(dish.estimated_usage_cost), checkoutCostCents: yuanToCents(dish.estimated_checkout_cost)
      }))
    }
  })
  const wetMarket = res.wet_market_benchmark
  return {
    servings: res.servings, items: list(res.items).map(adaptGroceryItem), pantryStaplesFolded: list(res.pantry_staples_folded).map(adaptGroceryItem),
    readyToCookItems: list(res.ready_to_cook_items).map(item => ({
      keyword: item.sku_keyword, estimatedPriceCents: yuanToCents(item.estimated_price), platforms: list(item.platforms), savesMinutes: item.saves_minutes
    })),
    platformQuotes, bestBuyStrategy, takeoutComparison: adaptTakeoutComparison(res.takeout_comparison),
    clipboardSummaryText: res.clipboard_summary_text, shareBattleReportText: res.share_battle_report_text,
    estimatedIngredientsTotalCents: yuanToCents(res.estimated_ingredients_total), estimatedCheckoutTotalCents: yuanToCents(res.estimated_checkout_total),
    savedByFridgeCents: yuanToCents(res.saved_by_fridge_amount), substitutionSavingsCents: yuanToCents(res.applied_substitutions_savings),
    pricing_disclaimer: res.pricing_disclaimer, calibratedItemsCount: res.calibrated_items_count,
    locationSummary: res.location_summary, marketIndexNote: res.market_index_note,
    dishCostBreakdowns: list(res.dish_cost_breakdowns).map(dish => ({
      backendRecipeId: dish.recipe_id, title: dish.dish_name, servings: dish.servings,
      usageCostCents: yuanToCents(dish.usage_cost), checkoutCostCents: yuanToCents(dish.checkout_cost),
      fridgeSavedCents: yuanToCents(dish.fridge_saved), calibratedItemsCount: dish.calibrated_items_count,
      ingredients: list(dish.ingredients).map(item => ({
        ingredientId: item.ingredient_id, name: item.name, amount: item.amount, unit: unitLabel(item.unit),
        usageCostCents: yuanToCents(item.usage_cost), packCostCents: yuanToCents(item.pack_cost), packLabel: item.pack_label,
        inFridge: item.in_fridge === true, priceSource: item.price_source
      }))
    })),
    wetMarketBenchmark: wetMarket ? {
      looseWeightTotalCents: yuanToCents(wetMarket.loose_weight_total), bestInstantPayableTotalCents: yuanToCents(wetMarket.best_instant_payable_total),
      savesVsBestInstantCents: yuanToCents(wetMarket.saves_vs_best_instant), worthWalking: wetMarket.worth_walking === true,
      advice: wetMarket.advice, tip: wetMarket.tip
    } : null,
    procurementBatches: list(res.procurement_batches).map(batch => ({
      id: batch.batch_id, title: batch.title, subtitle: batch.subtitle, itemNames: list(batch.item_names),
      estimatedCheckoutTotalCents: yuanToCents(batch.estimated_checkout_total), recommendedChannelHint: batch.recommended_channel_hint,
      items: list(batch.items).map(item => ({
        ingredientId: item.ingredient_id, name: item.name, amount: item.amount, unit: unitLabel(item.unit),
        packsNeeded: item.packs_needed, estimatedPackCostCents: yuanToCents(item.estimated_pack_cost)
      }))
    }))
  }
}

function adaptCitiesByRegion(cities) {
  const groups = new Map()
  for (const city of list(cities)) {
    const region = text(city.region) || '其他'
    if (!groups.has(region)) groups.set(region, { region, cities: [] })
    groups.get(region).cities.push({
      code: city.code, name: city.name, region, lat: city.lat, lng: city.lng, cityFactor: city.city_factor,
      platformMultipliers: platformValues(city.platform_multipliers, number), strengthNote: city.strength_note
    })
  }
  return [...groups.values()]
}

function adaptPriceRadar(res) {
  return {
    city: res.city, month: res.month, calibratedCount: res.calibrated_count, disclaimer: res.disclaimer,
    items: list(res.items).map(item => ({
      name: item.ingredient_name, signalType: item.signal_type, signalBadge: item.signal_badge,
      currentPackPriceCents: yuanToCents(item.current_pack_price), referenceHighPriceCents: yuanToCents(item.reference_high_price),
      dropAmountCents: yuanToCents(item.drop_amount), dropPercent: item.drop_percent,
      packLabel: item.pack_label, unitPriceLabel: item.unit_price_label, isCalibrated: item.is_calibrated === true,
      cheapestPlatformId: platformId(item.cheapest_platform_id), cheapestPlatformName: item.cheapest_platform_name,
      trendPointsCents: list(item.trend_points).map(yuanToCents), recommendedRecipeIds: list(item.recommended_recipe_ids),
      recommendedRecipeNames: list(item.recommended_recipe_names), tip: item.tip
    }))
  }
}

function adaptTimelineResponse(res) {
  return {
    servings: res.servings, dishCount: res.dish_count, serialTotalMinutes: res.serial_total_minutes,
    orchestratedTotalMinutes: res.orchestrated_total_minutes, savedMinutes: res.saved_minutes,
    keepScreenOnRecommended: res.keep_screen_on_recommended === true,
    nodes: list(res.nodes).map(node => ({
      order: node.order, startMinute: node.start_minute, endMinute: node.end_minute, phase: node.phase, phaseLabel: node.phase_label,
      backendRecipeId: node.recipe_id, dishName: node.dish_name, action: node.action, parallelHint: node.parallel_hint, timer: number(node.timer_seconds)
    }))
  }
}

function adaptSavingsReport(res) {
  return {
    days: res.days, weeklyMeals: res.weekly_meals, weeklySpentCents: yuanToCents(res.weekly_spent), weeklySavedCents: yuanToCents(res.weekly_saved),
    monthlyMeals: res.monthly_meals, monthlySpentCents: yuanToCents(res.monthly_spent), monthlySavedCents: yuanToCents(res.monthly_saved),
    avgCostPerMealCents: yuanToCents(res.avg_cost_per_meal), funHeadline: res.fun_headline,
    dailyPoints: list(res.daily_points).map(point => ({
      date: point.date, label: point.label, meals: point.meals, selfCookCostCents: yuanToCents(point.self_cook_cost),
      estimatedTakeoutCostCents: yuanToCents(point.estimated_takeout_cost), savedAmountCents: yuanToCents(point.saved_amount)
    })),
    topCookedDishes: list(res.top_cooked_dishes).map(dish => ({ dishName: dish.dish_name, count: dish.count, avgRating: dish.avg_rating }))
  }
}

function locationFields(input) {
  const cityTierFactor = number(input.cityTierFactor ?? input.cityFactor, 1)
  return {
    menu_id: text(input.menuId) || undefined, city: text(input.city || input.area) || undefined,
    poi_name: text(input.poiName) || undefined, district: text(input.district) || undefined,
    lat: number(input.lat, null) ?? undefined, lng: number(input.lng, null) ?? undefined,
    city_tier_factor: Math.max(0.7, Math.min(1.5, cityTierFactor))
  }
}

function pantryNames(input) {
  return uniqueTexts([...list(input.pantryIngredients), ...list(input.fridgeNames), ...list(input.priorityFridgeNames)])
}

function buildGeneratePlanPayload(plannerState = {}, options = {}) {
  const input = { ...(plannerState.planOptions || plannerState), ...options }
  const mode = input.mode === 'weekly' ? 'weekly' : 'daily'
  const rawRatio = number(input.meatRatio, 50)
  const budget = number(input.budget)
  const parsed = parseTasteAvoidText(input.tasteAvoidText)
  const avoids = [...list(input.avoidKeywords), ...list(input.avoidIngredients), ...list(input.excludedIngredients), ...parsed.avoidKeywords]
    .map(item => text(item).replace(/^不吃/, '').trim()).filter(item => item !== '无忌口')
  if (input.avoidSpicy || parsed.avoidSpicy) avoids.push('辣椒', '小米辣', '泡椒', '剁椒', '尖椒', '杭椒', '花椒', '藤椒')
  if (input.excludeSeafood || parsed.excludeSeafood) avoids.push('海鲜')
  if (rawRatio === 0) avoids.push('全素')
  const excluded = avoids.flatMap(item => {
    if (!Object.hasOwn(AVOID_CATEGORY_PATTERNS, item)) return [item]
    const terms = AVOID_CATEGORY_PATTERNS[item].source.split('|').filter(part => part && !/[()[\]?*+\\^$]/.test(part))
    return [item, ...terms]
  })
  return {
    ...locationFields(input),
    mode, days: mode === 'weekly' ? boundedInt(input.days, 1, 7, 5) : 1, servings: boundedInt(input.servings, 1, 8, 2),
    meat_ratio: rawRatio < 0 ? 0.5 : Math.min(100, rawRatio) / 100,
    max_prep_complexity: boundedInt(input.maxPrepComplexity ?? input.maxComp, 1, 5, 3),
    max_cook_complexity: boundedInt(input.maxCookComplexity ?? input.maxComp, 1, 5, 3),
    budget_per_meal: budget > 0 ? budget : null, lunchbox_only: input.lunchboxOnly === true, fridge_only: input.fridgeOnly === true,
    pantry_ingredients: pantryNames(input), preferred_flavors: uniqueTexts([...list(input.flavors), input.flavor, ...parsed.flavors]),
    excluded_ingredients: uniqueTexts(excluded), liked_recipe_ids: uniqueTexts(list(input.likedRecipeIds)),
    preset_id: text(input.presetId) || undefined, dietary_goal: text(input.dietaryGoal) || undefined,
    weather_temp_c: number(input.weatherTempC, null) ?? undefined,
    variation_seed: input.seed == null ? undefined : hashSeedToInt(input.seed)
  }
}

function resolveBackendRecipeId(dish) {
  if (!dish || typeof dish !== 'object') return ''
  const direct = text(dish.backendRecipeId)
  if (direct) return direct
  const localId = text(dish.recipeId)
  if (localId) {
    if (Object.hasOwn(LOCAL_CLASSIC_ID_MAP, localId)) return LOCAL_CLASSIC_ID_MAP[localId]
    if (SEED_RECIPE_IDS.has(localId)) return localId
  }
  const title = text(dish.title)
  if (title && Object.hasOwn(EXACT_TITLE_TO_BACKEND_ID, title)) return EXACT_TITLE_TO_BACKEND_ID[title]
  return ''
}

function usesQuickPack(dish) {
  const selected = dish.quickPack?.selected ?? dish.quickPackSelected
  if (selected != null) return selected === true
  // Older asMenuDish records carry only the single pack and its fixed preparation step.
  return dish.ingredients?.length === 1 && dish.steps?.length === 1 &&
    dish.steps[0]?.text === '核对净菜包的配料和有效期，按包装说明烹饪。'
}

function buildGroceryPayload(dishes, options = {}) {
  const selected = list(dishes).map((dish, index) => ({ dish, index, id: resolveBackendRecipeId(dish) })).filter(entry => entry.id)
  const recipeIds = selected.map(entry => entry.id)
  const readyIds = new Set(list(options.readyToCookRecipeIds).map(item => {
    const id = text(item)
    return Object.hasOwn(LOCAL_CLASSIC_ID_MAP, id) ? LOCAL_CLASSIC_ID_MAP[id] : id
  }))
  const recipeDays = selected.map(({ dish, index, id }) => {
    const localId = text(dish?.recipeId)
    const rawDay = options.recipeDays?.[index] ?? options.recipeDayMap?.[id] ?? (localId ? options.recipeDayMap?.[localId] : undefined) ?? dish.recipeDay
    return boundedInt(rawDay, 1, 7, 1)
  })
  const planDays = boundedInt(options.planDays, 1, 7, Math.max(1, ...recipeDays))
  const coupons = platformValues(options.platformCoupons, value => number(value, NaN))
  return {
    ...locationFields(options),
    recipe_ids: recipeIds, servings: boundedInt(options.servings ?? selected[0]?.dish.servings, 1, 8, 2),
    plan_days: planDays, ...(planDays > 1 ? { recipe_days: recipeDays } : {}),
    ready_to_cook_recipe_ids: [...new Set(selected.filter(({ dish, id }) => usesQuickPack(dish) || readyIds.has(id)).map(entry => entry.id))],
    exclude_pantry_staples: options.excludePantryStaples !== false, include_next_day: options.includeNextDay !== false,
    disabled_platforms: platformIds(options.disabledPlatforms), preferred_platforms: platformIds(options.preferredPlatforms),
    member_platforms: platformIds(options.memberPlatforms),
    platform_coupons: Object.fromEntries(Object.entries(coupons).filter(([id, value]) => shoppingPlatforms.has(id) && value >= 0 && value <= 50)),
    pantry_ingredients: pantryNames(options), excluded_ingredient_ids: uniqueTexts(list(options.excludedIngredientIds)),
    ingredient_substitutions: options.ingredientSubstitutions || {}, lunchbox_only: options.lunchboxOnly === true
  }
}

module.exports = {
  hashSeedToInt,
  yuanToCents,
  adaptRecipeListItem,
  adaptRecipeDetail,
  adaptPlanResponse,
  adaptBlindBoxResponse,
  adaptBudgetOptimizeResponse,
  adaptGroceryResponse,
  adaptCitiesByRegion,
  adaptPriceRadar,
  adaptTimelineResponse,
  adaptSavingsReport,
  resolveBackendRecipeId,
  buildGeneratePlanPayload,
  buildGroceryPayload
}
