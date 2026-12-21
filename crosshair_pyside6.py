#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import sys
import os
import traceback
from datetime import datetime
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QIcon
from config_ui_pyside6 import ConfigUI, resource_path, APP_VERSION
from single_instance import acquire_single_instance, notify_existing_instance

LOG_MAX_BYTES = 1024 * 1024  # 日志超过 1MB 时轮转，只保留一份旧日志


def setup_log_file():
    """打包为无控制台程序（--windowed）后 sys.stdout / sys.stderr 为 None，
    所有 print 输出和异常堆栈都会直接丢失。此时把它们重定向到
    %APPDATA%\\CrosshairApp\\app.log，方便用户反馈问题时提供日志。
    从源码运行（有控制台）时保持原样输出到控制台。
    """
    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        log_dir = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "CrosshairApp")
        os.makedirs(log_dir, exist_ok=True)
        log_path = os.path.join(log_dir, "app.log")
        if os.path.exists(log_path) and os.path.getsize(log_path) > LOG_MAX_BYTES:
            os.replace(log_path, log_path + ".1")
        log_file = open(log_path, "a", encoding="utf-8", buffering=1)  # 行缓冲，崩溃前的日志也能写出
        sys.stdout = log_file
        sys.stderr = log_file
        print(f"\n===== {datetime.now():%Y-%m-%d %H:%M:%S} start v{APP_VERSION} =====")
    except Exception:
        # 日志不可用不应影响程序运行
        pass


def main():
    """主函数"""
    setup_log_file()

    # 单实例：程序已在运行时，通知已运行的实例显示设置窗口，本进程直接退出
    if not acquire_single_instance():
        print("Another instance is already running; asking it to show its window.")
        notify_existing_instance()
        sys.exit(0)

    try:
        # 创建应用程序
        app = QApplication(sys.argv)

        # 设置应用程序样式
        app.setStyle("Fusion")

        # 设置应用程序信息
        app.setApplicationName("小林の准星")
        app.setApplicationVersion(APP_VERSION)
        app.setOrganizationName("林晓CCC")

        # 设置应用程序图标（使用 FAV 中的高分辨率图标）
        icon_file = resource_path(os.path.join("FAV", "favicon_1024.png"))
        if os.path.exists(icon_file):
            app.setWindowIcon(QIcon(icon_file))

        # 创建主窗口；若启用了"打开时启动到托盘"，则不显示主窗口，直接进入系统托盘
        main_window = ConfigUI()
        if main_window.config.get("start_to_tray", False):
            main_window.show_tray_hint()
        else:
            main_window.show()

        # 运行应用程序
        sys.exit(app.exec())

    except Exception as e:
        print(f"程序运行出错：{str(e)}")
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
