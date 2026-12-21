#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
准星程序打包脚本
使用 PyInstaller 打包成单个可执行文件，并去掉用不到的 Qt 组件，减小体积、加快启动。

用法:
    python build_v4.0.0.py             默认：精简打包，不使用 UPX
    python build_v4.0.0.py --upx       额外用 UPX 压缩可压缩的二进制
                                       （Qt 的 DLL 启用了 CFG，PyInstaller 不会压缩它们，
                                       实测只能再省约 2 MB，而且更容易被杀毒软件误报）
    python build_v4.0.0.py --out DIR   指定 exe 和发布包的输出目录（默认是脚本所在目录）
"""

import argparse
import os
import re
import sys
import subprocess
import shutil
from datetime import datetime
import urllib.request
import tempfile

APP_NAME = "小林の准星"
MAIN_SCRIPT = "crosshair_pyside6.py"
VERSION_SOURCE = "config_ui_pyside6.py"

# 打包时去掉的文件（按打包后的相对路径前缀匹配，不区分大小写）。
# 程序只用到 QtCore / QtGui / QtWidgets，界面只读取 PNG、JPG、BMP 等常见图片。
EXCLUDED_BUNDLE_PATHS = (
    # 软件 OpenGL 渲染器（约 20 MB）：程序全部用 QPainter 光栅绘制，不需要 OpenGL
    "pyside6/opengl32sw.dll",
    "pyside6/qt6opengl",
    # Qt 自带的界面翻译：程序没有加载 QTranslator，自己的中英文文本不受影响
    "pyside6/translations/",
    # 虚拟键盘输入法插件，会连带引入 Qt Quick / QML（约 12 MB）
    "pyside6/plugins/platforminputcontexts/",
    "pyside6/qt6virtualkeyboard",
    "pyside6/qt6quick",
    "pyside6/qt6qml",
    # PDF / SVG 支持（图片格式插件和图标引擎插件带入）
    "pyside6/qt6pdf",
    "pyside6/qt6svg",
    "pyside6/plugins/iconengines/",
    "pyside6/plugins/imageformats/qpdf",
    "pyside6/plugins/imageformats/qsvg",
    "pyside6/plugins/imageformats/qicns",
    "pyside6/plugins/imageformats/qtga",
    "pyside6/plugins/imageformats/qtiff",
    "pyside6/plugins/imageformats/qwbmp",
    # 网络、TLS 及 Qt 附带的 OpenSSL（程序不联网）
    "pyside6/qt6network",
    "pyside6/plugins/tls/",
    "pyside6/plugins/networkinformation/",
    "libssl-3",
    "libcrypto-3-x64",
    # 触摸输入（TUIO）和用不到的平台插件，只保留 qwindows
    "pyside6/plugins/generic/",
    "pyside6/plugins/platforms/qdirect2d",
    "pyside6/plugins/platforms/qminimal",
    "pyside6/plugins/platforms/qoffscreen",
)

# 不打包的 Python 模块：
# - PySide6.QtNetwork 没有用到
# - hashlib 会带入约 5 MB 的 libcrypto；random 在 Python 3.12+ 优先使用内置的 _sha2，不依赖它
EXCLUDED_MODULES = ["PySide6.QtNetwork", "hashlib", "tkinter"]

# PyInstaller 分析不到的依赖：PySide6 的 shibokensupport 运行时需要 logging，
# 原本是 hashlib 间接带入的，排除 hashlib 后要显式加上，否则程序启动即崩溃
HIDDEN_IMPORTS = ["logging"]

SPEC_TEMPLATE = """# -*- mode: python ; coding: utf-8 -*-
# 由 {builder} 自动生成，请修改打包脚本而不是这个文件

EXCLUDED_PATHS = {excluded_paths!r}


def _keep(entry):
    dest = entry[0].replace("\\\\", "/").lower()
    return not any(dest.startswith(prefix) for prefix in EXCLUDED_PATHS)


