"""PR-only synthetic browser smoke test using the production build/template.
No user's browser/session is accessed. Output is an isolated local fixture."""
import os
import http.server
import threading
import tempfile
import shutil
import json
import plistlib
import struct
import subprocess
import zlib
from pathlib import Path
import build
from playwright.sync_api import sync_playwright

def native_sheet(png):
    w,h=struct.unpack_from(">II",png,16)
    assert png[24:29]==bytes((8,6,0,0,0)), (w,h,png[24:29])
    _,scan=build._scanlines(png)
    span=w*4; prior=bytearray(span); rgba=[]
    for i in range(0,len(scan),span+1):
        mode,row=scan[i],bytearray(scan[i+1:i+span+1])
        for x,v in enumerate(row):
            a=row[x-4] if x>=4 else 0;b=prior[x];c=prior[x-4] if x>=4 else 0
            if mode==0:d=0
            elif mode==1:d=a
            elif mode==2:d=b
            elif mode==3:d=(a+b)//2
            else:
                assert mode==4
                p=a+b-c;da,db,dc=abs(p-a),abs(p-b),abs(p-c)
                d=a if da<=db and da<=dc else b if db<=dc else c
            row[x]=(v+d)&255
        rgba.append(bytes(row));prior=row
    return w,h,b''.join(rgba)

def check_cape(path,sid,hues=None):
    data=plistlib.loads(path.read_bytes())
    mac=json.loads((build.HERE/'mac.json').read_text(encoding='utf-8'))
    for rid,names in mac.items():
        blob=build.cat_motion(sid,rid).read_bytes()
        frames=build.ani_frames(blob);ticks=build.motion_rates(blob,len(frames))
        idx=[];j=0;cum=0
        for i in range(24):
            while j<len(ticks)-1 and (cum+ticks[j])*24<=i*sum(ticks):cum+=ticks[j];j+=1
            idx.append(j)
        expected_colored={}
        if hues:
            # The independently loaded shared kernel defines exact RGBA; the
            # native Mousecape export must encode those selected frames.
            meta=build.CAT_TINT_META[sid][rid]
            side=build.HERE/'cat-tint'/sid/(rid+'.ctm.gz')
            js="""const fs=require('fs'),z=require('zlib'),K=require(process.argv[1]),p=K.decode(z.gunzipSync(fs.readFileSync(process.argv[2])),process.argv[3]);process.stdout.write(Buffer.from(K.render(p,+process.argv[4],+process.argv[5],+process.argv[6])));"""
            for size in (32,64):
                expected_colored[size]=subprocess.check_output(['node','-e',js,str(build.HERE/'cat-tint.js'),str(side),meta['ani_sha256'],str(size),*map(str,hues)])
        for n in names:
            v=data['Cursors'][n]
            assert v['FrameCount']==24 and abs(v['FrameDuration']*v['FrameCount']-2)<1e-6
            assert [v['HotSpotX'],v['HotSpotY']]==list(frames[0][32][1])
            for size,rep in zip((32,64),v['Representations']):
                w,h,pixels=native_sheet(rep);assert (w,h)==(size,size*24)
                # Mousecape canvas conversion may round translucent RGB; opaque
                # pixels must be exact, including all functional glyphs.
                for i,j in enumerate(idx):
                    _,raw=build._scanlines(build.flat_motion_png(frames[j][size][0]))
                    expected=expected_colored[size][j*size*size*4:(j+1)*size*size*4] if hues else b''.join(raw[y*(size*4+1)+1:(y+1)*(size*4+1)] for y in range(size))
                    actual=pixels[i*size*size*4:(i+1)*size*size*4]
                    assert len(actual)==len(expected)
                    for k in range(0,len(actual),4):
                        assert actual[k+3]==expected[k+3]
                        if expected[k+3]==255:assert actual[k:k+4]==expected[k:k+4]
                        elif hues:
                            for c in range(3):assert abs(round(actual[k+c]*actual[k+3]/255)-round(expected[k+c]*expected[k+3]/255))<=1

