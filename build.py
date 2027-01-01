r"""打包脚本：生成单一 BLHXScreensaverSettings.exe（兼任系统屏保程序）。

用法:
    python build.py            # 打包
    python build.py --clean    # 清理后重新打包

安装时程序会把自己复制为 %APPDATA%\BLHXScreensaver\BLHXScreen.scr
并写入 HKCU\Control Panel\Desktop 注册表，由 Windows 负责闲置触发。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable
DIST = os.path.join(HERE, "dist")


def ensure_pyinstaller():
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        subprocess.check_call([PY, "-m", "pip", "install", "--no-cache-dir",
                               "--progress-bar", "off", "pyinstaller"])


def live2d_shader_dir() -> str:
    import live2d
    base = os.path.dirname(live2d.__file__)
    return os.path.join(base, "FrameworkShaders")


def build(name: str, script: str, extra: list[str] | None = None,
          onefile: bool = False):
    shader = live2d_shader_dir()
    helper = os.path.join(HERE, "tools", "spine_helper")
    scraper = os.path.join(HERE, "tools", "antiochus_scraper.user.js")
    resources = os.path.join(HERE, "resources")
    icon = os.path.join(HERE, "resources", "icon.ico")
    args = [
        PY, "-m", "PyInstaller", "--noconfirm", "--clean",
        "--onefile" if onefile else "--onedir",
        "--name", name, "--windowed",
        "--icon", icon,
        "--add-data", f"{shader};live2d/FrameworkShaders",
        "--add-data", f"{helper};tools/spine_helper",
        "--add-data", f"{scraper};tools",
        "--add-data", f"{resources};resources",
        "--hidden-import", "live2d",
        "--hidden-import", "PIL",
        "--hidden-import", "numpy",
        "--exclude-module", "tkinter",
        "--exclude-module", "matplotlib",
    ]
    args += extra or []
    args.append(os.path.join(HERE, script))
    print("[build]", " ".join(args), flush=True)
    subprocess.check_call(args, cwd=HERE)


def main():
    ensure_pyinstaller()
    if "--clean" in sys.argv and os.path.isdir(DIST):
        shutil.rmtree(DIST, ignore_errors=True)
    old = os.path.join(DIST, "BLHXScreensaver")
    if os.path.isdir(old):
        shutil.rmtree(old, ignore_errors=True)

    build("BLHXScreensaverSettings", "main_settings.py", onefile=True)

    exe = os.path.join(DIST, "BLHXScreensaverSettings.exe")
    print("[build] 完成：", exe, flush=True)


if __name__ == "__main__":
    main()
