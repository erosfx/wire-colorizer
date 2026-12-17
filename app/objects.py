"""标注对象模型：着色路径 / 画笔 / 文字 / 箭头 / 矩形 / 椭圆。

所有对象都是独立的矢量对象，叠加在原图之上，不破坏原图；
可选中、移动、改色、删除，并可序列化进工程文件。
坐标均为原图像素坐标。
"""
from __future__ import annotations

import math
import uuid
from dataclasses import dataclass, field

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetricsF, QPainter, QPen, QPolygonF

PRESET_COLORS = [
    ("#e53935", "红"), ("#00a651", "绿"), ("#1e6fff", "蓝"), ("#ff7a00", "橙"),
    ("#8e24aa", "紫"), ("#e6007e", "品红"), ("#00acc1", "青"), ("#f9a825", "黄"),
]

TEXT_FONT_FAMILY = "Microsoft YaHei UI"


@dataclass
class AnnObject:
    type: str  # path / brush / text / arrow / rect / ellipse
    color: str = "#e53935"
    width: float = 6.0
    opacity: float = 0.65
    points: list = field(default_factory=list)   # path/brush: [(x, y), ...]
    gaps: list = field(default_factory=list)     # path: 每段是否断线
    x: float = 0.0                               # text/arrow/rect/ellipse
    y: float = 0.0
    x2: float = 0.0                              # arrow 终点
    y2: float = 0.0
    w: float = 0.0                               # rect/ellipse
    h: float = 0.0
    text: str = ""
    font_size: float = 28.0
    boxed: bool = False
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])

    # ------------------------------------------------------------ 序列化
    def to_dict(self) -> dict:
        d = {
            "type": self.type, "color": self.color,
            "width": round(self.width, 2), "opacity": round(self.opacity, 3),
            "id": self.id,
        }
        if self.type in ("path", "brush"):
            d["points"] = [[round(px, 1), round(py, 1)] for px, py in self.points]
            if self.type == "path":
                d["gaps"] = [bool(g) for g in self.gaps]
        elif self.type == "text":
            d.update(x=round(self.x, 1), y=round(self.y, 1), text=self.text,
                     font_size=self.font_size, boxed=self.boxed)
        elif self.type == "arrow":
            d.update(x=round(self.x, 1), y=round(self.y, 1),
                     x2=round(self.x2, 1), y2=round(self.y2, 1))
        elif self.type in ("rect", "ellipse"):
            d.update(x=round(self.x, 1), y=round(self.y, 1),
                     w=round(self.w, 1), h=round(self.h, 1))
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "AnnObject":
        obj = cls(type=d["type"], color=d.get("color", "#e53935"),
                  width=d.get("width", 6.0), opacity=d.get("opacity", 0.65),
                  id=d.get("id", uuid.uuid4().hex[:8]))
        obj.points = [tuple(p) for p in d.get("points", [])]
        obj.gaps = list(d.get("gaps", []))
        obj.x, obj.y = d.get("x", 0.0), d.get("y", 0.0)
        obj.x2, obj.y2 = d.get("x2", 0.0), d.get("y2", 0.0)
        obj.w, obj.h = d.get("w", 0.0), d.get("h", 0.0)
        obj.text = d.get("text", "")
        obj.font_size = d.get("font_size", 28.0)
        obj.boxed = d.get("boxed", False)
        return obj

    # ------------------------------------------------------------ 几何
    def bbox(self) -> QRectF:
        if self.type in ("path", "brush"):
            if not self.points:
                return QRectF()
            xs = [p[0] for p in self.points]
            ys = [p[1] for p in self.points]
            m = self.width / 2 + 2
            return QRectF(min(xs) - m, min(ys) - m,
                          max(xs) - min(xs) + 2 * m, max(ys) - min(ys) + 2 * m)
        if self.type == "text":
            return text_bbox(self)
        if self.type == "arrow":
            m = arrow_head_len(self) + self.width
            return QRectF(min(self.x, self.x2) - m, min(self.y, self.y2) - m,
                          abs(self.x2 - self.x) + 2 * m,
                          abs(self.y2 - self.y) + 2 * m)
        return QRectF(self.x, self.y, self.w, self.h).normalized()

    def translate(self, dx: float, dy: float) -> None:
        if self.type in ("path", "brush"):
            self.points = [(px + dx, py + dy) for px, py in self.points]
        else:
            self.x += dx
            self.y += dy
            if self.type == "arrow":
                self.x2 += dx
                self.y2 += dy

    def handles(self) -> list[tuple[float, float]]:
        """缩放/端点手柄位置（原图坐标）。"""
        if self.type == "arrow":
            return [(self.x, self.y), (self.x2, self.y2)]
        if self.type in ("rect", "ellipse"):
            r = QRectF(self.x, self.y, self.w, self.h).normalized()
            return [(r.left(), r.top()), (r.right(), r.top()),
                    (r.right(), r.bottom()), (r.left(), r.bottom())]
        return []

    def drag_handle(self, index: int, px: float, py: float) -> None:
        if self.type == "arrow":
            if index == 0:
                self.x, self.y = px, py
            else:
                self.x2, self.y2 = px, py
        elif self.type in ("rect", "ellipse"):
            r = QRectF(self.x, self.y, self.w, self.h).normalized()
            corners = [(r.left(), r.top()), (r.right(), r.top()),
                       (r.right(), r.bottom()), (r.left(), r.bottom())]
            ox, oy = corners[(index + 2) % 4]  # 对角固定
            self.x, self.y = min(ox, px), min(oy, py)
            self.w, self.h = abs(px - ox), abs(py - oy)


