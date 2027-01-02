// SPDX-License-Identifier: Apache-2.0
(function(root){
'use strict';
// Only exact source replay-derived visible contribution layers may be accepted.
// Input 8-bit unassociated RGB and coverage; output preserves approved alpha.
// No-op callers use original ANI unchanged. Pure-region unaffected pixels remain exactly original.
function clamp(v) { return Math.max(0, Math.min(255, Math.floor(v + 0.5))); }
function hue2(p,q,t) { if(t<0)t+=1;if(t>1)t-=1;if(t<1/6)return p+(q-p)*6*t;if(t<1/2)return q;if(t<2/3)return p+(q-p)*(2/3-t)*6;return p; }
function tintRgb(r,g,b,angle,absolute) {
 if(!angle)return [r,g,b];
 const R=r/255,G=g/255,B=b/255,max=Math.max(R,G,B),min=Math.min(R,G,B),L=(max+min)/2,C=max-min;
 let s=0,h=0;
 if(C) {s=L>0.5?C/(2-max-min):C/(max+min);h=max===R?(G-B)/C+(G<B?6:0):max===G?(B-R)/C+2:(R-G)/C+4;}
 if(absolute) { h=angle/360; s=s+(1-s)*0.65; } // continuous; preserve actual luminance, black and white endpoints
 else { if(!C)return [r,g,b]; h=h/6+angle/360;h-=Math.floor(h); }
 const q=L<0.5?L*(1+s):L+s-L*s,p=2*L-q;
 return [clamp(hue2(p,q,h+1/3)*255),clamp(hue2(p,q,h)*255),clamp(hue2(p,q,h-1/3)*255)];
}
function applyLayers(base,cat,glyph,animalHue,cursorHue) {
 if(base.length!==cat.length||base.length!==glyph.length||base.length%4)throw Error('Layer shape mismatch');
 if(!Number.isInteger(animalHue)||!Number.isInteger(cursorHue)||animalHue<0||animalHue>359||cursorHue<0||cursorHue>359)throw Error('Bad hue');
 const out=new Uint8ClampedArray(base);
 for(let i=0;i<base.length;i+=4) {
  const a=base[i+3],ca=cat[i+3],ga=glyph[i+3];
  if(ca+ga!==a)throw Error('Source layer coverage mismatch');
  if(!a)continue;
  if(!animalHue&&!cursorHue)continue;
  if(!ga||!ca) {
   const angle=ga?cursorHue:animalHue;
   if(angle) {const q=tintRgb(base[i],base[i+1],base[i+2],angle,!!ga);out.set(q,i);}
   continue;
  }
  const tc=animalHue?tintRgb(cat[i],cat[i+1],cat[i+2],animalHue,false):null;
  const tg=cursorHue?tintRgb(glyph[i],glyph[i+1],glyph[i+2],cursorHue,true):null;
  const denom=ca+ga;
  for(let c=0;c<3;c++)out[i+c]=clamp(base[i+c]+(tc?ca*(tc[c]-cat[i+c])/denom:0)+(tg?ga*(tg[c]-glyph[i+c])/denom:0));
 }
 return out;
}
const SIZE=[32,64], FRAMES=48, RAW_BYTES=40+3*FRAMES*SIZE.reduce((n,x)=>n+x*x,0)*4;
function hex(bytes){ return Array.from(bytes,b=>b.toString(16).padStart(2,'0')).join(''); }
function decode(data,aniSha) {
 const b=new Uint8Array(data);
 if(b.length!==RAW_BYTES||String.fromCharCode(...b.subarray(0,4))!=='CTM1'||
   b[4]!==48||b[5]!==32||b[6]!==64||b[7]!==0||hex(b.subarray(8,40))!==aniSha)throw Error('Cat tint identity or format mismatch');
 let at=40, result={};
 for(const size of SIZE){
  const n=FRAMES*size*size*4, base=b.subarray(at,at+n),animal=b.subarray(at+n,at+2*n),glyph=b.subarray(at+2*n,at+3*n);
  for(let i=3;i<n;i+=4)if(animal[i]+glyph[i]!==base[i])throw Error('Cat tint coverage mismatch');
  result[size]={base,animal,glyph};at+=3*n;
 }
 return result;
}
function supported(){return typeof DecompressionStream==='function'&&typeof crypto!=='undefined'&&!!crypto.subtle;}
async function load(url,entry,signal){
 if(!supported())throw Error('Layer decoding unavailable');
 const res=await fetch(url,{signal});if(!res.ok)throw Error('Layer download failed');
 const bytes=await res.arrayBuffer();
 if(bytes.byteLength!==entry.gz_bytes||bytes.byteLength>RAW_BYTES+1024||hex(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)))!==entry.sidecar_sha256)
  throw Error('Layer download digest mismatch');
 // Bound decompression to the only supported exact payload size.
 const reader=new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip')).getReader();
 let data=new Uint8Array(RAW_BYTES),n=0;
 try{
  for(;;){const {done,value}=await reader.read();if(done)break;if(n+value.length>RAW_BYTES)throw Error('Layer decompression too large');data.set(value,n);n+=value.length;}
 }finally{reader.releaseLock();}
 if(n!==RAW_BYTES)throw Error('Layer decompression truncated');
 return decode(data,entry.ani_sha256);
}
function render(layers,size,h,t,frame=-1){
 if(!SIZE.includes(size)||frame< -1||frame>=FRAMES||!Number.isInteger(frame))throw Error('Cat tint frame');
 const layer=layers[size], n=size*size*4, a=frame<0?0:n*frame,z=frame<0?layer.base.length:a+n;
 // Product contract: keep the approved cat's animal color permanently.
 if(!Number.isInteger(h)||h<0||h>359)throw Error('Bad hue');
 return applyLayers(layer.base.subarray(a,z),layer.animal.subarray(a,z),layer.glyph.subarray(a,z),0,t);
}
const api={tintRgb,applyLayers,decode,load,render,supported,RAW_BYTES,FRAMES};
if(typeof module!=='undefined'&&module.exports)module.exports=api;
else root.CatTint=api;
})(typeof globalThis!=='undefined'?globalThis:this);
