"""增强目标窗口探针：验证 WM_IME_CONTROL 中英判定 + IME窗口归属进程(区分搜狗/微软)
用法: probe_target.py "记事本"
在目标窗口内依次切换: 搜狗-中/英、微软拼音-中/英、英文键盘、Caps
"""
import ctypes
import sys
import time
import winreg
import subprocess
from ctypes import wintypes, POINTER, byref, c_void_p, c_size_t

user32 = ctypes.WinDLL("user32", use_last_error=True)
imm32 = ctypes.WinDLL("imm32", use_last_error=True)

VK_CAPITAL = 0x14
WM_IME_CONTROL = 0x0283
IMC_GETOPENSTATUS = 0x0005
IMC_GETCONVERSIONMODE = 0x0001
SMTO_ABORTIFHUNG = 0x0002

EnumWindows = user32.EnumWindows
EnumWindows.argtypes = [c_void_p, c_void_p]
EnumWindows.restype = ctypes.c_bool
GetWindowTextW = user32.GetWindowTextW
GetWindowTextW.argtypes = [wintypes.HWND, ctypes.c_wchar_p, ctypes.c_int]
IsWindowVisible = user32.IsWindowVisible
IsWindowVisible.argtypes = [wintypes.HWND]
IsWindowVisible.restype = ctypes.c_bool
GetClassNameW = user32.GetClassNameW
GetClassNameW.argtypes = [wintypes.HWND, ctypes.c_wchar_p, ctypes.c_int]

imm32.ImmGetDefaultIMEWnd.argtypes = [wintypes.HWND]
imm32.ImmGetDefaultIMEWnd.restype = wintypes.HWND

user32.SendMessageTimeoutW.argtypes = [wintypes.HWND, wintypes.UINT, c_size_t, c_size_t,
                                       wintypes.UINT, wintypes.UINT, POINTER(c_size_t)]
user32.SendMessageTimeoutW.restype = ctypes.c_ssize_t


def find_window_by_title(sub):
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, lparam):
        if not IsWindowVisible(hwnd):
            return True
        buf = ctypes.create_unicode_buffer(512)
        GetWindowTextW(hwnd, buf, 512)
        if sub.lower() in buf.value.lower():
            found.append((hwnd, buf.value))
        return True

    EnumWindows(cb, 0)
    return found


def layout_name(hkl):
    lid = f"{0xFFFF & (hkl >> 16):08X}"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            rf"SYSTEM\CurrentControlSet\Control\Keyboard Layouts\{lid}") as k:
            return winreg.QueryValueEx(k, "Layout Text")[0]
    except OSError:
        return "?"


def proc_name_of(hwnd):
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, byref(pid))
    try:
        out = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command",
             f"(Get-Process -Id {pid.value} -ErrorAction SilentlyContinue).ProcessName"],
            text=True, timeout=5).strip()
        return out or f"pid{pid.value}"
    except Exception:
        return f"pid{pid.value}"


def probe(hwnd, title):
    tid = user32.GetWindowThreadProcessId(hwnd, None)
    hkl = user32.GetKeyboardLayout(tid)

    ime_wnd = imm32.ImmGetDefaultIMEWnd(hwnd)
    cls_buf = ctypes.create_unicode_buffer(64)
    if ime_wnd:
        GetClassNameW(ime_wnd, cls_buf, 64)
        ime_proc = proc_name_of(ime_wnd)
    else:
        cls_buf.value, ime_proc = "", "-"
    result = c_size_t(0)
    opened = None
    if ime_wnd:
        if user32.SendMessageTimeoutW(ime_wnd, WM_IME_CONTROL, IMC_GETOPENSTATUS, 0,
                                      SMTO_ABORTIFHUNG, 300, byref(result)):
            opened = result.value
    mode = None
    if ime_wnd:
        result = c_size_t(0)
        if user32.SendMessageTimeoutW(ime_wnd, WM_IME_CONTROL, IMC_GETCONVERSIONMODE, 0,
                                      SMTO_ABORTIFHUNG, 300, byref(result)):
            mode = result.value
    msg_zh = "中" if (mode is not None and mode & 1) else ("英" if mode is not None else "?")

    dw_conv = wintypes.DWORD(); dw_sent = wintypes.DWORD()
    ok_imm = imm32.ImmGetConversionStatus(wintypes.HKL(hkl), byref(dw_conv), byref(dw_sent))
    imm_zh = "中" if (ok_imm and dw_conv.value & 1) else ("英" if ok_imm else "?")

    caps = bool(user32.GetKeyState(VK_CAPITAL) & 1)
    print(f"[{time.strftime('%H:%M:%S')}] 窗口={title[:20]!r} HKL={hkl:#010x}({layout_name(hkl)}) "
          f"| IME窗={ime_wnd:#x} class={cls_buf.value!r} 归属进程={ime_proc} "
          f"| 消息中英={msg_zh}(open={opened},mode={mode}) "
          f"| IMM中英={imm_zh}(ok={ok_imm}) | Caps={'大写' if caps else '小写'}")


if __name__ == "__main__":
    sub = sys.argv[1] if len(sys.argv) > 1 else "记事本"
    wins = find_window_by_title(sub)
    if not wins:
        print(f"未找到标题包含 {sub!r} 的可见窗口")
        raise SystemExit
    hwnd, t = wins[0]
    print(f"找到窗口: {t!r}  hwnd={hwnd:#x}")
    print("连续采样 35 秒，请在该窗口内依次切换：搜狗-中/英、微软拼音-中/英、英文键盘、并开关 CapsLock")
    end = time.time() + 35
    while time.time() < end:
        try:
            probe(hwnd, t)
        except Exception as e:
            print("异常:", type(e).__name__, e)
        time.sleep(1.0)