a = Analysis(
    [{main_script!r}],
    pathex=[{src_dir!r}],
    binaries=[],
    datas=[({fav_dir!r}, "FAV")],
    hiddenimports={hidden_imports!r},
    hookspath=[],
    hooksconfig={{}},
    runtime_hooks=[],
    excludes={excludes!r},
    noarchive=False,
    optimize=0,
)
_before = len(a.binaries) + len(a.datas)
a.binaries = [b for b in a.binaries if _keep(b)]
a.datas = [d for d in a.datas if _keep(d)]
print("[INFO] 精简打包：移除了 %d 个用不到的文件" % (_before - len(a.binaries) - len(a.datas)))

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name={app_name!r},
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx={use_upx!r},
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon={icon!r},
)
"""


def read_app_version():
    """从主界面源码读取 APP_VERSION，保证版本号只在一处定义。"""
    with open(VERSION_SOURCE, "r", encoding="utf-8") as f:
        match = re.search(r'^APP_VERSION\s*=\s*["\']([^"\']+)["\']', f.read(), re.M)
    if not match:
        raise RuntimeError(f"未在 {VERSION_SOURCE} 中找到 APP_VERSION")
    return match.group(1)


def check_upx():
    """检查并安装UPX压缩工具。

    返回 (可用, upx 所在目录)；目录为 None 表示 UPX 在系统 PATH 中。
    """
    upx_path = "upx.exe"

    # 检查本地是否有UPX
    if os.path.exists(upx_path):
        print(f"[OK] UPX 已存在")
        return True, os.path.dirname(os.path.abspath(upx_path))

    # 尝试从系统PATH中查找
    try:
        result = subprocess.run(["upx", "--version"], capture_output=True, text=True, timeout=5)
        if result.returncode == 0:
            print(f"[OK] UPX 已安装在系统PATH中")
            return True, None
    except Exception:
        pass

    # 下载UPX
    print("[INFO] UPX 未找到，正在下载...")
    upx_url = "https://github.com/upx/upx/releases/download/v4.2.2/upx-4.2.2-win64.zip"

    try:
        # 创建临时目录
        temp_dir = tempfile.mkdtemp()
        zip_path = os.path.join(temp_dir, "upx.zip")

        print(f"[INFO] 下载 UPX 从 {upx_url}")
        urllib.request.urlretrieve(upx_url, zip_path)

        # 解压UPX
        print("[INFO] 解压 UPX...")
        shutil.unpack_archive(zip_path, temp_dir)

        # 查找upx.exe
        for root, dirs, files in os.walk(temp_dir):
            if "upx.exe" in files:
                shutil.copy2(os.path.join(root, "upx.exe"), upx_path)
                print(f"[OK] UPX 下载并安装成功")
                return True, os.path.dirname(os.path.abspath(upx_path))

        print("[ERROR] 未找到 upx.exe")
        return False, None

    except Exception as e:
        print(f"[ERROR] UPX 下载失败: {e}")
        return False, None


def ensure_package(import_name, pip_name):
    """检查依赖包，缺失时自动安装。"""
    try:
        module = __import__(import_name)
        print(f"[OK] {import_name} 已安装: {module.__version__}")
    except ImportError:
        print(f"[ERROR] {import_name} 未安装，正在安装...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", pip_name])
        module = __import__(import_name)
        print(f"[OK] {import_name} 安装成功: {module.__version__}")


def write_spec(spec_path, use_upx):
    """生成带精简规则的 PyInstaller spec 文件。"""
    src_dir = os.path.abspath(".")
    # 优先使用从 1024 图标生成的多尺寸 .ico，回退到 favicon.ico
    icon_path = os.path.join(src_dir, "FAV", "app.ico")
    if not os.path.exists(icon_path):
        icon_path = os.path.join(src_dir, "FAV", "favicon.ico")
    icon = [icon_path] if os.path.exists(icon_path) else None
    if icon:
        print(f"[OK] 使用图标: {icon_path}")

    content = SPEC_TEMPLATE.format(
        builder=os.path.basename(__file__),
        excluded_paths=EXCLUDED_BUNDLE_PATHS,
        main_script=os.path.join(src_dir, MAIN_SCRIPT),
        src_dir=src_dir,
        fav_dir=os.path.join(src_dir, "FAV"),
        hidden_imports=HIDDEN_IMPORTS,
        excludes=EXCLUDED_MODULES,
        app_name=APP_NAME,
        use_upx=use_upx,
        icon=icon,
    )
    os.makedirs(os.path.dirname(spec_path), exist_ok=True)
    with open(spec_path, "w", encoding="utf-8") as f:
        f.write(content)


def build_executable(out_dir, use_upx):
    """打包可执行文件"""
    version = read_app_version()
    print("=" * 50)
    print(f"准星程序 v{version} 打包工具")
    print("=" * 50)

    upx_dir = None
    if use_upx:
        print("\n[INFO] 检查UPX压缩工具...")
        use_upx, upx_dir = check_upx()
        if not use_upx:
            print("[WARNING] UPX 不可用，继续打包但不压缩")
    else:
        print("\n[INFO] 不使用 UPX（需要时加 --upx 参数）")

    # 检查 PyInstaller 和 PySide6
    ensure_package("PyInstaller", "pyinstaller")
    ensure_package("PySide6", "pyside6")

    # 临时构建目录（spec 也放在这里，和源码在同一个盘符，PyInstaller 才能计算相对路径）
    build_dir = os.path.abspath("build")
    spec_path = os.path.join(build_dir, f"{APP_NAME}.spec")
    write_spec(spec_path, use_upx)

    os.makedirs(out_dir, exist_ok=True)
    pyinstaller_args = [
        "--clean",  # 清理临时文件
        "--noconfirm",  # 不询问确认
        "--distpath", out_dir,  # 输出目录
        "--workpath", os.path.join(build_dir, "work"),  # 临时构建目录
    ]
    if use_upx and upx_dir:
        pyinstaller_args.extend(["--upx-dir", upx_dir])
    pyinstaller_args.append(spec_path)

    # 执行打包
    print("\n[INFO] 开始打包...")
    try:
        subprocess.check_call([sys.executable, "-m", "PyInstaller"] + pyinstaller_args)
        print("[OK] 打包完成！")
    except subprocess.CalledProcessError as e:
        print(f"[ERROR] 打包失败: {e}")
        return False

    # 检查输出文件
    exe_path = os.path.join(out_dir, f"{APP_NAME}.exe")
    if os.path.exists(exe_path):
        file_size = os.path.getsize(exe_path) / (1024 * 1024)  # MB
        print(f"[OK] 生成文件: {exe_path} ({file_size:.1f} MB)")
    else:
        print("[ERROR] 未找到生成的可执行文件")
        return False

    # 清理构建文件
    if os.path.exists(build_dir):
        shutil.rmtree(build_dir)
        print("[OK] 清理临时文件")

    # 创建发布包
    release_name = f"准星程序_v{version}"
    release_dir = os.path.join(out_dir, f"{release_name}_发布包")
    if os.path.exists(release_dir):
        shutil.rmtree(release_dir)

    os.makedirs(release_dir)

    # 复制文件到发布包
    files_to_copy = [
        exe_path,
        "README.md",
    ]

    print(f"\n[INFO] 创建发布包: {release_dir}")
    for file in files_to_copy:
        if os.path.exists(file):
            shutil.copy2(file, os.path.join(release_dir, os.path.basename(file)))
            print(f"[OK] 复制: {os.path.basename(file)}")
        else:
            print(f"[WARNING] 文件不存在: {file}")

    # 创建版本信息文件
    version_info = f"""准星程序 v{version} 版本信息

