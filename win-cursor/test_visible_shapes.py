# SPDX-License-Identifier: Apache-2.0
"""Check the public picker separately from compatibility assets."""
import build


def check():
    public = [s["id"] for s in build.visible_shapes()]
    legacy = {s["id"] for s in build.SHAPES if s.get("legacy")}
    assert public == ["classic", "cutout", "dart", "chunky", "drop", "pebble"]
    assert legacy == {"chubby", "sprout", "hearttail", "bean", "tail"}
    extra = {"sodaframe", "limedash", "bluepin"}
    assert set(build.SCOPED) == extra
    selected = {
        "melondrop": ["classic", "limedash"],
        "opalkite": ["classic", "sodaframe"],
        "jellyberry": public + ["limedash", "sodaframe", "bluepin"],
        "rainbowflow": ["classic", "chunky", "cutout"],
        "shibapic": ["classic", "cutout", "drop"],
        "trexanim": ["classic", "dart", "chunky"],
        "puddinganim": ["classic", "pebble", "drop"],
    }
    selected.update({sid: ["classic"] for sid in build.CAT_SIDS})
    assert build.CAT_SIDS.isdisjoint(build.CLASSIC_ONLY)  # compatibility assets still generated
    for s in build.SCHEMES:
        sid = s["id"]
        offered = [x["id"] for x in build.visible_shapes(sid)]
        expected = selected.get(sid, ["classic"] if sid in build.CLASSIC_ONLY else public)
        assert offered == expected, (sid, offered, expected)
        for key in public + sorted(legacy):
            assert (sid in build.drawn(key)) == (key == "classic" or sid not in build.CLASSIC_ONLY)
        assert all(sid in build.drawn(key) for key in offered)
    for key in extra:
        owners = {"limedash": ["melondrop"], "sodaframe": ["opalkite"]}
        assert build.drawn(key) == ["jellyberry"] + owners.get(key, [])
        assert build.hdmini.shaped_cells("jellyberry@" + key) == ["arrow", "busy", "help", "person"]
    for sid, key in (("melondrop", "limedash"), ("opalkite", "sodaframe")):
        assert build.hue_kind(next(s for s in build.SCHEMES if s["id"] == sid)) is None
        for shape in public + sorted(legacy) + [key]:
            for role, _, _ in build.ROLES + build.EXTRA:
                if shape == "classic" or role in {"arrow", "busy", "help", "person"}:
                    assert build.final_motion(sid, role, build.shape_of(shape)), (sid, shape, role)
    for sid in ("glossycandy", "jellyberry"):
        assert build.hue_kind(next(s for s in build.SCHEMES if s["id"] == sid)) == (None if sid == "jellyberry" else "both")
        for key in public + sorted(legacy):
            assert sid in build.drawn(key)
            for role, _, _ in build.ROLES + build.EXTRA:
                own = build.final_motion(sid, role, build.shape_of(key))
                assert own or build.final_motion(sid, role)
    print(f"{len(build.SCHEMES)} menus, {len(selected)} curated, {len(legacy)} legacy")


if __name__ == "__main__":
    check()
