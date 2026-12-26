#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import math
import ctypes
import threading
from ctypes import wintypes
from PySide6.QtWidgets import QWidget, QApplication
from PySide6.QtCore import Qt, QTimer, QPoint, QRect, QObject, Signal, Slot
from PySide6.QtGui import QPainter, QColor, QPen, QPixmap
from crosshair_render import build_crosshair_layers, device_length, device_thickness
from window_utils import (
    bring_to_top, covers_monitor_of, get_foreground_hwnd, is_window_above, window_process_id
)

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

WM_QUIT = 0x0012
PM_NOREMOVE = 0x0000

# 使用独立的 WinDLL 实例并声明完整的函数原型：64 位系统上 WPARAM/LPARAM/LRESULT/HHOOK 都是 64 位，
# 不声明原型时 ctypes 默认按 32 位 int 传参，可能截断参数或返回值。
# 独立实例的原型声明不会影响其它模块对 ctypes.windll.user32 的使用。
_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

_user32.SetWindowsHookExW.argtypes = (ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD)
_user32.SetWindowsHookExW.restype = wintypes.HHOOK
_user32.CallNextHookEx.argtypes = (wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
_user32.CallNextHookEx.restype = LRESULT
_user32.UnhookWindowsHookEx.argtypes = (wintypes.HHOOK,)
_user32.UnhookWindowsHookEx.restype = wintypes.BOOL
_user32.GetMessageW.argtypes = (ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT)
_user32.GetMessageW.restype = wintypes.BOOL  # 出错时返回 -1
_user32.PeekMessageW.argtypes = (ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT)
_user32.PeekMessageW.restype = wintypes.BOOL
_user32.PostThreadMessageW.argtypes = (wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
_user32.PostThreadMessageW.restype = wintypes.BOOL
_kernel32.GetCurrentThreadId.argtypes = ()
_kernel32.GetCurrentThreadId.restype = wintypes.DWORD
_kernel32.GetModuleHandleW.argtypes = (wintypes.LPCWSTR,)
_kernel32.GetModuleHandleW.restype = wintypes.HMODULE

# 全屏自动置顶的检查间隔
TOPMOST_CHECK_INTERVAL_MS = 500

# 各触发按键需要关注的鼠标消息；侧键1/2 共用 WM_XBUTTON*，需再看 mouseData 的高位字区分
_MOUSE_BUTTON_MESSAGES = {
    "right": frozenset((WM_RBUTTONDOWN, WM_RBUTTONUP)),
    "mouse_x1": frozenset((WM_XBUTTONDOWN, WM_XBUTTONUP)),
    "mouse_x2": frozenset((WM_XBUTTONDOWN, WM_XBUTTONUP)),
}
_XBUTTON_IDS = {"mouse_x1": XBUTTON1, "mouse_x2": XBUTTON2}
_BUTTON_DOWN_MESSAGES = frozenset((WM_RBUTTONDOWN, WM_XBUTTONDOWN))


class _MouseHookBridge(QObject):
    """把钩子线程里检测到的按键事件转交给 GUI 主线程。

    该对象在主线程创建，钩子线程 emit 信号时 Qt 会自动以排队方式（QueuedConnection）
    在主线程执行槽函数，因此回调里可以安全地操作窗口。
    """
    button_down = Signal()
    button_up = Signal()

    def __init__(self):
        super().__init__()
        self.down_callback = None
        self.up_callback = None
        self.button_down.connect(self._on_button_down)
        self.button_up.connect(self._on_button_up)

    @Slot()
    def _on_button_down(self):
        if self.down_callback:
            self.down_callback()

    @Slot()
    def _on_button_up(self):
        if self.up_callback:
            self.up_callback()


class GlobalMouseButtonHook:
    """在独立线程中安装 WH_MOUSE_LL 低级鼠标钩子，监听指定鼠标按键的按下/松开。

    为什么放在独立线程：低级鼠标钩子的回调在"安装钩子的线程"里执行，系统每产生一个鼠标事件
    （包括每一次移动）都要等回调返回才会继续分发。旧版本把钩子装在 GUI 主线程，主线程一旦忙碌
    （加载图片、重建样式表等），全系统的鼠标都会跟着卡顿；连续超时后 Windows 还会悄悄移除钩子，
    导致按键切换功能"莫名失效"。独立线程只做最少的判断，再通过 Qt 信号把事件交给主线程处理。

    钩子只安装一次：之后切换监听的按键或回调只更新属性，不会卸载重装。这也避免了旧版本中
    "按住显示"模式下在按键仍被按住时反复卸载/安装钩子导致的连锁崩溃问题。
    """

    def __init__(self):
        self._bridge = _MouseHookBridge()
        self._button = "right"
        self._watched_messages = _MOUSE_BUTTON_MESSAGES["right"]
        self._xbutton = 0
        self._thread = None
        self._thread_id = 0
        self._hook_handle = None
        self._hook_proc_ref = None  # 必须持有回调对象的引用，否则被垃圾回收后系统调用它会崩溃
        self._ready = threading.Event()

    @property
    def is_running(self):
        return self._thread is not None and self._thread.is_alive() and bool(self._hook_handle)

    def start(self, button, down_callback, up_callback=None):
        """开始（或更新）监听。返回钩子是否处于已安装状态。"""
        # 先更新监听配置：钩子线程只读取这些属性，单次赋值在 Python 中是原子的
        self._bridge.down_callback = down_callback
        self._bridge.up_callback = up_callback
        self._button = button
        self._xbutton = _XBUTTON_IDS.get(button, 0)
        self._watched_messages = _MOUSE_BUTTON_MESSAGES.get(button, frozenset())

        if self.is_running:
            return True

        self._ready.clear()
        self._thread = threading.Thread(target=self._run, name="MouseHookThread", daemon=True)
        self._thread.start()
        self._ready.wait(2.0)
        if self._hook_handle:
            print(f"Global mouse hook installed (button: {button})")
            return True
        print(f"Failed to install global mouse hook, error code: {ctypes.get_last_error()}")
        return False

    def stop(self):
        """卸载钩子并结束钩子线程。"""
        self._bridge.down_callback = None
        self._bridge.up_callback = None
        thread = self._thread
        if thread is not None and thread.is_alive():
            _user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
            thread.join(2.0)
            print("Global mouse hook removed")
        self._thread = None

    def _run(self):
        """钩子线程：安装钩子并运行消息循环（低级钩子的回调由 GetMessage 内部驱动）。"""
        self._thread_id = _kernel32.GetCurrentThreadId()
        msg = wintypes.MSG()
        # 先创建本线程的消息队列，确保 stop() 中的 PostThreadMessage 一定能送达
        _user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_NOREMOVE)

        self._hook_proc_ref = HOOKPROC(self._hook_proc)
        hook = _user32.SetWindowsHookExW(WH_MOUSE_LL, self._hook_proc_ref, _kernel32.GetModuleHandleW(None), 0)
        self._hook_handle = hook
        self._ready.set()
        if not hook:
            return
        try:
            while _user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                pass
        finally:
            _user32.UnhookWindowsHookEx(hook)
            self._hook_handle = None

    def _hook_proc(self, n_code, w_param, l_param):
        """钩子回调：每个鼠标事件都会经过这里，必须尽快返回。只处理关注的按键消息，其余直接放行。"""
        if n_code == HC_ACTION and w_param in self._watched_messages:
            try:
                self._handle_button_message(w_param, l_param)
            except Exception as e:
                print(f"Mouse hook error: {e}")
        # 继续传递事件（不拦截）
        return _user32.CallNextHookEx(None, n_code, w_param, l_param)

    def _handle_button_message(self, w_param, l_param):
        if w_param in (WM_XBUTTONDOWN, WM_XBUTTONUP):
            # 具体是侧键1还是侧键2，由 mouseData 的高位字（HIWORD）区分
            info = MSLLHOOKSTRUCT.from_address(l_param)
            if ((info.mouseData >> 16) & 0xFFFF) != self._xbutton:
                return
        if w_param in _BUTTON_DOWN_MESSAGES:
            self._bridge.button_down.emit()
        else:
            self._bridge.button_up.emit()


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

XUSER_MAX_COUNT = 4  # XInput 最多支持 4 个手柄槽位（0-3）


def _read_gamepad_state(user_index=0):
    """读取指定槽位的手柄状态，返回 (wButtons, bLeftTrigger, bRightTrigger)；手柄未连接或读取失败返回 None。"""
    dll = _get_xinput_dll()
    if not dll:
        return None
    state = XINPUT_STATE()
    if dll.XInputGetState(user_index, ctypes.byref(state)) != 0:  # 非 ERROR_SUCCESS
        return None
    gamepad = state.Gamepad
    return (gamepad.wButtons, gamepad.bLeftTrigger, gamepad.bRightTrigger)


class GamepadButtonPoller:
    """通过定时轮询 XInput 检测手柄按键按下/松开的边沿变化，触发 down/up 回调。

    对未连接的槽位调用 XInputGetState 本身开销较大（微软文档建议不要频繁查询空槽位），
    因此采用两档轮询频率：
    - 已连接：按 interval_ms 高频轮询当前手柄，保证"按住显示/隐藏"的响应速度；
    - 未连接：按 scan_interval_ms 低频扫描全部 4 个槽位，发现手柄后切回高频。
    """

    def __init__(self, interval_ms=16, scan_interval_ms=2000):
        self.timer = QTimer()
        self.timer.timeout.connect(self._poll)
        self.interval_ms = interval_ms
        self.scan_interval_ms = scan_interval_ms
        self.button = None
        self.down_callback = None
        self.up_callback = None
        self._pressed = False
        self._user_index = None  # 当前使用的手柄槽位；None 表示尚未找到已连接的手柄

    def start(self, button, down_callback, up_callback=None):
        """开始监听指定按键。若已在监听同一按键和回调，直接跳过，避免重复重装。"""
        if self.timer.isActive() and self.button == button and \
                self.down_callback == down_callback and self.up_callback == up_callback:
            return
        self.button = button
        self.down_callback = down_callback
        self.up_callback = up_callback
        self._pressed = False
        self._user_index = None
        # 尽快扫描一次（放到事件循环里执行，避免在调用方内部同步触发回调造成重入），
        # 已连接时随即切换为高频轮询，未连接时保持低频扫描
        self.timer.start(self.scan_interval_ms)
        QTimer.singleShot(0, self._poll)

    def stop(self):
        self.timer.stop()
        self.button = None
        self.down_callback = None
        self.up_callback = None
        self._pressed = False
        self._user_index = None

    def _find_connected_gamepad(self):
        """扫描全部槽位，返回第一个已连接手柄的 (槽位, 状态)；都未连接返回 (None, None)。"""
        for index in range(XUSER_MAX_COUNT):
            state = _read_gamepad_state(index)
            if state is not None:
                return index, state
        return None, None

    def _set_interval(self, interval_ms):
        if self.timer.interval() != interval_ms:
            self.timer.setInterval(interval_ms)

    def _poll(self):
        if not self.button:
            return

        state = _read_gamepad_state(self._user_index) if self._user_index is not None else None
        if state is None:
            # 当前手柄断开（或尚未找到）：重新扫描所有槽位
            self._user_index, state = self._find_connected_gamepad()
        if state is None:
            # 没有任何手柄：若断开前按键处于按下状态，视为松开，避免"按住显示"卡在显示状态
            if self._pressed:
                self._pressed = False
                if self.up_callback:
                    self.up_callback()
            self._set_interval(self.scan_interval_ms)
            return
        self._set_interval(self.interval_ms)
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
    # 拖动模式下按 Enter / Esc 请求退出拖动模式（由主窗口处理：切换按钮文字并保存位置）
    drag_mode_exit_requested = Signal()

    # 拖动模式下可抓取区域（围绕准星的方框）的最小半边长，逻辑像素
    DRAG_HANDLE_MIN_HALF = 40

    def __init__(self, config, screen=None):
        super().__init__()
        self.config = config
        # 准星所在的屏幕；屏幕被拔掉后由主窗口调用 set_target_screen 重新指定
        self._target_screen = screen or QApplication.primaryScreen()
        self._target_screen.geometryChanged.connect(self._cover_target_screen)
        
        # 拖动相关变量
        self.is_drag_mode = False
        self.is_dragging = False
        self.drag_start_pos = QPoint()
        self.crosshair_pos = None  # 准星的当前位置
        
        # 全局鼠标钩子 / 手柄按键轮询器（懒创建，仅在启用"按键切换准星"时才需要）
        self.mouse_hook = None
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
        
        # 初始化鼠标穿透
        self.setMouseTracking(False)
        self.setWindowFlag(Qt.WindowTransparentForInput, True)

        # 覆盖目标屏幕
        self._cover_target_screen()

        # 注：准星是静态画面，不需要定时重绘。配置变化（updateConfig）、居中、拖动时
        # 都会主动调用 update()，窗口重新显示时 Qt 也会自动重绘。
        # （旧版本每 50ms 重绘一次整个全屏透明窗口，游戏中会持续占用 CPU 和显存带宽。）

        # 自定义图片缓存：避免每次绘制都从磁盘读取并重新缩放图片
        self._image_cache_key = None
        self._image_cache = None

        # 全屏自动置顶检测
        self.auto_topmost_on_fullscreen = False
        self._topmost_error_logged = False
        self.fullscreen_timer = QTimer()
        self.fullscreen_timer.timeout.connect(self._check_and_topmost_on_fullscreen)
    
    def _cover_target_screen(self, *_args):
        """让准星窗口覆盖目标屏幕（屏幕分辨率变化时也会调用）。

        高度故意比屏幕少 1 像素：完全铺满屏幕的窗口会让 Windows 认为有全屏程序在运行，
        只要准星显示着，系统通知（包括本程序的托盘提示）就会被压制。
        准星位置按屏幕尺寸计算，不受窗口少 1 像素影响。
        """
        self.setScreen(self._target_screen)
        self.setGeometry(self._target_screen.geometry().adjusted(0, 0, 0, -1))
        self.update()

    def target_screen(self):
        """准星当前所在的屏幕。"""
        return self._target_screen

    def set_target_screen(self, screen):
        """把准星移到指定屏幕，位置仍按相对该屏幕中心的偏移计算。"""
        if screen is None or screen is self._target_screen:
            return
        try:
            self._target_screen.geometryChanged.disconnect(self._cover_target_screen)
        except (RuntimeError, TypeError):
            pass  # 原来的屏幕已被拔掉，对象已失效
        self._target_screen = screen
        screen.geometryChanged.connect(self._cover_target_screen)
        self.crosshair_pos = QPoint(*self._configured_center_logical()) if self.is_drag_mode else None
        self._cover_target_screen()
        # 跨不同缩放比例的屏幕移动时，系统会在移动后再按新缩放调整一次窗口大小，这里再校正一次
        QTimer.singleShot(200, self._cover_target_screen)

    def set_auto_topmost_on_fullscreen(self, enabled):
        """启用或禁用全屏自动置顶检测。

        准星本身就是置顶窗口，会被盖住通常是因为游戏窗口也设置了置顶：同为置顶窗口时，
        后置顶或后激活的一方在上面。因此需要持续检查，而不是只在切换到全屏时处理一次。

        注意:对 D3D 独占全屏无效(硬件级独占显示器)。
        """
        self.auto_topmost_on_fullscreen = enabled
        if not enabled:
            self.fullscreen_timer.stop()
            return
        if not self.fullscreen_timer.isActive():
            self.fullscreen_timer.start(TOPMOST_CHECK_INTERVAL_MS)
        # 立即检查一次：游戏运行中勾选该选项时马上生效，不用等到下一次定时检查
        self._check_and_topmost_on_fullscreen()
    
    def _check_and_topmost_on_fullscreen(self):
        """前台全屏窗口盖住准星时，把准星重新提到最顶层。

        只在确实被盖住时才调整层级，避免无谓地和其他置顶窗口（如游戏内覆盖层）争抢。
        """
        if not self.auto_topmost_on_fullscreen or not self.isVisible():
            return
        try:
            foreground = get_foreground_hwnd()
            # 排除本程序自己的窗口（设置窗口、拖动模式下的准星窗口）
            if not foreground or window_process_id(foreground) == os.getpid():
                return

            my_hwnd = int(self.winId())
            if not covers_monitor_of(foreground, my_hwnd) or not is_window_above(foreground, my_hwnd):
                return

            error = bring_to_top(my_hwnd)
            # 定时检查会反复执行，失败只记录一次，避免刷屏
            if error and not self._topmost_error_logged:
                self._topmost_error_logged = True
                print(f"Failed to bring crosshair to top, error code: {error}")
        except Exception as e:
            print(f"全屏置顶检测出错: {e}")
    
    def updateConfig(self, config):
        """更新配置"""
        self.config = config
        # 重置crosshair_pos，让准星位置跟随配置；拖动模式下立即按新配置重新初始化，保证仍可拖动
        self.crosshair_pos = QPoint(*self._configured_center_logical()) if self.is_drag_mode else None
        self.update()
    
    def center_crosshair(self):
        """将准星居中"""
        self.crosshair_pos = QPoint(*self._screen_center_logical())
        self.config["position"] = {"dx": 0, "dy": 0}
        self.update()
    
    def _get_scaled_custom_image(self, image_path, image_scale):
        """返回缩放后的自定义图片（带缓存）；图片不存在或无法加载时返回 None。

        缓存键包含文件修改时间，用户用同名文件覆盖图片后也能自动刷新。
        """
        try:
            mtime = os.path.getmtime(image_path)
        except OSError:
            return None

        cache_key = (image_path, image_scale, mtime)
        if cache_key != self._image_cache_key:
            self._image_cache_key = cache_key
            self._image_cache = None
            pixmap = QPixmap(image_path)
            if not pixmap.isNull():
                self._image_cache = pixmap.scaled(
                    max(1, int(pixmap.width() * image_scale)),
                    max(1, int(pixmap.height() * image_scale)),
                    Qt.KeepAspectRatio,
                    Qt.SmoothTransformation
                )
        return self._image_cache

    def draw_custom_image(self, painter, center, opacity):
        """绘制自定义图片准星"""
        image_path = self.config.get("custom_image_path", "")
        image_scale = self.config.get("custom_image_scale", 1.0)
        if not image_path:
            return

        try:
            scaled_pixmap = self._get_scaled_custom_image(image_path, image_scale)
            if scaled_pixmap is None:
                return

            # 绘制图片，中心对齐；透明度直接由 painter 应用，无需再生成一张中间图片
            x = center[0] - scaled_pixmap.width() // 2
            y = center[1] - scaled_pixmap.height() // 2
            painter.save()
            painter.setOpacity(opacity)
            painter.drawPixmap(x, y, scaled_pixmap)
            painter.restore()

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
                self.crosshair_pos = QPoint(*self._configured_center_logical())
            # 接收键盘事件（方向键微调、Enter/Esc 完成）
            self.setFocusPolicy(Qt.StrongFocus)
        else:
            # 退出拖动模式：启用鼠标穿透，禁用鼠标跟踪
            self.setWindowFlag(Qt.WindowTransparentForInput, True)
            self.setMouseTracking(False)
            self.setCursor(Qt.ArrowCursor)
            self.setFocusPolicy(Qt.NoFocus)
            self.is_dragging = False

        # 重新显示窗口以应用窗口标志更改
        self.hide()
        self._cover_target_screen()
        self.show()

        if self.is_drag_mode:
            # 激活准星窗口，让方向键 / Enter / Esc 立即生效
            self.activateWindow()
            self.setFocus()

        return self.is_drag_mode
    
    def _drag_handle_rect(self):
        """拖动模式下围绕准星的可抓取方框（逻辑像素）。

        透明窗口中完全透明（alpha=0）的像素不接收鼠标点击，点击会直接落到下面的窗口，
        旧版本因此只有准确点中准星线条才能拖动（1 像素的圆点几乎点不中）。
        现在拖动模式会在准星周围画一个半透明方框，在方框内任意位置按下都能拖动；
        方框以外仍然点击穿透，主界面的"正常模式"按钮依然可以点击。
        """
        cx, cy = self._crosshair_center_logical()
        if self.config.get("shape") == "custom_image" and self._image_cache is not None:
            content_half = max(self._image_cache.width(), self._image_cache.height()) // 2
        else:
            border = self.config.get("border_thickness", 1) if self.config.get("enable_border", False) else 0
            content_half = int(self.config.get("size", 20) + self.config.get("thickness", 2) + border)
        half = max(self.DRAG_HANDLE_MIN_HALF, content_half + 16)
        return QRect(cx - half, cy - half, half * 2, half * 2)

    def _move_crosshair_by(self, dx, dy):
        """拖动模式下移动准星（逻辑像素），并限制在屏幕范围内。"""
        if self.crosshair_pos is None:
            self.crosshair_pos = QPoint(*self._configured_center_logical())
        screen_size = self._target_screen.size()
        x = min(max(self.crosshair_pos.x() + dx, 0), screen_size.width() - 1)
        y = min(max(self.crosshair_pos.y() + dy, 0), screen_size.height() - 1)
        self.crosshair_pos = QPoint(x, y)
        cx, cy = self._screen_center_logical()
        self.config["position"] = {"dx": x - cx, "dy": y - cy}
        self.update()

    def mousePressEvent(self, event):
        """鼠标按下事件"""
        if self.is_drag_mode and event.button() == Qt.LeftButton:
            if not self._drag_handle_rect().contains(event.position().toPoint()):
                return
            self.is_dragging = True
            self.drag_start_pos = event.position().toPoint()
            self.setCursor(Qt.ClosedHandCursor)

    def keyPressEvent(self, event):
        """拖动模式下的键盘操作：方向键微调 1 像素（按住 Shift 每次 10 像素），Enter / Esc 完成。"""
        if not self.is_drag_mode:
            super().keyPressEvent(event)
            return
        step = 10 if event.modifiers() & Qt.ShiftModifier else 1
        moves = {
            Qt.Key_Left: (-step, 0), Qt.Key_Right: (step, 0),
            Qt.Key_Up: (0, -step), Qt.Key_Down: (0, step),
        }
        key = event.key()
        if key in moves:
            self._move_crosshair_by(*moves[key])
        elif key in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Escape):
            self.drag_mode_exit_requested.emit()
        else:
            super().keyPressEvent(event)
    
    def mouseReleaseEvent(self, event):
        """鼠标释放事件"""
        # 注：右键切换准星统一由全局鼠标钩子处理。旧版本在这里还会再触发一次回调，
        # 导致拖动模式下右键点击准星时被切换两次（等于没切换）
        if self.is_drag_mode and event.button() == Qt.LeftButton:
            self.is_dragging = False
            self.setCursor(Qt.OpenHandCursor)
    
    def mouseMoveEvent(self, event):
        """鼠标移动事件"""
        if self.is_drag_mode and self.is_dragging:
            # 按鼠标移动的距离移动准星，并更新拖动起始位置
            current_pos = event.position().toPoint()
            delta = current_pos - self.drag_start_pos
            self.drag_start_pos = current_pos
            self._move_crosshair_by(delta.x(), delta.y())
    
    def _screen_center_logical(self):
        """目标屏幕中心（逻辑像素，相对该屏幕左上角）。准星窗口覆盖整个屏幕，位置均以此为基准。"""
        screen_size = self._target_screen.size()
        return screen_size.width() // 2, screen_size.height() // 2

    def _configured_offset(self):
        """配置中的位置：相对屏幕中心的偏移 (dx, dy)，逻辑像素。

        兼容旧格式的绝对坐标 {"x": ..., "y": ...}（主程序加载配置时已统一转换，这里只做兜底）。
        """
        position = self.config.get("position") or {}
        if "dx" in position or "dy" in position:
            return int(position.get("dx", 0)), int(position.get("dy", 0))
        cx, cy = self._screen_center_logical()
        x, y = position.get("x", "center"), position.get("y", "center")
        return (0 if x == "center" else int(x) - cx), (0 if y == "center" else int(y) - cy)

    def _configured_center_logical(self):
        """按配置计算准星中心（逻辑像素）= 屏幕中心 + 偏移，并限制在屏幕范围内。

        偏移是相对屏幕中心保存的，所以换分辨率后居中的准星仍然居中；
        在更大的屏幕上保存的偏移放到小屏幕上也不会跑到屏幕外。
        """
        screen_size = self._target_screen.size()
        cx, cy = self._screen_center_logical()
        dx, dy = self._configured_offset()
        x = min(max(cx + dx, 0), screen_size.width() - 1)
        y = min(max(cy + dy, 0), screen_size.height() - 1)
        return x, y

    def _crosshair_center_logical(self):
        """当前应绘制准星的中心（逻辑像素）：拖动模式下使用拖动中的位置，否则使用配置中的位置。"""
        if self.is_drag_mode and self.crosshair_pos:
            return self.crosshair_pos.x(), self.crosshair_pos.y()
        return self._configured_center_logical()

    def get_crosshair_offset(self):
        """准星当前相对屏幕中心的偏移 (dx, dy)，逻辑像素。"""
        x, y = self._crosshair_center_logical()
        cx, cy = self._screen_center_logical()
        return x - cx, y - cy

    def _crosshair_center_device(self, dpr):
        """准星中心所在的物理像素 = 物理分辨率的中点 + 换算为物理像素的偏移。

        直接取物理分辨率的中点：在 125%/150% 等缩放下，逻辑中点换算回物理像素可能偏差半个像素。
        """
        screen_size = self._target_screen.size()
        dx, dy = self.get_crosshair_offset()
        px = int(round(screen_size.width() * dpr)) // 2 + int(math.floor(dx * dpr + 0.5))
        py = int(round(screen_size.height() * dpr)) // 2 + int(math.floor(dy * dpr + 0.5))
        return px, py

    def _draw_vector_crosshair(self, painter, shape, color):
        """以物理像素为单位绘制矢量准星（像素对齐，详见 crosshair_render）。"""
        dpr = self.devicePixelRatioF()
        size = device_length(self.config.get("size", 20), dpr, minimum=1)
        thickness = device_thickness(self.config.get("thickness", 2), dpr)
        gap = device_length(self.config.get("hollow_gap", 0), dpr)
        dot_size = device_length(self.config.get("center_dot_size", 3), dpr, minimum=1)
        border = 0
        if self.config.get("enable_border", False):
            border = device_length(self.config.get("border_thickness", 1), dpr, minimum=1)

        layers = build_crosshair_layers(shape, self._crosshair_center_device(dpr), size, thickness,
                                        gap=gap, dot_size=dot_size, border=border)
        if not layers:
            return

        border_color = QColor(self.config.get("border_color", "#000000"))
        border_color.setAlphaF(self.config.get("border_opacity", 1.0))

        painter.save()
        # 切换到物理像素坐标系：1 个单位 = 1 个屏幕像素
        painter.scale(1.0 / dpr, 1.0 / dpr)
        for main_path, border_path in layers:
            if border_path is not None:
                painter.fillPath(border_path, border_color)
            painter.fillPath(main_path, color)
        painter.restore()

    def paintEvent(self, event):
        """绘制事件"""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        shape = self.config.get("shape", "cross")
        opacity = self.config.get("opacity", 0.8)
        color = QColor(self.config.get("color", "#FF0000"))
        color.setAlphaF(opacity)

        # 拖动模式：先画可抓取方框，准星画在它上面
        if self.is_drag_mode:
            self._draw_drag_handle(painter)

        if shape == "custom_image":
            self.draw_custom_image(painter, self._crosshair_center_logical(), opacity)
        else:
            self._draw_vector_crosshair(painter, shape, color)

        # 在拖动模式下绘制操作提示
        if self.is_drag_mode:
            self._draw_drag_hint(painter)

    def _draw_drag_handle(self, painter):
        """拖动模式下围绕准星的半透明方框（也是可以按下拖动的区域）。"""
        rect = self._drag_handle_rect()
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, False)
        painter.fillRect(rect, QColor(255, 255, 255, 28))
        pen = QPen(QColor(255, 255, 255, 150), 1, Qt.DashLine)
        painter.setPen(pen)
        painter.drawRect(rect.adjusted(0, 0, -1, -1))
        painter.restore()

    def _draw_drag_hint(self, painter):
        """左上角的拖动模式操作提示，并显示相对屏幕中心的偏移量。"""
        dx, dy = self.get_crosshair_offset()
        if self.config.get("language", "zh") == "en":
            hint_text = ("Drag mode: drag inside the dashed box with the left mouse button\n"
                         "Arrow keys: nudge 1 px (hold Shift for 10 px)   Enter / Esc: done\n"
                         f"Offset from screen center: X {dx:+d}   Y {dy:+d}")
        else:
            hint_text = ("拖动模式：在虚线框内按住鼠标左键拖动准星\n"
                         "方向键：微调 1 像素（按住 Shift 每次 10 像素）   Enter / Esc：完成\n"
                         f"相对屏幕中心偏移：X {dx:+d}   Y {dy:+d}")
        painter.save()
        text_rect = painter.boundingRect(QRect(0, 0, 2000, 400), Qt.AlignLeft | Qt.AlignTop, hint_text)
        text_rect.moveTo(20, 20)
        painter.fillRect(text_rect.adjusted(-8, -6, 8, 6), QColor(0, 0, 0, 160))
        painter.setPen(QColor(255, 255, 255, 230))
        painter.drawText(text_rect, Qt.AlignLeft | Qt.AlignTop, hint_text)
        painter.restore()
    
    def register_global_mouse_hook(self, down_callback, up_callback=None, button="right"):
        """注册（或更新）全局鼠标钩子。

        down_callback: 按键按下时触发。
        up_callback: 按键松开时触发，可为 None（"点击切换"模式不需要）。
        button: 监听哪个鼠标按键，"right"（右键）/ "mouse_x1"（侧键1）/ "mouse_x2"（侧键2）。
        钩子已安装时只更新监听的按键与回调，不会卸载重装，可安全地重复调用。
        回调总是在 GUI 主线程中执行。
        """
        try:
            if self.mouse_hook is None:
                self.mouse_hook = GlobalMouseButtonHook()
            self.mouse_hook.start(button, down_callback, up_callback)
        except Exception as e:
            print(f"Error while registering global mouse hook: {e}")

    def unregister_global_mouse_hook(self):
        """注销全局鼠标钩子"""
        try:
            if self.mouse_hook is not None:
                self.mouse_hook.stop()
        except Exception as e:
            print(f"Error while removing global mouse hook: {e}")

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