def wait_sprite(page,sid,px):
    page.wait_for_function(r"""({sid,px})=>{
      const e=document.querySelector('.card.s-'+sid+'.c-arrow .sprite');
      if(!e)return false;
      const bg=getComputedStyle(e).backgroundImage;
      const m=bg.match(/^url\(["']?(.*?)["']?\)$/);if(!m)return false;
      if(!window.testWidths) window.testWidths={};
      if(!(m[1] in window.testWidths)){
        window.testWidths[m[1]]=0; const img=new Image;
        img.onload=()=>window.testWidths[m[1]]=img.naturalWidth;img.src=m[1];
      }
      return window.testWidths[m[1]]===px;
    }""",arg={"sid":sid,"px":px},timeout=30000)

def wait_tinted_sprite(page,sid,rid,size,h,t):
    # Validate the actual rendered CSS sprite, including every frame's premultiplied
    # pixels and alpha. Expected layer output is decoded independently from the
    # public sidecar; this detects wrong role, layer, frame index, size, or old tint route.
    page.wait_for_function(r'''async ({sid,rid,size,h,t})=>{
      const el=document.querySelector('.card.s-'+sid+'.c-'+rid+' .sprite');
      const m=getComputedStyle(el).backgroundImage.match(/^url\(["']?(.*?)["']?\)$/);
      if(!m)return false;
      const focus=document.querySelector('.cp-focus-art > div');
      // The enlarged hero mirrors the actual card on the next animation frame.
      // Do not accept a prior color state while the card has already changed.
      if(rid==='arrow'&&(!focus||getComputedStyle(focus).backgroundImage!==getComputedStyle(el).backgroundImage))return false;
      const key=[sid,rid,size,h,t].join('/');
      window.__proof=window.__proof||{};
      if(!window.__proof[key])window.__proof[key]=CatTint.load('cat-tint/'+sid+'/'+rid+'.ctm.gz',cpCatInfo(sid,rid)).then(l=>CatTint.render(l,size,h,t));
      const expected=await window.__proof[key],im=await createImageBitmap(await (await fetch(m[1])).blob());
      if(im.width!==size||im.height!==48*size*1.125){im.close();return false;}
      const cv=document.createElement('canvas');cv.width=im.width;cv.height=im.height;
      const g=cv.getContext('2d');g.drawImage(im,0,0);im.close();
      const rgba=g.getImageData(0,0,cv.width,cv.height).data;
      for(let f=0;f<48;f++)for(let y=0;y<size;y++)for(let x=0;x<size;x++){
        const a=4*((f*size+y)*size+x),b=4*((f*size*1.125+y)*size+x);
        if(expected[a+3]!==rgba[b+3])return false;
        for(let c=0;c<3;c++)if(Math.abs(Math.round(expected[a+c]*expected[a+3]/255)-Math.round(rgba[b+c]*rgba[b+3]/255))>1)return false;
      }return true;
    }''',arg={"sid":sid,"rid":rid,"size":size,"h":h,"t":t},timeout=60000)

def choose(page,sid):
    quick=page.locator('#cp-quick-theme')
    if quick.is_visible() and quick.is_enabled():quick.select_option(sid)
    else:page.locator('[data-pick="'+sid+'"]:visible').first.click()
    page.wait_for_function("(sid)=>document.querySelector('#app').getAttribute('data-scheme')===sid",arg=sid)

def size(page,px):page.locator('[data-size="'+str(px)+'"]:visible').first.click()

