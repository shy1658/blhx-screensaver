"""设置端：秘书组与换装选择、预览、扫描/缓存管理、显示设置。

触发由 Windows 系统屏保机制负责；本端负责安装注册、立刻开启与显示效果。
关闭窗口即退出程序（无需常驻）。
"""
from __future__ import annotations

import os
import shutil
import subprocess as sp
import sys
import time

from PySide6.QtCore import (QLockFile, QSettings, QStandardPaths, Qt, QThread,
                            QTimer, Signal)
from PySide6.QtGui import QColor, QIcon, QImage, QPixmap
from PySide6.QtWidgets import (QApplication, QCheckBox, QColorDialog, QComboBox,
                               QDialog, QFileDialog, QFormLayout, QGridLayout,
                               QGroupBox, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMainWindow,
                               QMessageBox, QProgressDialog, QPushButton, QScrollArea,
                               QSpinBox, QTabWidget, QTextBrowser, QTextEdit,
                               QVBoxLayout, QWidget)

from . import auto_import
from . import config as cfgmod
from . import scanner
from . import sys_saver
from .library import KIND_LABEL, NATIONALITY, RARITY, Library
from .paths import APP_AUTHOR_GITHUB, APP_TITLE, APP_VERSION, appdata_dir, resource_path
from .screensaver import ScreensaverWindow

MAX_ROSTER = cfgmod.MAX_ROSTER
PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GRAY = QColor("#9aa3af")

STYLESHEET = """
* { font-family: "Microsoft YaHei UI", "Segoe UI"; font-size: 13px; color: #2b3240; }
QMainWindow, QDialog { background: #f7f8fa; }
QGroupBox {
    background: #ffffff; border: 1px solid #e5e8ee; border-radius: 8px;
    margin-top: 14px; padding: 10px 12px 10px 12px;
}
QGroupBox::title {
    subcontrol-origin: margin; left: 12px; padding: 0 5px;
    color: #5a6472; font-weight: 600;
}
QPushButton {
    background: #ffffff; border: 1px solid #d5dae2; border-radius: 6px;
    padding: 6px 16px; color: #2b3240;
}
QPushButton:hover { background: #eef3ff; border-color: #9db9f5; }
QPushButton:pressed { background: #e0eaff; }
QPushButton#primary {
    background: #2f6bff; color: #ffffff; border: none;
    font-weight: 600; padding: 7px 24px;
}
QPushButton#primary:hover { background: #2557d6; }
QPushButton#flat { border: none; background: transparent; color: #2f6bff; padding: 4px 8px; }
QLineEdit, QComboBox, QSpinBox {
    background: #ffffff; border: 1px solid #d5dae2; border-radius: 6px; padding: 4px 8px;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus { border-color: #2f6bff; }
QListWidget { background: #ffffff; border: 1px solid #e5e8ee; border-radius: 6px; }
QListWidget::item { padding: 5px 8px; border-radius: 4px; }
QListWidget::item:selected { background: #e3ecff; color: #1c3f8f; }
QTabWidget::pane { border: none; background: transparent; }
QTabBar::tab {
    background: transparent; color: #5a6472; padding: 8px 20px;
    border-bottom: 2px solid transparent;
}
QTabBar::tab:selected { color: #2f6bff; border-bottom: 2px solid #2f6bff; font-weight: 600; }
QCheckBox { spacing: 6px; }
QLabel#hint { color: #8a93a0; font-size: 12px; }
QLabel#status { color: #7a8391; }
"""


class _NodeDownloader(QThread):
    progress = Signal(int, int)          # done, total
    finished_sig = Signal(bool, str)     # ok, info

    def __init__(self, dest_dir: str, parent=None):
        super().__init__(parent)
        self.dest_dir = dest_dir
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        from .spine_bake import download_node
        ok, info = download_node(
            self.dest_dir,
            progress_cb=lambda d, t: None if self._cancelled
            else self.progress.emit(d, t),
            should_cancel=lambda: self._cancelled)
        self.finished_sig.emit(ok, info)


_PIXMAP_CACHE: dict = {}


def load_pixmap(path: str, size: tuple[int, int] | None = None) -> QPixmap:
    try:
        mtime = os.path.getmtime(path)      # 缓存键带文件修改时间：素材被覆盖后自动失效
    except OSError:
        mtime = None
    key = (path, size, mtime)
    hit = _PIXMAP_CACHE.get(key)
    if hit is not None:
        return hit
    pm = QPixmap(path)
    if pm.isNull():
        try:
            from PIL import Image
            im = Image.open(path).convert("RGBA")
            data = im.tobytes("raw", "RGBA")
            qimg = QImage(data, im.width, im.height, im.width * 4,
                          QImage.Format_RGBA8888).copy()
            pm = QPixmap.fromImage(qimg)
        except Exception:
            return QPixmap()
    if size:
        pm = pm.scaled(size[0], size[1], Qt.KeepAspectRatio, Qt.SmoothTransformation)
    if len(_PIXMAP_CACHE) > 300:
        _PIXMAP_CACHE.clear()
    _PIXMAP_CACHE[key] = pm
    return pm


class _BakeWorker(QThread):
    """后台烘焙队列：逐个调用烘焙，进度通过信号发回主线程。"""
    item_started = Signal(int, str)        # idx, label
    item_done = Signal(int, str, bool)     # idx, label, ok
    all_done = Signal(int, int, list)      # done, skipped(未执行), failed[(label, info)]

    def __init__(self, jobs, data_dir, parent=None):
        super().__init__(parent)
        self.jobs = list(jobs)             # [(label, skels, cache_path)]
        self.data_dir = data_dir
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        from .spine_bake import bake
        done, failed, skipped = 0, [], 0
        for i, (label, skels, cache) in enumerate(self.jobs):
            if self._stop:
                skipped += 1
                continue
            self.item_started.emit(i, label)
            ok, info = bake(skels, cache, fps=30, data_dir=self.data_dir)
            self.item_done.emit(i, label, ok)
            if ok:
                done += 1
            else:
                failed.append((label, info))
        self.all_done.emit(done, skipped, failed)


class BakeDialog(QDialog):
    """烘焙队列对话框：列出秘书组各换装的状态，勾选后后台烘焙并显示进度。"""

    def __init__(self, parent, win, extra_jobs=None):
        super().__init__(parent)
        self.win = win
        self.extra_jobs = list(extra_jobs or [])
        self.worker = None
        self.setWindowTitle(f"{APP_TITLE} · 生成动态立绘缓存")
        self.resize(580, 440)
        lay = QVBoxLayout(self)
        row_scope = QHBoxLayout()
        row_scope.addWidget(QLabel("范围"))
        self.cb_scope = QComboBox()
        self.cb_scope.addItem("秘书组", "roster")
        self.cb_scope.addItem("全部已下载换装", "all")
        self.cb_scope.currentIndexChanged.connect(self.populate)
        row_scope.addWidget(self.cb_scope)
        row_scope.addStretch(1)
        lay.addLayout(row_scope)
        lay.addWidget(QLabel("勾选要烘焙的；已烘焙的重新勾选会覆盖重烘："))
        self.lw = QListWidget(self)
        lay.addWidget(self.lw, 1)
        self.lbl_prog = QLabel("")
        self.lbl_prog.setObjectName("hint")
        lay.addWidget(self.lbl_prog)
        row = QHBoxLayout()
        self.btn_start = QPushButton("开始烘焙")
        self.btn_start.setObjectName("primary")
        self.btn_start.clicked.connect(self.start_bake)
        self.btn_stop = QPushButton("停止")
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self.stop_bake)
        self.btn_close = QPushButton("关闭")
        self.btn_close.clicked.connect(self.close)
        row.addWidget(self.btn_start)
        row.addWidget(self.btn_stop)
        row.addStretch(1)
        row.addWidget(self.btn_close)
        lay.addLayout(row)
        self.populate()

    def populate(self, *_args):
        self.lw.clear()
        if self.cb_scope.currentData() == "all":
            rows = self.win.collect_all_bake_jobs()
        else:
            rows = self.win.collect_bake_jobs()
            known = {r[0] for r in rows}
            for r in self.extra_jobs:
                if r[0] not in known:
                    rows.append(r)
                    known.add(r[0])
        for label, status, skels, cache in rows:
            it = QListWidgetItem(f"{label}  —  {status}")
            it.setData(Qt.UserRole, (label, skels, cache))
            if status in ("待烘焙", "已烘焙"):
                it.setCheckState(Qt.Checked if status == "待烘焙" else Qt.Unchecked)
            else:
                it.setFlags(it.flags() & ~Qt.ItemIsUserCheckable)   # 非动态/缺失：无勾选框
            if status == "已烘焙":
                it.setForeground(QColor("#3a8f3a"))
            elif status in ("非动态立绘", "素材缺失"):
                it.setForeground(GRAY)
            self.lw.addItem(it)

    def start_bake(self):
        jobs = []
        for i in range(self.lw.count()):
            it = self.lw.item(i)
            if it.checkState() == Qt.Checked:
                label, skels, cache = it.data(Qt.UserRole)
                if skels:
                    jobs.append((label, skels, cache))
        if not jobs:
            self.lbl_prog.setText("没有勾选任何可烘焙的换装")
            return
        self.worker = _BakeWorker(jobs, self.win.lib.data_dir)
        self.worker.item_started.connect(self._on_job_started)
        self.worker.item_done.connect(self._on_job_done)
        self.worker.all_done.connect(self._on_bake_all_done)
        self.btn_start.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self.cb_scope.setEnabled(False)         # 烘焙中锁定范围
        for i in range(self.lw.count()):        # 烘焙中锁定勾选
            it = self.lw.item(i)
            it.setFlags(it.flags() & ~Qt.ItemIsUserCheckable)
        self.worker.start()

    def stop_bake(self):
        if self.worker is not None and self.worker.isRunning():
            self.worker.stop()
            self.lbl_prog.setText("将在当前任务完成后停止…")

    def _on_job_started(self, i, label):
        self.lbl_prog.setText(f"正在烘焙 {i + 1}/{len(self.worker.jobs)}：{label} …")

    def _on_job_done(self, _i, label, ok):
        for r in range(self.lw.count()):
            it = self.lw.item(r)
            data = it.data(Qt.UserRole)
            if data and data[0] == label:
                it.setText(f"{label}  —  {'已烘焙' if ok else '烘焙失败'}")
                it.setForeground(QColor("#3a8f3a" if ok else "#b03030"))
                break

    def _on_bake_all_done(self, done, skipped, failed):
        self.btn_start.setEnabled(True)
        self.btn_stop.setEnabled(False)
        self.cb_scope.setEnabled(True)
        self.lbl_prog.setText(f"烘焙结束：完成 {done} 个，未执行 {skipped} 个，失败 {len(failed)} 个")
        self.win.reload_library()
        self.populate()

    def closeEvent(self, e):
        if self.worker is not None and self.worker.isRunning():
            r = QMessageBox.question(
                self, APP_TITLE,
                "烘焙进行中。要停止后续任务并关闭吗？（当前正在烘焙的一项会等它完成）",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if r != QMessageBox.Yes:
                e.ignore()
                return
            self.worker.stop()
            self.worker.wait(60000)     # 最多等当前一项完成
        e.accept()


class _RegisterNamesDialog(QDialog):
    """健康检查登记：为索引外的新船填写中文名（可留空用拼音）。"""

    def __init__(self, parent, groups):
        super().__init__(parent)
        self.setWindowTitle(f"{APP_TITLE} · 登记新角色名称")
        self.resize(440, 320)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("以下角色尚未登记在 index.json，可填写中文名（留空使用拼音）："))
        form = QFormLayout()
        self.edits = {}
        for g in groups:
            e = QLineEdit()
            e.setText(g.ship_name or g.skey)
            form.addRow(g.skey, e)
            self.edits[g.skey] = e
        host = QWidget()
        host.setLayout(form)
        lay.addWidget(host, 1)
        row = QHBoxLayout()
        b_ok = QPushButton("登记")
        b_ok.setObjectName("primary")
        b_ok.clicked.connect(self.accept)
        b_cancel = QPushButton("取消")
        b_cancel.clicked.connect(self.reject)
        row.addStretch(1)
        row.addWidget(b_ok)
        row.addWidget(b_cancel)
        lay.addLayout(row)

    def names(self) -> dict:
        return {k: (e.text().strip() or k) for k, e in self.edits.items()}


