#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
不播放系统提示音的弹窗和托盘通知。

- 弹窗：Qt 会给带"信息/警告/错误"图标的 QMessageBox 播放对应的系统提示音。
  这里改用图片方式设置同样的图标，外观不变但没有声音（QMessageBox.question 本来就没有声音）。
- 托盘通知：Qt 的 showMessage 没有静音选项，这里直接调用系统接口并加上"无声"标志。
"""

import ctypes
import os
from ctypes import wintypes

from PySide6.QtWidgets import QMessageBox, QStyle

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_shell32 = ctypes.WinDLL("shell32", use_last_error=True)


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uTimeout", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", ctypes.c_byte * 16),
        ("hBalloonIcon", wintypes.HICON),
    ]


WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
_user32.EnumWindows.argtypes = (WNDENUMPROC, wintypes.LPARAM)
_user32.EnumWindows.restype = wintypes.BOOL
_user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
_user32.GetWindowThreadProcessId.restype = wintypes.DWORD
_user32.GetClassNameW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
_user32.GetClassNameW.restype = ctypes.c_int
_shell32.Shell_NotifyIconW.argtypes = (wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW))
_shell32.Shell_NotifyIconW.restype = wintypes.BOOL

NIM_MODIFY = 0x00000001
NIF_INFO = 0x00000010
NIIF_INFO = 0x00000001
NIIF_NOSOUND = 0x00000010
# Qt 托盘图标所属的隐藏窗口类名带有版本前缀（如 "Qt6101TrayIconMessageWindowClass"），图标编号固定为 0
_QT_TRAY_WINDOW_CLASS = "TrayIconMessageWindowClass"
_QT_TRAY_ICON_ID = 0


def _show_message(parent, icon, title, text):
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setText(text)
    style = box.style()
    size = style.pixelMetric(QStyle.PixelMetric.PM_MessageBoxIconSize, None, box)
    box.setIconPixmap(style.standardIcon(icon, None, box).pixmap(size, size))
    box.exec()


def information(parent, title, text):
    _show_message(parent, QStyle.StandardPixmap.SP_MessageBoxInformation, title, text)


def warning(parent, title, text):
    _show_message(parent, QStyle.StandardPixmap.SP_MessageBoxWarning, title, text)


def critical(parent, title, text):
    _show_message(parent, QStyle.StandardPixmap.SP_MessageBoxCritical, title, text)


def _find_qt_tray_window():
    """查找本进程中 Qt 托盘图标所属的隐藏窗口，找不到返回 None。"""
    own_pid = os.getpid()
    found = []

    def visit(hwnd, _lparam):
        pid = wintypes.DWORD()
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value != own_pid:
            return True
        name = ctypes.create_unicode_buffer(256)
        _user32.GetClassNameW(hwnd, name, len(name))
        if name.value.endswith(_QT_TRAY_WINDOW_CLASS):
            found.append(hwnd)
            return False
        return True

    _user32.EnumWindows(WNDENUMPROC(visit), 0)
    return found[0] if found else None


def _show_silent_balloon(title, text):
    hwnd = _find_qt_tray_window()
    if hwnd is None:
        return False
    data = NOTIFYICONDATAW(cbSize=ctypes.sizeof(NOTIFYICONDATAW), hWnd=hwnd, uID=_QT_TRAY_ICON_ID,
                           uFlags=NIF_INFO, dwInfoFlags=NIIF_INFO | NIIF_NOSOUND)
    data.szInfoTitle = title[:63]
    data.szInfo = text[:255]
    return bool(_shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(data)))


def tray_message(tray_icon, title, text):
    """在托盘图标上显示无声通知；无声方式不可用时退回 Qt 的普通通知，保证用户能看到内容。"""
    if not _show_silent_balloon(title, text):
        print("Silent tray notification is not available, falling back to the default one.")
        tray_icon.showMessage(title, text)
