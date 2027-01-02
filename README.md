# 碧蓝航线屏保（Windows 系统屏保）

## 效果预览

<p align="center">
  <img src="screenshots/preview_qiershazhi.png" width="46%" alt="奇尔沙治 · SpringTime Data（设置端预览）">
  <img src="screenshots/preview_yingrui.png" width="46%" alt="应瑞 · 碧波请夏（设置端预览）">
</p>
<p align="center"><sub>奇尔沙治 SpringTime Data（左） · 应瑞 碧波请夏（右），右下角为游戏同款时钟版式</sub></p>

<p align="center">
  <img src="screenshots/preview_dynamic.gif" width="72%" alt="动态立绘（Spine）屏保效果">
</p>
<p align="center"><sub>动态立绘实际运行效果（GIF 已压缩）</sub></p>

把游戏内「待机屏保（Idle Screen）」做成 Windows 第三方屏保：全屏置顶、右下角时钟（版式与游戏一致）、
显示秘书组所选角色的 Live2D / 动态立绘（Spine）/ 静态立绘。

**触发由 Windows 系统屏保机制负责**：安装后 Windows 按设定的无操作时间自动调用屏保，
播放器/浏览器播放视频时会主动阻止屏保（防误触天然成立），设置端无需常驻后台。

## 目录结构

```
blhx_screensaver/
├─ main_settings.py         单一入口（无参=设置界面；/s /p /c=被系统作为屏保调用）
├─ main_screensaver.py      屏保逻辑（/s 全屏、/c 设置、/p 控制面板预览）
├─ app/
│  ├─ config.py             配置（%APPDATA%\BLHXScreensaver\config.json）
│  ├─ library.py            读取数据目录 index.json，解析角色/换装 → 渲染规格
│  ├─ scanner.py            数据目录扫描（素材可用性 / 未登记检测）
│  ├─ auto_import.py        __blhx__ 下载文件自动导入（移动 / 命名 / 索引合并 / _hx 变体）
│  ├─ clock.py              时钟叠加层（右下角，12 小时制 + 日期 + 电量）
│  ├─ background.py         深色渐变 / 立绘模糊压暗 / 自定义图片
│  ├─ screensaver.py        屏保主窗口（全屏置顶、键盘任意键退出、鼠标不退出）
│  ├─ sys_saver.py          Windows 系统屏保集成（注册表 + 自复制 .scr 副本）
│  ├─ spine_bake.py         Spine 缓存烘焙（调用 Node + spine-core）与 Node 运行时下载
│  ├─ settings_app.py       设置端界面（秘书组、烘焙队列、素材健康检查、引导）
│  └─ render/
│     ├─ spine_view.py      动态立绘（.spbk 帧缓存 + QOpenGLWidget，后台解析加载）
│     ├─ glbg.py            GL 背景层（画进 OpenGL，避免遮罩问题）
│     ├─ live2d_view.py     Live2D（live2d-py + QOpenGLWidget）
│     └─ static_view.py     静态立绘
├─ resources/index.json     内置角色/换装索引（首次引导时释放到数据目录）
├─ tools/
│  ├─ antiochus_scraper.user.js   油猴抓取脚本（浏览器下载素材，详见程序帮助页）
│  └─ spine_helper/         烘焙脚本（bake.mjs + @esotericsoftware/spine-core + node_modules）
├─ build.py                 PyInstaller 打包（onefile，单 exe）
├─ LICENSE                  MIT 开源许可证（仅覆盖代码，不含游戏素材）
├─ screenshots/             README 效果预览截图
└─ catalog.json             站点目录原始数据（重建 index.json 的数据源，本地保留、不入库）
```

## 素材获取

程序内「帮助」页有完整教程：油猴脚本（Tampermonkey）在 antiochus.dev 角色页一键抓取 →
文件进浏览器下载目录 → 设置端「显示与数据 → 自动导入…」一键移动文件到数据目录
（新角色/换装弹窗填中文名并自动登记 `index.json`，和谐版 `_hx` 自动归为独立换装，
完成后刷新素材库并弹出预勾选的烘焙对话框）。也可用「复制「导入」提示词」交给 AI 助手兜底。
帮助页还包含：AI 修复提示词模板（索引登记 / 和谐版变体规则）、素材健康检查入口。

## 数据目录（不打包进 exe，可自由配置）

