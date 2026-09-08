#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import ctypes
from ctypes import wintypes
from PySide6.QtWidgets import QWidget, QApplication
from PySide6.QtCore import Qt, QTimer, QPoint
from PySide6.QtGui import QPainter, QColor, QBrush, QPen, QImage, QPixmap

# Windows API 钩子相关
WH_MOUSE_LL = 14
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_XBUTTONDOWN = 0x020B
WM_XBUTTONUP = 0x020C
XBUTTON1 = 0x0001  # 鼠标侧键1（通常为"后退"）
XBUTTON2 = 0x0002  # 鼠标侧键2（通常为"前进"）
HC_ACTION = 0

# 定义鼠标钩子结构
class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", wintypes.POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t)
    ]

# 全局鼠标钩子变量
mouse_hook = None
MOUSE_HOOK_CALLBACK = ctypes.CFUNCTYPE(
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.POINTER(MSLLHOOKSTRUCT)
)

# 全局按键回调函数：按下时触发 down 回调，松开时触发 up 回调（up 回调可为 None，
# 用于"点击切换"模式；down+up 都设置时用于"按住显示/按住隐藏"模式）
global_right_down_callback = None
global_right_up_callback = None
# 当前监听的鼠标按键："right" / "mouse_x1" / "mouse_x2"
global_trigger_button = "right"

# 保存回调函数引用，防止被垃圾回收
mouse_hook_callback_ref = None

def mouse_hook_proc(nCode, wParam, lParam):
    """鼠标钩子回调函数"""
    global global_right_down_callback, global_right_up_callback, global_trigger_button

    try:
        if nCode >= 0:
            is_down = is_up = False
            button = global_trigger_button

            if button == "right":
                is_down = wParam == WM_RBUTTONDOWN
                is_up = wParam == WM_RBUTTONUP
            elif button in ("mouse_x1", "mouse_x2") and wParam in (WM_XBUTTONDOWN, WM_XBUTTONUP):
                # 具体是侧键1还是侧键2，由 mouseData 的高位字（HIWORD）区分
                xbutton = (lParam.contents.mouseData >> 16) & 0xFFFF
                target = XBUTTON1 if button == "mouse_x1" else XBUTTON2
                if xbutton == target:
                    is_down = wParam == WM_XBUTTONDOWN
                    is_up = wParam == WM_XBUTTONUP

            # 使用 QTimer 延迟执行，避免在钩子回调中直接调用
            if is_down and global_right_down_callback:
                QTimer.singleShot(0, global_right_down_callback)
            elif is_up and global_right_up_callback:
                QTimer.singleShot(0, global_right_up_callback)

        # 继续传递事件（不拦截）
        return ctypes.windll.user32.CallNextHookEx(mouse_hook, nCode, wParam, lParam)
    except:
        # 出错时继续传递事件
        return ctypes.windll.user32.CallNextHookEx(mouse_hook, nCode, wParam, lParam)


# XInput 手柄按键相关（Windows 没有像鼠标/键盘那样的全局钩子机制，
# 只能通过轮询 XInputGetState 读取按键状态，检测按下/松开的边沿变化）
class XINPUT_GAMEPAD(ctypes.Structure):
    _fields_ = [
        ("wButtons", ctypes.c_ushort),
        ("bLeftTrigger", ctypes.c_ubyte),
        ("bRightTrigger", ctypes.c_ubyte),
        ("sThumbLX", ctypes.c_short),
        ("sThumbLY", ctypes.c_short),
        ("sThumbRX", ctypes.c_short),
        ("sThumbRY", ctypes.c_short),
    ]

class XINPUT_STATE(ctypes.Structure):
    _fields_ = [
        ("dwPacketNumber", ctypes.c_ulong),
        ("Gamepad", XINPUT_GAMEPAD),
    ]

# wButtons 位掩码（不含 LT/RT，二者是模拟量，通过 bLeftTrigger/bRightTrigger 判断阈值）
GAMEPAD_BUTTON_MASKS = {
    "gamepad_dpad_up": 0x0001,
    "gamepad_dpad_down": 0x0002,
    "gamepad_dpad_left": 0x0004,
    "gamepad_dpad_right": 0x0008,
    "gamepad_start": 0x0010,
    "gamepad_back": 0x0020,
    "gamepad_ls": 0x0040,
    "gamepad_rs": 0x0080,
    "gamepad_lb": 0x0100,
    "gamepad_rb": 0x0200,
    "gamepad_a": 0x1000,
    "gamepad_b": 0x2000,
    "gamepad_x": 0x4000,
    "gamepad_y": 0x8000,
}
GAMEPAD_TRIGGER_THRESHOLD = 100  # bLeftTrigger/bRightTrigger 取值 0-255，超过此值视为按下

