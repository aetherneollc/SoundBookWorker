// No browser, network, or local service required.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict')
const html=fs.readFileSync(__dirname+'/panel.html','utf8')
const script=html.split('<script>')[1].split('</script>')[0]
const storage=new Map()
const make=()=>({value:'',src:'',children:[],textContent:'',append(c){this.children.push(c)},focus(){}})
const nodes=Object.fromEntries([...html.matchAll(/ id="([^"]+)"/g)].map(m=>[m[1],make()]))
nodes.style.value='stage'
const calls=[]
const api={
 '/templates':{cast:{stage:['林遥'],west:['沈砾']},templates:{stage:[],west:[]},diagnostics:{build:'abcdef123456',warnings:['测试警告']}},
 '/jobs':[
  {id:'a'.repeat(24),style:'stage',title:'测试',stage:'done',files:['film.mp4','continuity.json'],reuse:[3,4],legacy:true,readonly_hint:'旧版构建产物（只读兼容）'},
  {id:'b'.repeat(24),style:'stage',title:'排队任务',stage:'queued',files:['input.json']},
  {id:'c'.repeat(24),style:'stage',title:'已取消任务',stage:'cancelled',message:'已手动取消',files:['input.json']},
 ],
 '/preview':{count:1,seconds:4,shots:[{camera:'talk',speaker:'林遥',duration:4,line:'到达'}],final:{}},
 '/jobs/bbbbbbbbbbbbbbbbbbbbbbbb/cancel':{id:'b'.repeat(24),style:'stage',title:'排队任务',stage:'cancelled',files:['input.json']},
 '/jobs/cccccccccccccccccccccccc/input.json':{style:'stage',title:'已取消任务',text:'林遥：继续'}
}
const context={AbortSignal,URLSearchParams,location:{hash:'#style=west&title=Test&idea=Demo'},
 document:{getElementById:id=>nodes[id],querySelectorAll:()=>[],createElement:make},
 sessionStorage:{getItem:k=>storage.get(k)||null,setItem:(k,v)=>storage.set(k,v)},
 history:{replaceState(){}},confirm:()=>true,setTimeout(){},
 fetch:async(url,params)=>{
  calls.push([url,params])
  if(url==='/plan')return {ok:false,status:400,json:async()=>({error:'Gemini 限流，草稿已保留'})}
  return {ok:true,json:async()=>api[url]}
 }}
;(async()=>{
 await vm.runInNewContext(script,context)
 assert.match(nodes.config.textContent,/测试警告/)
 assert.equal(nodes.idea.value,'Demo')
 assert.equal(nodes.style.value,'west')
 nodes.text.value='沈砾：你好';nodes.text.oninput()
 nodes.style.value='stage';nodes.style.onchange()
 nodes.style.value='west';nodes.style.onchange()
 assert.equal(nodes.text.value,'沈砾：你好')
 const buttons=nodes.list.children[0].children
 assert.ok(buttons.some(e=>e.textContent.includes('已复用 3 / 4')))
 assert.ok(buttons.some(e=>e.textContent.includes('旧版构建产物')))
 assert.ok(!buttons.some(e=>e.href?.endsWith('/render.log')))
 const queuedNodes=nodes.list.children[1].children
 await queuedNodes.find(e=>e.textContent==='取消').onclick()
 assert.ok(calls.some(([url])=>url==='/jobs/'+'b'.repeat(24)+'/cancel'))
 const cancelledNodes=nodes.list.children[2].children
 assert.ok(cancelledNodes.some(e=>e.textContent==='重试'))
 buttons.find(e=>e.textContent==='续拍').onclick()
 assert.equal(nodes.style.value,'stage')
 nodes.title.value='测试续集';nodes.idea.value='保留梗概';nodes.text.value='林遥：到达'
 await nodes.plan.onclick()
 assert.equal(nodes.text.value,'林遥：到达')
 assert.equal(nodes.idea.value,'保留梗概')
 assert.match(nodes.msg.textContent,/草稿已保留/)
 await nodes.preview.onclick()
 assert.equal(JSON.parse(calls.at(-1)[1].body).continue_from,'a'.repeat(24))
 assert.match(nodes.msg.textContent,/预检通过/)
 assert.ok(!calls.some(([url,p])=>url==='/jobs'&&p?.method==='POST'))
 console.log('PASS: import, drafts, reuse, missing links, continuation, dry run, cancel, legacy, plan error preservation')
})().catch(e=>{console.error(e);process.exitCode=1})

