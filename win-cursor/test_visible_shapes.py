# SPDX-License-Identifier: Apache-2.0
"""Check the public picker separately from compatibility assets."""
import build


def check():
    public = [s["id"] for s in build.visible_shapes()]
    legacy = {s["id"] for s in build.SHAPES if s.get("legacy")}
    assert public == ["classic", "cutout", "dart", "chunky", "chubby", "drop", "pebble"]
    assert legacy == {"sprout", "hearttail", "bean", "tail"}
    for sid in ("glossycandy", "jellyberry"):
        for key in public + sorted(legacy):
            assert sid in build.drawn(key)
            for role, _, _ in build.ROLES + build.EXTRA:
                own = build.final_motion(sid, role, build.shape_of(key))
                assert own or build.final_motion(sid, role)
    print("7 visible, 4 legacy, 238 visible role combinations")


if __name__ == "__main__":
    check()
