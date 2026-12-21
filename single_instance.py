#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
单实例运行：用 Windows 命名互斥体检测程序是否已在运行。

重复启动时，第二个进程不再创建界面，而是广播一条注册消息通知已运行的实例显示设置窗口，然后退出。
（旧版本重复启动会出现两层准星、两个全局鼠标钩子，第二个实例的快捷键也会注册失败。）
"""

import ctypes
from ctypes import wintypes

# "Local\" 前缀：互斥体只在当前登录会话内生效，不同 Windows 用户各自可以运行一份
MUTEX_NAME = "Local\\CrosshairApp_SingleInstance"
# 通知已运行实例显示设置窗口的窗口消息名（两个进程用同一名字 RegisterWindowMessage 得到同一个消息号）
SHOW_WINDOW_MESSAGE_NAME = "CrosshairApp_ShowMainWindow"

ERROR_ALREADY_EXISTS = 183
HWND_BROADCAST = 0xFFFF
ASFW_ANY = 0xFFFFFFFF  # (DWORD)-1：允许任意进程把自己的窗口切到前台

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
_kernel32.CreateMutexW.restype = wintypes.HANDLE
_user32.RegisterWindowMessageW.argtypes = (wintypes.LPCWSTR,)
_user32.RegisterWindowMessageW.restype = wintypes.UINT
_user32.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
_user32.PostMessageW.restype = wintypes.BOOL
_user32.AllowSetForegroundWindow.argtypes = (wintypes.DWORD,)
_user32.AllowSetForegroundWindow.restype = wintypes.BOOL

# 互斥体句柄需要在进程整个生命周期内保持打开，进程退出时由系统自动释放
_mutex_handle = None


def acquire_single_instance(name=MUTEX_NAME):
    """尝试成为唯一实例。返回 True 表示本进程是第一个实例；False 表示已有实例在运行。

    创建互斥体失败（极少见）时按"第一个实例"处理，保证程序仍能正常启动。
    """
    global _mutex_handle
    handle = _kernel32.CreateMutexW(None, False, name)
    already_exists = ctypes.get_last_error() == ERROR_ALREADY_EXISTS
    if handle:
        _mutex_handle = handle
    return not already_exists


def show_window_message_id(message_name=SHOW_WINDOW_MESSAGE_NAME):
    """返回"显示设置窗口"通知对应的窗口消息号。"""
    return _user32.RegisterWindowMessageW(message_name)


def notify_existing_instance(message_name=SHOW_WINDOW_MESSAGE_NAME):
    """通知已运行的实例显示设置窗口。

    先调用 AllowSetForegroundWindow：Windows 只允许"当前前台进程"把窗口切到前台，
    刚被用户启动的本进程把这个权限转交给已运行的实例，它的设置窗口才能正常弹到最前面。
    """
    _user32.AllowSetForegroundWindow(ASFW_ANY)
    message = show_window_message_id(message_name)
    if message:
        _user32.PostMessageW(HWND_BROADCAST, message, 0, 0)
