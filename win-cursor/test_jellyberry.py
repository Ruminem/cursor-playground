# SPDX-License-Identifier: Apache-2.0
"""Validate the Jelly Berry B export and selector fallbacks without installation."""
import build


def check_local_motion(frames, role):
    original = build.ani_frames(build.final_motion("jellyberry", role).read_bytes())
    for size in (32, 64, 128):
        assert [f[size][1] for f in frames] == [f[size][1] for f in original]
        # 고정된 끝에는 색이 흐르지 않고, 움직이는 부분의 외곽은 매 장 변한다.
        hx, hy = original[0][size][1]
        anchors, outlines = set(), set()
        for frame in frames:
            _, data = build._scanlines(build.flat_motion_png(frame[size][0]))
            stride = size * 4 + 1
            span = size // (8 if role == "arrow" else 16)
            anchors.add(b"".join(data[y*stride+1+hx*4:y*stride+1+(hx+span)*4] for y in range(hy, hy+span)))
            assert data[hy*stride+4+hx*4] > 180
            width = size if role == "arrow" else int(size * 0.51)
            outlines.add(b"".join(data[y*stride+4:y*stride+1+4*width:4] for y in range(size)))
        assert len(anchors) == 1, (role, size, "moving light")
        assert len(outlines) == 24, (role, size, len(outlines))


def check(blob, local_role=None):
    assert blob[:4] == b"RIFF" and blob[8:12] == b"ACON"
    assert int.from_bytes(blob[4:8], "little") == len(blob) - 8
    frames = build.ani_frames(blob)
    assert len(frames) == 24 and build.motion_rates(blob, 24) == [3] * 24
    if local_role:
        check_local_motion(frames, local_role)
    for size in build.SIZES:
        assert len({frame[size][0] for frame in frames}) == 24
        assert len({frame[size][1] for frame in frames}) == 1
        assert all(0 <= v < size for v in frames[0][size][1])


def main():
    sid = "jellyberry"
    assert [s["category"] for s in build.SCHEMES if s["id"] == sid] == ["젤리"]
    sources = set()
    count = 0
    for shape in build.SHAPES:
        key = build.shape_of(shape["id"])
        assert sid in build.drawn(shape["id"])
        for role, _, _ in build.ROLES + build.EXTRA:
            own = build.final_motion(sid, role, key)
            assert bool(own) == (not key or role in {"arrow", "busy", "help", "person"})
            path = own or build.final_motion(sid, role)
            if path not in sources:
                check(path.read_bytes(), role if key in build.SCOPED and own else None)
                sources.add(path)
            count += 1
    assert (len(sources), count) == (69, 238)
    print("Jelly Berry OK: 69 ANI, 238 combinations")


if __name__ == "__main__":
    main()