# --------------------------------------------------------------------- 绘制
def _qcolor(obj: AnnObject) -> QColor:
    c = QColor(obj.color)
    c.setAlphaF(max(0.05, min(1.0, obj.opacity)))
    return c


def _pen(obj: AnnObject, width: float | None = None) -> QPen:
    pen = QPen(_qcolor(obj), obj.width if width is None else width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return pen


def arrow_head_len(obj: AnnObject) -> float:
    length = math.hypot(obj.x2 - obj.x, obj.y2 - obj.y)
    return max(10.0, min(obj.width * 3.4, length * 0.45 if length else 10.0))


def draw_object(p: QPainter, obj: AnnObject) -> None:
    """在已变换到原图坐标的 painter 上绘制对象。"""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    if obj.type in ("path", "brush"):
        if len(obj.points) >= 2:
            p.setPen(_pen(obj))
            p.setBrush(Qt.BrushStyle.NoBrush)
            for i, (a, b) in enumerate(zip(obj.points[:-1], obj.points[1:])):
                if obj.type == "path" and i < len(obj.gaps) and obj.gaps[i]:
                    pen = _pen(obj)
                    pen.setStyle(Qt.PenStyle.DashLine)
                    pen.setDashPattern([2.2, 1.6])
                    p.setPen(pen)
                else:
                    p.setPen(_pen(obj))
                p.drawLine(QPointF(*a), QPointF(*b))
            # 圆头连接点，避免折角处露白
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(_qcolor(obj)))
            r = obj.width / 2
            for pt in obj.points:
                p.drawEllipse(QPointF(*pt), r, r)
    elif obj.type == "arrow":
        _draw_arrow(p, obj)
    elif obj.type in ("rect", "ellipse"):
        p.setPen(_pen(obj))
        p.setBrush(Qt.BrushStyle.NoBrush)
        rect = QRectF(obj.x, obj.y, obj.w, obj.h).normalized()
        if obj.type == "rect":
            radius = min(10.0, rect.width() / 6, rect.height() / 6)
            p.drawRoundedRect(rect, radius, radius)
        else:
            p.drawEllipse(rect)
    elif obj.type == "text":
        _draw_text(p, obj)
    p.restore()


def _draw_arrow(p: QPainter, obj: AnnObject) -> None:
    x1, y1, x2, y2 = obj.x, obj.y, obj.x2, obj.y2
    length = math.hypot(x2 - x1, y2 - y1)
    if length < 1:
        return
    ux, uy = (x2 - x1) / length, (y2 - y1) / length
    head = arrow_head_len(obj)
    half = head * 0.42
    bx, by = x2 - ux * head, y2 - uy * head  # 箭头头部底边中心
    # 箭杆（缩短到头部底边）
    p.setPen(_pen(obj))
    p.drawLine(QPointF(x1, y1), QPointF(bx, by))
    # 实心箭头
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(_qcolor(obj)))
    tri = QPolygonF([
        QPointF(x2, y2),
        QPointF(bx - uy * half, by + ux * half),
        QPointF(bx + uy * half, by - ux * half),
    ])
    p.drawPolygon(tri)
    r = obj.width / 2
    p.drawEllipse(QPointF(x1, y1), r, r)


