"""APK 版本查看器 —— 在电脑上直接查看安卓安装包的版本信息。

界面语言：Fluent Acrylic（深色 / 浅色两套，启动时跟随系统「应用模式」）
    自绘标题栏 + 单主按钮工具栏 + 340px 列表 / 详情双栏 + 内联版本对比。
用法：
    双击运行（或 python APK版本查看器.pyw）后点「添加 APK」选择安装包；
    也可以把 .apk 文件直接拖进窗口；
    选中两个安装包后自动进入「版本对比」。
命令行模式：
    python APK版本查看器.pyw --cli 某个.apk
"""

import io
import math
import os
import queue
import sys
import threading
import tkinter as tk
from collections import deque
from tkinter import filedialog
from tkinter import font as tkfont

from apkversion import ApkInfo, read_apk

try:
    from PIL import Image, ImageDraw, ImageTk
except ImportError:  # 没有 Pillow 也能跑，只是圆角会变直角
    Image = ImageDraw = ImageTk = None

try:
    import tkinterdnd2
    from tkinterdnd2.TkinterDnD import DnDWrapper

    _DND_BASES = (DnDWrapper,)  # 让根窗口本身也能作为拖放目标
except ImportError:  # 没装也照常用，只是没有拖拽
    tkinterdnd2 = None
    _DND_BASES = ()


# ======================== 设计令牌 ========================

def _hex_rgb(color):
    if isinstance(color, tuple):
        return color
    text = color.lstrip("#")
    return tuple(int(text[i:i + 2], 16) for i in (0, 2, 4))


def _mix(fg, bg, alpha):
    """把 fg 以 alpha 混到 bg 上（模拟白色/语义色的 alpha 阶梯）。"""
    fr, fg_, fb = _hex_rgb(fg)
    br, bg_, bb = _hex_rgb(bg)
    return "#%02x%02x%02x" % (
        round(fr * alpha + br * (1 - alpha)),
        round(fg_ * alpha + bg_ * (1 - alpha)),
        round(fb * alpha + bb * (1 - alpha)),
    )


# 两套实色底：深色是白 alpha 叠在深底上；浅色是冷灰层次 + 白色卡片
DARK = {
    "BASE": "#16181f",
    "W04": "#1f2128",   # 标题栏 / 列表区 / 状态栏
    "W06": "#24262c",   # 卡片 / 指标块
    "W08": "#292b31",   # chip / 幽灵按钮 / 分隔
    "W10": "#2d2f35",   # hover / 选中行
    "W12": "#32343a",   # 描边
    "W16": "#3b3d43",   # 幽灵按钮 hover / 滚动条滑块
    "W20": "#45464d",   # 滚动条 hover
    "T_HI": "#f3f3f4",
    "T_MAIN": "#ced3db",
    "T_MID": "#a5aab1",
    "T_SUB": "#7a808a",
    "T_LABEL": "#707780",
    "T_FAINT": "#676d76",
    "ACCENT": "#34d399",
    "ON_ACCENT": "#11141a",
    "DANGER_BG": "#d9645f",
    "DIFF_BG": "#24221f",
    "C_OFFICE": "#34d399",
    "C_GAMING": "#60a5fa",
    "C_TURBO": "#a78bfa",
    "C_SILENT": "#22d3ee",
    "C_EXTREME": "#f472b6",
    "C_WARM": "#fbbf24",
    "C_HOT": "#f87171",
    "C_COOL": "#5eead4",
    "C_IDLE": "#94a3b8",
}

LIGHT = {
    "BASE": "#f4f6f9",
    "W04": "#eceef3",
    "W06": "#ffffff",
    "W08": "#e4e8ef",
    "W10": "#dde3ec",
    "W12": "#cfd7e3",
    "W16": "#c1cbda",
    "W20": "#aeb9cb",
    "T_HI": "#111827",
    "T_MAIN": "#1f2937",
    "T_MID": "#374151",
    "T_SUB": "#667085",
    "T_LABEL": "#7a8494",
    "T_FAINT": "#98a2b3",
    "ACCENT": "#0f9d6b",
    "ON_ACCENT": "#ffffff",
    "DANGER_BG": "#e81123",
    "DIFF_BG": "#fdf3dc",
    "C_OFFICE": "#0f9d6b",
    "C_GAMING": "#2563eb",
    "C_TURBO": "#7c3aed",
    "C_SILENT": "#0891b2",
    "C_EXTREME": "#db2777",
    "C_WARM": "#b45309",
    "C_HOT": "#dc2626",
    "C_COOL": "#0d9488",
    "C_IDLE": "#64748b",
}

DARK_MODE = True

# 主题令牌（会被 _apply_palette 重新赋值；控件在创建/绘制时读取，切换后重建界面即可）
BASE = W04 = W06 = W08 = W10 = W12 = W16 = W20 = ""
T_HI = T_MAIN = T_MID = T_SUB = T_LABEL = T_FAINT = ""
C_OFFICE = C_GAMING = C_TURBO = C_SILENT = C_EXTREME = ""
C_WARM = C_HOT = C_COOL = C_IDLE = ""
ACCENT = ON_ACCENT = ACCENT_HOVER = DIFF_BG = DANGER_BG = ""
_HUE_PALETTE = ()


def _apply_palette(dark):
    global DARK_MODE, BASE, W04, W06, W08, W10, W12, W16, W20
    global T_HI, T_MAIN, T_MID, T_SUB, T_LABEL, T_FAINT
    global C_OFFICE, C_GAMING, C_TURBO, C_SILENT, C_EXTREME, C_WARM, C_HOT, C_COOL, C_IDLE
    global ACCENT, ON_ACCENT, ACCENT_HOVER, DIFF_BG, DANGER_BG, _HUE_PALETTE
    DARK_MODE = bool(dark)
    p = DARK if dark else LIGHT
    BASE = p["BASE"]
    W04, W06, W08, W10 = p["W04"], p["W06"], p["W08"], p["W10"]
    W12, W16, W20 = p["W12"], p["W16"], p["W20"]
    T_HI, T_MAIN, T_MID = p["T_HI"], p["T_MAIN"], p["T_MID"]
    T_SUB, T_LABEL, T_FAINT = p["T_SUB"], p["T_LABEL"], p["T_FAINT"]
    C_OFFICE, C_GAMING, C_TURBO = p["C_OFFICE"], p["C_GAMING"], p["C_TURBO"]
    C_SILENT, C_EXTREME, C_WARM = p["C_SILENT"], p["C_EXTREME"], p["C_WARM"]
    C_HOT, C_COOL, C_IDLE = p["C_HOT"], p["C_COOL"], p["C_IDLE"]
    ACCENT = p["ACCENT"]
    ON_ACCENT = p["ON_ACCENT"]
    ACCENT_HOVER = _mix("#ffffff", ACCENT, 0.14)
    DIFF_BG = p["DIFF_BG"]
    DANGER_BG = p["DANGER_BG"]
    _HUE_PALETTE = (C_OFFICE, C_GAMING, C_TURBO, C_SILENT, C_EXTREME, C_COOL)


_apply_palette(True)


