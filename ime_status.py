# -*- coding: utf-8 -*-
"""输入法状态悬浮指示器（Windows + tkinter）

- 无边框、始终置顶的小悬浮条，指示：
    当前输入法（搜狗拼音 / 微软拼音 / 微软五笔 / 英文键盘）
    中 / 英 状态
    大写锁定（CapsLock）
- 可鼠标拖动；右键菜单可退出。
- 不抢占焦点、不显示在任务栏/Alt+Tab。
- 状态检测核心在 ime_detect.py（TSF GetActiveProfile + WM_IME_CONTROL + GetKeyState）。

用法:
    python ime_status.py           # 正常启动
    python ime_status.py --debug   # 同时在控制台打印原始检测数据
"""
import ctypes
import json
import os
import sys
import time
import winreg
from ctypes import wintypes

import tkinter as tk
from tkinter import font as tkfont

import ime_detect

# ---------- 界面常量 ----------
BG_COLOR = "#1E1E28"          # 主背景
BORDER = "#3B3B4E"            # 边框
FG = "#E6E6F0"                # 主文字

# 输入法 -> 颜色
IME_COLORS = {
    "搜狗拼音": "#E8590C",      # 橙色（搜狗品牌色）
    "微软拼音": "#2E7DFF",      # 蓝色（系统）
    "微软五笔": "#2E7DFF",
    "英文键盘": "#57606A",      # 灰
    "中文键盘": "#57606A",
}
IME_DEFAULT_COLOR = "#44445A"

ZH_COLOR = {"中": "#1F6FEB", "英": "#57606A"}
CAPS_ON_COLOR = "#D29922"
CAPS_OFF_COLOR = "#3A3A4A"

POLL_MS = 200                 # 轮询间隔
CONFIG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ime_status.json")

# 开机自启（Windows 注册表 Run 键）
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "IMEStatusBar"

GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOPMOST = 0x00000008


def _startup_command():
    """返回开机自启要写入注册表 Run 键的命令行"""
    if getattr(sys, "frozen", False):          # 打包成 exe 时
        return f'"{sys.executable}"'
    # 源码运行：优先用 pythonw 避免弹出黑窗
    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if not os.path.exists(pythonw):
        pythonw = sys.executable
    return f'"{pythonw}" "{os.path.abspath(__file__)}"'


def _is_auto_start_on():
    """查询注册表 Run 键是否已写入自启项"""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, RUN_NAME)
            return True
    except FileNotFoundError:
        return False


def _set_auto_start(on):
    """写入 / 删除注册表 Run 键，返回是否成功"""
    try:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            if on:
                winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, _startup_command())
            else:
                try:
                    winreg.DeleteValue(k, RUN_NAME)
                except FileNotFoundError:
                    pass
        return True
    except Exception:
        return False


