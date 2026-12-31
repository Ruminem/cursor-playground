# SPDX-License-Identifier: Apache-2.0
"""Check the remade Glossy Candy sources without installing any cursors."""
import build

SID = "glossycandy"
VARIANTS = {"arrow", "help", "busy", "person"}


def check(blob):
    assert blob[:4] == b"RIFF" and blob[8:12] == b"ACON"
    assert int.from_bytes(blob[4:8], "little") == len(blob) - 8
    frames = build.ani_frames(blob)
    assert len(frames) == 32 and sum(build.motion_rates(blob, 32)) == 60
    for size in build.SIZES:
        assert len({frame[size][1] for frame in frames}) == 1
        assert all(0 <= value < size for value in frames[0][size][1])
        if size in (32, 64):
            assert len({frame[size][0] for frame in frames}) == 32


def main():
    sources = set()
    count = 0
    for shape in build.SHAPES:
        key = build.shape_of(shape["id"])
        assert SID in build.drawn(shape["id"])
        if key:
            assert set(build.hdmini.shaped_cells(f"{SID}@{key}")) == VARIANTS
        for role, _, _ in build.ROLES + build.EXTRA:
            source = build.final_motion(SID, role, key)
            assert bool(source) == (not key or role in VARIANTS), (shape, role)
            source = source or build.final_motion(SID, role)
            if source not in sources:
                check(source.read_bytes())
                sources.add(source)
            count += 1
    assert (len(sources), count) == (57, 187)
    print("Glossy Candy OK: 57 ANI, 187 combinations")


if __name__ == "__main__":
    main()