class _HealthDialog(QDialog):
    """素材健康检查结果：未登记素材列表 + 可复制的 AI 修复提示词。"""

    def __init__(self, parent, win, issues, data_dir):
        super().__init__(parent)
        self.win = win
        self.issues = issues
        self.data_dir = data_dir
        self.setWindowTitle(f"{APP_TITLE} · 素材健康检查")
        self.resize(640, 480)
        lay = QVBoxLayout(self)
        head = (f"发现 {len(issues)} 个未登记条目（文件在磁盘但 index.json 没登记）："
                if issues else "检查通过：所有素材文件均已登记 ✓")
        lay.addWidget(QLabel(head))
        self.lw = QListWidget(self)
        for paths, desc in issues:
            self.lw.addItem(QListWidgetItem(f"{'、'.join(paths)}\n    {desc}"))
        lay.addWidget(self.lw, 1)
        hint = QLabel("可直接点「直接登记进 index.json」一键补全；也可把下面的提示词发给 AI 助手处理：")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.prompt_box = QTextEdit(self)
        self.prompt_box.setReadOnly(True)
        self.prompt_box.setPlainText(self._build_prompt())
        lay.addWidget(self.prompt_box, 1)
        row = QHBoxLayout()
        btn_reg = QPushButton("直接登记进 index.json")
        btn_reg.setObjectName("primary")
        btn_reg.setEnabled(bool(issues))
        btn_reg.clicked.connect(self.register)
        btn_copy = QPushButton("复制修复提示词")
        btn_copy.setEnabled(bool(issues))
        btn_copy.clicked.connect(self._copy)
        btn_close = QPushButton("关闭")
        btn_close.clicked.connect(self.close)
        row.addWidget(btn_reg)
        row.addWidget(btn_copy)
        row.addStretch(1)
        row.addWidget(btn_close)
        lay.addLayout(row)

    def register(self):
        """一键把磁盘上未登记/缺登记的素材写进 index.json 并刷新扫描。"""
        win = self.win
        if win is None or win.lib is None:
            return
        groups = auto_import.scan_unregistered_groups(self.data_dir, win.lib.index)
        if not groups:
            QMessageBox.information(self, APP_TITLE, "没有需要登记的素材")
            return
        new_ships = [g for g in groups if not g.ship_known]
        ship_names: dict = {}
        if new_ships:
            dlg = _RegisterNamesDialog(self, new_ships)
            if dlg.exec() != QDialog.Accepted:
                return
            ship_names = dlg.names()
        names = {(g.skey, g.sid): {
                     "ship_name": ship_names.get(g.skey, g.ship_name),
                     "skin_name": g.skin_name}
                 for g in groups}
        new_index, _touched = auto_import.merge_into_index(
            win.lib.index, groups, names, self.data_dir)
        ok, err, _bak = auto_import.save_index(self.data_dir, new_index)
        if not ok:
            QMessageBox.warning(self, APP_TITLE, f"写入 index.json 失败：{err}")
            return
        win.scan_library(True)
        win.reload_library()
        win.toast(f"已登记 {len(groups)} 套素材到 index.json")
        self.accept()

    def _build_prompt(self) -> str:
        lines = []
        for paths, desc in self.issues:
            lines.append(f"- {'、'.join(paths)}（{desc}）")
        return (
            f"数据目录「{self.data_dir}」的素材健康检查发现以下素材文件已存在于磁盘，"
            "但没有登记进 index.json：\n" + "\n".join(lines) +
            "\n请把这些素材登记进 index.json 对应船的 skins 列表（参考已登记条目的格式："
            "painting 条目含 key/label/file/w/h；spine 条目含 key/label/dir/sets；"
            "缩略图填到 skin.thumb），完成后刷新扫描缓存（scan_cache.json），并告诉我登记结果。")

    def _copy(self):
        QApplication.clipboard().setText(self.prompt_box.toPlainText())
        win = self.win
        if win is not None:
            win.toast("修复提示词已复制，粘贴给 AI 助手即可")


class _AutoImportDialog(QDialog):
    """自动导入：从下载目录（或自选目录）读取 __blhx__ 文件，命名未登记条目并落盘。"""

    def __init__(self, parent, win):
        super().__init__(parent)
        self.win = win
        self.result = None
        self.result_summary = None
        self.imported_groups = []
        self._name_edits: dict = {}       # (skey, sid) -> (ship_edit, skin_edit)
        self._ship_edits: dict = {}       # skey -> [ship_edit, ...]
        self._bad_edits: list = []        # (ImportItem, QLineEdit)
        self.setWindowTitle(f"{APP_TITLE} · 自动导入素材")
        self.resize(720, 560)
        lay = QVBoxLayout(self)

        row = QHBoxLayout()
        row.addWidget(QLabel("来源目录"))
        self.ed_src = QLineEdit()
        default_src = (QStandardPaths.writableLocation(QStandardPaths.DownloadLocation)
                       or os.path.expanduser("~/Downloads"))
        self.ed_src.setText(
            str(QSettings("BLHXScreensaver", "Settings")
                .value("auto_import_dir", default_src)) or default_src)
        row.addWidget(self.ed_src, 1)
        b_browse = QPushButton("浏览…")
        b_browse.clicked.connect(self.browse_src)
        row.addWidget(b_browse)
        b_scan = QPushButton("重新扫描")
        b_scan.clicked.connect(self.scan)
        row.addWidget(b_scan)
        lay.addLayout(row)

        hint = QLabel("读取目录中所有 __blhx__ 开头的抓取文件，按文件名编码直接移动到数据目录；"
                      "未登记的角色/换装可在下方填写中文名并自动写入 index.json。")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.lbl_summary = QLabel("")
        lay.addWidget(self.lbl_summary)

        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.form_host = QWidget()
        self.form = QFormLayout(self.form_host)
        self.scroll.setWidget(self.form_host)
        lay.addWidget(self.scroll, 1)

        foot = QHBoxLayout()
        self.btn_ok = QPushButton("开始导入")
        self.btn_ok.setObjectName("primary")
        self.btn_ok.clicked.connect(self.do_import)
        b_close = QPushButton("取消")
        b_close.clicked.connect(self.reject)
        foot.addStretch(1)
        foot.addWidget(self.btn_ok)
        foot.addWidget(b_close)
        lay.addLayout(foot)
        self.scan()

    def browse_src(self):
        d = QFileDialog.getExistingDirectory(self, "选择抓取文件所在目录",
                                             self.ed_src.text().strip())
        if d:
            self.ed_src.setText(d)
            self.scan()

    def _clear_form(self):
        while self.form.rowCount() > 0:
            self.form.removeRow(0)
        self._name_edits.clear()
        self._ship_edits.clear()
        self._bad_edits.clear()

    def scan(self):
        src = self.ed_src.text().strip()
        if not os.path.isdir(src):
            self.lbl_summary.setText("来源目录不存在，请点「浏览…」选择")
            self.btn_ok.setEnabled(False)
            return
        try:
            QSettings("BLHXScreensaver", "Settings").setValue("auto_import_dir", src)
        except Exception:
            pass
        self.result = auto_import.scan_source(src, self.win.lib.index if self.win.lib else {})
        self._clear_form()
        groups = self.result["groups"]
        items = self.result["items"]
        bad = self.result["bad"]
        new_skins = sum(1 for g in groups if not g.skin_known)
        hx_groups = sum(1 for g in groups if g.hx)
        self.lbl_summary.setText(
            f"识别 {len(items)} 个文件 / {len(groups)} 套换装"
            f"（新换装待命名 {new_skins} 套，和谐版 {hx_groups} 套）"
            f"；忽略无关文件 {self.result['ignored_count']} 个"
            + (f"；异常文件名 {len(bad)} 个" if bad else ""))
        self.btn_ok.setEnabled(bool(items or bad))

        for g in groups:
            tag = "和谐版" if g.hx else "动态/立绘"
            status = "已登记" if g.skin_known else "新换装 · 请命名"
            label = (f"[{status}] {g.skey}/{g.sid} "
                     f"（{tag}，{len(g.files)} 个文件"
                     + (f"，{g.ship_name}" if g.ship_known else "，新角色") + "）")
            row = QHBoxLayout()
            ed_ship = QLineEdit()
            ed_ship.setPlaceholderText("中文角色名（留空用拼音）")
            ed_ship.setText(g.ship_name if g.ship_known else g.skey)
            if g.ship_known:
                ed_ship.setReadOnly(True)
            ed_skin = QLineEdit()
            ed_skin.setPlaceholderText("中文换装名")
            ed_skin.setText(g.skin_name)
            row.addWidget(QLabel("角色"))
            row.addWidget(ed_ship, 1)
            row.addWidget(QLabel("换装"))
            row.addWidget(ed_skin, 1)
            host = QWidget()
            host.setLayout(row)
            self.form.addRow(label, host)
            self._name_edits[(g.skey, g.sid)] = (ed_ship, ed_skin)
            self._ship_edits.setdefault(g.skey, []).append(ed_ship)

        # 同角色的多个换装：角色名输入同步，避免重复填写
        for edits in self._ship_edits.values():
            if len(edits) < 2:
                continue
            for e in edits:
                def _sync(_text, _src=e, _all=edits):
                    for other in _all:
                        if other is not _src:
                            other.blockSignals(True)
                            other.setText(_src.text())
                            other.blockSignals(False)
                e.textChanged.connect(_sync)

        for it in bad:
            ed = QLineEdit()
            ed.setPlaceholderText("目标相对路径（如 painting/xxx/yyy/a.png），留空跳过")
            self.form.addRow(f"[异常] {it.name} — {it.error}", ed)
            self._bad_edits.append((it, ed))

        if not groups and not bad:
            no = QLabel("没有找到 __blhx__ 抓取文件。请先用帮助页的油猴脚本抓取角色素材。")
            no.setObjectName("hint")
            self.form.addRow(no)

    def do_import(self):
        if not self.result or not self.win.lib:
            return
        src = self.ed_src.text().strip()
        data_dir = self.win.lib.data_dir
        groups = list(self.result["groups"])
        names = {}
        for g in groups:
            ed_ship, ed_skin = self._name_edits[(g.skey, g.sid)]
            names[(g.skey, g.sid)] = {"ship_name": ed_ship.text().strip() or g.skey,
                                      "skin_name": ed_skin.text().strip() or g.skin_name}

        by_key = {(g.skey, g.sid): g for g in groups}
        for it, ed in self._bad_edits:
            rel = ed.text().strip().replace("\\", "/")
            if not rel:
                continue
            if rel.startswith("/") or ".." in rel.split("/") or ":" in rel:
                QMessageBox.warning(self, APP_TITLE, f"目标路径不合法：{rel}")
                return
            segs = rel.split("/")
            g = by_key.get((segs[1], segs[2])) if len(segs) >= 3 else None
            if g is None:
                QMessageBox.warning(
                    self, APP_TITLE,
                    f"「{it.name}」的目标路径未对应本次识别到的角色/换装，已跳过：{rel}")
                continue
            it.rel = rel
            it.error = ""
            g.files.append(it)

        res = auto_import.execute_import(src, data_dir, self.win.lib.index,
                                         groups, names)
        if not res["index_ok"]:
            QMessageBox.warning(self, APP_TITLE, f"写入 index.json 失败：{res['index_err']}")
            return
        self.result_summary = res
        self.imported_groups = groups
        self.accept()


class SettingsWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{APP_TITLE} {APP_VERSION} · 设置")
        icon_png = resource_path(os.path.join("resources", "icon.png"))
        if os.path.exists(icon_png):
            self.setWindowIcon(QIcon(icon_png))
        self.resize(1120, 640)
        self.setStyleSheet(STYLESHEET)
        self.cfg = cfgmod.load()
        self.lib: Library | None = None
        self._ship_id: str | None = None
        self._skin_id: str | None = None
        self._avail: dict[str, set[str]] = {}
        self._synthetic: set[str] = set()

        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(10, 6, 10, 8)

        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)
        self.tabs.addTab(self._build_roster_tab(), "秘书组与预览")
        self.tabs.addTab(self._build_options_tab(), "显示与数据")
        self.tabs.addTab(self._build_help_tab(), "帮助")
        self.tabs.addTab(self._build_about_tab(), "关于")
        self.tabs.currentChanged.connect(self._on_tab_changed)

        btns = QHBoxLayout()
        self.btn_now = QPushButton("立刻开启屏保")
        self.btn_now.setObjectName("primary")
        self.btn_now.clicked.connect(self.run_now)
        self.btn_save = QPushButton("保存设置")
        self.btn_save.clicked.connect(self.save)
        btns.addWidget(self.btn_now)
        btns.addWidget(self.btn_save)
        btns.addStretch(1)
        self.lbl_service = QLabel("")
        self.lbl_service.setObjectName("hint")
        btns.addWidget(self.lbl_service)
        self.lbl_status = QLabel("")
        self.lbl_status.setObjectName("status")
        btns.addWidget(self.lbl_status)
        root.addLayout(btns)

        self._screen = None
        self._guide_shown = False
        self._closing = False
        sys_saver.remove_run_autostart()   # 清理旧版开机自启残留（系统屏保无需常驻）
        self.reload_library()
        self.refresh_watch_status()
        self._watch_timer = QTimer(self)
        self._watch_timer.timeout.connect(self.refresh_watch_status)
        self._watch_timer.start(5000)
        QTimer.singleShot(300, self._maybe_show_setup_guide)

    # ------------------------------------------------------------------ 提示
    def toast(self, text: str, ok: bool = True):
        """按钮操作后的成功/失败提示：底部浮层 + 状态栏。"""
        self.lbl_status.setText(text)
        if not hasattr(self, "_toast"):
            self._toast = QLabel(self)
            self._toast.setAlignment(Qt.AlignCenter)
            self._toast.hide()
        color = "#1f8f4e" if ok else "#c0392b"
        self._toast.setStyleSheet(
            f"background:{color}; color:#fff; border-radius:6px;"
            "padding:8px 18px; font-size:13px;")
        self._toast.setText(text)
        self._toast.adjustSize()
        self._toast.move(max(0, (self.width() - self._toast.width()) // 2),
                         max(0, self.height() - self._toast.height() - 70))
        self._toast.raise_()
        self._toast.show()
        QTimer.singleShot(2200, self._toast.hide)

    # ------------------------------------------------------------------ Tab1
    def _build_roster_tab(self) -> QWidget:
        page = QWidget()
        grid = QGridLayout(page)
        grid.setContentsMargins(0, 8, 0, 0)
        grid.setSpacing(10)

        # -- 左：筛选 + 角色/换装列表 --
        col_l = QVBoxLayout()
        flt = QHBoxLayout()
        self.ed_search = QLineEdit()
        self.ed_search.setPlaceholderText("搜索角色名…")
        # 输入防抖：停止输入 250ms 后再重建列表（避免每按一键就刷新）
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.timeout.connect(self.refresh_ships)
        self.ed_search.textChanged.connect(lambda _t: self._search_timer.start(250))
        self.cb_faction = QComboBox()
        self.cb_faction.addItem("全部阵营", 0)
        for k, v in NATIONALITY.items():
            self.cb_faction.addItem(v, k)
        self.cb_faction.currentIndexChanged.connect(self.refresh_ships)
        self.cb_rarity = QComboBox()
        self.cb_rarity.addItem("全部稀有度", 0)
        for k, v in RARITY.items():
            self.cb_rarity.addItem(v, k)
        self.cb_rarity.currentIndexChanged.connect(self.refresh_ships)
        flt.addWidget(self.ed_search, 2)
        flt.addWidget(self.cb_faction)
        flt.addWidget(self.cb_rarity)
        col_l.addLayout(flt)

        lists = QHBoxLayout()
        self.lw_ships = QListWidget()
        self.lw_ships.currentItemChanged.connect(self.on_ship_selected)
        self.lw_skins = QListWidget()
        self.lw_skins.setIconSize(QPixmap(96, 96).size())
        self.lw_skins.currentItemChanged.connect(self.on_skin_selected)
        lists.addWidget(self.lw_ships, 2)
        lists.addWidget(self.lw_skins, 3)
        col_l.addLayout(lists, 1)

        row = QHBoxLayout()
        self.btn_add = QPushButton("加入秘书组 →")
        self.btn_add.setObjectName("primary")
        self.btn_add.clicked.connect(self.add_to_roster)
        self.btn_preview_sel = QPushButton("预览所选换装")
        self.btn_preview_sel.clicked.connect(self.on_preview_clicked)
        row.addWidget(self.btn_add)
        row.addWidget(self.btn_preview_sel)
        row.addStretch(1)
        col_l.addLayout(row)

        holder = QWidget()
        holder.setLayout(col_l)
        grid.addWidget(holder, 0, 0, 0, 1)

        # -- 右：预览 + 秘书组 --
        col_r = QVBoxLayout()
        gb_prev = QGroupBox("预览")
        pv = QVBoxLayout(gb_prev)
        self.preview_holder = QWidget()
        self.preview_holder.setFixedSize(440, 248)
        ph = QVBoxLayout(self.preview_holder)
        ph.setContentsMargins(0, 0, 0, 0)
        self.preview = ScreensaverWindow([], self.cfg, preview=True,
                                         parent=self.preview_holder)
        ph.addWidget(self.preview)
        pv.addWidget(self.preview_holder, 0, Qt.AlignHCenter)
        col_r.addWidget(gb_prev)

        gb_roster = QGroupBox("秘书组（屏保显示此处第一个角色）")
        gl = QVBoxLayout(gb_roster)
        self.lw_roster = QListWidget()
        self.lw_roster.currentItemChanged.connect(self.on_roster_selected)
        gl.addWidget(self.lw_roster)
        rbtn = QHBoxLayout()
        for text, fn in (("上移", self.roster_up), ("下移", self.roster_down),
                         ("移除", self.roster_remove), ("清空", self.roster_clear)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            rbtn.addWidget(b)
        gl.addLayout(rbtn)
        col_r.addWidget(gb_roster, 1)

        holder_r = QWidget()
        holder_r.setLayout(col_r)
        grid.addWidget(holder_r, 0, 1, 0, 1)
        grid.setColumnStretch(0, 3)
        grid.setColumnStretch(1, 2)
        return page

    # ------------------------------------------------------------------ Tab2
    def _build_options_tab(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 8, 0, 0)
        cols = QGridLayout()
        cols.setSpacing(10)
        outer.addLayout(cols)

        # -- 闲置启动 --
        gb1 = QGroupBox("闲置启动")
        f1 = QFormLayout(gb1)
        self.chk_idle = QCheckBox("安装为系统屏保（Windows 下拉列表中显示为 Blhxscreen）")
        self.lbl_wait = QLabel("")
        self.btn_open_cpl = QPushButton("打开 Windows 屏保设置…")
        self.btn_open_cpl.clicked.connect(self.open_win_saver_settings)
        hint1 = QLabel("等待时长、启用/停用都在 Windows 屏保设置里调（本端不干预）；\n"
                       "看视频/全屏播放时 Windows 会自动跳过屏保。")
        hint1.setObjectName("hint")
        hint1.setWordWrap(True)
        f1.addRow(self.chk_idle)
        f1.addRow("当前等待时长", self.lbl_wait)
        f1.addRow("", self.btn_open_cpl)
        f1.addRow(hint1)
        cols.addWidget(gb1, 0, 0)

        # -- 画面 --
        gb2 = QGroupBox("画面")
        f2 = QFormLayout(gb2)
        self.cb_fps = QComboBox()
        self.cb_fps.addItem("30 fps（默认）", 30)
        self.cb_fps.addItem("60 fps", 60)
        self.cb_bg = QComboBox()
        self.cb_bg.addItem("深色渐变", "dark")
        self.cb_bg.addItem("立绘原图模糊压暗", "painting")
        self.cb_bg.addItem("自定义图片", "image")
        self.cb_bg.currentIndexChanged.connect(self.on_bg_changed)
        row_img = QHBoxLayout()
        self.btn_bgimg = QPushButton("选择图片…")
        self.btn_bgimg.clicked.connect(self.pick_bg_image)
        self.btn_bgimg_clear = QPushButton("清除")
        self.btn_bgimg_clear.clicked.connect(self.clear_bg_image)
        self.lbl_bgimg = QLabel("未选择")
        self.lbl_bgimg.setObjectName("hint")
        row_img.addWidget(self.btn_bgimg)
        row_img.addWidget(self.btn_bgimg_clear)
        row_img.addWidget(self.lbl_bgimg, 1)
        f2.addRow("帧率", self.cb_fps)
        f2.addRow("背景", self.cb_bg)
        f2.addRow("背景图", row_img)
        cols.addWidget(gb2, 0, 1)

        # -- 时钟 --
        gb3 = QGroupBox("时钟")
        f3 = QFormLayout(gb3)
        self.btn_color = QPushButton("选择颜色…")
        self.btn_color.clicked.connect(self.pick_clock_color)
        self.sp_csize = QSpinBox()
        self.sp_csize.setRange(30, 400)
        self.sp_csize.setSuffix(" %")
        self.sp_csize.valueChanged.connect(self.on_clock_style_changed)
        row_c = QHBoxLayout()
        row_c.addWidget(self.btn_color)
        row_c.addWidget(QLabel("大小"))
        row_c.addWidget(self.sp_csize)
        row_c.addStretch(1)
        self.chk_batt = QCheckBox("显示电量")
        self.chk_24h = QCheckBox("24 小时制")
        f3.addRow("颜色 / 大小", row_c)
        f3.addRow("", self.chk_batt)
        f3.addRow("", self.chk_24h)
        cols.addWidget(gb3, 1, 0)

        # -- 立绘 --
        gb4 = QGroupBox("立绘")
        f4 = QFormLayout(gb4)
        self.sp_scale = QSpinBox()
        self.sp_scale.setRange(20, 400)
        self.sp_scale.setSuffix(" %")
        self.sp_scale.valueChanged.connect(self.on_transform_changed)
        self.sp_offx = QSpinBox()
        self.sp_offx.setRange(-100, 100)
        self.sp_offx.setSuffix(" %")
        self.sp_offx.valueChanged.connect(self.on_transform_changed)
        self.sp_offy = QSpinBox()
        self.sp_offy.setRange(-100, 100)
        self.sp_offy.setSuffix(" %")
        self.sp_offy.valueChanged.connect(self.on_transform_changed)
        self.cb_fit = QComboBox()
        self.cb_fit.addItem("铺满裁切", "cover")
        self.cb_fit.addItem("完整显示", "contain")
        self.cb_fit.currentIndexChanged.connect(self.on_transform_changed)
        row_t = QHBoxLayout()
        row_t.addWidget(self.sp_scale)
        row_t.addWidget(QLabel("水平"))
        row_t.addWidget(self.sp_offx)
        row_t.addWidget(QLabel("垂直"))
        row_t.addWidget(self.sp_offy)
        row_t.addWidget(self.cb_fit)
        row_t.addStretch(1)
        f4.addRow("缩放 / 偏移 / 显示方式", row_t)
        hint_adj = QLabel("只对「秘书组与预览」里带 √ 标记的当前换装独立生效；切换换装自动载入各自的记忆")
        hint_adj.setObjectName("hint")
        hint_adj.setWordWrap(True)
        f4.addRow(hint_adj)
        cols.addWidget(gb4, 1, 1)

        # -- 数据与维护 --
        gb5 = QGroupBox("数据与维护")
        f5 = QFormLayout(gb5)
        row_d = QHBoxLayout()
        self.ed_data = QLineEdit()
        self.btn_browse = QPushButton("浏览…")
        self.btn_browse.clicked.connect(self.browse_data)
        self.btn_reload = QPushButton("重新加载")
        self.btn_reload.clicked.connect(self.on_reload_clicked)
        row_d.addWidget(self.ed_data, 1)
        row_d.addWidget(self.btn_browse)
        row_d.addWidget(self.btn_reload)
        f5.addRow("数据目录", row_d)

        row_i = QHBoxLayout()
        self.btn_auto_import = QPushButton("自动导入…")
        self.btn_auto_import.clicked.connect(self.auto_import)
        row_i.addWidget(self.btn_auto_import)
        lbl_i = QLabel("把浏览器下载目录中的 __blhx__ 抓取文件导入数据目录，并自动登记新角色/换装")
        lbl_i.setObjectName("hint")
        row_i.addWidget(lbl_i, 1)
        f5.addRow("素材导入", row_i)

        row_m = QHBoxLayout()
        self.btn_scan = QPushButton("扫描素材")
        self.btn_scan.clicked.connect(lambda: self.scan_library(False))
        self.btn_bake = QPushButton("生成动态立绘缓存")
        self.btn_bake.clicked.connect(self.bake_spine)
        self.btn_node = QPushButton("下载 Node 运行时…")
        self.btn_node.clicked.connect(self.download_node)
        self.btn_clear = QPushButton("清除缓存…")
        self.btn_clear.clicked.connect(self.clear_cache_menu)
        self.btn_health = QPushButton("素材健康检查…")
        self.btn_health.clicked.connect(self.check_assets)
        self.chk_show_all = QCheckBox("显示未下载的角色（灰显）")
        self.chk_show_all.toggled.connect(self.on_show_all_toggled)
        row_m.addWidget(self.btn_scan)
        row_m.addWidget(self.btn_bake)
        row_m.addWidget(self.btn_node)
        row_m.addWidget(self.btn_clear)
        row_m.addWidget(self.btn_health)
        row_m.addWidget(self.chk_show_all)
        row_m.addStretch(1)
        f5.addRow(row_m)
        self.lbl_scan = QLabel("")
        self.lbl_scan.setObjectName("hint")
        f5.addRow(self.lbl_scan)
        cols.addWidget(gb5, 2, 0, 1, 2)

        outer.addStretch(1)
        return page

    # ------------------------------------------------------------------ 帮助页
    def _exe_path(self) -> str:
        if getattr(sys, "frozen", False):
            return sys.executable
        return os.path.join(PROJECT, "main_settings.py")

    def _scraper_script(self) -> str:
        """内置油猴抓取脚本源码（打包后在 exe 资源里，源码运行在 tools/ 下）。"""
        for p in (resource_path(os.path.join("tools", "antiochus_scraper.user.js")),
                  os.path.join(PROJECT, "tools", "antiochus_scraper.user.js")):
            try:
                with open(p, encoding="utf-8") as f:
                    return f.read()
            except Exception:
                continue
        return ""

    def save_scraper_script(self):
        src = self._scraper_script()
        if not src:
            self.toast("内置抓取脚本缺失，无法保存", ok=False)
            return
        default = os.path.join(os.path.expanduser("~"), "Downloads",
                               "antiochus_scraper.user.js")
        p, _f = QFileDialog.getSaveFileName(
            self, "保存抓取脚本", default,
            "油猴脚本 (*.user.js);;所有文件 (*.*)")
        if not p:
            return
        try:
            with open(p, "w", encoding="utf-8") as f:
                f.write(src)
            self.toast(f"抓取脚本已保存：{p}")
        except Exception as e:
            self.toast(f"保存失败：{e}", ok=False)

    def _prompt_download(self) -> str:
        data_dir = (self.lib.data_dir if self.lib else
                    self.cfg.get("data_dir") or r"D://BLHX")
        return (
            "我用油猴抓取脚本把碧蓝航线素材下载到了浏览器的「下载」文件夹，"
            "文件名都以 __blhx__ 开头。请帮我把这些文件导入数据目录「" + data_dir + "」。\n"
            "规则：\n"
            "1. 文件名去掉 __blhx__ 前缀后，@@ 就是目录分隔符；例如 "
            "__blhx__spine@@qiershazhi@@qiershazhi_3@@qiershazhi_3B.skel → "
            "spine/qiershazhi/qiershazhi_3/qiershazhi_3B.skel，放到数据目录对应位置。\n"
            "2. 保留原始文件名（含 _hx 和谐版、_n 无背景等变体）。\n"
            "3. _hx 和谐版是互斥变体（不是分层）：不要和默认版 skel 放同一个 spine 目录，"
            "会被当多层叠加；需要单独放，并在 index.json 里给该角色加一个独立换装条目。\n"
            "4. 导入完成后刷新扫描缓存，并对可用的动态立绘做烘焙（生成 .spbk 缓存）。\n"
            "5. 完成后告诉我导入了哪些角色/换装、各类型素材是否齐全。")

    def _build_help_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 8, 0, 0)

        top = QHBoxLayout()
        b0 = QPushButton("保存抓取脚本…")
        b0.clicked.connect(self.save_scraper_script)
        b0c = QPushButton("复制抓取脚本")
        b0c.clicked.connect(lambda: self._copy_prompt(
            self._scraper_script(), "抓取脚本已复制，粘贴进 Tampermonkey 新脚本即可"))
        b1 = QPushButton("复制「导入」提示词")
        b1.clicked.connect(lambda: self._copy_prompt(self._prompt_download(),
                                                     "导入提示词已复制，粘贴给 AI 助手即可"))
        top.addWidget(b0)
        top.addWidget(b0c)
        top.addWidget(b1)
        top.addStretch(1)
        hint = QLabel("提示词中的数据目录已按当前设置自动填入")
        hint.setObjectName("hint")
        top.addWidget(hint)
        lay.addLayout(top)

        self.help_view = QTextBrowser()
        self.help_view.setOpenExternalLinks(True)
        self.help_view.setHtml(self._help_html())
        lay.addWidget(self.help_view, 1)
        return page

    # ------------------------------------------------------------------ 关于页
    def _build_about_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(12, 16, 12, 8)

        top = QHBoxLayout()
        icon_path = resource_path(os.path.join("resources", "icon.png"))
        if os.path.exists(icon_path):
            icon_label = QLabel()
            icon_label.setPixmap(QPixmap(icon_path).scaled(
                96, 96, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            top.addWidget(icon_label)
        head = QLabel(
            f"<b style='font-size:18px'>{APP_TITLE}</b>　"
            f"<span style='color:#5a6472'>{APP_VERSION}</span><br>"
            f"作者 GitHub：<a href='https://github.com/{APP_AUTHOR_GITHUB}'>{APP_AUTHOR_GITHUB}</a>")
        head.setTextFormat(Qt.RichText)
        head.setOpenExternalLinks(True)
        top.addWidget(head, 1)
        lay.addLayout(top)

        self.about_view = QTextBrowser()
        self.about_view.setOpenExternalLinks(True)
        self.about_view.setHtml(self._about_html())
        lay.addWidget(self.about_view, 1)
        return page

    def _about_html(self) -> str:
        css = ("body{font-family:'Microsoft YaHei UI';font-size:13px;color:#2b3240;line-height:1.6;}"
               "h2{font-size:15px;color:#2f6bff;border-bottom:1px solid #e5e8ee;padding-bottom:4px;}"
               "code{background:#f4f6f9;border-radius:4px;padding:1px 5px;"
               "font-family:Consolas,monospace;font-size:12px;}")
        return f"""<html><head><style>{css}</style></head><body>
<h2>关于本程序</h2>
<p>把游戏内「待机屏保（Idle Screen）」还原成 Windows 第三方<b>系统屏保</b>。</p>
<ul>
<li><b>三种渲染</b>：Live2D 模型 → Spine 动态立绘（预计算帧缓存 .spbk，后台加载不冻结界面）→ 静态立绘，缺啥自动降级</li>
<li><b>触发交给 Windows</b>：安装后由系统屏保机制按时调用（Windows 下拉列表显示为 Blhxscreen）；看视频/全屏播放时自动防误触</li>
<li><b>素材管线</b>：内置油猴脚本一键抓取 antiochus.dev 档案库，浏览器下载 → 导入 → 烘焙，完整教程见「帮助」页</li>
<li><b>自定义</b>：时钟颜色/大小、三种背景（深色渐变 / 立绘模糊 / 自定义图片）、每个换装独立的缩放与偏移（√ 标记）</li>
<li><b>烘焙队列</b>：勾选式后台烘焙，可切换「秘书组」/「全部已下载换装」，支持覆盖重烘与失败提示</li>
<li><b>素材健康检查</b>：检测磁盘上有但索引未登记的素材，可直接一键登记进 index.json，或复制 AI 修复提示词</li>
</ul>
<h2>开源与反馈</h2>
<p>作者 GitHub：<a href="https://github.com/{APP_AUTHOR_GITHUB}">github.com/{APP_AUTHOR_GITHUB}</a>
（问题反馈、油猴脚本与索引更新）</p>
<h2>版权声明</h2>
<p>游戏素材版权归蛮啾 / Yostar / bilibili 所有，本项目<b>仅供个人自用</b>，
请勿分发含素材的安装包（exe 本身不含素材）。</p>
</body></html>"""

    def _copy_prompt(self, text: str, msg: str):
        QApplication.clipboard().setText(text)
        self.toast(msg)

    def _help_html(self) -> str:
        data_dir = self.lib.data_dir if self.lib else (self.cfg.get("data_dir") or r"D://BLHX")
        exe = self._exe_path()
        css = ("body{font-family:'Microsoft YaHei UI';font-size:13px;color:#2b3240;line-height:1.55;}"
               "h2{font-size:15px;color:#2f6bff;border-bottom:1px solid #e5e8ee;padding-bottom:4px;}"
               "h3{font-size:13px;color:#5a6472;}"
               "pre{background:#f4f6f9;border:1px solid #e5e8ee;border-radius:6px;"
               "padding:8px 10px;font-family:Consolas,monospace;font-size:12px;white-space:pre-wrap;}"
               "code{background:#f4f6f9;border-radius:4px;padding:1px 5px;"
               "font-family:Consolas,monospace;font-size:12px;}"
               "table{border-collapse:collapse;}td,th{border:1px solid #e5e8ee;padding:4px 10px;}"
               "th{background:#f4f6f9;}")
        return f"""<html><head><style>{css}</style></head><body>
<h2>快速上手</h2>
<ol>
<li>确认「显示与数据」页的数据目录（当前：<code>{data_dir}</code>）</li>
<li>「秘书组与预览」页：选择角色与换装 → 加入秘书组（屏保显示此处第一个角色）</li>
<li>「显示与数据」页：勾选「安装为系统屏保」→ 点「保存设置」</li>
<li>点「打开 Windows 屏保设置…」→ 屏保下拉框选 <b>Blhxscreen</b> → 设置等待时长 → 应用</li>
<li>电脑闲置到时间后自动全屏显示；按<b>任意键</b>退出（鼠标不退出，点击角色可触发触摸动作）</li>
</ol>

<h2>三种显示类型（自动降级：Live2D → 动态立绘 → 静态立绘）</h2>
<table>
<tr><th>类型</th><th>素材</th><th>说明</th></tr>
<tr><td>Live2D</td><td>model3.json + moc3 + 贴图 + 动作</td><td>引擎内置，标准模型直接可用</td></tr>
<tr><td>动态立绘</td><td>skel + atlas + 贴图，另需烘焙缓存 .spbk</td><td>无缓存时自动降级为静态</td></tr>
<tr><td>静态立绘</td><td>png</td><td>直接可用</td></tr>
</table>

<h2>素材下载（浏览器脚本，实测可用）</h2>
<p>素材来自档案库 <a href="https://antiochus.dev/">antiochus.dev</a>。该站有人机验证与防批量抓取机制，
<b>不要用命令行批量下载</b>（会被封 IP，Error 1006）。正确做法是挂一个油猴脚本，用你自己的浏览器
逐个下载，文件自动保存到浏览器「下载」文件夹。</p>
<ol>
<li><b>安装扩展</b>：在 Edge / Chrome 扩展商店安装 <b>Tampermonkey（篡改猴）</b>。</li>
<li><b>拿脚本</b>：点本页上方「<b>保存抓取脚本…</b>」得到 <code>antiochus_scraper.user.js</code>（也可点「复制抓取脚本」）。</li>
<li><b>装脚本</b>：打开 Tampermonkey 管理面板 → 添加新脚本 → 全选粘贴脚本内容 → 保存
（或把 .user.js 文件拖进浏览器窗口按提示安装）。</li>
<li><b>抓素材</b>：浏览器打开 <code>https://antiochus.dev</code>，搜索角色名进入角色页
（地址形如 <code>/ship/19904/qiershazhi_3</code>）。页面右下角会出现「碧蓝航线素材抓取器」面板，直接点「<b>抓取本页素材</b>」即可
（自动识别当前页的角色/换装，无需手填 ID），等日志跑完（每个文件间隔约 2 秒，防风控，不要调小）。</li>
<li><b>导入</b>：文件会依次出现在浏览器「下载」文件夹，文件名以 <code>__blhx__</code> 开头：
<pre>__blhx__painting@@qiershazhi@@qiershazhi_3@@qiershazhi_3.png
__blhx__spine@@qiershazhi@@qiershazhi_3@@qiershazhi_3@@qiershazhi_3B.skel
__blhx__thumb@@qiershazhi@@qiershazhi_3.webp</pre>
<b>推荐：点「显示与数据」→「自动导入…」</b>（默认读取浏览器下载目录，也可浏览选择别的目录）：
程序会按文件名自动移动全部 <code>__blhx__</code> 文件到数据目录；新角色/新换装弹窗填写中文名并自动登记进
<code>index.json</code>（自动备份原索引）；和谐版自动建独立换装条目；完成后刷新素材库并弹出烘焙对话框预勾选新项。<br>
<b>兜底</b>：点上方「<b>复制「导入」提示词</b>」粘贴给 AI 助手整理。<br>
<b>手动规则</b>：去掉 <code>__blhx__</code> 前缀、把 <code>@@</code> 换成目录分隔符，就是文件在数据目录里的相对路径。
例如 <code>__blhx__spine@@yanusi@@yanusi_4@@yanusi_4@@yanusi_4.skel</code> →
<code>{data_dir}\\spine\\yanusi\\yanusi_4\\yanusi_4\\yanusi_4.skel</code></li>
<li><b>烘焙</b>：自动导入完成后会弹出「生成动态立绘缓存」对话框并预勾选新导入的动态立绘，点「开始烘焙」即可。</li>
</ol>
<p><b>文件名后缀含义</b>：<code>_hx</code> = 和谐版，<code>_n</code> = 无背景立绘
（脚本会把所有变体一起抓下来）。和谐版动态是<b>互斥变体</b>：不能和原版 skel 放同一个 spine 目录
（会被当多层叠加）——「自动导入…」会自动归到独立换装目录并生成「·和谐」条目。</p>

<h2>数据目录结构（手动导入参考）</h2>
<pre>{data_dir}\\
├─ index.json            角色/换装索引（中文名与列表靠它）
├─ thumb&lt;角色拼音&gt;&lt;换装拼音&gt;.webp
├─ painting&lt;角色拼音&gt;&lt;换装拼音&gt;\\*.png
├─ live2d&lt;角色拼音&gt;&lt;换装拼音&gt;\\&lt;key&gt;\\
├─ spine&lt;角色拼音&gt;&lt;换装拼音&gt;\\&lt;key&gt;\\
└─ spine_cache\\...\\*.spbk   动态立绘烘焙缓存</pre>
<p><b>新换装要在索引里登记</b>：程序按 <code>index.json</code> 的换装列表识别素材——
如果你手工放了一个该船<b>还没收录</b>的新换装（素材文件都在、但 index.json 里没有对应条目），
列表和「扫描素材」都不会显示它。不用自己改 JSON，把下面这句话发给 AI 助手即可：<br>
<code>请把数据目录里新换装的素材登记进 index.json：船 &lt;角色拼音&gt; 的 skins 列表加上换装 &lt;换装id&gt;
（painting 文件、spine 目录、thumb 路径），并刷新扫描缓存（scan_cache.json），完成后告诉我扫描结果。</code></p>
<p><b>其他来源</b>：游戏本体 APK 解包（AssetStudio/AssetRipper，量大且不受站点限制）。</p>

<h2>动态立绘烘焙</h2>
<p>动态立绘（Spine）需要先「烘焙」——把骨骼动画预计算成帧缓存（.spbk），屏保才能播放。</p>
<p><b>操作很简单</b>：素材加入秘书组后，点「显示与数据」页的
<b>「生成动态立绘缓存」</b>按钮即可（已内置烘焙引擎；弹窗里可切换「秘书组」或「全部已下载换装」）。</p>
<table>
<tr><th>情况</th><th>程序行为</th></tr>
<tr><td>本机没有 Node 运行时</td><td>弹窗提示，并给出「下载 Node 运行时」入口（一键下载到数据目录，免安装）</td></tr>
<tr><td>已有缓存 / 素材不是动态立绘</td><td>自动跳过</td></tr>
<tr><td>烘焙后</td><td>预览与屏保立即播放动态效果；没有缓存时该角色显示为静态立绘</td></tr>
</table>
<p>Node 运行时查找顺序：数据目录 <code>runtime\\node.exe</code> → 系统 PATH。</p>

<h2>常见问题</h2>
<table>
<tr><th>现象</th><th>说明 / 解决</th></tr>
<tr><td>到时间不出屏保</td><td>检查 Windows 屏保设置：已选 Blhxscreen、等待时长正确；设置端底部状态行可看注册状态</td></tr>
<tr><td>看视频/全屏时没触发</td><td>正常现象——播放器与全屏应用会主动阻止屏保</td></tr>
<tr><td>屏保只有一张图不动</td><td>该换装无 Live2D/Spine 或 Spine 未烘焙，自动降级为静态</td></tr>
<tr><td>杀毒软件报毒</td><td>PyInstaller 打包程序常见误报，加入白名单即可</td></tr>
<tr><td>想彻底停用</td><td>Windows 屏保设置里选「(无)」；或设置端取消勾选「安装为系统屏保」后保存</td></tr>
</table>

<h2>版权说明</h2>
<p>碧蓝航线素材版权归蛮啾/Yostar 所有，程序与素材<b>仅供个人自用</b>，请勿分发带素材的安装包。</p>
</body></html>"""

    # ------------------------------------------------------------------ 数据/扫描
    def reload_library(self):
        self.cfg = cfgmod.load()
        data_dir = cfgmod.resolve_data_dir(self.cfg)
        self.ed_data.setText(data_dir or "")
        self.lib = Library(data_dir) if data_dir else None
        self._avail = {}
        for sid in self._synthetic:
            if self.lib:
                self.lib._ships.pop(sid, None)
        self._synthetic = set()
        if self.lib:
            cached = scanner.load_cache(self.lib.data_dir)
            if cached is None:
                self.scan_library(True)
            else:
                self._apply_scan(cached)
        if self.lib and (self.lib.ships() or self._avail):
            self.lbl_status.setText(f"数据目录：{self.lib.data_dir}")
        else:
            self.lbl_status.setText("未找到素材数据目录（index.json）")
        self.refresh_ships()
        self.refresh_roster()
        self.load_options()
        if hasattr(self, "help_view"):
            self.help_view.setHtml(self._help_html())

    def scan_library(self, silent: bool = True):
        if not self.lib:
            return
        t0 = time.time()
        data = scanner.scan(self.lib.data_dir, self.lib.index)
        scanner.save_cache(self.lib.data_dir, data)
        self._apply_scan(data)
        self.refresh_ships()
        self.refresh_roster()
        if not silent:
            n_ship = len(self._avail)
            n_skin = sum(len(v) for v in self._avail.values())
            QMessageBox.information(
                self, APP_TITLE,
                f"扫描完成（{time.time()-t0:.1f} 秒）\n可用角色 {n_ship} 个 / 换装 {n_skin} 套")
            self.toast(f"扫描完成：{n_ship} 个角色 / {n_skin} 套换装")

    def _apply_scan(self, data: dict):
        self._avail = {str(k): set(str(x) for x in v)
                       for k, v in (data.get("ships") or {}).items()}
        for skey, sids in (data.get("extra") or {}).items():
            entry = scanner.build_synthetic_ship(self.lib.data_dir, skey, sids)
            if not entry:
                continue
            sid = str(entry["id"])
            if sid in self._synthetic:
                continue
            self.lib.add_ship(entry)
            self._synthetic.add(sid)
            self._avail[sid] = {str(s["id"]) for s in entry["skins"]}
        n_ship = len(self._avail)
        n_skin = sum(len(v) for v in self._avail.values())
        ts = data.get("scanned_at")
        when = time.strftime("%m-%d %H:%M", time.localtime(ts)) if ts else "未扫描"
        self.lbl_scan.setText(f"可用 {n_ship} 个角色 / {n_skin} 套换装（扫描于 {when}）")

    def on_show_all_toggled(self):
        self.refresh_ships()
        if self._ship_id:
            self.on_ship_selected(self.lw_ships.currentItem())

    def _show_all(self) -> bool:
        return self.chk_show_all.isChecked()

    # ------------------------------------------------------------------ 列表
    def refresh_ships(self):
        # 记录原选中角色：列表重建后恢复（不触发预览切换）
        prev = None
        cur = self.lw_ships.currentItem()
        if cur is not None:
            prev = str(cur.data(Qt.UserRole))
        elif self._ship_id:
            prev = str(self._ship_id)
        self.lw_ships.clear()
        if not self.lib:
            return
        kw = self.ed_search.text().strip().lower()
        fac = self.cb_faction.currentData() or 0
        rar = self.cb_rarity.currentData() or 0
        show_all = self._show_all()
        for s in self.lib.ships():
            sid = str(s["id"])
            avail = self._avail.get(sid, set())
            if not avail and not show_all:
                continue
            if kw and kw not in (s.get("name") or "").lower():
                continue
            if fac and s.get("nationality") != fac:
                continue
            if rar and s.get("rarity") != rar:
                continue
            label = (f"{s.get('name')}  [{NATIONALITY.get(s.get('nationality'), '?')}"
                     f"·{RARITY.get(s.get('rarity'), '?')}]")
            if not avail:
                label += "（未下载）"
            it = QListWidgetItem(label)
            it.setData(Qt.UserRole, sid)
            if not avail:
                it.setForeground(GRAY)
            self.lw_ships.addItem(it)
        if self.lw_ships.count() <= 0:
            return
        if prev:
            # 恢复原选中（搜索/筛选过滤时保持当前角色不动，预览也不切换）
            for i in range(self.lw_ships.count()):
                if str(self.lw_ships.item(i).data(Qt.UserRole)) == prev:
                    self.lw_ships.blockSignals(True)
                    self.lw_ships.setCurrentRow(i)
                    self.lw_ships.blockSignals(False)
                    break
        elif not self._ship_id:
            self.lw_ships.setCurrentRow(0)      # 首次启动：自动选中第一个角色（触发建换装列表/预览）

    def on_ship_selected(self, cur, _prev=None):
        self.lw_skins.clear()
        self._ship_id = cur.data(Qt.UserRole) if cur else None
        self._skin_id = None
        if not self.lib or not self._ship_id:
            return
        avail = self._avail.get(str(self._ship_id), set())
        show_all = self._show_all()
        for sk in self.lib.skins(self._ship_id):
            sid = str(sk["id"])
            if sid not in avail and not show_all:
                continue
            kinds = self.lib.skin_kinds(sk)
            tag = " / ".join(KIND_LABEL[k] for k in kinds) or "未下载"
            it = QListWidgetItem(f"{sk.get('name')}\n{tag}")
            it.setData(Qt.UserRole, sid)
            tp = self.lib.thumb_path(self._ship_id, sid)
            if tp:
                it.setIcon(QIcon(load_pixmap(tp, (96, 96))))
            if not kinds:
                it.setForeground(GRAY)
            self.lw_skins.addItem(it)
        if self.lw_skins.count() > 0:
            self.lw_skins.setCurrentRow(0)      # 自动选中第一个，换装少时一键可加

    def on_skin_selected(self, cur, _prev=None):
        self._skin_id = cur.data(Qt.UserRole) if cur else None
        if cur is not None and self._ship_id:
            self.preview_selected()      # 切换装即预览并载入该换装的记忆调整

    def on_roster_selected(self, cur, _prev=None):
        if not cur or not self.lib:
            return
        ship_id, skin_id = cur.data(Qt.UserRole)
        spec = self.lib.resolve(ship_id, skin_id)
        if not spec:
            return                      # 缺失条目（灰显）：不切换调整目标，保持上一个可用换装
        self._adj_key_cur = f"{ship_id}/{skin_id}"
        self.preview.set_specs([spec])
        self._load_skin_adjust_ui(self._adj_key())
        self._mark_adj_target()

    # ------------------------------------------------------------------ 秘书组
    def refresh_roster(self):
        self.lw_roster.clear()
        if not self.lib:
            return
        for item in cfgmod.clean_roster(self.cfg):
            ship = self.lib.ship(item["ship"])
            skin = self.lib.skin(item["ship"], item["skin"]) if item["skin"] else None
            name = (f"{ship.get('name') if ship else item['ship']}"
                    f" · {skin.get('name') if skin else '默认'}")
            avail = self._avail.get(str(item["ship"]), set())
            missing = str(item["skin"]) not in avail
            if missing:
                name += "（缺失）"
            it = QListWidgetItem(name)
            it.setData(Qt.UserRole, (item["ship"], item["skin"]))
            it.setData(Qt.UserRole + 1, name)
            if missing:
                it.setForeground(GRAY)
            self.lw_roster.addItem(it)
        self._mark_adj_target()

    def _current_selection(self) -> tuple[str | None, str | None]:
        """直接从列表控件读当前选择（避免内部状态过期）。"""
        ship_id = self._ship_id
        skin_id = self._skin_id
        it = self.lw_ships.currentItem()
        if it is not None:
            ship_id = str(it.data(Qt.UserRole))
        it = self.lw_skins.currentItem()
        if it is not None:
            skin_id = str(it.data(Qt.UserRole))
        if ship_id and not skin_id and self.lib:
            avail = self._avail.get(str(ship_id), set())
            for sk in self.lib.skins(ship_id):
                if str(sk["id"]) in avail:
                    skin_id = str(sk["id"])
                    break
        return (str(ship_id) if ship_id else None,
                str(skin_id) if skin_id else None)

    def _save_roster(self):
        """秘书组改动立即写盘，重启/关窗都不丢。"""
        self.cfg["roster"] = self._roster_list()
        cfgmod.save(self.cfg)

    def add_to_roster(self):
        ship_id, skin_id = self._current_selection()
        if not ship_id or not skin_id:
            self.toast("请先选择角色和换装", ok=False)
            return
        avail = self._avail.get(str(ship_id), set())
        if str(skin_id) not in avail and self.lib.resolve(ship_id, skin_id) is None:
            self.toast("该换装素材缺失，无法加入", ok=False)
            return
        roster = cfgmod.clean_roster(self.cfg)
        if len(roster) >= MAX_ROSTER:
            self.toast(f"秘书组已满（最多 {MAX_ROSTER} 个）", ok=False)
            return
        key = (str(ship_id), str(skin_id))
        for r in roster:
            if (str(r["ship"]), str(r["skin"])) == key:
                self.toast("已在秘书组中", ok=False)
                return
        roster.append({"ship": str(ship_id), "skin": str(skin_id)})
        self.cfg["roster"] = roster
        self.refresh_roster()
        self.preview_selected()
        self._save_roster()
        self.toast("已加入秘书组并保存")

    def _roster_list(self) -> list[dict]:
        out = []
        for i in range(self.lw_roster.count()):
            ship_id, skin_id = self.lw_roster.item(i).data(Qt.UserRole)
            out.append({"ship": ship_id, "skin": skin_id})
        return out

    def roster_remove(self):
        row = self.lw_roster.currentRow()
        if row < 0:
            self.toast("请先选中要移除的条目", ok=False)
            return
        self.lw_roster.takeItem(row)
        self._save_roster()
        self.toast("已从秘书组移除并保存")

    def roster_clear(self):
        self.lw_roster.clear()
        self._save_roster()
        self.toast("秘书组已清空并保存")

    def _roster_move(self, delta: int):
        row = self.lw_roster.currentRow()
        new = row + delta
        if row < 0 or new < 0 or new >= self.lw_roster.count():
            return
        # 移动条目不改变选中换装的内容：屏蔽中间信号，避免反复触发预览重载
        self.lw_roster.blockSignals(True)
        try:
            it = self.lw_roster.takeItem(row)
            self.lw_roster.insertItem(new, it)
            self.lw_roster.setCurrentRow(new)
        finally:
            self.lw_roster.blockSignals(False)
        self._save_roster()
        self.toast("已上移并保存" if delta < 0 else "已下移并保存")

    def roster_up(self):
        self._roster_move(-1)

    def roster_down(self):
        self._roster_move(1)

    # ------------------------------------------------------------------ 预览/选项
    def preview_selected(self):
        if not self.lib:
            return
        ship_id, skin_id = self._current_selection()
        if not ship_id:
            return
        spec = self.lib.resolve(ship_id, skin_id)
        if not spec:
            # 素材缺失：不切换调整目标（控件保持上一个可用换装），避免写脏 skin_adjust
            self.toast("该换装没有可用素材，无法预览/调整", ok=False)
            return
        self._adj_key_cur = f"{ship_id}/{skin_id}"
        self.preview.set_specs([spec])
        self._load_skin_adjust_ui(self._adj_key())
        self._mark_adj_target()

    def on_preview_clicked(self):
        if not self._ship_id or not self._skin_id:
            self.toast("请先选择角色和换装", ok=False)
            return
        self.preview_selected()
        self.toast("已加载预览")

    def _apply_color_button(self):
        self.btn_color.setStyleSheet(
            f"QPushButton {{ background-color: {self._clock_color}; }}")
        self.btn_color.setText(self._clock_color)

    def pick_clock_color(self):
        col = QColorDialog.getColor(QColor(self._clock_color), self, "选择时钟颜色")
        if col.isValid():
            self._clock_color = col.name()
            self._apply_color_button()
            self.on_clock_style_changed()
            self.toast(f"时钟颜色已更新为 {self._clock_color}")

    def on_clock_style_changed(self):
        self.cfg["clock_color"] = self._clock_color
        self.cfg["clock_size"] = int(self.sp_csize.value())
        self.preview.cfg = self.cfg
        self.preview.apply_clock_style()

    def _adj_key(self) -> str | None:
        """当前正在预览/设置的换装键（ship/skin）。"""
        return getattr(self, "_adj_key_cur", None) or None

    def _mark_adj_target(self):
        """秘书组列表里给当前正在设置的换装（_adj_key_cur）加 √ 标记，方便确认。"""
        if not hasattr(self, "lw_roster"):
            return
        key = self._adj_key()
        for i in range(self.lw_roster.count()):
            it = self.lw_roster.item(i)
            base = it.data(Qt.UserRole + 1)
            if base is None:
                base = it.text().lstrip("√ ").strip()
                it.setData(Qt.UserRole + 1, base)
            pair = it.data(Qt.UserRole)
            k = f"{pair[0]}/{pair[1]}" if isinstance(pair, (tuple, list)) and len(pair) == 2 else ""
            it.setText(("√ " + base) if key and k == key else base)

    def _on_tab_changed(self, _idx: int):
        """切页签时把立绘调整控件同步为当前换装的记忆值（避免显示残留的最后一次值）。"""
        self._load_skin_adjust_ui(self._adj_key())

    def _load_skin_adjust_ui(self, key: str | None):
        """把某换装的记忆调整值载入控件（无记录用全局默认）。阻塞信号防止载入触发写入。"""
        widgets = (self.sp_scale, self.sp_offx, self.sp_offy, self.cb_fit)
        for wgt in widgets:
            wgt.blockSignals(True)
        try:
            adj = (self.cfg.get("skin_adjust", {}) or {}).get(key or "", {}) if key else {}
            self.sp_scale.setValue(int(adj.get("art_scale", self.cfg.get("art_scale", 100) or 100)))
            self.sp_offx.setValue(int(adj.get("art_offset_x", self.cfg.get("art_offset_x", 0) or 0)))
            self.sp_offy.setValue(int(adj.get("art_offset_y", self.cfg.get("art_offset_y", 0) or 0)))
            i = self.cb_fit.findData(adj.get("fit", "cover"))
            self.cb_fit.setCurrentIndex(max(0, i))
        finally:
            for wgt in widgets:
                wgt.blockSignals(False)

    def on_transform_changed(self):
        """缩放/偏移/fit 改动 → 写入当前换装的独立记忆并立即在预览生效。"""
        key = self._adj_key()
        if not key:
            return
        sa = self.cfg.get("skin_adjust")
        if not isinstance(sa, dict):
            sa = {}
            self.cfg["skin_adjust"] = sa
        adj = sa.setdefault(key, {})
        adj["art_scale"] = int(self.sp_scale.value())
        adj["art_offset_x"] = int(self.sp_offx.value())
        adj["art_offset_y"] = int(self.sp_offy.value())
        adj["fit"] = self.cb_fit.currentData() or "cover"
        self.preview.cfg = self.cfg
        self.preview.apply_transform()
        try:
            cfgmod.save(self.cfg)      # 当前换装的独立记忆即时落盘
        except Exception:
            pass

    def load_options(self):
        c = self.cfg
        self.chk_idle.setChecked(sys_saver.status().get("ours", False))
        idx = self.cb_fps.findData(int(c.get("fps", 30) or 30))
        self.cb_fps.setCurrentIndex(max(0, idx))
        self.chk_batt.setChecked(bool(c.get("show_battery", True)))
        self.chk_24h.setChecked(bool(c.get("clock_24h", False)))
        idx = self.cb_bg.findData(c.get("bg_style", "dark"))
        self.cb_bg.setCurrentIndex(max(0, idx))
        self._set_bg_image_label(c.get("bg_image", "") or "")
        self._clock_color = c.get("clock_color", "#FFFFFF") or "#FFFFFF"
        self._apply_color_button()
        self.sp_csize.setValue(int(c.get("clock_size", 100) or 100))
        # 立绘调整控件按当前选中换装的独立记忆载入（无记录才用全局默认），blockSignals 防写回
        self._load_skin_adjust_ui(self._adj_key())

    def collect(self) -> dict:
        c = dict(self.cfg)
        c["roster"] = self._roster_list()
        c["fps"] = int(self.cb_fps.currentData())
        c["show_battery"] = self.chk_batt.isChecked()
        c["clock_24h"] = self.chk_24h.isChecked()
        c["bg_style"] = self.cb_bg.currentData()
        c["clock_color"] = self._clock_color
        c["clock_size"] = int(self.sp_csize.value())
        # 注意：缩放/偏移/显示方式是「当前换装」的独立记忆（skin_adjust），
        # 不写回全局默认 art_scale/art_offset_*，以免把某个换装的值污染成全局默认
        c["data_dir"] = self.ed_data.text().strip()
        return c

    def save(self):
        self.cfg = self.collect()
        cfgmod.save(self.cfg)
        self.preview.cfg = self.cfg
        try:
            self.preview.apply_background()
        except Exception:
            pass
        ok, err = True, ""
        if self.chk_idle.isChecked():
            ok, err = sys_saver.install()
            note = ("已安装为系统屏保。请在 Windows『屏幕保护程序设置』中选择"
                    " Blhxscreen 并调整等待时长（点按钮直达）" if ok
                    else f"安装失败：{err}")
        else:
            ok = sys_saver.uninstall()
            note = "已卸载系统屏保注册" if ok else "卸载失败"
        self.refresh_watch_status()
        self.toast(("设置已保存。" + note) if ok else (note + "，其余设置已保存"),
                   ok=ok)

    # ------------------------------------------------------------------ 屏保
    def run_now(self):
        """立刻显示屏保（进程内直接显示）。"""
        self.show_screen_now()

    def show_screen_now(self):
        if self._screen is not None:
            return
        specs = []
        if self.lib:
            specs = self.lib.resolve_roster(cfgmod.clean_roster(self.cfg))
        self._screen = ScreensaverWindow(specs, self.cfg, preview=False, standalone=False)
        self._screen.closed.connect(self._on_screen_closed)
        self._screen.setGeometry(QApplication.primaryScreen().virtualGeometry())
        self._screen.showFullScreen()
        self._screen._keep_on_top()
        self.hide()

    def _on_screen_closed(self):
        self._screen = None
        if self._closing:
            return                      # 设置端正在关闭：无需恢复显示/提示
        self.show_normal()
        self.toast("屏保已关闭，已返回设置")

    def refresh_watch_status(self):
        """系统屏保状态同步到状态行/等待时长标签。"""
        st = sys_saver.status()
        minutes = sys_saver.current_minutes()
        m_text = f"{minutes} 分钟" if minutes else "未知"
        self.lbl_wait.setText(m_text + "（在 Windows 屏保设置中调整）")
        if st.get("ours"):
            line = f"系统屏保 Blhxscreen：已注册 · 等待 {m_text}"
        else:
            line = "系统屏保：未安装（勾选后点「保存设置」）"
        self.lbl_service.setText(line)

    def open_win_saver_settings(self):
        """直达 Windows『屏幕保护程序设置』。"""
        try:
            sp.Popen(["control", "desk.cpl,,1"])
            self.toast("已打开 Windows 屏保设置（选择 Blhxscreen 并调整等待时长）")
        except Exception as e:
            self.toast(f"打开失败：{e}", ok=False)

    # ------------------------------------------------------------------ 背景
    def _set_bg_image_label(self, path: str):
        if path:
            self.lbl_bgimg.setText(os.path.basename(path))
            self.lbl_bgimg.setToolTip(path)
        else:
            self.lbl_bgimg.setText("未选择")
            self.lbl_bgimg.setToolTip("")

    def pick_bg_image(self):
        p, _f = QFileDialog.getOpenFileName(
            self, "选择背景图片", "",
            "图片 (*.jpg *.jpeg *.png *.webp *.bmp);;所有文件 (*.*)")
        if not p:
            return
        self.cfg["bg_image"] = p
        self.cfg["bg_style"] = "image"
        self._set_bg_image_label(p)
        if self.cb_bg.currentData() != "image":
            self.cb_bg.setCurrentIndex(self.cb_bg.findData("image"))
        self._refresh_preview_background()

    def clear_bg_image(self):
        self.cfg["bg_image"] = ""
        self._set_bg_image_label("")
        self._refresh_preview_background()

    def on_bg_changed(self):
        d = self.cb_bg.currentData()
        if d:
            self.cfg["bg_style"] = d
        self._refresh_preview_background()

    def _refresh_preview_background(self):
        pw = getattr(self, "preview", None)
        if pw is None:
            return
        pw.cfg = self.cfg
        try:
            pw.apply_background()
        except Exception:
            pass

    # ------------------------------------------------------------------ 首次引导
    def _data_ready(self) -> bool:
        """当前是否有可用素材（索引里有角色，或扫描出了素材）。"""
        return bool(self.lib and (self.lib.ships() or self._avail))

    def _release_builtin_index(self, data_dir: str) -> bool:
        """数据目录没有 index.json 时释放内置索引；已有则不动（保护手工维护的条目）。"""
        dst = os.path.join(data_dir, "index.json")
        if os.path.exists(dst):
            return False
        src = ""
        for p in (resource_path(os.path.join("resources", "index.json")),
                  os.path.join(PROJECT, "resources", "index.json")):
            if os.path.exists(p):
                src = p
                break
        if not src:
            return False
        try:
            os.makedirs(data_dir, exist_ok=True)
            shutil.copyfile(src, dst)
            return True
        except Exception:
            return False

    @staticmethod
    def _default_data_dir_choice() -> str:
        """默认数据目录：按优先级取所在盘存在的第一个（有 D 盘用 D:\\BLHX）。"""
        for d in cfgmod.default_data_dirs():
            root = os.path.splitdrive(d)[0] + os.sep
            if os.path.isdir(root):
                return d
        return os.path.join(appdata_dir(), "assets")

    def create_default_data_dir(self):
        """创建默认数据目录 + 释放内置索引，并刷新素材库。"""
        d = self._default_data_dir_choice()
        try:
            os.makedirs(d, exist_ok=True)
        except Exception as e:
            self.toast(f"创建数据目录失败：{e}", ok=False)
            return
        released = self._release_builtin_index(d)
        self.cfg["data_dir"] = d
        cfgmod.save(self.cfg)
        self.reload_library()
        self.toast(f"已创建数据目录 {d}" + ("（已释放内置索引）" if released else ""))

    def _maybe_show_setup_guide(self):
        """启动引导：没有可用素材时提示去准备数据目录 / 看教程。"""
        if self._guide_shown or self._data_ready():
            return
        self._guide_shown = True
        box = QMessageBox(self)
        box.setWindowTitle(APP_TITLE)
        box.setIcon(QMessageBox.Information)
        box.setText("还没有可用的素材数据")
        box.setInformativeText(
            "屏保需要「素材数据目录」才能显示内容（目录里的 index.json 用于识别角色）。\n"
            "· 点「创建默认数据目录」：程序建好目录并放入内置索引，"
            "之后按帮助页的脚本教程抓素材放进去即可；\n"
            "· 或点「选择数据目录」：指向你已经放好素材的文件夹。")
        b_create = box.addButton("创建默认数据目录", QMessageBox.AcceptRole)
        b_pick = box.addButton("选择数据目录…", QMessageBox.ActionRole)
        b_help = box.addButton("打开素材下载教程", QMessageBox.ActionRole)
        box.addButton("暂不", QMessageBox.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked is b_create:
            self.create_default_data_dir()
        elif clicked is b_pick:
            self.browse_data()
        elif clicked is b_help:
            self.tabs.setCurrentIndex(2)

    # ------------------------------------------------------------------ 数据
    def browse_data(self):
        d = QFileDialog.getExistingDirectory(self, "选择数据目录", self.ed_data.text().strip())
        if not d:
            return
        note = ""
        # 空目录 / 像数据目录的文件夹（有素材子目录）才自动释放内置索引，避免污染无关目录
        if not os.path.exists(os.path.join(d, "index.json")):
            try:
                names = set(os.listdir(d))
            except Exception:
                names = set()
            if not names or names & {"painting", "spine", "live2d", "thumb"}:
                if self._release_builtin_index(d):
                    note = "，已释放内置索引"
        self.ed_data.setText(d)
        self.cfg["data_dir"] = d
        self.reload_library()
        self.toast("数据目录已切换" + note)

    def on_reload_clicked(self):
        self.reload_library()
        self.toast("已重新加载")

    def bake_spine(self):
        from .spine_bake import can_bake
        data_dir = self.lib.data_dir if self.lib else None
        ok, msg = can_bake(data_dir)
        if not ok:
            box = QMessageBox(self)
            box.setWindowTitle(APP_TITLE)
            box.setText(msg)
            box.setInformativeText("现在下载 Node 运行时到数据目录吗？")
            b_dl = box.addButton("下载 Node 运行时", QMessageBox.AcceptRole)
            box.addButton("取消", QMessageBox.RejectRole)
            box.exec()
            if box.clickedButton() is b_dl:
                self.download_node()
            return
        if not self.lib:
            return
        BakeDialog(self, self).exec()

    def collect_bake_jobs(self) -> list:
        """收集秘书组各换装的烘焙状态：[(label, status, skels, cache)]。"""
        out = []
        if not self.lib:
            return out
        for item in cfgmod.clean_roster(self.cfg):
            ship = self.lib.ship(item["ship"])
            skin = self.lib.skin(item["ship"], item["skin"])
            name = (f"{ship.get('name') if ship else item['ship']}"
                    f" · {skin.get('name') if skin else '默认'}")
            r = self.lib.spine_skels(item["ship"], item["skin"])
            if r is None:
                spine_refs = (skin or {}).get("spine") or []
                if spine_refs and not any(self.lib.exists(it.get("dir")) for it in spine_refs):
                    status = "素材缺失"
                else:
                    status = "非动态立绘"
                out.append((name, status, None, None))
                continue
            skels, cache = r
            status = "已烘焙" if os.path.exists(cache) else "待烘焙"
            out.append((name, status, skels, cache))
        return out

    def collect_all_bake_jobs(self) -> list:
        """收集数据目录里所有可用换装的动态立绘烘焙状态（不限于秘书组）。"""
        out = []
        if not self.lib:
            return out
        for ship in self.lib.ships():
            sid = str(ship["id"])
            for skin_id in sorted(self._avail.get(sid, set())):
                r = self.lib.spine_skels(sid, skin_id)
                if not r:
                    continue
                skels, cache = r
                skin = self.lib.skin(sid, skin_id)
                label = (f"{ship.get('name') or sid} · "
                         f"{(skin or {}).get('name') or skin_id}")
                status = "已烘焙" if os.path.exists(cache) else "待烘焙"
                out.append((label, status, skels, cache))
        out.sort(key=lambda x: x[0])
        return out

    # ------------------------------------------------------------------ 自动导入
    def _extra_bake_jobs(self, res: dict, groups: list) -> list:
        """本次导入涉及的动态立绘换装 → BakeDialog 格式的待烘焙条目。"""
        jobs = []
        sids_by_key: dict = {}
        for g in groups:
            sids_by_key.setdefault(g.skey, set()).add(g.sid)
        for ship_id in res.get("touched_ships", []):
            ship = self.lib.ship(ship_id)
            if not ship:
                continue
            want = sids_by_key.get(ship.get("key"), set())
            for sk in ship.get("skins", []):
                if str(sk["id"]) not in want:
                    continue
                r = self.lib.spine_skels(ship_id, sk["id"])
                if not r:
                    continue
                skels, cache = r
                label = f"{ship.get('name')} · {sk.get('name')}"
                status = "已烘焙" if os.path.exists(cache) else "待烘焙"
                jobs.append((label, status, skels, cache))
        return jobs

    def auto_import(self):
        """从下载目录（或自选目录）自动导入 __blhx__ 文件并登记索引。"""
        if not self.lib:
            self.toast("请先设置数据目录", ok=False)
            return
        dlg = _AutoImportDialog(self, self)
        if dlg.exec() != QDialog.Accepted or not dlg.result_summary:
            return
        res = dlg.result_summary
        self.scan_library(True)
        self.reload_library()
        parts = [f"移动 {res['moved']} 个文件"]
        if res["skipped_same"]:
            parts.append(f"跳过 {res['skipped_same']} 个（目标已存在且相同）")
        if res["conflicts"]:
            parts.append(f"冲突 {len(res['conflicts'])} 个（目标已存在且不同，未覆盖）")
        if res["failed"]:
            parts.append(f"失败 {len(res['failed'])} 个")
        text = "；".join(parts) + "\n索引已更新，素材库已刷新。"
        if res["conflicts"]:
            text += "\n冲突文件：" + "、".join(res["conflicts"][:5])
        if res["failed"]:
            text += "\n失败详情：" + "、".join(res["failed"][:3])
        QMessageBox.information(self, APP_TITLE, text)
        self.toast(f"自动导入完成：移动 {res['moved']} 个文件")

        jobs = self._extra_bake_jobs(res, dlg.imported_groups)
        pending = [j for j in jobs if j[1] == "待烘焙"]
        if pending:
            from .spine_bake import can_bake
            ok, _msg = can_bake(self.lib.data_dir)
            if ok:
                BakeDialog(self, self, extra_jobs=jobs).exec()
            else:
                self.toast("有新增动态立绘待烘焙，请先下载 Node 运行时", ok=False)

    # ------------------------------------------------------------------ 素材健康检查
    def check_assets(self):
        """检查「文件在磁盘但 index.json 没登记」的素材，并可生成 AI 修复提示词。"""
        if not self.lib:
            self.toast("请先设置数据目录", ok=False)
            return
        issues = self._scan_unregistered()
        _HealthDialog(self, self, issues, self.lib.data_dir).exec()

    def _scan_unregistered(self) -> list:
        """扫描磁盘上存在但 index.json 未登记的素材。

        返回 [(paths: list[str], desc: str)]，同一未登记换装的多类文件合并为一条。
        """
        base = self.lib.data_dir
        ships_by_key = {}
        for s in (self.lib.index or {}).get("ships", []):
            k = s.get("key")
            if k:
                ships_by_key.setdefault(str(k), s)
        issues = []

        def dirs_of(path):
            try:
                return [n for n in os.listdir(path)
                        if os.path.isdir(os.path.join(path, n))]
            except OSError:
                return []

        def files_of(path, ext):
            try:
                return [n for n in os.listdir(path) if n.lower().endswith(ext)]
            except OSError:
                return []

        def skin_of(ship, sid):
            if not ship:
                return None
            for sk in ship.get("skins", []):
                if str(sk.get("id")) == str(sid):
                    return sk
            return None

        # (skey, sid) -> 未登记信息（合并 painting/spine/thumb）
        pending: dict = {}

        def mark(paths, skey, sid, ship, kind):
            skin_known = skin_of(ship, sid) is not None
            entry = pending.setdefault(
                (skey, sid), {"paths": [], "ship_known": ship is not None,
                              "skin_known": skin_known, "kinds": set()})
            entry["paths"].extend(paths)
            entry["kinds"].add(kind)

        for skey in dirs_of(os.path.join(base, "painting")):
            ship = ships_by_key.get(skey)
            for sid in dirs_of(os.path.join(base, "painting", skey)):
                skin = skin_of(ship, sid)
                pngs = [f"painting/{skey}/{sid}/{fn}"
                        for fn in files_of(os.path.join(base, "painting", skey, sid), ".png")]
                if skin is None:
                    mark(pngs, skey, sid, ship, "立绘")
                else:
                    known = {str(it.get("file")).replace("\\", "/")
                             for it in skin.get("painting", [])}
                    extra = [p for p in pngs if p not in known]
                    if extra:
                        issues.append((extra, f"换装「{sid}」已登记，但这些立绘文件未在 painting 列表中"))
        for skey in dirs_of(os.path.join(base, "spine")):
            ship = ships_by_key.get(skey)
            for sid in dirs_of(os.path.join(base, "spine", skey)):
                skin = skin_of(ship, sid)
                sroot = os.path.join(base, "spine", skey, sid)
                for key in dirs_of(sroot):
                    d = f"spine/{skey}/{sid}/{key}"
                    if skin is None:
                        mark([d + "/"], skey, sid, ship, "动态立绘")
                    else:
                        known_dirs = {str(it.get("dir")).replace("\\", "/")
                                      for it in skin.get("spine", [])}
                        if d not in known_dirs:
                            issues.append(([d + "/"],
                                           f"换装「{sid}」已登记，但该 spine 目录未在 spine 列表中"))
        for skey in dirs_of(os.path.join(base, "thumb")):
            ship = ships_by_key.get(skey)
            for fn in files_of(os.path.join(base, "thumb", skey), ".webp"):
                sid = fn[:-5]
                if skin_of(ship, sid) is None:
                    mark([f"thumb/{skey}/{fn}"], skey, sid, ship, "缩略图")

        for (skey, sid), entry in pending.items():
            where = ("船与换装均未登记" if not entry["ship_known"]
                     else "换装未登记（船已在索引）")
            kinds = "/".join(sorted(entry["kinds"]))
            issues.append((entry["paths"], f"船「{skey}」换装「{sid}」：{where}，含{kinds}"))
        return issues

    def download_node(self):
        """从 nodejs.org 官方直链下载 node.exe 到数据目录 runtime\（后台线程+进度）。"""
        if not self.lib:
            self.toast("请先设置数据目录", ok=False)
            return
        dest_dir = self.lib.data_dir
        if hasattr(self, "_node_dl") and self._node_dl.isRunning():
            self.toast("正在下载中…", ok=False)
            return

        from .spine_bake import find_node
        if find_node(dest_dir) and not os.path.exists(
                os.path.join(dest_dir, "runtime", "node.exe")):
            self.toast("系统已安装 Node.js，无需下载")
            return

        dlg = QProgressDialog("正在下载 Node 运行时…", "取消", 0, 100, self)
        dlg.setWindowTitle(APP_TITLE)
        dlg.setWindowModality(Qt.WindowModal)
        dlg.setMinimumDuration(0)

        self._node_dl = _NodeDownloader(dest_dir, dlg)
        self._node_dlg = dlg
        self._node_dl.progress.connect(lambda done, total:
            dlg.setValue(int(done * 100 / total) if total else 0))
        self._node_dl.finished_sig.connect(self._node_dl_done)
        dlg.canceled.connect(self._node_dl.cancel)   # 「取消」真正中止下载线程
        self._node_dl.start()

    def _node_dl_done(self, ok: bool, info: str):
        dlg = getattr(self, "_node_dlg", None)
        if dlg is not None:
            try:
                dlg.close()
            except Exception:
                pass
            self._node_dlg = None
        if ok:
            self.toast("Node 运行时已就绪（数据目录 runtime\node.exe）")
        elif info == "已取消":
            self.toast("已取消下载 Node 运行时")
        else:
            QMessageBox.warning(self, APP_TITLE, info)

    def clear_cache_menu(self):
        if not self.lib:
            return
        box = QMessageBox(self)
        box.setWindowTitle(APP_TITLE)
        all_c, orphans = scanner.find_bake_caches(self.lib.data_dir)
        parts = scanner.find_part_files(self.lib.data_dir)
        size_all = sum(os.path.getsize(p) for p in all_c if os.path.exists(p))
        size_orp = sum(os.path.getsize(p) for p in orphans if os.path.exists(p))
        size_part = sum(os.path.getsize(p) for p in parts if os.path.exists(p))
        box.setText(
            "选择要清理的内容：\n\n"
            f"· 烘焙缓存 {len(all_c)} 个（{size_all/1e6:.1f} MB），"
            f"其中孤儿 {len(orphans)} 个（{size_orp/1e6:.1f} MB）\n"
            f"· 下载残留 .part {len(parts)} 个（{size_part/1e6:.1f} MB）\n\n"
            "烘焙缓存清除后可随时重新生成。")
        b_orp = box.addButton("只清孤儿缓存", QMessageBox.AcceptRole)
        b_all = box.addButton("清全部烘焙缓存", QMessageBox.DestructiveRole)
        b_deep = box.addButton("深度清理（含扫描缓存）", QMessageBox.DestructiveRole)
        box.addButton("取消", QMessageBox.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked is b_orp:
            freed = scanner.remove_files(orphans)
            msg = f"已清除 {len(orphans)} 个孤儿缓存"
        elif clicked is b_all:
            freed = scanner.remove_files(all_c)
            msg = f"已清除 {len(all_c)} 个烘焙缓存"
        elif clicked is b_deep:
            targets = list(parts)
            cache_file = os.path.join(self.lib.data_dir, scanner.CACHE_NAME)
            if os.path.exists(cache_file):
                targets.append(cache_file)
            freed = scanner.remove_files(targets)
            msg = "深度清理完成"
        else:
            return
        self.reload_library()
        QMessageBox.information(self, APP_TITLE, f"{msg}，释放 {freed/1e6:.1f} MB")
        self.toast(f"{msg}，释放 {freed/1e6:.1f} MB")

    # ------------------------------------------------------------------ 窗口
    def show_normal(self):
        self.show()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, e):
        """关闭窗口即退出（触发由 Windows 屏保机制负责，无需常驻）。"""
        self._closing = True
        # 若 Node 下载线程还在跑：取消并等它结束，避免运行中的 QThread 被销毁导致崩溃
        dl = getattr(self, "_node_dl", None)
        if dl is not None and dl.isRunning():
            try:
                dl.cancel()
                if not dl.wait(2000):     # 网络阻塞没及时退出 → 强杀，避免关窗崩溃
                    dl.terminate()
                    dl.wait(500)
            except Exception:
                pass
        if self._screen is not None:
            try:
                self._screen._quit()
            except Exception:
                pass
        e.accept()


def run_settings(argv=None) -> int:
    argv = list(argv or sys.argv[1:])
    app = QApplication.instance() or QApplication(sys.argv[:1])
    lock = QLockFile(os.path.join(appdata_dir(), "settings.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(200):
        QMessageBox.information(None, APP_TITLE, "设置端已在运行")
        return 0
    win = SettingsWindow()
    win.show()
    return app.exec()
