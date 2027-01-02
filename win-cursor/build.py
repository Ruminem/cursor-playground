# SPDX-License-Identifier: Apache-2.0
"""art/ 의 구성표 그림으로 preview.html 과 dist/<구성표>/*.cur 를 다시 만든다.

사용법: python build.py

모양마다 그림 데이터는 data/<모양>/ 으로 따로 나간다 (index.json 과 구성표마다 한 파일 — split_data 참고).
preview.html 에는 기본 모양의 칸 정보와 처음 여는 구성표(START) 하나의 그림만 들어간다(목록 화살표는 arrows.json).
dist/ 의 커서 파일은 시안 페이지 버튼이 GitHub Pages 에서 내려받는다 (기본 모양은 dist/<구성표>/,
나머지는 dist/<모양>/<구성표>/). art/ 나 shapes/ 를 고치면 이걸 다시 돌리고 결과까지 커밋해야 웹에 반영된다.
"""
import ast
import base64
import contextlib
import hashlib
import json
import os
import pickle
import shutil
import subprocess
import sys
import time
import zlib
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import cat_tint
import shape as shapelib
import smooth as smoothlib
from make_cur import canvas_size, is_animated, is_row, read_hotspot, read_rate, split_frames, txt_to_ani, txt_to_cur, txt_to_png
# 고화질 구성표만 쓰는 것. 위 줄에 섞으면 그 줄이 build_one 의 해시에 들어 있어 100종을 다시 그린다
import hd as hdlib
import hdfx  # noqa: F401 — 이펙트 · 애니 20결을 hd.STYLES 에 등록한다(워커도 이 줄로 받는다)
import hdpet  # 고화질 펫 결(흰냥이). hd.render · hd.frames 를 감싸므로 워커도 이 줄로 받는다
import hdshape  # 이펙트 · 애니 결의 모양 화살표("<결>@<모양>"). hdpet 위에 한 겹 더 감싸므로 워커도 이 줄로 받는다
import hdmini  # 펫 결 모양 탭의 작은 화살표 칸(help · busy · person · pin). hdshape 위에 한 겹 더 감싸므로 워커도 이 줄로 받는다
import hdpic  # 그림 결(pic/<구성표>/ 의 포즈 PNG + hd 기호). hdmini 위에 한 겹 더 감싸므로 워커도 이 줄로 받는다
from make_cur import SIZES, curs_to_ani, pngs_to_cur

HERE = Path(__file__).parent
OCEAN = HERE / "ocean-motion"
OCEAN_SIDS = frozenset("bukanganim catsharkanim crabanim dolphinanim molaanim octopusanim otteranim pufferanim shrimpanim whalesharkanim".split())
CAT_NATIVE = OCEAN / "cat-native"
CAT_SIDS = frozenset("blackcatanim cheesecatanim mackerelcatanim norwegiancatanim whitecatanim tuxedocatanim calicocatanim siamesecatanim russianbluecatanim munchkincatanim".split())
STENCILS = HERE / ".stencils.pkl"   # 매끈한 모양의 스텐실. 빌드가 먼저 구워 두고 워커들이 읽어 나눠 쓴다

# 구성표 목록은 schemes.json 한 곳에 둔다 (install.ps1, handler.ps1 도 같은 파일을 읽음)
SCHEMES = json.loads((HERE / "schemes.json").read_text(encoding="utf-8"))
# 커서 모양 목록. 첫 번째가 기본(테마 그림 그대로)이고, 나머지는 smooth.py 가 그려 테마 색을 입힌다
SHAPES = json.loads((HERE / "shapes.json").read_text(encoding="utf-8"))
# 전용 모양은 공용 목록과 분리한다. 테마, 분류, 실제 원화가 모두 맞아야 추가한다.
COMMON = SHAPES[:]
SCOPED = {}
for scheme in SCHEMES:
    for option in scheme.get("extra_shapes", []):
        key = option["id"]
        if not (key.isascii() and key.isalpha() and key.islower() and len(key) <= 12) or any(s["id"] == key for s in COMMON):
            raise ValueError(key)
        if scheme["category"] != option["category"] or scheme.get("hd") not in hdpic.PICS:
            raise ValueError((key, scheme["id"]))
        if key not in SCOPED:
            SHAPES.append(option)
            SCOPED[key] = []
        style = scheme["hd"]
        for role in hdmini.shaped_cells(f"{style}@{key}"):
            asset = hdpic.PICS[style].dir / f"final-{key}-{role}.ani"
            if not asset.is_file():
                raise FileNotFoundError(asset)
        SCOPED[key].append(scheme["id"])
START = "hdclay"        # 시안 페이지가 처음 여는 구성표. 이것의 기본 모양 그림만 페이지에 박는다
# 구성표 → 재질. 빛을 어떻게 되받는지만 정하고 색은 그대로다 (smooth.MATERIALS)
MAT = {s["id"]: s.get("material") for s in SCHEMES}


def _sha(*blobs) -> str:
    h = hashlib.sha256()
    for b in blobs:
        h.update(b if isinstance(b, bytes) else b.encode())
    return h.hexdigest()[:16]


