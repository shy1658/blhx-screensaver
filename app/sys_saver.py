r"""Windows 系统屏保集成。

原理：把等待时间/启用状态写入注册表 HKCU\\Control Panel\Desktop，
把屏保程序路径写入 SCRNSAVE.EXE —— 之后闲置计时与触发完全由 Windows 负责。

设置端 exe 兼任屏保：安装时把自己复制一份为 .scr 副本（系统要求 .scr
扩展名），系统到点调用副本并传 /s 参数，程序按参数进入屏保模式。
"""
from __future__ import annotations

import ctypes
import os
import shutil
import sys
import time
import winreg

DESKTOP_KEY = r"Control Panel\Desktop"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"

APP_DIR = os.path.join(os.environ.get("APPDATA", ""), "BLHXScreensaver")
SCR_COPY = os.path.join(APP_DIR, "BLHXScreen.scr")


def _read(name: str) -> str | None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, DESKTOP_KEY) as k:
            v, _t = winreg.QueryValueEx(k, name)
            return str(v)
    except OSError:
        return None


def _write(name: str, value: str) -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, DESKTOP_KEY, 0,
                            winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)
            return True
    except OSError:
        return False


def _self_is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def status() -> dict:
    """当前系统屏保注册状态。"""
    path = _read("SCRNSAVE.EXE")
    active = (_read("ScreenSaveActive") or "0") not in ("0", "")
    try:
        seconds = int(_read("ScreenSaveTimeSeconds") or "0")
    except ValueError:
        seconds = 0
    return {
        "path": path,
        "ours": bool(path and os.path.normcase(path) == os.path.normcase(SCR_COPY)),
        "copy_ok": os.path.exists(SCR_COPY),
        "active": active,
        "minutes": max(0, seconds // 60),
    }


def current_minutes() -> int | None:
    """读系统内存里的屏保等待分钟数（真实会话准确；仅供显示）。"""
    try:
        import ctypes.wintypes as wt
        t = wt.UINT()
        if ctypes.windll.user32.SystemParametersInfoW(0x000E, 0, ctypes.byref(t), 0):
            return t.value // 60
    except Exception:
        pass
    return None


def install() -> tuple[bool, str]:
    """安装系统屏保：复制自身为 .scr 副本 + 注册 SCRNSAVE.EXE。

    等待时间/启停由 Windows「屏幕保护程序设置」负责（SPI 通道），
    SCRNSAVE.EXE 无 SPI 映射、只有注册表，直写即生效。
    """
    try:
        return _install()
    except Exception as e:
        return (False, f"安装异常: {e}")


def _install() -> tuple[bool, str]:
    if not _self_is_frozen():
        return (False, "开发模式不支持安装（需要打包后的 exe）")
    try:
        os.makedirs(APP_DIR, exist_ok=True)
        src = os.path.abspath(sys.executable)
        if os.path.normcase(src) != os.path.normcase(SCR_COPY):
            shutil.copy2(src, SCR_COPY)
    except Exception as e:
        return (False, f"复制 .scr 副本失败: {e}")

    ok = _write_checked("SCRNSAVE.EXE", SCR_COPY)
    if not ok:
        return (False, "写注册表失败")
    return (True, "")


def uninstall() -> bool:
    """卸载：清 SCRNSAVE.EXE 注册 + 删副本（等待时间等参数不碰）。"""
    try:
        if os.path.exists(SCR_COPY):
            os.remove(SCR_COPY)
    except Exception:
        pass
    return _write("SCRNSAVE.EXE", "")


def _write_checked(name: str, value: str, attempts: int = 6) -> bool:
    """直写并读回验证；对抗受限会话里失败 SPI 调用的异步刷回（渐进等待重试）。"""
    for i in range(attempts):
        if not _write(name, value):
            return False
        if _read(name) == value:
            return True                     # 立即生效：零等待
        time.sleep(0.4 * (i + 1))           # 被刷回覆盖时才重试：0.4 / 0.8 / 1.2 …秒
    return False


def remove_run_autostart():
    """清理旧版开机自启残留（不再需要常驻进程）。"""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                            winreg.KEY_SET_VALUE) as k:
            try:
                winreg.DeleteValue(k, "BLHXScreensaver")
            except FileNotFoundError:
                pass
    except OSError:
        pass


def _spi(index: int, value: int) -> bool:
    """SystemParametersInfo：更新系统内存并回写注册表（SPIF_UPDATEINIFILE | SPIF_SENDCHANGE）。"""
    try:
        return bool(ctypes.windll.user32.SystemParametersInfoW(
            index, value, None, 0x03))
    except Exception:
        return False
