"""资源库：读取数据目录的 index.json，解析角色/换装到可渲染规格。"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

NATIONALITY = {
    1: "白鹰", 2: "皇家", 3: "重樱", 4: "铁血", 5: "东煌", 6: "撒丁",
    7: "北联", 8: "鸢尾", 9: "维希", 10: "郁金", 11: "晶环",
}
RARITY = {1: "白", 2: "蓝", 3: "紫", 4: "金", 5: "彩"}

KIND_LABEL = {"live2d": "Live2D", "spine": "动态立绘", "static": "静态立绘"}


@dataclass
class RenderSpec:
    kind: str                      # live2d / spine / static
    path: str                      # live2d: model3.json；spine: 目录；static: png
    label: str = ""
    extra: dict = field(default_factory=dict)
    background: str | None = None  # 背景图（立绘原图，用于模糊背景）
    ship_name: str = ""
    skin_name: str = ""
    ship_id: str = ""              # per-skin 调整（缩放/偏移/fit）按此键记忆
    skin_id: str = ""


class Library:
    def __init__(self, data_dir: str):
        self.data_dir = data_dir
        self.index: dict = {}
        self._ships: dict[str, dict] = {}
        p = os.path.join(data_dir, "index.json")
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                self.index = json.load(f)
            for s in self.index.get("ships", []):
                self._ships[str(s["id"])] = s

    def add_ship(self, entry: dict) -> None:
        """追加一个索引外的角色条目（手动导入的素材）。"""
        self._ships[str(entry["id"])] = entry

    # ---------------------------------------------------------------- 查询
    def ships(self) -> list[dict]:
        return list(self._ships.values())

    def ship(self, ship_id: str) -> dict | None:
        return self._ships.get(str(ship_id))

    def skins(self, ship_id: str) -> list[dict]:
        s = self.ship(ship_id)
        return s.get("skins", []) if s else []

    def skin(self, ship_id: str, skin_id: str) -> dict | None:
        for sk in self.skins(ship_id):
            if str(sk.get("id")) == str(skin_id):
                return sk
        return None

    def abs_path(self, rel: str) -> str:
        return os.path.join(self.data_dir, rel.replace("/", os.sep))

    def exists(self, rel: str | None) -> bool:
        return bool(rel) and os.path.exists(self.abs_path(rel))

    def spine_skels(self, ship_id: str, skin_id: str) -> tuple[list[str], str] | None:
        """返回 ([各层 skel 绝对路径], 缓存输出路径)，多层按 catalog 层序。"""
        ship = self.ship(ship_id)
        skin = self.skin(ship_id, skin_id)
        if not ship or not skin:
            return None
        skey = ship.get("key", "")
        for it in skin.get("spine", []):
            d = it.get("dir")
            if not d or not self.exists(d):
                continue
            skels: list[str] = []
            for st in it.get("sets", []):
                for layer in st.get("layers", []):
                    skel = os.path.join(self.abs_path(d), layer.get("skel", ""))
                    if os.path.exists(skel):
                        skels.append(skel)
            if skels:
                return skels, self.spine_cache_path(skey, skin["id"], it["key"])
        return None

    def spine_skel(self, ship_id: str, skin_id: str) -> tuple[str, str] | None:
        """兼容旧调用：返回第一层 skel 与缓存路径。"""
        r = self.spine_skels(ship_id, skin_id)
        return (r[0][0], r[1]) if r else None

    def spine_cache_path(self, skey: str, sid: str, key: str) -> str:
        return os.path.join(self.data_dir, "spine_cache", skey, sid, f"{key}.spbk")

    def thumb_path(self, ship_id: str, skin_id: str) -> str | None:
        sk = self.skin(ship_id, skin_id)
        if sk and sk.get("thumb") and self.exists(sk["thumb"]):
            return self.abs_path(sk["thumb"])
        return None

    # ---------------------------------------------------------------- 解析
    def skin_kinds(self, skin: dict) -> list[str]:
        """该换装实际可用的渲染类型（按优先级）。"""
        kinds = []
        if any(self.exists(it.get("model")) for it in skin.get("live2d", [])):
            kinds.append("live2d")
        for it in skin.get("spine", []):
            d = it.get("dir") or ""
            skey = d.split("/")[1] if d.count("/") >= 2 else ""
            if self.exists(d) and os.path.exists(
                    self.spine_cache_path(skey, skin["id"], it["key"])):
                kinds.append("spine")
                break
        if any(self.exists(it.get("file")) for it in skin.get("painting", [])):
            kinds.append("static")
        return kinds

    def _pick_painting(self, skin: dict, prefer_nobg: bool = False) -> dict | None:
        items = [it for it in skin.get("painting", []) if self.exists(it.get("file"))]
        if not items:
            return None
        if prefer_nobg:
            for it in items:
                if "无背景" in (it.get("label") or ""):
                    return it
        for it in items:
            if (it.get("label") or "") == "默认":
                return it
        return items[0]

    def resolve(self, ship_id: str, skin_id: str | None = None) -> RenderSpec | None:
        ship = self.ship(ship_id)
        if not ship:
            return None
        skins = ship.get("skins", [])
        skin = None
        if skin_id:
            skin = next((s for s in skins if str(s.get("id")) == str(skin_id)), None)
        if skin is None and skins:
            skin = skins[0]
        if skin is None:
            return None

        bg = self._pick_painting(skin)
        bg_path = self.abs_path(bg["file"]) if bg else None
        skey = ship.get("key") or os.path.splitext(
            os.path.basename(ship.get("thumb") or ""))[0]

        for it in skin.get("live2d", []):
            if self.exists(it.get("model")):
                return RenderSpec(kind="live2d", path=self.abs_path(it["model"]),
                                  label=it.get("label") or "", background=bg_path,
                                  ship_name=ship.get("name", ""),
                                  skin_name=skin.get("name", ""),
                                  ship_id=str(ship_id), skin_id=str(skin_id))
        for it in skin.get("spine", []):
            if not self.exists(it.get("dir")):
                continue
            cache = self.spine_cache_path(skey, skin["id"], it["key"])
            if os.path.exists(cache):
                return RenderSpec(kind="spine", path=self.abs_path(it["dir"]),
                                  label=it.get("label") or "",
                                  extra={"cache": cache, "dir": self.abs_path(it["dir"]),
                                         "key": it["key"], "sets": it.get("sets", [])},
                                  background=bg_path, ship_name=ship.get("name", ""),
                                  skin_name=skin.get("name", ""),
                                  ship_id=str(ship_id), skin_id=str(skin_id))
        p = self._pick_painting(skin)
        if p:
            return RenderSpec(kind="static", path=self.abs_path(p["file"]),
                              label=p.get("label") or "",
                              extra={"w": p.get("w"), "h": p.get("h")},
                              background=None, ship_name=ship.get("name", ""),
                              skin_name=skin.get("name", ""),
                              ship_id=str(ship_id), skin_id=str(skin_id))
        return None

    def resolve_roster(self, roster: list[dict]) -> list[RenderSpec]:
        out = []
        for item in roster:
            spec = self.resolve(item.get("ship"), item.get("skin"))
            if spec:
                out.append(spec)
        return out

    def stats(self) -> dict:
        ships = len(self._ships)
        skins = sum(len(s.get("skins", [])) for s in self._ships.values())
        return {"ships": ships, "skins": skins}