发布时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}

主要更新:
- 准星渲染重写：按像素对齐绘制，各种缩放比例下边缘都清晰；方块和圆点尺寸与设定值精确一致
- 性能：只在需要时重绘，平时几乎不占 CPU；鼠标钩子移到独立线程，不会拖慢系统鼠标
- 拖动模式：支持方向键微调（Shift 一次 10 像素），Enter/Esc 退出；位置改为相对屏幕中心保存，换分辨率不跑偏
- 托盘、主题、背景等全局设置和预设分开保存，切换预设不再丢失
- 单实例运行：重复打开时唤起已经在运行的窗口
- 快捷键支持更多按键和 Win 组合键，注册失败会提示；窗口可滚动、可调整高度，「自动」主题随系统深浅色切换
- exe 体积从 48 MB 减到约 22 MB，启动更快；运行日志写到 %APPDATA%\\CrosshairApp\\app.log
- 注意：位置的保存格式变了，旧版本读不了新配置，如需退回旧版请先备份 %APPDATA%\\CrosshairApp

文件说明:
- {APP_NAME}.exe: 主程序文件
- README.md: 程序说明文档

作者: B站：林晓CCC
"""

    with open(os.path.join(release_dir, f"版本说明_v{version}.txt"), "w", encoding="utf-8") as f:
        f.write(version_info)

    print("[OK] 创建版本说明文件")

    # 压缩发布包
    zip_base = os.path.join(out_dir, release_name)
    zip_name = zip_base + ".zip"
    if os.path.exists(zip_name):
        os.remove(zip_name)

    print(f"\n[INFO] 压缩发布包: {zip_name}")
    shutil.make_archive(zip_base, "zip", release_dir)

    if os.path.exists(zip_name):
        zip_size = os.path.getsize(zip_name) / (1024 * 1024)  # MB
        print(f"[OK] 压缩完成: {zip_name} ({zip_size:.1f} MB)")

    print(f"\n[SUCCESS] 准星程序 v{version} 打包完成！")
    print(f"[INFO] 发布包位置: {os.path.abspath(release_dir)}")
    print(f"[INFO] 压缩包位置: {os.path.abspath(zip_name)}")

    return True


def parse_args():
    parser = argparse.ArgumentParser(description="打包准星程序")
    parser.add_argument("--upx", action="store_true",
                        help="使用 UPX 压缩可压缩的二进制（体积收益很小，可能增加杀软误报）")
    parser.add_argument("--out", default=None,
                        help="exe 和发布包的输出目录，默认是脚本所在目录")
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()

    # 切换到脚本所在目录
    script_dir = os.path.dirname(os.path.abspath(__file__))
    os.chdir(script_dir)
    out_dir = os.path.abspath(args.out) if args.out else script_dir

    # 执行打包
    success = build_executable(out_dir, args.upx)

    if success:
        print("\n[SUCCESS] 打包成功！可以分发使用了。")
    else:
        print("\n[ERROR] 打包失败，请检查错误信息。")
        sys.exit(1)
