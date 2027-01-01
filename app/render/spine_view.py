"""Spine 动态立绘渲染：读取烘焙缓存（.spbk）+ OpenGL 绘制。

缓存由 tools/spine_helper/bake.mjs 用官方 spine-core 4.3 烘焙：
- 静态数据（UV / 索引 / 顶点色）全局去重
- 每帧只存顶点坐标
"""
from __future__ import annotations

import os
import struct
import threading
import time

import numpy as np
from PySide6.QtCore import Qt, Signal
from PySide6.QtOpenGLWidgets import QOpenGLWidget

from OpenGL.GL import (GL_ARRAY_BUFFER, GL_BLEND, GL_CLAMP_TO_EDGE, GL_COLOR_BUFFER_BIT,
                       GL_DST_COLOR, GL_DYNAMIC_DRAW, GL_ELEMENT_ARRAY_BUFFER, GL_FLOAT,
                       GL_FRAGMENT_SHADER, GL_LINEAR, GL_LINEAR_MIPMAP_LINEAR, GL_ONE,
                       GL_ONE_MINUS_SRC_ALPHA, GL_ONE_MINUS_SRC_COLOR, GL_RGBA,
                       GL_SRC_ALPHA, GL_STATIC_DRAW, GL_TEXTURE0, GL_TEXTURE_2D,
                       GL_TEXTURE_MAG_FILTER, GL_TEXTURE_MIN_FILTER, GL_TEXTURE_WRAP_S,
                       GL_TEXTURE_WRAP_T, GL_TRIANGLES, GL_UNSIGNED_BYTE, GL_UNSIGNED_INT,
                       GL_VERTEX_SHADER, glActiveTexture, glBindBuffer, glBindTexture,
                       glBlendFunc, glBufferData, glClear, glClearColor, glDeleteTextures,
                       glDisableVertexAttribArray, glDrawElements, glEnable,
                       glEnableVertexAttribArray, glGenBuffers, glGenTextures,
                       glGenerateMipmap, glGetAttribLocation, glGetUniformLocation,
                       glTexImage2D, glTexParameteri, glUniform1i, glUniformMatrix4fv,
                       glUseProgram, glVertexAttribPointer)
from OpenGL.GL import shaders

from .glbg import GLBackground

BLEND_NORMAL, BLEND_ADDITIVE, BLEND_MULTIPLY, BLEND_SCREEN = 0, 1, 2, 3

VS = """
#version 120
attribute vec2 a_pos;
attribute vec2 a_uv;
attribute vec4 a_color;
uniform mat4 u_mvp;
varying vec2 v_uv;
varying vec4 v_color;
void main() {
    gl_Position = u_mvp * vec4(a_pos, 0.0, 1.0);
    v_uv = a_uv;
    v_color = a_color;
}
"""

FS = """
#version 120
uniform sampler2D u_tex;
varying vec2 v_uv;
varying vec4 v_color;
void main() {
    gl_FragColor = texture2D(u_tex, v_uv) * v_color;
}
"""


class _Static:
    __slots__ = ("page", "blend", "nv", "ni", "uvs", "idx", "rgba")

    def __init__(self, page, blend, nv, ni, uvs, cols, idx):
        self.page = page
        self.blend = blend
        self.nv = nv
        self.ni = ni
        self.uvs = uvs
        self.idx = idx
        r = (cols >> 16) & 0xFF
        g = (cols >> 8) & 0xFF
        b = cols & 0xFF
        a = (cols >> 24) & 0xFF
        self.rgba = np.stack([r, g, b, a], axis=1).astype(np.uint8)


