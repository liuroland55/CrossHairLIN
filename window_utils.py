#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Windows 窗口查询工具：前台窗口、所属程序、是否全屏、窗口层级、独占全屏检测。

只读取窗口的公开信息（句柄、位置、所属程序名），不注入、不读取其他进程的内存或画面。
"""

import ctypes
import os
from collections import namedtuple
from ctypes import wintypes

# 使用独立的 WinDLL 实例并声明完整原型：64 位系统上句柄是 64 位，
# 不声明时 ctypes 按 32 位 int 传参，例如 HWND_TOPMOST(-1) 会变成无效句柄。
_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_shell32 = ctypes.WinDLL("shell32", use_last_error=True)


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

_user32.GetForegroundWindow.argtypes = ()
_user32.GetForegroundWindow.restype = wintypes.HWND
_user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
_user32.GetWindowThreadProcessId.restype = wintypes.DWORD
_user32.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
_user32.GetWindowRect.restype = wintypes.BOOL
_user32.GetWindow.argtypes = (wintypes.HWND, wintypes.UINT)
_user32.GetWindow.restype = wintypes.HWND
_user32.MonitorFromWindow.argtypes = (wintypes.HWND, wintypes.DWORD)
_user32.MonitorFromWindow.restype = wintypes.HMONITOR
_user32.GetMonitorInfoW.argtypes = (wintypes.HMONITOR, ctypes.POINTER(MONITORINFO))
_user32.GetMonitorInfoW.restype = wintypes.BOOL
_user32.SetWindowPos.argtypes = (wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                 ctypes.c_int, ctypes.c_int, wintypes.UINT)
_user32.SetWindowPos.restype = wintypes.BOOL
_user32.EnumWindows.argtypes = (WNDENUMPROC, wintypes.LPARAM)
_user32.EnumWindows.restype = wintypes.BOOL
_user32.IsWindowVisible.argtypes = (wintypes.HWND,)
_user32.IsWindowVisible.restype = wintypes.BOOL
_user32.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
_user32.GetWindowTextW.restype = ctypes.c_int
_kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
_kernel32.CloseHandle.restype = wintypes.BOOL
_kernel32.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                 ctypes.POINTER(wintypes.DWORD))
_kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
_kernel32.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
_kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
_kernel32.Process32FirstW.argtypes = (wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W))
_kernel32.Process32FirstW.restype = wintypes.BOOL
_kernel32.Process32NextW.argtypes = (wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W))
_kernel32.Process32NextW.restype = wintypes.BOOL
_shell32.SHQueryUserNotificationState.argtypes = (ctypes.POINTER(ctypes.c_int),)
_shell32.SHQueryUserNotificationState.restype = ctypes.c_long  # HRESULT

HWND_TOPMOST = wintypes.HWND(-1)
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
GW_HWNDPREV = 3  # Z 序中位于指定窗口上方的窗口
MONITOR_DEFAULTTONEAREST = 2
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TH32CS_SNAPPROCESS = 0x00000002
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
QUNS_RUNNING_D3D_FULL_SCREEN = 3

FULLSCREEN_TOLERANCE_PX = 2  # 有些游戏的无边框窗口会比屏幕小/大 1 像素
MAX_Z_ORDER_STEPS = 1000  # 遍历期间窗口层级可能变化，设上限避免死循环

# exe: 小写的程序文件名（如 "cs2.exe"），无法获取时为空字符串
# monitor_pos: 窗口所在显示器左上角的物理坐标 (left, top)
ForegroundWindow = namedtuple("ForegroundWindow", "hwnd pid exe is_fullscreen monitor_pos")


def get_foreground_hwnd():
    """前台窗口句柄；没有前台窗口时返回 None。"""
    return _user32.GetForegroundWindow()


def window_process_id(hwnd):
    process_id = wintypes.DWORD()
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process_id))
    return process_id.value


def _monitor_rect(hwnd):
    """窗口所在显示器的物理像素矩形；失败返回 None。"""
    info = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
    monitor = _user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
    if not _user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
        return None
    return info.rcMonitor


def covers_monitor_of(hwnd, reference_hwnd):
    """hwnd 是否铺满 reference_hwnd 所在的显示器（允许 FULLSCREEN_TOLERANCE_PX 的误差）。"""
    rect = wintypes.RECT()
    screen = _monitor_rect(reference_hwnd)
    if screen is None or not _user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return False
    tolerance = FULLSCREEN_TOLERANCE_PX
    return (rect.left <= screen.left + tolerance and rect.top <= screen.top + tolerance and
            rect.right >= screen.right - tolerance and rect.bottom >= screen.bottom - tolerance)


def is_window_above(hwnd, reference_hwnd):
    """Z 序中 hwnd 是否位于 reference_hwnd 上方。"""
    current = _user32.GetWindow(reference_hwnd, GW_HWNDPREV)
    for _ in range(MAX_Z_ORDER_STEPS):
        if not current:
            return False
        if current == hwnd:
            return True
        current = _user32.GetWindow(current, GW_HWNDPREV)
    return False


def bring_to_top(hwnd):
    """把窗口提到最顶层，不移动、不改变大小、不抢焦点。成功返回 0，失败返回系统错误码。"""
    if _user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE):
        return 0
    return ctypes.get_last_error() or -1


def _process_name_from_snapshot(process_id):
    """从系统进程列表中查找程序名（不需要打开目标进程，受保护的进程也能查到）。"""
    snapshot = _kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snapshot or snapshot == INVALID_HANDLE_VALUE:
        return ""
    try:
        entry = PROCESSENTRY32W(dwSize=ctypes.sizeof(PROCESSENTRY32W))
        found = _kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while found:
            if entry.th32ProcessID == process_id:
                return entry.szExeFile
            found = _kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        _kernel32.CloseHandle(snapshot)
    return ""


def process_exe_name(process_id):
    """进程的程序文件名（小写，如 "cs2.exe"）；无法获取时返回空字符串。"""
    name = ""
    handle = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, process_id)
    if handle:
        try:
            buffer = ctypes.create_unicode_buffer(32768)
            size = wintypes.DWORD(len(buffer))
            if _kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
                name = os.path.basename(buffer.value)
        finally:
            _kernel32.CloseHandle(handle)
    return (name or _process_name_from_snapshot(process_id)).lower()


# 上一次查询的 (窗口句柄, 进程号) 与程序名：前台窗口没变时不必重复打开进程
_last_exe_key = None
_last_exe_name = ""


def get_foreground_window():
    """查询前台窗口，返回 ForegroundWindow；没有前台窗口时返回 None。"""
    global _last_exe_key, _last_exe_name
    hwnd = get_foreground_hwnd()
    if not hwnd:
        return None
    pid = window_process_id(hwnd)
    if (hwnd, pid) != _last_exe_key:
        _last_exe_key = (hwnd, pid)
        _last_exe_name = process_exe_name(pid) if pid else ""
    screen = _monitor_rect(hwnd)
    return ForegroundWindow(hwnd, pid, _last_exe_name, covers_monitor_of(hwnd, hwnd),
                            (screen.left, screen.top) if screen is not None else None)


def list_windowed_programs():
    """列出当前有可见窗口的程序：[(程序文件名, 窗口标题), ...]，按程序名排序，每个程序只列一次。"""
    programs = {}
    names = {}
    own_pid = os.getpid()

    def visit(hwnd, _lparam):
        if not _user32.IsWindowVisible(hwnd):
            return True
        title = ctypes.create_unicode_buffer(256)
        if not _user32.GetWindowTextW(hwnd, title, len(title)):
            return True
        pid = window_process_id(hwnd)
        if pid == own_pid:
            return True
        if pid not in names:
            names[pid] = process_exe_name(pid)
        if names[pid]:
            programs.setdefault(names[pid], title.value)
        return True

    _user32.EnumWindows(WNDENUMPROC(visit), 0)
    return sorted(programs.items())


def is_exclusive_fullscreen_active():
    """系统当前是否有程序以 Direct3D 独占全屏方式运行。"""
    state = ctypes.c_int()
    if _shell32.SHQueryUserNotificationState(ctypes.byref(state)) != 0:
        return False
    return state.value == QUNS_RUNNING_D3D_FULL_SCREEN
