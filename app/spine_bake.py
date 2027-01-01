"""Spine 动态立绘缓存烘焙（调用 Node + 官方 spine-core 4.3）。

Node 查找顺序：数据目录 runtime\\node.exe → 系统 PATH。
脚本与依赖已随 exe 打包（tools/spine_helper/）。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

from .paths import resource_path

HELPER_DIR = resource_path(os.path.join("tools", "spine_helper"))
BAKE_SCRIPT = os.path.join(HELPER_DIR, "bake.mjs")

NODE_DIST = "https://nodejs.org/dist"
NODE_URL_FALLBACK = NODE_DIST + "/latest-win-x64/node.exe"   # 官方已移除该目录，仅作兜底


def _node_download_urls() -> list:
    """按优先级返回 node.exe 候选直链：先从 index.json 取最新 LTS，再退回旧直链。

    （nodejs.org/dist/latest-win-x64/ 已被官方移除返回 404，必须用带版本号的路径）
    """
    import json as _json
    import urllib.request
    urls = []
    try:
        req = urllib.request.Request(NODE_DIST + "/index.json",
                                     headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            rels = _json.loads(resp.read().decode("utf-8"))
        ver = None
        for r in rels:
            if r.get("lts"):
                ver = r.get("version")
                break
        if not ver and rels:
            ver = rels[0].get("version")
        if ver:
            urls.append(f"{NODE_DIST}/{ver}/win-x64/node.exe")
    except Exception:
        pass
    urls.append(NODE_URL_FALLBACK)
    return urls


def runtime_node(data_dir: str | None) -> str | None:
    """数据目录 runtime\\node.exe（免安装，随数据目录分发）。"""
    if data_dir:
        p = os.path.join(data_dir, "runtime", "node.exe")
        if os.path.exists(p):
            return p
    return None


def find_node(data_dir: str | None = None) -> str | None:
    """Node 可执行文件：数据目录优先，其次系统 PATH。"""
    p = runtime_node(data_dir)
    if p:
        return p
    return shutil.which("node")


def node_available(data_dir: str | None = None) -> str | None:
    return find_node(data_dir)


def can_bake(data_dir: str | None = None) -> tuple[bool, str]:
    if not os.path.exists(BAKE_SCRIPT):
        return False, f"找不到烘焙脚本：{BAKE_SCRIPT}"
    if not node_available(data_dir):
        return (False, "未找到 Node 运行时。可点「下载 Node 运行时」把它存到数据目录"
                       " runtime\\ 下，或在系统 PATH 中安装 Node.js")
    return True, ""


def bake(skel_paths, out_path: str, fps: int = 30, anim: str = "",
         data_dir: str | None = None) -> tuple[bool, str]:
    """skel_paths: str 或 list[str]（多层时按序传入各层 skel）。"""
    if isinstance(skel_paths, str):
        skel_paths = [skel_paths]
    ok, msg = can_bake(data_dir)
    if not ok:
        return False, msg
    for sp in skel_paths:
        if not os.path.exists(sp):
            return False, f"找不到骨骼文件：{sp}"
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    cmd = [find_node(data_dir), BAKE_SCRIPT, *skel_paths, out_path,
           "--fps", str(fps)]
    if anim:
        cmd += ["--anim", anim]
    try:
        r = subprocess.run(cmd, cwd=HELPER_DIR, capture_output=True, text=True,
                           timeout=900)
    except Exception as e:
        return False, f"烘焙失败：{e}"
    if r.returncode != 0:
        return False, (r.stderr or r.stdout or "烘焙失败")[:400]
    try:
        info = json.loads(r.stdout.strip().splitlines()[-1])
        layers = info.get("layers", 1)
        return True, (f"已烘焙 {layers} 层 / {info.get('frames')} 帧 / "
                      f"{info.get('bytes', 0)/1e6:.1f}MB")
    except Exception:
        return True, "已烘焙"


def download_node(dest_dir: str, progress_cb=None,
                  should_cancel=None) -> tuple[bool, str]:
    """从 nodejs.org 官方直链下载 node.exe 到 dest_dir/runtime/。

    直链按优先级尝试（index.json 最新 LTS → latest-win-x64 兜底）。
    progress_cb(done_bytes, total_bytes) 用于进度显示；
    should_cancel() 返回 True 时中止并清理临时文件；失败返回 (False, 原因)。
    """
    import urllib.request
    dest = os.path.join(dest_dir, "runtime", "node.exe")
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    tmp = dest + ".part"
    last_err = "未知错误"
    for url in _node_download_urls():
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=60) as resp:
                total = int(resp.headers.get("Content-Length") or 0)
                done = 0
                cancelled = False
                with open(tmp, "wb") as f:
                    while True:
                        chunk = resp.read(1 << 16)
                        if not chunk:
                            break
                        if should_cancel and should_cancel():
                            cancelled = True
                            break
                        f.write(chunk)
                        done += len(chunk)
                        if progress_cb:
                            progress_cb(done, total)
                if cancelled:
                    return False, "已取消"
                os.replace(tmp, dest)
            return True, dest
        except Exception as e:
            last_err = f"{url} → {e}"
        finally:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except Exception:
                pass
    return False, f"下载失败：{last_err}"