class SpineCache:
    """解析 .spbk 烘焙缓存。"""

    def __init__(self, path: str):
        with open(path, "rb") as f:
            data = f.read()
        if data[:4] != b"SPBK":
            raise ValueError("不是 .spbk 缓存文件")
        off = 4
        ver, fps, frames = struct.unpack_from("<III", data, off)
        off += 12
        if ver != 2:
            raise ValueError(f"不支持的缓存版本 {ver}")
        bx, by, bw, bh = struct.unpack_from("<ffff", data, off)
        off += 16
        self.fps = fps
        self.frames = frames
        self.bounds = (bx, by, bw, bh)

        (npages,) = struct.unpack_from("<I", data, off)
        off += 4
        self.pages: list[tuple[str, int, int]] = []
        for _ in range(npages):
            (n,) = struct.unpack_from("<I", data, off)
            off += 4
            name = data[off:off + n].decode("utf-8")
            off += n
            w, h = struct.unpack_from("<II", data, off)
            off += 8
            self.pages.append((name, w, h))

        (nstat,) = struct.unpack_from("<I", data, off)
        off += 4
        self.statics: list[_Static] = []
        for _ in range(nstat):
            page, blend, nv, ni = struct.unpack_from("<IIII", data, off)
            off += 16
            uvs = np.frombuffer(data, dtype=np.float32, count=nv * 2, offset=off)
            off += nv * 8
            cols = np.frombuffer(data, dtype=np.uint32, count=nv, offset=off)
            off += nv * 4
            idx = np.frombuffer(data, dtype=np.uint32, count=ni, offset=off)
            off += ni * 4
            self.statics.append(_Static(page, blend, nv, ni, uvs, cols, idx))

        self.frame_cmds: list[list[tuple[int, np.ndarray]]] = []
        for _ in range(frames):
            (nc,) = struct.unpack_from("<I", data, off)
            off += 4
            cmds = []
            for _ in range(nc):
                (sid,) = struct.unpack_from("<I", data, off)
                off += 4
                nv = self.statics[sid].nv
                pos = np.frombuffer(data, dtype=np.float32, count=nv * 2, offset=off)
                off += nv * 8
                cmds.append((sid, pos))
            self.frame_cmds.append(cmds)
        self._data = data
        self._compute_content_bounds()

    def _compute_content_bounds(self):
        """用实际顶点坐标计算内容包围盒（比骨骼声明的 bounds 更贴合画面）。"""
        if not self.frame_cmds:
            return
        step = 4          # 抽样步长：每 4 帧采 1 帧统计极值（动画连续，误差 1-2px），加载更快
        minx = miny = float("inf")
        maxx = maxy = float("-inf")
        for f in range(0, len(self.frame_cmds), step):
            for _sid, pos in self.frame_cmds[f]:
                if pos.size < 2:
                    continue
                xs = pos[0::2]
                ys = pos[1::2]
                minx = min(minx, float(xs.min()))
                maxx = max(maxx, float(xs.max()))
                miny = min(miny, float(ys.min()))
                maxy = max(maxy, float(ys.max()))
        if minx < maxx and miny < maxy:
            self.bounds = (minx, miny, maxx - minx, maxy - miny)


