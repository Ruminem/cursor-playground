# SPDX-License-Identifier: Apache-2.0
"""Versioned exact native visible-layer sidecars, never original animation replacements."""
import gzip
import hashlib
import json
from pathlib import Path

SIZES = (32, 64)
FRAMES = 48
HEADER = b"CTM1" + bytes((FRAMES, *SIZES, 0))
RAW_BYTES = 40 + 3 * FRAMES * sum(s*s for s in SIZES) * 4


def sha(data):
    return hashlib.sha256(data).hexdigest()


def load_manifest(root: Path, original: Path, sids, roles):
    """No manifest means the interim safeguard stays active. Partial manifests fail."""
    path = root / "manifest.json"
    if not path.is_file():
        if root.is_dir() and any(root.glob("*/*.ctm.gz")):
            raise ValueError("cat tint sidecars without complete manifest")
        return {}
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if set(manifest) != {"version", "schemes"} or manifest["version"] != 1:
        raise ValueError("cat tint manifest version")
    rows = manifest["schemes"]
    if set(rows) != set(sids) or any(set(rows[sid]) != set(roles) for sid in sids):
        raise ValueError("cat tint must cover every cat and role")
    wanted = {root/sid/(rid+".ctm.gz") for sid in sids for rid in roles}
    if set(root.glob("*/*.ctm.gz")) != wanted:
        raise ValueError("cat tint sidecar set mismatch")
    for sid, entries in rows.items():
        for rid, entry in entries.items():
            if set(entry) != {"ani_sha256", "sidecar_sha256", "gz_bytes", "native_frames_verified"}:
                raise ValueError(f"{sid}/{rid}: unexpected tint manifest fields")
            ani = (original/sid/(rid+".ani")).read_bytes()
            side = (root/sid/(rid+".ctm.gz")).read_bytes()
            if (sha(ani) != entry["ani_sha256"] or sha(side) != entry["sidecar_sha256"]
                    or len(side) != entry["gz_bytes"] or entry["native_frames_verified"] != 96
                    or len(side) > RAW_BYTES + 1024):
                raise ValueError(f"{sid}/{rid}: source binding/hash mismatch")
    return rows


def decode(compressed, ani_sha):
    """Fixed bounded header/length, exact source identity and per-pixel coverage."""
    import io
    with gzip.GzipFile(fileobj=io.BytesIO(compressed)) as f:
        data = f.read(RAW_BYTES + 1)
    if len(data) != RAW_BYTES or data[:8] != HEADER or data[8:40].hex() != ani_sha:
        raise ValueError("cat tint data size or ANI identity mismatch")
    at = 40
    layers = {}
    for size in SIZES:
        n=FRAMES*size*size*4
        base, animal, glyph = (data[at+i*n:at+(i+1)*n] for i in range(3))
        if any(a+g != b for a,g,b in zip(animal[3::4],glyph[3::4],base[3::4])):
            raise ValueError("cat tint coverage mismatch")
        layers[size] = (base, animal, glyph)
        at += 3*n
    return layers
