#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import sys
import copy
import json
import glob
import ctypes
from ctypes import wintypes
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QLabel, QPushButton, QComboBox, QSlider, QLineEdit,
    QFrame, QGroupBox, QFileDialog, QMessageBox, QInputDialog,
    QApplication, QDialog, QKeySequenceEdit, QSystemTrayIcon, QCheckBox,
    QScrollArea
)
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import (
    QFont, QColor, QKeySequence, QAction, QIcon, QPen, QPainter, QPixmap, QImage,
    QGuiApplication
)
import silent_ui
from theme import detect_system_theme, get_effective_theme, generate_qss
from background_dialog import BackgroundCropDialog
from single_instance import show_window_message_id
from share_code import ShareCodeError, decode_share_code, encode_share_code, find_share_code
from window_utils import get_foreground_window, is_exclusive_fullscreen_active

# Windows API constants
WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000  # 按住快捷键不放时不重复触发（否则准星会来回闪烁）

# 全局快捷键编号 → 配置字段
HOTKEY_TOGGLE = 1
HOTKEY_NEXT_PRESET = 2
HOTKEY_CONFIG_KEYS = {HOTKEY_TOGGLE: "hotkey", HOTKEY_NEXT_PRESET: "next_preset_hotkey"}

# 前台窗口检查间隔；离开游戏后连续这么多次检查都不在游戏中才算真正离开，
# 避免 Alt+Tab 切换界面、弹窗短暂抢占前台时来回切换预设
FOREGROUND_CHECK_INTERVAL_MS = 500
LEAVE_GAME_CHECKS = 2
# 桌面和任务栏属于 explorer.exe，桌面窗口同样铺满屏幕，不能当作全屏游戏
SHELL_PROGRAM = "explorer.exe"

# 准星所在显示器：主显示器 / 跟随游戏 / "screen:<显示器标识>"
MONITOR_PRIMARY = "primary"
MONITOR_FOLLOW = "follow"
MONITOR_SCREEN_PREFIX = "screen:"

# Qt 按键 → Windows 虚拟键码（字母、数字、F1-F24 在 _qt_key_to_vk 中按区间换算）
_QT_KEY_TO_VK = {
    int(Qt.Key.Key_Space): 0x20,
    int(Qt.Key.Key_Tab): 0x09,
    int(Qt.Key.Key_Return): 0x0D,
    int(Qt.Key.Key_Enter): 0x0D,
    int(Qt.Key.Key_Escape): 0x1B,
    int(Qt.Key.Key_Backspace): 0x08,
    int(Qt.Key.Key_Insert): 0x2D,
    int(Qt.Key.Key_Delete): 0x2E,
    int(Qt.Key.Key_Home): 0x24,
    int(Qt.Key.Key_End): 0x23,
    int(Qt.Key.Key_PageUp): 0x21,
    int(Qt.Key.Key_PageDown): 0x22,
    int(Qt.Key.Key_Left): 0x25,
    int(Qt.Key.Key_Up): 0x26,
    int(Qt.Key.Key_Right): 0x27,
    int(Qt.Key.Key_Down): 0x28,
    int(Qt.Key.Key_Pause): 0x13,
    int(Qt.Key.Key_ScrollLock): 0x91,
}


def _qt_key_to_vk(key):
    """把 Qt 按键码转换为 Windows 虚拟键码，不支持的按键返回 0。"""
    key = int(key)
    if int(Qt.Key.Key_A) <= key <= int(Qt.Key.Key_Z):
        return 0x41 + (key - int(Qt.Key.Key_A))
    if int(Qt.Key.Key_0) <= key <= int(Qt.Key.Key_9):
        return 0x30 + (key - int(Qt.Key.Key_0))
    if int(Qt.Key.Key_F1) <= key <= int(Qt.Key.Key_F24):
        return 0x70 + (key - int(Qt.Key.Key_F1))  # VK_F1 = 0x70 ... VK_F24 = 0x87
    return _QT_KEY_TO_VK.get(key, 0)

# 应用版本号（窗口标题等处统一引用）
APP_VERSION = "4.0.0"


def resource_path(relative_path):
    """解析资源文件的绝对路径。

    兼容两种运行方式：
    - 源码运行：以本文件所在目录为基准。
    - PyInstaller 打包（onefile）：以解包临时目录 sys._MEIPASS 为基准。
    """
    base_path = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base_path, relative_path)

# 控件不透明度默认值（配置键缺失或无效时回退）
DEFAULT_CONTROL_OPACITY = 1.0


def _clamp01(value: float) -> float:
    """将浮点值钳制到 [0.0, 1.0]：小于 0.0 映射为 0.0，大于 1.0 映射为 1.0，范围内保持不变。"""
    if value < 0.0:
        return 0.0
    if value > 1.0:
        return 1.0
    return value


def _sanitize_control_opacity(value) -> float:
    """校验并归一化控件不透明度配置值。

    对非数字（含 None、字符串、bool、NaN）或越界（<0.0 或 >1.0）的输入，
    丢弃并回退到默认值 1.0；对范围内的有效数字则原样返回其 float。
    """
    # 排除 bool（bool 是 int 的子类，不应被当作有效不透明度）
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return DEFAULT_CONTROL_OPACITY
    numeric = float(value)
    # 排除 NaN 与无穷
    if numeric != numeric or numeric in (float("inf"), float("-inf")):
        return DEFAULT_CONTROL_OPACITY
    # 越界值视为无效，回退默认
    if numeric < 0.0 or numeric > 1.0:
        return DEFAULT_CONTROL_OPACITY
    return numeric


