"""自动导入：解析油猴脚本下载的 __blhx__ 文件，移动到数据目录并登记 index.json。

文件名本身已编码目标路径（__blhx__<kind>@@<skey>@@<sid>@@...），
因此移动文件不依赖索引；索引只负责中文名与可识别性。
"""
from __future__ import annotations

import json
import os
import shutil
import time
from dataclasses import dataclass, field

PREFIX = "__blhx__"
KINDS = ("painting", "spine", "live2d", "thumb")


@dataclass
class ImportItem:
    src: str
    name: str
    kind: str | None = None
    skey: str = ""
    sid: str = ""          # 目标换装 id（和谐版已规范为 <base>_hx）
    key: str = ""
    rel: str = ""          # 相对数据目录的路径
    hx: bool = False
    error: str = ""        # 非空：格式无法识别
    ignored: bool = False  # 非 __blhx__ 文件 / 未完成下载
    size: int = 0


@dataclass
class Group:
    skey: str
    sid: str
    ship_known: bool = False
    skin_known: bool = False
    ship_name: str = ""
    skin_name: str = ""
    hx: bool = False
    files: list[ImportItem] = field(default_factory=list)


def _strip_hx(s: str) -> str:
    return s[:-4] if s.endswith("_hx") else s


def _is_hx(*parts: str) -> bool:
    return any(str(p).endswith("_hx") for p in parts)


def _valid_seg(s: str) -> bool:
    return bool(s) and s not in (".", "..") and not any(c in s for c in "/\\")


def parse_filename(name: str, src_dir: str = "") -> ImportItem:
    """解析油猴脚本的下载文件名。"""
    it = ImportItem(src=os.path.join(src_dir, name) if src_dir else name, name=name)
    try:
        it.size = os.path.getsize(it.src) if it.src and os.path.exists(it.src) else 0
    except OSError:
        pass
    if not name.startswith(PREFIX):
        it.ignored = True
        return it
    if name.endswith((".crdownload", ".part", ".tmp")):
        it.ignored = True
        return it
    parts = name[len(PREFIX):].split("@@")
    if len(parts) < 3:
        it.error = "文件名段数不足"
        return it
    kind = parts[0]
    if kind not in KINDS:
        it.error = f"未知资源类型「{kind}」"
        return it
    tail = parts[1:]
    if not all(_valid_seg(p) for p in tail):
        it.error = "路径段含非法字符"
        return it
    it.kind = kind
    skey_raw, sid_raw = tail[0], tail[1]

    if kind == "thumb":
        if len(tail) != 2:
            it.error = "缩略图路径段数不对"
            return it
        stem = os.path.splitext(sid_raw)[0]
        hx = _is_hx(stem)
        it.hx = hx
        it.skey = _strip_hx(skey_raw)
        it.sid = _strip_hx(stem) + ("_hx" if hx else "")
        it.rel = f"thumb/{it.skey}/{it.sid}.webp"
        return it

    if kind == "painting":
        if len(tail) != 3:
            it.error = "立绘路径段数不对"
            return it
        fname = tail[2]
        stem = os.path.splitext(fname)[0]
        hx = _is_hx(stem, sid_raw)
        it.hx = hx
        it.skey = _strip_hx(skey_raw)
        it.sid = _strip_hx(sid_raw) + ("_hx" if hx else "")
        it.rel = f"painting/{it.skey}/{it.sid}/{fname}"
        return it

    if len(tail) != 4:
        it.error = f"{kind} 路径段数不对"
        return it
    key_raw, fname = tail[2], tail[3]
    stem = os.path.splitext(fname)[0]
    hx = _is_hx(stem, key_raw, sid_raw)
    it.hx = hx
    it.skey = _strip_hx(skey_raw)
    it.sid = _strip_hx(sid_raw) + ("_hx" if hx else "")
    it.key = _strip_hx(key_raw) + ("_hx" if hx else "")
    it.rel = f"{kind}/{it.skey}/{it.sid}/{it.key}/{fname}"
    return it


