"""配置读写。"""
from __future__ import annotations

import json
import os

from .paths import CONFIG_PATH, default_data_dirs

MAX_ROSTER = 6

DEFAULTS: dict = {
    "data_dir": "",            # 空 = 自动探测
    "roster": [],              # [{"ship": "10117", "skin": "lafei"}]，最多 6 个
    "fps": 30,                 # 30 / 60
    "show_battery": True,
    "clock_24h": False,
    "bg_style": "dark",        # dark / painting / image
    "bg_image": "",            # bg_style=image 时的自定义背景图路径
    "clock_color": "#FFFFFF",  # 时钟字体颜色
    "clock_size": 100,         # 时钟字体大小（%）
    "art_scale": 100,          # 立绘缩放（%），用于铺满屏幕
    "art_offset_x": 0,         # 立绘水平偏移（占屏宽 %）
    "art_offset_y": 0,         # 立绘垂直偏移（占屏高 %，正值向上）
    "skin_adjust": {},         # 每换装独立记忆 {"ship/skin": {art_scale, art_offset_x, art_offset_y, fit}}
}


def load() -> dict:
    cfg = dict(DEFAULTS)
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, encoding="utf-8") as f:
                user = json.load(f)
            if isinstance(user, dict):
                cfg.update({k: v for k, v in user.items() if k in DEFAULTS})
        except Exception:
            pass
    # 结构规范化（历史配置可能被写坏为 null）
    if not isinstance(cfg.get("skin_adjust"), dict):
        cfg["skin_adjust"] = {}
    return cfg


def save(cfg: dict) -> None:
    os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
    data = {k: cfg.get(k, v) for k, v in DEFAULTS.items()}
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)


def resolve_data_dir(cfg: dict) -> str | None:
    """返回可用的数据目录（含 index.json），找不到返回 None。"""
    cand = []
    if cfg.get("data_dir"):
        cand.append(cfg["data_dir"])
    cand.extend(default_data_dirs())
    for d in cand:
        if d and os.path.exists(os.path.join(d, "index.json")):
            return d
    return cand[0] if cand else None


def clean_roster(cfg: dict) -> list[dict]:
    out = []
    for item in cfg.get("roster", []) or []:
        if isinstance(item, dict) and item.get("ship"):
            out.append({"ship": str(item["ship"]), "skin": str(item.get("skin") or "")})
    return out[:MAX_ROSTER]
