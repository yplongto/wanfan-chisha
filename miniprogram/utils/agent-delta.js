const{normalizeIngredients}=require('./ingredients'),{TOXIC_CHEM_RE,hasToxicChem}=require('./onboarding'),isArr=Array.isArray,isInt=Number.isInteger,S=String,B=Boolean,dp=Date.parse,HH='生活用品',REV='review',mkIso=(y,mo,d)=>`${y}-${S(mo).padStart(2,'0')}-${S(d).padStart(2,'0')}`,MAX_LOCAL_FRIDGE_ITEMS=80,MAX_APPLIED_ACTION_IDS=50,AGENT_EPOCH_KEY='wanfan_session_epoch'
let memorySessionEpoch=0
function getSessionEpoch(){let stored=0
try{if(typeof wx!=='undefined'&&typeof wx.getStorageSync==='function'){stored=Number(wx.getStorageSync(AGENT_EPOCH_KEY))||0}}catch(_){}
if(stored>memorySessionEpoch)memorySessionEpoch=stored
return memorySessionEpoch}
function bumpSessionEpoch(){const next=getSessionEpoch()+1
memorySessionEpoch=next
let persisted=false
try{if(typeof wx!=='undefined'&&typeof wx.setStorageSync==='function'){wx.setStorageSync(AGENT_EPOCH_KEY,next)
persisted=true}}catch(_){}
return{epoch:next,persisted}}
function newDishes(base,incoming){const seen=new Set(base.map(d=>d.title?.trim()))
const appended=[]
for(const dish of incoming){if(typeof dish?.title!=='string'||!dish.title.trim()||seen.has(dish.title.trim()))continue
seen.add(dish.title.trim())
appended.push(dish)}
return appended}
function mergeLocalDishes(existing=[],incoming=[],replacePlanned=false){const base=replacePlanned
?existing.filter(d=>d&&(d.pinned===true||(!d.sample&&!d.planned)))
:existing.filter(Boolean)
const appended=newDishes(base,incoming)
if(replacePlanned&&!appended.length)return existing.filter(Boolean)
return[...base,...appended]}
function okDay(day){if(typeof day!=='string'||!/^(?!0000)\d{4}-\d\d-\d\d$/.test(day))return false
const time=dp(day+'T00:00:00Z')
return Number.isFinite(time)&&new Date(time).toISOString().slice(0,10)===day}
function fridgeExpiry(item,clearNull=false,ignoreEmpty=false){const day=item.expiryDate===undefined?item.expiry_date:item.expiryDate
if(day==='')return ignoreEmpty?undefined:''
if(clearNull&&day===null)return''
if(day==null)return undefined
if(okDay(day))return day}
function fridgeProduction(item,clearNull=false,ignoreEmpty=false){const day=item.productionDate===undefined?item.production_date:item.productionDate
if(day==='')return ignoreEmpty?undefined:''
if(clearNull&&day===null)return''
if(day==null)return undefined
if(okDay(day))return day}
const VALID_EXPIRY_SOURCES=new Set(['printed','calculated','manual'])
function fridgeExpirySource(item){const src=item.expirySource===undefined?item.expiry_source:item.expirySource
return VALID_EXPIRY_SOURCES.has(src)?src:''}
function mergeFridgeSafety(previous={},incoming={},replace=false){const flags={}
const isScan=incoming?.fromScan===true,effReplace=replace&&!isScan,clearNull=!isScan,old=fridgeExpiry(previous),date=fridgeExpiry(incoming,clearNull,isScan),oldProd=fridgeProduction(previous),newProd=fridgeProduction(incoming,clearNull,isScan),oldSrc=fridgeExpirySource(previous),newSrc=fridgeExpirySource(incoming),prod=newProd??oldProd,diffProd=B(!effReplace&&oldProd&&newProd&&oldProd!==newProd)
let chosenSrc=''
if(diffProd){flags.productionDate=oldProd<newProd?oldProd:newProd
flags.status=REV
if(old&&date){if(old<date){flags.expiryDate=old;chosenSrc=oldSrc}else if(date<old){flags.expiryDate=date;chosenSrc=newSrc}else{flags.expiryDate=old;chosenSrc=(oldSrc==='printed'||oldSrc==='manual')?oldSrc:(newSrc||oldSrc)}}else if(old){if(oldProd<newProd&&date!==''){flags.expiryDate=old;chosenSrc=oldSrc}}else if(date&&newProd<oldProd){flags.expiryDate=date
chosenSrc=newSrc}}else{if(prod)flags.productionDate=prod
const expiryDate=date??old
if(!effReplace&&old&&date&&old!==date){flags.expiryDate=old<date?old:date
chosenSrc=old<date?oldSrc:newSrc
flags.status=REV}else if(expiryDate){flags.expiryDate=expiryDate
chosenSrc=(old===expiryDate&&(oldSrc==='printed'||oldSrc==='manual'))?oldSrc:(newSrc||oldSrc)}}
if(flags.expiryDate&&chosenSrc)flags.expirySource=chosenSrc
for(const key of['kind','category']){if(previous[key]===HH||incoming[key]===HH)flags[key]=HH}
const isExplicitAck=it=>it?.fromScan!==true&&(it?.status==='ok'||it?.status==='verified'||it?.status==='')
if((incoming.rawStatus??incoming.status)===REV||((previous.rawStatus??previous.status)===REV&&!isExplicitAck(incoming))){flags.status=REV}
return flags}
const CN_N='[一二两三四五六七八九十\\d]+',TU='(?:天|日|周|星期|礼拜|个月|月)',WK='星期|礼拜',CAL_D='(\\d{4})\\s*[-/.年]\\s*(\\d{1,2})\\s*[-/.月]\\s*(\\d{1,2})\\s*[日号]?',MD_D='(\\d{1,2})\\s*月\\s*(\\d{1,2})\\s*[日号]?',PAST_REL_W=`(?:昨天|昨日|前天|前日)(?:早上|上午|中午|下午|傍晚|晚上|夜里|凌晨)?|昨晚|昨夜|前晚|前夜|刚才|刚刚|(?:上周|上个?(?:${WK}))[一二三四五六日天]?|上个月(?:\\d{1,2}[日号]?)?|上月|去年|${CN_N}\\s*(?:个)?(?:${TU}|年)\\s*(?:以|之)?前|前\\s*${CN_N}\\s*(?:个)?${TU}`,PAST_REL_EXP=`(?:${PAST_REL_W})\\s*(?:就|已|已经)?(?:到期|过了期|过期|超期|过了?保质期)|(?:保质期|有效期|到期(?:日?期?|时间)?|赏味期限?|最佳食用期?)\\s*(?:全都|全部|都|均|全|也|只|仅)?\\s*(?:[:：]\\s*(?:截[止至](?:到|至)?|至|到|为|是)?|(?:截[止至](?:到|至)?|至|到|为|是)\\s*[:：]?)\\s*(?:${PAST_REL_W})(?:\\s*(?:就|已|已经)?(?:到期|过期|过了期|超期))?`,DUR_EXP=`(?:到期|超期|过期)(?:已经|已|都|了){0,2}\\s*(?:快|将近|近|约|大约|差不多|超过|超|多达|足足|整整)?\\s*[一二两三四五六七八九十半几\\d]+\\s*(?:${TU}|年|小时)(?:多|了)?`,SP_P='过了?保质期|超出?保质期|超过?(?:了)?保质期|保质期(?:全都?|全部|都|均|全|也)?(?:已|已经|早就|早)?过(?:了|期)?',SP_W=`${SP_P}|过了期|过期|到期|超期`,SP_E=`(?:已|已经)?(?:${SP_P}|过了期|过期|超期)|${DUR_EXP}|已(?:经)?到期|${PAST_REL_EXP}`,SP_B_CORE='变质|发霉|长霉|腐烂|发臭|臭味|腥臭|发酸|变酸|发馊|变馊|馊味|酸臭|酸馊|长毛|腐败|坏(?:掉)?了?|异味|变味|涨袋|胀袋|鼓包|鼓袋|涨包|胀包|涨瓶|胀瓶|结块',SP_B=`(?:已|已经)?(?:${SP_B_CORE.replace('了?','了|坏掉')})`,SPOILED_MASK_RE=new RegExp(`(?:未|没|没有|还没|尚未|不|无|并非|不是|绝不)(?:有|出现|发生|算|会|已|已经)?(?:${SP_W}|${SP_B_CORE})|(?:明天|明日|明晚|后天|后日|大后天|下周|下个?(?:${WK})|下个月|下月|月底|年底|即将|快要|将要|就要|马上|临近)(?:才|就|会|要)?(?:${SP_W})|(?:还有|再过|过)${CN_N}[天周月](?:才|就|会|要)?(?:${SP_W})|${CN_N}${TU}(?:后|之后|以后|内)(?:才|就|会|要)?(?:${SP_W})|快要?(?:${SP_W})`,'g'),CAL_PRE='(?:保质期|有效期|到期(?:日?期?|时间)?|赏味期限?|最佳食用期?)\\s*(?:全都|全部|都|均|全|也|只|仅|同样|统一|一起)?\\s*[:：]?\\s*(?:全都|全部|都|均|全|也|只|仅)?(?:截[止至](?:到|至)?|至|到|为|是)?\\s*[:：]?\\s*',CAL_EXP_RE=new RegExp(`(?:(?:全都|全部|都|均|全|也)?(?:已于|于|在|是|为))?\\s*${CAL_D}\\s*(?:才|就|会|要|已|已经)?(?:${SP_W})`,'g'),CAL_UNTIL_RE=new RegExp(`${CAL_PRE}${CAL_D}`,'g'),MD_EXP_RE=new RegExp(`(^|[^\\d年])(?:全都|全部|都|均|全|也)?(已于|于|在|是|为)?\\s*${MD_D}\\s*(?:才|就|已|已经)?(?:${SP_W})`,'g'),MD_UNTIL_RE=new RegExp(`${CAL_PRE}${MD_D}`,'g'),ANY_CAL_DATE_RE=new RegExp(CAL_D,'g'),MONTH_DAY_RE=/(?:^|[^\d])(\d{1,2})\s*月\s*(\d{1,2})(?:\s*[日号]|(?!\d))|(?:^|[^\d/.-])(\d{1,2})[/.-](\d{1,2})(?![\d/.-克斤两升毫盒瓶袋包份个枚只条根把棵颗片块罐碗杯听支gGkKmMlL%元])/g,cnTodayIso=()=>new Date(Date.now()+28800000).toISOString().slice(0,10)
const evalMd=(mo,da,t,raw,past)=>{if(past)return'已过期'
const y=Number(t.slice(0,4))
let iso=mkIso(y,mo,da)
if(!okDay(iso))return raw
let d=(dp(t)-dp(iso))/86400000
if(d<-180){iso=mkIso(y-1,mo,da);if(okDay(iso))d=(dp(t)-dp(iso))/86400000}
return d>=1&&d<=180?'已过期':''}
const resolveMdIso=(mo,da,t,past=false)=>{const y=Number(t.slice(0,4))
const iso=mkIso(y,mo,da)
if(!okDay(iso))return null
const d=(dp(iso)-dp(t))/86400000
if(past&&d>0){const p=mkIso(y-1,mo,da);if(okDay(p))return p}
if(!past&&d<-180){const n=mkIso(y+1,mo,da);if(okDay(n))return n}
if(!past&&d>180){const p=mkIso(y-1,mo,da);if(okDay(p))return p}
return iso}
const maskSpoiled=(s,today)=>{const t=okDay(today)?today:cnTodayIso()
const ev=(m,y,mo,d)=>{const iso=mkIso(y,mo,d);return okDay(iso)?(iso>=t?'':'已过期'):m}
return S(s||'').replace(SPOILED_MASK_RE,'').replace(CAL_EXP_RE,ev).replace(CAL_UNTIL_RE,ev).replace(MD_EXP_RE,(m,pre,p,mo,da)=>pre+evalMd(Number(mo),Number(da),t,m.slice(pre.length),p==='已于')).replace(MD_UNTIL_RE,(m,mo,da)=>evalMd(Number(mo),Number(da),t,m,false))}
const hasCalExpPhrase=s=>{const r=S(s||'');CAL_EXP_RE.lastIndex=CAL_UNTIL_RE.lastIndex=MD_EXP_RE.lastIndex=MD_UNTIL_RE.lastIndex=0;return B(r&&(CAL_EXP_RE.test(r)||CAL_UNTIL_RE.test(r)||MD_EXP_RE.test(r)||MD_UNTIL_RE.test(r)))}
const stripCalExpPhrases=s=>S(s||'').replace(CAL_UNTIL_RE,'').replace(CAL_EXP_RE,'').replace(MD_UNTIL_RE,'').replace(MD_EXP_RE,'$1')
const CAL_REF_ONLY_RE=/^(?:(?:倒数)?\s*第\s*[一二两三四五六七八九十\d]+\s*[个样种盒袋瓶份件项]?|二者|两者|双方|两[样者个种袋盒瓶份件]|三[样个种袋盒瓶份件]|这些|它们|以上|前者|后者|前一个|后一个|头一个|最后一个|都是|全是|均是|也是|就是|全都|全部|统统|一并|同样|统一|一起|均于|均|都|全|也|只|仅|已经|已|它|这|那|已于|于|在|是|为|的|了|吧|\s)*$/
const findCalExpInText=(s,today)=>{const r=S(s||'');if(!r)return null;const t=okDay(today)?today:cnTodayIso();let best=null
for(const[re,kind]of[[CAL_UNTIL_RE,0],[CAL_EXP_RE,0],[MD_UNTIL_RE,1],[MD_EXP_RE,2]]){re.lastIndex=0;const m=re.exec(r);if(!m)continue
const off=kind===2?m[1].length:0,idx=m.index+off,end=m.index+m[0].length,iso=kind===0?mkIso(m[1],m[2],m[3]):kind===1?resolveMdIso(Number(m[1]),Number(m[2]),t):resolveMdIso(Number(m[3]),Number(m[4]),t,m[2]==='已于')
if(iso&&okDay(iso)&&(!best||idx<best.index))best={index:idx,end,phrase:r.slice(idx,end).trim(),iso}}
return best}
const extractPureCalExp=(s,today)=>{const r=S(s||'').trim();if(!r)return null;const hit=findCalExpInText(r,today);if(!hit)return null
const rem=(r.slice(0,hit.index)+r.slice(hit.end)).trim();return CAL_REF_ONLY_RE.test(rem)?hit.iso:null}
const SPOILED_CORE_RE=new RegExp(`${SP_E}|${SP_B}|馊了|快坏|不可食用|不能吃|不能喝|别吃|别喝`),SPOILED_RE={test:(s,today)=>B(s&&SPOILED_CORE_RE.test(maskSpoiled(s,today)))},HOUSEHOLD_CHEM_RE={test:s=>B(s&&new RegExp(TOXIC_CHEM_RE.source+'|喷雾').test(S(s).replace(/[\s\u00ad\u034f\u061c\u180e\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufe00-\ufe0f\ufeff]+/g,'')))},STRONG_CAT_RE=/^(?:肉禽(?:水产|海鲜|蛋)?|肉类|水产(?:海鲜)?|蛋奶(?:豆品)?|豆制品(?:与菌菇)?|乳品饮品|蔬菜(?:菌菇)?|新鲜蔬菜|蔬果生鲜|菌菇|水果|熟食冷冻|粮油(?:干货|调料)?|调味品|厨房常备调料|干货|米面粮油|生活用品)$/,catRank=c=>!STRONG_CAT_RE.test(c)?0:c===HH?5:/^(?:肉禽|肉类|水产)/.test(c)?4
:/^(?:蛋奶|豆制品|乳品)/.test(c)?3:/^(?:蔬菜|新鲜蔬菜|蔬果|菌菇|水果|熟食)/.test(c)?2:1
const pCat=(prev,next)=>{const n=typeof next==='string'?next.trim():''
const p=typeof prev==='string'?prev.trim():'',nr=catRank(n),pr=catRank(p)
return nr>pr?n:pr?p:nr?n:''}
const isStickyRem=(s,today)=>B(s&&(SPOILED_RE.test(s,today)||hasCalExpPhrase(s)||HYDRATED_RE.test(s)))
const keepSpoiledRemark=(prev,next,status,today,isRestock=false,isScan=false)=>{const p=S(prev||'').trim()
const n=S(next||'').trim(),sp=B(p&&SPOILED_RE.test(p,today)),ack=!isScan&&(status==='ok'||status==='verified'||status==='')
if(p&&(sp||(!isRestock&&isStickyRem(p,today)))&&!ack&&!n.includes(p)){if(sp&&SPOILED_RE.test(n,today))return n.slice(0,200)
if(n&&!sp&&(SPOILED_RE.test(n,today)||isHydratedStale('',n,'',today)))return`${n}；${p}`.slice(0,200)
return(n?`${p}；${n}`:p).slice(0,200)}
return(n||p).slice(0,200)}
const catConflict=(p,n,st,isScan=false)=>{const pr=catRank(S(p||'').trim()),nr=catRank(S(n||'').trim());const ack=!isScan&&(st==='ok'||st==='verified'||st==='');return pr>=2&&pr<=4&&nr>=2&&nr<=4&&pr!==nr&&!ack}
const P_CAT=/^(?:肉禽|肉类|水产|蛋奶|豆制品|乳品|蔬菜|新鲜蔬菜|蔬果|菌菇|水果|熟食)/,W_CAT=/^(?:其他|其他食材|待分类|食材)?$/,VEG_M='素[鸡鸭鹅牛猪羊鱼虾蟹]肉?|素(?:火腿|香肠|腊肠|培根|排骨|肉)',NON_MEAT_RE=new RegExp(`蟹味菇|海鲜菇|${VEG_M}|鸡腿菇|鸡枞菌|牛肝菌|羊肚菌|猴头菇|杏鲍菇|茶树菇|鹿茸菇|鸡毛菜|鱼腥草|鱼香(?=茄子|鸡蛋|豆腐|杏鲍菇|汁|酱)|贝贝南瓜|牛油果|牛心包菜|鸭梨|鸭屎香|蒸鱼豉油|果肉|椰肉|肉桂|肉蔻|多肉|肉苁蓉|(?:龙眼|桂圆|荔枝|红枣|枣|桃|杏|瓜|蒜|核桃|栗子|板栗|莲子|椰子|榴莲|芒果|柚子|橘子|橙子|山楂|仙人掌)肉|羊栖菜|羊角[蜜椒豆]|牛角[包椒]|牛蒡`,'g'),MEAT_NAME_RE=/猪|五花|培根|火腿|香肠|腊肠|烤肠|热狗|贡丸|鱼丸|和牛|牛腩|牛肋条|牛里脊|牛柳|牛腱|牛排|肥牛|牛肚|牛百叶|牛筋|牛尾|牛仔骨|牛舌|牛胸|牛蛙|牛骨|牛蹄|牛杂|牛板筋|牛肝|牛心|牛肺|牛腰|牛脑|羊|鸡(?!蛋|精|粉|毛菜)|鸭(?!蛋)|鹅(?!蛋)|琵琶腿|凤爪|排骨|小排|仔排|肋排|大骨|筒骨|棒骨|肉|里脊|毛肚|肥肠|大肠|腰花|鱼(?!露)|虾|蟹|蛤|蚬|扇贝|鲜贝|青口|海虹|贻贝|带子|象拔蚌|生蚝|牡蛎|花甲|白贝|花贝|海鲜(?!菇)|鱿|乌贼|花枝|笔管|鳝|鳗|泥鳅|田鸡|蛙腿|鲍鱼|海参|海胆|墨鱼|章鱼|八爪鱼|花螺|海螺|田螺|香螺|钉螺|东风螺|螺肉|蛏/,DAIRY_F='牛奶|鲜奶|纯奶|酸奶|优酪乳|优格|奶油|黄油|牛油(?!果)|芝士|奶酪|干酪|牛乳|巴氏|酸乳|调制乳|发酵乳|豆浆|奶茶|果汁|西瓜汁|橙汁|柠檬茶|西米露|杨枝甘露|银耳露|双皮奶|布丁|蛋糕|面包|吐司|三明治|饺子|水饺|馄饨|包子|馒头',FRESH_RE=new RegExp(`奶皮|奶豆腐|(?:脱脂|低脂|全脂|高钙|常温|灭菌|有机|儿童|早餐|舒化|水牛|牦牛|羊|马|骆驼|驼|鲜|纯|生|酸|风味|调制|发酵|复原)(?:牛)?[奶乳]|冻豆腐|香干|豆花|千张|百叶|腐竹|豆芽|${VEG_M}|菜|菇|蘑|菌|笋|瓜|椒|茄|番茄|西红柿|土豆|马铃薯|洋芋|红薯|地瓜|紫薯|番薯|甘薯|山药|萝卜|葱|姜|蒜|芹|韭|藕|芋|西兰花|西蓝花|花椰菜|甘蓝|芥蓝|茭白|秋葵|茼蒿|苦菊|香椿|花椒芽|花生芽|扁豆|四季豆|荷兰豆|甜豆|毛豆|豌豆|豆角|豆苗|木耳|银耳|百合|海带|玉米|魔芋|荸荠|马蹄|牛蒡|羊栖菜|羊角豆|芦笋|鱼腥草|莓|果|梨|桃|杏|李|蕉|橙|橘|桔|柚|葡|提|芒|西瓜|猕猴桃|车厘子|樱桃|石榴|菠萝|凤梨|榴莲|荔枝|龙眼|杨梅|枇杷|柿子|冬枣|青枣|鲜枣|柠檬|青柠|金桔|山楂|山竹|芭乐|椰青|椰肉|羊角蜜|果肉|卤|干炒|饺|牛角包|可颂|贝果|法棍|锅盔|肉桂卷|蛋挞|泡芙|蛋|鲜面|手擀面|碱水面|湿面|鲜米粉|湿米粉|米线|河粉|年糕`),COND_TAIL='鱼露|鲜露|调味露|酱|膏|糖|罐头',COOK_V='煮|烧|炖|煲|蒸|炒|煎|烤|炸|焖|烩|焗|卤|拌|烫',WQ='(?:清|凉|冷|温|热|开)?水',HYDRATED_RE=new RegExp(`泡(?!(?:椒|菜|蒜|姜|萝卜|笋|豇豆|面|打粉))|(?:已|已经|(?:用|以|拿)?${WQ}\\s*)?浸(?:入|在|于)?(?:${WQ}(?:里[头边面]?|中|内)?)?\\s*(?:泡|发|过|了|软|着|在|水|一整夜|整夜|一夜|一周|通宵|过夜|隔夜|[\\d一二两三四五六七八九十半几整]+\\s*(?:个)?(?:周|星期|礼拜|夜|宿|晚|天|日|小时|分钟|分|会儿))|(?:清|凉|冷|温|热|开)水\\s*浸|(?:在|放(?:在|入|进)?|养在|存(?:在|放于)?|置于)${WQ}(?:里[头边面]?|中|内)|(?:^|[，,、；;。！？!（(\\s])${WQ}(?:里[头边面]?|中|内)(?=$|[，,、；;。！？!）)\\s])|${WQ}(?:里[头边面]?|中|内)\\s*(?:已经?|一直|持续|连续|整整|足足)?\\s*(?:放|泡|浸|养|存|搁|留|待|呆|静置|[\\d一二两三四五六七八九十半几]+\\s*(?:天|日|周|星期|礼拜|小时|夜|晚)|一周)|(?:加|兑|添|倒)${WQ}后?\\s*(?:放|泡|浸|养|存|发|静置)|(?:泡|过|焯|飞)水|冲(?:泡|好|调|开|过|了|的|饮|完)|调好|发(?:好|过|了|透|软|完)|水发|水煮|焯|汆|涮|凉拌(?!酱油|汁|料|醋|酱)|沙拉(?!酱)|白灼(?!汁)|红烧(?!酱油|汁|料|酱)|清蒸(?!酱油|豉油|汁)|清炒|爆炒|小炒|干煸|干锅|手撕|卤味|卤菜|烹[饪制调]|(?:做|弄)熟|熟透|(?:已|已经|刚|现)(?:${COOK_V}|焯|汆|涮|泡|发|浸|熟|做|弄|烹[饪制调])|(?:${COOK_V})(?:至?(?:熟|透|软)|好|开|过|了|的|完)|(?:^|[（(已半全做弄烧煮炖蒸炒煎烤炸烫焖卤\\s]|已经)熟(?!油|芝麻|花生|核桃|杏仁|瓜子|腰果|坚果|地黄|普|茶)|熟食|熟的|喝剩|吃剩|剩菜|剩饭|隔夜|自制|现做`),ALWAYS_COND_RE=new RegExp(`(?:酱油|蚝油|豉油|香油|麻油|辣油|辣椒油|花椒油|藤椒油|葱油|蒜油|红油|食用油|花生油|菜籽油|大豆油|玉米油|橄榄油|调和油|色拉油|核桃油|亚麻籽油|芝麻油|料酒|米酒|醋|味精|鸡精|松露油|${COND_TAIL}|淀粉|奶粉|奶精|炼乳|豆浆粉|奶茶粉|酸奶粉|咖啡粉|可可粉|布丁粉)$|(?:胡椒|辣椒|孜然|花椒|五香|十三香|海椒|烤肉|蘸料|烧烤|拌料|调味)(?:面|粉|粒)$`),FRESH_OVR_RE=new RegExp(`新鲜|鲜湿|现榨|鲜榨|现磨|现煮|现炖|现拌|湿(?=(?:米粉|河粉|米线|面|粉))|鲜(?!(?:酱油|味|精|粉|露|汁|酱|香))|炒(?!(?:花生|瓜子|芝麻|葵花|南瓜子|核桃|栗子|板栗|松子|腰果|杏仁|坚果|蚕豆|黄豆|黑豆|绿豆|红豆|米$|茶|菜油))|炖|煲|焖|烩|焗|蒸(?!(?:鱼豉油))|卤(?!(?:料|包|汁))|拌(?!(?:料|酱))|干炒|色拉|米饭|白饭|杂粮饭|糙米饭|糯米饭|饭团|寿司|凉皮|米皮|凉粉|盖饭|炒饭|拌饭|焖饭|炒面|拌面|汤面|炒粉|拌粉|汤粉|(?:汤|粥|羹)$|馅|鸡蛋|鸭蛋|鹅蛋|鹌鹑蛋|蛋液|蛋黄|蛋白|鲜肉|肉末|肉馅|豆腐|豆干|豆皮|鲜虾|虾仁|${DAIRY_F}`),DRIED_RE=new RegExp(`^(?:干(?!(?:锅|煸|炒|烧|炸|煎|拌|蒸|捞|酪))|冻干|风干|晒干|脱水|腌|腊|酱|盐渍|糖渍|油浸)|(?:菜|萝卜|笋|果|莓|桃|杏|梨|枣|梅|芒|葡|蕉|瓜|姜|蒜|葱)干$|(?:面|米|薯|豆|藕|奶|椒|蒜|姜|葱|果|蛋|菜|菇|菌|芋|麦|淀|生)粉$|(?:醋|精|${COND_TAIL}|脯|脆|仁|籽)$|(?:照烧|捞|黑椒|烧烤|卤|鲍|鸡|酸汤|蘸|调味|姜|蒜|葱|蚝)汁$|(?:绿茶|红茶|乌龙茶|普洱茶|花茶|茉莉花茶|铁观音|龙井茶?|白茶|黑茶|黄茶|茶叶|茶包)$|花椒(?!芽|叶|苗)|胡椒|麻椒|藤椒|八角|桂皮|香叶|小茴香|草果|罗汉果|白果|坚果|腰果|开心果|碧根果|夏威夷果|花生(?!芽|苗)|核桃(?!肉)|陈皮|红枣|枸杞|银耳|木耳|腐竹|黄花菜|梅干菜|发菜|紫菜|海带|裙带菜|榨菜|咸菜|酸菜|泡菜|冬菜|雪菜|橄榄菜|(?:宜宾|碎米|腌|咸|酱)芽菜|^芽菜$|豆豉|腐乳|炼乳|奶粉|奶精`),FRESH_RESTOCK_RE=/(?:(?:今天|今日|刚刚|刚|现|已|已经|重新)?(?:新买|新购|刚买|刚购|重买|重新买|换新|今天买|今天购|刚到货|新添)|(?:今天|今日|刚刚|刚|已|已经)补货|旧.{0,6}(?:已扔|扔了|丢了|倒了|用完|吃完|喝完))/,NEG_RESTOCK_RE=new RegExp(`不|没|未|非|别|勿|无|否|败|缺|忘|取消|明天|明日|明晚|后天|后日|下周|下个?(?:${WK})|下月|下个月|周末|改天|回头|过${CN_N}${TU}|打算|计划|准备|提醒|想要|需要|记得|待|即将|快要|将要|拟|暂|再补|再买|是否`),FAIL_W='(?:售|卖|抢)[完光空尽罄]|(?:卖|售|抢)没了?|抢购一空|一扫而空|空空如也|买[光完空]|脱销|沽清|估清|取消|失败|扑空|关门|白跑|买不着|空手(?:而归)?|两手空空',FAILED_RESTOCK_RE=new RegExp(`(?:没|未|没有|未能|没能|买不|补不|抢不)(?:来得及(?:买|购|补|去)?|买到?|着|购|补|拿|送[到来]?|到货|抢到|成功|成|去|找|见|货|库存|现货)|来不及(?:买|购|补|去)|漏买|还在路上|在路上|(?:让|被)(?:别人|人家|他人)?(?:买|抢)(?:走|光|完|空)|(?:老板|店员|店家|商家|超市|店里)说[^，,。；;！？!\\n]{0,6}没(?:有|货|了)?|(?:没有|无|缺|断)(?:货|存货|库存|现货|供应)|(?:店里|超市|市场|菜场|商家|柜台|货架|家里)(?:都|也)?(?:没|没有|无)|一[盒瓶袋包斤个份颗只罐桶条块]?[^，,。；;！？!\\n]{0,6}(?:都|也)?(?:没|没有|无)(?!过期|变质|坏|异味|问题|事)|(?:缺货|断货|没货|没有货|无货|${FAIL_W}|断供|下架|未成功|不成功|退货|退款|忘了|忘记|买不到|没抢到|没买着|没开)`),ADV_FAIL_RE=new RegExp(`(?:但是|但|可是|不过(?!敏)|然而|却|结果|可惜|无奈|只是)[^，,。；;！？!\\n]{0,16}(?:没有|没(?!过期|变质|坏|异味|问题|事|毛病)|未|无(?!异味|变质|问题)|缺|${FAIL_W}|买不|补不|抢不|来不及|漏买|在路上|忘)`),STALE_AGE_RE=new RegExp(`已放|放了|囤了|存了|(?:上周|上个?(?:${WK}))[一二三四五六日天]?|上个月|上月|去年|前年|昨天|昨日|昨晚|昨夜|前天|前日|前晚|前夜|前些天|前些日子|前一阵子?|前阵子|前段时间|早些天|早些时候|好?几(?:多|来)?(?:个)?(?:${TU}|年)(?:多|来|余|半)?(?:以|之)?前|半个?多?月(?:以|之)?前|前\\s*[一二两三四五六七八九十百半几数多\\d]+\\s*(?:多|来|余)?\\s*(?:个(?:半|多)?)?${TU}|[一二两三四五六七八九十百半几数多\\d]+\\s*(?:多|来|余)?\\s*(?:个(?:半|多)?)?(?:${TU}|年)\\s*(?:多|来|余|半)?\\s*(?:以|之)?前|旧的|老的|剩下的`),MONTH_PART_RE=/(?:^|[^\d])(这个|本|这|当|上|去|1[0-2]|0?[1-9]|十[一二]?|[一二三四五六七八九])?\s*月(?:初|上旬|中旬|下旬|底|末)/g,CN_MD_RE=/(十[一二]?|[一二三四五六七八九])\s*月\s*(三十一|三十|二十[一二三四五六七八九]?|十[一二三四五六七八九]?|[一二三四五六七八九])\s*[日号]/g,CN_MO={一:1,二:2,三:3,四:4,五:5,六:6,七:7,八:8,九:9,十:10,十一:11,十二:12},pCnD=s=>CN_MO[s]||(s==='三十'?30:s==='三十一'?31:s==='二十'?20:s.startsWith('二十')?20+(CN_MO[s[2]]||0):s.startsWith('十')?10+(CN_MO[s[1]]||0):0)
const hasPastNonExpDate=(s,t)=>{if(!s)return false;const rem=stripCalExpPhrases(s);if(!rem)return false;let m;ANY_CAL_DATE_RE.lastIndex=0;while((m=ANY_CAL_DATE_RE.exec(rem))){const iso=mkIso(m[1],m[2],m[3]);if(okDay(iso)&&iso<t)return true}MONTH_DAY_RE.lastIndex=0;while((m=MONTH_DAY_RE.exec(rem))){const mo=Number(m[1]||m[3]),da=Number(m[2]||m[4]);if(mo>=1&&mo<=12&&da>=1&&da<=31&&evalMd(mo,da,t,'',false)==='已过期')return true}CN_MD_RE.lastIndex=0;while((m=CN_MD_RE.exec(rem))){const mo=CN_MO[m[1]]||0,da=pCnD(m[2]);if(mo>=1&&mo<=12&&da>=1&&da<=31&&evalMd(mo,da,t,'',false)==='已过期')return true}MONTH_PART_RE.lastIndex=0;const tMo=Number(t.slice(5,7));while((m=MONTH_PART_RE.exec(rem))){const tk=m[1]||'本',mo=/^(?:这个|本|这|当)$/.test(tk)?tMo:/^[上去]$/.test(tk)?(tMo===1?12:tMo-1):/^\d+$/.test(tk)?Number(tk):(CN_MO[tk]||0),da=/初|上旬/.test(m[0])?1:/中旬/.test(m[0])?11:21;if(mo>=1&&mo<=12&&evalMd(mo,da,t,'',false)==='已过期')return true}return false}
const hasStaleOrFailedRem=(r,today)=>{const s=S(r||'').trim();if(!s)return false;const t=okDay(today)?today:cnTodayIso();return FAILED_RESTOCK_RE.test(s)||ADV_FAIL_RE.test(s)||STALE_AGE_RE.test(s)||hasPastNonExpDate(s,t)}
const isRestockRem=(r,today)=>{const s=S(r||'').trim()
if(!s||/[?？吗么]/.test(s)||SPOILED_RE.test(s,today)||STALE_AGE_RE.test(s)||FAILED_RESTOCK_RE.test(s)||ADV_FAIL_RE.test(s))return false
const t=okDay(today)?today:cnTodayIso(),rem=stripCalExpPhrases(s)
let m;ANY_CAL_DATE_RE.lastIndex=0
while((m=ANY_CAL_DATE_RE.exec(rem))){const iso=mkIso(m[1],m[2],m[3]);if(okDay(iso)&&iso!==t)return false}
const tMo=Number(t.slice(5,7)),tDa=Number(t.slice(8,10))
MONTH_DAY_RE.lastIndex=0
while((m=MONTH_DAY_RE.exec(rem))){const mo=Number(m[1]||m[3]),da=Number(m[2]||m[4]);if(mo>=1&&mo<=12&&da>=1&&da<=31&&(mo!==tMo||da!==tDa))return false}
MONTH_PART_RE.lastIndex=0;CN_MD_RE.lastIndex=0
if(MONTH_PART_RE.test(rem)||CN_MD_RE.test(rem))return false
return s.split(/[，,。；;！？!\n]+/).some(c=>c.trim()&&FRESH_RESTOCK_RE.test(c)&&!NEG_RESTOCK_RE.test(c))}
const DRY_STAPLE_RE=/^(?:米|盐|糖|油|面|大米|小米|糯米|糙米|黑米|紫米|红米|薏米|燕麦|藜麦|玉米碴|挂面|意面|意大利面|通心粉|方便面|泡面|粉丝|粉条|干面|赤小豆|红豆|绿豆|黄豆|黑豆|芸豆|鹰嘴豆|食盐|食用盐|海盐|粗盐|精盐|白砂糖|绵白糖|红糖|冰糖|小苏打|酵母|泡打粉)$/
const isDryName=n=>{const r=S(n||'').trim();return B(r&&!HYDRATED_RE.test(r)&&(ALWAYS_COND_RE.test(r)||(!FRESH_OVR_RE.test(r)&&(DRIED_RE.test(r)||DRY_STAPLE_RE.test(r)))))}
const isFreshName=n=>{const r=S(n||'').trim();return B(r&&(HYDRATED_RE.test(r)||(!ALWAYS_COND_RE.test(r)&&(FRESH_OVR_RE.test(r)||(FRESH_RE.test(r)&&!DRIED_RE.test(r))))))}
const isPerish=(n,cat,oc='',rem='')=>{const c=S(cat||'').trim(),o=S(oc||'').trim();if(c===HH||o===HH)return false;if(rem&&HYDRATED_RE.test(S(rem)))return true;const raw=S(n||'').trim(),sm=raw.replace(NON_MEAT_RE,'');if(sm&&MEAT_NAME_RE.test(sm))return true;if(P_CAT.test(c)||P_CAT.test(o)||isFreshName(raw))return true;return W_CAT.test(c)&&W_CAT.test(o)&&B(raw&&!isDryName(raw))}
const HYD_LONG_RE=/(?:泡|浸|放|存|养|搁|留|待|呆|静置|水(?:里[头边面]?|中|内))[^，,。；;！？!\n]{0,6}(?:一整夜|整夜|一夜|过夜|隔夜|通宵|一周|一个?(?:星期|礼拜)|好几天|几天|[二两三四五六七八九十2-9]\s*个?(?:[天日周晚夜宿]|星期|礼拜)|[1-9]\d+\s*[天日周]|(?:2[4-9]|[3-9]\d|二十[四五六七八九]|[三四五六七八九]十)\s*小时)/,isHydratedStale=(n,rem,storedDate,today)=>{const nm=S(n||'').trim(),r=S(rem||'').trim();if(!HYDRATED_RE.test(nm)&&!HYDRATED_RE.test(r))return false;const t=okDay(today)?today:cnTodayIso();if(r&&(HYD_LONG_RE.test(r)||hasStaleOrFailedRem(r,t)))return true;if(!okDay(storedDate))return false;const age=(dp(t)-dp(storedDate))/86400000,isM=B(nm&&MEAT_NAME_RE.test(nm.replace(NON_MEAT_RE,'')));return age>=(isM?3:5)}
function keepMergedStoredDate(known,inc,safety,cat,next,mergedRem=''){const old=known?.storedDate
if(!okDay(old)||!next||old>=next)return next
if(safety?.expirySource==='calculated')return old
const rem=S(inc?.remark||'').trim(),sameOrOmit=inc?.amount==null||inc?.amount===''||(known?.amount!=null&&inc?.amount<=known.amount)||inc?.fromScan===true||hasStaleOrFailedRem(rem,next),restock=inc?.fromScan!==true&&!SPOILED_RE.test(rem,next)&&(inc?.freshBatch===true||isRestockRem(rem,next)),effRem=mergedRem||(restock?rem:[rem,known?.remark].filter(Boolean).join('；')),ack=inc?.fromScan!==true&&(inc?.status==='ok'||inc?.status==='verified'||inc?.status===''),hydAny=HYDRATED_RE.test(S(known?.name||inc?.name||''))||HYDRATED_RE.test(effRem),hydStale=isHydratedStale(known?.name||inc?.name,effRem,old,next)
return!ack&&(hydStale||(!restock&&hydAny)||(!safety?.expiryDate&&(known?.status===REV||known?.rawStatus===REV))||(!restock&&sameOrOmit&&isPerish(inc?.name||known?.name,cat,known?.category,effRem)))?old:next}
const STRICT_FRIDGE_SYNONYMS={西红柿:'番茄',马铃薯:'土豆',圆白菜:'包菜',卷心菜:'包菜',芝士:'奶酪'}
const strictFridgeKey=name=>{const key=S(name||'').replace(/\s+/g,'').toLowerCase()
return STRICT_FRIDGE_SYNONYMS[key]||key}
const SAFE_W_REM=/请勿|切勿|严禁|禁止|不能|不可|不宜|不得|千万别|建议丢弃|请丢弃|请扔掉|建议扔掉|(?:不要|别)(?:再)?(?:使用|用|食用|饮用|拿来|做|吃(?!冷的|凉的|冰的|生的)|喝(?!冷的|凉的|冰的|生的))/,NEG_D_REM=/(?:别|不要|不用|不必|无需).{0,5}(?:扔|丢|倒掉|倒了|浪费)/,EAT_A='试[喝吃]|品尝|喝|吃|尝|抿|舔|食用|饮用',EAT_B=`${EAT_A}|尝尝|尝一尝|喝喝|吃吃`,MK_A='做|制作|烘焙|烤|熬|煮|炖|蒸|炒|煎|炸|凉拌|拌|冲|泡|调',MOD_A='(?:慢慢地?|少量|少许|小口|稍微|少|直接地?|先|再|还是|照旧|[放安]心地?|大胆地?|尽管|趁热|马上|立刻|把它|将它|拿它|用它){0,2}',UNSAFE_ADV_REM=new RegExp(`(?:煮沸|煮开|烧开|加热|热一下|热透|煮熟|蒸熟|炒熟|烤熟|复热|高温).{0,14}(?:${EAT_A}|使用|用|没问题|没事|安全|放心)|(?:可以|还能|照样|照常|继续|直接|不妨|试着|建议|推荐|能|先|再|[放安]心大胆地?|[放安]心地?|大胆地?|尽管|趁热|马上|立刻|安全地?|仍可|依然可|还可|尽快|趁早|赶紧|抓紧|早点|干脆)${MOD_A}(?:${EAT_B}|使用)|照[喝吃]不误|(?:可以|能|能够|建议|推荐|拿去|拿来|直接|留着|请|赶紧|尽快|赶快|抓紧|还是|照样|继续|[放安]心)?(?:继续|[放安]心|大胆|直接|照常|先|再){0,2}(?:给|让)[^，,。；;！？!\\n]{0,6}(?:${EAT_A}|${MK_A}|喂|当(?:[早午晚夜]?[餐饭宵]|点心|零食|饮料|饮品))(?:掉|完|了|吧|呀|啊|即可)?|(?:可以|能|能够|建议|推荐|不妨|试着|直接|[放安]心)?(?:兑水|加水|稀释|冲水|配水|加糖|加蜂蜜)(?:试[喝吃]|喝|吃|饮用|食用)(?:掉|完|了|吧|即可)?|请(?:尽快|赶紧|趁早|直接|[放安]心)?(?:${EAT_A})(?:掉|完|了|下去)?|直接(?:饮用|食用|喝|吃)(?:即可|就行|就好|也行|没问题|吧)?|(?:把|将|用|拿)[^。；;！？!\\n]{1,20}(?:${EAT_A}|消耗|[倒加放淋拌冲兑混揉调铺涂刷抹撒洒][入进到在](?!下水道|垃圾|水槽|马桶)|做成|和面|发面|调面?糊|拌[馅面]|混合|搅拌|打匀)(?:掉|完|了|下去|吧|呀|啊|哦|嘛|啦)?|(?:都|也|完全|绝对|基本|一般|其实){0,2}不影响(?:正常)?(?:饮用|食用|吃|喝|品尝|使用|口感|安全|健康)|(?:仍然|依然|还是|仍|照样|照常)?(?:适合|适宜)(?:正常)?(?:饮用|食用|喝|吃|使用)|(?:可以|还能|能|可|照样|照常|继续|直接|建议|推荐|不妨|试着|拿来|拿去|用来|用去|用于|留着|留来|用它|拿它|把它|将它)(?:直接|先|再|拿来|拿去|用来|用去|用于|留着|留来|用它|拿它|把它|将它|来|去){0,3}(?:${MK_A})|(?:${MK_A})(?:成)?[^，,。；;！？!\\n]{1,10}(?:吧|就行|就好|也行|也好|没问题|没事|可以)|(?:^|\\s)(?:建议|推荐|不妨|试着|先|再|[放安]心大胆地?|[放安]心地?|大胆地?|尽管|趁热|马上|立刻|直接地?|就|也|还是|把它|将它|拿它|用它|趁早|赶紧|抓紧|尽快|早点|干脆)?${MOD_A}(?:试[喝吃]|品尝|尝尝|尝一尝|喝喝|吃吃|(?:喝|吃|尝|抿|舔|饮用|食用)(?:(?:了|掉|完|下去)?(?:它|它们|[这那][盒袋瓶杯碗份个块片条只罐])?(?:吧|呀|啊|哦|嘛|啦)|掉|完|下去|一点点?|点|少许|少量|一下|一[喝吃尝抿舔]|(?:[一二两三四五半几\\d]+)?[小大]?[口杯盒碗勺片块个半]))|(?:建议|推荐|不妨|试着|先|再)?(?:小口|少量|少|慢慢|先|再)?(?:${EAT_A}|使用)(?:了|过|掉|完|下去|一点点?|点|少许|少量|一下|一[喝吃尝抿舔]|(?:[一二两三四五半几\\d]+)?[小大]?[口杯盒碗勺片块个半])?(?:都|也|一般|通常|应该|其实|基本|完全|绝对){0,2}(?:试试看|试试|试一下|试一试|看看|看一下|看一看|尝尝|尝一下|没(?:有)?(?:任何|一点|什么|啥|太大|多大|大)?(?:事|问题|大碍|毛病|危害|风险|影响|坏处|关系)|不要紧|不打紧|都没事|也没事|没问题|没事|没关系|无大碍|安全|放心|不影响|无妨|不会(?:坏|有(?:任何|什么|啥)?(?:事|问题)|拉肚子|坏肚子|中毒|生病))|(?:(?:[闻看尝听摸]起来|[看闻尝]上去|[闻看尝]着|觉得|如果|要是|只要).{0,8})?(?:没问题|没事|没(?:有)?(?:异味|变味|坏|结块)|正常|好的)[\\s，,]{0,4}(?:就|都|也|仍|还)?(?:可以|能|直接|[放安]心)?(?:${EAT_A}|用)`),isBadRem=c=>B(c&&(NEG_D_REM.test(c)||(!SAFE_W_REM.test(c)&&UNSAFE_ADV_REM.test(c)))),scrubRem=(r,sp,t)=>{const s=S(r||'').trim();if(!s||(!sp&&!SPOILED_RE.test(s,t)))return s;const ss=s.split(/[。！？!\n]+/).map(x=>x.trim()).filter(B),sp2=/[；;，,]+|(?:但是|但|不过(?!敏)|可是|然而|却|只是)/;if(!ss.some(x=>isBadRem(x)||x.split(sp2).some(p=>isBadRem(p.trim()))))return s;const out=[];for(const x of ss){const ps=x.split(sp2).map(p=>p.trim()).filter(B);if(!isBadRem(x)&&!ps.some(isBadRem))out.push(x);else{const kept=ps.filter(p=>!isBadRem(p));if(kept.length<ps.length)out.push(...kept)}}const ok=out.join('；');return ok&&SPOILED_RE.test(ok,t)&&!isBadRem(ok)?(ok.includes('请勿直接食用')?ok:`${ok}（需复核，请勿直接食用）`).slice(0,100):'保质期已过（需复核，请勿直接食用）'}
function scrubFridgeItems(items,today){if(!isArr(items))return{items,changed:false}
const t=okDay(today)?today:cnTodayIso()
let changed=false
const next=items.map(it=>{if(!it||typeof it!=='object')return it
const nm=S(it.name||'').trim(),exp=fridgeExpiry(it),rem=S(it.remark||'').trim(),sp=B((exp&&exp<t)||SPOILED_RE.test(rem,t)||SPOILED_RE.test(nm,t)||isHydratedStale(nm,rem,it.storedDate,t)),hh=B(nm&&HOUSEHOLD_CHEM_RE.test(nm)),nr=scrubRem(rem,sp||it.status===REV||it.rawStatus===REV,t),ns=sp?REV:it.status
if(nr===rem&&ns===it.status&&(!hh||(it.kind===HH&&it.category===HH)))return it
changed=true
return{...it,...(hh?{kind:HH,category:HH}:{}),...(ns?{status:ns}:{}),remark:nr}})
return{items:changed?next:items,changed}}
function mergeLocalFridgeItems(existing=[],added=[],removed=[],todayKey='',{strictLimit=false}={}){const byName=new Map()
for(const item of isArr(existing)?existing:[]){if(item&&typeof item.name==='string'&&item.name.trim()){byName.set(item.name.trim(),item)}}
if(isArr(removed)&&removed.length){const aliases=new Map()
for(const key of[...byName.keys()].reverse())aliases.set(strictFridgeKey(key),key)
const retained=new Set((isArr(added)?added:[]).map(i=>S(i?.name||'').trim()))
const targets=removed.map(value=>{const name=S(value||'').trim()
return byName.has(name)?name:aliases.get(strictFridgeKey(name))})
for(const name of targets)if(!retained.has(name))byName.delete(name)}
for(const raw of isArr(added)?added:[]){const name=S(raw?.name||'').trim().slice(0,36)
if(!name)continue
const previous=byName.get(name)||{},{status,rawStatus,freshness,expiryDate,expiry_date,productionDate,production_date,expirySource,expiry_source,fromScan,freshBatch,...prev}=previous,hasAmount=raw.amount!=null&&raw.amount!=='',date=raw.storedDate,valid=okDay(date)&&(!todayKey||date<=todayKey),safety=mergeFridgeSafety(previous,raw)
if(HOUSEHOLD_CHEM_RE.test(name))safety.kind=safety.category=HH
if(safety.kind)safety.category=safety.kind
const nextStored=valid?date:prev.storedDate||todayKey,refDay=todayKey||nextStored||cnTodayIso(),restockFlag=raw.fromScan!==true&&(raw.freshBatch===true||isRestockRem(raw.remark,refDay)),rawRem=keepSpoiledRemark(prev.remark,raw.remark,raw.status,refDay,restockFlag,raw.fromScan===true),category=safety.category||pCat(prev.category,raw.category)||raw.category||prev.category,storedDate=keepMergedStoredDate(previous,raw,safety,category,nextStored,rawRem)
if(catConflict(previous.category,raw.category,raw.status,raw.fromScan===true)||(safety.expiryDate&&safety.expiryDate<refDay)||SPOILED_RE.test(rawRem,refDay)||SPOILED_RE.test(raw.remark,refDay)||SPOILED_RE.test(name,refDay)||isHydratedStale(name,rawRem,storedDate,refDay)||isHydratedStale(name,raw.remark,storedDate,refDay))safety.status=REV
const remark=scrubRem(rawRem,safety.status===REV,refDay)
byName.set(name,{...prev,name,amount:hasAmount?raw.amount:(prev.amount??null),unit:hasAmount?S(raw.unit||'').trim().slice(0,10):(prev.unit||S(raw.unit||'').trim().slice(0,10)),storedDate,...(category?{category}:{}),...(remark?{remark}:{}),...safety})}
const items=[...byName.values()]
if(strictLimit){if(items.length>MAX_LOCAL_FRIDGE_ITEMS){return{ok:false,error:`冰箱最多记录 ${MAX_LOCAL_FRIDGE_ITEMS} 种食材，请先移除部分食材后再放入。`,items:items.slice(0,MAX_LOCAL_FRIDGE_ITEMS)}}
return{ok:true,error:'',items}}
return items.slice(0,MAX_LOCAL_FRIDGE_ITEMS)}
function deltaTargetKey(e,d=''){if(!e||typeof e!=='object')return''
if(e.type==='add_dishes'||e.type==='replace_planned_dishes')return`menu:${e.date||d}`
return e.type==='save_recipes'?'recipes':e.type==='update_fridge'?'fridge':''}
function applyAgentDeltaQueue(queue,{storageKey='',sessionEpoch=null,menuDate='',todayKey='',local={},saveLocal,planOptions=null}){const remaining=[],blocked=new Set(),appliedIds=new Set(isArr(local?.appliedAgentActions)?local.appliedAgentActions:[])
let cur=local||{},dishesChanged=false,fridgeChanged=false,errorMessage=''
const commit=(changes,aid)=>{const next={...changes,...(aid?{appliedAgentActions:[...appliedIds,aid].slice(-MAX_APPLIED_ACTION_IDS)}:{})}
const ok=saveLocal(next)
if(ok){cur={...cur,...next};if(aid)appliedIds.add(aid)}
return ok}
for(const e of isArr(queue)?queue:[]){if(!e||typeof e!=='object')continue
if(typeof sessionEpoch==='number'&&typeof e.sessionEpoch==='number'&&e.sessionEpoch!==sessionEpoch)continue
if((e.storageKey||storageKey)&&e.storageKey!==storageKey){remaining.push(e);continue}
const aid=typeof e.actionId==='string'&&e.actionId.trim()?e.actionId.trim():''
if(aid&&appliedIds.has(aid))continue
const target=deltaTargetKey(e,menuDate)
if(target&&blocked.has(target)){remaining.push(e);continue}
const dishTox=d=>hasToxicChem([d?.title,d?.remark,d?.reason,d?.notes,...(isArr(d?.ingredients)?d.ingredients.map(i=>i?.name||i):[]),...(isArr(d?.steps)?d.steps.map(s=>s?.text||s):[])].join('\n'))
let ok=true
if((e.type==='add_dishes'||e.type==='replace_planned_dishes')&&isArr(e.dishes)&&e.dishes.length){const day=e.date||menuDate,ex=isArr(cur?.dayMenus?.[day])?cur.dayMenus[day]:[],diets=[planOptions,e.planOptions].filter(Boolean),allow=diets.length?require('./meal-planner').isDishAllowedByOptions:null,fits=d=>!dishTox(d)&&(!allow||diets.every(o=>allow(d,o))),safe=e.dishes.filter(fits)
if(safe.length<e.dishes.length)errorMessage=safe.length?'部分菜品与当前忌口冲突，已跳过加入菜单。':'菜单包含与当前忌口冲突的菜品，已拦截。'
ok=safe.length?commit({dayMenus:{...(cur.dayMenus||{}),[day]:mergeLocalDishes(ex,safe,e.type==='replace_planned_dishes')}},aid):commit({},aid)
if(ok&&safe.length)dishesChanged=true}else if(e.type==='save_recipes'&&isArr(e.recipes)&&e.recipes.length){const next=(isArr(cur?.dishes)?cur.dishes:[]).filter(Boolean)
const byTitle=new Map(next.map((d,i)=>[d.title?.trim(),i])),diets=[planOptions,e.planOptions].filter(Boolean),allow=diets.length?require('./meal-planner').isDishAllowedByOptions:null,fits=d=>!dishTox(d)&&(!allow||diets.every(o=>allow(d,o)))
let skipped=false,savedAny=false
for(const r of e.recipes){const title=typeof r?.title==='string'&&r.title.trim()
if(!title)continue
const i=byTitle.get(title)
if(i==null){if(!fits(r)){skipped=true;continue}byTitle.set(title,next.length);next.push(r);savedAny=true}else{const up={...next[i]}
for(const k of['ingredients','steps','notes','remark']){const v=r[k],has=isArr(v)?v.length>0:typeof v==='string'?v.trim()!=='':v!=null
if(has)up[k]=v
else if(up[k]!=null&&!fits({title:up.title,[k]:up[k]})){if(k==='steps')delete up.steps;else up[k]=k==='ingredients'?[]:''}}
if(!fits(up))for(const k of['ingredients','steps','notes','remark']){if(r[k]!=null)up[k]=r[k];else if(k==='steps')delete up.steps;else up[k]=k==='ingredients'?[]:''}
if(!fits(up)){skipped=true;continue}
next[i]=up;savedAny=true}}
if(skipped)errorMessage='部分菜谱与当前忌口冲突，已跳过保存。'
ok=savedAny?commit({dishes:next},aid):commit({},aid)
if(ok&&savedAny)dishesChanged=true}else if(e.type==='update_fridge'&&((isArr(e.added)&&e.added.length)||(isArr(e.removed)&&e.removed.length))){const scan=e.fromScan===true||aid.startsWith('act_scan_')
const addedList=scan&&isArr(e.added)?e.added.map(it=>it&&typeof it==='object'?{...it,fromScan:true}:it):e.added,m=mergeLocalFridgeItems(cur?.fridgeItems,addedList,e.removed,todayKey,{strictLimit:true})
if(!m.ok){ok=false;errorMessage=m.error}else{ok=commit({fridgeItems:m.items},aid);if(ok)fridgeChanged=true}}
if(!ok){if(target)blocked.add(target);remaining.push(e)}}
return{remaining,dishesChanged,fridgeChanged,errorMessage}}
function visualVerifiedNames(a){const rows=isArr(a?.items)?[a?.subject,...a.items].filter(Boolean)
:(a?.engine&&a.engine!=='fallback'?[a?.subject,...(isArr(a?.ingredients)?a.ingredients:[])].filter(r=>r&&r.confidence!==1):[])
return new Set(rows.filter(r=>r?.kind!==HH&&r?.category!==HH&&r?.status!==REV&&r?.rawStatus!==REV).map(r=>normalizeIngredients([r])[0]?.name).filter(Boolean))}
function stripUndetectedDates(r){const{expiryDate,expiry_date,productionDate,production_date,expirySource,expiry_source,status,rawStatus,...rest}=r
return{rest,clean:{...rest,...(expiryDate?{expiryDate}:{}),...(productionDate?{productionDate}:{}),...(expirySource?{expirySource}:{}),...(status?{status}:{}),...(rawStatus?{rawStatus}:{})}}}
const validBox=b=>isArr(b)&&b.length===4&&b.every(n=>Number.isFinite(n)&&n>=0&&n<=1000)&&b[2]>b[0]&&b[3]>b[1]
const bOv=(a,b)=>{const ix=Math.max(0,Math.min(a[2],b[2])-Math.max(a[0],b[0])),iy=Math.max(0,Math.min(a[3],b[3])-Math.max(a[1],b[1])),ar=Math.min((a[2]-a[0])*(a[3]-a[1]),(b[2]-b[0])*(b[3]-b[1]));return ix&&iy&&ar>0?ix*iy/ar:0}
const mergeRow=(prev,row)=>{const{rest,clean}=stripUndetectedDates(row),p=prev?stripUndetectedDates(prev):{rest:{},clean:{}},cat=pCat(p.rest.category,rest.category);return{...p.rest,...rest,...(cat?{category:cat}:{}),...mergeFridgeSafety(p.clean,clean)}}
function parseAnalysisRows(a,fg=0){const g=isInt(a?._cropGen)?a._cropGen:fg
const rows=isArr(a?.items)&&a.items.some(r=>typeof r==='string'?r.trim():r?.name)?a.items.slice(0,40):(isArr(a?.ingredients)?a.ingredients.slice(0,40):[])
return rows.flatMap(r=>{const o=typeof r==='string'?{name:r}:r,[it]=o?.name?normalizeIngredients([o]):[]
if(!it||o.kind==='宠物')return[]
const e=o.expiry_date||o.expiryDate,p=o.production_date||o.productionDate,s=o.expiry_source||o.expirySource||''
return[{...it,cropGen:g,...(o.item_id??o.itemId?{itemId:S(o.item_id??o.itemId).trim()}:{}),...(validBox(o.box)?{box:o.box.map(Math.round)}:{}),...(okDay(e)?{expiryDate:e,...(s?{expirySource:s}:{})}:{}),...(okDay(p)?{productionDate:p}:{}),...(o.category?{category:o.category}:{}),...(o.status?{status:o.status}:{}),...(o.rawStatus?{rawStatus:o.rawStatus}:{})}]})}
function markDupNames(rows,t,dg){const seen=new Map();for(const r of rows){if(!r?.name||r.kind==='宠物')continue;const k=(isInt(r.cropGen)?r.cropGen:0)+'\0'+r.name,p=seen.get(k);if(p!==undefined&&(!r.itemId||!p||p!==r.itemId)){t.add(r.name);dg?.add(k)}else seen.set(k,r.itemId||'')}}
function recordDraftAnalysis(d,a,fg){if(!d||!a)return
const g=isInt(fg)?fg:(isInt(a._cropGen)?a._cropGen:(d.cropGen||0)),tag=isInt(a._cropGen)?a:{...a,_cropGen:g,_orig:a}
markDupNames(parseAnalysisRows(tag,g),d.dupNames||=new Set(),d.dupGens||=new Set())
const list=d.analyses||=[]
if(!list.some(e=>e===a||e===tag||e?._orig===a))list.push(tag)
while(list.length>8){const oldRows=parseAnalysisRows(list.shift(),0),acc=d.foldedSafety||=new Map()
markDupNames(oldRows,d.dupNames,d.dupGens)
for(const r of oldRows){const k=r.cropGen+'\0'+r.name+'\0'+(r.itemId||'');acc.set(k,mergeRow(acc.get(k),r))}}}
function detectedSafetyMap(d,a){const cg=d?.cropGen||0,list=[...(isArr(d?.analyses)?d.analyses:[]),...(a&&!d?.analyses?.some(e=>e===a||e?._orig===a)?[{...a,_cropGen:isInt(a._cropGen)?a._cropGen:cg}]:[])]
const dup=new Set(d?.dupNames||[]),dupG=new Set(d?.dupGens||[]),fold=d?.foldedSafety instanceof Map?[...d.foldedSafety.values()]:[],det=isArr(d?.detected)?d.detected.map(r=>isInt(r?.cropGen)?r:{...r,cropGen:cg}):[]
markDupNames(fold,dup,dupG);markDupNames(det,dup,dupG)
const raw=[...fold,...det,...list.flatMap(x=>{const r=parseAnalysisRows(x,0);markDupNames(r,dup,dupG);return r})]
const rm=d?.removedCandidateNames,cl=d?.clearedExpiryNames,rmI=d?.removedCandidateIds,clI=d?.clearedExpiryIds,byName=new Map(),byId=new Map(),byGenName=new Map(),cats=new Map(),catsById=new Map(),catLog=new Map(),prior=new Map()
for(const r of raw){if(!r?.name||r.kind==='宠物')continue
const g=isInt(r.cropGen)?r.cropGen:0,gn=g+'\0'+r.name,bId=r.itemId?r.name+'\0'+r.itemId:'',gId=r.itemId?g+'\0'+bId:''
if(rm?.has(r.name)||rm?.has(gn)||(bId&&(rmI?.has(gId)||rmI?.has(bId)||rmI?.has(r.itemId))))continue
const c=pCat(cats.get(r.name),r.category);if(c)cats.set(r.name,c)
if(r.category)(catLog.get(r.name)||(catLog.set(r.name,[]),catLog.get(r.name))).push({cropGen:g,category:r.category})
if(gId){const cid=pCat(catsById.get(gId),r.category);if(cid)catsById.set(gId,cid)}
if(cl?.has(r.name)||cl?.has(gn)||(bId&&(clI?.has(gId)||clI?.has(bId)||clI?.has(r.itemId))))continue
if(gId)byId.set(gId,mergeRow(byId.get(gId),r))
byGenName.set(gn,mergeRow(byGenName.get(gn),r))
byName.set(r.name,mergeRow(byName.get(r.name),r))
;(prior.get(r.name)||(prior.set(r.name,[]),prior.get(r.name))).push({...r,cropGen:g})}
return Object.assign(byName,{byId,byGenName,cats,catsById,catLog,dupNames:dup,dupGens:dupG,prior})}
const QU_PAT='千克|公斤|毫升|公升|市斤|大汤匙|小汤匙|汤匙|茶匙|大勺|小勺|大匙|小匙|ml|kg|克|毫克|升|斤|两|g|l|勺|匙|个|枚|只|条|根|把|棵|颗|瓣|朵|粒|段|片|块|节|张|袋|包|盒|瓶|罐|碗|杯|份|听|支|撮',famCore=s=>S(s||'').trim().replace(/[（(][^）)]*[）)]/g,''),sameFam=(a,b)=>{const x=famCore(a),y=famCore(b);if(!x||!y)return false;if(x===y||(x.length>=2&&y.includes(x))||(y.length>=2&&x.includes(y))||(x.length>=2&&y.length>=2&&x.slice(-2)===y.slice(-2)))return true;const M=/(?:牛奶|鲜奶|纯奶|牛乳)$/;return M.test(x)&&M.test(y)}
function syncTypedTokens(meta,raw,cg,readFn,cursor){const str=S(raw||''),segs=[],re=/[^\n\r,，、；;|＋+。]+/g
let m
while((m=re.exec(str))){const t=m[0].trim();if(t){const off=m.index+m[0].indexOf(t);segs.push({raw:t,start:off,end:off+t.length})}}
if(!segs.length)return{typedTokens:undefined,typedGens:undefined}
const prev=isArr(meta?.typedTokens)?meta.typedTokens:[],prevRaw=typeof prev._raw==='string'?prev._raw:'',prevCg=isArr(prev._cg)&&prev._cg.length===prevRaw.length?prev._cg:null,prevOrig=isArr(prev._orig)&&prev._orig.length===prevRaw.length?prev._orig:null,N=str.length,M=prevRaw.length,newCg=new Array(N).fill(-2),newOrig=new Array(N).fill('')
const copyP=(di,si)=>{newCg[di]=prevCg[si];newOrig[di]=prevOrig?prevOrig[si]:''}
if(prevCg&&M>0){if(str===prevRaw){for(let i=0;i<N;i++)copyP(i,i)}else if(isInt(cursor)){const cur=Math.max(0,Math.min(N,cursor))
const maxLcp=N>M?Math.min(M,Math.max(0,cur-(N-M))):Math.min(M,N,cur)
let lcp=0;while(lcp<maxLcp&&prevRaw[lcp]===str[lcp])lcp++
const maxLcs=Math.min(M-lcp,N-lcp,N-cur)
let lcs=0;while(lcs<maxLcs&&prevRaw[M-1-lcs]===str[N-1-lcs])lcs++
for(let i=0;i<lcp;i++)copyP(i,i)
for(let i=0;i<lcs;i++)copyP(N-1-i,M-1-i)}else if(segs.length<prev.length){const used=new Set()
for(const seg of segs){const j=prev.findIndex((p,k)=>!used.has(k)&&p.raw===seg.raw)
if(j>=0){used.add(j);for(let i=seg.start;i<seg.end;i++){newCg[i]=prev[j].gen;newOrig[i]=prev[j].name||''}}}
if(used.size<segs.length){let lcp=0;while(lcp<M&&lcp<N&&prevRaw[lcp]===str[lcp])lcp++
let lcs=0;while(lcs<M-lcp&&lcs<N-lcp&&prevRaw[M-1-lcs]===str[N-1-lcs])lcs++
for(let i=0;i<lcp;i++)if(newCg[i]===-2)copyP(i,i)
for(let i=0;i<lcs;i++)if(newCg[N-1-i]===-2)copyP(N-1-i,M-1-i)}}else{let lcp=0;while(lcp<M&&lcp<N&&prevRaw[lcp]===str[lcp])lcp++
let lcs=0;while(lcs<M-lcp&&lcs<N-lcp&&prevRaw[M-1-lcs]===str[N-1-lcs])lcs++
if(lcp===0&&lcs===0&&prev.length){const used=new Set()
for(const seg of segs){const j=prev.findIndex((p,k)=>!used.has(k)&&p.raw===seg.raw)
if(j>=0){used.add(j);for(let i=seg.start;i<seg.end;i++){newCg[i]=prev[j].gen;newOrig[i]=prev[j].name||''}}}}else{for(let i=0;i<lcp;i++)copyP(i,i)
for(let i=0;i<lcs;i++)copyP(N-1-i,M-1-i)}}}
for(let i=0;i<N;i++)if(/[\n\r,，、；;|＋+。]/.test(str[i])){newCg[i]=-1;newOrig[i]=''}
const toks=[],gens={},QN='(?:\\d+(?:[.．]\\d+)?(?:\\s*[/／]\\s*\\d+)?|[零〇一二两三四五六七八九十百千]+|半)',QM=`(?:约\\s*)?${QN}(?:\\s*[-–—~～至到]\\s*${QN})?`,Q_ONLY=new RegExp(`^\\s*${QM}(?:\\s*(?:${QU_PAT}))?\\s*$`,'i'),Q_STRIP=new RegExp(`(?:约\\s*)?(?:${QN}(?:\\s*[-–—~～至到]\\s*${QN})?\\s*(?:${QU_PAT})|\\d+(?:\\.\\d+)?(?:\\s*\\/\\s*\\d+)?(?:\\s*[-–—~～至到]\\s*\\d+(?:\\.\\d+)?(?:\\s*\\/\\s*\\d+)?)?)`,'gi'),narrow=s=>S(s||'').replace(/[０-９Ａ-Ｚａ-ｚ]/g,c=>String.fromCharCode(c.charCodeAt(0)-0xfee0)).replace(/[／]/g,'/').replace(/[．]/g,'.')
const spanGens=(a,b,rn)=>{const byG=new Map()
for(let i=a;i<b;i++){const g=newCg[i]
if(g<0)continue
const ent=byG.get(g)||(byG.set(g,{cs:[],os:new Set()}),byG.get(g))
ent.cs.push(str[i]);if(newOrig[i])ent.os.add(newOrig[i])}
const alive=[],allOs=new Set()
for(const[g,{cs,os}]of byG){const k=narrow(cs.join('')).trim()
if(!k||Q_ONLY.test(k))continue
const fk=k.replace(Q_STRIP,'').trim()
if(!fk)continue
const nf=normalizeIngredients([{name:fk}])[0]?.name||fk,ok=!os.size||(rn&&os.has(rn))||(nf&&os.has(nf))||[...os].some(o=>o&&(fk.includes(o)||nf.includes(o)||sameFam(o,rn)))||(fk.length>=2&&rn&&(fk===rn||nf===rn))
if(ok){alive.push(g);os.forEach(o=>allOs.add(o))}}
const keep=new Set(alive)
for(let i=a;i<b;i++){if(newCg[i]===-1)continue
if(newCg[i]>=0&&keep.has(newCg[i])){if(!newOrig[i]&&rn)newOrig[i]=rn}else{newCg[i]=cg;newOrig[i]=rn||''}}
if(!alive.length||(str!==prevRaw&&rn&&allOs.size&&!allOs.has(rn)&&!alive.includes(cg)))alive.push(cg)
return alive}
for(const seg of segs){if(Q_ONLY.test(narrow(seg.raw))){for(let i=seg.start;i<seg.end;i++){newCg[i]=-2;newOrig[i]=''}continue}
const rows=readFn(seg.raw)
if(rows.length<=1){const rn=rows[0]?.name||seg.raw,alive=spanGens(seg.start,seg.end,rn),gen=alive[0]
toks.push({raw:seg.raw,name:rn,gen})
for(const r of rows)if(r?.name)(gens[r.name]||=[]).push(alive.length>1?alive:gen)}else{const cuts=[0]
for(let k=1;k<rows.length;k++){const need=rows.length-k,want=rows[k]?.name
let pos=cuts[k-1]
for(let p=cuts[k-1]+1;p<seg.raw.length;p++){const sub=readFn(seg.raw.slice(p))
if(sub.length===need&&(!want||sub[0]?.name===want))pos=p
else if(sub.length<need)break}
cuts.push(pos)}
cuts.push(seg.raw.length)
let firstGen=cg
for(let k=0;k<rows.length;k++){const a=seg.start+cuts[k],b=seg.start+cuts[k+1],rn=rows[k]?.name||'',alive=spanGens(a,b,rn),g=alive[0]
if(k===0)firstGen=g
if(rn)(gens[rn]||=[]).push(alive.length>1?alive:g)}
toks.push({raw:seg.raw,name:rows[0]?.name||seg.raw,gen:firstGen})}}
toks._raw=str;toks._cg=newCg;toks._orig=newOrig
return{typedTokens:toks,typedGens:Object.keys(gens).length?gens:undefined}}
function enrichFridgeRows(d,a,cands,typed,fb){const src=d||(fb&&!(fb instanceof Map)?fb:null)
const byName=src?detectedSafetyMap(src,d?a:null):(fb instanceof Map?fb:new Map()),byId=byName.byId||new Map(),byGenName=byName.byGenName||new Map(),cats=byName.cats||new Map(),catsById=byName.catsById||new Map(),catLog=byName.catLog||new Map(),dup=byName.dupNames||new Set(),dupG=byName.dupGens||new Set(),prior=byName.prior||new Map()
if(!byName.size&&!cats.size&&!byId.size&&!prior.size)return{candidateRows:cands||[],typedRows:typed||[]}
const cg=src?.cropGen??0,cBoxes=src?.cropBoxes,cBox=src?.cropBox,tGens=src?.typedGens,tGen=src?.typedGen,cCnt=new Map(),tCursor=new Map()
for(const r of cands||[])if(r?.name){const k=(isInt(r.cropGen)?r.cropGen:cg)+'\0'+r.name,s=cCnt.get(k)||(cCnt.set(k,new Set()),cCnt.get(k));s.add(r.itemId||('#'+s.size))}
const isMulti=(nm,g)=>dupG.has(g+'\0'+nm)||(cCnt.get(g+'\0'+nm)?.size||0)>=2,hasSafe=rs=>rs.some(r=>r.expiryDate||r.productionDate||r.status===REV||r.rawStatus===REV),usedInGen=new Map(),addUG=(g,nm)=>{if(!nm)return;const s=usedInGen.get(g)||(usedInGen.set(g,new Set()),usedInGen.get(g));s.add(nm)}
for(const r of cands||[])addUG(isInt(r?.cropGen)?r.cropGen:cg,r?.name)
const resolveRg=(row,isT)=>{if(isInt(row?.cropGen))return row.cropGen
if(isT&&row?.name){const ent=tGens?.[row.name]
if(isArr(ent)&&ent.length){const i=tCursor.get(row.name)||0;tCursor.set(row.name,i+1);const v=i<ent.length?ent[i]:ent[ent.length-1];return isInt(v)||isArr(v)?v:cg}
if(isInt(ent))return ent
if(isInt(tGen))return tGen}
return cg}
const typedMeta=(typed||[]).map(r=>({r,rg:resolveRg(r,true)}))
for(const{r,rg}of typedMeta){if(isArr(rg))rg.forEach(g=>addUG(g,r?.name));else addUG(rg,r?.name)}
const man=new Set((cands||[]).filter(r=>r?.name&&(r.expiryCleared||r.expirySource==='manual')).map(r=>(isInt(r.cropGen)?r.cropGen:cg)+'\0'+r.name))
const apply=(row,isT,rg)=>{const gId=row?.name&&row?.itemId?rg+'\0'+row.name+'\0'+row.itemId:'',uG=usedInGen.get(rg)
const multiInGen=B(row?.name&&isMulti(row.name,rg)),strict=B(row?.name&&dup.has(row.name)&&(gId||rg>0))
let ex=row?.name?(src?(multiInGen?(gId?byId.get(gId):(rg===0?byGenName.get(rg+'\0'+row.name):undefined)):byGenName.get(rg+'\0'+row.name)):byName.get(row.name)):undefined,rev=false
const famNames=new Set()
if(row?.name&&!row?.expiryCleared&&row?.expirySource!=='manual'){const pfx=rg+'\0'
if(src){if(isT&&!ex){for(const[k,v]of byGenName){if(k.startsWith(pfx)&&v?.name&&!uG?.has(v.name)&&sameFam(v.name,row.name)){ex=mergeRow(ex,v);famNames.add(v.name)}}}
for(const nm of prior.keys()){if(nm!==row.name&&!uG?.has(nm)&&sameFam(nm,row.name))famNames.add(nm)}}
else if(isT&&!ex){for(const[nm,v]of byName){if(!uG?.has(nm)&&sameFam(nm,row.name)){ex=mergeRow(ex,v);famNames.add(nm)}}}}
if(multiInGen&&!gId&&rg>0&&row?.name&&!row?.expiryCleared&&row?.expirySource!=='manual'){const sg=(prior.get(row.name)||[]).filter(r=>r.cropGen===rg)
if(sg.length&&sg.every(r=>r.expiryDate))ex=sg.reduce((acc,r)=>mergeRow(acc,r),ex)
else if(hasSafe(sg))rev=true}
const{rest,clean}=stripUndetectedDates(row),rowBox=cBoxes?.[rg]||(rg===cg?cBox:null),hasOwn=()=>B(clean.expiryDate||ex?.expiryDate)
if(rg>0&&!row?.expiryCleared&&row?.expirySource!=='manual'){const exPrev=(prior.get(row.name)||[]).filter(r=>r.cropGen<rg),famPrev=[...famNames].flatMap(n=>prior.get(n)||[]).filter(r=>r.cropGen<rg&&(!validBox(rowBox)||!validBox(r.cropGen===0?r.box:cBoxes?.[r.cropGen])||bOv(rowBox,r.cropGen===0?r.box:cBoxes?.[r.cropGen])>=0.1)),prev=[...exPrev,...famPrev]
if(prev.length){const g0=prev.filter(r=>r.cropGen===0),mid=prev.filter(r=>r.cropGen>0)
if(g0.length){if(multiInGen){const ovG0=g0.filter(r=>!validBox(rowBox)||!validBox(r.box)||bOv(rowBox,r.box)>=0.1)
if(hasSafe(ovG0)||(!hasOwn()&&hasSafe(g0)))rev=true}else if(validBox(rowBox)&&g0.every(r=>validBox(r.box))){const hi=g0.filter(r=>bOv(rowBox,r.box)>=0.35),lo=g0.filter(r=>bOv(rowBox,r.box)>=0.1)
if(hi.length===1&&lo.length===1)ex=ex?mergeRow(hi[0],ex):hi[0]
else if(hasSafe(lo)||(!hasOwn()&&hasSafe(g0)))rev=true}else if(strict){const ovS=g0.filter(r=>!validBox(rowBox)||!validBox(r.box)||bOv(rowBox,r.box)>=0.1)
if(hasSafe(ovS)||(!hasOwn()&&hasSafe(g0)))rev=true}else ex=g0.reduce((acc,r)=>mergeRow(acc,r),ex)}
if(mid.length){if(multiInGen){const ovMid=mid.filter(r=>{const rb=cBoxes?.[r.cropGen];return!validBox(rowBox)||!validBox(rb)||bOv(rowBox,rb)>=0.1})
if(hasSafe(ovMid)||(!hasOwn()&&hasSafe(mid)))rev=true}else{const compat=[],ovDup=[],disj=[]
for(const r of mid){const rb=cBoxes?.[r.cropGen],mDup=isMulti(row.name,r.cropGen)
const ov=!validBox(rowBox)||!validBox(rb)||bOv(rowBox,rb)>=0.1
if(mDup)(ov?ovDup:disj).push(r)
else if(validBox(rowBox)&&validBox(rb))(ov?compat:disj).push(r)
else if(!strict)compat.push(r)
else disj.push(r)}
if(compat.length)ex=compat.reduce((acc,r)=>mergeRow(acc,r),ex)
if(hasSafe(ovDup))rev=true
if(!hasOwn()&&hasSafe(disj))rev=true}}}}
const scopedCat=src?(catLog.get(row?.name)||[]).filter(r=>r.cropGen<=rg).reduce((acc,r)=>pCat(acc,r.category),''):(cats.get(row?.name)||''),catHint=row?.name?pCat(strict?catsById.get(gId):'',pCat(ex?.category,scopedCat)):''
if(row?.expiryCleared||row?.expirySource==='manual'){const c=pCat(row.category,catHint);return c&&c!==row.category?{...row,category:c}:row}
if(!ex){const c=pCat(row?.category,catHint),b=c&&c!==row?.category?{...row,category:c}:row;return rev?{...b,status:REV}:b}
const c=pCat(rest.category,catHint)
return{...rest,...(c?{category:c}:{}),...mergeFridgeSafety(stripUndetectedDates(ex).clean,clean),...(rev?{status:REV}:{})}}
return{candidateRows:(cands||[]).map(r=>apply(r,false,resolveRg(r,false))),typedRows:typedMeta.map(({r,rg})=>{if(isArr(rg)){const rs=rg.map(g=>man.has(g+'\0'+r?.name)?r:apply(r,true,g))
return rs.reduce((a,b)=>a?{...a,...mergeFridgeSafety(stripUndetectedDates(a).clean,stripUndetectedDates(b).clean),...(a.status===REV||b.status===REV?{status:REV}:{})}:b,null)||r}
return man.has(rg+'\0'+r?.name)?r:apply(r,true,rg)})}}
module.exports={MAX_LOCAL_FRIDGE_ITEMS,AGENT_EPOCH_KEY,getSessionEpoch,bumpSessionEpoch,deltaTargetKey,newDishes,mergeLocalDishes,isValidIsoDate:okDay,cnTodayIso,fridgeExpiry,mergeFridgeSafety,strictFridgeKey,SPOILED_RE,SPOILED_CORE_RE,maskSpoiled,hasCalExpPhrase,extractPureCalExp,findCalExpInText,CAL_REF_ONLY_RE,isStickyRem,hasStaleOrFailedRem,HOUSEHOLD_CHEM_RE,HYDRATED_RE,STRONG_CAT_RE,NON_MEAT_RE,MEAT_NAME_RE,isFreshName,isDryName,pickStrongCat:pCat,catConflict,keepSpoiledRemark,keepMergedStoredDate,isRestockRem,isPerish,isHydratedStale,isBadRem,scrubRem,scrubFridgeItems,visualVerifiedNames,recordDraftAnalysis,detectedSafetyMap,syncTypedTokens,enrichFridgeRows,mergeLocalFridgeItems,applyAgentDeltaQueue,QU_PAT}
