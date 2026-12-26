#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
预设分享码：把准星外观编码成一段可以直接粘贴到聊天、评论里的文字。

格式：LXC1.<base64url(4 字节 CRC32 + 紧凑 JSON)>
- "LXC1" 是格式版本号，以后格式不兼容时递增；
- CRC32 用来识别漏复制、多复制或被改动的分享码。

只包含准星外观。位置、快捷键、按键触发属于个人习惯，自定义图片是本机文件，都不会写进分享码。
"""

import base64
import json
import re
import zlib

PREFIX = "LXC1."
MAX_CODE_LENGTH = 2000  # 正常分享码约 100 个字符，过长的内容直接拒绝
# 允许从一整段文字里找出分享码；前面紧跟字母数字时不算，避免误匹配
_CODE_PATTERN = re.compile(r"(?<![A-Za-z0-9_-])LXC1\.([A-Za-z0-9_-]+)")
_COLOR_PATTERN = re.compile(r"#[0-9a-fA-F]{6}")

SHAREABLE_SHAPES = ("cross", "dot", "square", "circle",
                    "hollow_cross", "hollow_square", "hollow_cross_dot")

# 预设字段 → 分享码中的短键名（缩短分享码长度）
_COMMON_FIELDS = {"shape": "s", "size": "z", "thickness": "t", "opacity": "o", "color": "c"}
_GAP_FIELDS = {"hollow_gap": "g"}
_DOT_FIELDS = {"center_dot_size": "d"}
_BORDER_FIELDS = {"border_thickness": "bt", "border_color": "bc", "border_opacity": "bo"}
_ALL_FIELDS = {**_COMMON_FIELDS, **_GAP_FIELDS, **_DOT_FIELDS, **_BORDER_FIELDS}


class ShareCodeError(ValueError):
    """分享码无效或无法生成。"""


def encode_share_code(preset):
    """把预设的外观部分编码成分享码。自定义图片准星无法分享，抛出 ShareCodeError。"""
    shape = preset.get("shape")
    if shape not in SHAREABLE_SHAPES:
        raise ShareCodeError(f"shape cannot be shared: {shape!r}")
    fields = dict(_COMMON_FIELDS)
    if shape in ("hollow_cross", "hollow_cross_dot"):
        fields.update(_GAP_FIELDS)
    if shape == "hollow_cross_dot":
        fields.update(_DOT_FIELDS)
    if preset.get("enable_border"):
        fields.update(_BORDER_FIELDS)
    data = {short: preset[name] for name, short in fields.items()}
    payload = json.dumps(data, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    raw = zlib.crc32(payload).to_bytes(4, "big") + payload
    return PREFIX + base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def find_share_code(text):
    """从一段文字中找出分享码；没有则返回 None。"""
    match = _CODE_PATTERN.search(text)
    return match.group(0) if match else None


def _decode_payload(code):
    """校验并解出分享码中的 JSON 内容。"""
    if code is None or len(code) > MAX_CODE_LENGTH:
        raise ShareCodeError("no share code found")
    body = code[len(PREFIX):]
    try:
        raw = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
        checksum, payload = raw[:4], raw[4:]
        if zlib.crc32(payload).to_bytes(4, "big") != checksum:
            raise ShareCodeError("checksum mismatch")
        return json.loads(payload.decode("ascii"))
    except ShareCodeError:
        raise
    except (ValueError, RecursionError) as e:
        raise ShareCodeError(str(e)) from e


def decode_share_code(text):
    """解析分享码，返回预设的外观字段（含 enable_border）。无效时抛出 ShareCodeError。

    分享码来自他人，内容不可信：这里校验完整性、字段名、形状与颜色格式，
    数值范围由调用方使用 normalize_config 统一限制。
    """
    try:
        data = _decode_payload(find_share_code(text))
    except ShareCodeError:
        # 聊天软件可能在分享码中间自动换行：去掉所有空白后再试一次
        data = _decode_payload(find_share_code(re.sub(r"\s+", "", text)))
    if not isinstance(data, dict):
        raise ShareCodeError("unexpected content")

    preset = {name: data[short] for name, short in _ALL_FIELDS.items() if short in data}
    if preset.get("shape") not in SHAREABLE_SHAPES:
        raise ShareCodeError(f"unsupported shape: {preset.get('shape')!r}")
    for key in ("color", "border_color"):
        if key in preset and not (isinstance(preset[key], str) and _COLOR_PATTERN.fullmatch(preset[key])):
            raise ShareCodeError(f"invalid {key}")
    preset["enable_border"] = any(name in preset for name in _BORDER_FIELDS)
    return preset