_xinput_dll = None

def _get_xinput_dll():
    """加载 XInput 动态库，按新到旧尝试几个可能存在的版本，全部失败返回 None（如系统无手柄驱动）。"""
    global _xinput_dll
    if _xinput_dll is None:
        for name in ("xinput1_4.dll", "xinput1_3.dll", "xinput9_1_0.dll"):
            try:
                _xinput_dll = ctypes.windll.LoadLibrary(name)
                break
            except OSError:
                continue
    return _xinput_dll

def _read_gamepad_state(user_index=0):
    """读取 0 号手柄状态，返回 (wButtons, bLeftTrigger, bRightTrigger)；手柄未连接或读取失败返回 None。"""
    dll = _get_xinput_dll()
    if not dll:
        return None
    state = XINPUT_STATE()
    if dll.XInputGetState(user_index, ctypes.byref(state)) != 0:  # 非 ERROR_SUCCESS
        return None
    gamepad = state.Gamepad
    return (gamepad.wButtons, gamepad.bLeftTrigger, gamepad.bRightTrigger)


class GamepadButtonPoller:
    """通过定时轮询 XInput 检测手柄按键按下/松开的边沿变化，触发 down/up 回调。"""

    def __init__(self, interval_ms=30):
        self.timer = QTimer()
        self.timer.timeout.connect(self._poll)
        self.interval_ms = interval_ms
        self.button = None
        self.down_callback = None
        self.up_callback = None
        self._pressed = False

    def start(self, button, down_callback, up_callback=None):
        """开始监听指定按键。若已在监听同一按键和回调，直接跳过，避免重复重装。"""
        if self.timer.isActive() and self.button == button and \
                self.down_callback == down_callback and self.up_callback == up_callback:
            return
        self.button = button
        self.down_callback = down_callback
        self.up_callback = up_callback
        self._pressed = False
        self.timer.start(self.interval_ms)

    def stop(self):
        self.timer.stop()
        self.button = None
        self.down_callback = None
        self.up_callback = None
        self._pressed = False

    def _poll(self):
        if not self.button:
            return
        state = _read_gamepad_state(0)
        if state is None:
            return
        w_buttons, left_trigger, right_trigger = state

        if self.button == "gamepad_lt":
            is_pressed = left_trigger >= GAMEPAD_TRIGGER_THRESHOLD
        elif self.button == "gamepad_rt":
            is_pressed = right_trigger >= GAMEPAD_TRIGGER_THRESHOLD
        else:
            mask = GAMEPAD_BUTTON_MASKS.get(self.button, 0)
            is_pressed = bool(w_buttons & mask)

        if is_pressed and not self._pressed:
            self._pressed = True
            if self.down_callback:
                self.down_callback()
        elif not is_pressed and self._pressed:
            self._pressed = False
            if self.up_callback:
                self.up_callback()