def system_is_dark():
    """读 Windows「应用模式」：0 = 深色，1 = 浅色；读不到就默认深色。"""
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(
                    winreg.HKEY_CURRENT_USER,
                    r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
                light, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
                return int(light) == 0
        except Exception:
            pass
    return True

FAMILY = "Microsoft YaHei UI"
MONO_FAMILY = "Consolas"

UI_SCALE = 1.0  # 屏幕缩放系数：100% 是 1.0，150% 是 1.5


def px(value):
    """把设计稿上的像素值换算成当前屏幕缩放下的实际像素。"""
    if isinstance(value, (tuple, list)):
        return type(value)(px(v) for v in value)
    return int(round(value * UI_SCALE))


def _enable_hidpi():
    """声明 DPI 感知，按物理像素渲染，高分屏下文字不糊。"""
    try:
        import ctypes
        try:  # Win10 1703+：按显示器 DPI 感知（v2）
            if ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
                return
        except Exception:
            pass
        try:  # Win8.1+
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
            return
        except Exception:
            pass
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def _scale_pads():
    """给 pack/grid 的 padx/pady 统一乘缩放系数，省得每个调用点都包 px()。"""

    def wrapper(method):
        def scaled(self, cnf=None, **kw):
            kw = dict(cnf or {}, **kw)
            for key in ("padx", "pady", "ipadx", "ipady"):
                if key in kw:
                    kw[key] = px(kw[key])
            return method(self, **kw)

        scaled.__name__ = method.__name__
        return scaled

    for name in ("pack", "grid"):
        if hasattr(tk.Widget, name):
            setattr(tk.Widget, name, wrapper(getattr(tk.Widget, name)))


_enable_hidpi()
_scale_pads()

# 字体令牌（负数字号 = 按像素算，乘过缩放系数）
F_LABEL = F_LABEL_REG = F_TITLE = F_BODY = F_BODY_REG = F_CAP = None
F_HEAD_NAME = F_VALUE = F_MONO = F_MONO_S = F_KV = F_CHIP = F_CHIP_MONO = None


def _refresh_fonts():
    global F_LABEL, F_LABEL_REG, F_TITLE, F_BODY, F_BODY_REG, F_CAP
    global F_HEAD_NAME, F_VALUE, F_MONO, F_MONO_S, F_KV, F_CHIP, F_CHIP_MONO
    F_LABEL = (FAMILY, -px(10), "bold")
    F_LABEL_REG = (FAMILY, -px(10))
    F_TITLE = (FAMILY, -px(11), "bold")
    F_BODY = (FAMILY, -px(12), "bold")
    F_BODY_REG = (FAMILY, -px(12))
    F_CAP = (FAMILY, -px(13), "bold")
    F_HEAD_NAME = (FAMILY, -px(16), "bold")
    F_VALUE = (FAMILY, -px(15), "bold")
    F_MONO = (MONO_FAMILY, -px(11))
    F_MONO_S = (MONO_FAMILY, -px(10))
    F_KV = (FAMILY, -px(11))
    F_CHIP = (FAMILY, -px(10))
    F_CHIP_MONO = (MONO_FAMILY, -px(10))


_refresh_fonts()


# ======================== 绘图工具 ========================

def _round_points(x0, y0, x1, y1, radius, steps=7):
    """圆角矩形的多边形顶点（Canvas 没有圆角矩形图元，用折线近似）。"""
    radius = max(0.0, min(radius, (x1 - x0) / 2.0, (y1 - y0) / 2.0))
    points = []
    corners = ((x1 - radius, y0 + radius, -90), (x1 - radius, y1 - radius, 0),
               (x0 + radius, y1 - radius, 90), (x0 + radius, y0 + radius, 180))
    for cx, cy, start in corners:
        for i in range(steps + 1):
            angle = math.radians(start + 90.0 * i / steps)
            points.extend((cx + radius * math.cos(angle), cy + radius * math.sin(angle)))
    return points


def _rounded_photo(width, height, fill, border=None, outer=BASE, radius=4, scale=4):
    """画一张抗锯齿的圆角矩形图片（先放大再缩回来，边缘才不毛糙）。"""
    if Image is None:
        return None
    width, height = max(1, int(width)), max(1, int(height))
    image = Image.new("RGB", (width * scale, height * scale), outer)
    draw = ImageDraw.Draw(image)
    box = [0, 0, width * scale - 1, height * scale - 1]
    if border:
        draw.rounded_rectangle(box, radius=radius * scale, fill=fill,
                               outline=border, width=scale)
    else:
        draw.rounded_rectangle(box, radius=radius * scale, fill=fill)
    resample = getattr(Image, "Resampling", Image).LANCZOS
    return ImageTk.PhotoImage(image.resize((width, height), resample))


def draw_icon(canvas, name, x, y, size, color, width=None, tags="icon"):
    """在 Canvas 上画 24x24 线性图标（与设计标的 SVG 路径同构）。"""
    k = size / 24.0
    lw = width if width is not None else max(1, round(1.7 * k))

    def P(a, b):
        return x + a * k, y + b * k

    def line(*pts):
        coords = []
        for i in range(0, len(pts), 2):
            coords.extend(P(pts[i], pts[i + 1]))
        canvas.create_line(*coords, fill=color, width=lw, capstyle="round",
                           joinstyle="round", tags=tags)

    if name == "add":
        line(12, 5, 12, 19)
        line(5, 12, 19, 12)
    elif name == "compare":
        canvas.create_rectangle(*P(4, 5), *P(10, 19), outline=color, width=lw, tags=tags)
        canvas.create_rectangle(*P(14, 5), *P(20, 19), outline=color, width=lw, tags=tags)
    elif name == "trash":
        line(4, 7, 20, 7)
        line(9, 7, 9, 5, 15, 5, 15, 7)
        line(6, 7, 7, 20, 17, 20, 18, 7)
    elif name == "clear":
        line(5, 7, 19, 7)
        line(10, 7, 10, 5, 14, 5, 14, 7)
        line(7, 7, 8, 20, 16, 20, 17, 7)
    elif name == "copy":
        canvas.create_rectangle(*P(8, 8), *P(19, 19), outline=color, width=lw, tags=tags)
        line(5, 15, 5, 5, 15, 5)
    elif name == "search":
        canvas.create_oval(*P(4, 4), *P(17, 17), outline=color, width=lw, tags=tags)
        line(15, 15, 20, 20)
    elif name == "close":
        line(6, 6, 18, 18)
        line(18, 6, 6, 18)
    elif name == "min":
        line(5, 12, 19, 12)
    elif name == "max":
        canvas.create_rectangle(*P(5.5, 5.5), *P(18.5, 18.5), outline=color, width=lw, tags=tags)
    elif name == "restore":
        canvas.create_rectangle(*P(4, 8), *P(15, 19), outline=color, width=lw, tags=tags)
        line(8, 8, 8, 4, 20, 4, 20, 16, 16, 16)
    elif name == "box":
        pts = [P(12, 3), P(3, 8), P(3, 16), P(12, 21), P(21, 16), P(21, 8)]
        flat = []
        for a, b in pts:
            flat.extend((a, b))
        canvas.create_polygon(flat, outline=color, fill="", width=lw,
                              joinstyle="round", tags=tags)
        line(3, 8, 12, 12, 21, 8)
        line(12, 12, 12, 21)
    elif name == "info":
        canvas.create_oval(*P(3, 3), *P(21, 21), outline=color, width=lw, tags=tags)
        line(12, 11, 12, 17)
        line(12, 7.6, 12, 7.8)
    elif name == "cols":
        canvas.create_rectangle(*P(4, 5), *P(10, 19), outline=color, width=lw, tags=tags)
        canvas.create_rectangle(*P(14, 5), *P(20, 19), outline=color, width=lw, tags=tags)
    elif name == "drop":
        line(12, 4, 12, 15)
        line(8, 11, 12, 15, 16, 11)
        line(5, 19, 19, 19)
    elif name == "check":
        line(5, 12, 10, 17, 19, 7)
    elif name == "rename":
        line(4, 20, 5, 16, 16, 5, 19, 8, 8, 19, 4, 20)
        line(14, 7, 17, 10)
    elif name == "theme":
        # 半明半暗的圆：切换浅色 / 深色的图标
        canvas.create_oval(*P(4, 4), *P(20, 20), outline=color, width=lw, tags=tags)
        canvas.create_arc(*P(4, 4), *P(20, 20), start=270, extent=180, style="pieslice",
                          fill=color, outline=color, tags=tags)


class RoundedPanel(tk.Frame):
    """圆角面板：Canvas 画圆角底，内容放在 self.inner 里（支持按内容自适应高度）。"""

    def __init__(self, master, radius=9, fill=None, outline=None, outer=None, pad=0):
        outer = outer or master.cget("bg")
        fill = fill or W06
        super().__init__(master, bg=outer, bd=0, highlightthickness=0)
        self._radius = px(radius)
        self._fill = fill
        self._outline = outline
        self._shape = None
        self.canvas = tk.Canvas(self, bg=outer, bd=0, highlightthickness=0)
        self.canvas.place(x=0, y=0, relwidth=1, relheight=1)
        self.body = tk.Frame(self, bg=fill, bd=0, highlightthickness=0)
        self.body.pack(fill="both", expand=True, padx=radius, pady=radius)
        inset = max(0, pad - radius)
        self.inner = tk.Frame(self.body, bg=fill, bd=0, highlightthickness=0)
        self.inner.pack(fill="both", expand=True, padx=inset, pady=inset)
        self.canvas.bind("<Configure>", self._redraw)

    def _redraw(self, event):
        r = self._radius
        if event.width < 2 * r + 2 or event.height < 2 * r + 2:
            return
        if self._shape is not None:
            self.canvas.delete(self._shape)
        points = _round_points(1, 1, event.width - 1, event.height - 1, r)
        if self._outline:
            self._shape = self.canvas.create_polygon(points, fill=self._fill,
                                                     outline=self._outline, width=1)
        else:
            self._shape = self.canvas.create_polygon(points, fill=self._fill,
                                                     outline=self._fill)


class SlimScrollbar(tk.Canvas):
    """自绘细滚动条：只有一条圆角滑块，内容放得下时自动隐藏。"""

    def __init__(self, master, command, bg=None):
        self._bg = bg or master.cget("bg")
        super().__init__(master, width=px(8), bg=self._bg, bd=0,
                         highlightthickness=0, takefocus=0)
        self._command = command
        self._first, self._last = 0.0, 1.0
        self._pack_kw = {"side": "right", "fill": "y"}
        self._active = False
        self._drag = None
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Enter>", lambda _e: self._set_active(True))
        self.bind("<Leave>", lambda _e: self._set_active(False))
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<B1-Motion>", self._move)
        self.bind("<ButtonRelease-1>", lambda _e: setattr(self, "_drag", None))

    def pack(self, **kw):
        # 只记下布局参数，是否显示交给 set() 按内容决定
        self._pack_kw = kw or self._pack_kw

    def set(self, lo, hi):
        self._first, self._last = float(lo), float(hi)
        need = self._first > 0.0 or self._last < 1.0
        shown = bool(self.winfo_manager())
        if need and not shown:
            tk.Canvas.pack(self, **self._pack_kw)
        elif not need and shown:
            self.pack_forget()
        self._draw()

    def _set_active(self, active):
        self._active = active
        self._draw()

    def _track(self):
        pad = px(2)
        span = max(1, self.winfo_height() - 2 * pad)
        top = pad + self._first * span
        return top, max(pad + self._last * span, top + px(20))

    def _draw(self):
        self.delete("all")
        if self._last - self._first >= 1.0:
            return
        width = self.winfo_width()
        if width < px(3) or self.winfo_height() < px(24):
            return
        top, bottom = self._track()
        color = W20 if (self._active or self._drag) else W16
        x0, x1 = px(1), width - px(1)
        r = (x1 - x0) / 2.0
        pts = _round_points(x0, top, x1, bottom, r)
        self.create_polygon(pts, fill=color, outline=color)

    def _press(self, event):
        top, bottom = self._track()
        if event.y < top or event.y > bottom:
            self._command("scroll", -1 if event.y < top else 1, "pages")
        else:
            self._drag = (event.y, self._first)

    def _move(self, event):
        if not self._drag:
            return
        y0, first = self._drag
        span = max(1e-6, self._last - self._first)
        offset = (event.y - y0) / max(1, self.winfo_height() - px(4))
        self._command("moveto", min(max(0.0, first + offset), 1.0 - span))


class ScrollArea(tk.Frame):
    """竖向滚动区域：Canvas + 内部内容 Frame + 细滚动条，高度随内容增长。"""

    def __init__(self, master, bg=BASE):
        super().__init__(master, bg=bg, bd=0, highlightthickness=0)
        self._bg = bg
        self.canvas = tk.Canvas(self, bg=bg, bd=0, highlightthickness=0, takefocus=0,
                                yscrollincrement=px(28))
        self.bar = SlimScrollbar(self, self.canvas.yview, bg=bg)
        self.canvas.configure(yscrollcommand=self.bar.set)
        self.bar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.content = tk.Frame(self.canvas, bg=bg, bd=0, highlightthickness=0)
        self._win = self.canvas.create_window(0, 0, window=self.content, anchor="nw")
        self.content.bind("<Configure>", self._on_content)
        self.canvas.bind("<Configure>", self._on_canvas)

    def _on_content(self, _event):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _on_canvas(self, event):
        self.canvas.itemconfigure(self._win, width=event.width)

    def scroll_wheel(self, delta):
        steps = -int(delta / 120)
        if steps:
            self.canvas.yview_scroll(steps * 3, "units")
        return "break"

    def reset(self):
        self.canvas.yview_moveto(0)


class Flow(tk.Frame):
    """自动换行布局容器：子控件按宽度排成一排排（chips 用）。"""

    def __init__(self, master, bg, gap=6):
        super().__init__(master, bg=bg, bd=0, highlightthickness=0, height=1)
        self._items = []
        self._gap = px(gap)
        self._job = None
        self.bind("<Configure>", self._schedule)

    def clear(self):
        for w in self._items:
            w.destroy()
        self._items = []
        self.configure(height=1)

    def add(self, widget):
        self._items.append(widget)
        widget.place(x=0, y=0)
        self._schedule()

    def _schedule(self, _event=None):
        if self._job is None:
            self._job = self.after_idle(self._relayout)

    def _relayout(self):
        self._job = None
        width = self.winfo_width()
        if width <= 1 or not self._items:
            return
        x = y = row_h = 0
        for w in self._items:
            ww, wh = w.winfo_reqwidth(), w.winfo_reqheight()
            if x > 0 and x + ww > width:
                x = 0
                y += row_h + self._gap
                row_h = 0
            w.place(x=x, y=y)
            x += ww + self._gap
            row_h = max(row_h, wh)
        total = y + row_h
        if int(self.cget("height")) != total:
            self.configure(height=max(1, total))


def _hue_for(seed):
    """按包名稳定地给每个应用分配一个语义色（色点/首字母图标用）。"""
    if not seed:
        return C_OFFICE
    value = 0
    for ch in seed:
        value = (value * 31 + ord(ch)) & 0xFFFFFFFF
    return _HUE_PALETTE[value % len(_HUE_PALETTE)]


class Chip(tk.Canvas):
    """小圆角标签（chip）：支持前置语义色点，可点击。"""

    def __init__(self, master, text, font=None, bg_color=None, fg_color=None, outline=None,
                 pad_x=8, pad_y=3, radius=8, dot=None, command=None, outer=None):
        self._font_spec = font or F_CHIP
        self._text = text
        self._bg_color = bg_color or W08
        self._fg_color = fg_color or T_SUB
        self._outline = outline
        self._pad_x = px(pad_x)
        self._pad_y = px(pad_y)
        self._radius = px(radius)
        self._dot = dot
        self._command = command
        self._hover = False
        self._used = False
        self._outer = outer or master.cget("bg")
        font_obj = tkfont.Font(font=self._font_spec)
        th = font_obj.metrics("linespace")
        self._dot_w = px(9) if dot else 0
        self._cw = font_obj.measure(text) + 2 * self._pad_x + self._dot_w
        self._ch = th + 2 * self._pad_y
        super().__init__(master, width=self._cw, height=self._ch, bg=self._outer,
                         bd=0, highlightthickness=0, takefocus=0)
        if command:
            self.configure(cursor="hand2")
            self.bind("<ButtonRelease-1>", self._on_release)
            self.bind("<Enter>", lambda _e: self._set_hover(True))
            self.bind("<Leave>", lambda _e: self._set_hover(False))
        self._draw()

    def _on_release(self, _event):
        if self._command:
            self._command()

    def _set_hover(self, flag):
        self._hover = flag
        self._draw()

    def set_used(self, flag):
        """置灰表示该字段已用；仍可点击（再点一次取消添加）。"""
        flag = bool(flag)
        if flag == self._used:
            return
        self._used = flag
        self._draw()

    def set_outer(self, color):
        self._outer = color
        self.configure(bg=color)
        self._draw()

    def _draw(self):
        self.delete("all")
        w, h = self._cw, self._ch
        pts = _round_points(1, 1, w - 1, h - 1, self._radius)
        fill = W16 if (self._hover and self._command) else self._bg_color
        outline = self._outline or fill
        self.create_polygon(pts, fill=fill, outline=outline)
        tx = self._pad_x
        if self._dot:
            r = px(2.5)
            cy = h // 2
            self.create_oval(tx, cy - r, tx + 2 * r, cy + r, fill=self._dot, outline=self._dot)
            tx += self._dot_w
        fg = T_FAINT if self._used else self._fg_color
        self.create_text(tx, h // 2, text=self._text, anchor="w",
                         fill=fg, font=self._font_spec)


class AppIcon(tk.Canvas):
    """应用图标：有真实图标就显示图片，否则画语义色首字母块。"""

    def __init__(self, master, size=30, bg=None):
        self._size_logical = size
        self._size = px(size)
        self._bg = bg or master.cget("bg")
        super().__init__(master, width=self._size, height=self._size, bg=self._bg,
                         bd=0, highlightthickness=0, takefocus=0)
        self._photo = None
        self._info = None

    def destroy(self):
        # 主动丢掉 PhotoImage 引用：让它在主线程被释放，别等后台解析线程的 GC 触发 Tk 调用
        self._photo = None
        super().destroy()

    def show(self, info, bg=None):
        if bg is not None:
            self._bg = bg
        self.configure(bg=self._bg)
        if info is not None and info is self._info and self._photo is not None:
            return  # 同一个包的真实图标与底色无关，不用重画
        self.delete("all")
        self._info = info
        self._photo = None
        if info is not None and getattr(info, "icon", None) and Image is not None:
            try:
                image = Image.open(io.BytesIO(info.icon))
                resample = getattr(Image, "Resampling", Image).LANCZOS
                image.thumbnail((self._size, self._size), resample)
                self._photo = ImageTk.PhotoImage(image)
                self.create_image(self._size // 2, self._size // 2, image=self._photo)
                return
            except Exception:
                self._photo = None
        if info is None:
            return
        letter = (getattr(info, "label", None) or "A")[:1].upper()
        color = _hue_for(getattr(info, "package", None) or getattr(info, "path", "") or "")
        tint = _mix(color, self._bg, 0.22)
        r = px(self._size_logical * 0.27)
        pts = _round_points(0, 0, self._size, self._size, r)
        self.create_polygon(pts, fill=tint, outline=tint)
        font_size = -px(13 if self._size_logical < 40 else 18)
        self.create_text(self._size // 2, self._size // 2, text=letter, fill=color,
                         font=(FAMILY, font_size, "bold"))


class ActionButton(tk.Frame):
    """Fluent 幽灵 / 主按钮：圆角、图标 + 文字、hover 变亮、禁用变淡。"""

    def __init__(self, master, text, command, kind="ghost", icon=None, outer=None):
        self._outer = outer or master.cget("bg")
        self._kind = kind
        self._command = command
        self._icon = icon
        self._enabled = True
        self._state = "normal"
        self._pressed = False
        font_obj = tkfont.Font(font=F_BODY)
        icon_w = px(14) if icon else 0
        gap = px(6) if icon else 0
        self._bw = px(24) + icon_w + gap + font_obj.measure(text)
        self._bh = px(32)
        super().__init__(master, bg=self._outer, width=self._bw, height=self._bh,
                         bd=0, highlightthickness=0)
        self.pack_propagate(False)
        self.grid_propagate(False)
        self._bg_label = tk.Label(self, bd=0, highlightthickness=0, bg=self._outer)
        self._bg_label.place(x=0, y=0, relwidth=1, relheight=1)
        self._icon_canvas = tk.Canvas(self, width=icon_w, height=px(14),
                                      bg=self._outer, bd=0, highlightthickness=0)
        if icon:
            self._icon_canvas.place(x=px(12), y=(self._bh - px(14)) // 2)
        self._text_label = tk.Label(self, text=text, font=F_BODY, bd=0, highlightthickness=0)
        self._text_label.place(x=px(12) + icon_w + gap, y=self._bh // 2, anchor="w")
        self._photos = {}
        for state in ("normal", "hover", "disabled"):
            face, _fg = self._look(state)
            self._photos[state] = _rounded_photo(
                self._bw, self._bh, face, face, self._outer, radius=px(7))
        for widget in (self, self._bg_label, self._icon_canvas, self._text_label):
            widget.bind("<Enter>", self._on_enter)
            widget.bind("<Leave>", self._on_leave)
            widget.bind("<ButtonPress-1>", self._on_press)
            widget.bind("<ButtonRelease-1>", self._on_release)
        self._paint()

    def destroy(self):
        # 同样主动释放 PhotoImage，避免后台线程 GC 时触发 Tk 调用
        try:
            self._bg_label.configure(image="")
        except Exception:
            pass
        self._photos.clear()
        super().destroy()

    def _look(self, state):
        if self._kind == "primary":
            normal, hover = (ACCENT, ON_ACCENT), (ACCENT_HOVER, ON_ACCENT)
        else:
            normal, hover = (W08, T_MAIN), (W16, T_MAIN)
        if state == "disabled":
            return (_mix(normal[0], self._outer, 0.38), _mix(normal[1], self._outer, 0.38))
        return hover if state == "hover" else normal

    def _paint(self):
        state = self._state if self._enabled else "disabled"
        face, fg = self._look(state)
        photo = self._photos.get(state)
        self._bg_label.configure(image=photo or "", bg=face)
        self._text_label.configure(bg=face, fg=fg)
        self._icon_canvas.configure(bg=face)
        if self._icon:
            self._icon_canvas.delete("all")
            draw_icon(self._icon_canvas, self._icon, 0, 0, px(14), fg)
        self.configure(cursor="hand2" if self._enabled else "")

    def _inside(self):
        x, y = self.winfo_pointerxy()
        rx, ry = self.winfo_rootx(), self.winfo_rooty()
        return rx <= x < rx + self.winfo_width() and ry <= y < ry + self.winfo_height()

    def _on_enter(self, _event):
        if self._enabled and self._state != "hover":
            self._state = "hover"
            self._paint()

    def _on_leave(self, _event):
        if not self._inside() and self._state != "normal":
            self._state = "normal"
            self._paint()

    def _on_press(self, _event):
        if self._enabled:
            self._pressed = True

    def _on_release(self, _event):
        if not self._enabled:
            return
        was = self._pressed
        self._pressed = False
        if was and self._inside():
            self._state = "hover"
            self._paint()
            self._command()

    def set_enabled(self, flag):
        flag = bool(flag)
        if flag == self._enabled:
            return
        self._enabled = flag
        self._state = "normal"
        self._paint()


class WinButton(tk.Canvas):
    """自绘标题栏上的窗口控制键（最小化 / 最大化 / 关闭）。"""

    def __init__(self, master, glyph, command, bg):
        self._glyph = glyph
        self._command = command
        self._bg = bg
        self._hover = False
        super().__init__(master, width=px(46), height=px(40), bg=bg,
                         bd=0, highlightthickness=0, takefocus=0)
        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))
        self.bind("<ButtonRelease-1>", self._on_click)
        self._paint()

    def set_glyph(self, glyph):
        self._glyph = glyph
        self._paint()

    def _set_hover(self, flag):
        self._hover = flag
        self._paint()

    def _on_click(self, event):
        if 0 <= event.x <= self.winfo_width() and 0 <= event.y <= self.winfo_height():
            self._command()

    def _paint(self):
        self.delete("all")
        is_close = self._glyph == "close"
        if self._hover:
            bg = DANGER_BG if is_close else W10
            color = "#ffffff" if is_close else T_HI
        else:
            bg = self._bg
            color = T_SUB
        self.configure(bg=bg)
        size = px(12)
        x = (px(46) - size) // 2
        y = (px(40) - size) // 2
        draw_icon(self, self._glyph, x, y, size, color, width=max(1, round(1.3 * UI_SCALE)))


class DragVeil(tk.Canvas):
    """拖入文件时盖在内容区上的虚线提示层。"""

    def __init__(self, master):
        super().__init__(master, bg=_mix(ACCENT, BASE, 0.10), bd=0, highlightthickness=0)
        self._shown = False
        self.bind("<Configure>", lambda _e: self._draw())

    @property
    def shown(self):
        return self._shown

    def show(self):
        if self._shown:
            return
        self._shown = True
        self.place(x=px(10), y=px(10), relwidth=1, relheight=1,
                   width=-px(20), height=-px(20))
        self.tk.call("raise", self._w)  # Canvas 的 lift 是抬画布元素，这里要抬控件本身
        self._draw()

    def hide(self):
        if not self._shown:
            return
        self._shown = False
        self.place_forget()

    def _draw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < px(120) or h < px(100):
            return
        self.create_rectangle(1, 1, w - 2, h - 2, outline=ACCENT,
                              width=max(1, px(2)), dash=(6, 4))
        cx, cy = w // 2, h // 2 - px(20)
        box = px(52)
        pts = _round_points(cx - box // 2, cy - box // 2, cx + box // 2, cy + box // 2, px(14))
        self.create_polygon(pts, fill=W10, outline=W16)
        draw_icon(self, "drop", cx - px(12), cy - px(12), px(24), ACCENT)
        self.create_text(cx, cy + px(44), text="松开以添加安装包", fill=T_HI, font=F_CAP)
        self.create_text(cx, cy + px(66), text="支持一次拖入多个 .apk", fill=T_SUB, font=F_LABEL_REG)


class ListRow(tk.Frame):
    """左侧列表的一行：图标 + 两行文字 + 版本 chip + hover 才出现的移除键。"""

    def __init__(self, master, info, selected=False, on_click=None, on_remove=None):
        self.info = info
        self.path = info.path
        self._selected = selected
        self._hover = False
        self._x_hover = False
        self._on_click = on_click
        self._on_remove = on_remove
        super().__init__(master, bg=W04, height=px(46), bd=0, highlightthickness=0)
        self.pack_propagate(False)

        self._bar = tk.Frame(self, bg=W04, width=px(3))
        self._bar.place(x=0, y=px(8), width=px(3), height=px(30))

        self._right = tk.Frame(self, bg=W04)
        self._right.pack(side="right", padx=(4, 6))

        ver = info.version_name or "—"
        self._chip = Chip(self._right, ver, font=F_LABEL_REG, bg_color=W08, fg_color=T_SUB,
                          outer=W04, pad_x=7, pad_y=2, radius=8)
        self._chip.pack(side="right", padx=(0, 2))
        self._xbtn = tk.Canvas(self._right, width=px(22), height=px(22), bg=W04,
                               bd=0, highlightthickness=0, cursor="hand2")

        self._icon = AppIcon(self, size=30, bg=W04)
        self._icon.pack(side="left", padx=(10, 10), pady=8)

        self._text_box = tk.Frame(self, bg=W04)
        self._text_box.pack(side="left", fill="x", expand=True)
        name = info.label or info.file_name
        sub = "%s (%s) · %s" % (ver, info.version_code if info.version_code is not None else "—",
                                info.package or "—")
        if info.error:
            name = "（读取失败）" + name
            sub = "读取失败"
        self._name = tk.Label(self._text_box, text=_clip(name, 18), font=F_BODY, fg=T_HI,
                              bg=W04, anchor="w")
        self._name.pack(anchor="w")
        self._sub = tk.Label(self._text_box, text=_clip(sub, 26), font=F_LABEL_REG, fg=T_SUB,
                             bg=W04, anchor="w")
        self._sub.pack(anchor="w", pady=(2, 0))

        for widget in (self, self._icon, self._text_box, self._name, self._sub, self._right,
                       self._chip):
            widget.bind("<ButtonPress-1>", self._click)
            widget.bind("<Enter>", self._on_enter)
            widget.bind("<Leave>", self._on_leave)
        self._xbtn.bind("<ButtonRelease-1>", self._on_x_click)
        self._xbtn.bind("<Enter>", self._on_x_enter)
        self._xbtn.bind("<Leave>", self._on_x_leave)

        self._paint()

    def _click(self, event):
        if self._on_click:
            self._on_click(self.path, bool(event.state & 0x0004))

    def _inside(self):
        x, y = self.winfo_pointerxy()
        rx, ry = self.winfo_rootx(), self.winfo_rooty()
        return rx <= x < rx + self.winfo_width() and ry <= y < ry + self.winfo_height()

    def _on_enter(self, _event):
        if not self._hover:
            self._hover = True
            self._paint()
            if not self._xbtn.winfo_manager():
                self._chip.pack_forget()
                self._xbtn.pack(side="right", padx=(0, 4))
                self._chip.pack(side="right", padx=(0, 2))

    def _on_leave(self, _event):
        if self._hover and not self._inside():
            self._hover = False
            self._x_hover = False
            self._xbtn.pack_forget()
            self._paint()

    def _on_x_enter(self, _event):
        self._x_hover = True
        self._paint()

    def _on_x_leave(self, _event):
        self._x_hover = False
        self._paint()

    def _on_x_click(self, event):
        if 0 <= event.x <= self._xbtn.winfo_width() and 0 <= event.y <= self._xbtn.winfo_height():
            if self._on_remove:
                self._on_remove(self.path)

    def _paint(self):
        bg = W10 if (self._selected or self._hover) else W04
        self.configure(bg=bg)
        self._bar.configure(bg=ACCENT if self._selected else bg)
        self._icon.show(self.info, bg=bg)
        self._text_box.configure(bg=bg)
        self._name.configure(bg=bg)
        self._sub.configure(bg=bg)
        self._right.configure(bg=bg)
        self._chip.set_outer(bg)
        x_bg = W16 if self._x_hover else bg
        self._xbtn.configure(bg=x_bg)
        self._xbtn.delete("all")
        size = px(11)
        draw_icon(self._xbtn, "close", (px(22) - size) // 2, (px(22) - size) // 2, size,
                  T_HI if self._x_hover else T_FAINT)


def _clip(text, limit):
    """把过长的列表文字掐掉（tkinter 的 Label 不会自动省略）。"""
    text = text or ""
    return text if len(text) <= limit else text[:limit - 1] + "…"


# ======================== 重命名 ========================

_RENAME_TOKENS = ("名称", "版本", "版本号", "包名", "minSdk", "targetSdk", "大小", "原文件名")


def _clean_file_name(name):
    """去掉 Windows 文件名非法字符，收掉首尾与重复的分隔符。"""
    for ch in '\\/:*?"<>|':
        name = name.replace(ch, "")
    name = "".join(ch for ch in name if ord(ch) >= 32)
    for ch in "_- ":
        while ch * 2 in name:
            name = name.replace(ch * 2, ch)
    return name.strip(" _-.")


def _rename_values(info, name=None, version=None):
    """模板字段的取值；name / version 给了就用改过的值。"""
    stem = os.path.splitext(info.file_name)[0]

    def tok(value):
        return "" if value is None else str(value)

    return {
        "名称": name if name is not None else (info.label or stem),
        "版本": version if version is not None else (info.version_name or ""),
        "版本号": tok(info.version_code),
        "包名": info.package or "",
        "minSdk": tok(info.min_sdk),
        "targetSdk": tok(info.target_sdk),
        "大小": info.size_text.replace(" ", ""),
        "原文件名": stem,
    }


def _rename_target(info, template, name=None, version=None):
    """按模板算出新路径；返回 (新路径, 问题原因)，二者只有一个非 None。"""
    stem = template
    for key, value in _rename_values(info, name, version).items():
        stem = stem.replace("{%s}" % key, value)
    stem = _clean_file_name(stem)
    if not stem:
        return None, "文件名为空"
    ext = os.path.splitext(info.file_name)[1] or ".apk"
    full = stem if stem.lower().endswith(ext.lower()) else stem + ext
    new_path = os.path.join(os.path.dirname(info.path), full)
    if new_path == info.path:
        return None, "名称未变化"
    if os.path.exists(new_path) and os.path.normcase(new_path) != os.path.normcase(info.path):
        return None, "目标文件已存在"
    return new_path, None


class RenameDialog(tk.Toplevel):
    """重命名对话框：名称 / 版本可改，模板自由组合字段，实时预览。"""

    def __init__(self, app, infos):
        super().__init__(app)
        self.app = app
        self.infos = infos
        self.single = len(infos) == 1
        self.plan = []
        self._move_offset = None
        self.overrideredirect(True)
        self.configure(bg=W12)
        self.transient(app)

        outer = tk.Frame(self, bg=BASE)
        outer.pack(fill="both", expand=True, padx=1, pady=1)
        bar = tk.Frame(outer, bg=W04, height=px(40))
        bar.pack(fill="x", side="top")
        bar.pack_propagate(False)
        title = tk.Label(bar, text="重命名" if self.single else "批量重命名 · %d 个" % len(infos),
                         font=F_BODY, fg=T_MAIN, bg=W04)
        title.pack(side="left", padx=(14, 0))
        WinButton(bar, "close", self.close, W04).pack(side="right")
        for widget in (bar, title):
            widget.bind("<ButtonPress-1>", self._start_move)
            widget.bind("<B1-Motion>", self._do_move)
        tk.Frame(outer, bg=W08, height=1).pack(fill="x", side="top")

        body = tk.Frame(outer, bg=BASE)
        body.pack(fill="both", expand=True, padx=18, pady=14)

        info = infos[0]
        row = tk.Frame(body, bg=BASE)
        row.pack(fill="x")
        tk.Label(row, text="当前文件", font=F_LABEL, fg=T_LABEL, bg=BASE).pack(side="left")
        current = short_text(info.file_name, 40)
        if not self.single:
            current += " 等 %d 个" % len(infos)
        tk.Label(row, text=current, font=F_MONO_S, fg=T_SUB, bg=BASE).pack(side="left", padx=(8, 0))

        self.name_var = tk.StringVar(value=info.label or os.path.splitext(info.file_name)[0])
        self.ver_var = tk.StringVar(value=info.version_name or "")
        self.tpl_var = tk.StringVar(value="{名称}_{版本}")
        if self.single:
            grid = tk.Frame(body, bg=BASE)
            grid.pack(fill="x", pady=(10, 0))
            grid.columnconfigure(0, weight=3, uniform="field")
            grid.columnconfigure(1, weight=2, uniform="field")
            name_box, self.name_entry = self._field(grid, "软件名称", self.name_var)
            name_box.grid(row=0, column=0, sticky="ew", padx=(0, 5))
            ver_box, _ = self._field(grid, "版本号", self.ver_var)
            ver_box.grid(row=0, column=1, sticky="ew", padx=(5, 0))
        else:
            tk.Label(body, text="名称与版本取每个包各自的解析结果", font=F_LABEL_REG,
                     fg=T_SUB, bg=BASE).pack(anchor="w", pady=(10, 0))

        tpl_box, self.tpl_entry = self._field(body, "文件名模板", self.tpl_var,
                                              hint="点字段插入（自动补 _）· 再点变灰的取消")
        tpl_box.pack(fill="x", pady=(10, 0))
        flow = Flow(body, bg=BASE, gap=6)
        flow.pack(fill="x", pady=(8, 0))
        self._token_chips = {}
        for token in _RENAME_TOKENS:
            chip = Chip(flow, token, font=F_CHIP, bg_color=W08, fg_color=T_MAIN,
                        outline=W12, outer=BASE,
                        command=lambda t=token: self._insert_token(t))
            self._token_chips[token] = chip
            flow.add(chip)

        panel = RoundedPanel(body, radius=7, fill=W06, outline=W08, outer=BASE, pad=12)
        panel.pack(fill="x", pady=(12, 0))
        tk.Label(panel.inner, text="预览", font=F_LABEL, fg=T_LABEL, bg=W06).pack(anchor="w")
        self.preview_label = tk.Label(panel.inner, text="", font=F_MONO, fg=ACCENT,
                                      bg=W06, anchor="w")
        self.preview_label.pack(anchor="w", pady=(3, 0))
        self.preview_note = tk.Label(panel.inner, text="", font=F_LABEL_REG, fg=T_FAINT,
                                     bg=W06, anchor="w", justify="left", wraplength=px(520))
        self.preview_note.pack(anchor="w", pady=(3, 0))

        btns = tk.Frame(body, bg=BASE)
        btns.pack(fill="x", pady=(14, 0))
        self.btn_ok = ActionButton(btns, "重命名", self._confirm, kind="primary",
                                   icon="rename", outer=BASE)
        self.btn_ok.pack(side="right")
        ActionButton(btns, "取消", self.close, outer=BASE).pack(side="right", padx=(0, 8))

        for var in (self.name_var, self.ver_var, self.tpl_var):
            var.trace_add("write", lambda *_: self._refresh_preview())
        self._refresh_preview()
        self._width = px(600)
        x = app.winfo_rootx() + max(0, (app.winfo_width() - self._width) // 2)
        y = app.winfo_rooty() + max(0, (app.winfo_height() - px(420)) // 2)
        self.geometry("%dx%d+%d+%d" % (self._width, px(420), x, y))
        self.bind("<Return>", lambda _e: self._confirm())
        self.bind("<Escape>", lambda _e: self.close())
        # 不在点击回调里嵌套 update()（Windows 上重入事件循环容易卡死）：
        # 等映射后的空闲拍再量高度、加 grab，第一拍让 Flow 先把 chip 排完版
        self.after_idle(self._after_map)

    def _after_map(self):
        if self.winfo_exists():
            # 空闲拍里 pack 的请求高度可能还没传播完，用定时器确保布局落定再量
            self.after(60, self._fit_and_grab)

    def _fit_and_grab(self):
        if not self.winfo_exists():
            return
        height = self.winfo_reqheight()
        if height < px(200):  # 量到半成品高度就再等一拍，绝不能把对话框压成细条
            self.after(60, self._fit_and_grab)
            return
        self._apply_fit(height)
        # 无边框弹窗默认不会自动浮到主窗口上面：显式置顶，否则会藏在主窗口后面又拿着 grab
        self.lift()
        try:
            self.attributes("-topmost", True)
        except tk.TclError:
            pass
        try:
            self.grab_set()
        except tk.TclError:
            pass
        self.focus_force()
        (self.name_entry if self.single else self.tpl_entry).focus_force()
        # 字段 chip 的 Flow 在真实宽度下重排后高度可能再变一次，排完再校正
        self.after(120, self._refit)

    def _refit(self):
        if not self.winfo_exists():
            return
        height = self.winfo_reqheight()
        if height >= px(200) and abs(height - self.winfo_height()) > 2:
            self._apply_fit(height)

    def _apply_fit(self, height):
        x = self.app.winfo_rootx() + max(0, (self.app.winfo_width() - self._width) // 2)
        y = self.app.winfo_rooty() + max(0, (self.app.winfo_height() - height) // 2)
        self.geometry("%dx%d+%d+%d" % (self._width, height, x, y))

    def _field(self, parent, label, var, hint=None):
        box = tk.Frame(parent, bg=BASE)
        head = tk.Frame(box, bg=BASE)
        head.pack(fill="x")
        tk.Label(head, text=label, font=F_LABEL, fg=T_LABEL, bg=BASE).pack(side="left")
        if hint:
            tk.Label(head, text=hint, font=F_LABEL_REG, fg=T_FAINT, bg=BASE).pack(side="right")
        panel = RoundedPanel(box, radius=7, fill=W08, outline=W12, outer=BASE)
        panel.pack(fill="x", pady=(4, 0))
        panel.configure(height=px(32))
        panel.pack_propagate(False)
        entry = tk.Entry(panel.inner, textvariable=var, bg=W08, fg=T_HI,
                         insertbackground=T_HI, relief="flat", bd=0,
                         highlightthickness=0, font=F_BODY_REG)
        entry.place(x=px(8), y=0, relwidth=1, width=-px(16), height=px(18))
        return box, entry

    def _insert_token(self, token):
        mark = "{%s}" % token
        tpl = self.tpl_var.get()
        if mark in tpl:  # 已用过：再点一次取消添加
            self._remove_token(mark)
            return
        self.tpl_entry.focus_set()
        pos = self.tpl_entry.index(tk.INSERT)
        left = tpl[pos - 1] if pos > 0 else ""
        right = tpl[pos] if pos < len(tpl) else ""
        text = mark
        # 和相邻内容紧挨着就自动补 "_" 分隔，不用手打
        if right and right not in "_- .}" and left != "{":
            text += "_"
        if left and left not in "_- .{":
            text = "_" + text
        self.tpl_entry.insert(tk.INSERT, text)

    def _remove_token(self, mark):
        tpl = self.tpl_var.get()
        idx = tpl.find(mark)
        if idx < 0:
            return
        before, after = tpl[:idx], tpl[idx + len(mark):]
        seps = "_- ."
        if before and before[-1] in seps and (not after or after[0] in seps):
            before = before[:-1]  # 连自动补上的分隔符一起收掉
        elif not before and after and after[0] in seps:
            after = after[1:]
        self.tpl_var.set(before + after)

    def _refresh_preview(self):
        tpl = self.tpl_var.get()
        for token, chip in self._token_chips.items():  # 用过的字段置灰，再点可取消
            chip.set_used(("{%s}" % token) in tpl)
        self.plan = []
        seen = set()
        for info in self.infos:
            if self.single:
                target, issue = _rename_target(info, tpl,
                                               self.name_var.get(), self.ver_var.get())
            else:
                target, issue = _rename_target(info, tpl)
            if target is not None:
                key = os.path.normcase(target)
                if key in seen:
                    target, issue = None, "与其它重命名结果重名"
                else:
                    seen.add(key)
            self.plan.append((info, target, issue))
        ok = [(info, target) for info, target, _ in self.plan if target]
        bad = [(info, issue) for info, target, issue in self.plan if not target]
        if self.single:
            target, issue = self.plan[0][1], self.plan[0][2]
            text = os.path.basename(target) if target else "（无法生成文件名）"
            note = issue or "回车确认 · Esc 取消"
            fg = ACCENT if target else C_HOT
            note_fg = C_HOT if issue else T_FAINT
        else:
            text = os.path.basename(ok[0][1]) if ok else "（无法生成文件名）"
            if len(ok) > 1:
                text += "  等 %d 个" % len(ok)
            note = "将重命名 %d 个" % len(ok)
            if bad:
                note += " · 跳过 %d 个：%s" % (len(bad), bad[0][1])
            fg = ACCENT if ok else C_HOT
            note_fg = C_WARM if bad else T_FAINT
        self.preview_label.configure(text=short_text(text, 60), fg=fg)
        self.preview_note.configure(text=note, fg=note_fg)
        self.btn_ok.set_enabled(bool(ok))

    def _confirm(self):
        plan = [(info, target) for info, target, _ in self.plan if target]
        if not plan:
            return
        self.app._execute_rename(plan)
        self.close()

    def close(self):
        try:
            self.grab_release()
        except Exception:
            pass
        self.destroy()

    def _start_move(self, event):
        self._move_offset = (event.x_root - self.winfo_x(), event.y_root - self.winfo_y())

    def _do_move(self, event):
        if self._move_offset is not None:
            dx, dy = self._move_offset
            self.geometry("+%d+%d" % (event.x_root - dx, event.y_root - dy))


class App(tk.Tk, *_DND_BASES):
    def __init__(self, initial_paths):
        super().__init__()
        self._compute_scale()
        self._dark = system_is_dark()   # 跟随系统「应用模式」，工具栏按钮可随时切换
        _apply_palette(self._dark)
        self.title("APK 版本查看器")
        self.configure(bg=BASE)
        self.overrideredirect(True)   # 自绘标题栏：去掉系统边框
        self._fit_screen()
        self.minsize(px(980), px(620))

        self._maximized = False
        self._restore_geometry = None
        self._move_offset = None
        self._resizing = None
        self._grips = {}

        self._infos = {}        # 路径 -> ApkInfo
        self._items = []        # 按打开顺序保存的 ApkInfo
        self._selected = []     # 选中的路径（有序）
        self._pending = deque()
        self._results = queue.Queue()
        self._running = False
        self._last_dir = os.getcwd()
        self._dnd_ready = False
        self._show_all_perms = False
        self._hide_job = None
        self._status_job = None
        self._search_var = tk.StringVar()

        self._build_ui()
        self._enable_dnd()
        self._bind_global_keys()
        self._render_list()
        self._render_detail()
        self._update_buttons()
        self._update_status()
        self.after(120, self._drain_results)
        self.after(60, self._enable_taskbar)

        if initial_paths:
            self.add_paths(initial_paths)

    # ---------- 尺寸与缩放 ----------

    def _compute_scale(self):
        """按屏幕 DPI 算缩放系数；同时刷新字体令牌。"""
        global UI_SCALE
        dpi = self.winfo_fpixels("1i")
        UI_SCALE = max(1.0, dpi / 96.0)
        self.tk.call("tk", "scaling", dpi / 72.0)
        _refresh_fonts()

    def _fit_screen(self):
        """按屏幕可用大小自适应窗口（高分屏缩放下也不会超出屏幕）。"""
        screen_w = self.winfo_screenwidth()
        screen_h = self.winfo_screenheight()
        width = max(px(980), min(px(1240), screen_w - px(80)))
        height = max(px(640), min(px(800), screen_h - px(120)))
        x = max(0, (screen_w - width) // 2)
        y = max(0, (screen_h - height) // 2 - px(20))
        self.geometry("%dx%d+%d+%d" % (width, height, x, y))

    # ---------- 界面搭建 ----------

    def _build_ui(self):
        self._build_titlebar()
        self._build_toolbar()
        self._build_panes()
        self._build_statusbar()
        self.veil = DragVeil(self.body_host)
        self._build_grips()

    def _build_titlebar(self):
        bar = tk.Frame(self, bg=W04, height=px(40))
        bar.pack(fill="x", side="top")
        bar.pack_propagate(False)
        self.titlebar = bar

        badge = tk.Canvas(bar, width=px(18), height=px(18), bg=W04, bd=0, highlightthickness=0)
        badge.pack(side="left", padx=(12, 0))
        pts = _round_points(0, 0, px(18), px(18), px(5))
        badge.create_polygon(pts, fill=ACCENT, outline=ACCENT)
        draw_icon(badge, "box", px(3), px(3), px(12), ON_ACCENT,
                  width=max(1, round(1.6 * UI_SCALE * 0.75)))
        title = tk.Label(bar, text="APK 版本查看器", font=F_BODY, fg=T_MAIN, bg=W04)
        title.pack(side="left", padx=(9, 0))

        self.btn_close = WinButton(bar, "close", self._close_window, W04)
        self.btn_close.pack(side="right")
        self.btn_max = WinButton(bar, "max", self._toggle_maximize, W04)
        self.btn_max.pack(side="right")
        self.btn_min = WinButton(bar, "min", self._minimize, W04)
        self.btn_min.pack(side="right")

        for widget in (bar, badge, title):
            widget.bind("<ButtonPress-1>", self._start_move)
            widget.bind("<B1-Motion>", self._do_move)
            widget.bind("<Double-Button-1>", lambda _e: self._toggle_maximize())
        tk.Frame(self, bg=W08, height=1).pack(fill="x", side="top")

    def _build_toolbar(self):
        bar = tk.Frame(self, bg=BASE, height=px(52))
        bar.pack(fill="x", side="top")
        bar.pack_propagate(False)
        self.toolbar = bar

        self.btn_add = ActionButton(bar, "添加 APK", self._choose_files, kind="primary", icon="add")
        self.btn_add.pack(side="left", padx=(14, 0), pady=10)
        self.btn_compare = ActionButton(bar, "版本对比", self._compare, icon="compare")
        self.btn_compare.pack(side="left", padx=(8, 0), pady=10)
        self.btn_remove = ActionButton(bar, "移除所选", self._remove_selected, icon="trash")
        self.btn_remove.pack(side="left", padx=(8, 0), pady=10)
        self.btn_clear = ActionButton(bar, "清空", self._clear, icon="clear")
        self.btn_clear.pack(side="left", padx=(8, 0), pady=10)
        self.btn_copy = ActionButton(bar, "复制信息", self._copy_info, icon="copy")
        self.btn_copy.pack(side="left", padx=(8, 0), pady=10)
        self.btn_rename = ActionButton(bar, "重命名", self._rename_selected, icon="rename")
        self.btn_rename.pack(side="left", padx=(8, 0), pady=10)
        self._build_search(bar)
        self.btn_theme = ActionButton(bar, "浅色" if self._dark else "深色",
                                      self._toggle_theme, icon="theme")
        self.btn_theme.pack(side="right", padx=(8, 0), pady=10)
        tk.Frame(self, bg=W08, height=1).pack(fill="x", side="top")

    def _build_search(self, parent):
        width, height = px(230), px(32)
        box = tk.Frame(parent, bg=W08, width=width, height=height)
        box.pack(side="right", padx=(8, 14), pady=10)
        box.pack_propagate(False)
        self.search_box = box
        self._search_image = _rounded_photo(width, height, W08, W12, BASE, radius=px(7))
        if self._search_image is not None:
            back = tk.Label(box, image=self._search_image, bd=0, highlightthickness=0)
            back.place(x=0, y=0, relwidth=1, relheight=1)
        icon = tk.Canvas(box, width=px(13), height=px(13), bg=W08, bd=0, highlightthickness=0)
        icon.place(x=px(10), y=(height - px(13)) // 2)
        draw_icon(icon, "search", 0, 0, px(13), T_FAINT)

        self.search_entry = tk.Entry(box, textvariable=self._search_var, bg=W08, fg=T_HI,
                                     insertbackground=T_HI, relief="flat", bd=0,
                                     highlightthickness=0, font=F_BODY_REG)
        self.search_entry.place(x=px(30), y=px(6), relwidth=1, width=-px(40), height=px(20))
        self.search_placeholder = tk.Label(box, text="搜索应用 / 包名 / 版本", font=F_BODY_REG,
                                           fg=T_FAINT, bg=W08, anchor="w")
        self.search_placeholder.place(x=px(30), y=height // 2, anchor="w")
        self.search_placeholder.bind("<Button-1>", lambda _e: self.search_entry.focus_set())
        if getattr(self, "_search_trace", None) is not None:
            try:
                self._search_var.trace_remove("write", self._search_trace)
            except Exception:
                pass
        self._search_trace = self._search_var.trace_add("write", lambda *_: self._on_search_changed())
        self.search_entry.bind("<FocusIn>", lambda _e: self._sync_placeholder())
        self.search_entry.bind("<FocusOut>", lambda _e: self._sync_placeholder())

    def _build_panes(self):
        host = tk.Frame(self, bg=BASE)
        host.pack(fill="both", expand=True, side="top")
        self.body_host = host

        # 左：列表区 340px
        left = tk.Frame(host, bg=W04, width=px(340))
        left.pack(side="left", fill="y")
        left.pack_propagate(False)
        self.list_pane = left
        tk.Frame(host, bg=W08, width=1).pack(side="left", fill="y")

        head = tk.Frame(left, bg=W04)
        head.pack(fill="x", padx=14, pady=(12, 8))
        self.list_title = tk.Label(head, text="已打开的安装包 (0)", font=F_TITLE, fg=T_MID, bg=W04)
        self.list_title.pack(side="left")
        tk.Label(head, text="Ctrl+点击可多选", font=F_LABEL_REG, fg=T_FAINT, bg=W04).pack(side="right")

        colhead = tk.Frame(left, bg=W04)
        colhead.pack(fill="x", padx=14, pady=(0, 6))
        tk.Label(colhead, text="应用 / 包名", font=F_LABEL, fg=T_LABEL, bg=W04).pack(side="left")
        tk.Label(colhead, text="版本", font=F_LABEL, fg=T_LABEL, bg=W04).pack(side="right")
        tk.Frame(left, bg=W08, height=1).pack(fill="x")

        self.list_host = tk.Frame(left, bg=W04)
        self.list_host.pack(fill="both", expand=True)
        self.list_scroll = ScrollArea(self.list_host, bg=W04)
        self.list_empty = tk.Frame(self.list_host, bg=W04)
        self.list_rows = self.list_scroll.content

        # 右：详情区
        right = tk.Frame(host, bg=BASE)
        right.pack(side="left", fill="both", expand=True)
        self.detail_host = right
        self.detail_scroll = ScrollArea(right, bg=BASE)
        self.detail_empty = tk.Frame(right, bg=BASE)
        self.detail_body = self.detail_scroll.content

    def _build_statusbar(self):
        bar = tk.Frame(self, bg=W04, height=px(28))
        bar.pack(fill="x", side="bottom")
        bar.pack_propagate(False)
        self.statusbar = bar
        tk.Frame(self, bg=W08, height=1).pack(fill="x", side="bottom")

        dot = tk.Canvas(bar, width=px(12), height=px(12), bg=W04, bd=0, highlightthickness=0)
        dot.pack(side="left", padx=(14, 0))
        r = px(3)
        dot.create_oval(px(3), px(3), px(3) + 2 * r, px(3) + 2 * r, fill=ACCENT, outline=ACCENT)
        self.status_label = tk.Label(bar, text="就绪", font=F_CHIP, fg=T_SUB, bg=W04)
        self.status_label.pack(side="left", padx=(8, 0))
        tk.Label(bar, text="把 .apk 拖进窗口就能看 · Delete 移除所选 · Esc 取消选择",
                 font=F_CHIP, fg=T_FAINT, bg=W04).pack(side="right", padx=(0, 14))

    def _build_grips(self):
        """无边框窗口的缩放手柄：颜色和压着的表层一致，看不见；右上角不盖关闭键。"""
        btn_zone = px(46) * 3  # 标题栏右侧三个窗口键的宽度
        specs = (
            ("n", dict(x=px(8), y=0, relwidth=1, width=-(px(8) + btn_zone), height=px(5)),
             "size_ns", W04),
            ("s", dict(x=px(8), rely=1, y=-px(5), relwidth=1, width=-2 * px(8), height=px(5)),
             "size_ns", W04),
            ("w", dict(x=0, y=px(8), width=px(5), relheight=1, height=-2 * px(8)),
             "size_we", W04),
            ("e", dict(relx=1, x=-px(5), y=px(40), width=px(5), relheight=1,
                       height=-px(40 + 8)), "size_we", BASE),
            ("nw", dict(x=0, y=0, width=px(10), height=px(10)), "size_nw_se", W04),
            ("sw", dict(x=0, rely=1, y=-px(10), width=px(10), height=px(10)), "size_ne_sw", W04),
            ("se", dict(relx=1, x=-px(10), rely=1, y=-px(10), width=px(10), height=px(10)),
             "size_nw_se", W04),
        )
        for key, place_kw, cursor, color in specs:
            grip = tk.Frame(self, bg=color, cursor=cursor)
            grip.place(**place_kw)
            grip.bind("<ButtonPress-1>", lambda e, k=key: self._start_resize(e, k))
            grip.bind("<B1-Motion>", self._do_resize)
            self._grips[key] = (grip, place_kw)

    # ---------- 主题切换 ----------

    def _toggle_theme(self):
        self._dark = not self._dark
        _apply_palette(self._dark)
        self._rebuild_ui()

    def _rebuild_ui(self):
        """配色变了整套控件重建，但安装包、选中项、搜索词都保留。"""
        for attr in ("_hide_job", "_status_job"):
            job = getattr(self, attr, None)
            if job is not None:
                try:
                    self.after_cancel(job)
                except Exception:
                    pass
                setattr(self, attr, None)
        for child in self.winfo_children():
            child.destroy()
        self.configure(bg=BASE)
        self._dnd_ready = False
        self._grips = {}
        self._build_ui()
        self._enable_dnd()
        if self._maximized:
            self.btn_max.set_glyph("restore")
            self._set_grips_visible(False)
        self._sync_placeholder()
        self._render_list()
        self._render_detail()
        self._update_buttons()
        self._update_status()

    # ---------- 自绘窗口控制 ----------

    def _enable_taskbar(self):
        """无边框窗口重新登记到任务栏（WS_EX_APPWINDOW）。"""
        if sys.platform != "win32":
            return
        try:
            import ctypes
            user32 = ctypes.windll.user32
            hwnd = user32.GetParent(self.winfo_id())
            gwl_exstyle, ws_appwindow, ws_toolwindow = -20, 0x00040000, 0x00000080
            style = user32.GetWindowLongW(hwnd, gwl_exstyle)
            style = (style & ~ws_toolwindow) | ws_appwindow
            user32.SetWindowLongW(hwnd, gwl_exstyle, style)
            user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0027)  # NOMOVE|NOSIZE|NOZORDER|FRAMECHANGED
        except Exception:
            pass

    def _start_move(self, event):
        if self._maximized:
            return
        self._move_offset = (event.x_root - self.winfo_x(), event.y_root - self.winfo_y())

    def _do_move(self, event):
        if self._move_offset is None or self._maximized:
            return
        dx, dy = self._move_offset
        self.geometry("+%d+%d" % (event.x_root - dx, event.y_root - dy))

    def _work_area(self):
        try:
            import ctypes

            class RECT(ctypes.Structure):
                _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                            ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

            rect = RECT()
            ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0)
            if rect.right > rect.left and rect.bottom > rect.top:
                return rect.left, rect.top, rect.right, rect.bottom
        except Exception:
            pass
        return 0, 0, self.winfo_screenwidth(), self.winfo_screenheight()

    def _toggle_maximize(self):
        if sys.platform != "win32":
            return
        if not self._maximized:
            self._restore_geometry = (self.winfo_x(), self.winfo_y(),
                                      self.winfo_width(), self.winfo_height())
            left, top, right, bottom = self._work_area()
            self.geometry("%dx%d+%d+%d" % (right - left, bottom - top, left, top))
            self._maximized = True
            self.btn_max.set_glyph("restore")
            self._set_grips_visible(False)
        else:
            self._maximized = False
            self.btn_max.set_glyph("max")
            self._set_grips_visible(True)
            if self._restore_geometry:
                x, y, w, h = self._restore_geometry
                self.geometry("%dx%d+%d+%d" % (w, h, x, y))

    def _set_grips_visible(self, visible):
        for grip, place_kw in self._grips.values():
            if visible:
                grip.place(**place_kw)
                grip.lift()
            else:
                grip.place_forget()

    def _minimize(self):
        try:
            if sys.platform == "win32":
                import ctypes
                hwnd = ctypes.windll.user32.GetParent(self.winfo_id())
                ctypes.windll.user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE
                return
        except Exception:
            pass
        self.iconify()

    def _close_window(self):
        self.destroy()

    def _start_resize(self, event, edge):
        if self._maximized:
            return
        self._resizing = (edge, self.winfo_x(), self.winfo_y(), self.winfo_width(),
                          self.winfo_height(), event.x_root, event.y_root)

    def _do_resize(self, event):
        if not self._resizing:
            return
        edge, ox, oy, ow, oh, cx, cy = self._resizing
        dx, dy = event.x_root - cx, event.y_root - cy
        x, y, w, h = ox, oy, ow, oh
        min_w, min_h = px(980), px(620)
        if "w" in edge:
            x = ox + dx
            w = ow - dx
        if "e" in edge:
            w = ow + dx
        if "n" in edge:
            y = oy + dy
            h = oh - dy
        if "s" in edge:
            h = oh + dy
        if w < min_w:
            if "w" in edge:
                x = ox + ow - min_w
            w = min_w
        if h < min_h:
            if "n" in edge:
                y = oy + oh - min_h
            h = min_h
        self.geometry("%dx%d+%d+%d" % (w, h, x, y))

    # ---------- 文件加入 ----------

    def _button(self, parent, text, command, kind="ghost", icon=None):
        return ActionButton(parent, text, command, kind=kind, icon=icon,
                            outer=parent.cget("bg"))

    def _choose_files(self):
        paths = filedialog.askopenfilenames(
            title="选择安卓安装包",
            initialdir=self._last_dir,
            filetypes=[("安卓安装包", "*.apk *.apks"), ("所有文件", "*.*")],
        )
        if not paths:
            return
        self._last_dir = os.path.dirname(paths[0])
        self.add_paths(paths)

    def add_paths(self, paths):
        added = 0
        for path in paths:
            path = os.path.abspath(path)
            if not os.path.isfile(path) or path in self._infos:
                continue
            self._pending.append(path)
            self._infos[path] = None  # 占位，避免重复入队
            added += 1
        if added:
            self._set_status("正在解析 %d 个安装包…" % added)
            self._kick_worker()

    def _kick_worker(self):
        if self._running or not self._pending:
            return
        self._running = True
        threading.Thread(target=self._worker, daemon=True).start()

    def _worker(self):
        while True:
            try:
                path = self._pending.popleft()
            except IndexError:
                break
            try:
                info = read_apk(path)
            except Exception as exc:  # 单个坏文件不影响其它
                info = ApkInfo(path)
                info.error = "读取失败：%s" % exc
            self._results.put(info)
        self._results.put(None)

    def _drain_results(self):
        changed = False
        while True:
            try:
                info = self._results.get_nowait()
            except queue.Empty:
                break
            if info is None:
                self._running = False
                self._kick_worker()
                continue
            self._insert(info)
            changed = True
        if changed:
            self._update_status()
        self.after(120, self._drain_results)

    def _insert(self, info):
        if info.path not in self._infos:  # 解析期间已被清空 / 移除
            return
        self._infos[info.path] = info
        self._items.append(info)
        first = not self._selected
        if first:
            self._selected = [info.path]
        self._render_list()
        self._render_detail()
        self._update_buttons()
        if info.error:
            self._set_status(info.file_name + "：" + info.error, transient=True)
        else:
            self._update_status()
        if first:
            self.after_idle(self.list_scroll.canvas.yview_moveto, 1.0)

    # ---------- 搜索与列表 ----------

    def _sync_placeholder(self):
        focused = self.focus_get() is self.search_entry
        if self._search_var.get() or focused:
            self.search_placeholder.place_forget()
        else:
            self.search_placeholder.place(x=px(30), y=px(16), anchor="w")

    def _on_search_changed(self):
        self._sync_placeholder()
        self._render_list(reset_scroll=True)

    def _visible_items(self):
        q = self._search_var.get().strip().lower()
        if not q:
            return list(self._items)
        result = []
        for info in self._items:
            hay = " ".join(filter(None, [
                info.label, info.file_name, info.package, info.version_name,
                str(info.version_code) if info.version_code is not None else "",
            ])).lower()
            if q in hay:
                result.append(info)
        return result

    def _empty_glyph(self, parent, glyph, bg, size=52):
        canvas = tk.Canvas(parent, width=px(size), height=px(size), bg=bg,
                           bd=0, highlightthickness=0)
        pts = _round_points(1, 1, px(size) - 1, px(size) - 1, px(14))
        canvas.create_polygon(pts, fill=W06, outline=W08)
        inner = px(24)
        draw_icon(canvas, glyph, (px(size) - inner) // 2, (px(size) - inner) // 2,
                  inner, T_SUB)
        return canvas

    def _show_list_empty(self, glyph, title, desc, with_button):
        self.list_scroll.place_forget()
        self.list_empty.place(x=0, y=0, relwidth=1, relheight=1)
        for child in self.list_empty.winfo_children():
            child.destroy()
        box = tk.Frame(self.list_empty, bg=W04)
        box.pack(expand=True, padx=10)
        self._empty_glyph(box, glyph, W04).pack()
        tk.Label(box, text=title, font=F_CAP, fg=T_MAIN, bg=W04).pack(pady=(10, 0))
        tk.Label(box, text=desc, font=F_LABEL_REG, fg=T_SUB, bg=W04,
                 wraplength=px(236), justify="center").pack(pady=(4, 0))
        if with_button:
            self._button(box, "添加 APK", self._choose_files, kind="primary",
                         icon="add").pack(pady=(12, 0))
        self._register_dnd_tree(self.list_empty)

    def _render_list(self, reset_scroll=False):
        for child in self.list_rows.winfo_children():
            child.destroy()
        self.list_title.configure(text="已打开的安装包 (%d)" % len(self._items))
        if not self._items:
            self._show_list_empty("box", "还没有打开安装包",
                                  "把 .apk 拖进窗口，或点下面的按钮选择文件。", True)
            return
        visible = self._visible_items()
        if not visible:
            self._show_list_empty("info", "没有匹配「%s」的安装包" % self._search_var.get().strip(),
                                  "换个关键词，或清空搜索框。", False)
            return
        self.list_empty.place_forget()
        self.list_scroll.place(x=0, y=0, relwidth=1, relheight=1)
        for info in visible:
            row = ListRow(self.list_rows, info, selected=info.path in self._selected,
                          on_click=self._on_row_click, on_remove=self._remove_path)
            row.pack(fill="x", padx=6, pady=1)
        self._register_dnd_tree(self.list_rows)
        if reset_scroll:
            self.list_scroll.reset()

    # ---------- 选择与移除 ----------

    def _on_row_click(self, path, ctrl):
        if ctrl:
            if path in self._selected:
                self._selected.remove(path)
            else:
                self._selected.append(path)
        else:
            if self._selected == [path]:
                return
            self._selected = [path]
        self._show_all_perms = False
        self._refresh_selection()

    def _refresh_selection(self):
        for row in self.list_rows.winfo_children():
            if isinstance(row, ListRow):
                row._selected = row.path in self._selected
                row._paint()
        self._render_detail()
        self._update_buttons()
        self._update_status()

    def _remove_path(self, path):
        info = self._infos.pop(path, None)
        if info is not None and info in self._items:
            self._items.remove(info)
        if path in self._selected:
            self._selected.remove(path)
        self._show_all_perms = False
        self._render_list()
        self._render_detail()
        self._update_buttons()
        self._update_status()

    def _remove_selected(self):
        if not self._selected:
            self._set_status("先选中要移除的安装包", transient=True)
            return
        paths = list(self._selected)
        for path in paths:
            info = self._infos.pop(path, None)
            if info is not None and info in self._items:
                self._items.remove(info)
        self._selected = []
        self._show_all_perms = False
        self._render_list()
        self._render_detail()
        self._update_buttons()
        self._update_status()
        self._set_status("已移除 %d 个安装包" % len(paths), transient=True)

    def _clear(self):
        self._pending.clear()
        self._infos.clear()
        self._items.clear()
        self._selected = []
        self._show_all_perms = False
        self._render_list()
        self._render_detail()
        self._update_buttons()
        self._update_status()
        self._set_status("已清空列表", transient=True)

    # ---------- 详情渲染 ----------

    def _selected_infos(self):
        lookup = {info.path: info for info in self._items}
        return [lookup[p] for p in self._selected if p in lookup]

    def _clear_selection(self):
        self._selected = []
        self._show_all_perms = False
        self._refresh_selection()

    def _show_detail_content(self, reset_scroll=True):
        self.detail_empty.place_forget()
        self.detail_scroll.place(x=0, y=0, relwidth=1, relheight=1)
        if reset_scroll:
            self.after_idle(self.detail_scroll.reset)

    def _show_detail_empty(self, glyph, title, desc, kbd=False, action=None):
        self.detail_scroll.place_forget()
        self.detail_empty.place(x=0, y=0, relwidth=1, relheight=1)
        for child in self.detail_empty.winfo_children():
            child.destroy()
        box = tk.Frame(self.detail_empty, bg=BASE)
        box.pack(expand=True, padx=18)
        self._empty_glyph(box, glyph, BASE).pack()
        tk.Label(box, text=title, font=F_CAP, fg=T_MAIN, bg=BASE).pack(pady=(10, 0))
        if kbd:
            row = tk.Frame(box, bg=BASE)
            row.pack(pady=(6, 0))
            tk.Label(row, text="按住", font=F_LABEL_REG, fg=T_SUB, bg=BASE).pack(side="left")
            Chip(row, "Ctrl", font=F_LABEL_REG, bg_color=W08, fg_color=T_MAIN, outline=W12,
                 pad_x=6, pad_y=1, radius=5, outer=BASE).pack(side="left", padx=(4, 4))
            tk.Label(row, text="点选两个，可以对比两个版本的差异。", font=F_LABEL_REG,
                     fg=T_SUB, bg=BASE).pack(side="left")
        else:
            tk.Label(box, text=desc, font=F_LABEL_REG, fg=T_SUB, bg=BASE,
                     wraplength=px(360), justify="center").pack(pady=(4, 0))
        if action:
            text, command = action
            self._button(box, text, command, kind="ghost").pack(pady=(12, 0))

    def _render_detail(self, reset_scroll=True):
        self._render_detail_content(reset_scroll)
        # 详情里的子控件会重建，补登记成拖放目标（拖到任意标签上都能落）
        self._register_dnd_tree(self.detail_body)
        self._register_dnd_tree(self.detail_empty)

    def _render_detail_content(self, reset_scroll=True):
        for child in self.detail_body.winfo_children():
            child.destroy()
        for child in self.detail_empty.winfo_children():
            child.destroy()
        if not self._items:
            self._show_detail_empty("info", "左侧还没有安装包",
                                    "添加或拖入 .apk 后，这里会显示版本、SDK、签名与权限。")
            return
        infos = self._selected_infos()
        if not infos:
            self._show_detail_empty("compare", "选择一个安装包查看详情",
                                    "按住 Ctrl 点选两个，可以对比两个版本的差异。", kbd=True)
            return
        if len(infos) > 2:
            self._show_detail_empty("info", "已选 %d 个安装包" % len(infos),
                                    "版本对比需要正好 2 个，当前多了 %d 个。" % (len(infos) - 2),
                                    action=("清空选择", self._clear_selection))
            return
        if len(infos) == 2:
            if any(i.error for i in infos):
                self._show_detail_empty("info", "其中一个安装包读取失败",
                                        "去掉失败的那个，或重新选择两个能正常解析的安装包。")
                return
            self._show_detail_content(reset_scroll)
            self._render_compare(infos[0], infos[1])
            return
        info = infos[0]
        self._show_detail_content(reset_scroll)
        if info.error:
            self._render_error(info)
        else:
            self._render_single(info)

    def _section_title(self, parent, title, small=None, pady_top=18):
        row = tk.Frame(parent, bg=BASE)
        row.pack(fill="x", pady=(pady_top, 8))
        tk.Label(row, text=title, font=F_TITLE, fg=T_MID, bg=BASE).pack(side="left")
        if small:
            tk.Label(row, text=small, font=F_LABEL_REG, fg=T_FAINT, bg=BASE).pack(
                side="left", padx=(8, 0))
        return row

    def _tile(self, parent, label, value, sub=None):
        panel = RoundedPanel(parent, radius=9, fill=W06, outline=W08, outer=BASE, pad=10)
        tk.Label(panel.inner, text=label, font=F_LABEL, fg=T_LABEL, bg=W06).pack(anchor="w")
        tk.Label(panel.inner, text=value, font=F_VALUE, fg=T_HI, bg=W06).pack(
            anchor="w", pady=(2, 0))
        if sub:
            tk.Label(panel.inner, text=sub, font=F_LABEL_REG, fg=T_SUB, bg=W06).pack(
                anchor="w", pady=(3, 0))
        return panel

    def _kv_row(self, parent, label, value, mono=True, copy_value=None):
        panel = RoundedPanel(parent, radius=7, fill=W06, outline=W08, outer=BASE, pad=10)
        panel.pack(fill="x", pady=(0, 6))
        row = panel.inner
        row.columnconfigure(0, minsize=px(92))
        row.columnconfigure(1, weight=1)
        tk.Label(row, text=label, font=F_LABEL, fg=T_LABEL, bg=W06).grid(
            row=0, column=0, sticky="w")
        text = short_text(value, 56) if mono else _clip(value, 60)
        tk.Label(row, text=text, font=F_MONO if mono else F_KV, fg=T_MAIN, bg=W06,
                 anchor="w").grid(row=0, column=1, sticky="w", padx=(10, 8))
        copy_btn = tk.Canvas(row, width=px(24), height=px(24), bg=W06, bd=0,
                             highlightthickness=0,
                             cursor="hand2" if copy_value else "")
        copy_btn.grid(row=0, column=2, sticky="e")

        def draw(color):
            copy_btn.delete("all")
            size = px(12)
            draw_icon(copy_btn, "copy", (px(24) - size) // 2, (px(24) - size) // 2,
                      size, color)

        if copy_value:
            draw(T_FAINT)
            copy_btn.bind("<Enter>", lambda _e: (copy_btn.configure(bg=W16), draw(T_HI)))
            copy_btn.bind("<Leave>", lambda _e: (copy_btn.configure(bg=W06), draw(T_FAINT)))
            copy_btn.bind("<ButtonRelease-1>", lambda _e: self._copy_text(copy_value, label))
        else:
            draw(W20)

    def _toggle_all_perms(self):
        self._show_all_perms = not self._show_all_perms
        self._render_detail(reset_scroll=False)

    def _render_single(self, info):
        wrap = tk.Frame(self.detail_body, bg=BASE)
        wrap.pack(fill="x", padx=18, pady=16)

        head = tk.Frame(wrap, bg=BASE)
        head.pack(fill="x")
        icon = AppIcon(head, size=42, bg=BASE)
        icon.show(info, bg=BASE)
        icon.pack(side="left")
        actions = tk.Frame(head, bg=BASE)
        actions.pack(side="right")
        self._button(actions, "重命名", self._rename_selected, icon="rename").pack(side="left", padx=(0, 8))
        self._button(actions, "复制信息", self._copy_info, icon="copy").pack(side="left", padx=(0, 8))
        self._button(actions, "移除", self._remove_selected, icon="trash").pack(side="left")
        name_box = tk.Frame(head, bg=BASE)
        name_box.pack(side="left", padx=(12, 0), fill="x", expand=True)
        tk.Label(name_box, text=info.label or "（无应用名）", font=F_HEAD_NAME, fg=T_HI,
                 bg=BASE, anchor="w").pack(anchor="w")
        tk.Label(name_box, text=info.package or "（无包名）", font=F_MONO_S, fg=T_SUB,
                 bg=BASE, anchor="w").pack(anchor="w", pady=(2, 0))

        chips = Flow(wrap, bg=BASE, gap=6)
        chips.pack(fill="x", pady=(10, 0))
        chips.add(Chip(chips, "%s · %s" % (info.version_name or "—",
                                           info.version_code if info.version_code is not None else "—"),
                       dot=ACCENT, font=F_CHIP, bg_color=W08, fg_color=T_SUB, outer=BASE))
        chips.add(Chip(chips, "SDK %s – %s" % (text_of(info.min_sdk), text_of(info.target_sdk)),
                       font=F_CHIP, bg_color=W08, fg_color=T_SUB, outer=BASE))
        chips.add(Chip(chips, "签名 %s" % info.signature_text, font=F_CHIP, bg_color=W08,
                       fg_color=T_SUB, outer=BASE))
        chips.add(Chip(chips, info.size_text, font=F_CHIP, bg_color=W08, fg_color=T_SUB,
                       outer=BASE))
        if info.debuggable:
            chips.add(Chip(chips, "调试版本", dot=C_WARM, font=F_CHIP, bg_color=W08,
                           fg_color=T_SUB, outer=BASE))

        self._section_title(wrap, "版本与 SDK", "8 项")
        grid = tk.Frame(wrap, bg=BASE)
        grid.pack(fill="x")
        for col in range(3):
            grid.columnconfigure(col, weight=1, uniform="tiles")
        tiles = (
            ("版本名", _clip(info.version_name or "—", 20), "versionName"),
            ("版本号", text_of(info.version_code), "versionCode"),
            ("minSdk", "API %s" % text_of(info.min_sdk), "最低系统版本"),
            ("targetSdk", "API %s" % text_of(info.target_sdk), "目标系统版本"),
            ("compileSdk", "API %s" % text_of(info.compile_sdk), "编译 SDK"),
            ("调试版本", "是" if info.debuggable else "否", "android:debuggable"),
            ("文件大小", info.size_text, None),
            ("签名方案", info.signature_text, None),
        )
        for index, (label, value, sub) in enumerate(tiles):
            row, col = divmod(index, 3)
            self._tile(grid, label, value, sub).grid(row=row, column=col, sticky="nsew",
                                                    padx=3, pady=3)

        self._section_title(wrap, "签名与校验", "长值截断，点右侧按钮复制")
        cert = info.cert_sha256
        if cert:
            cert_text, cert_mono = cert, True
        elif info.sign_v2 or info.sign_v3:
            cert_text, cert_mono = "—（该包只有 v2/v3 签名，没有 v1 证书）", False
        else:
            cert_text, cert_mono = "—", False
        self._kv_row(wrap, "证书 SHA-256", cert_text, mono=cert_mono, copy_value=cert)
        self._kv_row(wrap, "文件 SHA-256", info.file_sha256 or "—", mono=True,
                     copy_value=info.file_sha256)
        self._kv_row(wrap, "启动页", info.main_activity or "—", mono=True,
                     copy_value=info.main_activity)
        self._kv_row(wrap, "文件路径", info.path, mono=True, copy_value=info.path)

        perms = info.permissions
        self._section_title(wrap, "权限", "%d 项" % len(perms))
        if not perms:
            tk.Label(wrap, text="（无权限声明）", font=F_KV, fg=T_SUB, bg=BASE).pack(anchor="w")
        else:
            flow = Flow(wrap, bg=BASE, gap=6)
            flow.pack(fill="x")
            shown = perms if self._show_all_perms else perms[:10]
            for perm in shown:
                flow.add(Chip(flow, perm, font=F_CHIP_MONO, bg_color=W06, fg_color=T_SUB,
                              outline=W08, pad_x=8, pad_y=3, radius=8, outer=BASE))
            if len(perms) > 10:
                label = "收起" if self._show_all_perms else "显示全部 %d 项" % len(perms)
                flow.add(Chip(flow, label, font=F_CHIP, bg_color=W06, fg_color=ACCENT,
                              outline=ACCENT, pad_x=8, pad_y=3, radius=8,
                              command=self._toggle_all_perms, outer=BASE))

    def _render_error(self, info):
        wrap = tk.Frame(self.detail_body, bg=BASE)
        wrap.pack(fill="x", padx=18, pady=16)
        head = tk.Frame(wrap, bg=BASE)
        head.pack(fill="x")
        icon = AppIcon(head, size=42, bg=BASE)
        icon.show(None, bg=BASE)
        pts = _round_points(0, 0, icon._size, icon._size, px(11))
        icon.create_polygon(pts, fill=_mix(C_HOT, BASE, 0.18), outline=_mix(C_HOT, BASE, 0.32))
        icon.create_text(icon._size // 2, icon._size // 2, text="!",
                         fill=C_HOT, font=(FAMILY, -px(20), "bold"))
        icon.pack(side="left")
        self._button(head, "移除", self._remove_selected, icon="trash").pack(side="right")
        self._button(head, "重命名", self._rename_selected, icon="rename").pack(side="right", padx=(0, 8))
        name_box = tk.Frame(head, bg=BASE)
        name_box.pack(side="left", padx=(12, 0), fill="x", expand=True)
        tk.Label(name_box, text=info.file_name, font=F_HEAD_NAME, fg=T_HI,
                 bg=BASE, anchor="w").pack(anchor="w")
        tk.Label(name_box, text=_clip(info.path, 64), font=F_MONO_S, fg=T_SUB,
                 bg=BASE, anchor="w").pack(anchor="w", pady=(2, 0))

        chips = Flow(wrap, bg=BASE, gap=6)
        chips.pack(fill="x", pady=(10, 0))
        chips.add(Chip(chips, "读取失败", dot=C_HOT, font=F_CHIP, bg_color=W08,
                       fg_color=T_SUB, outer=BASE))

        self._section_title(wrap, "错误信息")
        panel = RoundedPanel(wrap, radius=7, fill=W06, outline=W08, outer=BASE, pad=10)
        panel.pack(fill="x")
        tk.Label(panel.inner, text=info.error or "无法读取这个安装包", font=F_KV, fg=C_HOT,
                 bg=W06, anchor="w", justify="left", wraplength=px(620)).pack(anchor="w")

    # ---------- 内联版本对比 ----------

    def _compare_fields(self):
        return (
            ("应用名", lambda i: i.label or "—", False),
            ("包名", lambda i: i.package or "—", True),
            ("版本名", lambda i: i.version_name or "—", False),
            ("versionCode", lambda i: text_of(i.version_code), False),
            ("minSdk", lambda i: text_of(i.min_sdk), False),
            ("targetSdk", lambda i: text_of(i.target_sdk), False),
            ("compileSdk", lambda i: text_of(i.compile_sdk), False),
            ("启动页", lambda i: i.main_activity or "—", True),
            ("签名方案", lambda i: i.signature_text, False),
            ("调试版本", lambda i: "是" if i.debuggable else "否", False),
            ("文件名", lambda i: i.file_name, False),
            ("文件大小", lambda i: i.size_text, False),
            ("证书 SHA-256", lambda i: i.cert_sha256 or "—", True),
            ("文件 SHA-256", lambda i: i.file_sha256 or "—", True),
            ("文件路径", lambda i: i.path, True),
        )

    def _render_compare(self, a, b):
        old, new = order_by_version(a, b)
        rows = []
        for label, getter, mono in self._compare_fields():
            old_text, new_text = getter(old), getter(new)
            rows.append((label, old_text, new_text, mono, old_text != new_text))
        rows.sort(key=lambda row: 0 if row[4] else 1)  # 差异在前，相同在后（稳定排序）
        diffs = sum(1 for row in rows if row[4])
        same = len(rows) - diffs

        wrap = tk.Frame(self.detail_body, bg=BASE)
        wrap.pack(fill="x", padx=18, pady=16)
        head = tk.Frame(wrap, bg=BASE)
        head.pack(fill="x")
        tk.Label(head, text="版本对比", font=F_CAP, fg=T_HI, bg=BASE).pack(side="left")
        Chip(head, "%d 项差异" % diffs, dot=C_WARM, font=F_CHIP, bg_color=W06,
             fg_color=T_SUB, outline=W08, outer=BASE).pack(side="left", padx=(10, 0))
        Chip(head, "%d 项相同" % same, font=F_CHIP, bg_color=W06, fg_color=T_SUB,
             outline=W08, outer=BASE).pack(side="left", padx=(6, 0))
        self._button(head, "复制对比", lambda: self._copy_compare(old, new),
                     icon="copy").pack(side="right")
        tk.Label(wrap, text="差异行以琥珀色标出，相同项已淡化", font=F_LABEL_REG,
                 fg=T_FAINT, bg=BASE).pack(anchor="w", pady=(6, 0))

        table = tk.Frame(wrap, bg=BASE)
        table.pack(fill="x", pady=(10, 0))

        header = tk.Frame(table, bg=BASE)
        header.pack(fill="x")
        header.columnconfigure(0, minsize=px(112))
        header.columnconfigure(1, weight=1, uniform="cmp")
        header.columnconfigure(2, weight=1, uniform="cmp")
        tk.Label(header, text="字段", font=F_LABEL, fg=T_LABEL, bg=BASE).grid(
            row=0, column=0, sticky="w", padx=(10, 0), pady=6)
        for col, (info, prefix) in enumerate(((old, "旧"), (new, "新")), start=1):
            cell = tk.Frame(header, bg=BASE)
            cell.grid(row=0, column=col, sticky="ew", padx=(10, 10), pady=(4, 6))
            tk.Label(cell, text=_clip("%s · %s" % (prefix, info.label or info.file_name), 34),
                     font=F_BODY, fg=T_MAIN, bg=BASE, anchor="w").pack(anchor="w")
            sub = "%s (%s) · %s" % (info.version_name or "—", text_of(info.version_code),
                                    info.package or "—")
            tk.Label(cell, text=_clip(sub, 42), font=F_LABEL_REG, fg=T_SUB, bg=BASE,
                     anchor="w").pack(anchor="w", pady=(1, 0))
        tk.Frame(table, bg=W08, height=1).pack(fill="x")

        for label, old_text, new_text, mono, is_diff in rows:
            bg = DIFF_BG if is_diff else BASE
            row = tk.Frame(table, bg=bg)
            row.pack(fill="x")
            row.columnconfigure(0, minsize=px(112))
            row.columnconfigure(1, weight=1, uniform="cmp")
            row.columnconfigure(2, weight=1, uniform="cmp")
            field_cell = tk.Frame(row, bg=bg)
            field_cell.grid(row=0, column=0, sticky="nsew")
            if is_diff:
                tk.Frame(field_cell, bg=C_WARM, width=px(3)).pack(side="left", fill="y")
                tk.Label(field_cell, text=label, font=F_LABEL, fg=C_WARM, bg=bg).pack(
                    side="left", padx=(7, 4), pady=7)
            else:
                tk.Label(field_cell, text=label, font=F_LABEL, fg=T_LABEL, bg=bg).pack(
                    side="left", padx=(10, 4), pady=7)
            fg = T_HI if is_diff else T_FAINT
            for col, value in ((1, old_text), (2, new_text)):
                text = short_text(value, 34) if mono else _clip(value, 30)
                tk.Label(row, text=text, font=F_MONO_S if mono else F_KV, fg=fg, bg=bg,
                         anchor="w").grid(row=0, column=col, sticky="w", padx=(10, 8), pady=7)
            tk.Frame(table, bg=W08, height=1).pack(fill="x")

        added = [p for p in new.permissions if p not in old.permissions]
        removed = [p for p in old.permissions if p not in new.permissions]
        self._section_title(wrap, "权限变化",
                            "新增 %d 项 · 移除 %d 项" % (len(added), len(removed)))
        if not added and not removed:
            tk.Label(wrap, text="（权限没有变化）", font=F_KV, fg=T_SUB, bg=BASE).pack(anchor="w")
        else:
            flow = Flow(wrap, bg=BASE, gap=6)
            flow.pack(fill="x")
            for perm in added:
                flow.add(Chip(flow, "+ " + perm, font=F_CHIP_MONO, bg_color=W06,
                              fg_color=ACCENT, outline=W08, pad_x=8, pad_y=3, radius=8,
                              outer=BASE))
            for perm in removed:
                flow.add(Chip(flow, "− " + perm, font=F_CHIP_MONO, bg_color=W06,
                              fg_color=C_HOT, outline=W08, pad_x=8, pad_y=3, radius=8,
                              outer=BASE))

    def _compare_summary(self, old, new):
        parts = ["%s → %s" % (old.version_name or old.file_name,
                              new.version_name or new.file_name)]
        if old.version_code is not None and new.version_code is not None:
            parts.append("versionCode %d → %d" % (old.version_code, new.version_code))
        delta = new.file_size - old.file_size
        if delta == 0:
            parts.append("体积相同")
        else:
            parts.append("体积 %+.2f MB" % (delta / 1048576.0))
        text = "   ·   ".join(parts)
        if old.package and new.package and old.package != new.package:
            text = "⚠ 包名不同，可能不是同一个应用    " + text
        return text

    def _copy_compare(self, old, new):
        lines = ["版本对比：%s" % self._compare_summary(old, new), ""]
        lines.append("%-14s %-40s %s" % ("字段", old.version_name or "旧",
                                        new.version_name or "新"))
        for label, getter, _mono in self._compare_fields():
            old_text, new_text = getter(old), getter(new)
            mark = " " if old_text == new_text else "*"
            lines.append("%s %-14s %s -> %s" % (mark, label, old_text, new_text))
        lines.append("")
        added = [p for p in new.permissions if p not in old.permissions]
        removed = [p for p in old.permissions if p not in new.permissions]
        lines.append("权限新增：%s" % (", ".join(added) or "（无）"))
        lines.append("权限移除：%s" % (", ".join(removed) or "（无）"))
        lines.append("* 表示两边不同")
        self._copy_text("\n".join(lines), "对比结果")

    # ---------- 动作与状态 ----------

    def _compare(self):
        infos = self._selected_infos()
        if len(infos) != 2:
            self._set_status("选中两个安装包再点「版本对比」（按住 Ctrl 点选）", transient=True)
            return
        if any(i.error for i in infos):
            self._set_status("选中的安装包里有读取失败的，无法对比", transient=True)
            return
        self._show_all_perms = False
        self._render_detail(reset_scroll=True)
        old, new = order_by_version(infos[0], infos[1])
        self._set_status("正在对比 %s 与 %s" % (old.version_name or old.file_name,
                                            new.version_name or new.file_name), transient=True)

    def _copy_info(self):
        infos = self._selected_infos()
        if len(infos) != 1:
            self._set_status("先选中一个安装包", transient=True)
            return
        self._copy_text(infos[0].detail_text(), "版本信息")

    def _copy_text(self, text, label):
        if not text:
            return
        self.clipboard_clear()
        self.clipboard_append(text)
        self._set_status("已复制：%s" % label, transient=True)

    def _rename_dialog(self):
        for child in self.winfo_children():
            if isinstance(child, RenameDialog) and child.winfo_exists():
                return child
        return None

    def _rename_selected(self):
        if self._rename_dialog() is not None:  # 已经开着就抬到最上面，别叠两个
            self._rename_dialog().lift()
            return
        infos = self._selected_infos()
        if not infos:
            self._set_status("先选中要重命名的安装包", transient=True)
            return
        RenameDialog(self, infos)

    def _execute_rename(self, plan):
        """真正落盘改名，并同步列表 / 详情 / 选中态。"""
        done, failed = 0, []
        for info, new_path in plan:
            old = info.path
            try:
                os.rename(old, new_path)
            except OSError as exc:
                failed.append("%s：%s" % (info.file_name, exc.strerror or exc))
                continue
            self._infos.pop(old, None)
            info.path = new_path
            info.file_name = os.path.basename(new_path)
            self._infos[new_path] = info
            self._selected = [new_path if p == old else p for p in self._selected]
            done += 1
        self._render_list()
        self._render_detail()
        self._update_buttons()
        if failed:
            self._set_status("重命名完成 %d 个，失败 %d 个：%s" % (done, len(failed), failed[0]),
                             transient=True)
        elif done == 1:
            self._set_status("已重命名为 %s" % os.path.basename(plan[0][1]), transient=True)
        else:
            self._set_status("已重命名 %d 个安装包" % done, transient=True)

    def _update_buttons(self):
        infos = self._selected_infos()
        valid_two = len(infos) == 2 and not any(i.error for i in infos)
        self.btn_compare.set_enabled(valid_two)
        self.btn_remove.set_enabled(bool(self._selected))
        self.btn_clear.set_enabled(bool(self._items))
        self.btn_copy.set_enabled(len(infos) == 1)
        self.btn_rename.set_enabled(bool(self._selected))

    def _default_status(self):
        text = "就绪 · %d 个安装包" % len(self._items)
        if self._selected:
            text += " · 已选 %d" % len(self._selected)
        return text

    def _set_status(self, text, transient=False):
        if self._status_job is not None:
            try:
                self.after_cancel(self._status_job)
            except Exception:
                pass
            self._status_job = None
        self.status_label.configure(text=text)
        if transient:
            self._status_job = self.after(2600, self._update_status)

    def _update_status(self):
        self._status_job = None
        self.status_label.configure(text=self._default_status())

    def _bind_global_keys(self):
        self.bind_all("<MouseWheel>", self._on_wheel)
        self.bind("<Delete>", self._on_key_delete)
        self.bind("<Escape>", self._on_key_escape)
        self.bind("<F2>", self._on_key_f2)

    def _on_wheel(self, event):
        widget = self.winfo_containing(event.x_root, event.y_root)
        while widget is not None:
            if isinstance(widget, ScrollArea):
                return widget.scroll_wheel(event.delta)
            widget = getattr(widget, "master", None)

    def _on_key_delete(self, _event):
        if self._rename_dialog() is not None:
            return
        if self.focus_get() is self.search_entry:
            return
        if self._selected:
            self._remove_selected()

    def _on_key_escape(self, _event):
        dlg = self._rename_dialog()
        if dlg is not None:  # 弹窗开着时，主窗口按 Esc 也把它关掉
            dlg.close()
            return
        if self.focus_get() is self.search_entry:
            self._search_var.set("")
            self.focus_set()
            return
        if self._selected:
            self._clear_selection()

    def _on_key_f2(self, _event):
        if self._rename_dialog() is not None:
            return
        if self.focus_get() is self.search_entry:
            return
        self._rename_selected()

    # ---------- 拖入文件 ----------

    def _enable_dnd(self):
        if tkinterdnd2 is None:
            self._set_status("就绪（没装 tkinterdnd2，拖拽不可用，用「添加 APK」按钮）", transient=True)
            return
        try:
            tkinterdnd2.TkinterDnD._require(self)
        except Exception:
            self._set_status("就绪（拖拽初始化失败，用「添加 APK」按钮）", transient=True)
            return
        targets = [self, self.titlebar, self.toolbar, self.body_host, self.list_pane,
                   self.list_host, self.list_scroll, self.list_scroll.canvas,
                   self.list_rows, self.list_empty, self.detail_host, self.detail_scroll,
                   self.detail_scroll.canvas, self.detail_body, self.detail_empty,
                   self.statusbar, self.veil]
        for widget in targets:
            try:
                widget.drop_target_register(tkinterdnd2.DND_FILES)
                widget.dnd_bind("<<DropEnter>>", self._on_drag_enter)
                widget.dnd_bind("<<DropLeave>>", self._on_drag_leave)
                widget.dnd_bind("<<Drop>>", self._on_drop)
            except Exception:
                pass
        self._dnd_ready = True
        self._register_dnd_tree(self)
        self._set_status("就绪，把 .apk 拖进窗口就能看", transient=True)

    def _register_dnd_tree(self, root):
        """把一棵子树里的控件都登记为拖放目标（含动态生成的行、chip、标签）。"""
        if not self._dnd_ready:
            return
        stack = [root]
        while stack:
            widget = stack.pop()
            try:
                widget.drop_target_register(tkinterdnd2.DND_FILES)
                widget.dnd_bind("<<DropEnter>>", self._on_drag_enter)
                widget.dnd_bind("<<DropLeave>>", self._on_drag_leave)
                widget.dnd_bind("<<Drop>>", self._on_drop)
            except Exception:
                pass
            stack.extend(widget.winfo_children())

    def _on_drag_enter(self, _event):
        if self._hide_job is not None:
            try:
                self.after_cancel(self._hide_job)
            except Exception:
                pass
            self._hide_job = None
        self.veil.show()
        return "copy"

    def _on_drag_leave(self, _event):
        if self._hide_job is None:
            self._hide_job = self.after(140, self._hide_veil)

    def _hide_veil(self):
        self._hide_job = None
        self.veil.hide()

    def _on_drop(self, event):
        if self._hide_job is not None:
            try:
                self.after_cancel(self._hide_job)
            except Exception:
                pass
            self._hide_job = None
        self.veil.hide()
        paths = [p for p in self.tk.splitlist(event.data)
                 if p.lower().endswith((".apk", ".apks"))]
        if paths:
            self.add_paths(paths)
        else:
            self._set_status("只认识 .apk / .apks 文件哦", transient=True)
        return "copy"


def text_of(value):
    return "—" if value is None else str(value)


def short_text(text, limit=44):
    """表格/长值里放不下的字符串掐头去尾，复制时仍是完整值。"""
    if len(text) <= limit:
        return text
    return text[:limit - 14] + "…" + text[-10:]


def order_by_version(a, b):
    """按 versionCode / 版本名判断谁是旧包，返回（旧，新）。"""
    def key(info):
        return (info.version_code if info.version_code is not None else -1,
                info.version_name or "")
    return (a, b) if key(a) <= key(b) else (b, a)


def run_cli(paths):
    if not paths:
        print("用法：python APK版本查看器.pyw --cli 某个.apk [更多.apk ...]")
        return 1
    for path in paths:
        info = read_apk(path)
        print(info.detail_text())
        print("-" * 62)
    return 0


def main():
    args = sys.argv[1:]
    if "--cli" in args:
        return run_cli([a for a in args if a != "--cli"])
    App(args).mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
