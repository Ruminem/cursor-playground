# SPDX-License-Identifier: Apache-2.0
"""Check the public picker separately from compatibility assets."""
import build


def check():
    public = [s["id"] for s in build.visible_shapes()]
    legacy = {s["id"] for s in build.SHAPES if s.get("legacy")}
    assert public == ["classic", "cutout", "dart", "chunky", "drop", "pebble"]
    assert legacy == {"chubby", "sprout", "hearttail", "bean", "tail"}
    for sid in ("glossycandy", "jellyberry"):
        assert build.hue_kind(next(s for s in build.SCHEMES if s["id"] == sid)) == (None if sid == "jellyberry" else "both")
        for key in public + sorted(legacy):
            assert sid in build.drawn(key)
            for role, _, _ in build.ROLES + build.EXTRA:
                own = build.final_motion(sid, role, build.shape_of(key))
                assert own or build.final_motion(sid, role)
    print("6 visible, 5 legacy, 204 visible role combinations")


if __name__ == "__main__":
    check()
