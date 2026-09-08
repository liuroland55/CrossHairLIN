#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import sys
import os
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from config_ui_pyside6 import ConfigUI, resource_path


def main():
    """主函数"""
    try:
        # 创建应用程序
        app = QApplication(sys.argv)
        
        # 设置应用程序样式
        app.setStyle("Fusion")
        
        # 设置应用程序信息
        app.setApplicationName("小林の准星")
        app.setApplicationVersion("3.2.0")
        app.setOrganizationName("林晓CCC")

        # 设置应用程序图标（使用 FAV 中的高分辨率图标）
        icon_file = resource_path(os.path.join("FAV", "favicon_1024.png"))
        if os.path.exists(icon_file):
            app.setWindowIcon(QIcon(icon_file))
        
        # 启用高DPI支持（新版PySide6不需要这些设置）
        # app.setAttribute(Qt.AA_EnableHighDpiScaling)  # 已弃用
        # app.setAttribute(Qt.AA_UseHighDpiPixmaps)    # 已弃用
        
        # 创建主窗口；若启用了"打开时启动到托盘"，则不显示主窗口，直接进入系统托盘
        main_window = ConfigUI()
        if not main_window.config.get("start_to_tray", False):
            main_window.show()
        
        # 运行应用程序
        sys.exit(app.exec())
        
    except Exception as e:
        print(f"程序运行出错：{str(e)}")
        sys.exit(1)


if __name__ == "__main__":
    main()
