"""GL 全屏背景：把背景 QPixmap 画成全屏 quad，供 SpineView / Live2DView 共用。

QOpenGLWidget 默认合成是不透明的，会盖住窗口里位于其下的背景 QLabel；
把背景画进 GL 内部（清屏后先画背景 quad，再画角色），时钟等普通控件仍在其上。
"""
from __future__ import annotations

import numpy as np
from PySide6.QtGui import QImage
from OpenGL.GL import (GL_ACTIVE_TEXTURE, GL_BLEND, GL_FALSE, GL_FLOAT,
                       GL_FRAGMENT_SHADER, GL_LINEAR, GL_RGBA, GL_TEXTURE0,
                       GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_TEXTURE_MIN_FILTER,
                       GL_TEXTURE_WRAP_S, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE,
                       GL_TRIANGLES, GL_UNSIGNED_BYTE, GL_UNSIGNED_INT,
                       GL_VERTEX_SHADER, glActiveTexture, glBindTexture,
                       glBlendFunc, glDeleteTextures, glDisable, glDrawElements,
                       glEnable, glEnableVertexAttribArray, glGenTextures,
                       glGetAttribLocation, glGetUniformLocation, glTexImage2D,
                       glTexParameteri, glUniform1i, glUniformMatrix4fv,
                       glUseProgram, glVertexAttribPointer, GL_ONE_MINUS_SRC_ALPHA,
                       GL_SRC_ALPHA)
from OpenGL.GL import shaders

_BG_VS = """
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

_BG_FS = """
#version 120
uniform sampler2D u_tex;
varying vec2 v_uv;
varying vec4 v_color;
void main() {
    gl_FragColor = texture2D(u_tex, v_uv) * v_color;
}
"""

_POS = np.array([-1, -1, 1, -1, 1, 1, -1, 1], dtype=np.float32)
_UV = np.array([0, 1, 1, 1, 1, 0, 0, 0], dtype=np.float32)   # v 翻转：图像首行 = GL t=0
_COL = np.full((4, 4), 255, dtype=np.uint8)
_IDX = np.array([0, 1, 2, 0, 2, 3], dtype=np.uint32)


class GLBackground:
    """持有背景纹理，在 paintGL 的 GL 上下文里调用 draw() 全屏绘制。"""

    def __init__(self):
        self._prog = None
        self._loc = {}
        self._tex = 0
        self._pm = None
        self._dirty = False

    def set_pixmap(self, pm):
        if pm is not None and pm.isNull():
            pm = None
        if pm is self._pm:
            return                      # 同一 pixmap（背景缓存命中）：不重复上传纹理
        self._pm = pm
        self._dirty = True

    # ------------------------------------------------------------------
    def _ensure(self):
        if self._prog is not None:
            return
        prog = shaders.compileProgram(
            shaders.compileShader(_BG_VS, GL_VERTEX_SHADER),
            shaders.compileShader(_BG_FS, GL_FRAGMENT_SHADER))
        self._prog = prog
        self._loc = {
            "mvp": glGetUniformLocation(prog, "u_mvp"),
            "tex": glGetUniformLocation(prog, "u_tex"),
            "pos": glGetAttribLocation(prog, "a_pos"),
            "uv": glGetAttribLocation(prog, "a_uv"),
            "col": glGetAttribLocation(prog, "a_color"),
        }

    def _upload(self):
        if self._tex:
            glDeleteTextures([self._tex])
            self._tex = 0
        if self._pm is None:
            return
        img = self._pm.toImage().convertToFormat(QImage.Format_RGBA8888)
        w, h = img.width(), img.height()
        bpl = img.bytesPerLine()
        arr = np.frombuffer(img.constBits(), dtype=np.uint8, count=bpl * h).reshape(h, bpl)
        data = np.ascontiguousarray(arr[:, :w * 4])
        tid = glGenTextures(1)
        glBindTexture(GL_TEXTURE_2D, tid)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE)
        glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, w, h, 0, GL_RGBA, GL_UNSIGNED_BYTE, data)
        self._tex = int(tid)

    def draw(self):
        """在当前 GL 上下文里全屏画背景（不透明覆盖）；无背景图则什么都不画。"""
        try:
            self._ensure()
            if self._dirty:
                self._upload()
                self._dirty = False
            if not self._tex:
                return
            L = self._loc
            glUseProgram(self._prog)
            glUniformMatrix4fv(L["mvp"], 1, GL_FALSE, np.eye(4, dtype=np.float32))
            glUniform1i(L["tex"], 0)
            glActiveTexture(GL_TEXTURE0)
            glBindTexture(GL_TEXTURE_2D, self._tex)
            glDisable(GL_BLEND)
            glEnableVertexAttribArray(L["pos"])
            glVertexAttribPointer(L["pos"], 2, GL_FLOAT, False, 0, _POS)
            glEnableVertexAttribArray(L["uv"])
            glVertexAttribPointer(L["uv"], 2, GL_FLOAT, False, 0, _UV)
            glEnableVertexAttribArray(L["col"])
            glVertexAttribPointer(L["col"], 4, GL_UNSIGNED_BYTE, True, 0, _COL)
            glDrawElements(GL_TRIANGLES, 6, GL_UNSIGNED_INT, _IDX)
            glDisableVertexAttribArray(L["pos"])
            glDisableVertexAttribArray(L["uv"])
            glDisableVertexAttribArray(L["col"])
            glEnable(GL_BLEND)
            glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA)
        except Exception:
            pass
