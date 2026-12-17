"""画布控件：图片显示、缩放平移、各工具的鼠标交互、对象选中编辑。"""
from __future__ import annotations

import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QPlainTextEdit, QWidget

from .objects import AnnObject, draw_object, hit_test

TOOLS = ("select", "path", "brush", "text", "arrow", "rect", "ellipse")

HINTS = {
    "select": "点击对象选中，拖动移动；双击文字可编辑；Del 删除",
    "path": "点击线路起点，移动预览，弯折/分支处点击加途经点，双击或回车完成，右键撤销途经点，Esc 取消",
    "brush": "按住拖动自由涂抹补线",
    "text": "点击图片放置文字，输入后点空白处或 Ctrl+回车确认",
    "arrow": "按住拖动创建箭头（Shift 锁定角度）",
    "rect": "按住拖动框选矩形（Shift 正方形）",
    "ellipse": "按住拖动框选圆形（Shift 正圆）",
}


class Canvas(QWidget):
    selection_changed = Signal()
    hint_changed = Signal(str)
    zoom_changed = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAcceptDrops(True)

        self.pixmap: QPixmap | None = None
        self.tracer = None
        self.tracer_ready = False
        self.objects: list[AnnObject] = []
        self.selected_id: str | None = None
        self.tool = "select"
        self.style = {"color": "#e53935", "width": 6.0, "opacity": 0.65,
                      "font_size": 28.0, "boxed": False}

        self.scale = 1.0
        self.offset = QPointF(0, 0)

        # 回调（主窗口注入）：变更前存历史、变更后标脏
        self.before_mutation = lambda: None
        self.after_mutation = lambda: None

        # 交互状态
        self._space_down = False
        self._panning = None            # (start_screen, start_offset)
        self._drag_obj = None           # (obj, last_img_pos, moved)
        self._drag_handle = None        # (obj, handle_index)
        self._creating: AnnObject | None = None
        self._create_start = None
        self._brush_points: list = []
        self._waypoints: list = []
        self._preview_pts: list = []
        self._preview_gaps: list = []
        self._committed_preview = ([], [])
        self._hover_img = None
        self._hover_snap = None         # (x, y, snapped)
        self._last_preview_time = 0.0
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.timeout.connect(self._update_preview)

        # 文字内嵌编辑器
        self._editor = QPlainTextEdit(self)
        self._editor.hide()
        self._editor.setStyleSheet(
            "QPlainTextEdit{background:rgba(255,255,255,235);"
            "border:1.5px solid #0071e3;border-radius:6px;padding:2px;}")
        self._editor.focusOutEvent = self._editor_focus_out
        self._editor.keyPressEvent = self._editor_key_press
        self._editing_id: str | None = None
        self._editing_original = ""
        self._editing_is_new = False

    # ------------------------------------------------------------ 基础
    def set_image(self, pixmap: QPixmap) -> None:
        self.pixmap = pixmap
        self.tracer = None
        self.tracer_ready = False
        self.objects = []
        self.selected_id = None
        self._waypoints = []
        self._preview_pts = []
        self.fit_view()
        self._emit_hint()
        self.update()

    def set_tool(self, tool: str) -> None:
        if tool != "path":
            self._cancel_path()
        self.tool = tool
        cursors = {"select": Qt.CursorShape.ArrowCursor,
                   "text": Qt.CursorShape.IBeamCursor}
        self.setCursor(cursors.get(tool, Qt.CursorShape.CrossCursor))
        self._emit_hint()
        self.update()

    def _emit_hint(self) -> None:
        if self.pixmap is None:
            self.hint_changed.emit("打开图片开始：Ctrl+O 打开，或把图片拖进来，或 Ctrl+V 粘贴截图")
        elif self.tool == "path" and not self.tracer_ready:
            self.hint_changed.emit("正在分析线路结构，稍等片刻即可使用着色工具…")
        elif self.tool == "path" and self._waypoints:
            self.hint_changed.emit(
                f"已选 {len(self._waypoints)} 个点，继续点击加途经点，"
                "双击或回车完成，右键撤销上一个点，Esc 取消")
        else:
            self.hint_changed.emit(HINTS[self.tool])

    def selected_object(self) -> AnnObject | None:
        for o in self.objects:
            if o.id == self.selected_id:
                return o
        return None

    def select(self, obj_id: str | None) -> None:
        if self.selected_id != obj_id:
            self.selected_id = obj_id
            self.selection_changed.emit()
            self.update()

    # ------------------------------------------------------------ 坐标变换
    def img_to_screen(self, x: float, y: float) -> QPointF:
        return QPointF(self.offset.x() + x * self.scale,
                       self.offset.y() + y * self.scale)

    def screen_to_img(self, pos: QPointF) -> tuple[float, float]:
        return ((pos.x() - self.offset.x()) / self.scale,
                (pos.y() - self.offset.y()) / self.scale)

    def fit_view(self) -> None:
        if self.pixmap is None:
            return
        vw, vh = max(self.width(), 50), max(self.height(), 50)
        iw, ih = self.pixmap.width(), self.pixmap.height()
        self.scale = min(vw / iw, vh / ih) * 0.98
        self.offset = QPointF((vw - iw * self.scale) / 2,
                              (vh - ih * self.scale) / 2)
        self.zoom_changed.emit(self.scale)
        self.update()

    def zoom_100(self) -> None:
        self._zoom_to(1.0, QPointF(self.width() / 2, self.height() / 2))

    def zoom_by(self, factor: float) -> None:
        self._zoom_to(self.scale * factor,
                      QPointF(self.width() / 2, self.height() / 2))

    def _zoom_to(self, new_scale: float, center: QPointF) -> None:
        new_scale = min(max(new_scale, 0.02), 20.0)
        ix, iy = self.screen_to_img(center)
        self.scale = new_scale
        self.offset = QPointF(center.x() - ix * new_scale,
                              center.y() - iy * new_scale)
        self.zoom_changed.emit(self.scale)
        self.update()

    # ------------------------------------------------------------ 绘制
    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#e9e9ee"))
        if self.pixmap is None:
            p.setPen(QColor("#8a8a93"))
            f = QFont("Microsoft YaHei UI")
            f.setPixelSize(16)
            p.setFont(f)
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter,
                       "打开图片开始着色\n\nCtrl+O 打开 · 拖拽图片进来 · Ctrl+V 粘贴截图")
            return
        p.save()
        p.translate(self.offset)
        p.scale(self.scale, self.scale)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        # 图片阴影边框
        p.setPen(QPen(QColor(0, 0, 0, 60), 1 / self.scale))
        p.drawRect(QRectF(0, 0, self.pixmap.width(), self.pixmap.height()))
        p.drawPixmap(0, 0, self.pixmap)
        for obj in self.objects:
            if obj.id == self._editing_id:
                continue
            draw_object(p, obj)
        if self._creating is not None:
            draw_object(p, self._creating)
        if len(self._brush_points) >= 2:
            tmp = AnnObject(type="brush", points=self._brush_points,
                            **self._style_kwargs())
            draw_object(p, tmp)
        if self._preview_pts:
            tmp = AnnObject(type="path", points=self._preview_pts,
                            gaps=self._preview_gaps, **self._style_kwargs())
            draw_object(p, tmp)
        p.restore()

        # 途经点与吸附标记（屏幕坐标，恒定大小）
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        for wx, wy in self._waypoints:
            c = self.img_to_screen(wx, wy)
            p.setPen(QPen(QColor("#0071e3"), 2))
            p.setBrush(QColor(255, 255, 255, 230))
            p.drawEllipse(c, 5, 5)
        if self.tool == "path" and self._hover_snap is not None \
                and self.tracer_ready:
            sx, sy, snapped = self._hover_snap
            c = self.img_to_screen(sx, sy)
            if snapped:
                p.setPen(QPen(QColor("#0071e3"), 2))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(c, 8, 8)
                p.setBrush(QColor("#0071e3"))
                p.drawEllipse(c, 2.5, 2.5)
            else:
                p.setPen(QPen(QColor("#b0b0b8"), 1.5, Qt.PenStyle.DashLine))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(c, 8, 8)

        # 选中框与手柄
        sel = self.selected_object()
        if sel is not None and self._editing_id != sel.id:
            bb = sel.bbox()
            tl = self.img_to_screen(bb.left(), bb.top())
            br = self.img_to_screen(bb.right(), bb.bottom())
            rect = QRectF(tl, br).adjusted(-4, -4, 4, 4)
            p.setPen(QPen(QColor("#0071e3"), 1.5, Qt.PenStyle.DashLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(rect, 4, 4)
            p.setPen(QPen(QColor("#0071e3"), 1.5))
            p.setBrush(QColor(255, 255, 255))
            for hx, hy in sel.handles():
                c = self.img_to_screen(hx, hy)
                p.drawRect(QRectF(c.x() - 5, c.y() - 5, 10, 10))

    def _style_kwargs(self) -> dict:
        return {"color": self.style["color"], "width": self.style["width"],
                "opacity": self.style["opacity"]}

    def render_to_image(self) -> QImage | None:
        if self.pixmap is None:
            return None
        img = QImage(self.pixmap.size(), QImage.Format.Format_ARGB32)
        img.fill(Qt.GlobalColor.white)
        p = QPainter(img)
        p.drawPixmap(0, 0, self.pixmap)
        for obj in self.objects:
            draw_object(p, obj)
        p.end()
        return img

    # ------------------------------------------------------------ 鼠标
    def wheelEvent(self, event) -> None:
        if self.pixmap is None:
            return
        factor = 1.15 ** (event.angleDelta().y() / 120.0)
        self._zoom_to(self.scale * factor, event.position())

    def mousePressEvent(self, event) -> None:
        self.setFocus()
        if self.pixmap is None:
            return
        pos = event.position()
        ix, iy = self.screen_to_img(pos)
        button = event.button()

        if button == Qt.MouseButton.MiddleButton or self._space_down:
            self._panning = (pos, QPointF(self.offset))
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            return
        if button == Qt.MouseButton.RightButton:
            if self.tool == "path" and self._waypoints:
                self._waypoints.pop()
                self._refresh_committed_preview()
                self._update_preview()
                self._emit_hint()
                self.update()
            else:
                self._panning = (pos, QPointF(self.offset))
            return
        if button != Qt.MouseButton.LeftButton:
            return

        if self.tool == "select":
            self._select_press(ix, iy)
        elif self.tool == "path":
            if self.tracer_ready:
                sx, sy, _ = self._snap(ix, iy)
                self._waypoints.append((sx, sy))
                self._refresh_committed_preview()
                self._update_preview()
                self._emit_hint()
                self.update()
        elif self.tool == "brush":
            self._brush_points = [(ix, iy)]
        elif self.tool == "text":
            self._text_press(ix, iy)
        elif self.tool in ("arrow", "rect", "ellipse"):
            self._create_start = (ix, iy)
            self._creating = AnnObject(type=self.tool, x=ix, y=iy, x2=ix, y2=iy,
                                       **self._style_kwargs())

    def mouseMoveEvent(self, event) -> None:
        pos = event.position()
        ix, iy = self.screen_to_img(pos)
        self._hover_img = (ix, iy)
        if self._panning is not None:
            start_pos, start_off = self._panning
            self.offset = start_off + (pos - start_pos)
            self.update()
            return
        if self._drag_handle is not None:
            obj, idx = self._drag_handle
            obj.drag_handle(idx, ix, iy)
            self.update()
            return
        if self._drag_obj is not None:
            obj, last, moved = self._drag_obj
            dx, dy = ix - last[0], iy - last[1]
            if not moved and math.hypot(dx, dy) * self.scale < 2:
                return
            if not moved:
                self.before_mutation()
            obj.translate(dx, dy)
            self._drag_obj = (obj, (ix, iy), True)
            self.update()
            return
        if self.tool == "brush" and self._brush_points:
            last = self._brush_points[-1]
            if math.hypot(ix - last[0], iy - last[1]) >= max(1.0, 2 / self.scale):
                self._brush_points.append((ix, iy))
                self.update()
            return
        if self._creating is not None:
            self._update_creating(ix, iy, event.modifiers())
            self.update()
            return
        if self.tool == "path" and self.tracer_ready:
            self._hover_snap = self._snap(ix, iy)
            if self._waypoints:
                now = time.time()
                if now - self._last_preview_time >= 0.04:
                    self._update_preview()
                elif not self._preview_timer.isActive():
                    self._preview_timer.start(45)
            self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() in (Qt.MouseButton.MiddleButton,
                              Qt.MouseButton.RightButton) \
                or self._panning is not None:
            if self._panning is not None:
                self._panning = None
                self.set_tool(self.tool)  # 恢复光标
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self._drag_handle is not None:
            self._drag_handle = None
            self.after_mutation()
            return
        if self._drag_obj is not None:
            _, _, moved = self._drag_obj
            self._drag_obj = None
            if moved:
                self.after_mutation()
            return
        if self.tool == "brush" and self._brush_points:
            pts = _smooth(self._brush_points)
            self._brush_points = []
            if len(pts) >= 2:
                self.before_mutation()
                obj = AnnObject(type="brush", points=pts, **self._style_kwargs())
                self.objects.append(obj)
                self.after_mutation()
                self.select(obj.id)
            self.update()
            return
        if self._creating is not None:
            obj, self._creating = self._creating, None
            ok = False
            if obj.type == "arrow":
                ok = math.hypot(obj.x2 - obj.x, obj.y2 - obj.y) > 4
            else:
                ok = obj.w > 3 and obj.h > 3
            if ok:
                self.before_mutation()
                self.objects.append(obj)
                self.after_mutation()
                self.select(obj.id)
            self.update()

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton or self.pixmap is None:
            return
        ix, iy = self.screen_to_img(event.position())
        if self.tool == "path" and self._waypoints:
            # 双击的第二次按下已加了一个途经点，去掉近重复点
            if len(self._waypoints) >= 2:
                a, b = self._waypoints[-2], self._waypoints[-1]
                if math.hypot(a[0] - b[0], a[1] - b[1]) < 4 / self.scale + 2:
                    self._waypoints.pop()
            sx, sy, _ = self._snap(ix, iy)
            if not self._waypoints or math.hypot(
                    sx - self._waypoints[-1][0],
                    sy - self._waypoints[-1][1]) > 2:
                self._waypoints.append((sx, sy))
            self._finish_path()
        elif self.tool in ("select", "text"):
            obj = self._hit(ix, iy)
            if obj is not None and obj.type == "text":
                self.select(obj.id)
                self._start_text_edit(obj, is_new=False)

    def keyPressEvent(self, event) -> None:
        key = event.key()
        if key == Qt.Key.Key_Space:
            self._space_down = True
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        elif key == Qt.Key.Key_Escape:
            if self._waypoints:
                self._cancel_path()
            elif self._creating is not None:
                self._creating = None
                self.update()
            else:
                self.select(None)
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if self.tool == "path" and len(self._waypoints) >= 2:
                self._finish_path()
        else:
            super().keyPressEvent(event)

    def keyReleaseEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Space:
            self._space_down = False
            self.set_tool(self.tool)
        super().keyReleaseEvent(event)

    # ------------------------------------------------------------ 选择工具
    def _hit(self, ix: float, iy: float) -> AnnObject | None:
        tol = 7 / self.scale
        for obj in reversed(self.objects):
            if hit_test(obj, ix, iy, tol, inside_pass=False):
                return obj
        for obj in reversed(self.objects):
            if hit_test(obj, ix, iy, tol, inside_pass=True):
                return obj
        return None

    def _select_press(self, ix: float, iy: float) -> None:
        sel = self.selected_object()
        if sel is not None:
            for idx, (hx, hy) in enumerate(sel.handles()):
                c = self.img_to_screen(hx, hy)
                m = self.img_to_screen(ix, iy)
                if abs(c.x() - m.x()) <= 8 and abs(c.y() - m.y()) <= 8:
                    self.before_mutation()
                    self._drag_handle = (sel, idx)
                    return
        obj = self._hit(ix, iy)
        if obj is not None:
            self.select(obj.id)
            self._drag_obj = (obj, (ix, iy), False)
        else:
            self.select(None)

    def delete_selected(self) -> None:
        sel = self.selected_object()
        if sel is None:
            return
        self.before_mutation()
        self.objects = [o for o in self.objects if o.id != sel.id]
        self.selected_id = None
        self.after_mutation()
        self.selection_changed.emit()
        self.update()

    # ------------------------------------------------------------ 着色工具
    def _snap(self, ix: float, iy: float):
        radius = min(max(24 / self.scale, 8.0), 60.0)
        return self.tracer.snap(ix, iy, radius=radius)

    def _refresh_committed_preview(self) -> None:
        if len(self._waypoints) >= 2:
            self._committed_preview = self.tracer.route(
                self._waypoints, preview=True)
        elif self._waypoints:
            self._committed_preview = (list(self._waypoints), [])
        else:
            self._committed_preview = ([], [])

    def _update_preview(self) -> None:
        if not self._waypoints or self._hover_img is None \
                or not self.tracer_ready:
            self._preview_pts, self._preview_gaps = [], []
            return
        self._last_preview_time = time.time()
        sx, sy, _ = self._snap(*self._hover_img)
        base_pts, base_gaps = self._committed_preview
        seg_pts, seg_gaps = self.tracer.route(
            [self._waypoints[-1], (sx, sy)], preview=True)
        if len(base_pts) >= 2:
            self._preview_pts = base_pts + seg_pts[1:]
            self._preview_gaps = base_gaps + seg_gaps
        else:
            self._preview_pts, self._preview_gaps = seg_pts, seg_gaps
        self.update()

    def _finish_path(self) -> None:
        if len(self._waypoints) < 2:
            self._cancel_path()
            return
        pts, gaps = self.tracer.route(self._waypoints, preview=False)
        self._waypoints = []
        self._preview_pts, self._preview_gaps = [], []
        self._committed_preview = ([], [])
        if len(pts) >= 2:
            self.before_mutation()
            obj = AnnObject(type="path", points=pts, gaps=gaps,
                            **self._style_kwargs())
            self.objects.append(obj)
            self.after_mutation()
            self.select(obj.id)
        self._emit_hint()
        self.update()

    def _cancel_path(self) -> None:
        self._waypoints = []
        self._preview_pts, self._preview_gaps = [], []
        self._committed_preview = ([], [])
        self._emit_hint()
        self.update()

    # ------------------------------------------------------------ 创建形状/箭头
    def _update_creating(self, ix: float, iy: float, modifiers) -> None:
        obj = self._creating
        sx, sy = self._create_start
        shift = bool(modifiers & Qt.KeyboardModifier.ShiftModifier)
        if obj.type == "arrow":
            if shift:
                ang = math.atan2(iy - sy, ix - sx)
                step = math.pi / 12
                ang = round(ang / step) * step
                length = math.hypot(ix - sx, iy - sy)
                ix, iy = sx + length * math.cos(ang), sy + length * math.sin(ang)
            obj.x, obj.y, obj.x2, obj.y2 = sx, sy, ix, iy
        else:
            w, h = ix - sx, iy - sy
            if shift:
                side = max(abs(w), abs(h))
                w = math.copysign(side, w or 1)
                h = math.copysign(side, h or 1)
            obj.x, obj.y = min(sx, sx + w), min(sy, sy + h)
            obj.w, obj.h = abs(w), abs(h)

    # ------------------------------------------------------------ 文字工具
    def _text_press(self, ix: float, iy: float) -> None:
        obj = self._hit(ix, iy)
        if obj is not None and obj.type == "text":
            self.select(obj.id)
            self._start_text_edit(obj, is_new=False)
            return
        self.before_mutation()
        obj = AnnObject(type="text", x=ix, y=iy, text="",
                        color=self.style["color"],
                        opacity=max(self.style["opacity"], 0.9),
                        font_size=self.style["font_size"],
                        boxed=self.style["boxed"])
        self.objects.append(obj)
        self.select(obj.id)
        self._start_text_edit(obj, is_new=True)

    def _start_text_edit(self, obj: AnnObject, is_new: bool) -> None:
        if not is_new:
            self.before_mutation()
        self._editing_id = obj.id
        self._editing_original = obj.text
        self._editing_is_new = is_new
        pos = self.img_to_screen(obj.x, obj.y)
        font_px = max(12, int(obj.font_size * self.scale))
        self._editor.setFont(QFont("Microsoft YaHei UI", -1))
        f = self._editor.font()
        f.setPixelSize(font_px)
        f.setBold(True)
        self._editor.setFont(f)
        self._editor.setPlainText(obj.text)
        width = max(220, int(320 * min(self.scale, 1.5)))
        height = int(font_px * 1.9) + 16
        self._editor.setGeometry(int(pos.x()) - 4, int(pos.y()) - 4,
                                 width, height)
        self._editor.show()
        self._editor.setFocus()
        cursor = self._editor.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self._editor.setTextCursor(cursor)
        self.update()

    def _editor_key_press(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self._cancel_text_edit()
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and \
                event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self._commit_text_edit()
            return
        QPlainTextEdit.keyPressEvent(self._editor, event)

    def _editor_focus_out(self, event) -> None:
        if self._editing_id is not None:
            self._commit_text_edit()
        QPlainTextEdit.focusOutEvent(self._editor, event)

    def _commit_text_edit(self) -> None:
        obj = next((o for o in self.objects if o.id == self._editing_id), None)
        text = self._editor.toPlainText().strip("\n")
        self._editing_id = None
        self._editor.hide()
        if obj is not None:
            if text.strip():
                obj.text = text
                self.after_mutation()
            else:
                self.objects = [o for o in self.objects if o.id != obj.id]
                if self.selected_id == obj.id:
                    self.selected_id = None
                    self.selection_changed.emit()
        self.setFocus()
        self.update()

    def _cancel_text_edit(self) -> None:
        obj = next((o for o in self.objects if o.id == self._editing_id), None)
        is_new = self._editing_is_new
        self._editing_id = None
        self._editor.hide()
        if obj is not None:
            if is_new:
                self.objects = [o for o in self.objects if o.id != obj.id]
                if self.selected_id == obj.id:
                    self.selected_id = None
                    self.selection_changed.emit()
            else:
                obj.text = self._editing_original
        self.setFocus()
        self.update()

    # ------------------------------------------------------------ 拖拽打开
    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls() or event.mimeData().hasImage():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        # 实际加载由主窗口处理（通过回调）
        if hasattr(self, "on_drop"):
            self.on_drop(event.mimeData())
        event.acceptProposedAction()


def _smooth(points: list) -> list:
    """Chaikin 平滑两轮，让自由画笔线条顺滑。"""
    pts = list(points)
    for _ in range(2):
        if len(pts) < 3:
            break
        out = [pts[0]]
        for a, b in zip(pts[:-1], pts[1:]):
            out.append((a[0] * 0.75 + b[0] * 0.25, a[1] * 0.75 + b[1] * 0.25))
            out.append((a[0] * 0.25 + b[0] * 0.75, a[1] * 0.25 + b[1] * 0.75))
        out.append(pts[-1])
        pts = out
    return pts
