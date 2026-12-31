# SPDX-License-Identifier: Apache-2.0
"""Validate the Jelly Berry B export and selector fallbacks without installation."""
import build


def check(blob):
    assert blob[:4] == b"RIFF" and blob[8:12] == b"ACON"
    assert int.from_bytes(blob[4:8], "little") == len(blob) - 8
    frames = build.ani_frames(blob)
    assert len(frames) == 24 and build.motion_rates(blob, 24) == [3] * 24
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
                check(path.read_bytes())
                sources.add(path)
            count += 1
    assert (len(sources), count) == (69, 238)
    print("Jelly Berry OK: 69 ANI, 238 combinations")


if __name__ == "__main__":
    main()
