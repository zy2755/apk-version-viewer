"""APK 版本查看器 —— 在电脑上直接查看安卓安装包的版本信息。

用法：
    双击运行（或 python APK版本查看器.pyw）后点「添加 APK」选择安装包；
    也可以把 .apk 文件直接拖进窗口；
    或直接把 apk 拖到这个文件图标上打开。
    选中两个安装包后点「版本对比」，可以看新旧包的字段差异。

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
from tkinter import filedialog, ttk
from tkinter import font as tkfont

from apkversion import ApkInfo, read_apk

try:
    from PIL import Image, ImageDraw, ImageTk
except ImportError:  # 没有 Pillow 也能跑，只是按钮变直角、图标可能显示不出来
    Image = ImageDraw = ImageTk = None

try:
    import tkinterdnd2
    from tkinterdnd2.TkinterDnD import DnDWrapper

    _DND_BASES = (DnDWrapper,)  # 让根窗口本身也能作为拖放目标
except ImportError:  # 没装也照常用，只是没有拖拽
    tkinterdnd2 = None
    _DND_BASES = ()

# ---- Windows 11 Fluent 调色板：浅色 / 深色两套，靠 use_theme() 切换 ----
LIGHT = {
    "WINDOW": "#f3f3f3",        # 窗口底色（Mica 近似）
    "CARD": "#ffffff",          # 卡片
    "SOFT": "#f9f9f9",          # 卡片里的浅色区域
    "LINE": "#ebebeb",          # 分隔线
    "BORDER": "#dcdcdc",        # 按钮描边
    "TEXT": "#1a1a1a",          # 主文字
    "MUTED": "#5f5f5f",         # 次要文字
    "ACCENT": "#0067c0",        # 系统强调色
    "ACCENT_HOVER": "#1975c5",
    "ACCENT_PRESSED": "#005a9e",
    "ON_ACCENT": "#ffffff",     # 强调色上的文字
    "BTN_FACE": "#fbfbfb",
    "BTN_HOVER": "#f4f4f4",
    "BTN_PRESSED": "#ececec",
    "HOVER": "#f0f0f0",
    "SELECTED": "#e8f1fb",      # 列表选中行
    "SCROLL": "#d2d2d2",        # 滚动条滑块
    "SCROLL_ACTIVE": "#b3b3b3",
    "DANGER": "#c42b1c",
}

DARK = {
    "WINDOW": "#202020",
    "CARD": "#2b2b2b",
    "SOFT": "#252525",
    "LINE": "#3a3a3a",
    "BORDER": "#3d3d3d",
    "TEXT": "#ffffff",
    "MUTED": "#a6a6a6",
    "ACCENT": "#4cc2ff",
    "ACCENT_HOVER": "#6cd0ff",
    "ACCENT_PRESSED": "#3aabdf",
    "ON_ACCENT": "#0a0a0a",
    "BTN_FACE": "#2d2d2d",
    "BTN_HOVER": "#383838",
    "BTN_PRESSED": "#282828",
    "HOVER": "#383838",
    "SELECTED": "#2d4b66",
    "SCROLL": "#4c4c4c",
    "SCROLL_ACTIVE": "#6a6a6a",
    "DANGER": "#ff99a4",
}


def use_theme(dark):
    """切换配色：更新模块级颜色常量，之后新建的控件就用新颜色。"""
    globals().update(DARK if dark else LIGHT)


def system_is_dark():
    """读 Windows 的「应用模式」设置，决定启动时用深色还是浅色。"""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
        return value == 0
    except Exception:
        return False


use_theme(False)  # 先摆一套浅色常量，App 启动时会按系统设置再切一次

FAMILY = "Microsoft YaHei UI"  # Win11 中文界面字体
FONT_UI = (FAMILY, 10)
FONT_SMALL = (FAMILY, 9)
FONT_BOLD = (FAMILY, 10, "bold")
FONT_SECTION = (FAMILY, 13, "bold")
FONT_TITLE = (FAMILY, 20, "bold")
FONT_APP = (FAMILY, 15, "bold")
FONT_VERSION = (FAMILY, 26, "bold")
FONT_MONO = ("Consolas", 9)

HINT = "点「添加 APK」选择安装包，或把 .apk 文件拖进窗口"

UI_SCALE = 1.0  # 屏幕缩放系数：100% 是 1.0，150% 是 1.5，由 App._compute_scale() 设定


def px(value):
    """把设计稿上的像素值换算成当前屏幕缩放下的实际像素。"""
    if isinstance(value, (tuple, list)):
        return type(value)(px(v) for v in value)
    return int(round(value * UI_SCALE))


def _enable_hidpi():
    """声明 DPI 感知。

    不声明的话，150% 缩放下 Windows 会先把窗口画成逻辑像素再整体位图拉伸，
    文字看着就发虚；声明后按物理像素渲染，字才清晰。
    """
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
    """给 pack/grid 的 padx/pady 统一乘上缩放系数，省得每个调用点都包一层 px()。"""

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
        setattr(tk.Widget, name, wrapper(getattr(tk.Widget, name)))


_enable_hidpi()
_scale_pads()


def _round_points(x0, y0, x1, y1, radius, steps=7):
    """圆角矩形的多边形顶点（Canvas 没有圆角矩形图元，用折线近似）。"""
    points = []
    corners = ((x1 - radius, y0 + radius, -90), (x1 - radius, y1 - radius, 0),
               (x0 + radius, y1 - radius, 90), (x0 + radius, y0 + radius, 180))
    for cx, cy, start in corners:
        for i in range(steps + 1):
            angle = math.radians(start + 90.0 * i / steps)
            points.extend((cx + radius * math.cos(angle), cy + radius * math.sin(angle)))
    return points


def _rounded_photo(width, height, fill, border=None, outer=None, radius=4, scale=4):
    """画一张抗锯齿的圆角矩形图片（先放大再缩回来，边缘才不毛糙）。"""
    if Image is None:
        return None
    outer = outer or WINDOW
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


class RoundedCard(tk.Frame):
    """圆角卡片：底层 Canvas 画圆角底，内容放在 self.body 里。"""

    def __init__(self, master, radius=8, fill=None, outer=None, width=None, height=None):
        outer = outer or master.cget("bg")
        fill = fill or CARD
        super().__init__(master, bg=outer, bd=0, highlightthickness=0)
        radius = px(radius)
        if width:
            self.configure(width=px(width))
        if height:
            self.configure(height=px(height))
        self._radius = radius
        self._fill = fill
        self._shape = None
        self.canvas = tk.Canvas(self, bg=outer, bd=0, highlightthickness=0)
        self.canvas.place(x=0, y=0, relwidth=1, relheight=1)
        self.body = tk.Frame(self, bg=fill, bd=0, highlightthickness=0)
        self.body.place(x=radius, y=radius, relwidth=1, relheight=1,
                        width=-2 * radius, height=-2 * radius)
        self.canvas.bind("<Configure>", self._redraw)

    def _redraw(self, event):
        radius = self._radius
        if event.width < 2 * radius + 2 or event.height < 2 * radius + 2:
            return
        if self._shape is not None:
            self.canvas.delete(self._shape)
        points = _round_points(1, 1, event.width - 1, event.height - 1, radius)
        self._shape = self.canvas.create_polygon(points, fill=self._fill,
                                                 outline=self._fill)


class FluentButton(tk.Label):
    """Win11 风格的圆角按钮，鼠标移上去/按下去会换底色。"""

    def __init__(self, master, text, command, kind="secondary", min_width=0):
        outer = master.cget("bg")
        self._command = command
        if kind == "primary":
            face = (ACCENT, ON_ACCENT, None)
            hover = (ACCENT_HOVER, ON_ACCENT, None)
            pressed = (ACCENT_PRESSED, ON_ACCENT, None)
        else:
            face = (BTN_FACE, TEXT, BORDER)
            hover = (BTN_HOVER, TEXT, BORDER)
            pressed = (BTN_PRESSED, TEXT, BORDER)
        self._width = max(px(min_width), tkfont.Font(font=FONT_UI).measure(text) + px(30))
        self._height = px(32)
        self._images = {}
        for name, (fill, _fg, border) in (("normal", face), ("hover", hover),
                                         ("pressed", pressed)):
            self._images[name] = _rounded_photo(self._width, self._height, fill, border, outer)
        super().__init__(master, text=text, font=FONT_UI, bg=outer, fg=face[1], bd=0,
                         highlightthickness=0, cursor="hand2",
                         image=self._images["normal"], compound="center")
        if self._images["normal"] is None:  # 没有 Pillow：退回直角色块
            self.configure(bg=face[0] if kind == "primary" else BTN_FACE,
                           padx=14, pady=6, highlightthickness=1,
                           highlightbackground=BORDER, highlightcolor=BORDER)
        self.bind("<Enter>", lambda _e: self._paint("hover"))
        self.bind("<Leave>", lambda _e: self._paint("normal"))
        self.bind("<ButtonPress-1>", lambda _e: self._paint("pressed"))
        self.bind("<ButtonRelease-1>", self._release)

    def _paint(self, name):
        image = self._images.get(name)
        if image is not None:
            self.configure(image=image)

    def _release(self, event):
        self._paint("hover")
        if 0 <= event.x <= self.winfo_width() and 0 <= event.y <= self.winfo_height():
            self._command()


class SlimScrollbar(tk.Canvas):
    """自绘的细滚动条：只有一条圆角滑块（没有 ttk 主题的横纹），内容放得下时自动隐藏。"""

    def __init__(self, master, command):
        super().__init__(master, width=px(8), bg=master.cget("bg"), bd=0,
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
        shown = bool(self.winfo_manager())  # 直接问 Tk，避免状态不同步
        if need and not shown:
            tk.Canvas.pack(self, **self._pack_kw)
        elif not need and shown:
            self.pack_forget()
        self._draw()

    def _set_active(self, active):
        self._active = active
        self._draw()

    def _track(self):
        """滑块的上下边界（像素）。"""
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
        color = SCROLL_ACTIVE if (self._active or self._drag) else SCROLL
        x0, x1 = px(1), width - px(1)
        self.create_polygon(_round_points(x0, top, x1, bottom, (x1 - x0) / 2.0),
                            fill=color, outline=color)

    def _press(self, event):
        top, bottom = self._track()
        if event.y < top or event.y > bottom:  # 点在滑块外面：翻一页
            self._command("scroll", -1 if event.y < top else 1, "pages")
        else:
            self._drag = (event.y, self._first)

    def _move(self, event):
        if not self._drag:
            return
        y0, first = self._drag
        span = max(1e-6, self._last - self._first)
        offset = (event.y - y0) / max(1, self.winfo_height() - 2 * px(2))
        self._command("moveto", min(max(0.0, first + offset), 1.0 - span))


class App(tk.Tk, *_DND_BASES):
    def __init__(self, initial_paths):
        super().__init__()
        self._compute_scale()
        self._dark = system_is_dark()   # 跟着系统「应用模式」走
        use_theme(self._dark)
        self.title("APK 版本查看器")
        self.configure(bg=WINDOW)
        self._fit_screen()
        self.minsize(px(940), px(600))

        self._infos = {}        # 路径 -> ApkInfo
        self._rows = {}         # Treeview iid -> ApkInfo
        self._pending = deque()
        self._results = queue.Queue()
        self._running = False
        self._last_dir = os.getcwd()
        self._icon_image = None
        self._dnd_ready = False

        self._init_style()
        self._build_ui()
        self._enable_dnd()
        self._apply_titlebar()
        self.after(120, self._drain_results)

        if initial_paths:
            self.add_paths(initial_paths)

    # ---------- 界面搭建 ----------

    def _compute_scale(self):
        """按屏幕 DPI 算缩放系数；同时让 Tk 的点数字号跟着放大，文字才不会变小。"""
        global UI_SCALE
        dpi = self.winfo_fpixels("1i")
        UI_SCALE = max(1.0, dpi / 96.0)
        self.tk.call("tk", "scaling", dpi / 72.0)

    def _fit_screen(self):
        """按屏幕可用大小自适应窗口（高分屏缩放下也不会超出屏幕）。"""
        screen_w = self.winfo_screenwidth()
        screen_h = self.winfo_screenheight()
        width = max(px(940), min(px(1180), screen_w - px(60)))
        height = max(px(600), min(px(800), screen_h - px(110)))
        x = max(0, (screen_w - width) // 2)
        y = max(0, (screen_h - height) // 2 - px(20))
        self.geometry("%dx%d+%d+%d" % (width, height, x, y))

    def _init_style(self):
        style = ttk.Style(self)
        style.theme_use("clam")

        def tree_style(name, rowheight):
            style.configure(
                name,
                background=CARD, fieldbackground=CARD, foreground=TEXT,
                rowheight=rowheight, borderwidth=0, font=FONT_UI,
                bordercolor=CARD, lightcolor=CARD, darkcolor=CARD,
            )
            style.layout(name, [(name + ".treearea", {"sticky": "nswe"})])
            style.configure(
                name + ".Heading",
                background=CARD, foreground=MUTED, relief="flat",
                font=FONT_SMALL, padding=px((8, 6)),
                bordercolor=CARD, lightcolor=CARD, darkcolor=CARD,
            )
            style.map(name, background=[("selected", SELECTED)],
                      foreground=[("selected", TEXT)])
            style.map(name + ".Heading", background=[("active", HOVER)])

        tree_style("Apk.Treeview", px(34))      # 主列表
        tree_style("Compare.Treeview", px(27))  # 对比窗口：行矮一点，16 行能塞进屏幕

    def _scrollbar(self, parent, command):
        return SlimScrollbar(parent, command)

    def _build_ui(self):
        header = tk.Frame(self, bg=WINDOW)
        header.pack(fill="x", padx=24, pady=(18, 12))

        title_box = tk.Frame(header, bg=WINDOW)
        title_box.pack(side="left")
        tk.Label(title_box, text="APK 版本查看器", font=FONT_TITLE, fg=TEXT,
                 bg=WINDOW).pack(anchor="w")
        tk.Label(title_box, text="看安装包的版本名 / 版本号 / 包名 / SDK / 签名", font=FONT_SMALL,
                 fg=MUTED, bg=WINDOW).pack(anchor="w", pady=(2, 0))

        buttons = tk.Frame(header, bg=WINDOW)
        buttons.pack(side="right")
        self._button(buttons, "添加 APK", self._choose_files, primary=True).pack(
            side="left", padx=(0, 8))
        self._button(buttons, "版本对比", self._compare).pack(side="left", padx=(0, 8))
        self._button(buttons, "移除所选", self._remove_selected).pack(side="left", padx=(0, 8))
        self._button(buttons, "清空", self._clear).pack(side="left", padx=(0, 8))
        self._button(buttons, "复制信息", self._copy_info).pack(side="left", padx=(0, 8))
        self._button(buttons, "浅色模式" if self._dark else "深色模式",
                     self._toggle_theme).pack(side="left")

        body = tk.Frame(self, bg=WINDOW)
        body.pack(fill="both", expand=True, padx=24, pady=(0, 10))
        self.body = body

        left_card = RoundedCard(body, width=452)
        left_card.pack(side="left", fill="y")
        left = left_card.body
        self.list_card = left_card

        self.list_title = tk.Label(left, text="已打开的安装包（0）", font=FONT_SECTION,
                                   fg=TEXT, bg=CARD)
        self.list_title.pack(anchor="w", padx=14, pady=(10, 0))
        tk.Label(left, text="按住 Ctrl 点选两个，可以版本对比", font=FONT_SMALL,
                 fg=MUTED, bg=CARD).pack(anchor="w", padx=14, pady=(2, 8))

        tree_box = tk.Frame(left, bg=CARD)
        tree_box.pack(fill="both", expand=True, padx=(8, 6), pady=(0, 8))

        self.tree = ttk.Treeview(
            tree_box, columns=("name", "ver", "code", "pkg"),
            show="headings", style="Apk.Treeview", selectmode="extended",
        )
        for column, text, width, anchor in (
            ("name", "应用", 132, "w"),
            ("ver", "版本", 74, "w"),
            ("code", "版本号", 64, "w"),
            ("pkg", "包名", 150, "w"),
        ):
            self.tree.heading(column, text=text, anchor=anchor)
            self.tree.column(column, width=px(width), anchor=anchor, stretch=(column == "pkg"))

        scrollbar = self._scrollbar(tree_box, self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._show_selected())
        self.tree.bind("<Delete>", lambda _e: self._remove_selected())

        self._build_detail()

        self.status = tk.StringVar(value="就绪")
        tk.Label(self, textvariable=self.status, font=FONT_SMALL, fg=MUTED, bg=WINDOW,
                 anchor="w").pack(fill="x", padx=26, pady=(0, 12))

    def _build_detail(self):
        card = RoundedCard(self.body)
        card.pack(side="left", fill="both", expand=True, padx=(12, 0))
        panel = card.body
        self.detail = panel

        inner = tk.Frame(panel, bg=CARD)
        inner.pack(fill="both", expand=True, padx=24, pady=20)

        top = tk.Frame(inner, bg=CARD)
        top.pack(fill="x")

        icon_holder = tk.Frame(top, bg=CARD, width=px(76), height=px(76))
        icon_holder.pack(side="left")
        icon_holder.pack_propagate(False)
        self.icon_label = tk.Label(icon_holder, bg=CARD, fg=MUTED, font=(FAMILY, 22, "bold"))
        self.icon_label.pack(expand=True)

        name_box = tk.Frame(top, bg=CARD)
        name_box.pack(side="left", padx=(14, 0))
        self.app_name = tk.Label(name_box, text=HINT, font=FONT_APP, fg=TEXT, bg=CARD, anchor="w")
        self.app_name.pack(anchor="w")
        self.pkg_name = tk.Label(name_box, text="", font=FONT_MONO, fg=MUTED, bg=CARD, anchor="w")
        self.pkg_name.pack(anchor="w", pady=(4, 0))

        self.version_label = tk.Label(top, text="—", font=FONT_VERSION, fg=ACCENT, bg=CARD)
        self.version_label.pack(side="right")
        self.code_label = tk.Label(top, text="", font=FONT_SMALL, fg=MUTED, bg=CARD)
        self.code_label.pack(side="right", padx=(0, 14), pady=(14, 0))

        tk.Frame(inner, bg=LINE, height=1).pack(fill="x", pady=16)

        grid = tk.Frame(inner, bg=CARD)
        grid.pack(fill="x")
        grid.columnconfigure(1, weight=1)
        grid.columnconfigure(3, weight=1)

        self.vars = {key: tk.StringVar(value="—") for key in (
            "min_sdk", "target_sdk", "compile_sdk", "signature",
            "launch", "size", "debuggable", "cert", "sha256", "path",
        )}

        self._field(grid, 0, 0, "minSdk", self.vars["min_sdk"])
        self._field(grid, 0, 2, "targetSdk", self.vars["target_sdk"])
        self._field(grid, 1, 0, "compileSdk", self.vars["compile_sdk"])
        self._field(grid, 1, 2, "签名方案", self.vars["signature"])
        self._field(grid, 2, 0, "文件大小", self.vars["size"])
        self._field(grid, 2, 2, "调试版本", self.vars["debuggable"])
        self._field(grid, 3, 0, "启动页", self.vars["launch"], mono=True, span=3)
        self._field(grid, 4, 0, "证书 SHA-256", self.vars["cert"], mono=True, span=3)
        self._field(grid, 5, 0, "文件 SHA-256", self.vars["sha256"], mono=True, span=3)
        self._field(grid, 6, 0, "文件路径", self.vars["path"], mono=True, span=3)

        perm_title = tk.Frame(inner, bg=CARD)
        perm_title.pack(fill="x", pady=(18, 6))
        tk.Label(perm_title, text="权限", font=FONT_BOLD, fg=TEXT, bg=CARD).pack(side="left")
        self.perm_count = tk.Label(perm_title, text="", font=FONT_SMALL, fg=MUTED, bg=CARD)
        self.perm_count.pack(side="left", padx=(8, 0))

        text_box = tk.Frame(inner, bg=SOFT)
        text_box.pack(fill="both", expand=True)
        self.permissions = tk.Text(text_box, height=6, bg=SOFT, fg=TEXT, font=FONT_SMALL,
                                   relief="flat", bd=0, wrap="word", padx=px(12), pady=px(10),
                                   insertbackground=TEXT, highlightthickness=0)
        perm_bar = self._scrollbar(text_box, self.permissions.yview)
        self.permissions.configure(yscrollcommand=perm_bar.set, state="disabled")
        self.permissions.pack(side="left", fill="both", expand=True)
        perm_bar.pack(side="right", fill="y")
        self._reset_detail()  # 初始就是空状态：小字提示，不显示蓝色版本占位横线

    def _button(self, parent, text, command, primary=False):
        return FluentButton(parent, text, command, kind="primary" if primary else "secondary")

    def _field(self, parent, row, col, title, var, mono=False, span=1):
        tk.Label(parent, text=title, font=FONT_SMALL, fg=MUTED, bg=CARD).grid(
            row=row, column=col, sticky="nw", pady=4)
        tk.Label(parent, textvariable=var, font=FONT_MONO if mono else FONT_UI,
                 fg=TEXT, bg=CARD, anchor="w", justify="left", wraplength=px(520)).grid(
            row=row, column=col + 1, columnspan=span, sticky="w", padx=(10, 26), pady=4)

    # ---------- 文件加入 ----------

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
            self._set_status("已打开 %d 个安装包" % len(self._rows))
        self.after(120, self._drain_results)

    def _insert(self, info, select=True):
        if info.path not in self._infos:  # 解析期间已被清空/移除
            return
        name = info.label or os.path.basename(info.path)
        version = info.version_name or "—"
        code = info.version_code if info.version_code is not None else "—"
        if info.error:
            name = "（读取失败）" + name
            version = "—"
        iid = self.tree.insert("", "end", values=(name, version, code, info.package or "—"))
        self._infos[info.path] = info
        self._rows[iid] = info
        self.list_title.configure(text="已打开的安装包（%d）" % len(self._rows))
        if select:
            self.tree.selection_set(iid)
            self.tree.see(iid)
        if info.error:
            self._set_status(info.file_name + "：" + info.error)

    # ---------- 列表操作 ----------

    def _selected_info(self):
        selection = self.tree.selection()
        if not selection:
            return None
        focused = self.tree.focus()
        return self._rows.get(focused if focused in selection else selection[0])

    def _selected_infos(self):
        return [self._rows[iid] for iid in self.tree.selection() if iid in self._rows]

    def _show_selected(self):
        info = self._selected_info()
        if info is None:
            return
        if info.error:
            self._show_error(info)
            return

        self.app_name.configure(text=info.label or "（无应用名）", font=FONT_APP, fg=TEXT)
        self.pkg_name.configure(text=info.package or "")
        self.version_label.configure(text=info.version_name or "—", fg=ACCENT)
        self.code_label.configure(text=("versionCode %s" % info.version_code)
                                  if info.version_code is not None else "")

        v = self.vars
        v["min_sdk"].set(str(info.min_sdk) if info.min_sdk is not None else "—")
        v["target_sdk"].set(str(info.target_sdk) if info.target_sdk is not None else "—")
        v["compile_sdk"].set(str(info.compile_sdk) if info.compile_sdk is not None else "—")
        v["signature"].set(info.signature_text)
        v["size"].set(info.size_text)
        v["debuggable"].set("是" if info.debuggable else "否")
        v["launch"].set(info.main_activity or "—")
        v["cert"].set(info.cert_sha256 or ("—（该包只有 v2/v3 签名，没有 v1 证书）"
                                         if (info.sign_v2 or info.sign_v3) else "—"))
        v["sha256"].set(info.file_sha256 or "—")
        v["path"].set(info.path)

        self.perm_count.configure(text="共 %d 项" % len(info.permissions))
        self.permissions.configure(state="normal")
        self.permissions.delete("1.0", "end")
        self.permissions.insert("1.0", "\n".join(info.permissions) if info.permissions else "（无权限声明）")
        self.permissions.configure(state="disabled")

        self._set_icon(info)

    def _show_error(self, info):
        self.app_name.configure(text=info.file_name)
        self.pkg_name.configure(text=info.path)
        self.version_label.configure(text="读取失败", fg=DANGER)
        self.code_label.configure(text="")
        for var in self.vars.values():
            var.set("—")
        self.vars["path"].set(info.path)
        self.perm_count.configure(text="")
        self.permissions.configure(state="normal")
        self.permissions.delete("1.0", "end")
        self.permissions.insert("1.0", info.error or "")
        self.permissions.configure(state="disabled")
        self.icon_label.configure(image="", text="!")

    def _set_icon(self, info):
        self._icon_image = None
        if info.icon and Image is not None:
            try:
                image = Image.open(io.BytesIO(info.icon))
                resample = getattr(Image, "Resampling", Image).LANCZOS
                image.thumbnail((66, 66), resample)
                self._icon_image = ImageTk.PhotoImage(image)
            except Exception:
                self._icon_image = None
        elif info.icon:
            try:
                self._icon_image = tk.PhotoImage(data=info.icon)
            except tk.TclError:
                self._icon_image = None

        if self._icon_image is not None:
            self.icon_label.configure(image=self._icon_image, text="")
        else:
            letter = (info.label or "A")[:1].upper()
            self.icon_label.configure(image="", text=letter, fg=MUTED)

    def _remove_selected(self):
        for iid in self.tree.selection():
            info = self._rows.pop(iid, None)
            self.tree.delete(iid)
            if info is not None:
                self._infos.pop(info.path, None)
        self.list_title.configure(text="已打开的安装包（%d）" % len(self._rows))
        if self.tree.selection():
            self._show_selected()
        else:
            self._reset_detail()
        self._set_status("已打开 %d 个安装包" % len(self._rows))

    def _reset_detail(self):
        self.app_name.configure(text=HINT, font=(FAMILY, 10), fg=MUTED)
        self.pkg_name.configure(text="")
        self.version_label.configure(text="", fg=ACCENT)
        self.code_label.configure(text="")
        for var in self.vars.values():
            var.set("—")
        self.icon_label.configure(image="", text="")
        self.perm_count.configure(text="")
        self.permissions.configure(state="normal")
        self.permissions.delete("1.0", "end")
        self.permissions.configure(state="disabled")

    def _clear(self):
        self.tree.delete(*self.tree.get_children())
        self._rows.clear()
        self._infos.clear()
        self.list_title.configure(text="已打开的安装包（0）")
        self._reset_detail()
        self._set_status("就绪")

    def _copy_info(self):
        info = self._selected_info()
        if info is None:
            self._set_status("先选中一个安装包")
            return
        self.clipboard_clear()
        self.clipboard_append(info.detail_text())
        self._set_status("已复制到剪贴板")

    def _set_status(self, text):
        self.status.set(text)

    def _compare(self):
        infos = self._selected_infos()
        if len(infos) < 2:
            self._set_status("选中两个安装包再点「版本对比」（按住 Ctrl 点选）")
            return
        if any(info.error for info in infos):
            self._set_status("选中的安装包里有读取失败的，无法对比")
            return
        if len(infos) > 2:
            self._set_status("一次对比两个，这里取选中的前两个")
        old, new = order_by_version(infos[0], infos[1])
        CompareWindow(self, old, new)
        self._set_status("%s 与 %s 的差异" % (old.version_name or old.file_name,
                                            new.version_name or new.file_name))

    # ---------- 拖拽 ----------

    def _enable_dnd(self):
        if tkinterdnd2 is None:
            self._set_status("就绪（没装 tkinterdnd2，拖拽不可用，用「添加 APK」按钮）")
            return
        try:
            tkinterdnd2.TkinterDnD._require(self)
            for widget in (self, self.body, self.detail, self.tree):
                widget.drop_target_register(tkinterdnd2.DND_FILES)
                widget.dnd_bind("<<Drop>>", self._on_drop)
        except Exception:
            self._set_status("就绪（拖拽初始化失败，用「添加 APK」按钮）")
            return
        self._dnd_ready = True
        self._set_status("就绪，把 .apk 拖进窗口就能看")

    def _on_drop(self, event):
        paths = [p for p in self.tk.splitlist(event.data)
                 if p.lower().endswith((".apk", ".apks"))]
        if paths:
            self.add_paths(paths)
        else:
            self._set_status("只认识 .apk / .apks 文件哦")
        return "copy"

    # ---------- 深色 / 浅色 ----------

    def _toggle_theme(self):
        self._dark = not self._dark
        use_theme(self._dark)
        self._rebuild_ui()
        self._apply_titlebar()
        self._set_status("已切换到%s模式" % ("深色" if self._dark else "浅色"))

    def _rebuild_ui(self):
        """换主题时整套控件重建（颜色在建控件时就写死了，只能重来一遍）。"""
        selected = {info.path for info in self._selected_infos()}
        for widget in self.winfo_children():
            if not isinstance(widget, tk.Toplevel):  # 别把开着的对比窗口一起关掉
                widget.destroy()
        self._rows.clear()
        self.configure(bg=WINDOW)
        self._init_style()
        self._build_ui()
        for info in list(self._infos.values()):
            if info is not None:
                self._insert(info, select=False)
        for iid, info in self._rows.items():
            if info.path in selected:
                self.tree.selection_add(iid)
        if self.tree.selection():
            self._show_selected()
        else:
            self._reset_detail()
        self._enable_dnd()

    def _apply_titlebar(self):
        """让系统标题栏跟着变深变浅（Win11 / Win10 20H1 以后才有效）。"""
        if sys.platform != "win32":
            return
        try:
            import ctypes
            hwnd = ctypes.windll.user32.GetParent(self.winfo_id())
            value = ctypes.c_int(1 if self._dark else 0)
            for attr in (20, 19):  # 20 = 新系统，19 = 老版本
                ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd, attr, ctypes.byref(value), ctypes.sizeof(value))
        except Exception:
            pass


def text_of(value):
    return "—" if value is None else str(value)


def short_text(text, limit=44):
    """表格里放不下的长字符串（SHA-256 之类）掐头去尾，复制时仍是完整值。"""
    if len(text) <= limit:
        return text
    return text[:limit - 14] + "…" + text[-10:]


def order_by_version(a, b):
    """按 versionCode / 版本名判断谁是旧包，返回（旧，新）。"""
    def key(info):
        return (info.version_code if info.version_code is not None else -1,
                info.version_name or "")
    return (a, b) if key(a) <= key(b) else (b, a)


# 对比窗口的字段表：(分组, ((字段名, 取值函数), ...))
COMPARE_ROWS = (
    ("基本信息", (
        ("应用名", lambda i: i.label or "—"),
        ("包名", lambda i: i.package or "—"),
        ("版本名", lambda i: i.version_name or "—"),
        ("versionCode", lambda i: text_of(i.version_code)),
    )),
    ("技术信息", (
        ("minSdk", lambda i: text_of(i.min_sdk)),
        ("targetSdk", lambda i: text_of(i.target_sdk)),
        ("compileSdk", lambda i: text_of(i.compile_sdk)),
        ("启动页", lambda i: i.main_activity or "—"),
        ("签名方案", lambda i: i.signature_text),
        ("调试版本", lambda i: "是" if i.debuggable else "否"),
    )),
    ("文件", (
        ("文件名", lambda i: i.file_name),
        ("文件大小", lambda i: i.size_text),
        ("证书 SHA-256", lambda i: i.cert_sha256 or "—"),
        ("文件 SHA-256", lambda i: i.file_sha256 or "—"),
    )),
)


class CompareWindow(tk.Toplevel):
    """新旧两个安装包的字段差异。值为蓝色 = 两边不一样。"""

    def __init__(self, master, old, new):
        super().__init__(master)
        self.title("版本对比")
        self.configure(bg=WINDOW)
        self.transient(master)
        self._old = old
        self._new = new
        self._fit_screen(master)
        self.minsize(px(780), px(520))
        self._build()
        self.bind("<Escape>", lambda _e: self.destroy())

    def _fit_screen(self, master):
        screen_w = self.winfo_screenwidth()
        screen_h = self.winfo_screenheight()
        width = max(px(780), min(px(1000), screen_w - px(120)))
        height = max(px(560), min(px(780), screen_h - px(100)))
        x = min(max(0, master.winfo_x() + px(40)), max(0, screen_w - width))
        y = min(max(0, master.winfo_y() + px(30)), max(0, screen_h - height - px(60)))
        self.geometry("%dx%d+%d+%d" % (width, height, x, y))

    def _summary_text(self):
        old, new = self._old, self._new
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

    def _build(self):
        header = tk.Frame(self, bg=WINDOW)
        header.pack(fill="x", padx=24, pady=(18, 12))

        title_box = tk.Frame(header, bg=WINDOW)
        title_box.pack(side="left")
        tk.Label(title_box, text="版本对比", font=FONT_TITLE, fg=TEXT, bg=WINDOW).pack(anchor="w")
        tk.Label(title_box, text=self._summary_text(), font=FONT_SMALL,
                 fg=MUTED, bg=WINDOW).pack(anchor="w", pady=(2, 0))

        self.master._button(header, "关闭", self.destroy).pack(side="right")
        self.master._button(header, "复制对比", self._copy).pack(side="right", padx=(8, 0))

        # 先把底部权限区固定住，再让上面的表格吃掉剩余空间（否则窗口不够高时会被裁掉）
        footer = tk.Frame(self, bg=WINDOW)
        footer.pack(side="bottom", fill="x", padx=24, pady=(0, 18))

        title_row = tk.Frame(footer, bg=WINDOW)
        title_row.pack(fill="x")
        tk.Label(title_row, text="权限变化", font=FONT_BOLD, fg=TEXT, bg=WINDOW).pack(side="left")
        tk.Label(title_row, text="新增 %d 项 · 移除 %d 项" % (len(self._added()), len(self._removed())),
                 font=FONT_SMALL, fg=MUTED, bg=WINDOW).pack(side="left", padx=(10, 0))

        lines = ["＋ %s" % p for p in self._added()] + ["－ %s" % p for p in self._removed()]
        perm_card = RoundedCard(footer, radius=6, fill=SOFT)
        perm_card.pack(fill="x", pady=(6, 0))
        text_box = tk.Frame(perm_card.body, bg=SOFT)
        text_box.pack(fill="both", expand=True, padx=2, pady=2)
        self.perm_text = tk.Text(text_box, height=min(8, max(4, len(lines) + 1)), bg=SOFT, fg=TEXT,
                                 font=FONT_MONO, relief="flat", bd=0, wrap="word",
                                 padx=px(10), pady=px(8), highlightthickness=0)
        self.perm_text.insert("1.0", "\n".join(lines) if lines else "（权限没有变化）")
        self.perm_text.configure(state="disabled")
        bar = self._scrollbar(text_box, self.perm_text.yview)
        self.perm_text.configure(yscrollcommand=bar.set)
        self.perm_text.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        perm_card.configure(height=self.perm_text.winfo_reqheight() + 2 * px(6) + px(8))

        card = RoundedCard(self)
        card.pack(fill="both", expand=True, padx=24, pady=(0, 10))

        tree_box = tk.Frame(card.body, bg=CARD)
        tree_box.pack(fill="both", expand=True, padx=(8, 6), pady=8)

        self.tree = ttk.Treeview(tree_box, columns=("field", "old", "new"),
                                 show="headings", style="Compare.Treeview")
        self.tree.heading("field", text="字段", anchor="w")
        self.tree.heading("old", text="旧 · %s" % (self._old.version_name or "—"), anchor="w")
        self.tree.heading("new", text="新 · %s" % (self._new.version_name or "—"), anchor="w")
        self.tree.column("field", width=px(150), anchor="w", stretch=False)
        self.tree.column("old", width=px(340), anchor="w")
        self.tree.column("new", width=px(340), anchor="w")
        self.tree.tag_configure("section", foreground=MUTED)
        self.tree.tag_configure("same", foreground=TEXT)
        self.tree.tag_configure("diff", foreground=ACCENT)

        scrollbar = self._scrollbar(tree_box, self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        for group, rows in COMPARE_ROWS:
            self.tree.insert("", "end", values=(group, "", ""), tags=("section",))
            for label, getter in rows:
                old_text = getter(self._old)
                new_text = getter(self._new)
                tag = "same" if old_text == new_text else "diff"
                self.tree.insert("", "end",
                                 values=(label, short_text(old_text), short_text(new_text)),
                                 tags=(tag,))

    def _scrollbar(self, parent, command):
        return SlimScrollbar(parent, command)

    def _added(self):
        return [p for p in self._new.permissions if p not in self._old.permissions]

    def _removed(self):
        return [p for p in self._old.permissions if p not in self._new.permissions]

    def _copy(self):
        lines = ["版本对比：%s" % self._summary_text(), ""]
        lines.append("%-14s %-40s %s" % ("字段", self._old.version_name or "旧",
                                        self._new.version_name or "新"))
        for group, rows in COMPARE_ROWS:
            lines.append("[%s]" % group)
            for label, getter in rows:
                old_text = getter(self._old)
                new_text = getter(self._new)
                mark = " " if old_text == new_text else "*"
                lines.append("%s %-14s %s -> %s" % (mark, label, old_text, new_text))
        lines.append("")
        lines.append("权限新增：%s" % (", ".join(self._added()) or "（无）"))
        lines.append("权限移除：%s" % (", ".join(self._removed()) or "（无）"))
        lines.append("* 表示两边不同")
        self.clipboard_clear()
        self.clipboard_append("\n".join(lines))
        self.master._set_status("对比结果已复制到剪贴板")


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