def run():
    # Test existing actual build() with ten changed schemes; full production
    # build/test_mac covers all themes and every legacy shape separately.
    # Keep one actual non-cat menu to test switching away and back.
    other="goldenanim"
    build.SCHEMES=[s for s in build.SCHEMES if s['id'] in build.CAT_SIDS or s['id']==other]
    build.START='cheesecatanim'
    for sid in build.CAT_SIDS:
        for rid,_,_ in build.ROLES+build.EXTRA:build.build_cat_hd((sid,rid))
    (build.HERE/'preview.html').write_text(build.build(),encoding='utf-8')
    shape=build.shape_of("dart")
    parts={rid:build.data_bit(other,rid,shape,{}) for rid,_,_ in build.ROLES+build.EXTRA}
    alt_root=build.HERE/"data"/"dart"
    # Test fixture from actual alternate art; old cat arrow must never replace the
    # borrowed classic object. A distinct hamster arrow stands in for old cat art.
    build.write_split("dart",{"data":{other:parts}})
    arrows=json.loads((alt_root/"arrows.json").read_text())
    arrows["data"]["cheesecatanim"]=arrows["data"][other]
    (alt_root/"arrows.json").write_text(json.dumps(arrows))
    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self,*a,**kw):super().__init__(*a,directory=str(build.HERE),**kw)
        def log_message(self,*a):pass
    with http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler) as server, tempfile.TemporaryDirectory() as td:
        threading.Thread(target=server.serve_forever,daemon=True).start()
        url=f'http://127.0.0.1:{server.server_port}/preview.html'
        err=[]
        with sync_playwright() as pw:
            browser=pw.chromium.launch(headless=True, executable_path=os.environ.get("CP_TEST_CHROME"))
            page=browser.new_page(viewport={'width':1440,'height':960},accept_downloads=True,user_agent='Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36')
            page.on('pageerror',lambda e:err.append(str(e)))
            page.add_init_script("Object.defineProperty(navigator,'platform',{get:()=>'MacIntel'});localStorage.setItem('scheme','cheesecatanim'); localStorage.setItem('cp-shape','pebble');localStorage.setItem('cp-hue','120');localStorage.setItem('cp-tint','240');localStorage.setItem('cp-cat-colors-v1',JSON.stringify({cheesecatanim:[120,0]}))")
            page.goto(url+"?shape=dart",wait_until='domcontentloaded')
            assert page.locator("html").evaluate("(e)=>e.classList.contains('not-win')")
            assert page.evaluate("cpShape()") == "classic"
            assert page.evaluate("localStorage.getItem('cp-shape')") == "classic"
            for sid in sorted(build.CAT_SIDS):
                choose(page,sid);size(page,32);wait_sprite(page,sid,32)
                size(page,64);wait_sprite(page,sid,64)
                assert page.locator('.card.s-'+sid).count()==17
                assert page.locator('[data-shape]:visible').count()==1
                assert page.locator('[data-shape="classic"]').get_attribute("aria-selected")=="true"
                for old in ("dart","pebble","cutout","chunky","drop"):
                    page.evaluate("(old)=>cpSetShape(old)", old)
                    assert page.evaluate("(sid)=>cpShapeFor(sid)",sid)=="classic"
                assert page.evaluate("(sid)=>cpUrl(sid).split('/').at(-1)",sid)=="0"
                assert page.evaluate("(sid)=>cpHue(sid)",sid)==0
                if build.CAT_TINT_META:
                    page.wait_for_function("()=>!document.querySelector('#tint').disabled",timeout=60000)
                    assert page.locator("#hue").is_disabled() and not page.locator("#hue").is_visible() and page.locator("#tint").is_visible()
                    assert page.locator("#cat-color-locked").is_visible()
                    assert page.evaluate("(sid)=>cpHue(sid)",sid)==0
                else:
                    assert page.locator("#hue-unavailable").is_visible()
                    assert page.locator("#hue").is_disabled() and page.locator("#tint").is_disabled()
                    assert page.locator(".cp-colors .huebar:visible").count()==0
                assert page.evaluate("(sid)=>{document.querySelector('#sched select').value=sid;return cpScheduleSpec().split('/').some(x=>x.endsWith('-'+sid+'-0'))}",sid)
                assert page.locator(".card.s-"+sid+" .sprite").first.evaluate("(e)=>getComputedStyle(e).filter")=="none"
                assert page.evaluate("localStorage.getItem('cp-hue')")=="120" and page.evaluate("localStorage.getItem('cp-tint')")=="240"
                if build.CAT_TINT_META:
                    page.evaluate("()=>cpSetHue(120)");assert page.evaluate("(sid)=>cpHue(sid)",sid)==0
                    page.locator("#tint").fill("240")
                    assert page.evaluate("(sid)=>cpUrl(sid).split('/').at(-1)",sid)=="m0.240"
                    assert page.evaluate("(sid)=>cpScheduleSpec().split('/').some(x=>x.endsWith('-'+sid+'-m0.240'))",sid)
                    wait_tinted_sprite(page,sid,"arrow",64,0,240)
                    size(page,32);wait_tinted_sprite(page,sid,"arrow",32,0,240)
                    page.locator("#tint-reset").click()
                    assert page.evaluate("(sid)=>cpHue(sid)",sid)==0

                print(sid,"actual 17-card browser / native32 and64",flush=True)
            choose(page,'cheesecatanim');size(page,32);wait_sprite(page,'cheesecatanim',32)
            # Explicitly try another theme's real alternate shape, then return to
            # the cats. Its alternate arrows.json includes an old cat thumbnail.
            thumb=page.locator('[data-pick="cheesecatanim"] .thumb')
            page.wait_for_function("()=>getComputedStyle(document.querySelector('[data-pick=cheesecatanim] .thumb')).backgroundImage!=='none'")
            before=thumb.evaluate("(e)=>getComputedStyle(e).backgroundImage")
            choose(page,other)
            assert page.locator('[data-shape="dart"]').is_visible()
            assert page.locator("#hue").is_enabled() and not page.locator("#hue-unavailable").is_visible()
            assert page.evaluate("(sid)=>cpHue(sid)",other)=="120.240"
            # Other theme still stores colors, but suppress actual recoloring for this shape transition.
            page.evaluate("()=>{cpSetHue(0);cpSetCurTint(0)}")
            with page.expect_response("**/data/dart/arrows.json") as arrow_res:
                page.locator('[data-shape="dart"]').click()
            assert arrow_res.value.ok
            page.wait_for_function("()=>cpShape()==='dart'")
            page.wait_for_timeout(500)
            assert thumb.evaluate("(e)=>getComputedStyle(e).backgroundImage")==before
            choose(page,"cheesecatanim")
            assert page.evaluate("cpShape()")=="classic"
            assert page.locator('[data-shape]:visible').count()==1
            wait_sprite(page,"cheesecatanim",32)
            page.wait_for_function("()=>document.querySelector('#urlbar-url').textContent===cpUrl('cheesecatanim')")
            # Imported stale colored/alternate address settings cannot tint or select old art.
            assert page.evaluate("()=>cpUse({id:'cheesecatanim',shape:'pebble',size:32,hue:120,tint:240,dots:[]})")
            assert page.evaluate("cpHue('cheesecatanim')")==0 and page.evaluate("cpShape()")=="classic"
            shots=build.HERE/'test_cat_browser_artifacts';shots.mkdir(exist_ok=True)
            page.screenshot(path=str(shots/'desktop-light-32.png'))
            page.locator('#theme-btn').click();assert page.locator('html').get_attribute('data-theme')=='dark'
            size(page,64);wait_sprite(page,'cheesecatanim',64)
            page.screenshot(path=str(shots/'desktop-dark-64.png'))
            with page.expect_download(timeout=60000) as event:
                page.get_by_role('button',name='맥용 .cape 받기',exact=True).first.click()
            cape=Path(td)/'cheese.cape';event.value.save_as(str(cape));check_cape(cape,'cheesecatanim')
            print('Actual browser Mousecape: all mapped roles, 24 sampled source frames/2 seconds, hotspots and opaque pixels exact',flush=True)
            if build.CAT_TINT_META:
                page.wait_for_function("()=>!document.querySelector('#tint').disabled",timeout=60000)
                # Owner requires original animal color, even for stale marked preferences.
                page.evaluate("()=>cpSetHue(120)")
                assert page.evaluate("cpHue('cheesecatanim')")==0
                wait_tinted_sprite(page,"cheesecatanim","arrow",64,0,0)
                page.wait_for_timeout(600);page.screenshot(path=str(shots/'desktop-animal-locked-64.png'))
                assert page.evaluate("()=>cpUse({id:'cheesecatanim',shape:'dart',size:64,hue:120,tint:240,catTint:1,dots:[]})")
                assert page.evaluate("cpHue('cheesecatanim')")=="0.240"
                wait_tinted_sprite(page,"cheesecatanim","arrow",64,0,240)
                page.wait_for_function("()=>document.querySelector('#urlbar-url').textContent.endsWith('/64/m0.240')")
                page.wait_for_timeout(600);wait_tinted_sprite(page,"cheesecatanim","arrow",64,0,240)
                page.screenshot(path=str(shots/'desktop-tint-cursor-64.png'))
                with page.expect_download(timeout=60000) as event:page.get_by_role('button',name='맥용 .cape 받기',exact=True).first.click()
                colored=Path(td)/'cheese-tinted.cape';event.value.save_as(str(colored));check_cape(colored,'cheesecatanim',(0,240))
                print('Actual cursor-only Mousecape: all mapped roles, exact opaque colors, alpha, premult edges, sampled timing and hotspots',flush=True)
                page.locator("#tint-reset").click()
            mobile=browser.new_page(viewport={'width':390,'height':844},is_mobile=True,has_touch=True,device_scale_factor=2)
            mobile.on('pageerror',lambda e:err.append(str(e)))
            mobile.add_init_script("Object.defineProperty(navigator,'platform',{get:()=>'MacIntel'});Object.defineProperty(navigator,'userAgent',{get:()=>'Mozilla/5.0 (Macintosh)'});localStorage.setItem('scheme','russianbluecatanim');localStorage.setItem('cp-shape','chunky');localStorage.setItem('cp-hue','355');localStorage.setItem('cp-tint','5')")
            mobile.goto(url,wait_until='domcontentloaded');choose(mobile,'russianbluecatanim')
            assert mobile.evaluate("cpShape()")=="classic"
            assert mobile.evaluate("cpHue('russianbluecatanim')")==0
            if build.CAT_TINT_META:
                mobile.wait_for_function("()=>!document.querySelector('#tint').disabled",timeout=60000)
                assert mobile.locator("#hue").is_disabled() and not mobile.locator("#hue").is_visible() and mobile.locator("#cat-color-locked").is_visible()
            else:assert mobile.locator('#hue-unavailable').is_visible()
            assert mobile.locator('[data-shape]:visible').count()==1
            size(mobile,32);wait_sprite(mobile,'russianbluecatanim',32)
            mobile.screenshot(path=str(shots/'mobile-light-32.png'))
            mobile.locator('#theme-btn').click();size(mobile,64);wait_sprite(mobile,'russianbluecatanim',64)
            mobile.screenshot(path=str(shots/'mobile-dark-64.png'))
            if build.CAT_TINT_META:
                mobile.locator("#tint").fill("120");wait_tinted_sprite(mobile,'russianbluecatanim','arrow',64,0,120)
                mobile.screenshot(path=str(shots/'mobile-tint-dark-64.png'))
                mobile.locator("#theme-btn").click();mobile.evaluate("()=>cpSetHue(240)")
                wait_tinted_sprite(mobile,'russianbluecatanim','arrow',64,0,120)
                mobile.screenshot(path=str(shots/'mobile-tint-light-64.png'))

            assert not err,err
            print('PASS: desktop/mobile light/dark, all 10 cats, native32/64 preview and browser .cape.',flush=True)
            # Windows entry path is verified without opening OS protocol or changing user settings.
            win=browser.new_page(viewport={'width':1280,'height':800},user_agent='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36')
            win.add_init_script("localStorage.setItem('scheme','cheesecatanim');localStorage.setItem('cp-hue','120');localStorage.setItem('cp-tint','240');localStorage.setItem('cp-shape','dart')")
            win.goto(url,wait_until='domcontentloaded')
            win.wait_for_function("()=>document.querySelector('#urlbar-url').textContent===cpUrl('cheesecatanim')")
            assert win.locator('#urlbar-url').inner_text().endswith('/32/0')
            if build.CAT_TINT_META:
                win.wait_for_function("()=>!document.querySelector('#tint').disabled",timeout=60000)
                win.evaluate("()=>cpSetHue(120)");win.locator("#tint").fill("240")
                win.wait_for_function("()=>document.querySelector('#urlbar-url').textContent.endsWith('/32/m0.240')")
                assert win.locator('#urlbar-url').inner_text().endswith('/32/m0.240')
            else:assert win.locator('#hue-unavailable').is_visible()
            assert win.get_by_role('button',name='적용',exact=True).first.is_enabled()
            win.close()
            if build.CAT_TINT_META:
                failed=browser.new_page(viewport={'width':1280,'height':800})
                failed.route('**/cat-tint/cheesecatanim/arrow.ctm.gz',lambda r:r.abort())
                failed.add_init_script("localStorage.setItem('scheme','cheesecatanim');localStorage.setItem('cp-cat-colors-v1',JSON.stringify({cheesecatanim:[120,240]}))")
                failed.goto(url,wait_until='domcontentloaded')
                failed.wait_for_function("()=>document.querySelector('#hue-unavailable').textContent.includes('받지 못함')")
                assert failed.evaluate("cpHue('cheesecatanim')")==0
                assert failed.evaluate("cpCatPending('cheesecatanim')") is True
                assert failed.locator('#hue').is_disabled()
                assert failed.evaluate("cpUrl('cheesecatanim')").endswith('/32/0')
                failed.locator('#cat-color-clear').click()
                assert failed.evaluate("cpCatPending('cheesecatanim')") is False
                failed.close()
            browser.close()
        server.shutdown()
if __name__=='__main__':run()