```
<数据目录>/
├─ index.json                     角色/换装索引（首次引导可自动释放内置索引）
├─ thumb/<角色拼音>/<换装拼音>.webp
├─ painting/<角色拼音>/<换装拼音>/<资源key>.png
├─ live2d/<角色拼音>/<换装拼音>/<资源key>/<model3.json + moc3 + 贴图 + 动作 + 物理>
├─ spine/<角色拼音>/<换装拼音>/<资源key>/<skel + atlas + png>
└─ spine_cache/.../*.spbk         动态立绘烘焙缓存（烘焙生成）
```

默认探测顺序：`D:\BLHX` → `%ProgramData%\BLHXScreensaver\assets` → `%APPDATA%\BLHXScreensaver\assets`，
也可在设置端「数据目录」里指定（选空目录会自动释放内置索引）。

渲染优先级：**Live2D → 动态立绘（Spine）→ 静态立绘**；某类型文件缺失自动降级。

## 运行与安装

```bash
# 开发环境（Python 3.12+，Windows 10 1809+ / x64）
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
# 烘焙依赖（Node 侧）
cd tools/spine_helper && npm install && cd ../..

# 开发运行
python main_settings.py               # 设置界面
python main_screensaver.py /s         # 手动全屏屏保（调试）

# 打包（onefile，单 exe）
python build.py                       # 生成 dist/BLHXScreensaverSettings.exe
```

**安装为系统屏保（二选一）**：

1. 双击 `dist\BLHXScreensaverSettings.exe` → 勾选「安装为系统屏保」→ 点「保存设置」
2. 或命令行：`BLHXScreensaverSettings.exe --install-sys`

安装动作：把自身复制为 `%APPDATA%\BLHXScreensaver\BLHXScreen.scr`，并把注册表
`HKCU\Control Panel\Desktop` 的 `SCRNSAVE.EXE` 指向它——之后 Windows
「屏幕保护程序」下拉列表中出现 **Blhxscreen**。

**等待时长 / 启用停用 / 预览**：一律在 Windows 自带的「屏幕保护程序设置」里调整
（设置端提供了直达按钮）。该界面由系统写入屏保参数（SPI 通道），在部分受限环境里
第三方程序无法可靠写入，因此本端不碰等待时间；防误触由 Windows 与播放器的
「阻止屏保」机制天然处理。

## 行为说明

- **触发**：由 Windows 系统屏保机制负责（等待时长在「屏幕保护程序设置」里调）。
  看视频/全屏播放时，PotPlayer、VLC、Edge、Chrome 等会主动申请「阻止屏保」，
  Windows 自动跳过，无需配置（防误触天然成立）。
- **控制面板预览**：`/p <预览框句柄>` 被调用时，屏保画面**嵌入**控制面板的预览框渲染
  （SetParent 子窗口），不再弹独立小窗；控制面板关闭时自动退出。
- **退出**：键盘任意键立即退出；**鼠标移动/点击不退出**（点击 Live2D 角色可触发触摸动作）。
- **置顶**：窗口 TOPMOST + 每 3 秒重申一次。
- **立刻开启屏保**：设置端「立刻开启屏保」按钮，进程内直接全屏。
- **自动导入**：设置端「显示与数据 → 自动导入…」读取浏览器下载目录（或自选目录）中所有 `__blhx__` 抓取文件，按文件名编码直接移动到数据目录（不比对索引）；新角色/换装弹窗填中文名并自动登记 `index.json`（写前备份、只追加合并）；和谐版 `_hx` 自动归为独立「·和谐」换装；完成后刷新素材库并弹出预勾选的烘焙对话框。
- **素材健康检查**：扫描「文件在磁盘但索引未登记」的条目，可直接一键登记进 `index.json`（新船可填中文名），或复制 AI 修复提示词。
- **烘焙队列**：勾选式后台烘焙，范围可选「秘书组」或「全部已下载换装」，支持覆盖重烘。
- **帧率**：30（默认）/ 60；预览窗口在后台/隐藏时自动停止渲染。
- **卸载**：设置里取消勾选「安装为系统屏保」并保存（或把 Windows 屏保设为「无」）；
  删除 `%APPDATA%\BLHXScreensaver\BLHXScreen.scr` 即彻底移除。

## 许可证与版权

- **本项目源代码**采用 [MIT 许可证](LICENSE)，可自由参考、复用与贡献。
- **游戏素材**（立绘 / Spine / Live2D / 图标等）版权归蛮啾 / Yostar / bilibili 所有，
  不属于本许可证授权范围；本项目仅供个人自用，**请勿分发含素材的安装包**
  （exe 本身不含素材，仓库内 `screenshots/` 仅为效果展示）。
