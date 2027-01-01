"""数据目录扫描：判断哪些角色/换装**真正有可用素材**。

- 元数据（中文名/稀有度/阵营/换装名）仍来自 index.json
- 「有没有」以磁盘实际文件为准
- 索引里没有的角色（手动导入）也能扫出来，用拼音显示
"""
from __future__ import annotations

import json
import os
import shutil
import time

CACHE_NAME = "scan_cache.json"


def _listdir(path: str) -> list[str]:
    try:
        return os.listdir(path)
    except Exception:
        return []


def _subdirs(path: str) -> list[str]:
    return [d for d in _listdir(path) if os.path.isdir(os.path.join(path, d))]


def skin_has_asset(data_dir: str, skey: str, skin: dict) -> bool:
    """该换装是否有任何一种可渲染素材。"""
    sid = skin.get("id")
    for it in skin.get("painting", []):
        if os.path.exists(os.path.join(data_dir, "painting", skey, sid,
                                       f"{it.get('key')}.png")):
            return True
    for it in skin.get("live2d", []):
        d = os.path.join(data_dir, "live2d", skey, sid, str(it.get("key")))
        if os.path.isdir(d):
            names = _listdir(d)
            if (any(n.endswith(".model3.json") for n in names)
                    and any(n.endswith(".moc3") for n in names)):
                return True
    for it in skin.get("spine", []):
        d = os.path.join(data_dir, "spine", skey, sid, str(it.get("key")))
        if not os.path.isdir(d):
            continue
        names = set(_listdir(d))
        for st in it.get("sets", []):
            for layer in st.get("layers", []):
                if layer.get("skel") in names and layer.get("atlas") in names:
                    if any(p in names for p in layer.get("pages", [])):
                        return True
    return False


def scan(data_dir: str, index: dict) -> dict:
    """扫描数据目录，返回可用角色/换装映射。"""
    ships: dict[str, list[str]] = {}
    known_keys: set[str] = set()
    for ship in index.get("ships", []):
        skey = ship.get("key")
        if not skey:
            continue
        known_keys.add(skey)
        skins = [str(sk.get("id")) for sk in ship.get("skins", [])
                 if skin_has_asset(data_dir, skey, sk)]
        if skins:
            ships[str(ship.get("id"))] = skins

    # 索引外的角色（手动导入）
    extra: dict[str, set[str]] = {}
    for kind in ("painting", "live2d", "spine"):
        for skey in _subdirs(os.path.join(data_dir, kind)):
            if skey in known_keys:
                continue
            extra.setdefault(skey, set()).update(_subdirs(os.path.join(data_dir, kind, skey)))

    return {"ships": ships,
            "extra": {k: sorted(v) for k, v in extra.items()},
            "scanned_at": time.time()}


def build_synthetic_ship(data_dir: str, skey: str, skin_ids: list[str]) -> dict | None:
    """为索引里没有的角色构造一个"合成"条目（名称用拼音）。"""
    skins = []
    for sid in sorted(skin_ids):
        e = {"id": sid, "name": sid, "story": False, "thumb": None,
             "painting": [], "live2d": [], "spine": []}
        t = os.path.join("thumb", skey, f"{sid}.webp")
        if os.path.exists(os.path.join(data_dir, t)):
            e["thumb"] = t.replace(os.sep, "/")
        pdir = os.path.join(data_dir, "painting", skey, sid)
        for fn in _listdir(pdir):
            if fn.lower().endswith(".png"):
                e["painting"].append({"key": fn[:-4], "label": "",
                                      "file": f"painting/{skey}/{sid}/{fn}",
                                      "w": None, "h": None})
        ldir = os.path.join(data_dir, "live2d", skey, sid)
        for key in _subdirs(ldir):
            m = [n for n in _listdir(os.path.join(ldir, key))
                 if n.endswith(".model3.json")]
            if m:
                e["live2d"].append({"key": key, "label": "",
                                    "model": f"live2d/{skey}/{sid}/{key}/{m[0]}"})
        sdir = os.path.join(data_dir, "spine", skey, sid)
        for key in _subdirs(sdir):
            names = _listdir(os.path.join(sdir, key))
            skels = [n for n in names if n.endswith(".skel")]
            skel = None
            if len(skels) == 1:
                skel = skels[0]
            elif len(skels) > 1:
                same = key + ".skel"
                if same in names:
                    skel = same       # 目录里混有多套骨架（如原版+和谐）时优先取与目录同名的
            if skel is None:
                continue              # 无法确定主骨架（歧义）：跳过，避免随机取错
            e["spine"].append({
                "key": key, "label": "", "dir": f"spine/{skey}/{sid}/{key}",
                "sets": [{"variant": "default", "layers": [{
                    "skel": skel, "atlas": skel[:-5] + ".atlas",
                    "pages": [n for n in names if n.lower().endswith(".png")]}]}]})
        if e["painting"] or e["live2d"] or e["spine"]:
            skins.append(e)
    if not skins:
        return None
    return {"id": f"X_{skey}", "key": skey, "name": skey, "rarity": 0,
            "nationality": 0, "skins": skins}


def load_cache(data_dir: str) -> dict | None:
    p = os.path.join(data_dir, CACHE_NAME)
    if not os.path.exists(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def save_cache(data_dir: str, data: dict) -> None:
    try:
        with open(os.path.join(data_dir, CACHE_NAME), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
    except Exception:
        pass


# ---------------------------------------------------------------- 缓存清理
def dir_size(path: str) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for fn in files:
            try:
                total += os.path.getsize(os.path.join(root, fn))
            except Exception:
                pass
    return total


def find_bake_caches(data_dir: str) -> tuple[list[str], list[str]]:
    """返回 (全部 .spbk, 孤儿 .spbk[对应 skel 已不存在])。"""
    root = os.path.join(data_dir, "spine_cache")
    all_caches: list[str] = []
    orphans: list[str] = []
    if not os.path.isdir(root):
        return all_caches, orphans
    for dirpath, _dirs, files in os.walk(root):
        for fn in files:
            if not fn.endswith(".spbk"):
                continue
            full = os.path.join(dirpath, fn)
            all_caches.append(full)
            rel = os.path.relpath(full, root)          # <skey>/<sid>/<key>.spbk
            parts = rel.split(os.sep)
            if len(parts) < 3:
                orphans.append(full)
                continue
            skey, sid, key = parts[0], parts[1], os.path.splitext(parts[2])[0]
            skel_dir = os.path.join(data_dir, "spine", skey, sid, key)
            if not os.path.isdir(skel_dir) or not any(
                    n.endswith(".skel") for n in _listdir(skel_dir)):
                orphans.append(full)
    return all_caches, orphans


def find_part_files(data_dir: str) -> list[str]:
    out = []
    for dirpath, _dirs, files in os.walk(data_dir):
        for fn in files:
            if fn.endswith(".part"):
                out.append(os.path.join(dirpath, fn))
    return out


def remove_files(paths: list[str]) -> int:
    freed = 0
    for p in paths:
        try:
            freed += os.path.getsize(p)
            os.remove(p)
        except Exception:
            pass
    return freed


def remove_dir(path: str) -> int:
    if not os.path.isdir(path):
        return 0
    size = dir_size(path)
    shutil.rmtree(path, ignore_errors=True)
    return size