def version() -> str:
    """시안 페이지 제목 옆에 박는 표시. CHANGELOG 맨 위 버전 + 지금 커밋 7자.

    커밋이 같이 있어야 Pages 에 실린 것이 방금 민 것인지 눈으로 갈린다 — 버전만 적으면
    배포해도 글자가 그대로라 반영됐는지 알 수 없다"""
    ver = next((ln.split()[1] for ln in (HERE.parent / "CHANGELOG.md").read_text(encoding="utf-8").splitlines()
                if ln.startswith("## ")), "?")
    try:
        sha = subprocess.run(["git", "rev-parse", "--short=7", "HEAD"], cwd=HERE,
                             capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        sha = ""                      # git 없이 받은 사본. 버전만 적고 넘어간다
    return f"v{ver} · {sha}" if sha else f"v{ver}"


def _tree(path: Path) -> ast.Module:
    """주석·docstring 을 걷어 낸 구문 나무. 해시를 여기서 떠서 주석만 고친 커밋은 커서를 다시 그리지 않는다
    (2026-09-30 주석 한 줄 고친 8ce80f86 이 CI 에서 75종을 전부 다시 그렸다)"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and body \
                and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                and isinstance(body[0].value.value, str):
            node.body = body[1:] or [ast.Pass()]
    return tree


def _dump(nodes) -> str:
    return "\n".join(ast.dump(n) for n in nodes)      # 줄 번호는 안 들어간다 — 위에 줄을 더해도 그대로


def _reach(tree: ast.Module, roots: set[str]) -> list:
    """roots 에서 이름으로 닿는 맨 윗단 정의(함수·대입·import)만, 소스 차례대로.
    워커가 부르는 것만 해시에 넣으려고 — 시안 페이지·README·main 을 고쳐도 커서는 다시 그리지 않는다"""
    named: dict[str, list] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names = [node.name]
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names = [n.id for t in targets for n in ast.walk(t) if isinstance(n, ast.Name)]
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [(a.asname or a.name).split(".")[0] for a in node.names]
        else:
            continue
        for name in names:
            named.setdefault(name, []).append(node)
    seen, todo = set(), list(roots)
    while todo:
        for node in named.get(todo.pop(), ()):
            if id(node) not in seen:
                seen.add(id(node))
                todo += [n.id for n in ast.walk(node) if isinstance(n, ast.Name)]
    return [n for n in tree.body if id(n) in seen]


def _only_shape(tree: ast.Module, shape: str) -> ast.Module:
    """smooth.py 의 SHAPES 표에서 이 모양 줄만 남긴 나무 — 둥근 모양 숫자를 고치면 둥근 모양만 다시 그린다.
    smooth 는 SHAPES 를 늘 SHAPES[모양] 으로만 읽는다 (stencil_keys 의 목록 돌기는 스텐실 해시가 따로 본다)"""
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "SHAPES" for t in node.targets) \
                and isinstance(node.value, ast.Dict):
            keep = [(k, v) for k, v in zip(node.value.keys, node.value.values)
                    if isinstance(k, ast.Constant) and k.value == shape]
            node.value = ast.Dict(keys=[k for k, _ in keep], values=[v for _, v in keep])
    return tree


def _pet_files(path: Path, seen: list | None = None) -> list[Path]:
    """펫 모듈과 그것이 `from . import X` · `from .X import` 로 읽는 hdpet 형제 파일(냥이 틀 catkit 등)을 따라간다.
    __init__ 은 common 이 따로 넣고, 파일이 아닌 이름(register)은 건너뛴다 — 틀을 고치면 그 틀을 쓰는 펫만 다시 굽는다"""
    seen = [] if seen is None else seen
    if path not in seen:
        seen.append(path)
        if path not in _SIBLINGS:     # 펫 30종이 같은 틀(catkit 등)을 읽어 틀마다 수십 번 파싱하던 것을 한 번으로
            _SIBLINGS[path] = [path.parent / f"{m}.py" for n in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
                               if isinstance(n, ast.ImportFrom) and n.level == 1
                               for m in ([n.module] if n.module else [a.name for a in n.names])
                               if (path.parent / f"{m}.py").exists()]
        for f in _SIBLINGS[path]:
            _pet_files(f, seen)
    return seen


_SIBLINGS: dict[Path, list[Path]] = {}


def _hashes() -> tuple[dict, dict, str]:
    """(일감별 재료 해시 {"<모양>/<구성표>": …}, 따로 쓰는 표식 {"*stencil", "*data/<모양>"}, 시안 페이지 해시).
    지난번과 같은 일감은 건너뛴다.

    일감마다 그 일감이 실제로 읽는 것만 넣는다 — 구성표의 그림·schemes.json 줄, make_cur·shape,
    build.py 중 워커가 부르는 부분, 매끈한 모양이면 smooth.py(SHAPES 는 제 모양 줄만).
    코드는 주석·docstring 을 걷어 낸 구문 나무로 잰다. 코드 한 줄이 구성표 전부를 다시 그리게 하던 때는
    CI 미스가 잡 20분이 넘었다 (2026-10-03 run #219, 워커 시간 82분)"""
    # 파이썬·zlib 버전도 코드로 친다. PNG 바이트가 버전마다 달라서, 다른 파이썬이 만든 캐시를
    # 받으면(러너의 3.14 패치가 올라간 날 등) 섞이지 않고 전부 다시 그려야 한다 — 릴리스가 캐시를 쓴다
    env = _sha(sys.version, zlib.ZLIB_RUNTIME_VERSION)
    memo: dict = {}

    def dumped(path: Path, shape: str | None = None) -> str:
        # 파일 하나(모양을 주면 smooth.py 의 그 모양 줄만)의 dump 를 한 번만 뜬다. 고화질 일감마다 smooth.py 를 다시
        # 파싱해 한 번에 _tree 252번(그중 smooth.py 155번) · 10초였고, 이걸 수십 번 부르는 test_stamp 가 CI 12분이었다.
        # 메모는 부를 때마다 새로 — test_stamp 가 _tree 를 갈아 끼우고 다시 부른다
        if (path, shape) not in memo:
            tree = _tree(path)
            memo[path, shape] = _dump([tree if shape is None else _only_shape(tree, shape)])
        return memo[path, shape]
    tree = _tree(HERE / "build.py")
    base = _sha(env, *(dumped(HERE / n) for n in ("make_cur.py", "shape.py")),
                _dump(_reach(tree, {"build_one", "bake"})))
    code = {shp["id"]: base if shape_of(shp["id"]) is None
            else _sha(base, shp["id"], dumped(HERE / "smooth.py", shp["id"]))
            for shp in SHAPES}
    art = {s["id"]: _sha(json.dumps(s, sort_keys=True),
                         *(f.read_bytes() for f in sorted((HERE / "art" / s["id"]).iterdir())))
           for s in SCHEMES if not s.get("hd")}
    # 고화질은 그림이 코드(hd.py)라 그것과 커서 굽는 코드가 재료다. 기본 모양으로만 내서 기본 모양 키만 있다
    hd = _sha(env, *(dumped(HERE / n) for n in ("hd.py", "make_cur.py")),
              *(dumped(f) for f in sorted((HERE / "hdfx").glob("*.py"))),
              _dump(_reach(tree, {"build_hd"})))
    # 펫 결은 hdpet 폴더도 재료다. 다른 결에는 안 넣는다 — 감싼 render 가 그대로 지나가 바이트가 같고, 넣으면 흰냥이
    # 한 마리를 고칠 때 26종을 다시 굽는다. 펫끼리도 제 모듈만 넣는다 — 폴더째 넣던 때는 부캉이를 더하자 흰냥이도 다시 구웠다
    common = dumped(HERE / "hdpet" / "__init__.py")
    pet = {k: _sha(common, "\n".join(dumped(f) for f in _pet_files(Path(sys.modules[type(v).__module__].__file__))))
           for k, v in hdpet.PETS.items()}
    # 그림 결은 hdpic.py 와 pic/<결>/ 파일(포즈 PNG · cells.json)이 재료다 — 그 결에만 넣는다
    pic = {k: _sha(dumped(HERE / "hdpic.py"), *(f.read_bytes() for f in sorted(v.dir.iterdir())))
           for k, v in hdpic.PICS.items()}
    art |= {s["id"]: _sha(hd, *([pet[s["hd"]]] if s["hd"] in pet else []), *([pic[s["hd"]]] if s["hd"] in pic else []),
                          json.dumps(s, sort_keys=True))
            for s in SCHEMES if s.get("hd")}
    # Exact ocean assets are a separate worker and input hash, so untouched themes retain cached output.
    ocean_code = _dump(_reach(tree, {"build_ocean_one", "build_ocean_hd", "ocean_bit"}))
    for sid in sorted(OCEAN_SIDS):
        sources = [ocean_motion(sid, rid) for rid, _, _ in ROLES + EXTRA]
        art[sid] = _sha(art[sid], ocean_code, *(source.read_bytes() for source in sources))
    # Cat native inputs affect only these ten schemes, even when other themes share
    # the original procedural high-definition drawing code.
    legacy_cat_art = {sid: art[sid] for sid in CAT_SIDS}
    cat_code = _dump(_reach(tree, {"build_cat_hd", "cat_bit", "cat_hi"}))
    for sid in sorted(CAT_SIDS):
        art[sid] = _sha(art[sid], cat_code, *(cat_motion(sid, rid).read_bytes() for rid, _, _ in ROLES + EXTRA))
    # 펫 결의 모양 탭은 화살표 하나만 그 모양으로 굽는다(build_hd_shape). 펫 재료 + 그 모양 줄만 든 smooth.py + 굽는 코드 —
    # build_one 쪽 코드(code)는 안 넣는다. 넣으면 기존 구성표 코드를 고칠 때마다 흰냥이 모양 화살표를 다시 굽는다
    shaped = _dump(_reach(tree, {"build_hd_shape", "hd_bit"}))
    # 펫 결 모양 탭의 작은 화살표 칸은 hdmini 가 그린다 — 펫 모양 일감에만 넣는다(이펙트 결은 화살표뿐이라 안 지난다)
    mini = dumped(HERE / "hdmini.py")
    # 이펙트 결의 모양 화살표는 hdshape 가 그린다. 크기를 스티커(cutout) 줄에 맞추므로 그 줄도 재료다
    fxshape = _sha(*(dumped(HERE / n) for n in ("hdshape.py", "hdpet/__init__.py")),
                   dumped(HERE / "smooth.py", "cutout"))
    keys = {f"{shp['id']}/{sid}": (art[sid] if shape_of(shp["id"]) is None
                                   else _sha(legacy_cat_art.get(sid, art[sid]), shp["id"], shaped,
                                             dumped(HERE / "smooth.py", shp["id"]),
                                             *([fxshape] if hdshape.fx(HD[sid]) else []),
                                             *([mini] if HD[sid] in hdpet.PETS else []),
                                             *([fxshape] if HD[sid] in hdpic.PICS else [])))
            if sid in HD else _sha(code[shp["id"]], art[sid])
            for shp in SHAPES for sid in drawn(shp["id"])}
    marks = {"*stencil": _sha(env, dumped(HERE / "smooth.py"))}
    # 모양 데이터는 구성표 목록 차례까지 한 묶음이라 하나만 바뀌거나 빠져도 그 모양 data 를 다시 맞춘다.
    # data 파일을 나누고 쓰는 코드(부모가 돌린다)도 넣는다 — 빠졌을 때는 split_data 를 고쳐도 data 가 옛 꼴로 남았다
    writer = _dump(_reach(tree, {"write_data", "data_missing"}))
    for shp in SHAPES:
        marks[f"*data/{shp['id']}"] = _sha(writer, *(keys[f"{shp['id']}/{sid}"] for sid in drawn(shp["id"])),
                                             *(art[sid] for sid in sorted(CAT_SIDS) if shp["id"] != SHAPES[0]["id"] and sid in drawn(shp["id"])))
    # 버전 표시를 해시에 넣는다 — 커밋이 바뀌면 그림이 그대로여도 페이지를 다시 만들어야 한다.
    # 페이지를 짜는 코드와 모양 탭 이름(shapes.json)도 — 빠졌을 때는 커밋 전에 build() 를 고쳐 돌려도 페이지가 그대로였다
    return keys, marks, _sha(*keys.values(), (HERE / "preview.tpl.html").read_bytes(), version(),
                             _dump(_reach(tree, {"build"})), (HERE / "shapes.json").read_bytes(),
                             CAT_TINT_CORE, json.dumps(CAT_TINT_META, sort_keys=True))


# dist/ 안에 두면 CI 의 커서 파일 점검이 이걸 커서로 알고 열어 보다 실패한다
STAMP = HERE / ".build-stamp.json"
# 파일, 칸 이름, 브라우저가 이미지를 못 쓸 때의 기본 커서
ROLES = [
    ("arrow", "일반 선택", "default"),
    ("ibeam", "텍스트 선택", "text"),
    ("wait", "사용 중", "wait"),
    ("no", "사용할 수 없음", "not-allowed"),
    ("move", "이동", "move"),
    ("hand", "링크 선택", "pointer"),
]
# 나머지 11칸. 테마 화살표·모래시계에서 만든 것이지만 시안에는 여섯 칸처럼 카드(핫스팟·크기)로 펼친다 —
# 작은 그림으로만 보이던 때는 핫스팟이 어디인지 안 보였다
EXTRA = [
    ("help", "도움말 선택", "help"),
    ("busy", "백그라운드 작업", "progress"),
    ("cross", "정밀 선택", "crosshair"),
    ("pen", "필기", "default"),
    ("ns", "세로 크기 조정", "ns-resize"),
    ("we", "가로 크기 조정", "ew-resize"),
    ("nwse", "대각선 크기 조정 1", "nwse-resize"),
    ("nesw", "대각선 크기 조정 2", "nesw-resize"),
    ("up", "대체 선택", "default"),
    ("pin", "위치 선택", "default"),
    ("person", "사용자 선택", "default"),
]


# 모양이 건드리지 않는 칸들. 테마 색으로만 그린 기호(크기 조정 4종 등)와, 테마마다
# 하트·손가락·별로 다른 링크 칸. 링크는 테마의 표정이라 모양을 바꿀 때도 그대로 둔다
KEEP = {"ns", "we", "nwse", "nesw", "up", "cross", "pen", "hand"}
# 구성표가 schemes.json 의 keep 으로 더 붙드는 칸 — 해양 생물의 "사용 중"은 모래시계가 아니라 생물 그림이다.
# 모양 폴더에 파일이 없으면 받는 쪽이 기본 모양으로 넘어가는 약속은 KEEP 만의 것이라, 여기 칸은
# 모양 폴더에도 기본 모양과 같은 바이트로 쓴다 (build_one)
# 냥이 빼꼼(peek) 구성표는 화살표만 매끈한 모양으로 다시 그리고 나머지 칸은 기본 그림 그대로다 — 냥이가 하는 짓을
# 그린 칸이라 몸을 매끈하게 다시 그릴 데가 없다. 화살표는 gen 이 남긴 재료(_peek.*)로 smooth.peek_drawer 가 그린다
PEEK = {s["id"] for s in SCHEMES if s.get("peek")}
CAT_TINT_CORE = (HERE / "cat-tint.js").read_text(encoding="utf-8")
CAT_TINT_META = cat_tint.load_manifest(HERE / "cat-tint", CAT_NATIVE, CAT_SIDS,
                                       [rid for rid, _, _ in ROLES + EXTRA])

KEEPS = {s["id"]: KEEP | set(s.get("keep", ())) | ({r for r, _, _ in ROLES + EXTRA} - {"arrow"} if s["id"] in PEEK else set())
         for s in SCHEMES}
# 몸이 장마다 흔들리는 그림(헤엄) — 매끈한 모양의 번짐 테를 그 장 몸 밖에서만 뜬다 (smooth.samplers_of).
# 비율만으로 켜면 반짝이·폭죽 move 처럼 몸에서 튀는 것도 걸려서 표식을 단 구성표만
SWAYS = {s["id"] for s in SCHEMES if s.get("sway")}
# 고화질 구성표 {구성표: hd.py 재질}. art/ 의 txt 없이 hd.py 가 256 판에 그려 줄인 것을 dist 에 바로 굽는다(build_hd).
# 칸마다 일감 하나라 칸 하나만 고쳐도 그 재질 17칸을 다 다시 그린다 — 일감 해시는 구성표 단위다
HD = {s["id"]: s["hd"] for s in SCHEMES if s.get("hd")}
# 기본 모양으로만 내는 구성표(해양 생물 · 애니). 매끈한 모양으로 다시 그리지 않아 dist/<모양>/·data/<모양>/ 에
# 없고, 시안 페이지는 어느 모양 탭에서든 이것의 기본 그림을 보이고 적용 주소에 모양을 안 붙인다.
# 그래서 지금은 SWAYS 로 그릴 일이 없다 — 표식을 떼면 다시 그려진다.
# 이펙트 · 애니 20결은 schemes.json 에 표식이 있어도 모양 탭이 있다(화살표만, hdshape) — 그 줄은 고화질 일감 해시라
# 표식을 떼면 29종을 다시 굽는다. 그래서 표식 대신 여기서 뺀다
CLASSIC_ONLY = {s["id"] for s in SCHEMES if s.get("classic_only")} - {sid for sid, st in HD.items() if hdshape.fx(st)}
# 승인된 냥이 모션만 화면에 제공한다. 기존 모양 파일은 다시 만들거나 지우지 않는다.
# CLASSIC_ONLY 는 빌드 산출물 범위이며, PREVIEW_CLASSIC_ONLY 는 화면/다운로드 선택 범위다.
PREVIEW_CLASSIC_ONLY = CLASSIC_ONLY | CAT_SIDS
# 시안 페이지에는 64 판을 두 장에 한 장씩 싣는다(20장 · 장마다 1/15초, 한 바퀴는 커서와 같다).
# 20장으로도 갤럭시 사용 중 칸 하나가 base64 127KB 다(2026-10-11) — 40장이면 그 두 배쯤
HD_PX, HD_STEP = 64, 2
# 카드(128 CSS px) · 마우스 커서는 그 구성표를 볼 때 128 판(<구성표>.hd.json, write_hi)으로 갈아 낀다. 64 판을 2배로 늘려
# 흐렸다(2026-10-12). 페이지에 박는 START 그림과 목록 썸네일(arrows.json)은 64 그대로 — 128 이면 4배라 첫 화면이 늦다
HD_HI = 128
# 시안 페이지 색조 막대가 무엇을 돌리나. 없는 묶음은 "cursor"(커서뿐, 막대 하나가 전부). "char" 는 동물뿐이라 막대 하나,
# "both" 는 동물이 화살표를 들어서 막대 둘 — 화살표 칸 색은 gen/sea.mark 가 파랑 끝 비트로 갈라 둔다.
# schemes.json 줄에 달면 그 줄이 일감 해시에 들어가 50종을 다시 그리므로 묶음 이름으로 고른다
HUE_KINDS = {"해양 생물 · 애니": "char", "숲속 친구들 · 애니": "char",
             "냥이 · 애니": "both", "댕댕이 · 애니": "both", "짹짹이 · 애니": "both",
             "아기 공룡 · 애니": "both", "햄찌와 친구들 · 애니": "both", "말랑 간식 · 애니": "both"}


def hue_kind(s: dict) -> str | None:
    """구성표의 색조 막대 종류. 고화질은 하나다 — 256 판을 면적 평균으로 줄이면 파랑 끝 비트 표식이 안 산다.
    화살표를 든 펫 결 · 그림 결(cursor)만 둘이다 — 화살표 칸을 따로 그린 마스크로 줄인 뒤에 비트를 박는다(hdpet.rgba_bytes)"""
    # 승인된 고양이 ANI는 기존 렌더러의 색 분리 비트가 없는 완성 RGBA다.
    # 정확한 동물/기호 레이어가 준비되기 전까지 원본 색상만 제공한다.
    if s["id"] in CAT_SIDS:
        return "cat-cursor" if s["id"] in CAT_TINT_META else "none"
    # 완성된 단일 소재 ANI에는 동물과 기호를 가르는 비트 표식이 없다.
    if s["id"] in {"jellyberry", "melondrop", "opalkite"}:
        return None
    if s.get("hd"):
        return "both" if getattr(hdlib.STYLES.get(s["hd"]), "cursor", False) else None
    return HUE_KINDS.get(s["category"])


def drawn(shape_id: str) -> list[str]:
    """그 모양으로 그리는 구성표들. 테스트가 SCHEMES 를 갈아 끼우므로 부를 때마다 센다"""
    if shape_id in SCOPED:
        return [s["id"] for s in SCHEMES if s["id"] in SCOPED[shape_id]]
    return [s["id"] for s in SCHEMES if shape_id == SHAPES[0]["id"] or s["id"] not in CLASSIC_ONLY]


def shape_of(shape_id: str) -> str | None:
    """기본 모양이면 None (테마 그림을 그대로 쓴다), 아니면 smooth.py 에 넘길 모양 이름"""
    return None if shape_id == SHAPES[0]["id"] else shape_id


def art_raw(sid: str, rid: str) -> str:
    """구성표가 그린 그림 txt"""
    return (HERE / "art" / sid / f"{rid}.txt").read_text(encoding="utf-8")


def smooth_parts(sid: str, rid: str, shape: str, cache: dict) -> tuple[list[dict], int, list | None]:
    """매끈한 모양으로 이 칸을 그릴 재료 — (색을 뜰 프레임, rate, 얹을 기호)"""
    frames, _, rate = shapelib.read_art(art_raw(sid, rid))
    if rid in smoothlib.ROLES:
        return frames, rate, None
    # 화살표에 기호를 얹어 만든 칸(도움말·백그라운드 작업·위치·사용자)은 새 화살표에 그 기호를 다시 붙인다
    if sid not in cache:
        cache[sid] = shapelib.read_art(art_raw(sid, "arrow"))[0]
    aframes = cache[sid]
    use = [aframes[i % len(aframes)] for i in range(len(frames))]   # 프레임 수는 이 칸을 따른다
    bx, by, bw, bh = smoothlib.base_box(shape, "arrow")
    glyphs = shapelib.place(shapelib.glyph_of(use, frames),
                            shapelib.bbox([p for f in use for p in f]),
                            (bx, by, bx + bw - 1, by + bh - 1))
    return use, rate, glyphs


def _drawer(ats: dict | None, sid: str, rid: str, shape: str, frames: list[dict], glyphs: list | None):
    """이 칸의 drawer. ats 를 받았으면 거기서 꺼내거나 만들어 둔다 — 커서와 시안 데이터가 같은 그림을 나눠 쓰게.
    안 받았어도 여기서 만든다 — smooth 쪽이 대신 만들면 구성표를 몰라 sway 표식이 빠진다"""
    if sid in PEEK and rid == "arrow":
        if ats is None or rid not in ats:
            at = peek_drawer(sid, shape)
            if ats is None:
                return at
            ats[rid] = at
        return ats[rid]
    if ats is None:
        return smoothlib.drawer(shape, rid, frames, glyphs, MAT.get(sid), sid in SWAYS)
    if rid not in ats:
        ats[rid] = smoothlib.drawer(shape, rid, frames, glyphs, MAT.get(sid), sid in SWAYS)
    return ats[rid]


def peek_drawer(sid: str, shape: str):
    """냥이 빼꼼 화살표의 drawer. gen/sea.write_peek 가 남긴 재료 셋을 읽는다 — txt 는 그림 상자 왼쪽 위로 옮겨
    적혀 있어 핫스팟으로 화살표 끝 (1, 1) 기준 좌표를 되찾는다"""
    d = HERE / "art" / sid

    def layers_of(name):
        layers, hot, _ = shapelib.read_art((d / name).read_text(encoding="utf-8"))
        return [{(x - hot[0] + 1, y - hot[1] + 1): c for (x, y), c in f.items()} for f in layers]
    theme = shapelib.read_art((d / "_arrow.txt").read_text(encoding="utf-8"))[0][0]
    meta = json.loads((d / "_peek.json").read_text(encoding="utf-8"))
    # _front.txt 는 화살표 위에 얹는 동물 층(댕댕이 머리) — 있는 구성표만
    fronts = layers_of("_front.txt") if (d / "_front.txt").exists() else None
    return smoothlib.peek_drawer(shape, theme, layers_of("_peek.txt"), meta, fronts)


def page_bits(sid: str, rid: str, shape: str | None, cache: dict,
              ats: dict | None = None) -> tuple[list[bytes], int, int, int, int, int]:
    """시안 페이지에 넣을 (프레임별 PNG, 핫스팟 x, y, rate(ms), 폭, 높이)"""
    if shape is None or rid in KEEPS[sid]:
        raw = art_raw(sid, rid)
        src = canvas_size(raw)
        pngs = [txt_to_png(f, None, src) for f in split_frames(raw)]
        hx, hy = read_hotspot(raw) or (0, 0)
        rows = [r for r in split_frames(raw)[0].splitlines() if is_row(r)]
        rate = read_rate(raw)
        w, h = max(len(r) for r in rows), len(rows)
    else:
        frames, rate, glyphs = smooth_parts(sid, rid, shape, cache)
        at = _drawer(ats, sid, rid, shape, frames, glyphs)
        pngs, (hx, hy), (w, h) = smoothlib.page(shape, rid, frames, glyphs, MAT.get(sid), at)
    return pngs, hx, hy, rate * 1000 // 60, w, h


def uri_of(png: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(png).decode()


def _scanlines(png: bytes) -> tuple[int, bytes]:
    """우리 PNG(8비트 RGBA, 필터 0, IDAT 하나 이상)를 풀어 (폭, 필터 바이트째 행들)"""
    w, pos, idat = int.from_bytes(png[16:20], "big"), 8, b""
    while pos < len(png):
        n = int.from_bytes(png[pos:pos + 4], "big")
        if png[pos + 4:pos + 8] == b"IDAT":
            idat += png[pos + 8:pos + 8 + n]
        pos += 12 + n
    return w, zlib.decompress(idat)


def strip(pngs: list[bytes], ink: bool = False) -> tuple[str, list[int] | int]:
    """프레임들을 세로로 이은 PNG 한 장 (주소, 잉크 상자).

    프레임마다 따로 넣으면 PNG 머리·base64 앞머리만 한 장에 115바이트라 기본 모양 데이터가 5.1MB 였고,
    이으면 zlib 가 앞 프레임과 같은 줄을 찾아 줄여서 1.4MB 가 된다(매끈한 모양 24.4→10.8MB, 2026-09-24).
    페이지는 그림 주소를 바꿔 끼우지 않고 자리(background-position)만 옮겨서, 사파리가 프레임마다 그림을
    다시 풀며 깜빡이던 것도 없어진다.
    프레임 뒤마다 판의 1/8 만큼 투명한 줄을 둔다 — 매끈한 모양을 부드럽게 줄여 그리면 이웃 프레임의 가장자리
    줄이 번져 들어온다 (프레임 2만 8천 장 중 1만 9천 장이 맨 윗줄이나 맨 아랫줄에 색이 있다).
    ink 면 모든 프레임의 불투명(알파 > 8) 영역을 합친 [x0, y0, x1, y1, 판] 도 잰다 — 목록 썸네일 자리 맞춤용"""
    raws, w = [], 0
    for png in pngs:
        w, raw = _scanlines(png)
        assert all(raw[i] == 0 for i in range(0, len(raw), w * 4 + 1)), "필터 없는 PNG 만 이을 수 있다"
        raws.append(raw)
    gap = bytes((w * 4 + 1) * (w // 8))
    body = gap.join(raws) + gap
    tall = len(body) // (w * 4 + 1)

    def chunk(kind: bytes, data: bytes) -> bytes:
        return len(data).to_bytes(4, "big") + kind + data + zlib.crc32(kind + data).to_bytes(4, "big")

    ihdr = w.to_bytes(4, "big") + tall.to_bytes(4, "big") + bytes((8, 6, 0, 0, 0))
    uri = uri_of(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(body, 9)) + chunk(b"IEND", b""))
    if not ink:
        return uri, 0
    x0 = y0 = w
    x1 = y1 = -1
    for raw in raws:
        for y in range(w):
            row = raw[y * (w * 4 + 1) + 1:(y + 1) * (w * 4 + 1)]
            xs = [x for x in range(w) if row[x * 4 + 3] > 8]
            if xs:
                x0, x1, y0, y1 = min(x0, xs[0]), max(x1, xs[-1]), min(y0, y), max(y1, y)
    return uri, ([x0, y0, x1, y1, w] if x1 >= 0 else [0, 0, w - 1, w - 1, w])


def cursor_bytes(sid: str, rid: str, shape: str | None, cache: dict, ats: dict | None = None) -> tuple[bytes, str]:
    """dist 에 넣을 커서 파일 하나와 확장자"""
    if shape is None or rid in KEEPS[sid]:
        raw = art_raw(sid, rid)
        hot = read_hotspot(raw) or (0, 0)
        return (txt_to_ani(raw, hot), "ani") if is_animated(raw) else (txt_to_cur(raw, hot), "cur")
    frames, rate, glyphs = smooth_parts(sid, rid, shape, cache)
    at = _drawer(ats, sid, rid, shape, frames, glyphs)
    return smoothlib.cursor(shape, rid, frames, rate, glyphs, MAT.get(sid), at, 0 if sid in PEEK else None)


def favicon() -> str:
    """탭 아이콘. 직접 그린 분홍 화살표를 가운데 두고 꽉 채운 64px (저장소와 같은 Apache-2.0, 외부 아이콘 안 씀).
    그림은 `favicon.txt` — 분홍 구성표를 지울 때(2026-10-04) 그 화살표 한 장만 옮겨 살렸다"""
    text = (HERE / "favicon.txt").read_text(encoding="utf-8")
    head = [l for l in text.splitlines() if not is_row(l)]
    rows = [l for l in text.splitlines() if is_row(l)]
    w, h = max(len(r) for r in rows), len(rows)
    side = max(w, h) + 2
    left, top = (side - w) // 2, (side - h) // 2
    square = [""] * top + ["." * left + r for r in rows]
    png = txt_to_png("\n".join(head + square), 64, side)
    return "data:image/png;base64," + base64.b64encode(png).decode()


def tab_pic(shape: str | None) -> bytes:
    """모양 탭 단추 그림. 탭 아이콘 화살표 한 장을 그 모양으로 (기본 모양이면 그대로)"""
    raw = (HERE / "favicon.txt").read_text(encoding="utf-8")
    if shape is None:
        return txt_to_png(raw, None, canvas_size(raw))
    frames, _, _ = shapelib.read_art(raw)
    at = smoothlib.drawer(shape, "arrow", frames, None, None, False)
    return smoothlib.page(shape, "arrow", frames, None, None, at)[0][0]


# 메뉴 순서만 정한다. drawn() 및 dist/data 에는 호환용 모양도 계속 내보낸다.
MENU_ORDER = {
    "melondrop": ("classic", "limedash"),
    "opalkite": ("classic", "sodaframe"),
    "jellyberry": ("classic", "cutout", "dart", "chunky", "drop", "pebble", "limedash", "sodaframe", "bluepin"),
    "rainbowflow": ("classic", "chunky", "cutout"),
    "shibapic": ("classic", "cutout", "drop"),
    "trexanim": ("classic", "dart", "chunky"),
    "puddinganim": ("classic", "pebble", "drop"),
}


def visible_shapes(sid=None):
    """None은 공통 목록, *은 탭 전체, 테마 ID는 화면에 보일 순서."""
    options = {s["id"]: s for s in SHAPES if not s.get("legacy") and
               (s["id"] not in SCOPED or sid in SCOPED[s["id"]] or sid == "*")}
    if sid in PREVIEW_CLASSIC_ONLY:
        return [options["classic"]]
    order = MENU_ORDER.get(sid, tuple(options))
    if order[:1] != ("classic",) or len(order) != len(set(order)) or set(order) - options.keys():
        raise ValueError((sid, order))
    return [options[key] for key in order]


def shape_menus():
    return {s["id"]: [item["id"] for item in visible_shapes(s["id"])] for s in SCHEMES}


def shape_options():
    return [dict(id=s["id"], name=s["name"], desc=s["desc"], schemes=SCOPED.get(s["id"]))
            for s in visible_shapes("*")]


def build() -> str:
    css: dict[str, list[str]] = {}
    panels: list[str] = []
    data: dict[str, dict[str, list]] = {}
    groups: dict[str, list[str]] = {}
    for scheme in SCHEMES:
        sid, sname, sdesc = scheme["id"], scheme["name"], scheme["desc"]
        cards = []
        for rid, rlabel, fallback in ROLES + EXTRA:
            # 그림은 프레임을 이은 한 장(strip)으로 넘기고 페이지 스크립트가 카드에 깔고 자리를 옮긴다.
            # 카드에 미리 박아 두면 같은 그림이 페이지에 두 번 들어간다. CSS 커서 기본값은 첫 프레임
            if sid in OCEAN_SIDS:
                blob = ocean_motion(sid, rid).read_bytes()
                entry = ocean_bit(blob, rid, HD_PX)
                png, (cx, cy) = ani_frames(blob)[0][32]
                uri, where = uri_of(png), f"ocean-motion/{sid}/{rid}.ani"
            elif sid in CAT_SIDS:
                blob = cat_motion(sid, rid).read_bytes()
                entry = cat_bit(blob, rid)
                png, (cx, cy) = ani_frames(blob)[0][32]
                uri, where = uri_of(png), f"dist/{sid}/{rid}.ani"
            elif sid in HD:                             # 고화질은 build_hd 가 먼저 구워 둔 dist 에서 뜬다
                entry = hd_bit(sid, rid)
                png, (cx, cy) = ani_frames((HERE / "dist" / sid / f"{rid}.ani").read_bytes())[0][32]
                uri, where = uri_of(png), f"hd.py {HD[sid]} · {rid}"
            else:
                entry = data_bit(sid, rid, None, {})
                uri, (cx, cy), where = uri_of(page_bits(sid, rid, None, {})[0][0]), entry[1:3], f"art/{sid}/{rid}.txt"
            hx, hy, w, h = entry[1], entry[2], entry[5], entry[6]
            css.setdefault(sid, []).append(
                f'[data-scheme="{sid}"] .c-{rid},[data-scheme="{sid}"].c-{rid},.card.s-{sid}.c-{rid}'
                f"{{cursor:url({uri}) {cx} {cy},{fallback}}}"
            )
            data.setdefault(sid, {})[rid] = entry
            cards.append(f"""
        <article class="card s-{sid} c-{rid}" tabindex="0">
          <div class="stage" style="--hx:{hx};--hy:{hy}">
            <div class="sprite"></div>
            <span class="hot" aria-hidden="true"></span>
          </div>
          <div class="meta">
            <h3>{rlabel}</h3>
            <p><code>{where}</code></p>
            <p class="coords">{w}×{h} · hotspot <b>{hx},{hy}</b></p>
          </div>
        </article>""")
        search = " ".join((sid, sname, scheme["name_en"], scheme["category"], scheme["category_en"])).lower()
        groups.setdefault(scheme["category"], []).append(f"""
      <div class="pick-wrap" data-scheme-item="{sid}" data-search="{search}">
        <button type="button" class="pick c-hand" data-pick="{sid}" aria-pressed="false">
          <span class="thumb"></span>
          <span class="pick-body"><span class="pick-name">{sname}</span><span class="pick-desc" aria-hidden="true">{sdesc}</span></span>
        </button>
        <button type="button" class="star c-hand" data-star="{sid}" aria-pressed="false" title="즐겨찾기" aria-label="{sname} 즐겨찾기">★</button>
      </div>""")
        panels.append(f"""
    <div class="panel" data-panel="{sid}" hidden>
      <div class="desc-row">
        <p class="desc"><b>cursor-playground {sname}</b> — {sdesc}</p>
        <button type="button" class="register c-hand" data-apply="{sid}" data-name="{sname}">이 구성표 적용</button>
      </div>
      <div class="grid">{"".join(cards[:len(ROLES)])}</div>
      <div class="extras"><h4>나머지 11칸</h4><div class="grid">{"".join(cards[len(ROLES):])}</div></div>
    </div>""")

    # 모양 탭. 단추에 붙는 그림은 탭 아이콘 화살표(favicon.txt)를 그 모양으로 그린 것 — 첫 구성표의 화살표를 쓰던 때는
    # 첫 구성표가 art 없는 고화질이 되자(2026-10-11) 여기서 넘어졌다
    tabs = []
    for i, shp in enumerate(visible_shapes("*")):
        key = shp["id"]
        if key in SCOPED:
            src = final_motion(SCOPED[key][0], "arrow", key)
            pic = uri_of(ani_frames(src.read_bytes())[0][32][0])
        else:
            pic = uri_of(tab_pic(shape_of(key)))
        hidden = "" if shp in visible_shapes(START) else " hidden"
        tabs.append(f'<button{hidden} type="button" class="shape c-hand{" smooth" if i else ""}" role="tab" data-shape="{shp["id"]}"'
                    f' aria-selected="{"true" if i == 0 else "false"}"><i style="background-image:url({pic})"></i>{shp["name"]}</button>')

    # 기본 모양 그림도 다른 모양처럼 data/<기본>/ 로 내보내고, 페이지에는 칸 정보와 START 그림만 남긴다.
    # 전부 박던 때는 페이지가 gzip 1.3MB 라 폰 회선에서 그것을 다 받을 때까지 첫 화면이 안 떴다. 목록 화살표도
    # 페이지가 뜬 뒤 arrows.json 으로 받는다 — 박던 때는 이펙트 결마다 60–100KB 씩 1.5MB 가 첫 화면 앞에 섰다
    # CSS 커서도 START 것만 박고 나머지는 구성표를 볼 때 data/<기본>/<구성표>.css.json 으로 받는다. 전부 박던 때는
    # 107종 × 17칸 data URI 가 1.58MB(페이지 gzip 의 77%)라 폰 흉내 DCL 이 4.5초였다(2026-10-11)
    write_split(SHAPES[0]["id"], {"data": data, "css": {sid: "\n".join(rules) for sid, rules in css.items()}})
    data = {sid: {rid: e if sid == START else ["", *e[1:]] for rid, e in roles.items()}
            for sid, roles in data.items()}

    page = (
        (HERE / "preview.tpl.html").read_text(encoding="utf-8")
        .replace("/*START*/", json.dumps(START))
        .replace("<!--START_ID-->", START)   # #app 의 처음 구성표. 따옴표 없이 속성에 들어간다
        .replace("/*CLASSIC_ONLY*/", json.dumps(sorted(PREVIEW_CLASSIC_ONLY)))
        .replace("/*CAT_TINT_CORE*/", CAT_TINT_CORE)
        .replace("/*CAT_TINT_META*/", json.dumps(CAT_TINT_META, sort_keys=True, separators=(",", ":")))
        .replace("/*CAT_SIDS*/", json.dumps(sorted(CAT_SIDS)))
        .replace("/*HD*/", json.dumps({**HD, **{sid: "ocean-motion" for sid in OCEAN_SIDS}}, sort_keys=True))
        .replace("/*HUE_KIND*/", json.dumps({s["id"]: k for s in SCHEMES if (k := hue_kind(s))},
                                            sort_keys=True, separators=(",", ":")))
        .replace("/*KEEP*/", json.dumps(sorted(KEEP)))
        .replace("<!--SHAPES-->", "".join(tabs))
        .replace("/*LEGACY_SHAPES*/", json.dumps([s["id"] for s in SHAPES if s.get("legacy")]))
        .replace("/*SHAPE_MENUS*/", json.dumps(shape_menus(), separators=(",", ":")))
        .replace("/*SHAPE_LIST*/", json.dumps(shape_options(), ensure_ascii=False, separators=(",", ":")))
        .replace("/*CURSOR_CSS*/", "\n".join(css[START]))
        .replace("/*CURSOR_DATA*/", json.dumps(data, separators=(",", ":")))
        .replace("<!--FAVICON-->", favicon())
        .replace("<!--VERSION-->", version())
        .replace("<!--PICKER-->", "".join(
            f'<div class="group"><h3 class="group-name">{cat}</h3><div class="picker">{"".join(items)}</div></div>'
            for cat, items in groups.items()))
        .replace("<!--PANELS-->", "".join(panels))
    )
    head, body = page.split("</style>", 1)
    # 파일로 바로 열어도 한글이 깨지지 않게 charset 을 박는다
    return (
        '<!doctype html>\n<html lang="ko">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        "<!-- 자동 생성: python build.py 로 다시 만들 것. 고칠 때는 preview.tpl.html 을 고친다 -->\n"
        f"{head}</style>\n</head>\n<body>{body}</body>\n</html>\n"
    )


def data_bit(sid: str, rid: str, shape: str | None, cache: dict, ats: dict | None = None) -> list:
    """시안 데이터의 칸 하나. [스트립, 핫스팟 x, y, 대체 커서, rate, 폭, 높이, 프레임 수, 잉크 상자].
    잉크 상자는 화살표만 (나머지는 0)"""
    pngs, hx, hy, rate, w, h = page_bits(sid, rid, shape, cache, ats)
    uri, box = strip(pngs, rid == "arrow")
    fallback = next(f for r, _, f in ROLES + EXTRA if r == rid)
    return [uri, hx, hy, fallback, rate, w, h, len(pngs), box]


def splice(pieces: dict[str, dict], old: dict | None, sids: list[str]) -> dict:
    """구성표별 조각 {구성표: 칸들} 을 sids 차례로 이어 {"data": …} 로.
    old 를 주면 조각이 없는 구성표는 지난번 것을 그대로 옮긴다"""
    return {"data": {sid: pieces[sid] if sid in pieces else old["data"][sid] for sid in sids}}


def shape_data(shape_id: str, sids: list[str], old: dict | None) -> dict:
    """다른 모양의 페이지 데이터. 기본 모양이 preview.html 에 박혀 있는 것과 같은 구조.

    old 를 주면 sids 에 든 구성표만 새로 그리고 나머지는 지난번 것을 그대로 옮긴다."""
    shape, cache = shape_of(shape_id), {}
    pieces = {}
    for sid in drawn(shape_id):
        if old is None or sid in sids:
            pieces[sid] = {rid: data_bit(sid, rid, shape, cache) for rid, _, _ in ROLES + EXTRA}
            cache.pop(sid, None)
    return splice(pieces, old, drawn(shape_id))


def timed(fn, job) -> tuple:
    """일감 하나를 돌리고 (결과, 시작 시각, 끝 시각)을 돌려준다. 어디서 시간이 새는지 찍으려고"""
    t = time.time()
    got = fn(job)
    return got, t, time.time()


def _dur(s: float) -> str:
    return f"{int(s // 60)}분 {s % 60:.0f}초" if s >= 60 else f"{s:.0f}초"


def bake(key: tuple) -> tuple:
    """스텐실 하나를 굽는다 (워커에서). 값을 돌려보내 부모가 한 파일로 모은다"""
    return key, smoothlib.stencil(*key)


_stencils_loaded = False


def _load_stencils() -> None:
    """부모가 구워 둔 스텐실을 이 프로세스에 들인다. 프로세스마다 처음 한 번 (7ms).
    파일이 없으면 예전처럼 필요할 때 굽는다"""
    global _stencils_loaded
    if not _stencils_loaded and STENCILS.exists():
        smoothlib._cache.update(pickle.loads(STENCILS.read_bytes()))
        _stencils_loaded = True


def build_one(job: tuple[str, str, bool, bool]) -> tuple[int, tuple | None]:
    """(모양, 구성표) 하나. dist 커서 파일을 쓰고, 시안 데이터 조각을 만들어 돌려준다 (파일은 부모가 모아 쓴다).

    한 칸의 커서(32·64·128 판)와 시안 그림(20·40칸, 화살표는 60칸)은 20·40칸이 똑같은 그림이라
    drawer 하나로 나눠 그린다. data 를 모양마다 따로 일감으로 돌리던 때는 그게 워커 시간의 1/4이었다 (기준 PC, 2026-09-24)"""
    shape_id, sid, want_dist, want_data = job
    shape, cache = shape_of(shape_id), {}
    if shape is not None:
        _load_stencils()
    # 기본 모양은 dist/<구성표>/ 그대로 둔다 (이미 깔린 처리 스크립트가 그 주소를 쓴다)
    out = (HERE / "dist" if shape is None else HERE / "dist" / shape_id) / sid
    if want_dist:
        out.mkdir(parents=True, exist_ok=True)
    count, data = 0, {}
    for rid, _, _ in ROLES + EXTRA:
        ats: dict = {}                                  # 칸마다 새로 — 한 칸 그림만 들고 있게 (메모리)
        # 모양이 안 건드리는 칸은 기본 모양 파일과 바이트까지 같다. 두 번 쓰지 않고
        # 받는 쪽(handler.ps1, install.ps1)이 dist/<구성표>/ 것으로 넘어간다
        if want_dist and not (shape is not None and rid in KEEP):
            blob, ext = cursor_bytes(sid, rid, shape, cache, ats)
            (out / f"{rid}.{ext}").write_bytes(blob)
            count += 1
        if want_data:
            data[rid] = data_bit(sid, rid, shape, cache, ats)
    return count, (data if want_data else None)


def ocean_motion(sid: str, rid: str, shape: str | None = None) -> Path | None:
    if shape is not None or sid not in OCEAN_SIDS:
        return None
    source = OCEAN / sid / f"{rid}.ani"
    if not source.is_file():
        raise FileNotFoundError(source)
    return source


def build_ocean_one(job: tuple[str, str, bool, bool]) -> tuple[int, dict | None]:
    shape_id, sid, want_dist, want_data = job
    assert shape_of(shape_id) is None and sid in OCEAN_SIDS
    out = HERE / "dist" / sid
    if want_dist:
        out.mkdir(parents=True, exist_ok=True)
    data = {}
    count = 0
    for rid, _, _ in ROLES + EXTRA:
        blob = ocean_motion(sid, rid).read_bytes()
        if want_dist:
            (out / f"{rid}.ani").write_bytes(blob)
            count += 1
        if want_data:
            data[rid] = ocean_bit(blob, rid, HD_PX)
    return count, data if want_data else None


def build_ocean_hd(job: tuple[str, str]) -> int:
    sid, rid = job
    out = HERE / "dist" / sid
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{rid}.ani").write_bytes(ocean_motion(sid, rid).read_bytes())
    return 1


def cat_motion(sid: str, rid: str) -> Path:
    source = CAT_NATIVE / sid / f"{rid}.ani"
    if sid not in CAT_SIDS or not source.is_file():
        raise FileNotFoundError(source)
    return source


def build_cat_hd(job: tuple[str, str]) -> int:
    sid, rid = job
    out = HERE / "dist" / sid
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{rid}.ani").write_bytes(cat_motion(sid, rid).read_bytes())
    return 1


def final_motion(sid: str, rid: str, shape: str | None = None) -> Path | None:
    """승인된 그림 결 원화의 네이티브 내보내기. 미리보기와 설치가 같은 파일에서 나온다."""
    pic = hdpic.PICS.get(HD[sid])
    if pic:
        source = pic.dir / f"final-{shape or 'classic'}-{rid}.ani"
        if source.is_file():
            return source
    return None


def place_final_motion(sid: str, rid: str, out: Path, shape: str | None = None) -> bool:
    source = final_motion(sid, rid, shape)
    if source is None:
        return False
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{rid}.ani").write_bytes(source.read_bytes())
    return True


def build_hd(job: tuple[str, str]) -> int:
    """고화질 구성표의 (구성표, 칸) 하나를 dist/<구성표>/<칸>.ani 로 굽는다 (워커에서). 쓴 커서 파일 수를 돌려준다.
    안 움직이는 칸도 한 장짜리 .ani 다 — 받는 쪽(handler.ps1·CI)이 구성표마다 확장자 하나로 읽는다(schemes.json 의 animated).
    크기마다 256 판에서 따로 줄이지 않고 큰 판에서 이어 줄인다(hd.sizes) — 바이트는 같고 장마다 0.25→0.19초"""
    sid, rid = job
    if place_final_motion(sid, rid, HERE / "dist" / sid):
        return 1
    style = HD[sid]
    n, rate = hdlib.frames(style, rid)
    curs = []
    for k in range(n):
        img, (hx, hy) = hdlib.render(style, rid, k / n)
        curs.append(pngs_to_cur([(hdlib.png(hdlib.rgba_bytes(small, s), s, s), (hx * s // hdlib.N, hy * s // hdlib.N))
                                 for s, small in hdlib.sizes(img, SIZES).items()]))
    out = HERE / "dist" / sid
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{rid}.ani").write_bytes(curs_to_ani(curs, rate))
    return 1


def build_hd_shape(job: tuple[str, str]) -> int:
    """펫 결 · 이펙트 결의 (모양, 구성표) 하나 — 화살표와, 펫이면 작은 화살표 칸(hdmini.shaped_cells)을 그 모양으로
    dist/<모양>/<구성표>/<칸>.ani 에 굽는다 (워커에서). 나머지 칸은 안 쓴다 — 받는 쪽이 기본 모양 파일로 넘어간다.
    이펙트 결 모양 화살표는 hdshape 가, 작은 화살표는 hdmini 가 감싸 그린다.
    build_hd 를 고쳐 같이 굽지 않는 것은 그게 고화질 27종 해시에 들어가서다"""
    shape, sid = job
    style = f"{HD[sid]}@{shape}"
    out = HERE / "dist" / shape / sid
    out.mkdir(parents=True, exist_ok=True)
    rids = hdmini.shaped_cells(style)
    for rid in rids:
        if place_final_motion(sid, rid, out, shape):
            continue
        n, rate = hdlib.frames(style, rid)
        curs = []
        for k in range(n):
            img, (hx, hy) = hdlib.render(style, rid, k / n)
            curs.append(pngs_to_cur([(hdlib.png(hdlib.rgba_bytes(small, s), s, s), (hx * s // hdlib.N, hy * s // hdlib.N))
                                     for s, small in hdlib.sizes(img, SIZES).items()]))
        (out / f"{rid}.ani").write_bytes(curs_to_ani(curs, rate))
    return len(rids)


def build_hd_cell(unit: list) -> int:
    """CI 샤드가 굽는 고화질 칸 하나 — [모양, 구성표, 칸], 기본 모양이면 모양이 "" (워커에서).
    모양 일감은 칸 다섯(펫)이라 그 하나가 샤드의 꼬리라서 칸으로 쪼갠다. build_hd_shape 를 고치면 모양 화살표 150개의
    해시가 바뀌어 다 다시 구우므로, 그 함수를 그대로 부르되 칸 목록만 이 칸 하나로 잠깐 갈아 끼운다(hdmini 의 render 는
    shaped_cells 가 아니라 cells 를 본다). 이 함수는 일감 해시에 안 든다 — build_hd_shape 의 칸 고르는 법이 바뀌면 같이 볼 것"""
    shape, sid, rid = unit
    if not shape:
        return (build_ocean_hd if sid in OCEAN_SIDS else build_cat_hd if sid in CAT_SIDS else build_hd)((sid, rid))
    real = hdmini.shaped_cells
    hdmini.shaped_cells = lambda style: [rid]
    try:
        return build_hd_shape((shape, sid))
    finally:
        hdmini.shaped_cells = real


def split_shards(units: list, cost, most: int, per: float) -> list[list]:
    """고화질 칸들을 샤드로 나눈다 — 샤드마다 어림 비용이 per 안팎이 되게, 많아야 most 개. 큰 것부터 제일 가벼운
    샤드에 넣는다(LPT). 샤드 안에서도 큰 것부터 돌도록 그 차례로 둔다"""
    if not units:
        return []
    units = sorted(units, key=cost, reverse=True)
    n = max(1, min(most, len(units), -(-sum(map(cost, units)) // per)))
    shards, load = [[] for _ in range(int(n))], [0.0] * int(n)
    for u in units:
        i = load.index(min(load))
        shards[i].append(u)
        load[i] += cost(u)
    return shards


def ani_frames(blob: bytes) -> list[dict[int, tuple[bytes, tuple[int, int]]]]:
    """curs_to_ani 의 거꾸로 — 장마다 {크기: (PNG, 핫스팟)}. 우리가 구운 꼴(icon 조각마다 PNG 를 담은 .cur)만 읽는다"""
    le = lambda b: int.from_bytes(b, "little")
    pos = 12                                            # RIFF, 크기, ACON 다음
    while blob[pos:pos + 4] != b"LIST":
        n = le(blob[pos + 4:pos + 8])
        pos += 8 + n + n % 2
    end, pos, frames = pos + 8 + le(blob[pos + 4:pos + 8]), pos + 12, []   # LIST, 크기, fram 다음
    while pos < end:
        n = le(blob[pos + 4:pos + 8])
        cur, got = blob[pos + 8:pos + 8 + n], {}
        for i in range(le(cur[4:6])):
            e = cur[6 + 16 * i:22 + 16 * i]             # 폭, 높이, 색 수, 예약, 핫스팟 x, y, 길이, 자리
            got[e[0] or 256] = (cur[le(e[12:16]):le(e[12:16]) + le(e[8:12])], (le(e[4:6]), le(e[6:8])))
        frames.append(got)
        pos += 8 + n + n % 2
    return frames


def motion_rates(blob: bytes, count: int) -> list[int]:
    default, rates, pos = 0, None, 12
    while pos + 8 <= len(blob):
        tag = blob[pos:pos + 4]
        n = int.from_bytes(blob[pos + 4:pos + 8], "little")
        body = blob[pos + 8:pos + 8 + n]
        if tag == b"anih":
            default = int.from_bytes(body[28:32], "little")
        elif tag == b"rate":
            rates = [int.from_bytes(body[i:i + 4], "little") for i in range(0, n, 4)]
        pos += 8 + n + n % 2
    rates = rates or [default] * count
    assert len(rates) == count and all(t > 0 for t in rates)
    return rates


def flat_motion_png(png: bytes) -> bytes:
    """네이티브 원본 PNG 필터를 해제해 strip이 쓰는 필터 0 PNG로 정규화."""
    side, data = _scanlines(png)
    span = side * 4
    assert png[24:29] == bytes((8, 6, 0, 0, 0)) and len(data) == side * (span + 1)
    if not any(data[::span + 1]):
        return png
    prior, rows = bytearray(span), []
    for pos in range(0, len(data), span + 1):
        mode, row = data[pos], bytearray(data[pos + 1:pos + span + 1])
        assert 0 <= mode <= 4
        if mode:
            for i, value in enumerate(row):
                a, b, c = (row[i - 4] if i >= 4 else 0), prior[i], (prior[i - 4] if i >= 4 else 0)
                if mode == 1:
                    delta = a
                elif mode == 2:
                    delta = b
                elif mode == 3:
                    delta = (a + b) // 2
                else:
                    p = a + b - c
                    da, db, dc = abs(p - a), abs(p - b), abs(p - c)
                    delta = a if da <= db and da <= dc else b if db <= dc else c
                row[i] = (value + delta) & 255
        rows.append(row)
        prior = row
    return hdlib.png(b"".join(rows), side, side)


def ocean_bit(blob: bytes, rid: str, side: int = 32) -> list:
    frames = ani_frames(blob)
    assert len(frames) == 24
    ticks = motion_rates(blob, len(frames))
    uri, box = strip([flat_motion_png(f[side][0]) for f in frames], rid == "arrow")
    # Match every stored cursor size where a common 256px coordinate exists, as in native HD.
    hx, hy = (next((p / 8 for p in range(256) if all(p * z // 256 == f[1][axis] for z, f in frames[0].items())),
                   frames[0][64][1][axis] / 2) for axis in (0, 1))
    n, raw = _scanlines(flat_motion_png(frames[0][32][0]))
    ink = [(x, y) for y in range(n) for x in range(n)
           if raw[y * (n * 4 + 1) + 1 + x * 4 + 3] > 8]
    fallback = next(f for r, _, f in ROLES + EXTRA if r == rid)
    return [uri, hx, hy, fallback, ticks[0] * 1000 / 60,
            max(x for x, _ in ink) + 1, max(y for _, y in ink) + 1, len(frames), box, ticks]


def cat_bit(blob: bytes, rid: str) -> list:
    frames = ani_frames(blob)
    assert len(frames) == 48 and all(set(f) == {32, 64} for f in frames)
    ticks = motion_rates(blob, len(frames))
    assert sum(ticks) == 120
    uri, box = strip([flat_motion_png(f[64][0]) for f in frames], rid == "arrow")
    # Fractional compatibility metadata plus exact per-native-size values in cat_hi.
    hx, hy = (next((p / 8 for p in range(256) if all(p * z // 256 == f[1][axis] for z, f in frames[0].items())),
                   frames[0][32][1][axis]) for axis in (0, 1))
    n, raw = _scanlines(flat_motion_png(frames[0][32][0]))
    ink = [(x, y) for y in range(n) for x in range(n) if raw[y * (n * 4 + 1) + 1 + x * 4 + 3] > 8]
    fallback = next(f for r, _, f in ROLES + EXTRA if r == rid)
    return [uri, hx, hy, fallback, ticks[0] * 1000 / 60,
            max(x for x, _ in ink) + 1, max(y for _, y in ink) + 1, len(frames), box, ticks]


def cat_has_shape(sid: str, rid: str, shape: str | None) -> bool:
    # Keep the original alternate arrow and other shape-specific roles. Only
    # unchanged roles inherit the approved classic native animation.
    return bool(shape and (HERE / "dist" / shape / sid / f"{rid}.ani").exists())


def shaped_entry(sid: str, rid: str, shape: str) -> list:
    if sid in CAT_SIDS and not cat_has_shape(sid, rid, shape):
        return cat_bit(cat_motion(sid, rid).read_bytes(), rid)
    return hd_bit(sid, rid, shape)


def cat_hi(sid: str, shape: str | None = None) -> dict:
    data, native = {}, {}
    for rid, _, _ in ROLES + EXTRA:
        if cat_has_shape(sid, rid, shape):
            source = HERE / "dist" / shape / sid / f"{rid}.ani"
            frames = ani_frames(source.read_bytes())
            data[rid] = strip([f[HD_HI][0] for f in frames[::HD_STEP]], rid == "arrow")[0]
        else:
            frames = ani_frames(cat_motion(sid, rid).read_bytes())
            data[rid] = strip([flat_motion_png(f[64][0]) for f in frames], rid == "arrow")[0]
            native[rid] = [strip([flat_motion_png(f[32][0]) for f in frames])[0],
                           *frames[0][32][1], *frames[0][64][1]]
    return {"px": 64, "step": 1, "data": data, "native": native}


def hd_bit(sid: str, rid: str, shape: str | None = None) -> list:
    """고화질 구성표의 시안 데이터 칸 하나 — data_bit 과 같은 꼴. 다시 그리지 않고 build_hd 가 구운 dist 의 .ani 에서
    HD_PX 판을 HD_STEP 장마다 떠 온다. 핫스팟은 32칸 판 기준 소수(256 판 픽셀 / 8)라 페이지가 어느 크기로 줄여
    floor(값 × 크기 / 32) 해도 파일의 핫스팟과 같은 칸이 된다. 폭·높이는 32 판 첫 장에서 잉크가 닿는 칸 수.
    shape 를 주면 그 모양 폴더에 구운 칸(build_hd_shape, 화살표 · 작은 화살표 칸)을, 없는 칸은 기본 모양 것을 뜬다"""
    own = shape is not None and (HERE / "dist" / shape / sid / f"{rid}.ani").exists()
    style = f"{HD[sid]}@{shape}" if own else HD[sid]
    exact = final_motion(sid, rid, shape if own else None) is not None
    blob = (HERE / "dist" / (f"{shape}/{sid}" if own else sid) / f"{rid}.ani").read_bytes()
    frames = ani_frames(blob)
    shown = frames if exact else frames[::HD_STEP]
    uri, box = strip([flat_motion_png(f[HD_PX][0]) if exact else f[HD_PX][0] for f in shown], rid == "arrow")
    if exact:
        ticks = motion_rates(blob, len(frames))
        base_ms = ticks[0] * 1000 / 60
        # 256 기반 공통 핫스팟을 각 네이티브 크기에 역산. 불일치 시 32칸의 실측값.
        hx, hy = (next((p / 8 for p in range(256) if all(p * z // 256 == f[1][axis] for z, f in frames[0].items())),
                       frames[0][32][1][axis]) for axis in (0, 1))
    else:
        hx, hy = (v if v % 1 else int(v) for v in (round(v * hdlib.U) / hdlib.U for v in hdpet.hot(style, rid)))
        base_ms = hdlib.frames(style, rid)[1] * HD_STEP * 1000 // 60
    side, raw = _scanlines(flat_motion_png(frames[0][32][0]) if exact else frames[0][32][0])
    ink = [(x, y) for y in range(side) for x in range(side) if raw[y * (side * 4 + 1) + 1 + x * 4 + 3] > 8]
    fallback = next(f for r, _, f in ROLES + EXTRA if r == rid)
    result = [uri, hx, hy, fallback, base_ms,
              max(x for x, _ in ink) + 1, max(y for _, y in ink) + 1, len(shown), box]
    return result + [ticks] if exact else result


def data_dir(shape_id: str) -> Path:
    return HERE / "data" / shape_id


def split_data(whole: dict) -> dict[str, dict]:
    """모양 하나의 데이터를 페이지가 받는 파일들로 {파일 이름: 내용}.

    index.json 은 구성표마다 칸의 핫스팟·크기·프레임 수만(그림 자리는 빈 글자, 몇십 KB),
    arrows.json 은 구성표 전부의 화살표 그림(목록 썸네일), <구성표>.json 은 그 구성표의 칸 그림 전부.
    기본 모양이면 <구성표>.css.json 에 그 구성표의 CSS 커서 규칙도 따로 둔다 — 다른 모양 탭에서도 커서 몇 줄 때문에 기본 그림을 다 받지 않게.
    모양을 고르면 index 와 지금 구성표 하나만 받고 바로 바꾸고, 썸네일 그림은 그 뒤에 받는다 —
    한 파일(24MB)을 통째로 받던 때는 다 받고 나서야 바뀌었고, index 에 화살표를 같이 넣었을 때도
    gzip 2.4MB 라 폰 회선에서 2–3초 기다렸다"""
    index: dict[str, dict] = {}
    arrows: dict[str, str] = {}
    files: dict[str, dict] = {"index.json": {"data": index}, "arrows.json": {"data": arrows}}
    for sid, roles in whole["data"].items():
        index[sid] = {rid: ["", *e[1:]] for rid, e in roles.items()}
        arrows[sid] = roles["arrow"][0]
        files[f"{sid}.json"] = {"data": {rid: e[0] for rid, e in roles.items()}}
        if sid in whole.get("css", {}):              # 기본 모양만 — 구성표의 CSS 커서 규칙(build 가 페이지와 같이 씀)
            files[f"{sid}.css.json"] = {"css": whole["css"][sid]}
    return files


def read_data(shape_id: str) -> dict | None:
    """split_data 의 거꾸로. 지난번 파일들이 온전하지 않으면 None"""
    root = data_dir(shape_id)
    try:
        index = json.loads((root / "index.json").read_text(encoding="utf-8"))["data"]
        data = {}
        for sid, roles in index.items():
            one = json.loads((root / f"{sid}.json").read_text(encoding="utf-8"))
            data[sid] = {rid: [one["data"][rid], *e[1:]] for rid, e in roles.items()}
        return {"data": data}
    except (OSError, KeyError, ValueError):
        return None


def data_missing(shape_id: str) -> set[str] | None:
    """지난번 data/<모양>/ 에 없는 지금 구성표들 — 이것과 재료가 바뀐 구성표만 새로 그리면 된다.
    지난번 것을 못 읽으면 None (전부 그린다). 빠진 구성표는 splice 가 drawn 차례로 이어 붙이며 저절로 떨어진다.
    구성표 목록이 조금만 달라져도 None 이던 때는 한 종을 지워도 64종 × 매끈한 모양 10가지를 다시 그렸다"""
    old = read_data(shape_id)
    return None if old is None else set(drawn(shape_id)) - set(old["data"])


def hd_hi(sid: str, shape: str | None = None) -> dict[str, str]:
    """고화질 구성표의 카드 · 마우스 커서용 그림 {칸: 주소}. hd_bit 과 같은 장을 HD_HI 판으로 뜬다.
    64 판을 카드(128 CSS px)에 2배로 늘려 흐렸다(2026-10-12). hd_bit 의 "모양 폴더에 구운 칸이면 그것" 셈을
    따로 둔 것은 hd_bit 이 모양 화살표 일감 해시에 들어서다 — 고치면 모양 화살표 120개를 다시 굽는다"""
    got = {}
    for rid, _, _ in ROLES + EXTRA:
        src = HERE / "dist" / shape / sid / f"{rid}.ani" if shape else None
        if src is None or not src.exists():
            src = HERE / "dist" / sid / f"{rid}.ani"
        native = ocean_motion(sid, rid, shape)
        if native is not None:
            src = native  # preview can be written before the copy worker finishes
        exact = native is not None or final_motion(sid, rid, shape if shape and src.parent.parent.name == shape else None) is not None
        frames = ani_frames(src.read_bytes())
        got[rid] = strip([flat_motion_png(f[HD_HI][0]) if exact else f[HD_HI][0]
                          for f in (frames if exact else frames[::HD_STEP])])[0]
    return got


def write_hi(root: Path, shape_id: str, sids) -> set[str]:
    """고화질 구성표마다 <구성표>.hd.json(128 판)을 쓰고 그 파일 이름들을 돌려준다. 재료 .ani 보다 새것이고 판 크기 ·
    장 간격이 같으면 건너뛴다 — 페이지를 다시 만들 때마다(커밋마다) 49종을 다 뜨면 15초쯤 든다"""
    head = f'{{"px":{HD_HI},"step":{HD_STEP},'
    names = set()
    for sid in sids:
        if sid not in HD and sid not in OCEAN_SIDS:
            continue
        f = root / f"{sid}.hd.json"
        names.add(f.name)
        shape = None if shape_id == SHAPES[0]["id"] else shape_id
        srcs = [p for p in (HERE / "dist" / sid, HERE / "dist" / shape / sid if shape else None) if p and p.is_dir()]
        if sid in CAT_SIDS:
            # Native strips are 32/64 px, never fabricated 128 px source artwork.
            # The separate native map is lazy-loaded with this scheme only.
            newest = max(a.stat().st_mtime for p in [CAT_NATIVE / sid, *srcs] for a in p.glob("*.ani"))
            cathead = '{"px":64,"step":1,'
            if f.exists() and f.stat().st_mtime >= newest:
                with f.open(encoding="utf-8") as fh:
                    if fh.read(len(cathead)) == cathead:
                        continue
            f.write_text(json.dumps(cat_hi(sid, shape), separators=(",", ":")), encoding="utf-8", newline="\n")
            continue
        if sid in OCEAN_SIDS:
            srcs = [OCEAN / sid]
        newest = max(a.stat().st_mtime for p in srcs for a in p.glob("*.ani"))
        if f.exists() and f.stat().st_mtime >= newest:
            with f.open(encoding="utf-8") as fh:
                if fh.read(len(head)) == head:
                    continue
        f.write_text(head + json.dumps({"data": hd_hi(sid, shape)}, separators=(",", ":"))[1:], encoding="utf-8", newline="\n")
    return names


def write_split(shape_id: str, whole: dict) -> None:
    """split_data 를 data/<모양>/ 에 쓰고, 이번에 안 쓴 .json(지운 구성표의 것)은 지운다.
    남겨 두면 CI 캐시를 타고 Pages 에 계속 올라간다"""
    root = data_dir(shape_id)
    root.mkdir(parents=True, exist_ok=True)
    files = split_data(whole)
    for name, body in files.items():
        (root / name).write_text(json.dumps(body, separators=(",", ":")), encoding="utf-8", newline="\n")
    keep = set(files) | write_hi(root, shape_id, whole["data"])
    for f in root.glob("*.json"):
        if f.name not in keep:
            f.unlink()


def write_data(shape_id: str, pieces: dict[str, dict]) -> None:
    """모양 하나의 시안 페이지 데이터 data/<모양>/. 지난번 파일이 있으면 조각이 온 구성표만 갈아 끼운다.
    코드가 바뀌면 모든 구성표의 조각이 오므로(해시에 코드가 섞여 있다) 통째로 다시 쓰인다"""
    sids = drawn(shape_id)
    old = read_data(shape_id) if len(pieces) < len(sids) else None
    write_split(shape_id, splice(pieces, old, sids))
    # 한 파일에 다 넣던 때의 data/<모양>.json. 남겨 두면 Pages 에 모양마다 24MB 씩 그대로 올라간다
    (HERE / "data" / f"{shape_id}.json").unlink(missing_ok=True)


def prune() -> list[str]:
    """지금 목록에 없는 구성표·모양의 dist·data 폴더를 지운다. 기본 모양으로만 내는 구성표의 모양 폴더도. 지운 경로를 돌려준다.
    handler.ps1 은 적용할 때 받아 두므로 이미 쓰는 사람의 커서는 안 깨진다"""
    sids, shps = {s["id"] for s in SCHEMES}, {s["id"] for s in SHAPES}
    dist, data = HERE / "dist", HERE / "data"
    gone = [d for d in dist.glob("*/") if d.name not in sids | shps] if dist.is_dir() else []
    gone += [d for shp in shps - {SHAPES[0]["id"]} if (dist / shp).is_dir()
             for d in (dist / shp).glob("*/") if d.name not in drawn(shp)]
    gone += [d for d in data.glob("*/") if d.name not in shps] if data.is_dir() else []
    for d in gone:
        shutil.rmtree(d)
    # 모양 탭이 있는 고화질 구성표의 모양 폴더에는 build_hd_shape 가 굽는 칸(화살표 · 펫의 작은 화살표 칸)만 있어야 한다. 냥이·공룡·새가 픽셀 빼꼼이던 때
    # 모양 폴더에 기본 그림 바이트로 쓴 8칸(KEEPS)이 고화질로 바꾼 뒤에도 CI 캐시를 타고 남아, hd_bit·hd_hi·handler.ps1 이
    # 모양 폴더 것을 먼저 집어 옛 픽셀 그림이 나왔다(2026-10-12). 그 구성표의 128 판도 그 칸을 떠 갔으니 지워 다시 뜨게 한다 —
    # 그 파일이 없는 구성표는 빌드가 시안 데이터를 새로 뜬다
    olds = [f for shp in shps - {SHAPES[0]["id"]} for sid in set(HD) - CLASSIC_ONLY
            for f in (dist / shp / sid).glob("*.ani")
            if f.name not in {f"{r}.ani" for r in hdmini.shaped_cells(f"{HD[sid]}@{shp}")}]
    for f in olds:
        f.unlink()
        (data / f.parent.parent.name / f"{f.parent.name}.hd.json").unlink(missing_ok=True)
    return [str(d.relative_to(HERE)) for d in gone + olds]


def update_readme() -> None:
    """README 의 영어·한국어 구성표·모양 표를 schemes.json, shapes.json 으로 다시 채운다 (두 언어가 어긋나지 않게)"""
    path = HERE / "README.md"
    text = path.read_text(encoding="utf-8")
    for lang, name, desc, cat, head, shead in (
        ("en", "name_en", "desc_en", "category_en", "| Folder | Name | Style |", "| Id | Name | Look |"),
        ("ko", "name", "desc", "category", "| 폴더 | 이름 | 스타일 |", "| 아이디 | 이름 | 생김새 |"),
    ):
        rows, current = [], None
        for s in SCHEMES:
            if s[cat] != current:
                current = s[cat]
                rows += ["", f"**{current}**", "", head, "|---|---|---|"]
            where = f"hd.py {s['hd']}" if s.get("hd") else f"art/{s['id']}"
            rows.append(f"| `{where}` | {s[name]} | {s[desc]} |")
        start, end = f"<!-- schemes:{lang} -->", f"<!-- /schemes:{lang} -->"
        before, rest = text.split(start, 1)
        _, after = rest.split(end, 1)
        text = before + start + "\n".join(rows) + "\n\n" + end + after

        rows = ["", shead, "|---|---|---|"]
        for i, s in enumerate(visible_shapes()):
            where = "art/" if i == 0 else s["id"]
            rows.append(f"| `{where}` | {s[name]} | {s[desc]} |")
        start, end = f"<!-- shapes:{lang} -->", f"<!-- /shapes:{lang} -->"
        before, rest = text.split(start, 1)
        _, after = rest.split(end, 1)
        text = before + start + "\n".join(rows) + "\n\n" + end + after
    # 윈도우 기본값으로 쓰면 CRLF 가 되어 저장소(LF)와 매번 달라진다
    path.write_text(text, encoding="utf-8", newline="\n")


def done_keys(keys: dict, marks: dict, held: dict) -> dict:
    """넘어진 빌드에서 끝까지 쓴 것의 표식만 고른다. held 는 일감 퓨처들과 그사이 쓴 data·스텐실.
    고화질은 구성표의 칸이 다 끝나야, build_one 은 시안 데이터 조각을 기다리지 않거나 그 모양 data 를 다 쓴 것만 —
    조각이 파일에 안 닿았는데 표식을 남기면 다음 빌드가 그 구성표를 안 그려 data 에 옛 그림이 남는다"""
    ok = lambda f: f.done() and not f.cancelled() and f.exception() is None
    base, out, whole = SHAPES[0]["id"], {}, {}
    for f, (sid, _) in held["hd"].items():
        whole[sid] = whole.get(sid, True) and ok(f)
    out.update({f"{base}/{sid}": keys[f"{base}/{sid}"] for sid, good in whole.items() if good})
    for f, (shape_id, sid) in held["hdshape"].items():     # 시안 데이터 조각을 기다리면 그 모양 data 를 다 써야
        if ok(f) and (sid not in held["hdfresh"].get(shape_id, ()) or shape_id in held["wrote"]):
            out[f"{shape_id}/{sid}"] = keys[f"{shape_id}/{sid}"]
    for f, (shape_id, sid, _, piece) in held["jobs"].items():
        if ok(f) and (not piece or shape_id in held["wrote"]):
            out[f"{shape_id}/{sid}"] = keys[f"{shape_id}/{sid}"]
    out.update({f"*data/{s}": marks[f"*data/{s}"] for s in held["wrote"]})
    if held["stencil"]:
        out["*stencil"] = marks["*stencil"]
    return out


@contextlib.contextmanager
def keep_done(was: dict, keys: dict, marks: dict, held: dict):
    """빌드가 중간에 넘어져도 끝난 일감의 표식을 남긴다. 표식을 맨 끝에만 쓰던 때는 고화질 459칸을 36분 구운 뒤
    페이지 짜다 넘어져 다음 빌드가 그걸 통째로 다시 구웠다(2026-10-11). 풀보다 먼저 열어야 풀이 남은 일감을
    다 기다린 뒤에 여기로 온다"""
    try:
        yield
    except BaseException:
        done = done_keys(keys, marks, held)
        if done:
            STAMP.write_text(json.dumps({**was, **done}, indent=0), encoding="utf-8", newline="\n")
            print(f"넘어졌지만 끝난 것 {len(done)}개의 표식을 남김 — 다음 빌드는 나머지만 그린다", file=sys.stderr)
        raise


if __name__ == "__main__":
    import lowprio  # 굽기 워커를 '낮음 이하' 우선순위로(윈도우). 머리에 두면 그 줄이 일감 해시에 들어가 다 다시 굽는다
    clash = {s["id"] for s in SHAPES} & {s["id"] for s in SCHEMES}
    if clash:  # dist/<모양>/ 과 dist/<구성표>/ 가 같은 자리를 쓰게 된다
        raise SystemExit(f"모양 이름이 구성표 이름과 겹침: {sorted(clash)}")
    t0 = time.time()
    arg = lambda flag: sys.argv[sys.argv.index(flag) + 1] if flag in sys.argv else None
    workers = getattr(os, "process_cpu_count", os.cpu_count)() or 1   # ProcessPoolExecutor 기본값과 같다
    # CI 샤드(check.yml) — --plan-json 이 나눈 몫 하나만 dist 에 굽고 끝낸다. 표식·data·페이지는 모으는 잡(--baked)이 쓴다
    if arg("--shard") is not None:
        units = json.loads(Path(sys.argv[sys.argv.index("--shard") + 2]).read_text(encoding="utf-8"))["shards"][int(arg("--shard"))]
        busy = 0.0
        with lowprio.pool(workers) as pool:
            futs = {pool.submit(timed, build_hd_cell, u): u for u in units}
            for n, done in enumerate(as_completed(futs), 1):
                _, a, b = done.result()
                busy += b - a
                print(f"[{time.time() - t0:6.1f}초] {n}/{len(futs)} {'/'.join(x for x in futs[done] if x)} {b - a:.1f}초", flush=True)
        print(f"샤드 {arg('--shard')} · 칸 {len(units)}개 · 워커 시간 {_dur(busy)} · 전부 {time.time() - t0:.1f}초")
        raise SystemExit
    # 지난번 빌드가 남긴 표식. 재료가 그대로인 산출물은 다시 그리지 않는다.
    # CI 는 늘 빈 체크아웃이라 표식이 없어 전부 다시 만든다. 손으로 그러려면 --all
    # --plan 은 무엇을 다시 그릴지만 찍고 끝낸다 (아무것도 안 지우고 안 쓴다)
    keys, marks, page_key = _hashes()
    plan = "--plan" in sys.argv or "--plan-json" in sys.argv
    was = {} if "--all" in sys.argv else json.loads(STAMP.read_text()) if STAMP.exists() else {}
    force = set(filter(None, (arg("--force") or "").split(",")))
    was = {k: v for k, v in was.items() if k.split("/")[-1] not in force}
    # 샤드가 이미 구운 고화질 칸 — 다시 안 굽고 끝난 셈 친다(표식은 남긴다). 받은 dist 파일이 없으면 여기서 굽는다
    baked = {tuple(u) for sh in json.loads(Path(arg("--baked")).read_text(encoding="utf-8"))["shards"] for u in sh} \
        if arg("--baked") else set()
    for path in [] if plan else prune():
        print(f"[{time.time() - t0:5.1f}초] 목록에 없어 지움: {path}")

    held = {"hd": {}, "hdshape": {}, "hdfresh": {}, "jobs": {}, "wrote": set(), "stencil": False}   # 넘어지면 keep_done 이 여기서 끝난 것을 고른다
    with keep_done(was, keys, marks, held), lowprio.pool(workers) as pool:
        jobs_of, skipped = [], 0
        # 일감 차례를 정할 어림 값 — 그림 프레임 수. 움직이는 구성표 몇이 일의 대부분이다
        frames = {(s["id"], rid): len(split_frames(art_raw(s["id"], rid))) for s in SCHEMES if s["id"] not in HD
                  for rid, _, _ in ROLES + EXTRA}
        hd_jobs: list[tuple[str, str]] = []             # 고화질 (구성표, 칸). build_one 과 따로 돈다
        hd_shape_jobs: list[tuple[str, str]] = []       # 펫 결의 모양 화살표 (모양, 구성표)
        left: dict[str, int] = {}                       # 모양마다 남은 일감. 다 끝나면 한 줄 찍는다
        pieces: dict[str, dict] = {}                    # 시안 데이터를 새로 쓸 모양 → 구성표별 조각
        for shp in SHAPES:
            base = shp["id"] == SHAPES[0]["id"]
            root = HERE / "dist" if base else HERE / "dist" / shp["id"]
            sids = drawn(shp["id"])
            # 재료가 바뀐 일감. dist 는 여기에 "폴더가 없는 것"을 더하고, data 는 이 목록만 갈아 끼운다
            changed = {sid for sid in sids if was.get(f"{shp['id']}/{sid}") != keys[f"{shp['id']}/{sid}"]}
            stale = {sid for sid in sids if sid in changed or not (root / sid).is_dir()}
            skipped += len(sids) - len(stale)
            fresh: set[str] = set()                     # 시안 데이터 조각을 새로 그릴 구성표
            mark = f"*data/{shp['id']}"
            # 128 판이 없는 고화질 구성표 — prune 이 옛 칸과 같이 지웠다. 넘어져서 못 썼어도 다음 빌드가 다시 잡는다
            unhi = {sid for sid in sids if sid in HD and not (data_dir(shp["id"]) / f"{sid}.hd.json").exists()}
            if not base and (was.get(mark) != marks[mark] or not (data_dir(shp["id"]) / "index.json").exists() or unhi):
                missing = data_missing(shp["id"])
                # Native classic roles change shape-page data but not the old shape
                # files themselves. Recompute only cats' preview pieces when data is stale.
                native_fresh = CAT_SIDS if was.get(mark) != marks[mark] else set()
                fresh = set(sids) if missing is None else (changed | missing | unhi | native_fresh) & set(sids)
                if fresh:
                    pieces[shp["id"]] = {}
                elif plan:
                    print(f"{shp['id']}: 시안 데이터 다시 씀 (그리지 않고 지난 것을 옮김)")
                else:                                   # 구성표를 지웠거나 data 쓰는 코드만 바뀌었다 — 그릴 것 없이 다시 쓴다
                    write_data(shp["id"], {})
                    held["wrote"].add(shp["id"])
            # (모양 × 구성표) 하나가 일감 하나. 커서와 시안 데이터를 한 일감에서 같이 만든다.
            # 스텐실은 아래서 먼저 구워 나눠 쓰므로 잘게 쪼개도 다시 굽지 않는다.
            # 모양당 4묶음이던 때는 무거운 구성표(무지개 흐름·용암)가 한 묶음에 몰려 그 묶음이 2배 걸렸고,
            # 마지막 모양의 묶음만 남아 워커 8개가 20초 넘게 놀았다 (2026-09-24, 기준 PC 262초 중 22초)
            # 고화질은 칸 하나가 일감 하나다 — 움직이는 재질은 칸마다 40장이라 구성표 하나를 한 워커에 몰면 그 하나가 꼬리가 된다
            if base:
                hd_jobs += [(sid, rid) for sid in sorted(stale & set(HD)) for rid, _, _ in ROLES + EXTRA]
            else:                                       # 펫 결 · 이펙트 결만 모양 탭이 있다(classic_only 가 아닌 고화질) — 화살표 하나
                hd_shape_jobs += [(shp["id"], sid) for sid in sorted(stale & set(HD))]
                held["hdfresh"][shp["id"]] = fresh & set(HD)
            if plan and stale & set(HD):
                print(f"{shp['id']}: 고화질 {len(stale & set(HD))}종 " + ("칸마다" if base else "화살표만") + " — "
                      + " ".join(sorted(stale & set(HD))))
            mine = [(shp["id"], sid, sid in stale, sid in fresh) for sid in sids if (sid in stale or sid in fresh) and sid not in HD]
            if mine:
                left[shp["id"]] = len(mine)
                jobs_of += mine
                if plan:
                    print(f"{shp['id']}: 커서 {sum(j[2] for j in mine)}종 · 시안 데이터 {sum(j[3] for j in mine)}종"
                          f" (구성표 {len(sids)}종 중)" + ("" if len(mine) > 8 else " — " + " ".join(j[1] for j in mine)))
        # 고화질을 칸 단위로 — 기본 모양은 이미 칸 하나가 일감이고, 모양 일감은 칸으로 쪼갠다(build_hd_cell)
        cells = [("", sid, rid) for sid, rid in hd_jobs] + \
            [(shp, sid, rid) for shp, sid in hd_shape_jobs for rid in hdmini.shaped_cells(f"{HD[sid]}@{shp}")]
        if arg("--plan-json"):
            # 어림 비용 = 장 수 × 무게. 모양 화살표 칸은 장마다 기본 칸의 다섯 배쯤(trex 컨테이너 3.29초 · 0.66초, 2026-10-17).
            # 샤드 하나에 컨테이너 약 300초(장 600 몫) — 러너 4코어 · 컨테이너의 2.3배로 3분쯤. 많아야 16 (무료 동시 잡 20)
            weight = lambda u: hdlib.frames(f"{HD[u[1]]}@{u[0]}" if u[0] else HD[u[1]], u[2])[0] * (5 if u[0] else 1)
            shards = split_shards(cells, weight, 16, 600)
            Path(arg("--plan-json")).write_text(json.dumps({"shards": shards}), encoding="utf-8")
            print(f"고화질 칸 {len(cells)}개 → 샤드 {len(shards)}개 (어림 " + " · ".join(str(sum(map(weight, sh))) for sh in shards) + ")")
        if baked:
            done_cells = {c for c in cells if c in baked and (HERE / "dist" / c[0] / c[1] / f"{c[2]}.ani").exists()}
            hd_jobs = [(sid, rid) for sid, rid in hd_jobs if ("", sid, rid) not in done_cells]
            pre_shape = [j for j in hd_shape_jobs
                         if all((j[0], j[1], r) in done_cells for r in hdmini.shaped_cells(f"{HD[j[1]]}@{j[0]}"))]
            hd_shape_jobs = [j for j in hd_shape_jobs if j not in pre_shape]
            print(f"[{time.time() - t0:5.1f}초] 샤드가 구운 고화질 칸 {len(done_cells)}개 받음 · 여기서 구울 것 "
                  f"기본 {len(hd_jobs)} · 모양 일감 {len(hd_shape_jobs)}")
        if plan:
            print(f"다시 그릴 일감 {len(jobs_of)}개" + (f" · 고화질 칸 {len(hd_jobs)}개" if hd_jobs else "")
                  + (f" · 고화질 모양 화살표 {len(hd_shape_jobs)}개" if hd_shape_jobs else "")
                  + f" · 그대로 둘 구성표 {skipped}개 (모양별 합)"
                  + (" · 스텐실 다시 구움" if was.get("*stencil") != marks["*stencil"] else "")
                  + (" · 페이지 다시 만듦" if was.get("*page") != page_key else ""))
            raise SystemExit

        # 매끈한 모양의 스텐실(테마와 무관한 160벌)을 먼저 병렬로 구워 한 파일에 모은다. 워커마다 굽게 두면
        # 같은 것을 2.7배 다시 굽고, 그 값은 구성표 수와 무관해서 구성표를 줄여도 안 줄었다 (2026-09-20)
        # 스텐실은 테마와 무관해서 코드에만 기댄다 — 그림만 고쳤으면 다시 굽지 않는다
        if any(shape_of(j[0]) is not None for j in jobs_of) \
                and (was.get("*stencil") != marks["*stencil"] or not STENCILS.exists()):
            baked = dict(pool.map(bake, smoothlib.stencil_keys()))
            STENCILS.write_bytes(pickle.dumps(baked, protocol=pickle.HIGHEST_PROTOCOL))
            held["stencil"] = True
            print(f"[{time.time() - t0:5.1f}초] 스텐실 {len(baked)}벌 구움")
        # 오래 걸리는 것부터 넣는다 — 긴 것이 맨 뒤에 오면 그 하나가 꼬리가 된다. 그릴 프레임 수 순.
        # 매끈한 모양은 프레임마다 세 크기로 새로 칠해서 기본 모양보다 프레임당 몇 배 무겁다.
        # 시안 데이터만 그리는 일감은 한 크기 몫 (차례만 정하는 어림이라 정확할 필요는 없다)
        def cost(job):
            shape_id, sid, want_dist, _ = job
            smooth = shape_of(shape_id) is not None
            n = sum(frames[sid, rid] for rid, _, _ in ROLES + EXTRA if not (smooth and rid in KEEPS[sid]))
            return n * (3 if smooth and want_dist else 1)
        jobs_of.sort(key=cost, reverse=True)
        # 고화질 칸을 맨 앞에 넣는다 — 페이지가 그 그림을 이 칸들이 구운 dist 의 .ani 에서 떠서, 페이지를 짜기 전에
        # 다 끝나야 한다. 그동안 남는 워커는 뒤의 build_one 일감을 받는다. 움직이는 칸(40장)부터
        hd_cost = lambda j: hdlib.frames(HD[j[0]], j[1])[0]
        hd_jobs.sort(key=hd_cost, reverse=True)
        t_sub = time.time()
        hd_futs = {pool.submit(timed, build_ocean_hd if j[0] in OCEAN_SIDS else build_cat_hd if j[0] in CAT_SIDS else build_hd, j): j for j in hd_jobs}
        shape_cost = lambda j: sum(hdlib.frames(f"{HD[j[1]]}@{j[0]}", r)[0] for r in hdmini.shaped_cells(f"{HD[j[1]]}@{j[0]}"))
        shape_futs = {pool.submit(timed, build_hd_shape, j): j for j in hd_shape_jobs}
        jobs = {pool.submit(timed, build_ocean_one if j[1] in OCEAN_SIDS else build_one, j): j for j in jobs_of}
        held["hd"], held["hdshape"], held["jobs"] = hd_futs, shape_futs, jobs
        whole = sum(map(cost, jobs_of)) or 1            # 진행률은 이 어림 값의 합으로 센다
        total, made, spent, per_sid, got, step = 0, {}, {}, {}, 0, 1
        spans = []                                      # (시작, 끝) — 가동률과 꼬리를 잰다
        hd_whole = sum(map(hd_cost, hd_jobs)) + sum(map(shape_cost, hd_shape_jobs)) or 1
        hd_got, hd_step = 0, 1
        for done in as_completed([*hd_futs, *shape_futs]):
            count, a, b = done.result()
            spans.append((a, b))
            total += count
            if done in hd_futs:
                sid, rid = job = hd_futs[done]
                hd_got += hd_cost(job)
            else:
                _, sid = job = shape_futs[done]
                hd_got += shape_cost(job)
            per_sid[sid] = per_sid.get(sid, 0) + b - a
            spent["고화질"] = spent.get("고화질", 0) + b - a
            if hd_got * 10 >= hd_whole * hd_step:
                hd_step = hd_got * 10 // hd_whole + 1
                print(f"[{time.time() - t0:5.1f}초] 고화질 {hd_got * 100 // hd_whole}%"
                      f" · 칸 {len(spans)}/{len(hd_futs) + len(shape_futs)}"
                      + (f" · 워커 시간 {_dur(spent['고화질'])}" if hd_got == hd_whole else ""))
        # 펫 결의 모양 탭 시안 데이터 조각 — 화살표는 그 모양 폴더, 나머지 칸은 기본 모양 dist 에서 뜬다.
        # 그 모양에 build_one 일감이 없으면 여기서 data 를 쓴다(있으면 그 일감들이 끝날 때 같이 쓰인다)
        for shape_id, sids in held["hdfresh"].items():
            if not sids or shape_id not in pieces:
                continue
            for sid in sids:
                pieces[shape_id][sid] = {rid: shaped_entry(sid, rid, shape_id) for rid, _, _ in ROLES + EXTRA}
            if shape_id not in left:
                write_data(shape_id, pieces.pop(shape_id))
                held["wrote"].add(shape_id)
                print(f"[{time.time() - t0:5.1f}초] data/{shape_id}/ (고화질 {len(sids)}종)")

        out = HERE / "preview.html"                      # 그동안 이쪽에서는 페이지를 만든다
        if was.get("*page") != page_key or not out.exists() or not (data_dir(SHAPES[0]["id"]) / "index.json").exists():
            _load_stencils()                             # 모양 탭 아이콘도 매끈한 모양이다
            out.write_text(build(), encoding="utf-8", newline="\n")
            print(f"[{time.time() - t0:5.1f}초] {out.name} 만듦")
        for n, done in enumerate(as_completed(jobs), 1):
            (count, piece), a, b = done.result()
            spans.append((a, b))
            total += count
            shape_id, sid, _, _ = job = jobs[done]
            if piece is not None:
                pieces[shape_id][sid] = piece
            per_sid[sid] = per_sid.get(sid, 0) + b - a
            spent[shape_id] = spent.get(shape_id, 0) + b - a
            got += cost(job)
            left[shape_id] -= 1
            made[shape_id] = made.get(shape_id, 0) + count
            # 모양 하나가 다 끝났을 때 한 줄 (시안 데이터도 그때 쓴다), 그 사이엔 어림 진행률이 10% 넘을 때마다 한 줄
            if not left[shape_id]:
                what = f"{shape_id} 커서 {made[shape_id]}개"
                if shape_id in pieces:
                    what += f" · data/{shape_id}/" + ("" if len(pieces[shape_id]) == len(drawn(shape_id))
                                                          else f" (구성표 {len(pieces[shape_id])}종만)")
                    write_data(shape_id, pieces.pop(shape_id))
                    held["wrote"].add(shape_id)
                print(f"[{time.time() - t0:5.1f}초] {what} · 워커 시간 {_dur(spent[shape_id])}")
            if got * 10 >= whole * step and got < whole:
                step = got * 10 // whole + 1
                rest = sum(spent.values()) * (whole - got) / got / workers
                print(f"[{time.time() - t0:5.1f}초] 진행 {got * 100 // whole}% · 일감 {n}/{len(jobs)}"
                      f" · 커서 {total:,}개 · 남은 어림 {_dur(rest)}")
        if spans:
            # 가동률 = 워커들이 실제로 일한 시간 / (워커 수 × 걸린 시간). 꼬리 = 마지막 일감이 워커에 들어간
            # 뒤 처음 한 워커가 놀기 시작한 때부터 전부 끝날 때까지 — 차례 어림이 틀리면 여기가 길어진다
            last_in = max(a for a, _ in spans)
            end = max(b for _, b in spans)
            idle_from = min(b for _, b in spans if b >= last_in)
            busy = sum(b - a for a, b in spans)
            print(f"워커 {workers}개 · 일한 시간 합 {_dur(busy)} · 가동률 {busy * 100 / (workers * (end - t_sub)):.0f}%"
                  f" · 꼬리 {end - idle_from:.1f}초")
        if per_sid:
            top = sorted(per_sid.items(), key=lambda kv: -kv[1])[:5]
            print("무거운 구성표 (모양 전부 합친 워커 시간): " + " · ".join(f"{k} {_dur(v)}" for k, v in top))

    STAMP.write_text(json.dumps({**keys, **marks, "*page": page_key}, indent=0), encoding="utf-8", newline="\n")
    update_readme()
    print(f"dist/ 커서 {total}개 만듦 (그대로 둔 구성표 {skipped}개) · 전부 {time.time() - t0:.1f}초")
