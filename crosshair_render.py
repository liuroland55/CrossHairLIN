#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
准星几何生成：根据形状参数生成用于填充的 QPainterPath（坐标单位为物理像素）。

与旧版"用画笔画线"相比的改进：
- 像素对齐：所有尺寸先换算为物理像素，并按宽度的奇偶性选择中心点（奇数宽度对齐到像素中心、
  偶数宽度对齐到像素边界），整数线宽在 100%/125%/150% 等任意缩放下边缘都落在像素边界上，不再发虚。
- 每个形状只填充一次：十字的横竖两条线合并为一个区域，半透明颜色下中心交叉处不会因为重复绘制而变深。
- 描边只是主体外围的一圈，不再垫在主体下面：半透明主体不会透出下方的描边颜色。
"""

from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import QPainterPath


def device_length(value, dpr, minimum=0):
    """把逻辑像素长度换算为整数物理像素。"""
    return max(minimum, int(round(value * dpr)))


def device_thickness(thickness, dpr):
    """线宽换算为物理像素。

    整数线宽取整，保证在任意缩放比例下都清晰锐利；用户特意设置的小数线宽（如 1.5）保持小数，
    由抗锯齿呈现出更细的视觉效果。
    """
    if float(thickness).is_integer():
        return float(max(1, int(round(thickness * dpr))))
    return max(0.1, thickness * dpr)


def snapped_center(pixel, extent):
    """返回以像素 pixel 为中心、跨度为 extent 的图形应使用的中心坐标。

    整数跨度：奇数跨度对齐到像素中心（pixel + 0.5，图形关于该像素对称）；
    偶数跨度对齐到像素边界（多出的一个像素放在左/上侧）。这样图形两端都落在像素边界上。
    非整数跨度无法完全对齐，取像素中心。
    """
    if float(extent).is_integer():
        extent = int(extent)
        return pixel - extent // 2 + extent / 2.0
    return pixel + 0.5


def _union_of_rects(rects):
    path = QPainterPath()
    path.setFillRule(Qt.WindingFill)
    for rect in rects:
        path.addRect(rect)
    # simplified() 把重叠的矩形合并为一个轮廓（矩形求并是精确的，不会产生曲线近似误差）
    return path.simplified()


def _rect_shape_layer(rects, border):
    """由若干矩形组成的形状（十字、空心十字）：主体为矩形并集，描边为外扩 border 后减去主体。"""
    main = _union_of_rects(rects)
    border_path = None
    if border > 0:
        expanded = _union_of_rects([r.adjusted(-border, -border, border, border) for r in rects])
        border_path = expanded.subtracted(main)
    return main, border_path


def _concentric_path(center, extents, kind):
    """用奇偶填充规则叠加一组同心的圆/正方形（extents 为半径或半边长，从大到小）。

    相邻两个图形之间的环形区域交替为"填充/不填充"，从而不借助布尔运算就能得到圆环、方框，
    避免布尔运算把圆弧近似成折线。
    """
    path = QPainterPath()
    path.setFillRule(Qt.OddEvenFill)
    for extent in extents:
        if extent <= 0:
            continue
        if kind == "ellipse":
            path.addEllipse(center, extent, extent)
        else:
            path.addRect(QRectF(center.x() - extent, center.y() - extent, extent * 2, extent * 2))
    return path


def _concentric_layer(center, outer, inner, border, kind):
    """同心形状（圆点、方块、圆环、方框）：outer/inner 为外/内半径（或半边长），inner<=0 表示实心。"""
    main = _concentric_path(center, [outer, inner] if inner > 0 else [outer], kind)
    border_path = None
    if border > 0:
        extents = [outer + border, outer]
        if inner > 0:
            extents += [inner, inner - border]
        border_path = _concentric_path(center, extents, kind)
    return main, border_path


def build_crosshair_layers(shape, center_px, size, thickness, gap=0, dot_size=3, border=0):
    """生成准星的绘制图层（物理像素坐标）。

    shape: 形状值（cross / dot / square / circle / hollow_cross / hollow_square / hollow_cross_dot）。
    center_px: 准星中心所在的物理像素 (x, y)。
    size, gap, dot_size, border: 已换算为物理像素的整数尺寸；thickness: 物理像素线宽。
    返回 [(主体路径, 描边路径或 None), ...]，按顺序绘制：每层先填充描边，再填充主体。
    """
    px, py = center_px
    w = thickness
    layers = []

    if shape == "cross":
        # 与旧版画笔方头线帽（SquareCap）的外观一致：每条臂从中心延伸 size + w/2
        c = QPointF(snapped_center(px, w), snapped_center(py, w))
        span = 2 * size + w
        rects = [
            QRectF(c.x() - size - w / 2, c.y() - w / 2, span, w),
            QRectF(c.x() - w / 2, c.y() - size - w / 2, w, span),
        ]
        layers.append(_rect_shape_layer(rects, border))

    elif shape in ("hollow_cross", "hollow_cross_dot"):
        # 四段线：从距中心 gap 处开始，长度 size（两端各带 w/2 的方头，与旧版外观一致）
        c = QPointF(snapped_center(px, w), snapped_center(py, w))
        arm = size + w
        rects = [
            QRectF(c.x() + gap - w / 2, c.y() - w / 2, arm, w),          # 右
            QRectF(c.x() - gap - size - w / 2, c.y() - w / 2, arm, w),   # 左
            QRectF(c.x() - w / 2, c.y() + gap - w / 2, w, arm),          # 下
            QRectF(c.x() - w / 2, c.y() - gap - size - w / 2, w, arm),   # 上
        ]
        layers.append(_rect_shape_layer(rects, border))
        if shape == "hollow_cross_dot":
            dot_center = QPointF(snapped_center(px, dot_size), snapped_center(py, dot_size))
            layers.append(_concentric_layer(dot_center, dot_size / 2.0, 0, border, "ellipse"))

    elif shape == "dot":
        c = QPointF(snapped_center(px, size), snapped_center(py, size))
        layers.append(_concentric_layer(c, size / 2.0, 0, border, "ellipse"))

    elif shape == "square":
        c = QPointF(snapped_center(px, size), snapped_center(py, size))
        layers.append(_concentric_layer(c, size / 2.0, 0, border, "rect"))

    elif shape == "circle":
        # 圆环中心线半径为 size/2，线宽 w
        c = QPointF(snapped_center(px, size + w), snapped_center(py, size + w))
        layers.append(_concentric_layer(c, size / 2.0 + w / 2, size / 2.0 - w / 2, border, "ellipse"))

    elif shape == "hollow_square":
        # 方框中心线边长为 size，线宽 w；外边长 size + w 与内边长 size - w 奇偶相同，内外边缘都能对齐像素
        c = QPointF(snapped_center(px, size + w), snapped_center(py, size + w))
        layers.append(_concentric_layer(c, size / 2.0 + w / 2, size / 2.0 - w / 2, border, "rect"))

    return layers
