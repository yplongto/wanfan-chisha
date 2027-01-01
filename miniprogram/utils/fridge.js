const{analyzeText,normalizeIngredients,numericAmount}=require('./ingredients'),rooms=require('./room-client'),shared=require('./shared-stock'),mediaSync=require('./media-sync'),review=require('./photo-review'),{isValidIsoDate,cnTodayIso,mergeFridgeSafety,getSessionEpoch,SPOILED_RE,SPOILED_CORE_RE,maskSpoiled,hasCalExpPhrase,extractPureCalExp,findCalExpInText,CAL_REF_ONLY_RE,HOUSEHOLD_CHEM_RE,HYDRATED_RE,isHydratedStale,STRONG_CAT_RE,NON_MEAT_RE,MEAT_NAME_RE,isFreshName,isDryName,catConflict,keepSpoiledRemark,isBadRem,scrubRem,visualVerifiedNames,syncTypedTokens,QU_PAT}=require('./agent-delta'),{currentWeek}=require('./menu-calendar'),FS=p=>p.fridgeScope,CD=p=>p.captureDraft,D=p=>p.data,ds=e=>e.currentTarget.dataset,isArr=Array.isArray,isInt=Number.isInteger,sd=(p,d,c)=>c?p.setData(d,c):p.setData(d),HH='生活用品',REV='review',EXP_NOTE='已过保质期（需复核）',toast=t=>wx.showToast({title:t,icon:'none'}),BAD_ITEM_MSG='请填写一项食材的名称和用量。',quickFoods=['鸡蛋4个','番茄3颗','青菜250g','牛腩350g','嫩豆腐300g'],reminders={肉禽:1,水产:1,蛋奶豆品:3,蔬菜菌菇:3,水果:3},PANTRY_CAT_RE=/^(?:粮油|调味品|厨房常备调料|干货|米面粮油)/,remindDays=(k,rawCat,name='',rem='')=>k===HH?null:(k==='肉禽'||k==='水产'?1:((HYDRATED_RE.test(String(name||''))||HYDRATED_RE.test(String(rem||'')))?3:(isDryName(name)?null:(isFreshName(name)||reminders[k]?(reminders[k]??3):((PANTRY_CAT_RE.test(rawCat||'')||k==='调味品'||k==='主食'||k==='饮品零食')?null:(reminders[k]??3)))))),mapCat=c=>/^(?:肉禽|肉类)/.test(c)?'肉禽':/^水产/.test(c)?'水产'
:/^(?:蛋奶|豆制品|乳品)/.test(c)?'蛋奶豆品':/^(?:蔬菜|新鲜蔬菜|蔬果|菌菇)/.test(c)?'蔬菜菌菇'
:c==='水果'||c===HH?c:''
const photoKey=item=>item.photoRef||item.photo||''
function daysUntil(dateStr,today){if(!isValidIsoDate(dateStr)||!isValidIsoDate(today))return null
return(Date.parse(dateStr)-Date.parse(today))/86400000}
function daysStored(storedDate,today){const age=daysUntil(today,storedDate)
return age<0?null:age}
function storageAge(days){if(days===null)return'未记录放入日期'
if(days===0)return'今天放入'
if(days===1)return'昨天放入'
return`已存 ${days} 天`}
const fridgeArtRules=[[/^奶白菜$/,'bokchoy'],[/^鱼腥草$/,'lettuce'],[/^西瓜$/,'strawberry'],[/^南瓜$/,'pumpkin'],[/番茄|西红柿|圣女果/,'tomato'],[/小米辣|椒/,'pepper'],[/蛋/,'egg'],[/豆浆|炼乳|果汁|饮品|奶/,'milk'],[/豆腐|千张|百叶|豆干|香干|腐竹|豆皮|芝士|奶酪|黄油|魔芋/,'tofu'],[/口蘑|木耳|银耳|竹荪|菇|菌/,'mushroom'],[/青菜|小白菜|上海青|油菜|鸡毛菜|菜心|芥蓝|奶白菜|苋菜|豌豆尖|豆苗/,'bokchoy'],[/面条|挂面|拉面|乌冬|意面|粉丝|粉条|米线|河粉|米粉|饺子|水饺|馄饨|云吞|抄手|包子|馒头|花卷|吐司|面包|年糕|米饭|大米|小米|燕麦/,'noodle'],[/排骨|仔排|肋排|大骨|筒骨|棒骨|猪蹄|猪脚|羊排/,'ribs'],[/香肠|腊肠|火腿|烤肠|热狗|午餐肉|肉丸|丸子|贡丸/,'sausage'],[/牛肉|牛腩|牛腱|牛里脊|牛肋条|肥牛|牛柳|牛排|羊肉|羊腿/,'beef'],[/琵琶腿|鸡|鸭|鹅|鸽/,'chicken'],[/五花肉|里脊|梅花肉|前腿肉|后腿肉|肉丝|肉片|肉末|肉馅|瘦肉|培根|腊肉|咸肉|肥肠|猪/,'pork'],[/虾|蟹|蛤|花甲|扇贝|生蚝|牡蛎|蛏|鱿鱼|八爪鱼|墨鱼|鲍鱼|海鲜/,'shrimp'],[/鱼|鳗|鳝/,'fish'],[/土豆|马铃薯|洋芋|红薯|地瓜|紫薯|芋头|芋艿/,'potato'],[/胡萝卜|红萝卜/,'carrot'],[/藕/,'lotus_root'],[/萝卜|山药|冬瓜|茭白|笋/,'radish'],[/茄/,'eggplant'],[/西兰花|花菜|菜花/,'broccoli'],[/西葫芦|秋葵|豆角|四季豆|豇豆|荷兰豆|毛豆|豌豆|瓜/,'cucumber'],[/玉米|板栗|栗子/,'corn'],[/南瓜/,'pumpkin'],[/洋葱|红葱头/,'onion'],[/蒜苗|蒜苔|蒜薹|韭菜|韭黄|芹菜|西芹|香菜|芦笋|空心菜|葱/,'scallion'],[/蒜/,'garlic'],[/姜/,'ginger'],[/草莓|苹果|橙|橘|桔|柚|梨|桃|葡萄|提子|蓝莓|车厘子|西瓜|芒果|香蕉|柠檬|百香果|火龙果|牛油果|水果/,'strawberry'],[/菠菜/,'spinach'],[/生菜|油麦菜|苦菊|茼蒿/,'lettuce'],[/娃娃菜|黄芽白|白菜/,'baby_cabbage'],[/包菜|卷心菜|圆白菜|莲花白|甘蓝/,'cabbage'],[/面/,'noodle'],[/牛|羊/,'beef'],[/肉/,'pork']]
function fridgeIllustration(name){const clean=String(name||'').trim()
for(const[pattern,file]of fridgeArtRules){if(pattern.test(clean))return`/assets/fridge/${file}.jpg`}
return'/assets/fridge/cabbage.jpg'}
function fridgeMark(name){if(/牛奶|酸奶|豆浆|奶油|椰奶/.test(name))return'🥛'
if(/鸡蛋|鸭蛋|鹌鹑蛋/.test(name))return'🥚'
if(/番茄|西红柿/.test(name))return'🍅'
if(/豆腐|豆干|芝士|奶酪/.test(name))return'🧈'
if(/菇|菌|口蘑/.test(name))return'🍄'
if(/鸡|鸭/.test(name))return'🍗'
if(/猪|五花|排骨|牛|羊/.test(name))return'🥩'
if(/鱼|虾|蟹|鱿鱼|蛤|扇贝|生蚝/.test(name))return'🐟'
if(/菜|葱|蒜|芹|瓜|椒|茄|西兰花|菠菜|生菜|笋|菇/.test(name))return'🥬'
return'🥕'}
const eggOnlyRe=/^(?:土|草|柴|笨|鲜|生|熟|白|红|散养|走地|有机|无菌|可生食|初生|农家|盐|五香|糖心|水煮|白煮|溏心)?(?:鸡蛋|鸭蛋|鹅蛋|鹌鹑蛋|鸽子蛋|咸蛋|咸鸭蛋|皮蛋|松花蛋|变蛋|卤蛋|茶叶蛋|虎皮蛋|蛋液|全蛋|鸡蛋白|蛋白|蛋黄)$/
function fridgeCategory(item){const name=String(item.name||'').trim()
const rawCat=item.rawCategory||item.category||'',kind=review.describe(name).kind
if([kind,item.kind,item.category,item.rawCategory].includes(HH)||HOUSEHOLD_CHEM_RE.test(name))return HH
if(eggOnlyRe.test(name))return'蛋奶豆品'
const mapped=mapCat(rawCat)
if(mapped==='肉禽'||mapped==='水产')return mapped
const clean=name.replace(NON_MEAT_RE,'')
if(MEAT_NAME_RE.test(clean))return'肉禽'
if(/菇|菌|口蘑|鱼腥草|土豆/.test(name))return'蔬菜菌菇'
const safeKind=kind==='肉禽'&&clean!==name?'待分类':kind,rk=remindDays(safeKind,rawCat,name),rm=reminders[mapped]
return rm&&(!rk||rm<rk)?mapped:safeKind}
function keepFridgeCat(name,cat,derived=false){const c=String(cat||'').trim()
return Boolean(c&&(PANTRY_CAT_RE.test(c)||(!derived&&STRONG_CAT_RE.test(c))))}
const unsafeRemark=SPOILED_RE
function expiryText(date,left){if(left===null)return''
if(left<0)return`已过期 ${-left} 天`
if(!left)return'今天到期'
return left<=2?`剩 ${left} 天到期`:`保质期至 ${date.slice(5)} · 剩 ${left} 天`}
function isEdibleFridgeItem(item,today=currentWeek().todayKey){if(!item?.name||[item.rawStatus,item.status,item.freshness].includes(REV)||unsafeRemark.test(item.remark,today)||unsafeRemark.test(item.name,today)||isHydratedStale(item.name,item.remark,item.storedDate,today))return false
const kind=fridgeCategory(item)
if(kind===HH)return false
const left=daysUntil(item.expiryDate,today),age=daysStored(item.storedDate,today),ra=remindDays(kind,item.rawCategory||item.category,item.name,item.remark),staleByAge=age!==null&&ra!==null&&age>=ra+2,hyd=Boolean(HYDRATED_RE.test(String(item.name||''))||HYDRATED_RE.test(String(item.remark||'')))
if(left===null)return!staleByAge
if(left<0)return false
return item.expirySource==='calculated'||hyd?!staleByAge:true}
function inventoryDisplay(items,today){return items.map(item=>{const kind=fridgeCategory(item)
const age=daysStored(item.storedDate,today),remindAfter=remindDays(kind,item.rawCategory||item.category,item.name,item.remark),rawStatus=item.rawStatus??item.status??'',expiryDate=isValidIsoDate(item.expiryDate)?item.expiryDate:'',left=daysUntil(expiryDate,today),expiryLabel=expiryText(expiryDate,left),staleCalculated=isHydratedStale(item.name,item.remark,item.storedDate,today)||(item.expirySource==='calculated'&&age!==null&&remindAfter!==null&&age>=remindAfter+2),spoiled=unsafeRemark.test(item.remark,today)||unsafeRemark.test(item.name,today)||isHydratedStale(item.name,item.remark,item.storedDate,today)
let freshness
if(spoiled)freshness=REV
else if(left!==null){freshness=left<0||staleCalculated||kind===HH||rawStatus===REV?REV:left<=2?'priority':'fresh'}else freshness=age===null?'unknown':remindAfter!==null&&age>=remindAfter+2?REV:remindAfter!==null&&age>=remindAfter?'priority':'fresh'
const ageText=storageAge(age),shelfLabel=remindAfter
?(age===0?`${remindAfter}天提醒`:`${remindAfter}天提醒 · ${ageText}`)
:ageText,status=rawStatus===REV?REV:freshness
return{...item,quantity:item.amount?`${item.amount}${item.unit}`:'',remark:scrubRem(item.remark,status===REV||spoiled,today),category:kind==='待分类'?'其他食材':kind,rawCategory:typeof item.rawCategory==='string'?item.rawCategory:(typeof item.category==='string'?item.category:''),mark:fridgeMark(item.name||''),art:fridgeIllustration(item.name||''),age,ageLabel:ageText,expiryDate,expiryLabel,shelfLabel:expiryLabel||shelfLabel,rawStatus,freshness,status}}).sort((a,b)=>{const order={priority:0,review:1,fresh:2,unknown:3}
return order[a.status]-order[b.status]||(b.age??-1)-(a.age??-1)})}
const QN='(?:\\d+(?:[.．]\\d+)?(?:\\s*[/／]\\s*\\d+)?|[零〇一二两三四五六七八九十百]+|半)',QM=`(?:约\\s*)?${QN}(?:\\s*[-–—~～至到]\\s*${QN})?`,Q_HEAD=new RegExp(`^${QM}\\s*(?:${QU_PAT})(?![a-z])`,'i'),Q_PURE=new RegExp(`^${QM}(?:\\s*(?:${QU_PAT}))?\\s*$`,'i'),Q_TAIL=new RegExp(`${QM}\\s*(?:${QU_PAT})\\s*$`,'i'),U_PURE=new RegExp(`^(?:${QU_PAT})$`,'i'),U_HEAD=new RegExp(`^(?:${QU_PAT})(?![a-z])`,'i'),N_HEAD=new RegExp(`^${QM}(?:\\s|$)`,'i'),isFoodPart=s=>Boolean(s&&!Q_PURE.test(s)&&!U_PURE.test(s)&&(analyzeText(s,81).length>=1||(/^[\u3400-\u9fffA-Za-z0-9·\s-]+$/.test(s)&&/[\u3400-\u9fff]/.test(s)&&s.length<=20)))
const splitConj=part=>{const out=[],q=[part]
while(q.length){const cur=q.shift().trim()
if(!cur)continue
const re=/\s*[和及与]\s*/g
let m,at=-1,len=0
while((m=re.exec(cur))){const tail=cur.slice(m.index).trimStart()
if(tail[0]==='和'&&((cur.slice(0,m.index).endsWith('调')&&/^和油/.test(tail))||/^和牛(?!奶|乳)/.test(tail)))continue
const l=cur.slice(0,m.index).trim(),r=cur.slice(m.index+m[0].length).trim()
if(l&&r&&!Q_PURE.test(l)&&!Q_PURE.test(r)&&!U_PURE.test(l)&&!U_PURE.test(r)&&isFoodPart(l)&&isFoodPart(r)){at=m.index;len=m[0].length;break}}
if(at>=0){q.unshift(cur.slice(at+len));q.unshift(cur.slice(0,at))}else out.push(cur)}
return out}
function splitFridgeSubParts(part){const out=[],queue=[part]
while(queue.length){const cur=queue.shift().trim()
if(!cur)continue
if(SPOILED_RE.test(cur)&&!stripSpoiledText(cur)){out.push(cur);continue}
let splitAt=-1,sepLen=0
const re=/\s+/g
let m
while((m=re.exec(cur))){const left=cur.slice(0,m.index).trim(),right=cur.slice(m.index+m[0].length).trim()
if(!left||!right||Q_PURE.test(left)||Q_PURE.test(right)||U_PURE.test(left)||U_PURE.test(right))continue
if(/^(?:倒数\s*)?第$/.test(left)&&/^[一二两三四五六七八九十\d]/.test(right))continue
if(/^(?:倒数\s*)?第\s*[一二两三四五六七八九十\d]+$/.test(left)&&/^[个样种盒袋瓶份件项]/.test(right))continue
if(HOUSEHOLD_CHEM_RE.test(cur)&&!Q_TAIL.test(left)&&!HOUSEHOLD_CHEM_RE.test(right))continue
if(/(?:到期|超期|过期)(?:已经|已|都|了){0,2}(?:\s*(?:快|将近|近|约|大约|差不多|超过|超|多达|足足|整整))?$/.test(left)&&/^(?:(?:快|将近|近|约|大约|差不多|超过|超|多达|足足|整整)\s*)?[一二两三四五六七八九十半几\d]+\s*(?:天|日|周|星期|礼拜|个月|月|年|小时)/.test(right))continue
if(/(?:到期|超期|过期)(?:已经|已|都|了){0,2}\s*(?:(?:快|将近|近|约|大约|差不多|超过|超|多达|足足|整整)\s*)?[一二两三四五六七八九十半几\d]+$/.test(left)&&/^(?:天|日|周|星期|礼拜|个月|月|年|小时)/.test(right))continue
if((/(?:\d|[零〇一二两三四五六七八九十百半])$/.test(left)&&U_HEAD.test(right))||((Q_HEAD.test(right)||N_HEAD.test(right))&&!Q_TAIL.test(left)&&!Q_HEAD.test(left)))continue
if(isFoodPart(left)&&isFoodPart(right)&&(analyzeText(left,81).length>=1||analyzeText(right,81).length>=1||(/^[\u3400-\u9fff]/.test(left)&&/^[\u3400-\u9fff]/.test(right)))){splitAt=m.index;sepLen=m[0].length;break}}
if(splitAt>=0){queue.unshift(cur.slice(splitAt+sepLen));queue.unshift(cur.slice(0,splitAt))}else out.push(cur)}
return out}
const stripSpoiledText=(s,today)=>{let b=String(s||'').replace(/[（(][^）)]*[）)]/g,m=>SPOILED_RE.test(m,today)?'':m).trim()
if(SPOILED_RE.test(b,today))b=maskSpoiled(b,today).replace(/(?:但是?|不过|可是|然而|却|只是)?(?:到底|究竟)?(?:(?:还能不能|能不能|可不可以|还可不可以|行不行|要不要|是否能|是否可)(?:继续|直接|拿来|用来)?(?:喝|吃|食用|饮用|用)?|(?:还能|还可以|可以|能)(?:继续|直接|拿来|用来)?(?:喝|吃|食用|饮用|用))(?:吗|么|呢)?$/,'').replace(new RegExp(SPOILED_CORE_RE.source,'g'),'').replace(/\s*(?:快|将近|近|约|大约|差不多|超过|超|多达|足足|整整)?\s*[一二两三四五六七八九十半几\d]+\s*(?:天|日|周|星期|礼拜|个月|月|年|小时)(?:前|后|多|了)?/g,'').replace(/^(?:(?:倒数)?\s*第\s*[一二两三四五六七八九十\d]+\s*[个样种盒袋瓶份件项]?|二者|两者|双方|两[样者个种袋盒瓶份件]|三[样个种袋盒瓶份件]|几[样个种]|这些|它们|以上|前者|后者|前一个|后一个|头一个|最后一个|都是|全是|均是|也是|就是|全都|全部|统统|一并|已于|于|在|均|都|已经|已|快|将近|近|约|大约|差不多|超过|超|也|还|全|是|为|这|那|的|了|啦|呢|啊|，|,|\s)+|(?:已经|已|快|均|都|也|还|全|的|了|啦|呢|啊|，|,|\s)+$/g,'').trim()
return b}
const parseOrd=s=>{const m=/(倒数)?\s*第\s*([一二两三四五六七八九十\d]+)\s*[个样种盒袋瓶份件项]?/.exec(s);if(!m)return null;const n=/^\d+$/.test(m[2])?Number(m[2]):'一二三四五六七八九十'.indexOf(m[2])+1||(m[2]==='两'?2:0);return n>=1?{n,rev:Boolean(m[1])}:null}
function readFridgeText(text,limit=80){const out=[]
const todayIso=cnTodayIso()
const applyCalAt=(idx,iso,phrase)=>{if(idx>=0&&idx<out.length){const prev=out[idx];out[idx]={...prev,expiryDate:iso,expirySource:'manual',remark:prev.remark?`${phrase}；${prev.remark}`.slice(0,200):phrase,...(iso<todayIso?{status:REV}:{})}}}
const markAt=idx=>{if(idx>=0&&idx<out.length)out[idx]={...out[idx],status:REV,remark:EXP_NOTE}}
const pickRefIdxs=sub=>{if(!out.length)return[];const ord=parseOrd(sub);if(ord){const i=ord.rev?out.length-ord.n:ord.n-1;return i>=0&&i<out.length?[i]:[]}if(/前者|前一个|前一项|头一个/.test(sub))return[0];const s=/均|都|全(?![脂麦面])|统统|一并|二者|两者|双方|两样|两[个种盒袋瓶]/.test(sub)?0:out.length-1;return Array.from({length:out.length-Math.max(0,s)},(_,k)=>Math.max(0,s)+k)}
const handleBareSp=sub=>{for(const i of pickRefIdxs(sub))markAt(i)}
let carrySp=false,pendCal=null
const rawParts=[]
for(const raw of text.split(/[\n\r,，、；;|＋+。！!？?]+/)){let rest=raw.trim()
while(rest){const hit=findCalExpInText(rest,todayIso)
if(!hit){rawParts.push(rest);break}
const pre=rest.slice(0,hit.index).trim(),aft=rest.slice(hit.end).trim(),conjPre=/(?:以及|还有|[和及与])$/.exec(pre)
if(conjPre&&aft&&!CAL_REF_ONLY_RE.test(aft)){const head=pre.slice(0,conjPre.index).trim();if(head)rawParts.push(head);rawParts.push({cal:hit,raw:hit.phrase,fwd:true});rest=aft.replace(/^的\s*/,'')}
else if(pre&&!CAL_REF_ONLY_RE.test(pre)){rawParts.push(pre);rawParts.push({cal:hit,raw:hit.phrase});rest=aft.replace(/^的\s*/,'')}
else if(aft&&!CAL_REF_ONLY_RE.test(aft)){rawParts.push({cal:hit,raw:hit.phrase,fwd:true});rest=aft.replace(/^的\s*/,'')}
else{rawParts.push({cal:hit,raw:rest});break}}}
for(const entry of rawParts){if(!entry)continue
if(typeof entry==='object'&&entry.cal){if(entry.fwd){pendCal=entry.cal}else{for(const i of pickRefIdxs(entry.raw))applyCalAt(i,entry.cal.iso,entry.cal.phrase)}continue}
const part=entry,calIso=extractPureCalExp(part,todayIso)
if(calIso){for(const i of pickRefIdxs(part))applyCalAt(i,calIso,part);continue}
if(SPOILED_RE.test(part,todayIso)){const spBase=stripSpoiledText(part,todayIso);if(!spBase||isBadRem(part)||isBadRem(spBase)||/^(?:但是?|不过|可是|然而|却|只是)?(?:还能|还可以|能不能|可不可以|可以|能|行不行|要不要|是否能|是否可)?(?:继续|直接|拿来|用来)?(?:喝|吃|食用|饮用|用)(?:吗|么|呢)?$/.test(spBase)){if(out.length)handleBareSp(part);else carrySp=true;continue}}
if(isBadRem(part)&&!Q_HEAD.test(part)&&!Q_TAIL.test(part))continue
for(const grp of splitConj(part)){if(SPOILED_RE.test(grp,todayIso)&&!stripSpoiledText(grp,todayIso)){if(out.length)handleBareSp(grp);else carrySp=true;continue}
const subs=splitFridgeSubParts(grp)
let pendingSp=carrySp
carrySp=false
for(let si=0;si<subs.length;si++){const sub=subs[si]
const sp=SPOILED_RE.test(sub,todayIso)
let base=sub
if(sp){base=stripSpoiledText(sub,todayIso)
if(!base){if(si===0&&subs.length>1){pendingSp=true;continue}
if(out.length)handleBareSp(sub)
else pendingSp=true
continue}}
const parsed=analyzeText(base,81),rows=(parsed.some(i=>i.amount)||/适量|少许|放入|加入/.test(base)&&parsed.length)?parsed:(Array.from(base).length<=30?[{name:base}]:parsed),flagged=sp||pendingSp,cal=pendCal
pendingSp=false;pendCal=null
for(const it of normalizeIngredients(rows,81)){if(out.length>=limit)break
const row=flagged?{...it,status:REV,remark:EXP_NOTE}:it
out.push(cal?{...row,expiryDate:cal.iso,expirySource:'manual',remark:row.remark?`${cal.phrase}；${row.remark}`.slice(0,200):cal.phrase,...(cal.iso<todayIso?{status:REV}:{})}:row)}
if(sp&&base&&/均|都|全(?![脂麦面])|统统|一并|二者|两者|双方|两[样者个种盒袋瓶]/.test(sub))handleBareSp(sub)}}}
return out}
function syncStock(page){page.skippedIngredients||=new Set()
if(page.syncShoppingView)page.syncShoppingView()
else page.applyDishes(page.activeMenuDishes())}
const similarFoods=[['番茄','苹果','彩椒'],['黄瓜','丝瓜','西葫芦'],['西兰花','菜花'],['柠檬','橙子','青柠'],['土豆','红薯','芋头'],['生菜','青菜','菠菜']],fridgeDraft={fridgeText:'',fridgeExpiryDate:'',fridgeCandidates:[],fridgeRemark:'',fridgePhoto:'',fridgePhotoRef:'',editingFridgeName:'',fridgeMessage:''},fridgeData={...fridgeDraft,fridgeItems:[],fridgePresets:quickFoods,fridgeStoredDate:'',fridgeDateLabel:'今天放入',fridgeBusy:false,offerStock:false,fridgeStatus:'ready'}
const fridgeControls={localFoodAlternatives(name){const group=similarFoods.find(names=>names.includes(name))
return group?group.filter(other=>other!==name):[]},usesCloudFridge(){return D(this).signedIn&&(D(this).cloudReady||Boolean(D(this).room))},canEditFridge(removing=false){if(!removing&&FS(this)?.removing?.size){toast('正在移除食材，请稍候')
return false}
const{fridgeStatus,fridgeBusy,accountBusy}=this.data
return this.canEditActiveMenu()&&fridgeStatus==='ready'&&!fridgeBusy&&!accountBusy&&!D(this).saving},resetFridge(snapshot,opts={}){if(D(this).editorTarget==='fridge')this.releaseCapture()
this.householdNames=this.pendingReviewNames=this.pendingDetectedMeta=null
this.fridgeScope={}
this.fridgeCommit=null
this.fridgeRead=this.fridgeWrite=this.editBase=null
const online=this.usesCloudFridge()
this.fridgeRevision=online?null:0
this.fridgePollFailures=0
this.fridgeSyncedAt=0
const draftReset={offerStock:false,...fridgeDraft,fridgeBusy:false,...(D(this).editorTarget==='fridge'?{editor:false,processingPhoto:false}:{})},snapRev=snapshot&&typeof snapshot.revision==='string'&&/^\d+$/.test(snapshot.revision)
?Number(snapshot.revision):snapshot?.revision
if(online&&snapshot&&isArr(snapshot.items)&&isInt(snapRev)){this.applyFridgeSnapshot(snapshot,{...opts,extraPatch:draftReset})
return}
sd(this,{...this.fridgeDateData(D(this).todayKey,online?[]:this.local.fridgeItems,D(this).todayKey),fridgeStatus:online?'loading':'ready',...draftReset})
if(online&&snapshot)this.applyFridgeSnapshot(snapshot,opts)
else if(online)this.refreshFridge()},async refreshFridge(force){const editing=()=>D(this).editor&&force!==true
if(editing()||D(this).roomOffline||!FS(this)||!this.usesCloudFridge()||this.fridgeRead||this.fridgeWrite||D(this).accountBusy)return
const request={}
this.fridgeRead=request
const{room,fridgeStatus}=this.data
if(fridgeStatus==='error')sd(this,{fridgeStatus:'loading'})
const seed=!room&&!this.local.fridgeCloudMigrated&&this.local.fridgeItems?.length
?this.local.fridgeItems:undefined
const shortCircuit=!seed&&fridgeStatus==='ready'&&!D(this).roomOffline&&isInt(this.fridgeRevision)
try{const snapshot=await rooms.getFridge({...(room?{code:room.code}:{}),...(seed?{seed}:{}),...(shortCircuit?{knownRevision:this.fridgeRevision}:{})})
if(this.fridgeRead!==request||editing())return
if(seed)this.saveLocal({fridgeCloudMigrated:true})
if(shortCircuit&&snapshot?.unchanged===true){this.fridgePollFailures=0
this.fridgeSyncedAt=Date.now()
return}
this.applyFridgeSnapshot(snapshot)}catch(error){if(this.fridgeRead!==request||editing())return
if(force===true&&room&&this.isTerminalRoomError?.(error.code)){if(D(this).room?.code===room.code)this.roomFailure?.(room.code,error)
return}
if(room&&fridgeStatus==='ready'&&this.fridgeRevision!=null&&!this.isTerminalRoomError(error.code)){this.fridgePollFailures=(this.fridgePollFailures||0)+1
if(this.fridgePollFailures<3)return}
sd(this,{fridgeStatus:'error'})}finally{if(this.fridgeRead===request)this.fridgeRead=null}},applyFridgeSnapshot({items,revision},{skipSync=false,extraPatch=null}={}){if(typeof revision==='string'&&/^\d+$/.test(revision))revision=Number(revision)
if(!isArr(items)||!Number.isSafeInteger(revision)||revision<0){throw new Error('冰箱数据尚未同步，请稍后重试。')}
if(revision<this.fridgeRevision)return
this.fridgePollFailures=0
this.fridgeSyncedAt=Date.now()
if(revision===this.fridgeRevision&&D(this).fridgeStatus==='ready')return
this.fridgeRevision=revision
const room=this.fullRoom?.()||D(this).room,offerStock=Boolean(room?.owned&&room.accountMenu&&!revision&&!items.length&&shared.source(this,room).length),view=this.fridgeDateData(D(this).todayKey,items,extraPatch?D(this).todayKey:D(this).fridgeStoredDate)
sd(this,{...(extraPatch||{}),...(D(this).editor&&!extraPatch?.editor?{fridgeItems:view.fridgeItems}:view),offerStock,fridgeStatus:'ready'})
if(room)shared.cache(this,room,{items,revision})
if(!skipSync){syncStock(this)
this.loadShoppingOffers()}},async importPersonalStock(){const{room,offerStock,roomBusy}=this.data
if(!offerStock||roomBusy||!room?.owned||!this.canEditFridge())return
const scope=FS(this)
this.fridgeRead=null
this.fridgeWrite=scope
sd(this,{fridgeBusy:true,roomBusy:true,fridgeMessage:''})
try{const stock=await shared.initialize(room,shared.source(this,room))
if(scope===FS(this)&&stock)this.applyFridgeSnapshot(stock)}catch(error){if(scope===FS(this))sd(this,{fridgeMessage:error.message||'未能复制，请重试。'})}finally{this.fridgeWrite=null
sd(this,{fridgeBusy:false,roomBusy:false})
this.finishView?.()}},fridgeDateData(today,items=D(this).fridgeItems,selected=D(this).fridgeStoredDate){const keepDate=selected!==D(this).todayKey&&daysStored(selected,today)!==null
const fridgeStoredDate=keepDate?selected:today,scope=FS(this),view=this.fridgePhotoView={},rows=inventoryDisplay(isArr(items)?items.filter(i=>!scope?.removing?.has(i.name)):[],today)
if(scope?.stock||scope?.examples||scope?.packageNames){const names=new Set(rows.map(row=>row.name))
scope.packageNames?.forEach(({name},key)=>{if(!names.has(name))scope.packageNames.delete(key)})
if(scope.examples)scope.examples=scope.examples.filter(row=>names.has(row.name))
if(scope.stock)scope.stock=scope.stock.filter(row=>names.has(row.name))}
const isCurrent=()=>!this.unloaded&&scope===FS(this)&&view===this.fridgePhotoView
const fridgeItems=mediaSync.hydratePhotoItems(rows.map(({photo,photoRef,...item})=>{const ref=photoRef||photo
return ref&&!mediaSync.isDefaultIconRef(ref)&&!ref.startsWith('/assets/')?{...item,photo:ref}:item}),fridgeItems=>{if(isCurrent()&&D(this).fridgeStatus==='ready'){sd(this,{fridgeItems})}},isCurrent)
return{fridgeItems,fridgeStoredDate,fridgeDateLabel:this.fridgeDateLabel(fridgeStoredDate,today)}},fridgeDateLabel(date,today){const age=daysStored(date,today)
if(age===0||age===1)return storageAge(age)
const[,month,day]=date.split('-')
return`${Number(month)}月${Number(day)}日放入`},pickFridgeDate(event){const date=event.detail.value
const{todayKey}=this.data
if(!this.canEditFridge()||daysStored(date,todayKey)===null)return
sd(this,{fridgeStoredDate:date,fridgeDateLabel:this.fridgeDateLabel(date,todayKey)})},pickFridgeExpiry(event){sd(this,{fridgeExpiryDate:event.detail.value||''})},clearFridgeExpiry(){sd(this,{fridgeExpiryDate:''})},fridgePlanItems(refDay){const day=refDay&&D(this).todayKey&&refDay>D(this).todayKey?refDay:D(this).todayKey
return(D(this).fridgeItems||[]).filter(item=>isEdibleFridgeItem(item,day))},fridgePlanInputs(refDay){const day=refDay&&D(this).todayKey&&refDay>D(this).todayKey?refDay:D(this).todayKey
const food=this.fridgePlanItems(day)
return{fridgeNames:food.map(item=>item.name),priorityFridgeNames:food.filter(item=>item.status==='priority'||item.freshness==='priority'||(daysUntil(item.expiryDate,day)!==null&&daysUntil(item.expiryDate,day)<=2)).map(item=>item.name)}},editFridgeText(event){const val=event.detail.value
const meta=CD(this)||this.pendingDetectedMeta
if(meta)Object.assign(meta,syncTypedTokens(meta,val,meta.cropGen||0,readFridgeText,event.detail?.cursor))
sd(this,{fridgeText:val,fridgeMessage:''})},editFridgeRemark(event){sd(this,{fridgeRemark:event.detail.value,fridgeMessage:''})},editFridgeItem(event){if(!this.requireMenuEditor()||!this.canEditFridge())return
const item=D(this).fridgeItems.find(item=>item.name===ds(event).name)
if(!item)return
const{todayKey}=this.data,fridgeStoredDate=item.storedDate||todayKey
this.editRevision=this.fridgeRevision
const ref=photoKey(item)
this.editBase={...item,storedDate:fridgeStoredDate,photo:ref}
const fridgePhotoRef=mediaSync.isDefaultIconRef(ref)||ref.startsWith('/assets/')?'':ref
this.releaseCapture()
this.householdNames=this.pendingReviewNames=this.pendingDetectedMeta=null
sd(this,{...fridgeDraft,editor:true,editorTarget:'fridge',editorMode:'text',editingFridgeName:item.name,fridgeText:item.name+(item.quantity?' '+item.quantity:''),fridgeRemark:item.remark||'',fridgeStoredDate,fridgeDateLabel:this.fridgeDateLabel(fridgeStoredDate,todayKey),fridgeExpiryDate:item.expiryDate||'',fridgePhoto:fridgePhotoRef?item.photo:'',fridgePhotoRef,fridgeMessage:''})},async saveEditedFridgeItem(){const{editingFridgeName,fridgeText,fridgePhoto,fridgePhotoRef,fridgeRemark,fridgeStoredDate,fridgeExpiryDate,todayKey}=this.data
const origRaw=fridgeText.trim()
if(!origRaw||/[\n,，、;；]/.test(origRaw))return sd(this,{fridgeMessage:BAD_ITEM_MSG})
const textSpoiled=SPOILED_RE.test(origRaw,todayKey),inlineCal=findCalExpInText(origRaw,todayKey),raw=textSpoiled?(stripSpoiledText(origRaw,todayKey)||origRaw):origRaw
let name,amount,unit,parsedExpiry=inlineCal?.iso||'',parsedStatus=''
const baseQty=this.editBase?.name===editingFridgeName?(this.editBase.quantity||''):'',baseRaw=baseQty?`${editingFridgeName} ${baseQty}`:editingFridgeName,toHalf=s=>s.replace(/[０-９]/g,c=>String.fromCharCode(c.charCodeAt(0)-0xfee0)).replace(/[／]/g,'/').replace(/[．]/g,'.'),badQty=/\/\s*0+(?:\.0+)?(?:\D|$)|\/\s*\d+\s*市?斤\s*(?:半|[\d一二两三四五六七八九]+\s*两)/
const parseQty=rest=>{const norm=toHalf(rest)
if(badQty.test(norm))return null
const rows=analyzeText(`食材 ${norm}`,2)
if(rows.length===1&&rows[0].name==='食材'&&(rows[0].amount!=null||!rows[0].unit)&&!/[\d/]/.test(rows[0].unit||''))return rows[0]
const m=/^(?:约\s*)?(\d+(?:\.\d+)?(?:\s*\/\s*\d+)?|[零〇一二两三四五六七八九十百]+|半)\s*([^\s\d/.,，、;；]*)$/.exec(norm)
const n=m?numericAmount(m[1]):null
return n&&m[2].length<=16?{amount:n,unit:m[2]}:null}
const suffix=raw.startsWith(editingFridgeName)?raw.slice(editingFridgeName.length):'',cnQty=/^(?:约\s*)?(?:半|[零〇一二两三四五六七八九十百]+)\s*(?:市?斤(?:半|[\d一二两三四五六七八九]+两)?|千克|公斤|毫升|公升|[克两份个枚只条根把棵颗瓣朵粒段片块节张袋包盒瓶罐碗杯撮勺匙排支串听桶箱卷盘碟])$/,qtySuffix=Boolean(suffix)&&!hasCalExpPhrase(suffix)&&(/^\s|[0-9０-９/／.．½¼¾⅓⅔⅛⅜⅝⅞]|[壹贰叁肆伍陆柒捌玖拾佰]/.test(suffix)||cnQty.test(toHalf(suffix))),suffixQty=qtySuffix?parseQty(suffix.trim()):null
if(raw===baseRaw){name=editingFridgeName
amount=baseQty?(this.editBase.amount||null):null
unit=baseQty?(this.editBase.unit||''):''}else if(raw===editingFridgeName){name=editingFridgeName
amount=null
unit=''}else if(suffixQty){;({amount,unit}=suffixQty)
name=editingFridgeName}else if(qtySuffix){return sd(this,{fridgeMessage:BAD_ITEM_MSG})}else{const normRaw=toHalf(raw)
if(badQty.test(normRaw))return sd(this,{fridgeMessage:BAD_ITEM_MSG})
const rows=readFridgeText(normRaw)
const plain=/^([^\n,，、;；]+)\s+(\d+(?:\.\d+)?)\s*([^\s\d/.,，、;；]*)$/.exec(normRaw)
if(rows.length!==1||Number(plain?.[2])>1000000||plain?.[3].length>16){return sd(this,{fridgeMessage:BAD_ITEM_MSG})};({name,amount,unit}=!rows[0].amount&&plain
?{name:plain[1],amount:Number(plain[2]),unit:plain[3]}:rows[0])
if(rows[0].expiryDate)parsedExpiry=rows[0].expiryDate
if(rows[0].status===REV)parsedStatus=REV}
this.stopPhotoScan()
const scope=FS(this),photo=CD(this)?fridgePhotoRef||await this.prepareFridgePhoto(fridgePhoto):undefined
if(photo===null||scope!==FS(this))return false
const baseExpiry=this.editBase?.expiryDate||'',pickerChg=fridgeExpiryDate!==baseExpiry,expConflict=Boolean(pickerChg&&fridgeExpiryDate&&parsedExpiry&&fridgeExpiryDate!==parsedExpiry),effExpiry=parsedExpiry?(pickerChg&&fridgeExpiryDate&&fridgeExpiryDate<parsedExpiry?fridgeExpiryDate:parsedExpiry):fridgeExpiryDate,expiryChanged=effExpiry!==baseExpiry,flagRev=textSpoiled||parsedStatus===REV||expConflict||Boolean(effExpiry&&effExpiry<todayKey),editRem=textSpoiled?keepSpoiledRemark(EXP_NOTE,fridgeRemark.trim(),REV,todayKey):fridgeRemark.trim()
return this.changeFridge({updated:{originalName:editingFridgeName,item:{name,amount:amount||null,unit,storedDate:fridgeStoredDate,remark:editRem,...(flagRev?{status:REV}:{}),...(expiryChanged?{expiryDate:effExpiry,...(effExpiry?{expirySource:'manual'}:{})}:{}),...this.editedPhotoFields(photo)}}})},async prepareFridgePhoto(photo){if(!photo||mediaSync.isMediaRef(photo))return photo||''
const scope=FS(this),draft=CD(this)
sd(this,{fridgeBusy:true,fridgeMessage:''})
try{photo=await this.saveCapturePhoto(photo)
return scope===FS(this)&&CD(this)===draft?photo:null}catch(error){if(scope===FS(this)&&CD(this)===draft)sd(this,{fridgeMessage:error.message||'无法保存照片，请重试。'})
return null}finally{if(scope===FS(this))sd(this,{fridgeBusy:false})}},async addFridgeItems(added,photo='',remark='',opts={}){if(!this.requireMenuEditor()||!this.canEditFridge()||this.fridgeWrite)return false
if(added.length>80||readFridgeText(D(this).fridgeText||'',81).length>80){sd(this,{fridgeMessage:'一次最多放入 80 项，请分批录入。'})
return false}
this.stopPhotoScan()
const scope=FS(this),{fridgeStoredDate:storedDate,fridgeExpiryDate}=this.data
if(photo){photo=await this.prepareFridgePhoto(photo)
if(photo===null||scope!==FS(this))return false}
const cleanRemark=String(remark||'').trim().slice(0,200)
return this.changeFridge({...(opts?.fromScan===true?{fromScan:true}:{}),added:added.map(item=>{const{name,amount,unit,remark:itemRemark}=item
const note=itemRemark&&cleanRemark&&itemRemark!==cleanRemark?keepSpoiledRemark(itemRemark,cleanRemark,item.status):String(itemRemark||cleanRemark||'').trim().slice(0,200)
return{name,amount,unit,storedDate,...(keepFridgeCat(name,item.category,item.derivedCat)||(STRONG_CAT_RE.test(String(item.category||'').trim())&&[...(D(this).fridgeItems||[]),...(this.local?.fridgeItems||[])].some(f=>f.name===name&&catConflict(f.rawCategory||f.category,item.category,item.status)))?{category:item.category}:{}),...(isValidIsoDate(fridgeExpiryDate)?{expiryDate:fridgeExpiryDate}:{}),...mergeFridgeSafety(item),...(item.fromScan===true?{fromScan:true}:{}),...(item.freshBatch===true?{freshBatch:true}:{}),...(photo?{photo}:{}),...(note?{remark:note}:{})}})})},removeFridgeItem(event){const ownedPending=this.ownedRoomPending?.()
if(ownedPending){toast(ownedPending);return}
if(!this.requireMenuEditor()||!this.canEditFridge(true))return
const removed=ds(event).name,scope=this.fridgeScope||={},rows=D(this).fridgeItems,index=rows.findIndex(i=>i.name===removed)
if(index<0)return
const pending=scope.removing||=new Map(),cloud=this.usesCloudFridge(),targetRoomCode=D(this).room?.code,epoch=getSessionEpoch(),target={item:rows[index],baseRevision:this.fridgeRevision}
pending.set(removed,target)
this.fridgePhotoView=null
sd(this,{fridgeItems:rows.filter(i=>i.name!==removed)})
syncStock(this)
const previous=scope.tail
const run=async()=>{if(previous)await previous
if(pending.get(removed)!==target||getSessionEpoch()!==epoch)return false
const revision=scope.deleteRevision??target.baseRevision??0
let ok=false
if(scope===FS(this)&&D(this).room?.code===targetRoomCode){ok=await this.changeFridge({removed},revision)
if(ok&&!cloud)scope.deleteRevision=this.fridgeRevision}else if(cloud){try{const snapshot=await rooms.changeFridge({removed,expectedRevision:revision,...(targetRoomCode?{code:targetRoomCode}:{})})
scope.deleteRevision=snapshot.revision
ok=true}catch(error){if(error.code==='FRIDGE_CONFLICT')pending.clear()}}
const rollback=pending.delete(removed)
if(scope===FS(this)&&D(this).room?.code===targetRoomCode&&!ok){if(rollback){const fridgeItems=D(this).fridgeItems.slice()
if(!fridgeItems.some(i=>i.name===removed))fridgeItems.splice(Math.min(index,fridgeItems.length),0,rows[index])
sd(this,{fridgeItems})
syncStock(this)}
toast(D(this).fridgeMessage||'移除失败，请重试')}else if(!ok&&this.active&&epoch===getSessionEpoch()){toast('原冰箱移除失败，请返回核对')}
if(!pending.size)scope.tail=scope.deleteRevision=null
return ok}
return scope.tail=run()},async changeFridge(change,revision,retry=true){if(!this.requireMenuEditor()||!this.canEditFridge(!!change.removed)||this.fridgeWrite)return false
const intent=change
if(change.updated){const{originalName,item}=change.updated
const live=D(this).fridgeItems.find(i=>i.name===originalName),base=this.editBase
if(!live)return sd(this,{fridgeMessage:'食材已移除，请关闭后核对。'})
const isScanU=change.fromScan===true||change.updated.fromScan===true||item.fromScan===true,itemEff=isScanU?{...item,fromScan:true}:item,liveCategory=live.rawCategory!==undefined?live.rawCategory:live.category,category=itemEff.category||liveCategory||'',merged={...itemEff,...(category?{category}:{}),...mergeFridgeSafety(live,itemEff,!isScanU)}
if(base&&base.name===originalName){const value=(row,key)=>key==='photo'?photoKey(row)
:row[key]??(key==='storedDate'?base.storedDate:key==='amount'?null:'')
for(const keys of[['amount','unit'],['remark'],['storedDate'],['expiryDate'],['photo']]){if(keys[0]==='expiryDate'&&itemEff.expiryDate===undefined)continue
const same=(a,b)=>keys.every(k=>value(a,k)===value(b,k))
if(keys[0]==='photo'&&(itemEff.photo==null||same(base,itemEff)))delete merged.photo
else if(same(base,itemEff))keys.forEach(k=>{merged[k]=value(live,k)})
else if(!same(base,live)&&!same(live,itemEff)){sd(this,{fridgeMessage:'同一字段已被修改，请关闭后重新核对。'})
return false}}}
if(itemEff.expiryDate===undefined&&this.usesCloudFridge()){delete merged.expiryDate
delete merged.expirySource}
change={...(isScanU?{fromScan:true}:{}),updated:{originalName,item:merged}}}
if(!this.usesCloudFridge()){const ownedPending=this.ownedRoomPending?.()
if(ownedPending){sd(this,{fridgeMessage:ownedPending})
return false}
let fridgeItems
try{fridgeItems=rooms.applyFridgeChange(this.local.fridgeItems||[],change)}catch(error){sd(this,{fridgeMessage:error.message})
return false}
if(!this.saveLocal({fridgeItems}))return false
this.fridgeRevision=(this.fridgeRevision||0)+1
if(change.removed){if(D(this).fridgeMessage)sd(this,{fridgeMessage:''})
return true}
sd(this,{...this.fridgeDateData(D(this).todayKey,fridgeItems),fridgeMessage:''})
syncStock(this)
return true}
const scope=FS(this),room=D(this).room
this.fridgeRead=null
this.fridgeWrite=scope
sd(this,{fridgeBusy:!change.removed,fridgeMessage:''})
const expectedRevision=revision??(change.updated?this.editRevision:null)??this.fridgeRevision??0
let conflict
try{const snapshot=await rooms.changeFridge({...change,expectedRevision,...(room?{code:room.code}:{})})
if(change.removed)scope.deleteRevision=snapshot.revision
if(FS(this)!==scope)return!!change.removed
this.applyFridgeSnapshot(snapshot)
return true}catch(error){conflict=error.code==='FRIDGE_CONFLICT'
if(conflict&&change.removed&&FS(this)!==scope)scope.removing?.clear()
if(room&&this.isTerminalRoomError?.(error.code)){if(FS(this)===scope&&D(this).room?.code===room.code)this.roomFailure(room.code,error)}else if(FS(this)===scope){sd(this,{fridgeMessage:conflict?'库存已变化，请核对后重试。':error.message||'冰箱暂时无法保存，请重试。'})}}finally{if(this.fridgeWrite===scope)this.fridgeWrite=null
if(FS(this)===scope)sd(this,{fridgeBusy:false})}
if(conflict&&FS(this)===scope){if(change.removed){const rows=[...scope.removing.values()].map(t=>t.item)
scope.removing.clear()
sd(this,{fridgeItems:[...D(this).fridgeItems,...rows]})
syncStock(this)}
sd(this,{fridgeBusy:true})
await this.refreshFridge(true)
if(scope!==FS(this))return false
sd(this,{fridgeBusy:false})
if(change.updated&&this.fridgeRevision>expectedRevision&&D(this).fridgeStatus==='ready'){this.editRevision=this.fridgeRevision
if(retry&&this.editBase)return this.changeFridge(intent,undefined,false)}}
return false},chooseFridgePhoto(){this.chooseFromAlbum()},clearFridgePhoto(){if(D(this).fridgeBusy)return
const draft=CD(this),names=new Set(this.householdNames||[])
draft?.household?.forEach(name=>names.add(name))
if(D(this).subject?.kind===HH&&D(this).subject.name)names.add(D(this).subject.name)
for(const row of D(this).fridgeCandidates||[]){if((row?.kind===HH||row?.category===HH)&&row.name)names.add(row.name)}
this.householdNames=names.size?names:null
if(draft){const a=draft.analysis
const ok=visualVerifiedNames(a),rev=new Set(this.pendingReviewNames||[]),all=[D(this).subject,...(D(this).fridgeCandidates||[]),a?.subject,...(isArr(a?.ingredients)?a.ingredients:[]),...(isArr(a?.items)?a.items:[])].filter(Boolean)
for(const r of all){if(r.status===REV||r.rawStatus===REV){const n=normalizeIngredients([r])[0]?.name
if(n&&!names.has(n))rev.add(n)}}
for(const r of[...(D(this).fridgeCandidates||[]),...readFridgeText(D(this).fridgeText)]){const n=normalizeIngredients([r])[0]?.name
if(n&&!names.has(n)&&r.kind!=='生活用品'&&r.category!=='生活用品'&&review.describe(n).kind==='待分类'&&!ok.has(n))rev.add(n)}
this.pendingReviewNames=rev.size?rev:null
const cg=draft.cropGen||0,cands=(D(this).fridgeCandidates||[]).map(r=>isInt(r?.cropGen)?r:{...r,cropGen:cg})
if(cands.length)sd(this,{fridgeCandidates:cands})
const{typedTokens,typedGens}=syncTypedTokens(draft,D(this).fridgeText,cg,readFridgeText),analyses=[...(isArr(draft.analyses)?draft.analyses:[]),...(a&&!draft.analyses?.some(e=>e===a||e?._orig===a)?[{...a,_cropGen:isInt(a._cropGen)?a._cropGen:cg}]:[])]
this.pendingDetectedMeta=analyses.length||draft.foldedSafety?.size||draft.detected?.length||draft.usedScanSubject?{cropGen:cg,cropBox:draft.cropBox,cropBoxes:draft.cropBoxes?{...draft.cropBoxes}:undefined,...(typedTokens?{typedTokens}:{}),...(typedGens?{typedGens}:{}),analyses,...(draft.foldedSafety?.size?{foldedSafety:new Map(draft.foldedSafety)}:{}),...(isArr(draft.detected)&&draft.detected.length?{detected:draft.detected.slice()}:{}),...(draft.dupNames?.size?{dupNames:new Set(draft.dupNames)}:{}),...(draft.dupGens?.size?{dupGens:new Set(draft.dupGens)}:{}),...(draft.removedCandidateIds?.size?{removedCandidateIds:new Set(draft.removedCandidateIds)}:{}),...(draft.removedCandidateNames?.size?{removedCandidateNames:new Set(draft.removedCandidateNames)}:{}),...(draft.clearedExpiryIds?.size?{clearedExpiryIds:new Set(draft.clearedExpiryIds)}:{}),...(draft.clearedExpiryNames?.size?{clearedExpiryNames:new Set(draft.clearedExpiryNames)}:{}),...(draft.usedScanSubject?{usedScanSubject:true}:{})}:null}
this.releaseCapture({keepCandidates:true,keepItemIds:true})
this.photoRemoved=true
sd(this,{fridgePhoto:'',fridgePhotoRef:'',fridgeMessage:''})}}
module.exports={isValidIsoDate,daysUntil,inventoryDisplay,isEdibleFridgeItem,edible:isEdibleFridgeItem,fridgeData,fridgeDraft,fridgeControls,readFridgeText,keepFridgeCat}