class ImeStatusApp:
    def __init__(self):
        self.debug = "--debug" in sys.argv
        self.root = tk.Tk()
        self.root.overrideredirect(True)          # 无边框
        self.root.attributes("-topmost", True)     # 置顶
        self.root.attributes("-alpha", 0.96)       # 轻微透明
        self.root.configure(bg=BG_COLOR)

        self._font = tkfont.Font(family="Microsoft YaHei UI", size=10, weight="bold")
        self._font_small = tkfont.Font(family="Microsoft YaHei UI", size=9)

        self._build_ui()
        self._load_config()
        self._auto_start_var = tk.BooleanVar(value=_is_auto_start_on())
        self._apply_window_styles()

        self.root.bind("<ButtonPress-1>", self._on_drag_start)
        self.root.bind("<B1-Motion>", self._on_drag_move)
        self.root.bind("<ButtonRelease-1>", self._on_drag_end)
        self.root.bind("<Button-3>", self._on_menu)

        self.root.after(POLL_MS, self._poll)

    # ---------- 界面 ----------
    def _build_ui(self):
        frame = tk.Frame(self.root, bg=BG_COLOR, highlightbackground=BORDER,
                         highlightthickness=1)
        frame.pack(padx=1, pady=1)

        # 输入法名称
        self.lbl_ime = tk.Label(frame, text="…", font=self._font, fg=FG,
                                bg=IME_DEFAULT_COLOR, padx=10, pady=4)
        self.lbl_ime.pack(side=tk.LEFT, fill=tk.Y)

        # 中/英
        self.lbl_zh = tk.Label(frame, text="中", font=self._font, fg=FG,
                               bg=ZH_COLOR["中"], padx=10, pady=4)
        self.lbl_zh.pack(side=tk.LEFT, fill=tk.Y, padx=(1, 0))

        # 大小写
        self.lbl_caps = tk.Label(frame, text="Aa", font=self._font, fg=FG,
                                 bg=CAPS_OFF_COLOR, padx=8, pady=4)
        self.lbl_caps.pack(side=tk.LEFT, fill=tk.Y, padx=(1, 0))

    def _apply_window_styles(self):
        """设置 WS_EX_NOACTIVATE / TOOLWINDOW，避免抢焦点、不进任务栏"""
        try:
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
            if not hwnd:
                hwnd = self.root.winfo_id()
            style = ctypes.windll.user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
            style |= WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TOPMOST
            ctypes.windll.user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, style)
        except Exception:
            pass

    # ---------- 状态轮询 ----------
    def _poll(self):
        try:
            info = ime_detect.get_ime_info(exclude_hwnd=self._own_hwnd())
            self._render(info)
        except Exception as e:
            if self.debug:
                print("poll err:", e)
        self.root.after(POLL_MS, self._poll)

    def _own_hwnd(self):
        try:
            return ctypes.windll.user32.GetParent(self.root.winfo_id())
        except Exception:
            return None

    def _render(self, info):
        name = info["ime_name"]
        zh = info["zh"]                     # 1=中 0=英 None=未知
        caps = info["caps"]

        # 输入法名 + 颜色
        self.lbl_ime.config(text=name, bg=IME_COLORS.get(name, IME_DEFAULT_COLOR))

        # 中/英
        if zh == 1:
            zh_text, zh_color = "中", ZH_COLOR["中"]
        elif zh == 0:
            zh_text, zh_color = "英", ZH_COLOR["英"]
        else:
            zh_text, zh_color = "·", "#57606A"
        self.lbl_zh.config(text=zh_text, bg=zh_color)

        # 大小写
        caps_text = "大写" if caps else "小写"
        caps_bg = CAPS_ON_COLOR if caps else CAPS_OFF_COLOR
        self.lbl_caps.config(text=caps_text, bg=caps_bg)

        if self.debug:
            print(f"[{time.strftime('%H:%M:%S')}] {name} 中英={zh_text} "
                  f"Caps={'大写' if caps else '小写'} clsid={info['raw_clsid']} "
                  f"hkl={info['hkl']:#x}")

    # ---------- 拖动 ----------
    def _on_drag_start(self, event):
        self._drag_x = event.x
        self._drag_y = event.y

    def _on_drag_move(self, event):
        x = self.root.winfo_x() + event.x - self._drag_x
        y = self.root.winfo_y() + event.y - self._drag_y
        self.root.geometry(f"+{x}+{y}")

    def _on_drag_end(self, event):
        self._save_config()

    # ---------- 右键菜单 ----------
    def _on_menu(self, event):
        menu = tk.Menu(self.root, tearoff=0)
        menu.add_checkbutton(label="开机自启", variable=self._auto_start_var,
                             command=self._toggle_auto_start)
        menu.add_separator()
        menu.add_command(label="退出", command=self._quit)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _toggle_auto_start(self):
        on = self._auto_start_var.get()
        ok = _set_auto_start(on)
        if self.debug:
            print(f"[autostart] on={on} ok={ok} now={_is_auto_start_on()}")
        if not ok:
            self._auto_start_var.set(_is_auto_start_on())   # 写入失败则回滚勾选
        self._save_config()

    def _quit(self):
        self._save_config()
        self.root.destroy()

    # ---------- 配置持久化（位置 + 开机自启） ----------
    def _load_config(self):
        cfg = {}
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                cfg = json.load(f)
        except Exception:
            pass
        # 恢复窗口位置
        try:
            x, y = int(cfg["x"]), int(cfg["y"])
            sw = self.root.winfo_screenwidth()
            sh = self.root.winfo_screenheight()
            if 0 <= x < sw - 10 and 0 <= y < sh - 10:
                self.root.geometry(f"+{x}+{y}")
                return
        except Exception:
            pass
        # 默认右上角
        self.root.update_idletasks()
        w, h = self.root.winfo_width(), self.root.winfo_height()
        sw = self.root.winfo_screenwidth()
        self.root.geometry(f"+{sw - w - 40}+40")

    def _save_config(self):
        try:
            cfg = {
                "x": self.root.winfo_x(),
                "y": self.root.winfo_y(),
                "auto_start": _is_auto_start_on(),
            }
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False)
        except Exception:
            pass

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    app = ImeStatusApp()
    app.run()
