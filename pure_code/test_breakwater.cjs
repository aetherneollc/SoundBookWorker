// Geometry-only timeline test. No browser, GPU or media decoding.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const js=fs.readFileSync(__dirname+'/output/Breakwater/Breakwater.html','utf8').split('<script>')[1].split('</script>')[0];
const noop=()=>true;
let count=0,peak=0,indices=0;
const api=new Proxy({
 bufferSubData:(buffer,off,arr,start,len)=>{
    assert.ok(len>0&&len<=arr.length&&len%13===0);
    assert.ok(arr.subarray(0,len).every(Number.isFinite));
    count++;peak=Math.max(peak,len/13)
 },
 uniform3fv:(p,v)=>assert.ok(v.every(Number.isFinite))
},{get:(a,k)=>k in a?a[k]:noop});
const stub={add:()=>indices++,getContext:()=>api};
const ctx=vm.createContext({document:{getElementById:()=>stub},Option:function(){},window:{},assert});
vm.runInContext(js+`
assert.equal(shots.at(-1).start+shots.at(-1).dur,600);
for(const s of shots){
 if(s.mode)for(let t of [.01,s.dur*.37,s.dur*.98,...s.hits])draw(s,t);
 else assert.ok(s.west>=0&&s.west+s.rate*s.dur<=87);
}
`,ctx);
assert.equal(indices,9);
console.log({count,peak,indices});