def scan_source(src_dir: str, index: dict) -> dict:
    """扫描来源目录，返回 {items, groups, bad, ignored_count}。"""
    items: list[ImportItem] = []
    bad: list[ImportItem] = []
    ignored = 0
    try:
        names = sorted(os.listdir(src_dir))
    except OSError:
        names = []
    for name in names:
        p = os.path.join(src_dir, name)
        if not os.path.isfile(p):
            continue
        it = parse_filename(name, src_dir)
        if it.ignored:
            ignored += 1
            continue
        if it.error:
            bad.append(it)
            continue
        items.append(it)

    ships_by_key = {str(s.get("key")): s for s in (index or {}).get("ships", [])
                    if s.get("key")}
    groups_map: dict[tuple[str, str], Group] = {}
    for it in items:
        g = groups_map.setdefault((it.skey, it.sid),
                                  Group(skey=it.skey, sid=it.sid, hx=it.hx))
        g.files.append(it)
    for (skey, sid), g in groups_map.items():
        ship = ships_by_key.get(skey)
        g.ship_known = ship is not None
        if ship:
            g.ship_name = str(ship.get("name") or skey)
            g.skin_known = any(str(sk.get("id")) == sid for sk in ship.get("skins", []))
            if g.skin_known:
                sk = next(sk for sk in ship.get("skins", [])
                          if str(sk.get("id")) == sid)
                g.skin_name = str(sk.get("name") or sid)
        if not g.skin_name:
            g.skin_name = sid + ("·和谐" if g.hx else "")
    return {"items": items,
            "groups": sorted(groups_map.values(), key=lambda g: (g.skey, g.sid)),
            "bad": bad, "ignored_count": ignored}


def _png_size(path: str) -> tuple[int | None, int | None]:
    try:
        from PIL import Image
        with Image.open(path) as im:
            return im.width, im.height
    except Exception:
        return None, None


def _listdir(path: str) -> list[str]:
    try:
        return os.listdir(path)
    except OSError:
        return []


def _subdirs(path: str) -> list[str]:
    try:
        return [d for d in os.listdir(path) if os.path.isdir(os.path.join(path, d))]
    except OSError:
        return []


def build_skin_entry(data_dir: str, skey: str, sid: str,
                     skin_name: str, hx: bool = False) -> dict:
    """按落盘目录构造 index.json 的换装条目。"""
    thumb = f"thumb/{skey}/{sid}.webp"
    entry: dict = {
        "id": sid,
        "name": skin_name or (sid + ("·和谐" if hx else "")),
        "story": False,
        "thumb": thumb if os.path.exists(os.path.join(data_dir, thumb)) else None,
        "painting": [], "live2d": [], "spine": [],
    }
    pdir = os.path.join(data_dir, "painting", skey, sid)
    paints = []
    for fn in sorted(_listdir(pdir)):
        if not fn.lower().endswith(".png"):
            continue
        stem = fn[:-4]
        nobg = stem.endswith("_n") or "_n_" in stem or "无背景" in stem
        if hx and nobg:
            label = "无背景·和谐"
        elif hx:
            label = "和谐"
        elif nobg:
            label = "无背景"
        else:
            label = "默认"
        w, h = _png_size(os.path.join(pdir, fn))
        paints.append({"key": stem, "label": label,
                       "file": f"painting/{skey}/{sid}/{fn}", "w": w, "h": h})
    paints.sort(key=lambda x: (x["label"] != "默认", x["label"]))
    entry["painting"] = paints

    ldir = os.path.join(data_dir, "live2d", skey, sid)
    for key in sorted(_subdirs(ldir)):
        d = os.path.join(ldir, key)
        models = [n for n in _listdir(d) if n.endswith(".model3.json")]
        if models:
            entry["live2d"].append({
                "key": key, "label": "Live2D",
                "model": f"live2d/{skey}/{sid}/{key}/{models[0]}"})

    sdir = os.path.join(data_dir, "spine", skey, sid)
    for key in sorted(_subdirs(sdir)):
        d = os.path.join(sdir, key)
        names = _listdir(d)
        skels = sorted(n for n in names if n.endswith(".skel"))
        skel = None
        if len(skels) == 1:
            skel = skels[0]
        elif len(skels) > 1:
            same = key + ".skel"
            if same in skels:
                skel = same
        if not skel:
            continue
        atlas = skel[:-5] + ".atlas"
        pages = [n for n in names if n.lower().endswith(".png")]
        layers = []
        # 同一目录内成对的 B/T 双层骨架（如 qiershazhi_3B + qiershazhi_3T）
        base = skel[:-6] if skel.endswith("B.skel") else (
            skel[:-6] if skel.endswith("T.skel") else None)
        if base:
            b, t = base + "B.skel", base + "T.skel"
            if b in skels and t in skels:
                for s in (b, t):
                    a = s[:-5] + ".atlas"
                    if a in names:
                        layers.append({"skel": s, "atlas": a, "pages": pages})
        if not layers:
            if atlas in names:
                layers = [{"skel": skel, "atlas": atlas, "pages": pages}]
        if layers:
            entry["spine"].append({
                "key": key, "label": "和谐" if hx else "动态立绘",
                "dir": f"spine/{skey}/{sid}/{key}",
                "sets": [{"variant": "default", "layers": layers}]})
    return entry


