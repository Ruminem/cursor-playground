"""Validate the published cat cursor container, actual native preview strips, and existing shape fallback."""
import base64
import io
import json
import tempfile
from pathlib import Path
import build

def assert_strip(uri, frames, size):
    png = base64.b64decode(uri.split(",", 1)[1])
    side, rows = build._scanlines(png)
    assert side == size
    span = size * 4 + 1
    height = size + size // 8
    assert len(rows) == len(frames) * height * span
    for i, frame in enumerate(frames):
        _, expected = build._scanlines(build.flat_motion_png(frame[size][0]))
        assert rows[i*height*span:(i*height+size)*span] == expected

def main():
    assert len(build.CAT_SIDS) == 10 and build.CAT_SIDS <= set(build.HD)
    assert not build.CAT_SIDS & build.OCEAN_SIDS
    wanted = {build.cat_motion(sid, rid) for sid in build.CAT_SIDS for rid, _, _ in build.ROLES + build.EXTRA}
    assert set(build.CAT_NATIVE.glob("*/*.ani")) == wanted and len(wanted) == 170
    for sid in sorted(build.CAT_SIDS):
        assert sid not in build.CLASSIC_ONLY and [s["id"] for s in build.visible_shapes(sid)] == ["classic"]
        assert sid in build.drawn("dart")  # existing alternate files remain compatible
        assert build.hue_kind(next(s for s in build.SCHEMES if s["id"]==sid))==("cat-cursor" if build.CAT_TINT_META else "none")
        for rid, _, _ in build.ROLES + build.EXTRA:
            src = build.cat_motion(sid, rid).read_bytes()
            frames = build.ani_frames(src)
            assert len(frames) == 48 and all(set(f)=={32,64} for f in frames)
            for size in (32,64):
                assert all(f[size][1] == frames[0][size][1] for f in frames)
                assert all(0 <= v < size for v in frames[0][size][1])
            rates = build.motion_rates(src, len(frames))
            assert sum(rates) == 120
            entry = build.cat_bit(src, rid)
            assert entry[7] == 48 and entry[9] == rates
            assert_strip(entry[0], frames, 64)
            assert build.build_hd_cell(["", sid, rid]) == 1
            assert (build.HERE/"dist"/sid/f"{rid}.ani").read_bytes() == src
        hi = build.cat_hi(sid)
        assert len(hi["native"]) == 17 and len(hi["data"]) == 17
        for rid, _, _ in build.ROLES + build.EXTRA:
            frames = build.ani_frames(build.cat_motion(sid,rid).read_bytes())
            low,*hot = hi["native"][rid]
            assert hot == [*frames[0][32][1], *frames[0][64][1]]
            assert_strip(low,frames,32);assert_strip(hi["data"][rid],frames,64)
        print(f"{sid}: all 17 native roles, 48 frames, 120 jiffies, exact 32/64 preview and copy",flush=True)
    print("PASS: 170 cat animations; 16,320 native frame/size slices and exact hotspots.")
if __name__ == "__main__":
    main()
