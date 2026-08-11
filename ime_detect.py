# -*- coding: utf-8 -*-
"""输入法状态检测核心模块（Windows）

提供跨进程读取"前台窗口当前输入法状态"的能力：
  1. 输入法名称（搜狗拼音 / 微软拼音 / 微软五笔 / 英文键盘）
     - 通过 TSF `ITfInputProcessorProfileMgr::GetActiveProfile` 获取活跃 TIP 的 CLSID，
       再映射到名称（已知映射 + 注册表兜底）。
  2. 中/英文转换状态
     - 通过 `ImmGetDefaultIMEWnd` + `WM_IME_CONTROL/IMC_GETCONVERSIONMODE` 读取
       （该路径走 MSCTF 的 IMM32<->TSF 兼容层，对搜狗/微软拼音等 TSF3 输入法有效）。
  3. 大小写状态
     - `GetKeyState(VK_CAPITAL)`。
  4. 键盘语言
     - `GetKeyboardLayout` 的低 16 位（0x0409=英文，0x0804=中文）。
"""
import ctypes
import time
import winreg
from ctypes import wintypes, Structure, POINTER, byref, c_void_p, c_ulong, c_ushort, c_size_t

# ---------- 常量 ----------
VK_CAPITAL = 0x14
WM_IME_CONTROL = 0x0283
IMC_GETOPENSTATUS = 0x0005
IMC_GETCONVERSIONMODE = 0x0001
SMTO_ABORTIFHUNG = 0x0002
IMC_CMODE_NATIVE = 0x0001  # 中文模式
LANG_ENGLISH = 0x0409
LANG_CHINESE = 0x0804

# ---------- TSF GUID ----------
CLSID_TF_InputProcessorProfiles = (0x33C53A50, 0xF456, 0x4884, 0xB0, 0x49, 0x85, 0xFD, 0x64, 0x3E, 0xCF, 0xED)
IID_ITfInputProcessorProfiles = (0x1F02B6C5, 0x7842, 0x4EE6, 0x8A, 0x0B, 0x9A, 0x24, 0x18, 0x3A, 0x95, 0xCA)
IID_ITfInputProcessorProfileMgr = (0x71C6E74C, 0x0F28, 0x11D8, 0xA8, 0x2A, 0x00, 0x06, 0x5B, 0x84, 0x43, 0x5C)
GUID_TFCAT_TIP_KEYBOARD = (0x34745C63, 0xB2F0, 0x4784, 0x8B, 0x67, 0x5E, 0x12, 0xC8, 0x70, 0x1A, 0x31)

# 已知 TIP CLSID -> 名称（含花括号便于直接匹配 str(GUID)）
KNOWN_TIPS = {
    "{E7EA138E-69F8-11D7-A6EA-00065B844310}": "搜狗拼音",
    "{81D4E9C9-1D3B-41BC-9E6C-4B40BF79E35E}": "微软拼音",
    "{6A498709-E00B-4C45-A018-8F9E4081AE40}": "微软五笔",
    "{03B5835F-F03C-411B-9CE2-AA23E1171E36}": "微软日语",
    "{A028AE76-01B1-46C2-99C4-ACD9858AE02F}": "微软韩语",
}

# ---------- Win32 句柄 ----------
_ole32 = ctypes.WinDLL("ole32", use_last_error=True)
_user32 = ctypes.WinDLL("user32", use_last_error=True)
_imm32 = ctypes.WinDLL("imm32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


class GUID(Structure):
    _fields_ = [("Data1", c_ulong), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD), ("Data4", wintypes.BYTE * 8)]

    def __str__(self):
        d4 = "".join(f"{b:02X}" for b in self.Data4)
        return f"{{{self.Data1:08X}-{self.Data2:04X}-{self.Data3:04X}-{d4[:4]}-{d4[4:]}}}"


