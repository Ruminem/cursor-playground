// SPDX-License-Identifier: Apache-2.0
'use strict';
const fs=require('fs'),path=require('path'),assert=require('node:assert/strict'),zlib=require('zlib'),crypto=require('crypto');
const tint=require('./cat-tint');
const root=path.join(__dirname,'cat-tint'),manifest=JSON.parse(fs.readFileSync(path.join(root,'manifest.json'))),rows=manifest.schemes;
assert.equal(manifest.version,1);assert.equal(Object.keys(rows).length,10);
let count=0,variants=0;
for(const [sid,roles] of Object.entries(rows)){
 assert.equal(Object.keys(roles).length,17);
 for(const [rid,meta] of Object.entries(roles)){
  const gzip=fs.readFileSync(path.join(root,sid,rid+'.ctm.gz'));
  assert.equal(crypto.createHash('sha256').update(gzip).digest('hex'),meta.sidecar_sha256);
  const parts=tint.decode(zlib.gunzipSync(gzip),meta.ani_sha256);
  for(const size of [32,64]){
   const {base,animal,glyph}=parts[size],len=base.length;
   assert.equal(Buffer.compare(Buffer.from(tint.render(parts,size,0,0)),Buffer.from(base)),0);
   count+=48;
   for(const [h,t] of [[5,0],[120,0],[240,0],[355,0],[0,5],[0,120],[0,240],[0,355],[120,240]]){
    const out=tint.render(parts,size,h,t);
    for(let i=0;i<len;i+=4){
     assert.equal(out[i+3],base[i+3],sid+rid+'alpha');
     if(!base[i+3]||(!h&&!glyph[i+3])||(!t&&!animal[i+3])){
      assert(out[i]===base[i]&&out[i+1]===base[i+1]&&out[i+2]===base[i+2],sid+rid+' region spill');
     }
    }
    variants+=48;
   }
  }
 }
 console.log(sid,'all 17 roles zero preserved, 9 actual hue variations, layer independence and alpha');
}
assert.equal(count,16320);console.log('PASS',count,'exact baseline frames',variants,'color frame samples');