def _allocate_ship_id(index: dict, skey: str) -> str:
    nums = []
    for s in index.get("ships", []):
        try:
            nums.append(int(str(s.get("id"))))
        except (ValueError, TypeError):
            pass
    return str(max(nums) + 1) if nums else f"X_{skey}"


def merge_into_index(index: dict, groups: list[Group], names: dict,
                     data_dir: str) -> tuple[dict, list[str]]:
    """把导入的分组合并进索引副本，返回 (新索引, 新增/更新的 ship_id 列表)。

    names: {(skey, sid): {"ship_name": ..., "skin_name": ...}}
    """
    out = json.loads(json.dumps(index or {"ships": []}))
    out.setdefault("ships", [])
    touched: list[str] = []
    for g in groups:
        key = (g.skey, g.sid)
        nm = names.get(key) or {}
        ship_name = (nm.get("ship_name") or "").strip() or g.ship_name or g.skey
        skin_name = (nm.get("skin_name") or "").strip() or g.skin_name
        ship = next((s for s in out["ships"] if str(s.get("key")) == g.skey), None)
        if ship is None:
            ship = {"id": _allocate_ship_id(out, g.skey), "key": g.skey,
                    "name": ship_name, "rarity": 0, "nationality": 0, "skins": []}
            out["ships"].append(ship)
        elif str(ship.get("name") or "").startswith(g.skey):
            ship["name"] = ship_name
        ship.setdefault("skins", [])
        skin = next((s for s in ship["skins"] if str(s.get("id")) == g.sid), None)
        entry = build_skin_entry(data_dir, g.skey, g.sid, skin_name, g.hx)
        if skin is None:
            ship["skins"].append(entry)
        else:
            # 已登记：补上缺失的 painting / spine / live2d 条目，不覆盖既有字段
            if skin_name and (not skin.get("name")
                              or str(skin["name"]).startswith(g.sid)):
                skin["name"] = skin_name
            known_p = {str(x.get("file")) for x in skin.get("painting", [])}
            for p in entry["painting"]:
                if p["file"] not in known_p:
                    skin.setdefault("painting", []).append(p)
            known_s = {str(x.get("dir")) for x in skin.get("spine", [])}
            for s in entry["spine"]:
                if s["dir"] not in known_s:
                    skin.setdefault("spine", []).append(s)
            known_l = {str(x.get("model")) for x in skin.get("live2d", [])}
            for l in entry["live2d"]:
                if l["model"] not in known_l:
                    skin.setdefault("live2d", []).append(l)
        sid_ship = str(ship["id"])
        if sid_ship not in touched:
            touched.append(sid_ship)
    return out, touched


def save_index(data_dir: str, new_index: dict) -> tuple[bool, str, str]:
    """原子写入 index.json（内容无变化不写盘、不产生备份）。返回 (ok, err, backup)。"""
    idx_path = os.path.join(data_dir, "index.json")
    text = json.dumps(new_index, ensure_ascii=False)
    try:
        old = None
        if os.path.exists(idx_path):
            with open(idx_path, encoding="utf-8") as f:
                old = f.read()
        if old == text:
            return True, "", ""
        bak = ""
        if old is not None:
            bak = idx_path + f".bak.{time.strftime('%Y%m%d_%H%M%S')}"
            shutil.copy2(idx_path, bak)
        tmp = idx_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, idx_path)
        return True, "", bak
    except Exception as e:
        return False, str(e), ""