class RECT(Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class GUITHREADINFO(Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("hwndActive", wintypes.HWND), ("hwndFocus", wintypes.HWND),
                ("hwndCapture", wintypes.HWND), ("hwndMenuOwner", wintypes.HWND),
                ("hwndMoveSize", wintypes.HWND), ("hwndCaret", wintypes.HWND),
                ("rcCaret", RECT)]


_CoInitializeEx = _ole32.CoInitializeEx
_CoInitializeEx.argtypes = [c_void_p, c_ulong]
_CoInitializeEx.restype = ctypes.HRESULT
_CoCreateInstance = _ole32.CoCreateInstance
_CoCreateInstance.argtypes = [POINTER(GUID), c_void_p, c_ulong, POINTER(GUID), POINTER(c_void_p)]
_CoCreateInstance.restype = ctypes.HRESULT
_user32.GetForegroundWindow.restype = wintypes.HWND
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, POINTER(wintypes.DWORD)]
_user32.GetWindowThreadProcessId.restype = wintypes.DWORD
_user32.GetKeyboardLayout.argtypes = [wintypes.DWORD]
_user32.GetKeyboardLayout.restype = c_void_p
_user32.GetKeyState.argtypes = [ctypes.c_int]
_user32.GetKeyState.restype = ctypes.c_short
_user32.GetGUIThreadInfo.argtypes = [wintypes.DWORD, POINTER(GUITHREADINFO)]
_user32.GetGUIThreadInfo.restype = wintypes.BOOL
_user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
_user32.AttachThreadInput.restype = wintypes.BOOL
_kernel32.GetCurrentThreadId.restype = wintypes.DWORD
_imm32.ImmGetDefaultIMEWnd.argtypes = [wintypes.HWND]
_imm32.ImmGetDefaultIMEWnd.restype = wintypes.HWND
_user32.SendMessageTimeoutW.argtypes = [wintypes.HWND, wintypes.UINT, c_size_t, c_size_t,
                                        wintypes.UINT, wintypes.UINT, POINTER(c_size_t)]
_user32.SendMessageTimeoutW.restype = ctypes.c_ssize_t

_COM_INITED = False


def _ensure_com():
    global _COM_INITED
    if not _COM_INITED:
        _CoInitializeEx(None, 0x2)  # COINIT_APARTMENTTHREADED
        _COM_INITED = True


def _make_guid(t):
    g = GUID()
    g.Data1 = t[0]; g.Data2 = t[1]; g.Data3 = t[2]
    for i, b in enumerate(t[3:]):
        g.Data4[i] = b
    return g


class TF_INPUTPROCESSORPROFILE(Structure):
    _fields_ = [("dwProfileType", c_ulong), ("langid", c_ushort),
                ("clsid", GUID), ("guidProfile", GUID), ("catid", GUID),
                ("hklSubstitute", c_void_p), ("dwCaps", c_ulong), ("hkl", c_void_p), ("dwFlags", c_ulong)]


def _vtbl(p):
    """返回对象的函数表（vtable 槽位数组）"""
    obj = ctypes.cast(p, POINTER(c_void_p))
    return ctypes.cast(c_void_p(int(obj[0])), POINTER(c_void_p))


def tsf_active_profile():
    """获取当前活跃的 TSF 键盘输入法 profile。

    返回 (clsid_str, langid, dwProfileType) 或 None（无活跃输入法 / 失败）。
    dwProfileType: 1 = TF_PROFILETYPE_INPUTPROCESSOR（有输入法）
    """
    _ensure_com()
    p_prof = c_void_p()
    hr = _CoCreateInstance(byref(_make_guid(CLSID_TF_InputProcessorProfiles)), None, 0x1,
                           byref(_make_guid(IID_ITfInputProcessorProfiles)), byref(p_prof))
    if hr != 0 or not p_prof:
        return None
    # QueryInterface -> ITfInputProcessorProfileMgr
    f0 = _vtbl(p_prof)
    p_mgr = c_void_p()
    qi = ctypes.WINFUNCTYPE(ctypes.HRESULT, c_void_p, POINTER(GUID), POINTER(c_void_p))(f0[0])
    hr = qi(p_prof, byref(_make_guid(IID_ITfInputProcessorProfileMgr)), byref(p_mgr))
    if hr != 0 or not p_mgr:
        return None
    f = _vtbl(p_mgr)
    prof = TF_INPUTPROCESSORPROFILE()
    get_active = ctypes.WINFUNCTYPE(ctypes.HRESULT, c_void_p, POINTER(GUID),
                                    POINTER(TF_INPUTPROCESSORPROFILE))(f[10])
    hr = get_active(p_mgr, byref(_make_guid(GUID_TFCAT_TIP_KEYBOARD)), byref(prof))
    if hr != 0:
        return None
    clsid = str(prof.clsid)
    if clsid == "{00000000-0000-0000-0000-000000000000}":
        return None
    return clsid, prof.langid, prof.dwProfileType