class OverlayWindow(QWidget):
    def __init__(self, config):
        super().__init__()
        self.config = config
        
        # 拖动相关变量
        self.is_drag_mode = False
        self.is_dragging = False
        self.drag_start_pos = QPoint()
        self.crosshair_pos = None  # 准星的当前位置
        
        # 右键回调函数
        self.right_click_callback = None

        # 手柄按键轮询器（懒创建，仅在启用手柄触发时才需要）
        self.gamepad_poller = None

        # 设置窗口属性
        self.setWindowFlags(
            Qt.FramelessWindowHint |  # 无边框
            Qt.WindowStaysOnTopHint |  # 置顶
            Qt.Tool  # 工具窗口
        )
        
        # 设置窗口透明
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        
        # 设置全屏
        self.showFullScreen()
        
        # 初始化鼠标穿透
        self.setMouseTracking(False)
        self.setWindowFlag(Qt.WindowTransparentForInput, True)
        
        # 定时器用于重绘
        self.timer = QTimer()
        self.timer.timeout.connect(self.update)
        self.timer.start(50)  # 20 FPS
        
        # 全屏自动置顶检测
        self.auto_topmost_on_fullscreen = False
        self.last_fullscreen_hwnd = 0
        self.fullscreen_timer = QTimer()
        self.fullscreen_timer.timeout.connect(self._check_and_topmost_on_fullscreen)
    
    def set_auto_topmost_on_fullscreen(self, enabled):
        """启用或禁用全屏自动置顶检测。

        当检测到前台切换到一个覆盖整个屏幕的窗口(例如无边框全屏游戏)时,
        通过 SetWindowPos 强制把准星窗口重新提到最顶层,避免被游戏遮挡。

        注意:对 D3D 独占全屏无效(硬件级独占显示器)。
        """
        self.auto_topmost_on_fullscreen = enabled
        if enabled:
            self.fullscreen_timer.start(1000)  # 每秒检查一次,开销极小
        else:
            self.fullscreen_timer.stop()
            self.last_fullscreen_hwnd = 0
    
    def _check_and_topmost_on_fullscreen(self):
        """检测前台全屏窗口并自动重新置顶准星。"""
        if not self.auto_topmost_on_fullscreen or not self.isVisible():
            return
        try:
            user32 = ctypes.windll.user32
            hwnd = user32.GetForegroundWindow()
            if not hwnd:
                return
            
            # 排除准星窗口自身
            try:
                if hwnd == int(self.winId()):
                    return
            except Exception:
                pass
            
            # 获取前台窗口矩形
            rect = wintypes.RECT()
            if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return
            
            # 主屏幕尺寸
            sw = user32.GetSystemMetrics(0)  # SM_CXSCREEN
            sh = user32.GetSystemMetrics(1)  # SM_CYSCREEN
            
            # 判断是否覆盖整个主屏幕(允许少量边距误差)
            is_fullscreen = (rect.left <= 0 and rect.top <= 0 and
                             rect.right >= sw and rect.bottom >= sh)
            
            if is_fullscreen and hwnd != self.last_fullscreen_hwnd:
                # 前台切换到一个新的全屏窗口,强制把准星提到最顶层
                my_hwnd = int(self.winId())
                # HWND_TOPMOST = -1
                # SWP_NOMOVE=0x0002 | SWP_NOSIZE=0x0001 | SWP_NOACTIVATE=0x0010 | SWP_SHOWWINDOW=0x0040
                user32.SetWindowPos(my_hwnd, -1, 0, 0, 0, 0,
                                    0x0002 | 0x0001 | 0x0010 | 0x0040)
                self.last_fullscreen_hwnd = hwnd
            elif not is_fullscreen:
                # 退出全屏,重置记录,下次进入全屏会再次触发
                self.last_fullscreen_hwnd = 0
        except Exception as e:
            print(f"全屏置顶检测出错: {e}")
    
    def updateConfig(self, config):
        """更新配置"""
        self.config = config
        # 重置crosshair_pos，让准星位置跟随配置
        self.crosshair_pos = None
        self.update()
    
    def center_crosshair(self):
        """将准星居中"""
        screen_size = QApplication.primaryScreen().size()
        self.crosshair_pos = QPoint(screen_size.width() // 2, screen_size.height() // 2)
        self.config["position"] = {"x": "center", "y": "center"}
        self.update()
    
    def draw_cross(self, painter, center, size, thickness, color):
        """绘制十字准星"""
        # 如果启用描边，先绘制描边
        if self.config.get("enable_border", False):
            border_color = QColor(self.config.get("border_color", "#000000"))
            border_opacity = self.config.get("border_opacity", 1.0)
            border_thickness = self.config.get("border_thickness", 1)
            border_color.setAlphaF(border_opacity)
            painter.setPen(QPen(border_color, thickness + border_thickness * 2))
            painter.drawLine(center[0] - size, center[1], center[0] + size, center[1])  # 水平线
            painter.drawLine(center[0], center[1] - size, center[0], center[1] + size)  # 垂直线
        
        # 绘制主体
        painter.setPen(QPen(color, thickness))
        painter.drawLine(center[0] - size, center[1], center[0] + size, center[1])  # 水平线
        painter.drawLine(center[0], center[1] - size, center[0], center[1] + size)  # 垂直线
    
    def draw_dot(self, painter, center, size, color):
        """绘制圆点准星"""
        # 如果启用描边，先绘制描边
        if self.config.get("enable_border", False):
            border_color = QColor(self.config.get("border_color", "#000000"))
            border_opacity = self.config.get("border_opacity", 1.0)
            border_thickness = self.config.get("border_thickness", 1)
            border_color.setAlphaF(border_opacity)
            border_size = size + border_thickness * 2
            painter.setPen(QPen(border_color, 1))
            painter.setBrush(QBrush(border_color))
            painter.drawEllipse(center[0] - border_size//2, center[1] - border_size//2, border_size, border_size)
        
        # 绘制主体
        painter.setPen(QPen(color, 1))
        painter.setBrush(QBrush(color))
        # 修正：drawEllipse的参数是左上角坐标，需要减去一半的尺寸让中心点对齐
        painter.drawEllipse(center[0] - size//2, center[1] - size//2, size, size)
    
    def draw_square(self, painter, center, size, color):
        """绘制方块准星"""
        # 如果启用描边，先绘制描边
        if self.config.get("enable_border", False):
            border_color = QColor(self.config.get("border_color", "#000000"))
            border_opacity = self.config.get("border_opacity", 1.0)
            border_thickness = self.config.get("border_thickness", 1)
            border_color.setAlphaF(border_opacity)
            border_size = size + border_thickness * 2
            painter.setPen(QPen(border_color, 1))
            painter.setBrush(QBrush(border_color))
            painter.drawRect(center[0] - border_size//2, center[1] - border_size//2, border_size, border_size)
        
        # 绘制主体
        painter.setPen(QPen(color, 2))
        painter.setBrush(QBrush(color))
        painter.drawRect(center[0] - size//2, center[1] - size//2, size, size)
    
    def draw_circle(self, painter, center, size, thickness, color):
        """绘制圆圈准星"""
        # 如果启用描边，先绘制描边
        if self.config.get("enable_border", False):
            border_color = QColor(self.config.get("border_color", "#000000"))
            border_opacity = self.config.get("border_opacity", 1.0)
            border_thickness = self.config.get("border_thickness", 1)
            border_color.setAlphaF(border_opacity)
            painter.setPen(QPen(border_color, thickness + border_thickness * 2))
            painter.setBrush(QBrush(Qt.transparent))
            painter.drawEllipse(center[0] - size//2, center[1] - size//2, size, size)
        
        # 绘制主体
        painter.setPen(QPen(color, thickness))
        painter.setBrush(QBrush(Qt.transparent))
        # 修正：drawEllipse的参数是左上角坐标，需要减去一半的尺寸让中心点对齐
        painter.drawEllipse(center[0] - size//2, center[1] - size//2, size, size)
    
    def draw_hollow_cross(self, painter, center, gap_size, line_length, line_thickness, color):
        """绘制空心十字准星"""
        # 如果启用描边，先绘制描边
        if self.config.get("enable_border", False):
            border_color = QColor(self.config.get("border_color", "#000000"))
            border_opacity = self.config.get("border_opacity", 1.0)
            border_thickness = self.config.get("border_thickness", 1)
            border_color.setAlphaF(border_opacity)
            painter.setPen(QPen(border_color, line_thickness + border_thickness * 2))
            
            # 绘制四段分离的直线（描边）
            painter.drawLine(center[0], center[1] - gap_size, center[0], center[1] - gap_size - line_length)
            painter.drawLine(center[0], center[1] + gap_size, center[0], center[1] + gap_size + line_length)
            painter.drawLine(center[0] - gap_size, center[1], center[0] - gap_size - line_length, center[1])
            painter.drawLine(center[0] + gap_size, center[1], center[0] + gap_size + line_length, center[1])
        
        # 绘制主体
        painter.setPen(QPen(color, line_thickness))
        
        # 绘制四段分离的直线
        # 上半部分
        painter.drawLine(center[0], center[1] - gap_size, center[0], center[1] - gap_size - line_length)
        # 下半部分
        painter.drawLine(center[0], center[1] + gap_size, center[0], center[1] + gap_size + line_length)
        # 左半部分
        painter.drawLine(center[0] - gap_size, center[1], center[0] - gap_size - line_length, center[1])
        # 右半部分
        painter.drawLine(center[0] + gap_size, center[1], center[0] + gap_size + line_length, center[1])
    
    def draw_hollow_square(self, painter, center, size, thickness, color):
        """绘制空心方框准星"""
        # 如果启用描边，先绘制描边
        if self.config.get("enable_border", False):
            border_color = QColor(self.config.get("border_color", "#000000"))
            border_opacity = self.config.get("border_opacity", 1.0)
            border_thickness = self.config.get("border_thickness", 1)
            border_color.setAlphaF(border_opacity)
            painter.setPen(QPen(border_color, thickness + border_thickness * 2))
            painter.setBrush(QBrush(Qt.transparent))
            painter.drawRect(center[0] - size//2, center[1] - size//2, size, size)
        
        # 绘制主体
        painter.setPen(QPen(color, thickness))
        painter.setBrush(QBrush(Qt.transparent))
        painter.drawRect(center[0] - size//2, center[1] - size//2, size, size)
    
    def draw_hollow_cross_dot(self, painter, center, gap_size, line_length, line_thickness, dot_size, color):
        """绘制空心十字加中心点准星"""
        # 先绘制空心十字（已包含描边支持）
        self.draw_hollow_cross(painter, center, gap_size, line_length, line_thickness, color)
        
        # 绘制中心点描边
        if self.config.get("enable_border", False):
            border_color = QColor(self.config.get("border_color", "#000000"))
            border_opacity = self.config.get("border_opacity", 1.0)
            border_thickness = self.config.get("border_thickness", 1)
            border_color.setAlphaF(border_opacity)
            border_dot_size = dot_size + border_thickness * 2
            painter.setPen(QPen(border_color, 1))
            painter.setBrush(QBrush(border_color))
            painter.drawEllipse(center[0] - border_dot_size//2, center[1] - border_dot_size//2, border_dot_size, border_dot_size)
        
        # 绘制中心点主体
        painter.setPen(QPen(color, 1))
        painter.setBrush(QBrush(color))
        # drawEllipse的参数是左上角坐标，所以要减去一半的尺寸让中心点对齐
        painter.drawEllipse(center[0] - dot_size//2, center[1] - dot_size//2, dot_size, dot_size)
    
    def draw_custom_image(self, painter, center, opacity):
        """绘制自定义图片准星"""
        image_path = self.config.get("custom_image_path", "")
        image_scale = self.config.get("custom_image_scale", 1.0)
        
        if not image_path or not os.path.exists(image_path):
            return
        
        try:
            # 加载图片
            pixmap = QPixmap(image_path)
            
            if pixmap.isNull():
                return
            
            # 应用透明度
            scaled_pixmap = pixmap.scaled(
                int(pixmap.width() * image_scale),
                int(pixmap.height() * image_scale),
                Qt.KeepAspectRatio,
                Qt.SmoothTransformation
            )
            
            # 创建带透明度的图片
            opacity_image = QImage(scaled_pixmap.size(), QImage.Format_ARGB32)
            opacity_image.fill(Qt.transparent)
            
            image_painter = QPainter(opacity_image)
            image_painter.setOpacity(opacity)
            image_painter.drawPixmap(0, 0, scaled_pixmap)
            image_painter.end()
            
            # 绘制图片，中心对齐
            x = center[0] - scaled_pixmap.width() // 2
            y = center[1] - scaled_pixmap.height() // 2
            
            painter.setPen(Qt.NoPen)
            painter.drawImage(x, y, opacity_image)
            
        except Exception as e:
            print(f"绘制自定义图片失败: {e}")
    
    def toggleDragMode(self):
        """切换拖动模式"""
        self.is_drag_mode = not self.is_drag_mode
        
        if self.is_drag_mode:
            # 进入拖动模式：禁用鼠标穿透，启用鼠标跟踪
            self.setWindowFlag(Qt.WindowTransparentForInput, False)
            self.setMouseTracking(True)
            self.setCursor(Qt.OpenHandCursor)
            
            # 初始化准星位置
            if self.crosshair_pos is None:
                screen_size = QApplication.primaryScreen().size()
                position = self.config.get("position", {"x": "center", "y": "center"})
                if position["x"] == "center":
                    center_x = screen_size.width() // 2
                else:
                    center_x = int(position["x"])
                
                if position["y"] == "center":
                    center_y = screen_size.height() // 2
                else:
                    center_y = int(position["y"])
                
                self.crosshair_pos = QPoint(center_x, center_y)
        else:
            # 退出拖动模式：启用鼠标穿透，禁用鼠标跟踪
            self.setWindowFlag(Qt.WindowTransparentForInput, True)
            self.setMouseTracking(False)
            self.setCursor(Qt.ArrowCursor)
        
        # 重新显示窗口以应用窗口标志更改
        self.hide()
        self.showFullScreen()
        
        return self.is_drag_mode
    
    def get_crosshair_position(self):
        """获取准星当前位置"""
        if self.crosshair_pos:
            return (self.crosshair_pos.x(), self.crosshair_pos.y())
        else:
            # 如果没有拖动过，返回配置中的位置
            position = self.config.get("position", {"x": "center", "y": "center"})
            if position["x"] == "center" and position["y"] == "center":
                screen_size = QApplication.primaryScreen().size()
                return (screen_size.width() // 2, screen_size.height() // 2)
            else:
                return (int(position["x"]), int(position["y"]))
    
    def mousePressEvent(self, event):
        """鼠标按下事件"""
        if self.is_drag_mode and event.button() == Qt.LeftButton:
            self.is_dragging = True
            self.drag_start_pos = event.position().toPoint()
            self.setCursor(Qt.ClosedHandCursor)
    
    def mouseReleaseEvent(self, event):
        """鼠标释放事件"""
        if self.is_drag_mode and event.button() == Qt.LeftButton:
            self.is_dragging = False
            self.setCursor(Qt.OpenHandCursor)
        elif event.button() == Qt.RightButton:
            # 右键点击触发回调
            if self.right_click_callback:
                self.right_click_callback()
    
    def mouseMoveEvent(self, event):
        """鼠标移动事件"""
        if self.is_drag_mode and self.is_dragging:
            # 计算移动距离
            current_pos = event.position().toPoint()
            delta = current_pos - self.drag_start_pos
            
            # 更新准星位置
            if self.crosshair_pos:
                self.crosshair_pos += delta
            
            # 更新拖动起始位置
            self.drag_start_pos = current_pos
            
            # 更新配置中的位置
            if self.crosshair_pos:
                self.config["position"] = {
                    "x": self.crosshair_pos.x(), 
                    "y": self.crosshair_pos.y()
                }
            
            # 触发重绘
            self.update()
    
    def paintEvent(self, event):
        """绘制事件"""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        
        # 获取配置参数
        shape = self.config.get("shape", "cross")
        size = self.config.get("size", 20)
        thickness = self.config.get("thickness", 2)
        opacity = self.config.get("opacity", 0.8)
        color = self.config.get("color", "#FF0000")
        position = self.config.get("position", {"x": "center", "y": "center"})
        
        # 设置颜色和透明度
        qcolor = QColor(color)
        qcolor.setAlphaF(opacity)
        
        # 计算中心位置
        if self.is_drag_mode and self.crosshair_pos:
            # 在拖动模式下，使用拖动后的位置
            center_x = self.crosshair_pos.x()
            center_y = self.crosshair_pos.y()
        else:
            # 正常模式下，使用配置中的位置
            screen_size = QApplication.primaryScreen().size()
            if position["x"] == "center":
                center_x = screen_size.width() // 2
            else:
                center_x = int(position["x"])
            
            if position["y"] == "center":
                center_y = screen_size.height() // 2
            else:
                center_y = int(position["y"])
        
        center = (center_x, center_y)
        
        # 根据形状绘制准星
        if shape == "cross":
            self.draw_cross(painter, center, size, thickness, qcolor)
        elif shape == "dot":
            self.draw_dot(painter, center, size, qcolor)
        elif shape == "square":
            self.draw_square(painter, center, size, qcolor)
        elif shape == "circle":
            self.draw_circle(painter, center, size, thickness, qcolor)
        elif shape == "hollow_cross":
            # 直线长度/粗细已去除专用设置，统一使用上方的"大小"/"粗细"
            gap_size = self.config.get("hollow_gap", size // 3)
            self.draw_hollow_cross(painter, center, gap_size, size, thickness, qcolor)
        elif shape == "hollow_square":
            self.draw_hollow_square(painter, center, size, thickness, qcolor)
        elif shape == "hollow_cross_dot":
            gap_size = self.config.get("hollow_gap", size // 3)
            dot_size = self.config.get("center_dot_size",3)
            self.draw_hollow_cross_dot(painter, center, gap_size, size, thickness, dot_size, qcolor)
        elif shape == "custom_image":
            self.draw_custom_image(painter, center, opacity)
        
        # 在拖动模式下绘制额外的提示信息
        if self.is_drag_mode:
            # 绘制拖动模式提示
            painter.setPen(QPen(QColor(255,255,255, 128), 1))
            hint_text = "Drag mode - drag the crosshair to the desired position" if self.config.get("language","zh")=="en" else "拖动模式 - 拖动准星到想要的位置"
            text_rect = painter.boundingRect(10, 10, 300, 30, Qt.AlignLeft, hint_text)
            painter.fillRect(text_rect.adjusted(-5, -5, 5, 5), QColor(0, 0, 0, 128))
            painter.drawText(10, 10, hint_text)
    
    def register_global_mouse_hook(self, down_callback, up_callback=None, button="right"):
        """注册全局鼠标钩子。

        down_callback: 按键按下时触发。
        up_callback: 按键松开时触发，可为 None（"点击切换"模式不需要）。
        button: 监听哪个鼠标按键，"right"（右键）/ "mouse_x1"（侧键1）/ "mouse_x2"（侧键2）。
        若钩子已注册，会先自动注销再重新安装，避免重复调用导致回调堆叠。

        若钩子已经用同一组回调和按键注册过，直接跳过重装。这是必要的防御：
        "按住显示/隐藏"模式下 down_callback 本身可能再次调用到这里（例如
        show_crosshair 内部逻辑变化），若在按键仍被按住期间反复卸载/安装
        底层鼠标钩子，会触发系统级联回调导致钩子越装越快直至程序崩溃。
        """
        global global_right_down_callback, global_right_up_callback, global_trigger_button, mouse_hook, mouse_hook_callback_ref
        try:
            if mouse_hook and global_right_down_callback == down_callback and \
                    global_right_up_callback == up_callback and global_trigger_button == button:
                return

            self.unregister_global_mouse_hook()

            # 设置全局回调
            global_right_down_callback = down_callback
            global_right_up_callback = up_callback
            global_trigger_button = button
            self.right_click_callback = down_callback

            # 创建回调函数并保存引用
            callback_func = MOUSE_HOOK_CALLBACK(mouse_hook_proc)
            mouse_hook_callback_ref = callback_func  # 保存引用防止被垃圾回收

            # 注册低级鼠标钩子
            mouse_hook = ctypes.windll.user32.SetWindowsHookExA(
                WH_MOUSE_LL,
                callback_func,
                None,
                0
            )

            if mouse_hook:
                print(f"全局鼠标钩子已注册（按键: {button}）")
            else:
                print("注册全局鼠标钩子失败")

        except Exception as e:
            print(f"注册全局鼠标钩子出错: {e}")


    def unregister_global_mouse_hook(self):
        """注销全局鼠标钩子"""
        global global_right_down_callback, global_right_up_callback, mouse_hook
        try:
            if mouse_hook:
                ctypes.windll.user32.UnhookWindowsHookEx(mouse_hook)
                mouse_hook = None
                print("全局鼠标钩子已注销")
            global_right_down_callback = None
            global_right_up_callback = None
            self.right_click_callback = None
        except Exception as e:
            print(f"注销全局鼠标钩子出错:{e}")

    def register_gamepad_hook(self, button, down_callback, up_callback=None):
        """开始轮询监听指定的手柄按键。

        button: 手柄按键标识，如 "gamepad_a"、"gamepad_lt"、"gamepad_dpad_up" 等，
        取值见 overlay_window_pyside6.GAMEPAD_BUTTON_MASKS（LT/RT 除外，二者按模拟量阈值判断）。
        down_callback/up_callback 语义与 register_global_mouse_hook 相同。
        """
        if self.gamepad_poller is None:
            self.gamepad_poller = GamepadButtonPoller()
        self.gamepad_poller.start(button, down_callback, up_callback)

    def unregister_gamepad_hook(self):
        """停止手柄按键轮询。"""
        if self.gamepad_poller is not None:
            self.gamepad_poller.stop()