class SpineView(QOpenGLWidget):
    load_failed = Signal(str)
    loaded = Signal(bool)                       # 加载结束（成功/失败都会发）
    _parsed = Signal(int, object, object, str)  # 后台解析完成：gen, cache, err, page_dir

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self._cache: SpineCache | None = None
        self._textures: list[int] = []
        self.background = GLBackground()
        self._prog = None
        self._loc_pos = self._loc_uv = self._loc_col = -1
        self._loc_mvp = self._loc_tex = -1
        self._mvp = np.eye(4, dtype=np.float32)
        self._ready = False
        self._gl_failed = False                  # initializeGL 失败（着色器/上下文不可用）
        self._pending: tuple[str, str] | None = None
        self._gen = 0                            # 加载请求代号：丢弃过期解析结果
        self._t0 = None
        self.fit = "cover"
        self.fit_scale = 1.0
        self.offset_x = 0.0
        self.offset_y = 0.0
        self.error = ""
        self._parsed.connect(self._on_parsed)

    # ------------------------------------------------------------------ GL
    def initializeGL(self):
        try:
            self._prog = shaders.compileProgram(
                shaders.compileShader(VS, GL_VERTEX_SHADER),
                shaders.compileShader(FS, GL_FRAGMENT_SHADER))
            self._loc_pos = glGetAttribLocation(self._prog, "a_pos")
            self._loc_uv = glGetAttribLocation(self._prog, "a_uv")
            self._loc_col = glGetAttribLocation(self._prog, "a_color")
            self._loc_mvp = glGetUniformLocation(self._prog, "u_mvp")
            self._loc_tex = glGetUniformLocation(self._prog, "u_tex")
            self._ready = True
        except Exception as e:
            self.error = f"着色器初始化失败: {e}"
            self._ready = False
            self._gl_failed = True
        if self._pending:
            p, d = self._pending
            self._pending = None
            self.load(p, d)

    def resizeGL(self, w: int, h: int):
        self._update_mvp()

    def _update_mvp(self):
        c = self._cache
        if c is None:
            return
        bx, by, bw, bh = c.bounds
        W, H = max(1, self.width()), max(1, self.height())
        if self.fit == "cover":
            s = max(W / max(1e-6, bw), H / max(1e-6, bh))
        else:
            s = min(W / max(1e-6, bw), H / max(1e-6, bh))
        s *= self.fit_scale
        # 锚点 = 内容中心，钉在屏幕中心（+ 用户偏移）；缩放时中心不动
        ax, ay = bx + bw / 2.0, by + bh / 2.0
        px = W / 2.0 + self.offset_x * W
        py = H / 2.0 + self.offset_y * H
        sx, sy = 2 * s / W, 2 * s / H
        tx = (px - ax * s) / W * 2 - 1
        ty = (py - ay * s) / H * 2 - 1
        m = np.array([sx, 0, 0, 0,
                      0, sy, 0, 0,
                      0, 0, 1, 0,
                      tx, ty, 0, 1], dtype=np.float32)
        self._mvp = m

    # ------------------------------------------------------------------ 加载
    def load(self, cache_path: str, page_dir: str) -> bool:
        """请求加载缓存：后台线程解析 .spbk，主线程只做 GL 贴图上传（不冻结界面）。"""
        if not self._ready:
            if self._gl_failed:
                # GL 已确定不可用（着色器/上下文失败）：立即失败回退，避免加载提示永不结束
                self.error = self.error or "OpenGL 初始化失败"
                self.load_failed.emit(self.error)
                self.loaded.emit(False)
                return False
            self._pending = (cache_path, page_dir)
            return True
        self._gen += 1
        gen = self._gen

        def worker():
            try:
                cache = SpineCache(cache_path)
                self._parsed.emit(gen, cache, None, page_dir)
            except Exception as e:
                try:
                    self._parsed.emit(gen, None, str(e), page_dir)
                except Exception:
                    pass

        threading.Thread(target=worker, daemon=True).start()
        return True

    def _on_parsed(self, gen: int, cache, err, page_dir: str):
        """后台解析完成（主线程回调）：过期请求丢弃，最新请求做 GL 上传。"""
        if gen != self._gen:
            return
        if err or cache is None:
            self.error = f"Spine 缓存加载失败: {err}"
            self._cache = None
            self.load_failed.emit(self.error)
            self.loaded.emit(False)
            return
        if not self._ready:
            self.error = "OpenGL 未就绪"
            self.loaded.emit(False)
            return
        self.makeCurrent()
        ok = False
        try:
            for t in self._textures:
                try:
                    glDeleteTextures([t])
                except Exception:
                    pass
            self._textures = [self._upload(os.path.join(page_dir, name))
                              for name, _w, _h in cache.pages]
            self._cache = cache
            self._t0 = None
            self._update_mvp()
            self.error = ""
            ok = True
        except Exception as e:
            self.error = f"Spine 缓存加载失败: {e}"
            self._cache = None
            self.load_failed.emit(self.error)
        finally:
            self.doneCurrent()
        if ok:
            self.update()
        self.loaded.emit(ok)

    def set_transform(self, scale: float = 1.0, offset_x: float = 0.0,
                      offset_y: float = 0.0, fit: str = "cover"):
        self.fit_scale = max(0.05, float(scale))
        self.offset_x = float(offset_x)
        self.offset_y = float(offset_y)
        self.fit = fit if fit in ("cover", "contain") else "cover"
        self._update_mvp()
        self.update()

    def _upload(self, path: str) -> int:
        from PIL import Image
        im = Image.open(path).convert("RGBA")
        w, h = im.size
        data = im.tobytes()
        tid = glGenTextures(1)
        glBindTexture(GL_TEXTURE_2D, tid)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR_MIPMAP_LINEAR)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE)
        glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, w, h, 0, GL_RGBA, GL_UNSIGNED_BYTE, data)
        glGenerateMipmap(GL_TEXTURE_2D)
        return int(tid)

    # ------------------------------------------------------------------ 绘制
    def paintGL(self):
        glClearColor(0.0, 0.0, 0.0, 0.0)
        glClear(GL_COLOR_BUFFER_BIT)
        self.background.draw()
        c = self._cache
        if c is None or not self._ready:
            return
        if self._t0 is None:
            self._t0 = time.perf_counter()
        idx = int((time.perf_counter() - self._t0) * c.fps) % max(1, c.frames)

        glUseProgram(self._prog)
        glUniformMatrix4fv(self._loc_mvp, 1, False, self._mvp)
        glUniform1i(self._loc_tex, 0)
        glActiveTexture(GL_TEXTURE0)
        glEnable(GL_BLEND)
        glEnableVertexAttribArray(self._loc_pos)
        glEnableVertexAttribArray(self._loc_uv)
        glEnableVertexAttribArray(self._loc_col)

        last_blend = None
        last_static = -1
        last_tex = -1
        for sid, pos in c.frame_cmds[idx]:
            st = c.statics[sid]
            if st.blend != last_blend:
                if st.blend == BLEND_ADDITIVE:
                    glBlendFunc(GL_SRC_ALPHA, GL_ONE)
                elif st.blend == BLEND_MULTIPLY:
                    glBlendFunc(GL_DST_COLOR, GL_ONE_MINUS_SRC_ALPHA)
                elif st.blend == BLEND_SCREEN:
                    glBlendFunc(GL_ONE, GL_ONE_MINUS_SRC_COLOR)
                else:
                    glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA)
                last_blend = st.blend
            if st.page != last_tex:
                glBindTexture(GL_TEXTURE_2D, self._textures[st.page])
                last_tex = st.page
            glVertexAttribPointer(self._loc_pos, 2, GL_FLOAT, False, 0, pos)
            if sid != last_static:
                glVertexAttribPointer(self._loc_uv, 2, GL_FLOAT, False, 0, st.uvs)
                glVertexAttribPointer(self._loc_col, 4, GL_UNSIGNED_BYTE, True, 0, st.rgba)
                last_static = sid
            glDrawElements(GL_TRIANGLES, st.ni, GL_UNSIGNED_INT, st.idx)

        glDisableVertexAttribArray(self._loc_pos)
        glDisableVertexAttribArray(self._loc_uv)
        glDisableVertexAttribArray(self._loc_col)
