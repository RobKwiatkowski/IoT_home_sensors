const assert=require('node:assert/strict')
const text=require('fs').readFileSync(require('node:path').join(__dirname,'..','index.html'),'utf8')
const means=new Function('const minuteMs=60000;return '+text.slice(text.indexOf('function windowMeans'),text.indexOf('const groups=')))()
/** Run smoothing on test samples and return the resulting values. */
function run(values,w){
 const data=values.map(/** Assign consecutive minute timestamps to the samples. */ (v,i)=>({t:i*60000,v})).filter(/** Turn null values into gaps in the series. */ p=>p.v!==null)
 return means(data,0,Infinity,w).map(/** Keep only the smoothed value. */ p=>p.v)
}
assert.deepEqual(run([1,2,3,4,5],5),[1,2,3,4,5])
assert.deepEqual(run([0,0,15,0,0],5),[0,5,3,5,0])
assert.deepEqual(run([0,0,null,5,5],5),[0,0,5,5])
assert.deepEqual(run([1,3,9],1),[1,3,9])
assert.equal(run([60,...Array(30).fill(0)],30)[15],1)
assert.equal(run(Array.from({length:31},/** Create a sample whose value equals its index. */ (_,i)=>i),30)[15],15)
