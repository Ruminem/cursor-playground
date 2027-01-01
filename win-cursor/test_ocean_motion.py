"""Validate approved native ocean animations without regenerating other themes."""
import build

def main():
    before = set(build.OCEAN.glob("*/*.ani"))
    expected = {build.ocean_motion(sid, rid) for sid in build.OCEAN_SIDS for rid, _, _ in build.ROLES + build.EXTRA}
    assert before == expected and len(expected) == 170
    assert build.OCEAN_SIDS <= build.CLASSIC_ONLY
    for sid in sorted(build.OCEAN_SIDS):
        for rid, _, _ in build.ROLES + build.EXTRA:
            path = build.ocean_motion(sid, rid)
            blob = path.read_bytes()
            frames = build.ani_frames(blob)
            assert len(frames) == 24
            assert all(f.keys() == frames[0].keys() for f in frames)
            assert all(f[32][1] == frames[0][32][1] and f[64][1] == frames[0][64][1] for f in frames)
            bit = build.ocean_bit(blob, rid, build.HD_PX)
            assert bit[7] == 24 and len(bit[9]) == 24
            for n in (32, 64):
                coords = frames[0][n][1]
                assert all(0 <= v < n for v in coords)
                assert tuple(int(v * n / 32) for v in bit[1:3]) == coords, (sid, rid, n)
        if sid in build.HD:
            for rid, _, _ in build.ROLES + build.EXTRA:
                assert build.build_ocean_hd((sid, rid)) == 1
        else:
            count, data = build.build_ocean_one(("classic", sid, True, True))
            assert count == 17 and len(data) == 17
        for rid, _, _ in build.ROLES + build.EXTRA:
            assert (build.HERE / "dist" / sid / f"{rid}.ani").read_bytes() == build.ocean_motion(sid, rid).read_bytes()
        print(f"{sid}: 17 ANI, 24 frames, 32/64 hotspots, exact copy verified", flush=True)
    print("PASS: 170 approved role files.")
if __name__ == "__main__":
    main()
    import test_cat_motion
    test_cat_motion.main()
