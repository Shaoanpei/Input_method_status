# 输入法状态悬浮指示器 (IME Status Bar)

一个悬浮在屏幕最上层的迷你状态条，实时指示：

- **当前输入法**：搜狗拼音 / 微软拼音 / 微软五笔 / 英文键盘
- **中 / 英状态**
- **大小写状态（CapsLock）**

纯 Python 实现（tkinter + ctypes），**零第三方依赖**，仅支持 Windows。

---

## 功能

| 功能 | 说明 |
|------|------|
| 始终置顶 | 悬浮条永远在其他窗口之上 |
| 不抢焦点 | 不会抢占输入焦点、不出现在任务栏 / Alt+Tab |
| 可拖动 | 鼠标左键拖到任意位置，位置自动记忆 |
| 状态实时刷新 | 200ms 轮询，切换输入法 / 中英 / 大小写即时反映 |
| 右键菜单 | 勾选【开机自启】、退出 |
| 开机自启 | 可选的，通过 Windows 注册表 Run 键实现，免管理员权限 |
| 颜色区分 | 搜狗=橙色、微软拼音=蓝色、英文=灰色；中=蓝色、英=灰；大写=黄色 |

## 开机自启

右键悬浮条 → 勾选 / 取消【开机自启】即可。

- 实现方式：写入当前用户的注册表 `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`，无需管理员权限。
- 源码运行时写入 `pythonw.exe + 脚本路径`（不弹黑窗）；打包成 exe 后写入 exe 自身路径。
- 关闭自启即从注册表删除该项。
- 若移动了程序文件位置，需重新勾选一次以更新路径。

## 运行

```powershell
python ime_status.py          # 正常启动
python ime_status.py --debug  # 同时在控制台打印原始检测数据（排障用）
```

退出：右键悬浮条 → **退出**。

## 打包为 exe（可选）

本机已装 PyInstaller，一条命令即可打包：

```powershell
pyinstaller -F -w ime_status.py --noconfirm --clean
```

- `-F` 单文件
- `-w` 无控制台窗口
- 生成物：`dist\ime_status.exe`，双击即用，无需 Python 环境

## 文件说明

```
ime_status.py    # 悬浮窗界面（tkinter），主程序
ime_detect.py    # 输入法检测核心（ctypes 调 Win32/TSF），可独立复用
ime_status.json  # 自动生成的窗口位置记忆（首次运行后出现）
dev/             # 开发期诊断脚本（排查输入法检测用）
```

## 检测原理（技术说明）

跨进程读取"前台窗口当前输入法"是本项目最难的部分，最终方案经过实机验证：

1. **输入法身份（搜狗 vs 微软拼音）**
   用 `AttachThreadInput` 把本线程临时挂到前台焦点窗口的输入队列，
   再通过 TSF `ITfInputProcessorProfileMgr::GetActiveProfile` 读取该线程
   活跃输入法的 CLSID，映射为名称。
   （`GetActiveProfile` 本身只读调用线程状态，不挂线程会读到冻结值。）

2. **中 / 英状态**
   搜狗、微软拼音都是 TSF3 输入法，传统 `ImmGetConversionStatus` 对它们失效。
   改用 `ImmGetDefaultIMEWnd` + `SendMessageTimeout(WM_IME_CONTROL=0x283,
   IMC_GETCONVERSIONMODE=0x1)`，结果 `& 0x1` 即中文 / 英文。
   该路径走 MSCTF 的 IMM32↔TSF 兼容层，对搜狗 / 微软拼音均有效。

3. **大小写**：`GetKeyState(VK_CAPITAL)`。
4. **语言**：`GetKeyboardLayout` 低 16 位（0x0409=英文，0x0804=中文）。

## 已知限制

- 个别以管理员权限运行的窗口可能拒绝线程挂接，此时输入法名回退为按语言显示。
- 检测的是**前台焦点窗口**的输入法状态（与 Windows 任务栏指示器一致）。

## 常见问题

**Q：悬浮条显示"中文键盘"而不是具体输入法？**
A：说明该窗口线程暂时读不到活跃 TSF profile（如权限原因），属正常降级显示。

**Q：换了台电脑搜狗版本不同，名字还认得出来吗？**
A：内置了搜狗/微软拼音/五笔的 CLSID 映射，并支持从注册表自动识别未知版本。