def scan_unregistered_groups(data_dir: str, index: dict) -> list[Group]:
    """扫描磁盘上存在但 index.json 未完整登记的 (角色, 换装) 分组。

    与「素材健康检查」的检测口径一致：未登记换装、已登记换装的新增立绘/spine 目录、
    以及只有缩略图的未登记条目。返回的 Group.files 为空（文件已在数据目录，无需移动）。
    """
    ships_by_key = {str(s.get("key")): s for s in (index or {}).get("ships", [])
                    if s.get("key")}
    groups: list[Group] = []
    seen: set[tuple[str, str]] = set()

    def consider(skey: str, sid: str):
        key = (skey, sid)
        if key in seen:
            return
        seen.add(key)
        ship = ships_by_key.get(skey)
        skin = None
        if ship:
            skin = next((sk for sk in ship.get("skins", [])
                         if str(sk.get("id")) == str(sid)), None)
        need = skin is None
        if skin is not None:
            pdir = os.path.join(data_dir, "painting", skey, sid)
            known_p = {str(it.get("file")).replace("\\", "/")
                       for it in skin.get("painting", [])}
            for fn in _listdir(pdir):
                if fn.lower().endswith(".png") and f"painting/{skey}/{sid}/{fn}" not in known_p:
                    need = True
                    break
            if not need:
                sdir = os.path.join(data_dir, "spine", skey, sid)
                known_d = {str(it.get("dir")).replace("\\", "/")
                           for it in skin.get("spine", [])}
                for k in _subdirs(sdir):
                    if f"spine/{skey}/{sid}/{k}" not in known_d:
                        need = True
                        break
        if not need:
            return
        hx = sid.endswith("_hx") or str((skin or {}).get("name") or "").endswith("·和谐")
        groups.append(Group(
            skey=skey, sid=sid,
            ship_known=ship is not None, skin_known=skin is not None,
            ship_name=str((ship or {}).get("name") or skey),
            skin_name=str((skin or {}).get("name") or (sid + ("·和谐" if hx else ""))),
            hx=hx))

    for kind in ("painting", "spine"):
        root = os.path.join(data_dir, kind)
        for skey in _subdirs(root):
            for sid in _subdirs(os.path.join(root, skey)):
                consider(skey, sid)
    troot = os.path.join(data_dir, "thumb")
    for skey in _subdirs(troot):
        for fn in _listdir(os.path.join(troot, skey)):
            if fn.lower().endswith(".webp"):
                consider(skey, fn[:-5])
    return groups


def execute_import(src_dir: str, data_dir: str, index: dict,
                   groups: list[Group], names: dict,
                   progress_cb=None) -> dict:
    """移动文件并写索引。返回统计结果。"""
    os.makedirs(data_dir, exist_ok=True)
    moved, skipped_same, conflicts, failed = 0, 0, [], []
    all_items = [it for g in groups for it in g.files]
    for i, it in enumerate(all_items):
        if progress_cb:
            progress_cb(i, len(all_items), it.name)
        dst = os.path.join(data_dir, it.rel.replace("/", os.sep))
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            if os.path.exists(dst):
                try:
                    same = os.path.getsize(dst) == os.path.getsize(it.src)
                except OSError:
                    same = False
                if same:
                    os.remove(it.src)      # 内容一致，视为已导入，清理下载副本
                    skipped_same += 1
                else:
                    conflicts.append(it.rel)
                continue
            shutil.move(it.src, dst)
            moved += 1
        except Exception as e:
            failed.append(f"{it.name}: {e}")

    # 文件落盘后再生成索引：可按实际文件读取尺寸、扫描 spine/live2d 目录
    new_index, touched_ships = merge_into_index(index, groups, names, data_dir)
    index_ok, index_err, bak = save_index(data_dir, new_index)

    return {"moved": moved, "skipped_same": skipped_same,
            "conflicts": conflicts, "failed": failed,
            "index_ok": index_ok, "index_err": index_err,
            "backup": bak if index_ok and os.path.exists(bak) else "",
            "touched_ships": touched_ships,
            "new_index": new_index}