def _is_valid_control_opacity(value) -> bool:
    """判断控件不透明度存储值是否为有效的范围内数字（非 bool/非数字/NaN/无穷/越界均为无效）。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    numeric = float(value)
    if numeric != numeric or numeric in (float("inf"), float("-inf")):
        return False
    return 0.0 <= numeric <= 1.0


# ---------------- 默认配置 ----------------

# 各下拉框的合法取值（顺序即下拉框显示顺序）；显示文本由语言字符串提供
SHAPE_VALUES = ["cross", "dot", "square", "circle",
                "hollow_cross", "hollow_square", "hollow_cross_dot", "custom_image"]
RIGHT_CLICK_MODE_VALUES = ["click", "hold_show", "hold_hide"]
# gamepad_ 前缀的项通过 XInput 轮询实现，其余项通过全局鼠标钩子实现
TRIGGER_BUTTON_VALUES = [
    "right", "mouse_x1", "mouse_x2",
    "gamepad_a", "gamepad_b", "gamepad_x", "gamepad_y",
    "gamepad_lb", "gamepad_rb", "gamepad_lt", "gamepad_rt",
    "gamepad_back", "gamepad_start", "gamepad_ls", "gamepad_rs",
    "gamepad_dpad_up", "gamepad_dpad_down", "gamepad_dpad_left", "gamepad_dpad_right",
]
THEME_VALUES = ["auto", "light", "dark", "custom"]

# 预设配置：随预设切换的内容（准星外观、位置、快捷键、按键触发方式），保存在 <预设名>.json
DEFAULT_PRESET_CONFIG = {
    "size": 20,
    "color": "#FF0000",
    "shape": "cross",
    "thickness": 2,
    "opacity": 0.8,
    "position": {"dx": 0, "dy": 0},  # 相对屏幕中心的偏移（逻辑像素）
    "hollow_gap": 0,
    "center_dot_size": 3,
    "hotkey": "",
    "right_click_shortcut": False,
    "right_click_mode": "click",
    "right_click_trigger": "right",
    "enable_border": False,
    "border_thickness": 1,
    "border_color": "#000000",
    "border_opacity": 1.0,
    "custom_image_path": "",
    "custom_image_scale": 1.0,
}

# 全局设置：与预设无关的程序行为和界面外观，保存在 app_state.json，切换/新建预设时保持不变
DEFAULT_GLOBAL_CONFIG = {
    "minimize_to_tray": False,
    "start_to_tray": False,
    "auto_topmost_on_fullscreen": False,
    "next_preset_hotkey": "",
    "monitor": MONITOR_PRIMARY,
    "game_profiles_enabled": False,
    "game_profiles": {},  # {程序文件名（小写）: 预设名}
    "game_only_show": False,
    "theme": "auto",
    "ui_bg_enabled": False,
    "ui_bg_image": "",
    "ui_bg_opacity": 0.15,
    "ui_control_opacity": 1.0,
}
GLOBAL_CONFIG_KEYS = tuple(DEFAULT_GLOBAL_CONFIG)
# 不写入预设文件的字段：全局设置 + 语言（语言同样属于应用级状态）
NON_PRESET_KEYS = frozenset(GLOBAL_CONFIG_KEYS) | {"language"}

APP_STATE_FILENAME = "app_state.json"
APP_STATE_PRESET_NAME = APP_STATE_FILENAME[:-5]

# 数值字段：(最小值, 最大值, 是否取整)，范围与界面上对应滑块一致
_NUMERIC_FIELDS = {
    "size": (1, 100, True),
    "thickness": (1.0, 20.0, False),
    "opacity": (0.1, 1.0, False),
    "hollow_gap": (0, 50, True),
    "center_dot_size": (1, 10, True),
    "border_thickness": (1, 10, True),
    "border_opacity": (0.0, 1.0, False),
    "custom_image_scale": (0.01, 3.0, False),
    "ui_bg_opacity": (0.0, 1.0, False),
}
_BOOL_FIELDS = ("right_click_shortcut", "enable_border", "minimize_to_tray",
                "start_to_tray", "auto_topmost_on_fullscreen", "ui_bg_enabled",
                "game_profiles_enabled", "game_only_show")
_STRING_FIELDS = ("hotkey", "next_preset_hotkey", "monitor", "custom_image_path", "ui_bg_image")
_COLOR_FIELDS = ("color", "border_color")
_ENUM_FIELDS = {
    "shape": SHAPE_VALUES,
    "right_click_mode": RIGHT_CLICK_MODE_VALUES,
    "right_click_trigger": TRIGGER_BUTTON_VALUES,
    "theme": THEME_VALUES,
}


def _default_value(key):
    """返回字段的默认值（深拷贝，避免共享可变对象）。"""
    if key in DEFAULT_PRESET_CONFIG:
        return copy.deepcopy(DEFAULT_PRESET_CONFIG[key])
    return copy.deepcopy(DEFAULT_GLOBAL_CONFIG.get(key))


def _coerce_number(value, default, minimum, maximum, integer=False):
    """把配置值转换为限定范围内的数字；无法转换（含 bool、None、NaN、无穷）时返回 default。"""
    if isinstance(value, bool):
        return default
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if number != number or number in (float("inf"), float("-inf")):
        return default
    number = max(minimum, min(maximum, number))
    return int(round(number)) if integer else number


def _primary_screen_size():
    """主屏幕尺寸（逻辑像素）；Qt 应用尚未创建或没有屏幕时返回 (None, None)。"""
    if QApplication.instance() is None:
        return None, None
    screen = QApplication.primaryScreen()
    if screen is None:
        return None, None
    size = screen.size()
    return size.width(), size.height()


def _normalize_position(position):
    """位置统一为相对屏幕中心的偏移 {"dx": 整数, "dy": 整数}（逻辑像素），格式不对时回退为居中。

    旧版本保存的是绝对坐标 {"x": 853 或 "center", "y": ...}，换了分辨率或缩放比例后准星会偏离中心，
    甚至跑到屏幕外。这里按当前主屏幕尺寸把旧格式换算为偏移量。
    """
    if not isinstance(position, dict):
        return {"dx": 0, "dy": 0}
    if "dx" in position or "dy" in position:
        return {
            "dx": _coerce_number(position.get("dx", 0), 0, -100000, 100000, integer=True),
            "dy": _coerce_number(position.get("dy", 0), 0, -100000, 100000, integer=True),
        }
    screen_w, screen_h = _primary_screen_size()
    result = {}
    for axis, key, screen_len in (("x", "dx", screen_w), ("y", "dy", screen_h)):
        value = position.get(axis, "center")
        number = None if value == "center" else _coerce_number(value, None, -100000, 100000, integer=True)
        result[key] = 0 if number is None or screen_len is None else number - screen_len // 2
    return result


def _normalize_game_profiles(profiles):
    """游戏关联统一为 {小写程序文件名: 合法预设名}，丢弃格式不对的项。"""
    if not isinstance(profiles, dict):
        return {}
    return {os.path.basename(exe).lower(): preset for exe, preset in profiles.items()
            if os.path.basename(exe) and is_valid_preset_name(preset)}


def screen_ids(screens):
    """为每个显示器生成稳定的标识（名称 + 序列号）；完全相同的多台显示器按位置编号区分。

    返回 [(标识, QScreen), ...]，按从左到右、从上到下排序。
    """
    result = []
    counts = {}
    for screen in sorted(screens, key=lambda s: (s.geometry().x(), s.geometry().y())):
        base = f"{screen.name()}|{screen.serialNumber()}"
        counts[base] = counts.get(base, 0) + 1
        result.append((base if counts[base] == 1 else f"{base}#{counts[base]}", screen))
    return result


def normalize_config(config):
    """就地修正配置中类型错误或越界的已知字段，并返回该配置。

    配置文件被手动改坏（如 "size": "abc"）时，原先会在启动构建界面或绘制准星时直接崩溃。
    ui_control_opacity 不在此处理：它有专门的校验逻辑，并会在界面上提示"无效值已重置"。
    """
    for key, (minimum, maximum, integer) in _NUMERIC_FIELDS.items():
        if key in config:
            config[key] = _coerce_number(config[key], _default_value(key), minimum, maximum, integer)
    for key in _BOOL_FIELDS:
        if key in config and not isinstance(config[key], bool):
            value = config[key]
            config[key] = bool(value) if isinstance(value, (int, float)) else _default_value(key)
    for key in _STRING_FIELDS:
        if key in config and not isinstance(config[key], str):
            config[key] = _default_value(key)
    for key in _COLOR_FIELDS:
        if key in config:
            value = config[key]
            if not isinstance(value, str) or not QColor(value).isValid():
                config[key] = _default_value(key)
    for key, allowed in _ENUM_FIELDS.items():
        if key in config and config[key] not in allowed:
            config[key] = _default_value(key)
    if "position" in config:
        config["position"] = _normalize_position(config["position"])
    if "game_profiles" in config:
        config["game_profiles"] = _normalize_game_profiles(config["game_profiles"])
    return config


_INVALID_FILENAME_CHARS = set('\\/:*?"<>|')
_WINDOWS_RESERVED_NAMES = ({"CON", "PRN", "AUX", "NUL"}
                           | {f"COM{i}" for i in range(1, 10)}
                           | {f"LPT{i}" for i in range(1, 10)})


def is_valid_preset_name(name):
    """预设名会直接用作文件名，因此需要校验。

    禁止：空名或首尾有空格、以 "." 结尾（含 "." 与 ".."）、文件名非法字符与控制字符、
    Windows 保留设备名（CON、NUL 等），以及与 app_state.json 冲突的 "app_state"。
    """
    if not isinstance(name, str) or not name or name != name.strip() or name.endswith("."):
        return False
    if any(c in _INVALID_FILENAME_CHARS or ord(c) < 32 for c in name):
        return False
    if name.split(".")[0].upper() in _WINDOWS_RESERVED_NAMES:
        return False
    return name.lower() != APP_STATE_PRESET_NAME


def _read_json_file(path):
    """读取 JSON 文件，内容必须是 JSON 对象（dict），否则抛出 ValueError。"""
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"{path} does not contain a JSON object")
    return data


def _write_json_atomic(path, data):
    """原子写入 JSON：先写入临时文件再替换目标文件，写到一半崩溃或断电也不会留下损坏的配置。"""
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp_path, path)


class ConfigUI(QMainWindow):
    def __init__(self):
        super().__init__()
        self.overlay_window = None
        self.is_shown = False
        
        # 语言配置
        self.language = "zh"
        self.strings = {
            "zh": {
                "title": "小林の准星",
                "author": "Bilibili：林晓CCC",
                "config_management": "配置管理",
                "preset_config": "预设配置:",
                "config_location": "设置配置文件位置:",
                "new_preset": "新建预设",
                "load_preset": "加载预设",
                "save_preset": "保存预设",
                "delete_preset": "删除预设",
                "open_folder": "打开文件夹",
                "show_crosshair": "显示准星",
                "hide_crosshair": "隐藏准星",
                "crosshair_settings": "准星设置",
                "shape": "形状:",
                "shape_cross": "十字",
                "shape_dot": "圆点",
                "shape_square": "方块",
                "shape_circle": "圆形",
                "shape_hollow_cross": "空心十字",
                "shape_hollow_square": "空心方块",
                "shape_hollow_cross_dot": "空心十字加点",
                "shape_custom_image": "自定义图片",
                "size": "大小:",
                "thickness": "粗细:",
                "opacity": "透明度:",
                "color": "颜色:",
                "choose_color": "选择颜色",
                "position": "位置:",
                "center": "居中",
                "drag_mode": "拖动模式",
                "normal_mode": "正常模式",
                "hollow_cross_settings": "空心十字设置:",
                "center_dot_size": "中心点大小:",
                "hollow_gap": "中心距离:",
                "save_current": "保存当前配置",
                "language": "语言:",
                "invalid_address": "地址无效！",
                "save_failed": "保存失败，已保留上次成功保存的值。",
                "control_opacity_reset": "控件不透明度存储值无效，已重置为默认。",
                "warning": "警告",
                "success": "成功",
                "error": "错误",
                "confirm": "确认",
                "preset_exists": "预设 '{name}' 已存在！",
                "preset_created": "预设 '{name}' 创建成功！",
                "select_preset": "请先选择一个预设！",
                "preset_loaded": "已加载预设：{name}",
                "config_saved": "配置已保存到：{path}",
                "cannot_delete_default": "默认配置不能删除！",
                "delete_confirm": "确定要删除预设 '{name}' 吗？",
                "preset_deleted": "预设已删除",
                "delete_failed": "删除失败：{error}",
                "cannot_open_folder": "无法打开文件夹：{error}",
                "new_preset_name": "请输入预设名称：",
                "program_error": "程序运行出错：{error}",
                "hotkey": "快捷键:",
                "hotkey_hint": "点击设置快捷键",
                "hotkey_undefined": "未设置",
                "clear_hotkey": "清除",
                "enable_border": "启用描边",
                "border_settings": "描边设置...",
                "border_thickness": "描边厚度",
                "border_color": "描边颜色",
                "border_opacity": "描边透明度",
                "custom_image": "自定义图片",
                "select_image": "选择图片",
                "image_path": "图片路径:",
                "image_scale": "图片缩放:",
                "no_image": "未选择图片",
                "right_click_toggle": "按键切换准星",
                "right_click_warning": "启用后所选按键将在全局范围内触发准星切换，请选择不常用的按键",
                "right_click_mode_click": "点击切换",
                "right_click_mode_hold_show": "按住显示",
                "right_click_mode_hold_hide": "按住隐藏",
                "trigger_button_right": "鼠标右键",
                "trigger_button_mouse_x1": "鼠标侧键1(后退)",
                "trigger_button_mouse_x2": "鼠标侧键2(前进)",
                "trigger_button_gamepad_a": "手柄 A",
                "trigger_button_gamepad_b": "手柄 B",
                "trigger_button_gamepad_x": "手柄 X",
                "trigger_button_gamepad_y": "手柄 Y",
                "trigger_button_gamepad_lb": "手柄 LB",
                "trigger_button_gamepad_rb": "手柄 RB",
                "trigger_button_gamepad_lt": "手柄 LT",
                "trigger_button_gamepad_rt": "手柄 RT",
                "trigger_button_gamepad_back": "手柄 Back",
                "trigger_button_gamepad_start": "手柄 Start",
                "trigger_button_gamepad_ls": "手柄 L3(左摇杆键)",
                "trigger_button_gamepad_rs": "手柄 R3(右摇杆键)",
                "trigger_button_gamepad_dpad_up": "手柄 方向键↑",
                "trigger_button_gamepad_dpad_down": "手柄 方向键↓",
                "trigger_button_gamepad_dpad_left": "手柄 方向键←",
                "trigger_button_gamepad_dpad_right": "手柄 方向键→",
                "minimize_to_tray": "关闭到系统托盘",
                "start_to_tray": "打开时启动到托盘",
                "info_text": "1. 选择预设并自定义参数\n2. 点击显示准星\n3. 记得保存！\n4. 目前暂不支持全屏游戏使用，建议使用无边框",
                "auto_topmost_on_fullscreen": "全屏时自动置顶",
                "auto_topmost_hint": "检测到游戏全屏窗口时自动重置准星到最顶层",
                "hotkey_dialog_label": "请按下快捷键组合:",
                "ok": "确定",
                "cancel": "取消",
                "show_crosshair_first": "请先显示准星！",
                "tray_title": "准星程序",
                "tray_minimized_msg": "程序已最小化到系统托盘",
                "tray_toggle": "切换准星",
                "tray_open_settings": "打开设置",
                "tray_quit": "退出",
                "tray_tooltip_show": "准星程序 - 准星显示",
                "tray_tooltip_hide": "准星程序 - 准星隐藏",
                                "drag_hint": "拖动模式 - 拖动准星到想要的位置",
                "theme": "主题:",
                "theme_auto": "自动",
                "theme_light": "浅色",
                "theme_dark": "深色",
                "theme_custom": "自定义",
                "ui_background": "界面背景",
                "select_bg_image": "选择背景图片",
                "clear_bg": "清除背景",
                "bg_opacity": "背景不透明度:",
                "control_opacity": "控件不透明度:",
                "browse": "浏览...",
                "select_config_dir": "选择配置文件夹",
                "invalid_preset_name": "预设名称无效：不能为空，不能包含 \\ / : * ? \" < > | 等字符，也不能使用系统保留名称。",
                "load_preset_failed": "加载预设失败：{error}",
                "hotkey_register_failed": "快捷键「{hotkey}」注册失败：可能已被其他程序占用，或暂不支持该按键。",
                "game_auto_switch": "按游戏自动切换预设",
                "game_auto_switch_hint": "关联的程序切到前台时自动使用对应的预设，离开后恢复原来的预设",
                "game_profiles_button": "关联游戏...",
                "game_profiles_title": "关联游戏",
                "game_profiles_hint": "程序切到前台时自动换成对应的预设，离开后恢复原来的预设。按程序文件名（如 cs2.exe）识别。",
                "game_program": "程序",
                "game_preset": "预设",
                "game_add_running": "从运行中的程序添加...",
                "game_add_file": "选择程序文件...",
                "game_remove": "移除",
                "game_pick_running": "选择程序:",
                "game_no_running": "没有找到可以添加的程序，请先启动游戏。",
                "game_only_show": "只在关联的游戏中显示准星",
                "game_only_show_hint": "切到其他程序时自动隐藏准星，“按键切换准星”也暂停响应；全局快捷键仍然可用",
                "exclusive_fullscreen_hint": "检测到「{exe}」可能使用了独占全屏。如果游戏里看不到准星，请在游戏的画面设置中改用无边框窗口模式。",
                "next_preset": "切换预设:",
                "next_preset_hint": "点击设置全局快捷键，按下后依次切换到下一个预设",
                "monitor": "显示器:",
                "monitor_hint": "准星显示在哪个显示器上。跟随游戏：自动移到全屏游戏或已关联游戏所在的显示器",
                "monitor_primary": "主显示器",
                "monitor_follow": "跟随游戏",
                "monitor_disconnected": "{name}（未连接）",
                "copy_share_code": "复制分享码",
                "import_share_code": "导入分享码",
                "share_code_copied": "分享码已复制到剪贴板：\n\n{code}\n\n只包含准星外观，不包含位置和快捷键。",
                "share_code_image": "自定义图片准星无法生成分享码。",
                "share_code_prompt": "请粘贴分享码：",
                "share_code_invalid": "分享码无效或不完整，请重新复制后再试。",
                "shared_preset_name": "分享预设",
            },
            "en": {
                "title": "Roland's Crosshair",
                "author": "Bilibili: 林晓CCC",
                "config_management": "Configuration Management",
                "preset_config": "Preset Config:",
                "config_location": "Set Config Location:",
                "new_preset": "New Preset",
                "load_preset": "Load Preset",
                "save_preset": "Save Preset",
                "delete_preset": "Delete Preset",
                "open_folder": "Open Folder",
                "show_crosshair": "Show Crosshair",
                "hide_crosshair": "Hide Crosshair",
                "crosshair_settings": "Crosshair Settings",
                "shape": "Shape:",
                "shape_cross": "Cross",
                "shape_dot": "Dot",
                "shape_square": "Square",
                "shape_circle": "Circle",
                "shape_hollow_cross": "Hollow Cross",
                "shape_hollow_square": "Hollow Square",
                "shape_hollow_cross_dot": "Hollow Cross with Dot",
                "shape_custom_image": "Custom Image",
                "size": "Size:",
                "thickness": "Thickness:",
                "opacity": "Opacity:",
                "color": "Color:",
                "choose_color": "Choose Color",
                "position": "Position:",
                "center": "Center",
                "drag_mode": "Drag Mode",
                "normal_mode": "Normal Mode",
                "hollow_cross_settings": "Hollow Cross Settings:",
                "center_dot_size": "Center Dot Size:",
                "hollow_gap": "Center Gap:",
                "save_current": "Save Current Config",
                "language": "Language:",
                "invalid_address": "Invalid Address!",
                "save_failed": "Save failed. The last successfully saved value has been kept.",
                "control_opacity_reset": "Invalid stored control opacity was reset to default.",
                "warning": "Warning",
                "success": "Success",
                "error": "Error",
                "confirm": "Confirm",
                "preset_exists": "Preset '{name}' already exists!",
                "preset_created": "Preset '{name}' created successfully!",
                "select_preset": "Please select a preset first!",
                "preset_loaded": "Preset loaded: {name}",
                "config_saved": "Configuration saved to: {path}",
                "cannot_delete_default": "Default configuration cannot be deleted!",
                "delete_confirm": "Are you sure you want to delete preset '{name}'?",
                "preset_deleted": "Preset deleted",
                "delete_failed": "Delete failed: {error}",
                "cannot_open_folder": "Cannot open folder: {error}",
                "new_preset_name": "Please enter preset name:",
                "program_error": "Program error: {error}",
                "hotkey": "Hotkey:",
                "hotkey_hint": "Click to set hotkey",
                "hotkey_undefined": "Not Set",
                "clear_hotkey": "Clear",
                "enable_border": "Enable Border",
                "border_settings": "Border Settings...",
                "border_thickness": "Border Thickness",
                "border_color": "Border Color",
                "border_opacity": "Border Opacity",
                "custom_image": "Custom Image",
                "select_image": "Select Image",
                "image_path": "Image Path:",
                "image_scale": "Image Scale:",
                "no_image": "No Image Selected",
                "right_click_toggle": "Button toggle crosshair",
                "right_click_warning": "The selected button will trigger the crosshair globally after enabling; pick one you don't use often",
                "right_click_mode_click": "Click to toggle",
                "right_click_mode_hold_show": "Hold to show",
                "right_click_mode_hold_hide": "Hold to hide",
                "trigger_button_right": "Right Click",
                "trigger_button_mouse_x1": "Mouse Side 1 (Back)",
                "trigger_button_mouse_x2": "Mouse Side 2 (Forward)",
                "trigger_button_gamepad_a": "Gamepad A",
                "trigger_button_gamepad_b": "Gamepad B",
                "trigger_button_gamepad_x": "Gamepad X",
                "trigger_button_gamepad_y": "Gamepad Y",
                "trigger_button_gamepad_lb": "Gamepad LB",
                "trigger_button_gamepad_rb": "Gamepad RB",
                "trigger_button_gamepad_lt": "Gamepad LT",
                "trigger_button_gamepad_rt": "Gamepad RT",
                "trigger_button_gamepad_back": "Gamepad Back",
                "trigger_button_gamepad_start": "Gamepad Start",
                "trigger_button_gamepad_ls": "Gamepad L3 (Left Stick)",
                "trigger_button_gamepad_rs": "Gamepad R3 (Right Stick)",
                "trigger_button_gamepad_dpad_up": "Gamepad D-Pad Up",
                "trigger_button_gamepad_dpad_down": "Gamepad D-Pad Down",
                "trigger_button_gamepad_dpad_left": "Gamepad D-Pad Left",
                "trigger_button_gamepad_dpad_right": "Gamepad D-Pad Right",
                "minimize_to_tray": "Minimize to system tray",
                "start_to_tray": "Start minimized to tray",
                "info_text": "1. Select preset and customize parameters\n2. Click Show Crosshair\n3. Remember to save!\n4. Not support fullscreen games currently, suggest using borderless window",
                "auto_topmost_on_fullscreen": "Auto topmost on fullscreen",
                "auto_topmost_hint": "Automatically bring crosshair to top when a fullscreen window is detected",
                "hotkey_dialog_label": "Press the key combination:",
                "ok": "OK",
                "cancel": "Cancel",
                "show_crosshair_first": "Please show the crosshair first!",
                "tray_title": "Crosshair",
                "tray_minimized_msg": "The app has been minimized to the system tray",
                "tray_toggle": "Toggle Crosshair",
                "tray_open_settings": "Open Settings",
                "tray_quit": "Quit",
                "tray_tooltip_show": "Crosshair - visible",
                "tray_tooltip_hide": "Crosshair - hidden",
                                "drag_hint": "Drag mode - drag the crosshair to the desired position",
                "theme": "Theme:",
                "theme_auto": "Auto",
                "theme_light": "Light",
                "theme_dark": "Dark",
                "theme_custom": "Custom",
                "ui_background": "UI Background",
                "select_bg_image": "Select Background Image",
                "clear_bg": "Clear Background",
                "bg_opacity": "Background Opacity:",
                "control_opacity": "Control Opacity:",
                "browse": "Browse...",
                "select_config_dir": "Select Config Folder",
                "invalid_preset_name": "Invalid preset name: it can't be empty, contain characters such as \\ / : * ? \" < > |, or use a reserved name.",
                "load_preset_failed": "Failed to load preset: {error}",
                "hotkey_register_failed": "Failed to register hotkey \"{hotkey}\": it may be in use by another program or not supported.",
                "game_auto_switch": "Auto-switch preset per game",
                "game_auto_switch_hint": "Use the linked preset while a linked program is in the foreground, and restore the previous one afterwards",
                "game_profiles_button": "Link Games...",
                "game_profiles_title": "Link Games",
                "game_profiles_hint": "While a program is in the foreground its preset is used automatically; the previous preset is restored afterwards. Programs are matched by file name (e.g. cs2.exe).",
                "game_program": "Program",
                "game_preset": "Preset",
                "game_add_running": "Add Running Program...",
                "game_add_file": "Choose File...",
                "game_remove": "Remove",
                "game_pick_running": "Choose a program:",
                "game_no_running": "No programs to add. Start the game first.",
                "game_only_show": "Only show the crosshair in linked games",
                "game_only_show_hint": "Hide the crosshair and pause the button toggle in other programs; global hotkeys still work",
                "exclusive_fullscreen_hint": "\"{exe}\" may be using exclusive fullscreen. If you can't see the crosshair in the game, switch its display mode to borderless windowed.",
                "next_preset": "Next Preset:",
                "next_preset_hint": "Click to set a global hotkey that switches to the next preset",
                "monitor": "Monitor:",
                "monitor_hint": "Which monitor shows the crosshair. Follow game: move to the monitor of the fullscreen or linked game",
                "monitor_primary": "Primary",
                "monitor_follow": "Follow Game",
                "monitor_disconnected": "{name} (disconnected)",
                "copy_share_code": "Copy Share Code",
                "import_share_code": "Import Share Code",
                "share_code_copied": "Share code copied to the clipboard:\n\n{code}\n\nIt contains the crosshair's look only, not its position or hotkeys.",
                "share_code_image": "Custom image crosshairs can't be turned into a share code.",
                "share_code_prompt": "Paste a share code:",
                "share_code_invalid": "The share code is invalid or incomplete. Please copy it again.",
                "shared_preset_name": "Shared Preset",
            }
        }
        
        # 应用级目录：固定在 APPDATA，存放 app_state.json 与界面背景图；
        # 预设目录（config_dir）可在界面中修改，并记录在 app_state.json 里，重启后仍然生效
        self.app_data_dir = os.path.join(os.environ.get('APPDATA') or os.path.expanduser('~'), 'CrosshairApp')
        os.makedirs(self.app_data_dir, exist_ok=True)
        self.app_state_path = os.path.join(self.app_data_dir, APP_STATE_FILENAME)
        app_state = self.load_app_state()

        saved_config_dir = app_state.get("config_dir")
        if isinstance(saved_config_dir, str) and os.path.isdir(saved_config_dir):
            self.config_dir = saved_config_dir
        else:
            self.config_dir = self.app_data_dir

        # 恢复上次关闭程序时使用的预设；若该预设文件已不存在则回退到默认预设
        last_preset = app_state.get("last_preset", "default")
        if not is_valid_preset_name(last_preset) or not os.path.exists(self.get_config_path(last_preset)):
            last_preset = "default"
        self.current_config_file = last_preset + ".json"
        self.config_file_path = self.get_config_path(last_preset)

        # 全局快捷键相关
        self._registered_hotkeys = set()
        self._hotkey_error_text = ""

        # 按游戏自动切换预设
        self._foreground_game = None  # 当前所在的已关联游戏；"" 表示不在游戏中，None 表示尚未判断
        self._outside_checks = 0  # 连续检测到不在游戏中的次数
        self._base_preset = None  # 自动切换前使用的预设，离开游戏后恢复；None 表示没有自动切换
        self._preset_drafts = {}  # 自动或用快捷键切走预设时暂存未保存的改动，切回时恢复
        self._hidden_outside_games = False  # 准星是否因为"只在游戏中显示"而被自动隐藏
        # 独占全屏提示：检测到时先记下，退出独占全屏后再提示（独占全屏中系统不显示通知）
        self._exclusive_pending = None
        self._exclusive_notified = set()
        self._exclusive_notice_exe = None

        self._foreground_timer = QTimer(self)
        self._foreground_timer.setInterval(FOREGROUND_CHECK_INTERVAL_MS)
        self._foreground_timer.timeout.connect(self._on_foreground_check)

        # 重复启动程序时，新进程会广播这条消息，收到后显示设置窗口（见 single_instance.py）
        self._show_window_message = show_window_message_id()

        # 系统托盘相关
        self.tray_icon = None
        self.tray_menu = None
        self._tray_hint_shown = False

        # 拖动滑块（如背景不透明度）时会连续触发保存，用单次定时器合并为一次写盘
        self._app_state_save_timer = QTimer(self)
        self._app_state_save_timer.setSingleShot(True)
        self._app_state_save_timer.setInterval(400)
        self._app_state_save_timer.timeout.connect(self.save_app_state)

        preset_data = self.load_config()

        # 恢复上次关闭程序时使用的语言（应用级状态优先，兼容旧版存于预设内的语言字段）
        language = app_state.get("language", preset_data.get("language", "zh"))
        self.language = language if language in self.strings else "zh"

        # 全局设置优先取 app_state.json；旧版本把全局设置存在预设文件里，此时从预设迁移过来：
        # 先取当前预设中的值，当前预设没有的再取 default 预设中的值
        # （旧版"新建预设"创建的预设文件里不含这些字段，主题、背景等通常只存在于 default.json）
        legacy_sources = [preset_data]
        if not all(key in app_state for key in GLOBAL_CONFIG_KEYS) and last_preset != "default":
            try:
                default_path = self.get_config_path("default")
                if os.path.exists(default_path):
                    legacy_sources.append(_read_json_file(default_path))
            except Exception as e:
                print(f"Failed to read default preset for migration: {e}")
        global_values = copy.deepcopy(DEFAULT_GLOBAL_CONFIG)
        for key in GLOBAL_CONFIG_KEYS:
            if key in app_state:
                global_values[key] = app_state[key]
                continue
            for source in legacy_sources:
                if key in source:
                    global_values[key] = source[key]
                    break
        self.config = self._build_runtime_config(preset_data, global_values)

        # 首次运行（或预设文件丢失）时写出默认预设，保证预设列表里至少有一项
        if not os.path.exists(self.config_file_path):
            self.save_preset_file()
        # 立即写回 app_state.json，完成全局设置从旧版预设文件的迁移
        self.save_app_state()

        self.setup_ui()
        
        app = QGuiApplication.instance()
        app.screenAdded.connect(self._on_screens_changed)
        app.screenRemoved.connect(self._on_screens_changed)
        app.primaryScreenChanged.connect(self._on_screens_changed)

        # 程序启动后默认显示准星，随后开始检查前台窗口
        QTimer.singleShot(500, self._start_crosshair)
        
    def t(self, key):
        """获取当前语言的字符串"""
        return self.strings[self.language].get(key, key)

    def _window_title(self):
        """根据当前语言返回窗口标题（含版本号）。"""
        brand = "Roland's Crosshair" if self.language == "en" else "小林の准星"
        return f"{brand} v{APP_VERSION}"

    def _app_icon(self):
        """加载应用图标（FAV 中的高分辨率图标），找不到时返回 None。"""
        for name in ("favicon_1024.png", "app.ico", "favicon.ico"):
            path = resource_path(os.path.join("FAV", name))
            if os.path.exists(path):
                return QIcon(path)
        return None
    
    def format_text(self, key, **kwargs):
        """格式化字符串"""
        text = self.t(key)
        for k, v in kwargs.items():
            text = text.replace(f"{{{k}}}", str(v))
        return text
    
    def get_config_path(self, preset_name):
        """获取指定预设文件的完整路径（预设名不含 .json 后缀）。"""
        return os.path.join(self.config_dir, preset_name + '.json')

    def _current_preset_name(self):
        """当前预设名（不含 .json 后缀）。"""
        name = self.current_config_file
        return name[:-5] if name.endswith('.json') else name

    def _build_runtime_config(self, preset_data, global_values):
        """组合运行时使用的完整配置：预设默认值 ← 预设文件内容（忽略其中的全局字段）← 全局设置。"""
        config = copy.deepcopy(DEFAULT_PRESET_CONFIG)
        config.update({k: copy.deepcopy(v) for k, v in preset_data.items() if k not in NON_PRESET_KEYS})
        config.update(copy.deepcopy(global_values))
        # 语言只在运行时放进 config（准星窗口的拖动提示会读取它），不会写入预设文件
        config["language"] = self.language
        return normalize_config(config)

    def load_config(self):
        """读取当前预设文件的原始内容；文件不存在或已损坏时返回空字典（随后使用默认值）。"""
        try:
            if os.path.exists(self.config_file_path):
                return _read_json_file(self.config_file_path)
        except Exception as e:
            print(f"Failed to load preset file {self.config_file_path}: {e}")
        return {}

    def _preset_data(self):
        """当前配置中属于预设的部分（去掉全局设置与语言）。"""
        return {k: copy.deepcopy(v) for k, v in self.config.items() if k not in NON_PRESET_KEYS}

    def save_preset_file(self):
        """把当前预设完整写入预设文件。成功返回 True，失败返回 False。"""
        try:
            _write_json_atomic(self.config_file_path, self._preset_data())
            return True
        except Exception as e:
            print(f"Failed to save preset file {self.config_file_path}: {e}")
            return False

    def save_config(self):
        """完整保存：预设写入预设文件，全局设置写入 app_state.json。两者都成功才返回 True。"""
        preset_ok = self.save_preset_file()
        state_ok = self.save_app_state()
        return preset_ok and state_ok

    def _persist_preset_keys(self, *keys):
        """只把指定字段写回当前预设文件，成功返回 True。

        用于"居中""设置快捷键""按键切换准星"这类改了就立即保存的单项设置：
        只更新这些字段，不会把界面上尚未点击保存的其它改动（大小、颜色等）顺带写进文件。
        """
        if not os.path.exists(self.config_file_path):
            return self.save_preset_file()
        try:
            data = _read_json_file(self.config_file_path)
        except Exception as e:
            print(f"Failed to read preset file, saving the whole preset instead: {e}")
            return self.save_preset_file()
        for key in keys:
            data[key] = copy.deepcopy(self.config.get(key))
        # 顺带清理旧版本写进预设文件的全局字段（它们已迁移到 app_state.json）
        for key in NON_PRESET_KEYS:
            data.pop(key, None)
        try:
            _write_json_atomic(self.config_file_path, data)
            return True
        except Exception as e:
            print(f"Failed to save preset file {self.config_file_path}: {e}")
            return False

    def load_app_state(self):
        """加载应用级状态（语言、最近使用的预设、预设目录与全局设置），与具体预设文件无关。"""
        try:
            if os.path.exists(self.app_state_path):
                return _read_json_file(self.app_state_path)
        except Exception as e:
            print(f"Failed to load app state: {e}")
        return {}

    def save_app_state(self):
        """保存应用级状态，供下次启动时恢复。成功返回 True，失败返回 False。"""
        self._app_state_save_timer.stop()  # 已经在保存了，取消尚未触发的延迟保存
        try:
            # 在游戏中自动切换了预设时，记录切换前的预设，下次启动不会停留在游戏专用的预设上
            state = {"language": self.language, "last_preset": self._base_preset or self._current_preset_name()}
            # 只有用户改过预设目录时才记录，默认目录不写入
            if os.path.normcase(os.path.abspath(self.config_dir)) != os.path.normcase(os.path.abspath(self.app_data_dir)):
                state["config_dir"] = self.config_dir
            for key in GLOBAL_CONFIG_KEYS:
                state[key] = copy.deepcopy(self.config.get(key, DEFAULT_GLOBAL_CONFIG[key]))
            _write_json_atomic(self.app_state_path, state)
            return True
        except Exception as e:
            print(f"Failed to save app state: {e}")
            return False

    def get_available_presets(self):
        """获取可用的预设配置列表（排除与预设同目录的 app_state.json 等非预设文件）"""
        presets = []
        for file in glob.glob(os.path.join(self.config_dir, '*.json')):
            preset_name = os.path.basename(file)[:-5]
            if is_valid_preset_name(preset_name):
                presets.append(preset_name)
        return sorted(presets)
    
    def setup_ui(self):
        """设置用户界面"""
        self.setWindowTitle(self._window_title())
        # 设置窗口图标（使用 FAV 中的高分辨率图标）
        app_icon = self._app_icon()
        if app_icon is not None:
            self.setWindowIcon(app_icon)
        self._apply_initial_window_geometry()
        
        # 设置字体
        self.setup_fonts()
        
        # 中央部件：负责绘制主题背景；内容放进可滚动区域，小屏幕下可以滚动查看
        central_widget = ThemedBackgroundWidget(self)
        central_widget.setObjectName("centralWidget")
        self.setCentralWidget(central_widget)
        outer_layout = QVBoxLayout(central_widget)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.setSpacing(0)
        self.scroll_area = QScrollArea(central_widget)
        self.scroll_area.setObjectName("mainScrollArea")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        content_widget = QWidget()
        content_widget.setObjectName("mainContent")
        self.scroll_area.setWidget(content_widget)
        # setWidget 会把内容部件设为自动填充背景，这里关掉，让主题背景透出来
        content_widget.setAutoFillBackground(False)
        self.scroll_area.viewport().setAutoFillBackground(False)
        outer_layout.addWidget(self.scroll_area)
        main_layout = QVBoxLayout(content_widget)
        main_layout.setSpacing(8)
        main_layout.setContentsMargins(8, 8, 8, 8)
        
        # 标题
        self.title_label = QLabel(self.t("title"))
        self.title_label.setAlignment(Qt.AlignCenter)
        self.title_label.setObjectName("titleLabel")
        main_layout.addWidget(self.title_label)
        
        # 作者信息
        self.author_label = QLabel(self.t("author"))
        self.author_label.setAlignment(Qt.AlignCenter)
        self.author_label.setObjectName("authorLabel")
        main_layout.addWidget(self.author_label)
        
        # 语言切换
        lang_layout = QHBoxLayout()
        self.lang_label = QLabel(self.t("language"))
        lang_layout.addWidget(self.lang_label)
        self.language_var = self.language
        self.language_combo = QComboBox()
        self.language_combo.addItems(["zh", "en"])
        self.language_combo.setCurrentText(self.language)
        self.language_combo.currentTextChanged.connect(self.change_language)
        lang_layout.addWidget(self.language_combo)
        lang_layout.addStretch()
        main_layout.addLayout(lang_layout)
        
        # 配置文件管理
        self.config_group = QGroupBox(self.t("config_management"))
        config_layout = QVBoxLayout(self.config_group)
        
        # 预设配置
        preset_layout = QHBoxLayout()
        self.preset_config_label = QLabel(self.t("preset_config"))
        preset_layout.addWidget(self.preset_config_label)
        self.preset_combo = QComboBox()
        self.update_preset_list()
        self.preset_combo.currentTextChanged.connect(self.on_preset_selected)
        preset_layout.addWidget(self.preset_combo)
        config_layout.addLayout(preset_layout)
        
        # 配置文件路径
        path_layout = QHBoxLayout()
        self.config_location_label = QLabel(self.t("config_location"))
        path_layout.addWidget(self.config_location_label)
        self.config_path_entry = QLineEdit(self.config_file_path)
        # 只在编辑完成（回车或失去焦点）时校验并应用。旧版本每输入一个字符就校验一次，
        # 输入到 "D:\" 这类中间路径时就会把配置文件写进去
        self.config_path_entry.editingFinished.connect(self.on_config_path_edited)
        path_layout.addWidget(self.config_path_entry)
        self.browse_config_dir_button = QPushButton(self.t("browse"))
        self.browse_config_dir_button.clicked.connect(self.browse_config_dir)
        path_layout.addWidget(self.browse_config_dir_button)
        config_layout.addLayout(path_layout)
        
        # 错误提示（默认不显示，不占空间）
        self.error_label = QLabel()
        self.error_label.setObjectName("errorLabel")
        self.error_label.setVisible(False)
        config_layout.addWidget(self.error_label)

        # 独占全屏提示（默认不显示）
        self.notice_label = QLabel()
        self.notice_label.setObjectName("warningLabel")
        self.notice_label.setWordWrap(True)
        self.notice_label.setVisible(False)
        config_layout.addWidget(self.notice_label)
        
        # 按钮
        button_layout = QHBoxLayout()
        self.new_preset_button = QPushButton(self.t("new_preset"))
        self.load_preset_button = QPushButton(self.t("load_preset"))
        self.save_preset_button = QPushButton(self.t("save_preset"))
        self.delete_preset_button = QPushButton(self.t("delete_preset"))
        self.open_folder_button = QPushButton(self.t("open_folder"))
        
        button_layout.addWidget(self.new_preset_button)
        button_layout.addWidget(self.load_preset_button)
        button_layout.addWidget(self.save_preset_button)
        button_layout.addWidget(self.delete_preset_button)
        button_layout.addWidget(self.open_folder_button)
        
        # 连接按钮信号
        self.new_preset_button.clicked.connect(self.create_preset)
        self.load_preset_button.clicked.connect(self.load_preset)
        self.save_preset_button.clicked.connect(self.save_preset)
        self.delete_preset_button.clicked.connect(self.delete_preset)
        self.open_folder_button.clicked.connect(self.open_config_folder)
        
        config_layout.addLayout(button_layout)

        # 分享码
        share_layout = QHBoxLayout()
        self.copy_share_code_button = QPushButton(self.t("copy_share_code"))
        self.copy_share_code_button.clicked.connect(self.copy_share_code)
        share_layout.addWidget(self.copy_share_code_button)
        self.import_share_code_button = QPushButton(self.t("import_share_code"))
        self.import_share_code_button.clicked.connect(self.import_share_code)
        share_layout.addWidget(self.import_share_code_button)
        config_layout.addLayout(share_layout)
        main_layout.addWidget(self.config_group)
        
        # 控制按钮
        self.show_button = QPushButton(self.t("show_crosshair"))
        self.show_button.clicked.connect(self.toggle_crosshair)
        self.show_button.setObjectName("primaryButton")
        main_layout.addWidget(self.show_button)
        
        # 设置区域
        self.settings_group = QGroupBox(self.t("crosshair_settings"))
        settings_layout = QGridLayout(self.settings_group)
        # 列拉伸: label(0)固定, slider(1)优先拉伸, entry(2)固定
        settings_layout.setColumnStretch(0, 0)
        settings_layout.setColumnStretch(1, 1)
        settings_layout.setColumnStretch(2, 0)
        settings_layout.setHorizontalSpacing(8)
        
        # 形状选择
        self.shape_label = QLabel(self.t("shape"))
        settings_layout.addWidget(self.shape_label, 0, 0)
        self.shape_var = self.config["shape"]
        self.shape_combo = QComboBox()
        # 使用 itemData 存储实际形状值，显示文本为随语言变化的翻译
        self._populate_shape_combo()
        self._set_shape_combo_value(self.shape_var)
        # 以 currentIndexChanged 触发处理，避免因翻译文本变化而误触发
        self.shape_combo.currentIndexChanged.connect(self.on_shape_changed)
        settings_layout.addWidget(self.shape_combo, 0, 1, 1, 2)
        
        # 大小设置
        self.size_label = QLabel(self.t("size"))
        settings_layout.addWidget(self.size_label, 1, 0)
        self.size_var = float(self.config["size"])
        self.size_slider = QSlider(Qt.Horizontal)
        self.size_slider.setRange(1, 100)
        self.size_slider.setValue(int(self.size_var))
        self.size_slider.valueChanged.connect(self.update_size_label)
        self.size_entry = QLineEdit(str(self.size_var))
        self.size_entry.setFixedWidth(60)
        self.size_entry.editingFinished.connect(lambda: self._commit_slider_entry(self.size_entry, self.size_slider))
        settings_layout.addWidget(self.size_slider, 1, 1)
        settings_layout.addWidget(self.size_entry, 1, 2)
        
        # 粗细设置
        self.thickness_label = QLabel(self.t("thickness"))
        settings_layout.addWidget(self.thickness_label, 2, 0)
        self.thickness_var = float(self.config["thickness"])
        self.thickness_slider = QSlider(Qt.Horizontal)
        # 滑块内部按 0.1 的粒度存储（真实粗细 = 滑块值 / 10），以支持小数点粗细
        self.thickness_slider.setRange(10, 200)
        self.thickness_slider.setValue(round(self.thickness_var * 10))
        self.thickness_slider.valueChanged.connect(self.update_thickness_label)
        self.thickness_entry = QLineEdit(str(self.thickness_var))
        self.thickness_entry.setFixedWidth(60)
        self.thickness_entry.editingFinished.connect(lambda: self._commit_slider_entry(self.thickness_entry, self.thickness_slider, divisor=10))
        settings_layout.addWidget(self.thickness_slider, 2, 1)
        settings_layout.addWidget(self.thickness_entry, 2, 2)
        
        # 透明度设置
        self.opacity_label = QLabel(self.t("opacity"))
        settings_layout.addWidget(self.opacity_label, 3, 0)
        self.opacity_var = self.config["opacity"]
        self.opacity_slider = QSlider(Qt.Horizontal)
        self.opacity_slider.setRange(10, 100)
        self.opacity_slider.setValue(round(self.opacity_var * 100))
        self.opacity_slider.valueChanged.connect(self.update_opacity_label)
        self.opacity_entry = QLineEdit(str(self.opacity_var))
        self.opacity_entry.setFixedWidth(60)
        self.opacity_entry.editingFinished.connect(lambda: self._commit_slider_entry(self.opacity_entry, self.opacity_slider, divisor=100))
        settings_layout.addWidget(self.opacity_slider, 3, 1)
        settings_layout.addWidget(self.opacity_entry, 3, 2)
        
        # 颜色选择
        self.color_label = QLabel(self.t("color"))
        settings_layout.addWidget(self.color_label, 4, 0)
        self.color_button = QPushButton(self.t("choose_color"))
        self.color_button.setObjectName("colorButton")
        self.color_button.setFixedSize(100, 24)
        self.color_button.setToolTip(self.t("choose_color"))
        self._update_color_button_bg()
        self.color_button.clicked.connect(self.choose_color)
        # 颜色按钮放在entry列，与滑块对齐
        settings_layout.addWidget(self.color_button, 4, 2)
        
        # 描边设置（复选框跨2列，避免与按钮互相挤压）
        self.enable_border_checkbox = QCheckBox(self.t("enable_border"))
        self.enable_border_checkbox.setChecked(self.config.get("enable_border", False))
        self.enable_border_checkbox.stateChanged.connect(self.on_enable_border_changed)
        settings_layout.addWidget(self.enable_border_checkbox, 5, 0, 1, 2)
        
        # 描边设置按钮（限制宽度，防止撑宽entry列）
        self.border_settings_button = QPushButton(self.t("border_settings"))
        self.border_settings_button.clicked.connect(self.open_border_settings)
        self.border_settings_button.setVisible(self.config.get("enable_border", False))
        self.border_settings_button.setMaximumWidth(120)
        settings_layout.addWidget(self.border_settings_button, 5, 2)
        
        # 自定义图片设置
        self.custom_image_group = QGroupBox(self.t("custom_image"))
        custom_image_layout = QVBoxLayout(self.custom_image_group)
        
        # 图片路径选择
        image_path_layout = QHBoxLayout()
        self.image_path_label = QLabel(self.t("image_path"))
        image_path_layout.addWidget(self.image_path_label)
        self.image_path_entry = QLineEdit(self.config.get("custom_image_path", ""))
        self.image_path_entry.setReadOnly(True)
        image_path_layout.addWidget(self.image_path_entry)
        
        self.select_image_button = QPushButton(self.t("select_image"))
        self.select_image_button.clicked.connect(self.select_custom_image)
        image_path_layout.addWidget(self.select_image_button)
        custom_image_layout.addLayout(image_path_layout)
        
        # 图片缩放设置
        scale_layout = QHBoxLayout()
        self.image_scale_label = QLabel(self.t("image_scale"))
        scale_layout.addWidget(self.image_scale_label)
        
        self.image_scale_var = self.config.get("custom_image_scale", 1.0)
        self.image_scale_slider = QSlider(Qt.Horizontal)
        self.image_scale_slider.setRange(1, 300)
        self.image_scale_slider.setValue(round(self.image_scale_var * 100))
        self.image_scale_slider.valueChanged.connect(self.update_image_scale_label)
        self.image_scale_entry = QLineEdit(str(self.image_scale_var))
        self.image_scale_entry.setFixedWidth(60)
        self.image_scale_entry.editingFinished.connect(lambda: self._commit_slider_entry(self.image_scale_entry, self.image_scale_slider, divisor=100))
        scale_layout.addWidget(self.image_scale_slider)
        scale_layout.addWidget(self.image_scale_entry)
        custom_image_layout.addLayout(scale_layout)
        
        # 图片预览标签
        self.image_preview_label = QLabel()
        self.image_preview_label.setFixedSize(100, 100)
        self.image_preview_label.setStyleSheet("border: 1px solid #ccc; background-color: white;")
        self.image_preview_label.setAlignment(Qt.AlignCenter)
        self.image_preview_label.setText(self.t("no_image"))
        self.image_preview_label.setScaledContents(True)
        
        preview_layout = QHBoxLayout()
        preview_layout.addStretch()
        preview_layout.addWidget(self.image_preview_label)
        preview_layout.addStretch()
        custom_image_layout.addLayout(preview_layout)
        
        settings_layout.addWidget(self.custom_image_group, 6, 0, 1, 3)
        
        # 更新图片预览
        self.update_image_preview()
        
        # 空心十字专用设置
        self.hollow_cross_group = QGroupBox(self.t("hollow_cross_settings"))
        hollow_layout = QGridLayout(self.hollow_cross_group)
        # 列拉伸: label(0)固定, slider(1)优先拉伸, entry(2)固定
        hollow_layout.setColumnStretch(0, 0)
        hollow_layout.setColumnStretch(1, 1)
        hollow_layout.setColumnStretch(2, 0)
        hollow_layout.setHorizontalSpacing(8)
        
        # 中心距离设置
        self.hollow_gap_label = QLabel(self.t("hollow_gap"))
        hollow_layout.addWidget(self.hollow_gap_label, 0, 0)
        self.hollow_gap_var = self.config.get("hollow_gap", 0)  # 默认值改为0
        self.hollow_gap_slider = QSlider(Qt.Horizontal)
        self.hollow_gap_slider.setRange(0, 50)  # 改为最小值0
        self.hollow_gap_slider.setValue(int(self.hollow_gap_var))
        self.hollow_gap_slider.valueChanged.connect(self.update_hollow_gap_label)
        self.hollow_gap_entry = QLineEdit(str(self.hollow_gap_var))
        self.hollow_gap_entry.setFixedWidth(60)
        self.hollow_gap_entry.editingFinished.connect(lambda: self._commit_slider_entry(self.hollow_gap_entry, self.hollow_gap_slider))
        hollow_layout.addWidget(self.hollow_gap_slider, 0, 1)
        hollow_layout.addWidget(self.hollow_gap_entry, 0, 2)
        
        # 中心点大小设置（用于空心十字加点；直线长度/粗细已去除，改用上方的"大小"/"粗细"滑块）
        self.center_dot_size_label = QLabel(self.t("center_dot_size"))
        hollow_layout.addWidget(self.center_dot_size_label, 1, 0)
        self.center_dot_size_var = self.config.get("center_dot_size", 3)
        self.center_dot_size_slider = QSlider(Qt.Horizontal)
        self.center_dot_size_slider.setRange(1, 10)
        self.center_dot_size_slider.setValue(int(self.center_dot_size_var))
        self.center_dot_size_slider.valueChanged.connect(self.update_center_dot_size_label)
        self.center_dot_size_entry = QLineEdit(str(self.center_dot_size_var))
        self.center_dot_size_entry.setFixedWidth(60)
        self.center_dot_size_entry.editingFinished.connect(lambda: self._commit_slider_entry(self.center_dot_size_entry, self.center_dot_size_slider))
        hollow_layout.addWidget(self.center_dot_size_slider, 1, 1)
        hollow_layout.addWidget(self.center_dot_size_entry, 1, 2)
        
        settings_layout.addWidget(self.hollow_cross_group, 9, 0, 1, 3)
        
        # 快捷键设置
        hotkey_layout = QHBoxLayout()
        self.hotkey_label = QLabel(self.t("hotkey"))
        hotkey_layout.addWidget(self.hotkey_label)
        self.hotkey_button = QPushButton(self.config.get("hotkey", self.t("hotkey_undefined")))
        self.hotkey_button.clicked.connect(self.set_hotkey)
        self.hotkey_button.setToolTip(self.t("hotkey_hint"))
        self.hotkey_button.setFixedHeight(24)
        self.hotkey_button.setMaximumWidth(140)
        hotkey_layout.addWidget(self.hotkey_button)
        
        self.clear_hotkey_button = QPushButton(self.t("clear_hotkey"))
        self.clear_hotkey_button.clicked.connect(self.clear_hotkey)
        self.clear_hotkey_button.setFixedHeight(24)
        self.clear_hotkey_button.setMaximumWidth(80)
        hotkey_layout.addWidget(self.clear_hotkey_button)

        # 切换到下一个预设的快捷键（全局设置，不随预设变化）
        hotkey_layout.addSpacing(12)
        self.next_preset_label = QLabel(self.t("next_preset"))
        hotkey_layout.addWidget(self.next_preset_label)
        self.next_preset_button = QPushButton(self.config.get("next_preset_hotkey") or self.t("hotkey_undefined"))
        self.next_preset_button.clicked.connect(self.set_next_preset_hotkey)
        self.next_preset_button.setToolTip(self.t("next_preset_hint"))
        self.next_preset_button.setFixedHeight(24)
        self.next_preset_button.setMaximumWidth(140)
        hotkey_layout.addWidget(self.next_preset_button)
        self.clear_next_preset_button = QPushButton(self.t("clear_hotkey"))
        self.clear_next_preset_button.clicked.connect(self.clear_next_preset_hotkey)
        self.clear_next_preset_button.setFixedHeight(24)
        self.clear_next_preset_button.setMaximumWidth(80)
        hotkey_layout.addWidget(self.clear_next_preset_button)

        hotkey_layout.addStretch()
        settings_layout.addLayout(hotkey_layout, 10, 0, 1, 3)
        
        # 位置设置
        position_layout = QHBoxLayout()
        self.position_label = QLabel(self.t("position"))
        position_layout.addWidget(self.position_label)
        self.center_button = QPushButton(self.t("center"))
        self.center_button.clicked.connect(self.center_crosshair)
        position_layout.addWidget(self.center_button)
        
        self.drag_button = QPushButton(self.t("drag_mode"))
        self.drag_button.clicked.connect(self.toggle_drag_mode)
        self.drag_button.setObjectName("dragButton")
        position_layout.addWidget(self.drag_button)

        position_layout.addSpacing(12)
        self.monitor_label = QLabel(self.t("monitor"))
        position_layout.addWidget(self.monitor_label)
        self.monitor_combo = QComboBox()
        self.monitor_combo.setMaximumWidth(200)
        self.monitor_combo.setToolTip(self.t("monitor_hint"))
        self._refresh_monitor_combo()
        self.monitor_combo.currentIndexChanged.connect(self.on_monitor_changed)
        position_layout.addWidget(self.monitor_combo)

        position_layout.addStretch()
        settings_layout.addLayout(position_layout, 11, 0, 1, 3)
        
        main_layout.addWidget(self.settings_group)
        
        # 按键切换准星单独一行（勾选框 + 触发按键下拉框 + 触发模式下拉框，
        # 避免和下面一行挤在一起导致文字被压缩）
        right_click_layout = QHBoxLayout()
        self.right_click_checkbox = QCheckBox(self.t("right_click_toggle"))
        self.right_click_checkbox.setChecked(self.config.get("right_click_shortcut", False))
        self.right_click_checkbox.stateChanged.connect(self.on_right_click_changed)
        self.right_click_checkbox.setToolTip(self.t("right_click_warning"))
        right_click_layout.addWidget(self.right_click_checkbox)

        # 触发按键选择：鼠标右键 / 鼠标侧键1&2 / 手柄各按键
        self.trigger_button_combo = QComboBox()
        self.trigger_button_combo.setMaximumWidth(150)
        self._populate_trigger_button_combo()
        self._set_trigger_button_combo_value(self.config.get("right_click_trigger", "right"))
        self.trigger_button_combo.currentIndexChanged.connect(self.on_trigger_button_changed)
        self.trigger_button_combo.setVisible(self.config.get("right_click_shortcut", False))
        right_click_layout.addWidget(self.trigger_button_combo)

        # 触发模式选择：点击切换 / 按住显示 / 按住隐藏
        self.right_click_mode_combo = QComboBox()
        self.right_click_mode_combo.setMaximumWidth(100)
        self._populate_right_click_mode_combo()
        self._set_right_click_mode_combo_value(self.config.get("right_click_mode", "click"))
        self.right_click_mode_combo.currentIndexChanged.connect(self.on_right_click_mode_changed)
        self.right_click_mode_combo.setVisible(self.config.get("right_click_shortcut", False))
        right_click_layout.addWidget(self.right_click_mode_combo)

        right_click_layout.addStretch()
        main_layout.addLayout(right_click_layout)

        # 按游戏自动切换预设
        game_layout = QHBoxLayout()
        self.game_profiles_checkbox = QCheckBox(self.t("game_auto_switch"))
        self.game_profiles_checkbox.setChecked(self.config.get("game_profiles_enabled", False))
        self.game_profiles_checkbox.setToolTip(self.t("game_auto_switch_hint"))
        self.game_profiles_checkbox.stateChanged.connect(self.on_game_profiles_enabled_changed)
        game_layout.addWidget(self.game_profiles_checkbox)
        self.game_profiles_button = QPushButton(self.t("game_profiles_button"))
        self.game_profiles_button.clicked.connect(self.open_game_profiles)
        self.game_profiles_button.setVisible(self.config.get("game_profiles_enabled", False))
        game_layout.addWidget(self.game_profiles_button)
        game_layout.addStretch()
        main_layout.addLayout(game_layout)

        # 关闭到托盘 / 打开时启动到托盘 / 全屏置顶 三个选项同一行
        options_layout = QHBoxLayout()
        self.minimize_to_tray_checkbox = QCheckBox(self.t("minimize_to_tray"))
        self.minimize_to_tray_checkbox.setChecked(self.config.get("minimize_to_tray", False))
        self.minimize_to_tray_checkbox.stateChanged.connect(self.on_minimize_to_tray_changed)
        options_layout.addWidget(self.minimize_to_tray_checkbox)

        self.start_to_tray_checkbox = QCheckBox(self.t("start_to_tray"))
        self.start_to_tray_checkbox.setChecked(self.config.get("start_to_tray", False))
        self.start_to_tray_checkbox.stateChanged.connect(self.on_start_to_tray_changed)
        options_layout.addWidget(self.start_to_tray_checkbox)

        self.auto_topmost_checkbox = QCheckBox(self.t("auto_topmost_on_fullscreen"))
        self.auto_topmost_checkbox.setChecked(self.config.get("auto_topmost_on_fullscreen", False))
        self.auto_topmost_checkbox.setToolTip(self.t("auto_topmost_hint"))
        self.auto_topmost_checkbox.stateChanged.connect(self.on_auto_topmost_changed)
        options_layout.addWidget(self.auto_topmost_checkbox)

        options_layout.addStretch()
        main_layout.addLayout(options_layout)
        
        # 保留 warning_label 对象（语言切换需要），但不在主界面显示
        self.warning_label = QLabel(self.t("right_click_warning"))
        self.warning_label.setObjectName("warningLabel")
        self.warning_label.setVisible(False)
        
        # 初始状态设置控件可见性
        self.update_control_visibility()
        
        # 保存配置按钮
        self.save_button = QPushButton(self.t("save_current"))
        self.save_button.clicked.connect(self.save_settings)
        main_layout.addWidget(self.save_button)
        
        main_layout.addStretch()
        
        # 主题选择
        theme_layout = QHBoxLayout()
        self.theme_label = QLabel(self.t("theme"))
        theme_layout.addWidget(self.theme_label)
        self.theme_combo = QComboBox()
        self.theme_combo.addItems([self.t("theme_auto"), self.t("theme_light"), self.t("theme_dark"), self.t("theme_custom")])
        cur_theme = self.config.get("theme", "auto")
        theme_map = {"auto": 0, "light": 1, "dark": 2, "custom": 3}
        self.theme_combo.setCurrentIndex(theme_map.get(cur_theme, 0))
        self.theme_combo.currentIndexChanged.connect(self.on_theme_changed)
        theme_layout.addWidget(self.theme_combo)
        theme_layout.addStretch()
        main_layout.addLayout(theme_layout)

        # 界面背景（可展开/折叠）
        self.bg_toggle_button = QPushButton(self.t("ui_background") + " ▶")
        self.bg_toggle_button.setCheckable(True)
        self.bg_toggle_button.setObjectName("bgToggleButton")
        self.bg_toggle_button.toggled.connect(self.on_bg_toggle)
        main_layout.addWidget(self.bg_toggle_button)
        
        self.bg_group = QGroupBox(self.t("ui_background"))
        bg_layout = QGridLayout(self.bg_group)
        self.bg_opacity_label = QLabel(self.t("bg_opacity"))
        bg_layout.addWidget(self.bg_opacity_label, 0, 0)
        self.bg_opacity_slider = QSlider(Qt.Horizontal)
        self.bg_opacity_slider.setRange(0, 100)
        self.bg_opacity_slider.setValue(int(self.config.get("ui_bg_opacity", 0.15) * 100))
        self.bg_opacity_slider.valueChanged.connect(self.on_bg_opacity_changed)
        bg_layout.addWidget(self.bg_opacity_slider, 0, 1)
        # 控件不透明度滑块（紧跟背景不透明度滑块之后）
        self.control_opacity_label = QLabel(self.t("control_opacity"))
        bg_layout.addWidget(self.control_opacity_label, 1, 0)
        self.control_opacity_slider = QSlider(Qt.Horizontal)
        self.control_opacity_slider.setRange(0, 100)
        self.control_opacity_slider.setSingleStep(1)
        self.control_opacity_slider.setValue(int(self.config.get("ui_control_opacity", 1.0) * 100))
        self.control_opacity_slider.valueChanged.connect(self.on_control_opacity_changed)
        bg_layout.addWidget(self.control_opacity_slider, 1, 1)
        # 选择/清除按钮行相应下移到第 2 行
        self.select_bg_button = QPushButton(self.t("select_bg_image"))
        self.select_bg_button.clicked.connect(self.select_bg_image)
        bg_layout.addWidget(self.select_bg_button, 2, 0)
        self.clear_bg_button = QPushButton(self.t("clear_bg"))
        self.clear_bg_button.clicked.connect(self.clear_bg_image)
        bg_layout.addWidget(self.clear_bg_button, 2, 1)
        main_layout.addWidget(self.bg_group)
        self.bg_group.setVisible(False)  # 默认折叠

        # 应用主题，并在系统明暗切换时自动刷新
        self.apply_theme()
        self._connect_system_theme_signal()

        # 初始化快捷键
        self.setup_hotkey_shortcut()
        
        # 如果配置启用（关闭到托盘 或 打开时启动到托盘），初始化系统托盘
        if self.config.get("minimize_to_tray", False) or self.config.get("start_to_tray", False):
            self.setup_system_tray()
        
    # 窗口默认尺寸；屏幕可用高度不够时自动缩小，内容通过滚动区域查看
    WINDOW_WIDTH = 570
    WINDOW_HEIGHT = 900
    WINDOW_MIN_HEIGHT = 480

    def _apply_initial_window_geometry(self):
        """按主屏幕可用区域设置初始窗口大小和位置，保证整个窗口都在屏幕内。"""
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            self.setMinimumSize(self.WINDOW_WIDTH, self.WINDOW_MIN_HEIGHT)
            self.setGeometry(100, 100, self.WINDOW_WIDTH, self.WINDOW_HEIGHT)
            return
        avail = screen.availableGeometry()
        # setGeometry 设置的是客户区，需要为标题栏和下边框预留空间
        title_height = 40
        frame_margin = 48
        height = min(self.WINDOW_HEIGHT, max(200, avail.height() - frame_margin))
        self.setMinimumSize(self.WINDOW_WIDTH, min(self.WINDOW_MIN_HEIGHT, height))
        spare = max(0, avail.height() - frame_margin - height)
        x = avail.left() + min(100, max(0, avail.width() - self.WINDOW_WIDTH))
        y = avail.top() + title_height + min(60, spare)
        self.setGeometry(x, y, self.WINDOW_WIDTH, height)

    def setup_fonts(self):
        """设置字体"""
        if self.language == "zh":
            font = QFont("Microsoft YaHei", 9)
        else:
            font = QFont("Segoe UI", 9)
        
        self.setFont(font)
        
    def change_language(self, lang):
        """切换语言"""
        self.language = lang
        
        # 更新字体
        self.setup_fonts()
        
        # 语言属于应用级状态：只写入 app_state.json，不再顺带把预设里尚未保存的改动写盘
        self.config["language"] = lang
        self.save_app_state()

        # 刷新所有界面文本
        self.update_ui_from_config()
        
        # 刷新窗口标题
        self.setWindowTitle(self._window_title())
        
        # 如果系统托盘已存在,重建菜单以刷新文本
        if self.tray_icon is not None:
            self.tray_menu = self.create_tray_menu()
            self.tray_icon.setContextMenu(self.tray_menu)
            self.update_tray_tooltip()
        
    def _show_error(self, text):
        """在配置管理区域下方显示非阻塞的错误提示。"""
        self.error_label.setText(text)
        self.error_label.setVisible(True)

    def _clear_error(self):
        """清除错误提示。"""
        self.error_label.setText("")
        self.error_label.setVisible(False)

    def on_config_path_edited(self):
        """配置路径输入框编辑完成：可填写文件夹，或某个预设 .json 文件的完整路径（取其所在文件夹）。"""
        path = self.config_path_entry.text().strip().strip('"')
        if not path:
            self._clear_error()
            self.config_path_entry.setText(self.config_file_path)
            return
        if path.lower().endswith(".json"):
            path = os.path.dirname(path)
        if not os.path.isdir(path):
            self._show_error(self.t("invalid_address"))
            return
        self._clear_error()
        self._change_config_dir(path)

    def browse_config_dir(self):
        """通过文件夹选择对话框设置预设目录。"""
        path = QFileDialog.getExistingDirectory(self, self.t("select_config_dir"), self.config_dir)
        if path:
            self._clear_error()
            self._change_config_dir(path)

    def _change_config_dir(self, new_dir):
        """切换预设目录：新目录里已有同名预设就直接加载它，否则把当前预设保存过去。"""
        new_dir = os.path.abspath(new_dir)
        if os.path.normcase(new_dir) == os.path.normcase(os.path.abspath(self.config_dir)):
            self.config_path_entry.setText(self.config_file_path)
            return

        self._base_preset = None  # 待恢复的预设属于原目录，换目录后不再适用
        preset_name = self._current_preset_name()
        old_dir, old_path = self.config_dir, self.config_file_path
        self.config_dir = new_dir
        if os.path.exists(self.get_config_path(preset_name)):
            # 不覆盖新目录里已有的同名预设
            self.update_preset_list()
            self._select_and_load_preset(preset_name)
        else:
            self.config_file_path = self.get_config_path(preset_name)
            self.update_config_from_ui()
            if not self.save_preset_file():
                # 新目录不可写：回退到原目录
                self.config_dir, self.config_file_path = old_dir, old_path
                self._show_error(self.t("save_failed"))
                self.config_path_entry.setText(self.config_file_path)
                return
            self.save_app_state()
            self.update_preset_list()
        self._preset_drafts.clear()  # 暂存的改动同样属于原目录
        self.config_path_entry.setText(self.config_file_path)

    def on_preset_selected(self, preset_name):
        """预设选择事件"""
        if preset_name:
            self.load_preset()

    def update_preset_list(self):
        """更新预设列表，并选中当前预设。

        重新填充期间屏蔽信号：否则 clear()/addItems() 会触发 currentTextChanged，
        把列表中的第一个预设（以及其它中间状态的预设）依次加载一遍。
        """
        presets = self.get_available_presets()
        current = self._current_preset_name()
        self.preset_combo.blockSignals(True)
        try:
            self.preset_combo.clear()
            self.preset_combo.addItems(presets)
            if current in presets:
                self.preset_combo.setCurrentText(current)
        finally:
            self.preset_combo.blockSignals(False)

    def _select_and_load_preset(self, preset_name, silent=False):
        """在下拉框中选中指定预设（不触发信号）并加载它。"""
        self.preset_combo.blockSignals(True)
        try:
            self.preset_combo.setCurrentText(preset_name)
        finally:
            self.preset_combo.blockSignals(False)
        return self._load_preset_by_name(preset_name, silent)

    def create_preset(self):
        """创建新的预设配置：准星相关设置使用默认值，全局设置（托盘、主题等）保持不变。"""
        self._create_preset_from(DEFAULT_PRESET_CONFIG)

    def _create_preset_from(self, preset_data, default_name=""):
        """询问预设名称，用给定内容创建预设文件并加载。不会覆盖已有预设。"""
        preset_name, ok = QInputDialog.getText(self, self.t("new_preset"), self.t("new_preset_name"),
                                               QLineEdit.Normal, default_name)
        if not ok or not preset_name.strip():
            return
        preset_name = preset_name.strip()
        if not is_valid_preset_name(preset_name):
            silent_ui.warning(self, self.t("warning"), self.t("invalid_preset_name"))
            return
        # 直接检查文件是否存在：Windows 文件名不区分大小写，"Default" 与 "default" 是同一个文件
        if os.path.exists(self.get_config_path(preset_name)):
            silent_ui.warning(self, self.t("warning"), self.format_text("preset_exists", name=preset_name))
            return

        try:
            _write_json_atomic(self.get_config_path(preset_name), copy.deepcopy(preset_data))
        except Exception as e:
            silent_ui.critical(self, self.t("error"), str(e))
            return

        self.update_preset_list()
        # 加载新预设：同时刷新界面、注册快捷键（新预设默认无快捷键，会清除旧预设遗留的快捷键）、
        # 同步按键触发钩子并记录为最近使用的预设
        self._select_and_load_preset(preset_name)
        silent_ui.information(self, self.t("success"), self.format_text("preset_created", name=preset_name))

    def copy_share_code(self):
        """把界面上当前的准星外观（包括未保存的改动）编码成分享码，复制到剪贴板。"""
        self.update_config_from_ui()
        preset = self._preset_data()
        for key in ("color", "border_color"):
            preset[key] = QColor(preset[key]).name()  # 统一为 #rrggbb
        try:
            code = encode_share_code(preset)
        except ShareCodeError:
            silent_ui.warning(self, self.t("warning"), self.t("share_code_image"))
            return
        QGuiApplication.clipboard().setText(code)
        silent_ui.information(self, self.t("success"), self.format_text("share_code_copied", code=code))

    def import_share_code(self):
        """导入分享码：总是新建一个预设，不影响已有预设。剪贴板里有分享码时自动填入。"""
        clipboard_code = find_share_code(QGuiApplication.clipboard().text()) or ""
        text, ok = QInputDialog.getText(self, self.t("import_share_code"), self.t("share_code_prompt"),
                                        QLineEdit.Normal, clipboard_code)
        if not ok or not text.strip():
            return
        try:
            shared = decode_share_code(text)
        except ShareCodeError as e:
            print(f"Invalid share code: {e}")
            silent_ui.warning(self, self.t("warning"), self.t("share_code_invalid"))
            return
        preset = normalize_config({**copy.deepcopy(DEFAULT_PRESET_CONFIG), **shared})
        base_name = self.t("shared_preset_name")
        name, number = base_name, 2
        while os.path.exists(self.get_config_path(name)):
            name, number = f"{base_name} {number}", number + 1
        self._create_preset_from(preset, name)

    def load_preset(self):
        """加载下拉框中选中的预设配置"""
        preset_name = self.preset_combo.currentText()
        if not preset_name:
            silent_ui.warning(self, self.t("warning"), self.t("select_preset"))
            return
        self._load_preset_by_name(preset_name)

    def _unsaved_preset_data(self):
        """当前预设有未保存的改动时返回完整内容，否则返回 None。"""
        current = self._preset_data()
        saved = self._build_runtime_config(self.load_config(), {})
        saved = {k: v for k, v in saved.items() if k not in NON_PRESET_KEYS}
        return current if current != saved else None

    def _switch_preset(self, preset_name):
        """自动切换或用快捷键切换预设：不弹对话框，未保存的改动暂存在内存中，切回时恢复。成功返回 True。"""
        previous = self._current_preset_name()
        unsaved = self._unsaved_preset_data()
        if not self._select_and_load_preset(preset_name, silent=True):
            return False
        if unsaved is not None:
            self._preset_drafts[previous] = unsaved
        return True

    def _preset_switch_blocked(self):
        """对话框打开（正在编辑当前配置）或拖动模式下，暂时不能切换预设。"""
        return (QApplication.activeModalWidget() is not None
                or (self.overlay_window is not None and self.overlay_window.is_drag_mode))

    def cycle_preset(self):
        """切换到列表中的下一个预设，无法加载的预设自动跳过。"""
        if self._preset_switch_blocked():
            return
        presets = self.get_available_presets()
        current = self._current_preset_name()
        start = presets.index(current) + 1 if current in presets else 0
        for preset_name in presets[start:] + presets[:start]:
            if preset_name != current and self._switch_preset(preset_name):
                return

    def _load_preset_by_name(self, preset_name, silent=False):
        """加载指定预设并应用到界面、快捷键、按键触发与准星显示。成功返回 True。

        silent: 自动切换或用快捷键切换时使用，失败不弹对话框（用户可能正在游戏中），
        并恢复之前暂存的未保存改动。用户在界面上主动加载时始终以文件内容为准。
        """
        config_path = self.get_config_path(preset_name)
        try:
            loaded_config = _read_json_file(config_path) if os.path.exists(config_path) else {}
        except Exception as e:
            print(f"Failed to load preset {preset_name}: {e}")
            if not silent:
                silent_ui.critical(self, self.t("error"), self.format_text("load_preset_failed", error=e))
            # 加载失败时保持当前预设不变，下拉框也恢复为当前预设
            self.update_preset_list()
            return False

        draft = self._preset_drafts.pop(preset_name, None)
        if silent and draft is not None:
            loaded_config = draft
        if not silent:
            # 用户主动选择了预设：离开游戏后保持这个选择，不再恢复到之前的预设
            self._base_preset = None

        self.current_config_file = preset_name + '.json'
        self.config_file_path = config_path

        # 预设只覆盖准星相关字段；全局设置（托盘、主题、背景等）保持当前值不变
        global_values = {key: self.config.get(key, DEFAULT_GLOBAL_CONFIG[key]) for key in GLOBAL_CONFIG_KEYS}
        self.config = self._build_runtime_config(loaded_config, global_values)

        # 更新UI
        self.update_ui_from_config()
        self.config_path_entry.setText(self.config_file_path)

        # 重新注册全局快捷键，确保切换预设后快捷键立即生效（而不必手动重新设置）
        self.setup_hotkey_shortcut()

        # 记录本次使用的预设，供下次启动时恢复（自动切换时延迟写盘，避免游戏中卡顿）
        if silent:
            self._app_state_save_timer.start()
        else:
            self.save_app_state()

        if self.overlay_window:
            # 更新准星显示
            self.overlay_window.updateConfig(self.config)
            # 不同预设的按键触发设置（开关、按键、模式）可能不同，按新预设重新注册或注销钩子
            self._sync_trigger_hook()

        # 如果准星已显示，重新显示以应用新配置
        if self.is_shown:
            self.hide_crosshair()
            self.show_crosshair()
        return True

    def save_preset(self):
        """保存预设配置"""
        self.update_config_from_ui()
        
        # 确保保存准星位置信息（相对屏幕中心的偏移）
        if self.overlay_window:
            dx, dy = self.overlay_window.get_crosshair_offset()
            self.config["position"] = {"dx": dx, "dy": dy}

        self.save_config()
        silent_ui.information(self, self.t("success"), self.format_text("config_saved", path=self.config_file_path))
    
    def delete_preset(self):
        """删除预设配置"""
        preset_name = self.preset_combo.currentText()
        if not preset_name:
            silent_ui.warning(self, self.t("warning"), self.t("select_preset"))
            return
        
        if preset_name == 'default':
            silent_ui.warning(self, self.t("warning"), self.t("cannot_delete_default"))
            return
        
        reply = QMessageBox.question(self, self.t("confirm"), self.format_text("delete_confirm", name=preset_name))
        if reply == QMessageBox.Yes:
            preset_file = self.get_config_path(preset_name)
            try:
                if os.path.exists(preset_file):
                    os.remove(preset_file)
                    self._preset_drafts.pop(preset_name, None)
                    silent_ui.information(self, self.t("success"), self.t("preset_deleted"))
                    self.update_preset_list()
                    # 显式加载 default 预设（旧版本依赖 setCurrentText 触发信号来加载，
                    # 下拉框当前项恰好已经是 default 时信号不会触发，导致删除后没有加载任何预设）
                    self._select_and_load_preset('default')
            except Exception as e:
                silent_ui.critical(self, self.t("error"), self.format_text("delete_failed", error=str(e)))
    
    def open_config_folder(self):
        """打开配置文件夹"""
        try:
            os.startfile(self.config_dir)
        except Exception as e:
            silent_ui.critical(self, self.t("error"), self.format_text("cannot_open_folder", error=str(e)))
    
    
    def _commit_slider_entry(self, entry, slider, divisor=1):
        """把输入框中手动填写的数值提交给对应滑块，让数值真正生效。

        divisor: 滑块整数值换算成输入框显示值的比例（透明度、图片缩放为100，其余为1）。
        非法输入、或数值超出滑块范围被钳制后与当前值相同（不会触发 valueChanged）时，
        都会把输入框重置为滑块当前实际生效的显示值，避免输入框显示和实际配置不一致。
        """
        text = entry.text().strip()
        try:
            display_value = float(text)
        except ValueError:
            entry.setText(str(slider.value() / divisor) if divisor != 1 else str(slider.value()))
            return
        raw_value = round(display_value * divisor)
        clamped = max(slider.minimum(), min(slider.maximum(), raw_value))
        if clamped == slider.value():
            entry.setText(str(clamped / divisor) if divisor != 1 else str(clamped))
        else:
            slider.setValue(clamped)  # 触发 valueChanged -> update_*_label -> update_crosshair()

    def update_size_label(self, value):
        """更新大小标签"""
        self.size_entry.setText(str(value))
        self.update_crosshair()
    
    def update_thickness_label(self, value):
        """更新粗细标签"""
        self.thickness_entry.setText(str(value / 10.0))
        self.update_crosshair()
    
    def update_opacity_label(self, value):
        """更新透明度标签"""
        self.opacity_entry.setText(str(value / 100.0))
        self.update_crosshair()
    
    def choose_color(self):
        """选择颜色"""
        from PySide6.QtWidgets import QColorDialog
        # 以当前颜色作为颜色对话框的初始值
        color = QColorDialog.getColor(QColor(self.config.get("color", "#FF0000")), self)
        if color.isValid():
            self.config["color"] = color.name()
            self._update_color_button_bg()
            self.update_crosshair()
    
    def toggle_crosshair(self):
        """切换准星显示/隐藏"""
        if not self.is_shown:
            self.show_crosshair()
        else:
            self.hide_crosshair()
    
    def _start_crosshair(self):
        """程序启动完成：显示准星并开始检查前台窗口。"""
        self.show_crosshair()
        self._foreground_timer.start()

    def show_crosshair(self):
        """显示准星"""
        self._hidden_outside_games = False
        is_new_overlay = self.overlay_window is None
        if is_new_overlay:
            from overlay_window_pyside6 import OverlayWindow
            self.overlay_window = OverlayWindow(self.config, self._selected_screen())
            # 拖动模式下在准星窗口按 Enter / Esc 完成拖动，与点击"正常模式"按钮效果相同
            self.overlay_window.drag_mode_exit_requested.connect(self.toggle_drag_mode)

        # 检查窗口是否已经可见，避免重复操作和激活窗口
        if self.overlay_window.isVisible():
            self.overlay_window.updateConfig(self.config)
        else:
            # 确保窗口设置了 WA_ShowWithoutActivating 属性
            self.overlay_window.setAttribute(Qt.WA_ShowWithoutActivating)
            # 使用 show() 而不是 showFullScreen() 来避免激活窗口
            self.overlay_window.show()
            self.overlay_window.updateConfig(self.config)

        # 仅在 overlay 首次创建时（即程序刚启动）按配置注册右键钩子，确保重启后
        # 已保存的右键设置立即生效。之后不能再无条件重新注册：在"按住显示"模式下，
        # show_crosshair 本身就是按下时的回调，若每次调用都重新卸载/安装底层鼠标钩子，
        # 会在右键仍被按住期间触发系统级联回调，导致钩子反复重装并最终使程序崩溃。
        if is_new_overlay:
            self._sync_trigger_hook()

        # 应用全屏自动置顶设置
        if hasattr(self.overlay_window, 'set_auto_topmost_on_fullscreen'):
            self.overlay_window.set_auto_topmost_on_fullscreen(self.config.get("auto_topmost_on_fullscreen", False))

        self.show_button.setText(self.t("hide_crosshair"))
        self.is_shown = True
        self.update_tray_tooltip()

    def hide_crosshair(self):
        """隐藏准星"""
        if self.overlay_window:
            self.overlay_window.hide()
        self.show_button.setText(self.t("show_crosshair"))
        self.is_shown = False
        self.update_tray_tooltip()
    
    def update_crosshair(self):
        """更新准星"""
        self.update_config_from_ui()
        if self.overlay_window and self.is_shown:
            self.overlay_window.updateConfig(self.config)
    
    def refresh_crosshair_display(self):
        """刷新准星显示"""
        self.update_crosshair()
    
    def center_crosshair(self):
        """将准星居中"""
        self.config["position"] = {"dx": 0, "dy": 0}
        if self.overlay_window:
            self.overlay_window.center_crosshair()
        # 只保存位置，不顺带写入其它尚未保存的改动
        self._persist_preset_keys("position")
    
    def toggle_drag_mode(self):
        """切换拖动模式"""
        if not self.is_shown:
            silent_ui.warning(self, self.t("warning"), self.t("show_crosshair_first"))
            return
        
        if self.overlay_window:
            is_drag_mode = self.overlay_window.toggleDragMode()
            if is_drag_mode:
                self.drag_button.setText(self.t("normal_mode"))
                self.drag_button.setObjectName("dragButton")
            else:
                self.drag_button.setText(self.t("drag_mode"))
                self.drag_button.setObjectName("dragButton")
                # 退出拖动模式时保存位置
                dx, dy = self.overlay_window.get_crosshair_offset()
                self.config["position"] = {"dx": dx, "dy": dy}
                self._persist_preset_keys("position")
                # 拖动结束后把焦点还给设置窗口
                if self.isVisible():
                    self.activateWindow()
    
    def save_settings(self):
        """保存设置：与"保存预设"按钮相同，都保存到当前预设文件（含拖动后的位置）。"""
        self.save_preset()
    
    # 形状值列表（顺序即下拉框显示顺序）；显示文本由语言字符串 shape_<value> 提供
    SHAPE_VALUES = SHAPE_VALUES

    def _populate_shape_combo(self):
        """按当前语言填充形状下拉框：显示翻译文本，itemData 存储实际形状值。"""
        for value in self.SHAPE_VALUES:
            self.shape_combo.addItem(self.t(f"shape_{value}"), value)

    def _refresh_shape_combo_texts(self):
        """语言切换时刷新形状下拉框各项的显示文本，保持选中值不变。"""
        for i in range(self.shape_combo.count()):
            value = self.shape_combo.itemData(i)
            self.shape_combo.setItemText(i, self.t(f"shape_{value}"))

    def _set_shape_combo_value(self, value):
        """根据实际形状值选中对应下拉项。"""
        index = self.shape_combo.findData(value)
        if index < 0:
            index = 0
        self.shape_combo.setCurrentIndex(index)

    def _get_shape_value(self):
        """获取当前选中的实际形状值（而非显示文本）。"""
        value = self.shape_combo.currentData()
        return value if value is not None else "cross"

    # 右键模式值列表（顺序即下拉框显示顺序）；显示文本由语言字符串 right_click_mode_<value> 提供
    RIGHT_CLICK_MODE_VALUES = RIGHT_CLICK_MODE_VALUES

    def _populate_right_click_mode_combo(self):
        """按当前语言填充右键模式下拉框：显示翻译文本，itemData 存储实际模式值。"""
        for value in self.RIGHT_CLICK_MODE_VALUES:
            self.right_click_mode_combo.addItem(self.t(f"right_click_mode_{value}"), value)

    def _refresh_right_click_mode_combo_texts(self):
        """语言切换时刷新右键模式下拉框各项的显示文本，保持选中值不变。"""
        for i in range(self.right_click_mode_combo.count()):
            value = self.right_click_mode_combo.itemData(i)
            self.right_click_mode_combo.setItemText(i, self.t(f"right_click_mode_{value}"))

    def _set_right_click_mode_combo_value(self, value):
        """根据实际模式值选中对应下拉项。"""
        index = self.right_click_mode_combo.findData(value)
        if index < 0:
            index = 0
        self.right_click_mode_combo.setCurrentIndex(index)

    def _get_right_click_mode_value(self):
        """获取当前选中的实际右键模式值（而非显示文本）。"""
        value = self.right_click_mode_combo.currentData()
        return value if value is not None else "click"

    # 触发按键值列表（顺序即下拉框显示顺序）；显示文本由语言字符串 trigger_button_<value> 提供
    # gamepad_ 前缀的项通过 XInput 轮询实现，其余项通过全局鼠标钩子实现
    TRIGGER_BUTTON_VALUES = TRIGGER_BUTTON_VALUES

    def _populate_trigger_button_combo(self):
        """按当前语言填充触发按键下拉框：显示翻译文本，itemData 存储实际按键值。"""
        for value in self.TRIGGER_BUTTON_VALUES:
            self.trigger_button_combo.addItem(self.t(f"trigger_button_{value}"), value)

    def _refresh_trigger_button_combo_texts(self):
        """语言切换时刷新触发按键下拉框各项的显示文本，保持选中值不变。"""
        for i in range(self.trigger_button_combo.count()):
            value = self.trigger_button_combo.itemData(i)
            self.trigger_button_combo.setItemText(i, self.t(f"trigger_button_{value}"))

    def _set_trigger_button_combo_value(self, value):
        """根据实际按键值选中对应下拉项。"""
        index = self.trigger_button_combo.findData(value)
        if index < 0:
            index = 0
        self.trigger_button_combo.setCurrentIndex(index)

    def _get_trigger_button_combo_value(self):
        """获取当前选中的实际触发按键值（而非显示文本）。"""
        value = self.trigger_button_combo.currentData()
        return value if value is not None else "right"

    def _apply_right_click_hook(self):
        """根据当前触发按键与模式，向 overlay 注册对应的全局钩子回调（自身具备幂等性，可安全重复调用）。

        触发按键分两类实现方式，二者互斥，切换时需先卸载另一种：
        - 鼠标按键（右键/侧键1/侧键2）：全局鼠标钩子（register_global_mouse_hook）
        - 手柄按键：XInput 轮询（register_gamepad_hook）
        """
        if not self.overlay_window:
            return
        trigger = self.config.get("right_click_trigger", "right")
        mode = self.config.get("right_click_mode", "click")
        is_gamepad = trigger.startswith("gamepad_")

        if mode == "hold_show":
            down, up = self._trigger_show, self._trigger_hide
        elif mode == "hold_hide":
            down, up = self._trigger_hide, self._trigger_show
        else:
            down, up = self._trigger_toggle, None

        if is_gamepad:
            self.overlay_window.unregister_global_mouse_hook()
            self.overlay_window.register_gamepad_hook(trigger, down, up)
        else:
            self.overlay_window.unregister_gamepad_hook()
            self.overlay_window.register_global_mouse_hook(down, up, trigger)

    def _outside_linked_games(self):
        """启用了"只在关联的游戏中显示"，并且当前不在游戏中。"""
        return (self.config.get("game_profiles_enabled", False) and self.config.get("game_only_show", False)
                and self._foreground_game == "")

    def _trigger_show(self):
        if not self._outside_linked_games():
            self.show_crosshair()

    def _trigger_hide(self):
        if not self._outside_linked_games():
            self.hide_crosshair()

    def _trigger_toggle(self):
        if not self._outside_linked_games():
            self.toggle_crosshair()

    def _on_foreground_check(self):
        """定时检查前台窗口：独占全屏提示、准星跟随游戏所在显示器、按游戏切换预设。"""
        try:
            window = get_foreground_window()
            if window is None:
                return
            self._check_exclusive_fullscreen(window)
            if window.pid == os.getpid():
                # 正在操作设置窗口：保持当前预设不变。离开设置窗口后重新判断一次是否在游戏中，
                # 这样在设置里手动显示的准星，切到其他程序时仍会按"只在游戏中显示"隐藏
                self._outside_checks = 0
                if self._foreground_game == "":
                    self._foreground_game = None
                return
            self._follow_game_screen(window)
            self._update_game_profile(window.exe)
        except Exception as e:
            print(f"Error while checking foreground window: {e}")

    def _update_game_profile(self, exe):
        """根据前台程序进入或离开已关联的游戏。"""
        if not self.config.get("game_profiles_enabled", False) or not exe or self._preset_switch_blocked():
            return
        preset_name = self.config["game_profiles"].get(exe)
        if preset_name is not None:
            self._outside_checks = 0
            if exe != self._foreground_game:
                self._enter_game(exe, preset_name)
        elif self._foreground_game != "":
            self._outside_checks += 1
            if self._outside_checks >= LEAVE_GAME_CHECKS:
                self._leave_games()

    def _enter_game(self, exe, preset_name):
        self._foreground_game = exe
        current = self._current_preset_name()
        if preset_name != current:
            base = self._base_preset or current
            if os.path.exists(self.get_config_path(preset_name)) and self._switch_preset(preset_name):
                self._base_preset = base
            else:
                print(f"Preset linked to {exe} is not available: {preset_name}")

        if self.config.get("game_only_show", False):
            # 恢复准星在游戏中的默认状态："按住显示"平时隐藏，"按住隐藏"平时显示，
            # 其余情况只恢复被自动隐藏的准星；用户自己隐藏的保持隐藏
            mode = self.config.get("right_click_mode") if self.config.get("right_click_shortcut") else "click"
            if mode == "hold_hide" or (mode == "click" and self._hidden_outside_games):
                self.show_crosshair()
            self._hidden_outside_games = False

    def _leave_games(self):
        self._foreground_game = ""
        self._outside_checks = 0
        if self.config.get("game_only_show", False) and self.is_shown:
            self.hide_crosshair()
            self._hidden_outside_games = True
        self._restore_base_preset()

    def _restore_base_preset(self):
        """恢复自动切换之前使用的预设。"""
        base, self._base_preset = self._base_preset, None
        if base and base != self._current_preset_name() and os.path.exists(self.get_config_path(base)):
            self._switch_preset(base)

    def _reset_game_state(self):
        """游戏关联设置改变：撤销自动切换和自动隐藏，等下一次检查时按新设置重新判断。"""
        self._foreground_game = None
        self._outside_checks = 0
        if self._hidden_outside_games:
            self.show_crosshair()
        self._restore_base_preset()

    def on_game_profiles_enabled_changed(self, state):
        """按游戏自动切换预设选项改变"""
        enabled = (state == Qt.CheckState.Checked.value)
        self.config["game_profiles_enabled"] = enabled
        self.game_profiles_button.setVisible(enabled)
        self._reset_game_state()
        self.save_app_state()

    def open_game_profiles(self):
        """打开游戏关联对话框"""
        from game_profiles_dialog import GameProfilesDialog

        dialog = GameProfilesDialog(self.config["game_profiles"], self.config["game_only_show"],
                                    self.get_available_presets(), self._current_preset_name(), self.t, self)
        if dialog.exec() == QDialog.Accepted:
            self.config["game_profiles"] = _normalize_game_profiles(dialog.profiles())
            self.config["game_only_show"] = dialog.only_show_in_games()
            self._reset_game_state()
            self.save_app_state()

    def _check_exclusive_fullscreen(self, window):
        """检测独占全屏：准星无法显示在独占全屏的画面上，退出后提示用户改用无边框窗口。"""
        if window.is_fullscreen and window.pid != os.getpid() and is_exclusive_fullscreen_active():
            # 用户主动隐藏了准星时不提示；"按住显示"平时就是隐藏的，仍需要提示
            wants_crosshair = self.is_shown or (self.config.get("right_click_shortcut", False)
                                                and self.config.get("right_click_mode") == "hold_show")
            if window.exe and wants_crosshair and window.exe not in self._exclusive_notified:
                self._exclusive_pending = window.exe
        elif self._exclusive_pending:
            exe, self._exclusive_pending = self._exclusive_pending, None
            self._exclusive_notified.add(exe)  # 每个程序每次运行只提示一次
            self._exclusive_notice_exe = exe
            self._refresh_exclusive_notice()
            if self.tray_icon is not None:
                silent_ui.tray_message(self.tray_icon, self.t("tray_title"), self.notice_label.text())

    def _refresh_exclusive_notice(self):
        """按当前语言刷新设置窗口中的独占全屏提示。"""
        if self._exclusive_notice_exe:
            self.notice_label.setText(self.format_text("exclusive_fullscreen_hint", exe=self._exclusive_notice_exe))
            self.notice_label.setVisible(True)

    def _selected_screen(self):
        """按设置返回准星应显示的屏幕；指定的显示器未连接时使用主显示器。"""
        setting = self.config.get("monitor", MONITOR_PRIMARY)
        screens = QGuiApplication.screens()
        if setting == MONITOR_FOLLOW and self.overlay_window is not None:
            # 保持在当前屏幕，等检测到游戏后再移动
            for screen in screens:
                if screen is self.overlay_window.target_screen():
                    return screen
        elif setting.startswith(MONITOR_SCREEN_PREFIX):
            for screen_id, screen in screen_ids(screens):
                if MONITOR_SCREEN_PREFIX + screen_id == setting:
                    return screen
        return QGuiApplication.primaryScreen()

    def _follow_game_screen(self, window):
        """"跟随游戏"：把准星移到全屏游戏或已关联游戏所在的显示器。"""
        if (self.config.get("monitor") != MONITOR_FOLLOW or self.overlay_window is None
                or self.overlay_window.is_drag_mode or window.exe == SHELL_PROGRAM):
            return
        if not window.is_fullscreen and window.exe not in self.config["game_profiles"]:
            return
        for screen in QGuiApplication.screens():
            # Qt 中屏幕左上角的坐标与系统的物理坐标一致（只有尺寸按缩放比例换算）
            if (screen.geometry().x(), screen.geometry().y()) == window.monitor_pos:
                self.overlay_window.set_target_screen(screen)
                return

    def _refresh_monitor_combo(self):
        """重新填充显示器下拉框（语言或显示器变化时），保持当前选中项。"""
        setting = self.config.get("monitor", MONITOR_PRIMARY)
        self.monitor_combo.blockSignals(True)
        try:
            self.monitor_combo.clear()
            self.monitor_combo.addItem(self.t("monitor_primary"), MONITOR_PRIMARY)
            self.monitor_combo.addItem(self.t("monitor_follow"), MONITOR_FOLLOW)
            for number, (screen_id, screen) in enumerate(screen_ids(QGuiApplication.screens()), 1):
                ratio = screen.devicePixelRatio()
                size = f"{round(screen.size().width() * ratio)}×{round(screen.size().height() * ratio)}"
                self.monitor_combo.addItem(f"{number}: {screen.name()} ({size})", MONITOR_SCREEN_PREFIX + screen_id)
            if self.monitor_combo.findData(setting) < 0:
                # 指定的显示器没有连接：保留这个选项，重新接上后自动恢复
                name = setting[len(MONITOR_SCREEN_PREFIX):].split("|")[0]
                self.monitor_combo.addItem(self.format_text("monitor_disconnected", name=name), setting)
            self.monitor_combo.setCurrentIndex(self.monitor_combo.findData(setting))
        finally:
            self.monitor_combo.blockSignals(False)

    def on_monitor_changed(self, index):
        """显示器选项改变"""
        self.config["monitor"] = self.monitor_combo.currentData()
        self.save_app_state()
        if self.overlay_window is not None:
            self.overlay_window.set_target_screen(self._selected_screen())

    def _on_screens_changed(self, *_args):
        """显示器接入、拔出或主显示器改变：刷新选项，并重新确定准星所在的屏幕。"""
        self._refresh_monitor_combo()
        if self.overlay_window is not None:
            self.overlay_window.set_target_screen(self._selected_screen())

    def _sync_trigger_hook(self):
        """按当前配置注册或注销"按键切换准星"使用的全局钩子（鼠标钩子 / 手柄轮询）。"""
        if not self.overlay_window:
            return
        if self.config.get("right_click_shortcut", False):
            self._apply_right_click_hook()
        else:
            self.overlay_window.unregister_global_mouse_hook()
            self.overlay_window.unregister_gamepad_hook()

    def on_shape_changed(self, shape):
        """形状改变事件"""
        self.update_control_visibility()
        self.update_crosshair()
    
    def update_control_visibility(self):
        """更新控件可见性"""
        # 空心十字控件
        is_hollow_cross = self._get_shape_value() in ["hollow_cross", "hollow_cross_dot"]
        self.hollow_cross_group.setVisible(is_hollow_cross)
        
        # 中心点大小控件只在空心十字加点时显示
        is_hollow_cross_dot = self._get_shape_value() == "hollow_cross_dot"
        
        # 控制中心点大小相关控件的可见性（在hollow_layout的第1行）
        # 第1行包含：label(0), slider(1), entry(2)
        for col in [0, 1, 2]:
            item = self.hollow_cross_group.layout().itemAtPosition(1, col)
            if item:
                widget = item.widget()
                if widget:
                    widget.setVisible(is_hollow_cross_dot)
        
        # 自定义图片控件
        is_custom_image = self._get_shape_value() == "custom_image"
        self.custom_image_group.setVisible(is_custom_image)
    
    def update_center_dot_size_label(self, value):
        """更新中心点大小标签"""
        self.center_dot_size_entry.setText(str(value))
        self.update_crosshair()
    
    def update_hollow_gap_label(self, value):
        """更新空心十字中心距离标签"""
        self.hollow_gap_entry.setText(str(value))
        self.update_crosshair()
    
    def select_custom_image(self):
        """选择自定义图片"""
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            self.t("select_image"),
            "",
            "Images (*.png *.jpg *.jpeg *.bmp);;All Files (*)"
        )
        
        if file_path:
            self.config["custom_image_path"] = file_path
            self.image_path_entry.setText(file_path)
            self.update_image_preview()
            self.update_crosshair()
    
    def update_image_scale_label(self, value):
        """更新图片缩放标签"""
        scale = value / 100.0
        self.image_scale_entry.setText(str(scale))
        self.update_image_preview()
        self.update_crosshair()
    
    def update_image_preview(self):
        """更新图片预览"""
        image_path = self.config.get("custom_image_path", "")
        if image_path and os.path.exists(image_path):
            try:
                pixmap = QPixmap(image_path)
                scale = self.image_scale_slider.value() / 100.0
                
                # 缩放图片
                scaled_pixmap = pixmap.scaled(
                    int(pixmap.width() * scale),
                    int(pixmap.height() * scale),
                    Qt.KeepAspectRatio,
                    Qt.SmoothTransformation
                )
                
                self.image_preview_label.setPixmap(scaled_pixmap)
                self.image_preview_label.setText("")
            except Exception as e:
                self.image_preview_label.setText("Error")
                print(f"加载图片预览失败: {e}")
        else:
            self.image_preview_label.setPixmap(QPixmap())
            self.image_preview_label.setText(self.t("no_image"))
    
    def on_enable_border_changed(self, state):
        """启用描边复选框改变"""
        self.config["enable_border"] = (state == Qt.CheckState.Checked.value)
        self.border_settings_button.setVisible(state == Qt.CheckState.Checked.value)
        self.update_crosshair()
    
    def open_border_settings(self):
        """打开描边设置对话框"""
        from border_settings_dialog import BorderSettingsDialog
        
        dialog = BorderSettingsDialog(self.config, self, self.language)
        result = dialog.exec()
        
        if result == QDialog.Accepted:
            self.update_crosshair()
    
    def _ask_hotkey(self, title, current):
        """弹出对话框让用户按下快捷键，返回快捷键字符串（可能为空）；取消时返回 None。"""
        from PySide6.QtWidgets import QKeySequenceEdit, QDialog, QVBoxLayout, QLabel, QPushButton
        
        # 创建自定义对话框
        dialog = QDialog(self)
        dialog.setWindowTitle(title.rstrip(":："))
        dialog.setModal(True)
        
        # 创建布局
        layout = QVBoxLayout(dialog)
        
        # 添加提示标签
        label = QLabel(self.t("hotkey_dialog_label"))
        layout.addWidget(label)
        
        # 添加快捷键编辑器
        key_edit = QKeySequenceEdit()
        key_edit.setKeySequence(QKeySequence(current))
        layout.addWidget(key_edit)
        
        # 添加确认按钮
        button_layout = QHBoxLayout()
        ok_button = QPushButton(self.t("ok"))
        cancel_button = QPushButton(self.t("cancel"))
        
        ok_button.clicked.connect(dialog.accept)
        cancel_button.clicked.connect(dialog.reject)
        
        button_layout.addStretch()
        button_layout.addWidget(ok_button)
        button_layout.addWidget(cancel_button)
        layout.addLayout(button_layout)
        
        # 显示对话框
        if dialog.exec() == QDialog.Accepted:
            return key_edit.keySequence().toString()
        return None

    def set_hotkey(self):
        """设置显示/隐藏准星的快捷键（保存在当前预设中）"""
        hotkey = self._ask_hotkey(self.t("hotkey"), self.config.get("hotkey", ""))
        if hotkey is not None:
            self._apply_hotkey(hotkey)

    def clear_hotkey(self):
        """清除快捷键"""
        self._apply_hotkey("")

    def _apply_hotkey(self, hotkey):
        self.config["hotkey"] = hotkey
        self.hotkey_button.setText(hotkey or self.t("hotkey_undefined"))
        self.setup_hotkey_shortcut()
        # 只保存快捷键，不顺带写入其它尚未保存的改动
        self._persist_preset_keys("hotkey")

    def set_next_preset_hotkey(self):
        """设置切换预设的快捷键（全局设置，切换预设时保持不变）"""
        hotkey = self._ask_hotkey(self.t("next_preset"), self.config.get("next_preset_hotkey", ""))
        if hotkey is not None:
            self._apply_next_preset_hotkey(hotkey)

    def clear_next_preset_hotkey(self):
        """清除切换预设的快捷键"""
        self._apply_next_preset_hotkey("")

    def _apply_next_preset_hotkey(self, hotkey):
        self.config["next_preset_hotkey"] = hotkey
        self.next_preset_button.setText(hotkey or self.t("hotkey_undefined"))
        self.setup_hotkey_shortcut()
        self.save_app_state()

    def _show_hotkey_error(self, hotkey_str):
        """在界面上提示快捷键注册失败（以前只 print，打包后用户完全看不到）。"""
        self._hotkey_error_text = self.format_text("hotkey_register_failed", hotkey=hotkey_str)
        self._show_error(self._hotkey_error_text)

    def _clear_hotkey_error(self):
        """清除快捷键错误提示（只清除快捷键相关的提示，不影响其它错误信息）。"""
        if self._hotkey_error_text and self.error_label.text() == self._hotkey_error_text:
            self._clear_error()
        self._hotkey_error_text = ""

    def setup_hotkey_shortcut(self):
        """按当前配置重新注册全部全局快捷键（使用Windows API）"""
        self.unregister_global_hotkey()
        failed = []
        for hotkey_id, config_key in HOTKEY_CONFIG_KEYS.items():
            hotkey_str = self.config.get(config_key, "")
            key_sequence = QKeySequence(hotkey_str) if hotkey_str else QKeySequence()
            if key_sequence.isEmpty():
                continue
            if self._register_global_hotkey(hotkey_id, key_sequence):
                print(f"Global hotkey registered: {hotkey_str}")
            else:
                # 按键不受支持，或已被其他程序（或另一个快捷键）占用
                failed.append(hotkey_str)
                print(f"Failed to register global hotkey: {hotkey_str}")
        if failed:
            self._show_hotkey_error(" / ".join(failed))
        else:
            self._clear_hotkey_error()

    def _register_global_hotkey(self, hotkey_id, key_sequence):
        """注册一个全局快捷键，成功返回 True。"""
        try:
            # 解析快捷键：只取第一个按键组合
            key_combo = key_sequence[0]
            key_modifiers = key_combo.keyboardModifiers()
            modifiers = MOD_NOREPEAT
            if key_modifiers & Qt.KeyboardModifier.ControlModifier:
                modifiers |= MOD_CONTROL
            if key_modifiers & Qt.KeyboardModifier.AltModifier:
                modifiers |= MOD_ALT
            if key_modifiers & Qt.KeyboardModifier.ShiftModifier:
                modifiers |= MOD_SHIFT
            if key_modifiers & Qt.KeyboardModifier.MetaModifier:
                modifiers |= MOD_WIN

            key_code = _qt_key_to_vk(key_combo.key())
            if key_code and ctypes.windll.user32.RegisterHotKey(int(self.winId()), hotkey_id, modifiers, key_code):
                self._registered_hotkeys.add(hotkey_id)
                return True
        except Exception as e:
            print(f"Error while setting up global hotkey: {e}")
        return False
    
    def unregister_global_hotkey(self):
        """注销全部全局快捷键"""
        try:
            for hotkey_id in self._registered_hotkeys:
                ctypes.windll.user32.UnregisterHotKey(int(self.winId()), hotkey_id)
            self._registered_hotkeys.clear()
        except Exception as e:
            print(f"注销全局快捷键出错: {e}")
    
    def nativeEvent(self, eventType, message):
        """处理原生Windows事件（用于全局快捷键）"""
        if eventType == "windows_generic_MSG":
            msg = ctypes.wintypes.MSG.from_address(message.__int__())
            if msg.message == WM_HOTKEY and msg.wParam in self._registered_hotkeys:
                if msg.wParam == HOTKEY_NEXT_PRESET:
                    self.cycle_preset()
                else:
                    self.toggle_crosshair()
                return True, 0
            if self._show_window_message and msg.message == self._show_window_message:
                # 用户再次启动了程序：显示已运行实例的设置窗口（包括已隐藏到托盘的情况）
                self.show_main_window()
                return True, 0
        return False, 0
    
    def setup_system_tray(self):
        """设置系统托盘"""
        try:
            # 创建托盘图标
            self.tray_icon = QSystemTrayIcon(self)

            # 优先使用 FAV 中的应用图标；找不到时回退为绘制的红色十字
            tray_icon = self._app_icon()
            if tray_icon is None:
                icon_pixmap = QPixmap(32, 32)
                icon_pixmap.fill(Qt.transparent)
                painter = QPainter(icon_pixmap)
                painter.setRenderHint(QPainter.Antialiasing)
                # 绘制一个十字作为图标
                painter.setPen(QPen(QColor("#FF0000"), 4))
                painter.drawLine(8, 16, 24, 16)  # 水平线
                painter.drawLine(16, 8, 16, 24)  # 垂直线
                painter.end()
                tray_icon = QIcon(icon_pixmap)
            self.tray_icon.setIcon(tray_icon)
            
            # 创建托盘菜单
            self.tray_menu = self.create_tray_menu()
            self.tray_icon.setContextMenu(self.tray_menu)
            
            # 双击托盘图标切换准星显示
            self.tray_icon.activated.connect(self.on_tray_icon_activated)
            
            # 设置工具提示
            self.update_tray_tooltip()
            
            # 显示托盘图标（"已最小化到托盘"的提示改为在窗口真正进入托盘时才显示，见 show_tray_hint）
            self.tray_icon.show()

        except Exception as e:
            print(f"设置系统托盘失败: {e}")

    def show_tray_hint(self):
        """气泡提示程序仍在系统托盘中运行；每次运行只提示一次，避免反复打扰。"""
        if self.tray_icon is None or self._tray_hint_shown:
            return
        self._tray_hint_shown = True
        silent_ui.tray_message(self.tray_icon, self.t("tray_title"), self.t("tray_minimized_msg"))

    def _remove_tray_icon(self):
        """移除并释放托盘图标。"""
        if self.tray_icon is not None:
            self.tray_icon.hide()
            self.tray_icon.deleteLater()
            self.tray_icon = None
    
    def create_tray_menu(self):
        """创建托盘菜单"""
        from PySide6.QtWidgets import QMenu
        
        menu = QMenu(self)
        
        # 显示/隐藏准星
        toggle_action = QAction(self.t("tray_toggle"), self)
        toggle_action.triggered.connect(self.toggle_crosshair)
        menu.addAction(toggle_action)
        
        menu.addSeparator()
        
        # 打开设置
        show_action = QAction(self.t("tray_open_settings"), self)
        show_action.triggered.connect(self.show_main_window)
        menu.addAction(show_action)
        
        menu.addSeparator()
        
        # 退出
        quit_action = QAction(self.t("tray_quit"), self)
        quit_action.triggered.connect(self.quit_application)
        menu.addAction(quit_action)
        
        return menu
    
    def on_tray_icon_activated(self, reason):
        """托盘图标激活事件"""
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            # 双击切换准星显示
            self.toggle_crosshair()
    
    def on_right_click_changed(self, state):
        """按键切换准星选项改变"""
        self.config["right_click_shortcut"] = (state == Qt.CheckState.Checked.value)
        self._persist_preset_keys("right_click_shortcut")
        self.trigger_button_combo.setVisible(self.config["right_click_shortcut"])
        self.right_click_mode_combo.setVisible(self.config["right_click_shortcut"])

        # 注册或注销全局钩子（鼠标按键或手柄按键）
        self._sync_trigger_hook()

    def on_trigger_button_changed(self, index):
        """触发按键改变（鼠标右键 / 鼠标侧键1&2 / 手柄各按键）"""
        self.config["right_click_trigger"] = self._get_trigger_button_combo_value()
        self._persist_preset_keys("right_click_trigger")
        # 若按键切换功能当前已启用，立即用新按键重新注册钩子
        if self.config.get("right_click_shortcut", False):
            self._apply_right_click_hook()

    def on_right_click_mode_changed(self, index):
        """触发模式改变（点击切换 / 按住显示 / 按住隐藏）"""
        self.config["right_click_mode"] = self._get_right_click_mode_value()
        self._persist_preset_keys("right_click_mode")
        # 若按键切换功能当前已启用，立即用新模式重新注册钩子
        if self.config.get("right_click_shortcut", False):
            self._apply_right_click_hook()

    def on_minimize_to_tray_changed(self, state):
        """关闭到托盘选项改变"""
        self.config["minimize_to_tray"] = (state == Qt.CheckState.Checked.value)
        self.save_app_state()

        # 根据设置初始化或移除系统托盘（若"打开时启动到托盘"仍启用则保留托盘图标）
        if self.config["minimize_to_tray"]:
            if self.tray_icon is None:
                self.setup_system_tray()
        elif not self.config.get("start_to_tray", False):
            self._remove_tray_icon()

    def on_start_to_tray_changed(self, state):
        """打开时启动到托盘选项改变"""
        self.config["start_to_tray"] = (state == Qt.CheckState.Checked.value)
        self.save_app_state()

        # 根据设置初始化或移除系统托盘（若"关闭到托盘"仍启用则保留托盘图标）
        if self.config["start_to_tray"]:
            if self.tray_icon is None:
                self.setup_system_tray()
        elif not self.config.get("minimize_to_tray", False):
            self._remove_tray_icon()

    def on_auto_topmost_changed(self, state):
        """全屏自动置顶选项改变"""
        self.config["auto_topmost_on_fullscreen"] = (state == Qt.CheckState.Checked.value)
        self.save_app_state()
        
        # 立即应用到覆盖层
        if self.overlay_window and hasattr(self.overlay_window, 'set_auto_topmost_on_fullscreen'):
            self.overlay_window.set_auto_topmost_on_fullscreen(self.config["auto_topmost_on_fullscreen"])
    
    def update_tray_tooltip(self):
        """更新托盘图标提示"""
        if self.tray_icon:
            key = "tray_tooltip_show" if self.is_shown else "tray_tooltip_hide"
            self.tray_icon.setToolTip(self.t(key))
    
    def show_main_window(self):
        """显示主窗口（从托盘隐藏或最小化状态恢复，并切到最前面）"""
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()
    
    def quit_application(self):
        """退出应用程序"""
        self._foreground_timer.stop()
        self.save_app_state()
        self.unregister_global_hotkey()
        if self.overlay_window:
            self.overlay_window.unregister_global_mouse_hook()
            self.overlay_window.unregister_gamepad_hook()
            self.overlay_window.close()
        if self.tray_icon:
            self.tray_icon.hide()
        QApplication.quit()
    
    def closeEvent(self, event):
        """关闭事件"""
        # 如果启用了关闭到托盘，则最小化而不是关闭
        if self.config.get("minimize_to_tray", False) and self.tray_icon:
            event.ignore()
            self.hide()
            self.show_tray_hint()
        else:
            # 正常关闭
            self._foreground_timer.stop()
            self.save_app_state()
            self.unregister_global_hotkey()
            if self.overlay_window:
                self.overlay_window.unregister_global_mouse_hook()
                self.overlay_window.unregister_gamepad_hook()
                self.overlay_window.close()
            if self.tray_icon:
                self.tray_icon.hide()
            event.accept()
    
    def update_config_from_ui(self):
        """从UI更新配置"""
        self.config["shape"] = self._get_shape_value()
        self.config["size"] = self.size_slider.value()
        self.config["thickness"] = self.thickness_slider.value() / 10.0
        self.config["opacity"] = self.opacity_slider.value() / 100.0
        
        # 保存自定义图片相关参数
        if self._get_shape_value() == "custom_image":
            self.config["custom_image_path"] = self.image_path_entry.text()
            self.config["custom_image_scale"] = self.image_scale_slider.value() / 100.0
        
        # 保存空心十字专用参数（直线长度/粗细已去除，统一使用上方的"大小"/"粗细"）
        if self._get_shape_value() in ["hollow_cross", "hollow_cross_dot"]:
            self.config["hollow_gap"] = self.hollow_gap_slider.value()
        
        # 保存中心点大小参数
        if self._get_shape_value() == "hollow_cross_dot":
            self.config["center_dot_size"] = self.center_dot_size_slider.value()
        
        # 保存描边参数
        self.config["enable_border"] = self.enable_border_checkbox.isChecked()
        # 描边参数在对话框中保存，这里不需要再次保存
        # 颜色由 choose_color 直接写入 self.config["color"]（不再从按钮样式表反向解析）

    def update_ui_from_config(self):
        """从配置更新UI"""
        # 暂时屏蔽信号，避免在刷新过程中触发保存、重新注册钩子等副作用；
        # 需要的后续操作（如同步按键触发钩子）由调用方显式完成
        blocked_widgets = [
            self.shape_combo, self.size_slider, self.thickness_slider, self.opacity_slider,
            self.hollow_gap_slider, self.center_dot_size_slider, self.image_scale_slider,
            self.enable_border_checkbox, self.language_combo, self.control_opacity_slider,
            self.right_click_checkbox, self.right_click_mode_combo, self.trigger_button_combo,
            self.minimize_to_tray_checkbox, self.start_to_tray_checkbox, self.auto_topmost_checkbox,
            self.theme_combo, self.bg_opacity_slider, self.game_profiles_checkbox,
        ]
        for widget in blocked_widgets:
            widget.blockSignals(True)

        try:
            # 更新静态标签和标题
            self.title_label.setText(self.t("title"))
            self.author_label.setText(self.t("author"))
            self.lang_label.setText(self.t("language"))
            
            # 更新 GroupBox 标题
            self.config_group.setTitle(self.t("config_management"))
            self.settings_group.setTitle(self.t("crosshair_settings"))
            self.custom_image_group.setTitle(self.t("custom_image"))
            self.hollow_cross_group.setTitle(self.t("hollow_cross_settings"))
            
            # 更新配置管理区域的标签
            self.preset_config_label.setText(self.t("preset_config"))
            self.config_location_label.setText(self.t("config_location"))
            self.browse_config_dir_button.setText(self.t("browse"))
            
            # 更新按钮文本
            self.new_preset_button.setText(self.t("new_preset"))
            self.load_preset_button.setText(self.t("load_preset"))
            self.save_preset_button.setText(self.t("save_preset"))
            self.delete_preset_button.setText(self.t("delete_preset"))
            self.open_folder_button.setText(self.t("open_folder"))
            
            # 更新设置区域的所有标签
            self.shape_label.setText(self.t("shape"))
            self.size_label.setText(self.t("size"))
            self.thickness_label.setText(self.t("thickness"))
            self.opacity_label.setText(self.t("opacity"))
            self.color_label.setText(self.t("color"))
            self.enable_border_checkbox.setText(self.t("enable_border"))
            
            # 更新自定义图片区域标签
            self.image_path_label.setText(self.t("image_path"))
            self.image_scale_label.setText(self.t("image_scale"))
            
            # 更新其他按钮文本
            self.select_image_button.setText(self.t("select_image"))
            self.color_button.setToolTip(self.t("choose_color"))
            self.hotkey_button.setToolTip(self.t("hotkey_hint"))
            self.clear_hotkey_button.setText(self.t("clear_hotkey"))
            
            # 更新图片预览标签
            if not self.config.get("custom_image_path", ""):
                self.image_preview_label.setText(self.t("no_image"))
            
            # 更新按钮和复选框文本
            self.right_click_checkbox.setText(self.t("right_click_toggle"))
            self.right_click_checkbox.setToolTip(self.t("right_click_warning"))
            self.right_click_checkbox.setChecked(self.config.get("right_click_shortcut", False))
            self._refresh_trigger_button_combo_texts()
            self._set_trigger_button_combo_value(self.config.get("right_click_trigger", "right"))
            self.trigger_button_combo.setVisible(self.config.get("right_click_shortcut", False))
            self._refresh_right_click_mode_combo_texts()
            self._set_right_click_mode_combo_value(self.config.get("right_click_mode", "click"))
            self.right_click_mode_combo.setVisible(self.config.get("right_click_shortcut", False))
            self.minimize_to_tray_checkbox.setText(self.t("minimize_to_tray"))
            self.minimize_to_tray_checkbox.setChecked(self.config.get("minimize_to_tray", False))
            self.start_to_tray_checkbox.setText(self.t("start_to_tray"))
            self.start_to_tray_checkbox.setChecked(self.config.get("start_to_tray", False))
            self.auto_topmost_checkbox.setText(self.t("auto_topmost_on_fullscreen"))
            self.auto_topmost_checkbox.setToolTip(self.t("auto_topmost_hint"))
            self.auto_topmost_checkbox.setChecked(self.config.get("auto_topmost_on_fullscreen", False))
            self.game_profiles_checkbox.setText(self.t("game_auto_switch"))
            self.game_profiles_checkbox.setToolTip(self.t("game_auto_switch_hint"))
            self.game_profiles_checkbox.setChecked(self.config.get("game_profiles_enabled", False))
            self.game_profiles_button.setText(self.t("game_profiles_button"))
            self.copy_share_code_button.setText(self.t("copy_share_code"))
            self.import_share_code_button.setText(self.t("import_share_code"))
            self.monitor_label.setText(self.t("monitor"))
            self.monitor_combo.setToolTip(self.t("monitor_hint"))
            self._refresh_monitor_combo()
            self._refresh_exclusive_notice()
            self.border_settings_button.setText(self.t("border_settings"))
            self.warning_label.setText(self.t("right_click_warning"))
            # 更新界面背景展开框文本
            arrow = "▼" if self.bg_toggle_button.isChecked() else "▶"
            self.bg_toggle_button.setText(f"{self.t('ui_background')} {arrow}")
            self.bg_group.setTitle(self.t("ui_background"))
            self.bg_opacity_label.setText(self.t("bg_opacity"))
            self.bg_opacity_slider.setValue(int(round(self.config.get("ui_bg_opacity", 0.15) * 100)))
            self.select_bg_button.setText(self.t("select_bg_image"))
            self.clear_bg_button.setText(self.t("clear_bg"))
            
            # 更新显示/隐藏按钮文本
            if self.is_shown:
                self.show_button.setText(self.t("hide_crosshair"))
            else:
                self.show_button.setText(self.t("show_crosshair"))
            
            # 更新位置按钮文本
            self.center_button.setText(self.t("center"))
            if self.overlay_window is not None and self.overlay_window.is_drag_mode:
                self.drag_button.setText(self.t("normal_mode"))
            else:
                self.drag_button.setText(self.t("drag_mode"))
            
            # 更新形状：刷新各项翻译文本并按实际值选中
            self._refresh_shape_combo_texts()
            shape = self.config.get("shape", "cross")
            self._set_shape_combo_value(shape)
            
            # 更新大小
            size = int(self.config.get("size", 20))
            self.size_slider.setValue(size)
            self.size_entry.setText(str(size))
            
            # 更新粗细（支持小数点，滑块内部按 0.1 粒度存储）
            thickness = float(self.config.get("thickness", 2))
            self.thickness_slider.setValue(round(thickness * 10))
            self.thickness_entry.setText(str(thickness))
            
            # 更新透明度
            opacity = float(self.config.get("opacity", 0.8))
            self.opacity_slider.setValue(round(opacity * 100))  # 用 round：0.57 * 100 = 56.99…
            self.opacity_entry.setText(str(opacity))
            
            # 更新颜色
            self._update_color_button_bg()
            
            # 更新描边设置
            self.enable_border_checkbox.setChecked(self.config.get("enable_border", False))
            self.border_settings_button.setVisible(self.config.get("enable_border", False))
            
            # 更新空心十字专用设置（直线长度/粗细已去除，统一使用上方的"大小"/"粗细"）
            hollow_gap = self.config.get("hollow_gap", 0)
            self.hollow_gap_slider.setValue(hollow_gap)
            self.hollow_gap_entry.setText(str(hollow_gap))
            self.hollow_gap_label.setText(self.t("hollow_gap"))

            # 更新中心点大小设置
            center_dot_size = self.config.get("center_dot_size", 3)
            self.center_dot_size_slider.setValue(center_dot_size)
            self.center_dot_size_entry.setText(str(center_dot_size))
            self.center_dot_size_label.setText(self.t("center_dot_size"))
            
            # 更新快捷键设置
            hotkey = self.config.get("hotkey", "")
            self.hotkey_label.setText(self.t("hotkey"))
            self.hotkey_button.setText(hotkey if hotkey else self.t("hotkey_undefined"))
            self.next_preset_label.setText(self.t("next_preset"))
            self.next_preset_button.setText(self.config.get("next_preset_hotkey") or self.t("hotkey_undefined"))
            self.next_preset_button.setToolTip(self.t("next_preset_hint"))
            self.clear_next_preset_button.setText(self.t("clear_hotkey"))

            # 更新位置、保存按钮与主题相关文本
            self.position_label.setText(self.t("position"))
            self.save_button.setText(self.t("save_current"))
            self.theme_label.setText(self.t("theme"))
            # 主题下拉框各项文本随语言刷新（保持当前选中项不变）
            theme_item_keys = ["theme_auto", "theme_light", "theme_dark", "theme_custom"]
            for i, key in enumerate(theme_item_keys):
                if i < self.theme_combo.count():
                    self.theme_combo.setItemText(i, self.t(key))
            theme = self.config.get("theme", "auto")
            self.theme_combo.setCurrentIndex(THEME_VALUES.index(theme) if theme in THEME_VALUES else 0)

            # 更新语言下拉框
            self.language_combo.setCurrentText(self.language)
            
            # 更新控件可见性
            self.update_control_visibility()
            
            # 更新自定义图片设置
            self.image_path_entry.setText(self.config.get("custom_image_path", ""))
            image_scale = self.config.get("custom_image_scale", 1.0)
            self.image_scale_slider.setValue(round(image_scale * 100))
            self.image_scale_entry.setText(str(image_scale))
            self.update_image_preview()

            # 更新控件不透明度滑块与标签
            self.control_opacity_label.setText(self.t("control_opacity"))
            if "ui_control_opacity" in self.config:
                raw_control_opacity = self.config["ui_control_opacity"]
                control_opacity = _sanitize_control_opacity(raw_control_opacity)
                # 存储值无效（非数字/NaN/越界）时回退默认并提示"无效值已重置"
                if not _is_valid_control_opacity(raw_control_opacity):
                    self.config["ui_control_opacity"] = control_opacity
                    self._show_error(self.t("control_opacity_reset"))
            else:
                # 配置缺失时使用默认值（不视为无效，无需提示）
                control_opacity = DEFAULT_CONTROL_OPACITY
            self.control_opacity_slider.setValue(int(control_opacity * 100))

        finally:
            # 恢复信号
            for widget in blocked_widgets:
                widget.blockSignals(False)

    def _connect_system_theme_signal(self):
        """系统切换浅色/深色时，"自动"和"自定义"主题实时跟随（Qt 6.5+）。"""
        hints = QGuiApplication.styleHints()
        signal = getattr(hints, "colorSchemeChanged", None)
        if signal is not None:
            signal.connect(self._on_system_color_scheme_changed)

    def _on_system_color_scheme_changed(self, *_args):
        if self.config.get("theme", "auto") in ("auto", "custom"):
            self.apply_theme()

    def apply_theme(self):
        """应用当前主题到整个界面。"""
        effective = get_effective_theme(self.config)
        # 从 config 读取控件不透明度并钳制后传入 QSS 生成器
        control_opacity = _sanitize_control_opacity(
            self.config.get("ui_control_opacity", DEFAULT_CONTROL_OPACITY)
        )
        qss = generate_qss(effective, control_opacity=control_opacity)
        # 应用到中央部件及其子部件
        central = self.centralWidget()
        if central is not None:
            central.setStyleSheet(qss)
        # 同步背景图给 central widget
        if hasattr(central, 'set_background'):
            central.set_background(
                self.config.get("ui_bg_enabled", False),
                self.config.get("ui_bg_image", ""),
                self.config.get("ui_bg_opacity", 0.15)
            )

    def on_theme_changed(self, index):
        """主题下拉框改变。"""
        self.config["theme"] = THEME_VALUES[index] if 0 <= index < len(THEME_VALUES) else "auto"
        # 选择"自定义"时：展开界面背景区并启用背景图
        if self.config["theme"] == "custom":
            self.bg_toggle_button.setChecked(True)
            self.config["ui_bg_enabled"] = True
        # 主题与背景属于全局设置，只写入 app_state.json
        self.save_app_state()
        if self.config["theme"] == "custom":
            # 如果还没有背景图，提示用户选择
            if not self.config.get("ui_bg_image") or not os.path.exists(self.config["ui_bg_image"]):
                silent_ui.information(self, self.t("ui_background"), self.t("select_bg_image"))
        self.apply_theme()

    def on_bg_toggle(self, checked):
        """界面背景展开/折叠。"""
        self.bg_group.setVisible(checked)
        arrow = "▼" if checked else "▶"
        self.bg_toggle_button.setText(f"{self.t('ui_background')} {arrow}")

    def on_bg_opacity_changed(self, value):
        """背景不透明度改变。

        只更新背景图的绘制透明度（QSS 与它无关，不必重新生成整套样式表）；
        拖动滑块会连续触发，写盘用定时器延迟合并为一次。
        """
        self.config["ui_bg_opacity"] = value / 100.0
        central = self.centralWidget()
        if hasattr(central, "set_background_opacity"):
            central.set_background_opacity(self.config["ui_bg_opacity"])
        self._app_state_save_timer.start()

    def on_control_opacity_changed(self, value):
        """控件不透明度改变：value/100 → 钳制 [0,1] → 写入 config → 持久化 → 重新应用主题。

        持久化失败时（Req 2.5）：保留上次成功持久化的值，通过 error_label 显示保存失败提示，
        不弹模态框、不使 UI 崩溃。
        """
        # 记录上次成功持久化的值，便于持久化失败时回滚
        previous_value = self.config.get("ui_control_opacity", DEFAULT_CONTROL_OPACITY)
        new_value = _clamp01(value / 100.0)
        self.config["ui_control_opacity"] = new_value

        # 控件不透明度属于全局设置，持久化到 app_state.json
        if self.save_app_state():
            # 持久化成功：清除历史错误提示并应用主题
            self._clear_error()
            self.apply_theme()
        else:
            # 持久化失败：回滚为上次成功持久化的值，并显示非阻塞错误提示
            self.config["ui_control_opacity"] = previous_value
            self._show_error(self.t("save_failed"))

    def select_bg_image(self):
        """选择背景图片,弹出裁剪对话框。"""
        from PySide6.QtWidgets import QFileDialog
        file_path, _ = QFileDialog.getOpenFileName(
            self, self.t("select_bg_image"), "",
            "Images (*.png *.jpg *.jpeg *.bmp);;All Files (*)"
        )
        if not file_path:
            return
        pixmap = QPixmap(file_path)
        if pixmap.isNull():
            return
        dlg = BackgroundCropDialog(pixmap, self, self.language)
        if dlg.exec() == QDialog.Accepted:
            cropped = dlg.get_cropped_pixmap()
            if cropped is not None and not cropped.isNull():
                # 背景图属于全局设置：保存到 APPDATA 应用目录（不随预设目录变化）
                bg_path = os.path.join(self.app_data_dir, "bg.png")
                cropped.save(bg_path, "PNG")
                self.config["ui_bg_image"] = bg_path
                self.config["ui_bg_enabled"] = True
                self.save_app_state()
                self.apply_theme()

    def clear_bg_image(self):
        """清除背景图片。"""
        self.config["ui_bg_enabled"] = False
        self.save_app_state()
        self.apply_theme()

    def _update_color_button_bg(self):
        """更新颜色按钮：背景显示当前颜色，文字为颜色值（保留主题边框）。"""
        c = self.config.get('color', '#FF0000')
        self.color_button.setText(c)
        # 按背景亮度选择黑/白文字，保证颜色值在任何背景上都看得清
        qc = QColor(c)
        luminance = 0.299 * qc.red() + 0.587 * qc.green() + 0.114 * qc.blue()
        text_color = "#000000" if luminance > 140 else "#FFFFFF"
        # 仅设置背景色和文字色，QSS 提供 border
        self.color_button.setStyleSheet(
            f"QPushButton#colorButton {{ background-color: {c}; color: {text_color}; }}"
        )



class ThemedBackgroundWidget(QWidget):
    """带背景图片绘制能力的中央部件。"""

    def __init__(self, main_window=None):
        super().__init__()
        self.main_window = main_window
        self._bg_enabled = False
        self._bg_image_path = ""
        self._bg_opacity = 0.15
        self._bg_pixmap = None
        self._bg_cache_key = None      # (图片路径, 修改时间)：只有图片变化时才重新从磁盘读取
        self._scaled_bg = None         # 按当前部件尺寸缩放后的背景图缓存
        self._scaled_bg_size = None
        # 让 QWidget 绘制 QSS 样式表中的背景色（否则只有子控件变色）
        self.setAttribute(Qt.WA_StyledBackground, True)

    def set_background(self, enabled, image_path, opacity):
        """设置背景图。"""
        self._bg_enabled = enabled
        self._bg_image_path = image_path
        self._bg_opacity = opacity

        cache_key = None
        if enabled and image_path:
            try:
                cache_key = (image_path, os.path.getmtime(image_path))
            except OSError:
                cache_key = None
        if cache_key != self._bg_cache_key:
            # 背景图（路径或文件内容）变化时才重新加载；更换背景会覆盖同名的 bg.png，所以要比较修改时间
            self._bg_cache_key = cache_key
            self._bg_pixmap = QPixmap(image_path) if cache_key else None
            self._scaled_bg = None
        self.update()

    def set_background_opacity(self, opacity):
        """只修改背景图透明度（拖动滑块时调用，无需重新加载或缩放图片）。"""
        self._bg_opacity = opacity
        self.update()

    def paintEvent(self, event):
        """先画背景图(带透明度),再交给父类画控件。"""
        if self._bg_enabled and self._bg_pixmap is not None and not self._bg_pixmap.isNull():
            # 缩放结果按尺寸缓存，避免每次重绘都做一次平滑缩放
            if self._scaled_bg is None or self._scaled_bg_size != self.size():
                self._scaled_bg = self._bg_pixmap.scaled(
                    self.width(), self.height(),
                    Qt.KeepAspectRatioByExpanding,
                    Qt.SmoothTransformation
                )
                self._scaled_bg_size = self.size()
            painter = QPainter(self)
            painter.setOpacity(self._bg_opacity)
            # 居中铺满
            x = (self.width() - self._scaled_bg.width()) // 2
            y = (self.height() - self._scaled_bg.height()) // 2
            painter.drawPixmap(x, y, self._scaled_bg)
            painter.end()
        super().paintEvent(event)