def _tip_description_from_registry(clsid):
    """在 CTF TIP 注册表树中查找该 CLSID 的描述文本（兜底，用于识别未知版本搜狗等）"""
    tip_key = r"SOFTWARE\Microsoft\CTF\TIP"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, tip_key) as k:
            i = 0
            while True:
                try:
                    key = winreg.EnumKey(k, i)
                    i += 1
                except OSError:
                    break
                if key.strip("{}").upper() != clsid.strip("{}").upper():
                    continue
                try:
                    with winreg.OpenKey(k, key) as kk:
                        j = 0
                        while True:
                            try:
                                sub = winreg.EnumKey(kk, j)
                                j += 1
                            except OSError:
                                break
                            if not sub.lower().startswith("languageprofile"):
                                continue
                            try:
                                with winreg.OpenKey(kk, sub) as k_lp:
                                    m = 0
                                    while True:
                                        try:
                                            langid = winreg.EnumKey(k_lp, m)
                                            m += 1
                                        except OSError:
                                            break
                                        try:
                                            with winreg.OpenKey(k_lp, langid) as k_lang:
                                                n = 0
                                                while True:
                                                    try:
                                                        prof = winreg.EnumKey(k_lang, n)
                                                        n += 1
                                                    except OSError:
                                                        break
                                                    try:
                                                        with winreg.OpenKey(k_lang, prof) as k_prof:
                                                            desc = winreg.QueryValueEx(k_prof, "Description")[0]
                                                            if desc:
                                                                return desc
                                                    except OSError:
                                                        pass
                                        except OSError:
                                            pass
                            except OSError:
                                pass
                except OSError:
                    pass
    except OSError:
        pass
    return None


def ime_display_name(clsid):
    """把 TIP clsid 映射为友好的显示名"""
    if not clsid:
        return None
    name = KNOWN_TIPS.get(clsid.upper())
    if name:
        return name
    desc = _tip_description_from_registry(clsid)
    if desc:
        # 从描述文本里提取关键词
        for kw, nm in [("搜狗", "搜狗"), ("五笔", "微软五笔"), ("拼音", "拼音输入法"),
                       ("Bopomofo", "注音"), ("日", "日语输入法"), ("韩", "韩语输入法")]:
            if kw in desc:
                return nm
        return desc
    return "输入法"


def foreground_hwnd(exclude=None):
    """返回前台窗口句柄（可排除自身窗口）"""
    hwnd = _user32.GetForegroundWindow()
    if exclude and hwnd == exclude:
        return 0
    return hwnd


def focused_hwnd(exclude=None):
    """返回前台线程中实际获得焦点的窗口句柄（优先，更贴近输入状态）"""
    fg = _user32.GetForegroundWindow()
    if not fg:
        return 0
    tid = _user32.GetWindowThreadProcessId(fg, None)
    gui = GUITHREADINFO()
    gui.cbSize = ctypes.sizeof(GUITHREADINFO)
    if _user32.GetGUIThreadInfo(tid, byref(gui)) and gui.hwndFocus:
        hwnd = gui.hwndFocus
    else:
        hwnd = fg
    if exclude and hwnd == exclude:
        return 0
    return hwnd


def _attach_foreground(fg_hwnd):
    """把本线程挂到前台窗口线程的输入队列，返回 (attached, fg_tid)。
    挂接后 GetActiveProfile / GetKeyboardLayout(0) 可反映该窗口的输入法状态。
    """
    if not fg_hwnd:
        return False, 0
    fg_tid = _user32.GetWindowThreadProcessId(fg_hwnd, None)
    my_tid = _kernel32.GetCurrentThreadId()
    if fg_tid == my_tid:
        return True, fg_tid  # 自身线程无需挂接
    try:
        ok = bool(_user32.AttachThreadInput(my_tid, fg_tid, True))
        return ok, fg_tid
    except Exception:
        return False, fg_tid


def _detach_foreground(fg_tid):
    my_tid = _kernel32.GetCurrentThreadId()
    if fg_tid and fg_tid != my_tid:
        try:
            _user32.AttachThreadInput(my_tid, fg_tid, False)
        except Exception:
            pass