def _font(obj: AnnObject) -> QFont:
    f = QFont(TEXT_FONT_FAMILY)
    f.setPixelSize(max(8, int(round(obj.font_size))))
    f.setBold(True)
    return f


def text_bbox(obj: AnnObject) -> QRectF:
    fm = QFontMetricsF(_font(obj))
    lines = (obj.text or " ").split("\n")
    w = max(fm.horizontalAdvance(line) for line in lines)
    lh = obj.font_size * 1.3
    h = lh * len(lines)
    pad = obj.font_size * 0.35 if obj.boxed else obj.font_size * 0.1
    return QRectF(obj.x - pad, obj.y - pad, w + 2 * pad, h + 2 * pad)


def _draw_text(p: QPainter, obj: AnnObject) -> None:
    if not obj.text:
        return
    font = _font(obj)
    p.setFont(font)
    if obj.boxed:
        rect = text_bbox(obj)
        bg = QColor(255, 255, 255, int(225 * min(1.0, obj.opacity + 0.25)))
        p.setBrush(QBrush(bg))
        border_w = max(1.5, obj.font_size / 14)
        p.setPen(_pen(obj, border_w))
        radius = min(10.0, obj.font_size * 0.3)
        p.drawRoundedRect(rect, radius, radius)
    p.setPen(QPen(_qcolor(obj)))
    fm = QFontMetricsF(font)
    lh = obj.font_size * 1.3
    ascent = fm.ascent()
    for i, line in enumerate(obj.text.split("\n")):
        p.drawText(QPointF(obj.x, obj.y + ascent + i * lh), line)


# --------------------------------------------------------------------- 命中
def _dist_point_segment(px, py, ax, ay, bx, by) -> float:
    dx, dy = bx - ax, by - ay
    length2 = dx * dx + dy * dy
    if length2 == 0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def hit_test(obj: AnnObject, px: float, py: float, tol: float,
             inside_pass: bool = False) -> bool:
    """tol 为原图坐标下的容差。inside_pass=True 时形状内部也算命中（第二遍）。"""
    if obj.type in ("path", "brush"):
        limit = max(obj.width / 2, tol)
        return any(
            _dist_point_segment(px, py, a[0], a[1], b[0], b[1]) <= limit
            for a, b in zip(obj.points[:-1], obj.points[1:])
        )
    if obj.type == "arrow":
        if math.hypot(px - obj.x2, py - obj.y2) <= arrow_head_len(obj):
            return True
        return _dist_point_segment(px, py, obj.x, obj.y, obj.x2, obj.y2) \
            <= max(obj.width / 2, tol)
    if obj.type == "text":
        return text_bbox(obj).contains(px, py)
    if obj.type in ("rect", "ellipse"):
        r = QRectF(obj.x, obj.y, obj.w, obj.h).normalized()
        limit = max(obj.width / 2, tol)
        if obj.type == "rect":
            edges = [
                (r.left(), r.top(), r.right(), r.top()),
                (r.right(), r.top(), r.right(), r.bottom()),
                (r.right(), r.bottom(), r.left(), r.bottom()),
                (r.left(), r.bottom(), r.left(), r.top()),
            ]
            if any(_dist_point_segment(px, py, *e) <= limit for e in edges):
                return True
        else:
            cx, cy = r.center().x(), r.center().y()
            rx, ry = max(r.width() / 2, 1), max(r.height() / 2, 1)
            pts = [(cx + rx * math.cos(t), cy + ry * math.sin(t))
                   for t in [i * math.pi / 32 for i in range(64)]]
            if any(_dist_point_segment(px, py, a[0], a[1], b[0], b[1]) <= limit
                   for a, b in zip(pts, pts[1:] + pts[:1])):
                return True
        return inside_pass and r.contains(px, py)
    return False
