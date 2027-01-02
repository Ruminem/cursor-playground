# SPDX-License-Identifier: Apache-2.0
"""Every exact visible-layer sidecar must bind to the approved native RGBA animation."""
import build
import cat_tint


def rgba(png, size):
    side, data = build._scanlines(build.flat_motion_png(png))
    assert side == size
    rows = [data[i:i+size*4+1] for i in range(0,len(data),size*4+1)]
    assert len(rows)==size and all(row[0]==0 for row in rows)
    return b''.join(row[1:] for row in rows)


def main():
    assert len(build.CAT_TINT_META)==10, 'source layer coverage incomplete'
    count=0
    for sid, entries in build.CAT_TINT_META.items():
        for rid, meta in entries.items():
            blob=build.cat_motion(sid,rid).read_bytes()
            frames=build.ani_frames(blob)
            assert len(frames)==48 and sum(build.motion_rates(blob,48))==120
            raw=(build.HERE/'cat-tint'/sid/(rid+'.ctm.gz')).read_bytes()
            parts=cat_tint.decode(raw,meta['ani_sha256'])
            for size,(base,animal,glyph) in parts.items():
                assert base==b''.join(rgba(frame[size][0],size) for frame in frames),(sid,rid,size)
                assert len(base)==len(animal)==len(glyph)==48*size*size*4
                count+=48
        print(sid,'all 17 exact layered baseline/coverage',flush=True)
    assert count==16320
    print('PASS',count,'native frame-size samples exact; immutable approved ANI data')

if __name__=='__main__':main()