def keyboard_language(hkl):
    """返回 (语言码, 说明)"""
    lid = 0xFFFF & (hkl >> 16)
    if lid == LANG_ENGLISH:
        return LANG_ENGLISH, "英文"
    if lid == LANG_CHINESE:
        return LANG_CHINESE, "中文"
    return lid, f"其他({lid:#x})"


def ime_conversion_mode(hwnd):
    """通过 WM_IME_CONTROL 读取指定窗口的输入法中/英状态。
    返回 1=中文, 0=英文, None=无输入法窗口。
    """
    if not hwnd:
        return None
    ime_wnd = _imm32.ImmGetDefaultIMEWnd(hwnd)
    if not ime_wnd:
        return None
    result = c_size_t(0)
    ok = _user32.SendMessageTimeoutW(ime_wnd, WM_IME_CONTROL, IMC_GETCONVERSIONMODE, 0,
                                     SMTO_ABORTIFHUNG, 300, byref(result))
    if not ok:
        return None
    return result.value


def ime_opened(hwnd):
    if not hwnd:
        return None
    ime_wnd = _imm32.ImmGetDefaultIMEWnd(hwnd)
    if not ime_wnd:
        return None
    result = c_size_t(0)
    ok = _user32.SendMessageTimeoutW(ime_wnd, WM_IME_CONTROL, IMC_GETOPENSTATUS, 0,
                                     SMTO_ABORTIFHUNG, 300, byref(result))
    if not ok:
        return None
    return bool(result.value)


def caps_lock_state():
    """返回 True=大写锁定"""
    return bool(_user32.GetKeyState(VK_CAPITAL) & 1)


def get_ime_info(exclude_hwnd=None):
    """汇总返回当前输入法状态字典。

    返回字段:
      ime_name  : 输入法名称（搜狗拼音/微软拼音/微软五笔/英文键盘/中文键盘/其他）
      is_zh     : 语言是否中文
      zh        : 中/英状态, 1=中 0=英 None=未知
      ime_open  : 输入法是否打开 (True/False/None)
      caps      : 大小写锁定 (bool)
      hkl       : 键盘布局值
      raw_clsid : 活跃 TIP CLSID（调试用）
    """
    hwnd = focused_hwnd(exclude_hwnd)
    tid = _user32.GetWindowThreadProcessId(hwnd, None)
    hkl = _user32.GetKeyboardLayout(tid)
    lang_id, lang_name = keyboard_language(hkl)

    # 1) 输入法身份：挂到前台线程后读 TSF 活跃 profile（能区分搜狗/微软拼音）
    raw_clsid = None
    attached, fg_tid = _attach_foreground(hwnd)
    try:
        profile = tsf_active_profile()
        if profile:
            clsid, langid, ptype = profile
            if ptype == 1 and langid == 0x0804:
                raw_clsid = clsid
                ime_name = ime_display_name(clsid)
            else:
                ime_name = lang_name
        else:
            if lang_id == LANG_ENGLISH:
                ime_name = "英文键盘"
            elif lang_id == LANG_CHINESE:
                ime_name = "中文键盘"
            else:
                ime_name = lang_name
    finally:
        _detach_foreground(fg_tid)

    # 2) 中/英 + 打开状态
    mode = ime_conversion_mode(hwnd)
    if mode is not None:
        zh = 1 if (mode & IMC_CMODE_NATIVE) else 0
    else:
        zh = None
    opened = ime_opened(hwnd)

    return {
        "ime_name": ime_name,
        "lang_id": lang_id,
        "zh": zh,
        "ime_open": opened,
        "caps": caps_lock_state(),
        "hkl": hkl,
        "raw_clsid": raw_clsid,
        "foreground": hwnd,
        "attached": attached,
    }


if __name__ == "__main__":
    # 自测：采样几秒打印结果
    print("采样 5 秒：")
    for _ in range(5):
        info = get_ime_info()
        zh_s = {1: "中", 0: "英", None: "?"}[info["zh"]]
        caps_s = "大写" if info["caps"] else "小写"
        print(f"输入法={info['ime_name']}  中英={zh_s}  Caps={caps_s}  "
              f"clsid={info['raw_clsid']}  hkl={info['hkl']:#x}")
        time.sleep(1.0)
