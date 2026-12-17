"""主窗口：工具栏、属性栏、菜单、撤销重做、工程文件、导出。"""
from __future__ import annotations

import base64
import json
from pathlib import Path

import numpy as np
from PySide6.QtCore import (QByteArray, QBuffer, QIODevice, QObject, QPointF,
                            QSize, Qt, QThread, Signal)
from PySide6.QtGui import (QAction, QColor, QFont, QIcon, QImage, QKeySequence,
                           QPainter, QPen, QPixmap, QPolygonF)
from PySide6.QtWidgets import (QAbstractSpinBox, QApplication, QButtonGroup,
                               QCheckBox, QColorDialog, QFileDialog, QFrame,
                               QHBoxLayout, QLabel, QLineEdit, QMainWindow,
                               QMessageBox, QPlainTextEdit, QProgressBar,
                               QPushButton, QSlider, QSpinBox, QStatusBar,
                               QToolButton, QVBoxLayout, QWidget)

from .canvas import Canvas
from .objects import PRESET_COLORS, AnnObject
from .tracer import LineTracer

APP_NAME = "线路原理图着色器"
PROJECT_EXT = ".wcp"

STYLE = """
QWidget { background: #f5f5f7; color: #1d1d1f;
          font-family: "Microsoft YaHei UI", "PingFang SC", sans-serif;
          font-size: 13px; }
QMenuBar { background: #ffffff; border-bottom: 1px solid #e3e3e8; padding: 2px 6px; }
QMenuBar::item { padding: 4px 10px; border-radius: 6px; background: transparent; }
QMenuBar::item:selected { background: #ececf0; }
QMenu { background: #ffffff; border: 1px solid #d8d8de; border-radius: 10px; padding: 5px; }
QMenu::item { padding: 6px 26px 6px 12px; border-radius: 6px; }
QMenu::item:selected { background: #0071e3; color: #ffffff; }
QMenu::separator { height: 1px; background: #e3e3e8; margin: 5px 10px; }
#toolbar { background: #ffffff; border-right: 1px solid #e3e3e8; }
#propbar { background: #ffffff; border-bottom: 1px solid #e3e3e8; }
QToolButton { border: none; border-radius: 10px; padding: 5px 2px;
              background: transparent; color: #3a3a3c; }
QToolButton:hover { background: #ececf0; }
QToolButton:checked { background: #e3f0ff; color: #0071e3; }
QPushButton { background: #ffffff; border: 1px solid #d2d2d7; border-radius: 8px;
              padding: 5px 14px; }
QPushButton:hover { background: #f0f0f4; }
QPushButton:pressed { background: #e3e3ea; }
QSlider::groove:horizontal { height: 5px; background: #dcdce2; border-radius: 2px; }
QSlider::sub-page:horizontal { background: #0071e3; border-radius: 2px; }
QSlider::handle:horizontal { width: 17px; height: 17px; margin: -6px 0;
    background: #ffffff; border: 1px solid #c6c6cc; border-radius: 9px; }
QSpinBox { background: #ffffff; border: 1px solid #d2d2d7; border-radius: 7px;
           padding: 3px 6px; }
QCheckBox { spacing: 6px; }
QCheckBox::indicator { width: 17px; height: 17px; border-radius: 5px;
    border: 1px solid #c6c6cc; background: #ffffff; }
QCheckBox::indicator:checked { background: #0071e3; border-color: #0071e3; }
QStatusBar { background: #ffffff; border-top: 1px solid #e3e3e8; }
QStatusBar::item { border: none; }
QProgressBar { border: none; background: #ececf0; border-radius: 3px; height: 6px; }
QProgressBar::chunk { background: #0071e3; border-radius: 3px; }
QLabel { background: transparent; }
"""


def make_icon(kind: str) -> QIcon:
    pm = QPixmap(56, 56)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pen = QPen(QColor("#3a3a3c"), 3.6)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    if kind == "select":
        p.setBrush(QColor("#3a3a3c"))
        p.drawPolygon(QPolygonF([QPointF(18, 10), QPointF(18, 42),
                                 QPointF(27, 34), QPointF(33, 47),
                                 QPointF(39, 44), QPointF(33, 31),
                                 QPointF(44, 31)]))
    elif kind == "path":
        pts = [QPointF(12, 42), QPointF(12, 20), QPointF(32, 20),
               QPointF(32, 38), QPointF(46, 38)]
        for a, b in zip(pts[:-1], pts[1:]):
            p.drawLine(a, b)
        p.setBrush(QColor("#0071e3"))
        p.setPen(QPen(QColor("#ffffff"), 2))
        for pt in (pts[0], pts[2], pts[-1]):
            p.drawEllipse(pt, 5.5, 5.5)
    elif kind == "brush":
        from PySide6.QtGui import QPainterPath
        path = QPainterPath(QPointF(10, 40))
        path.cubicTo(QPointF(20, 14), QPointF(30, 48), QPointF(46, 18))
        p.drawPath(path)
    elif kind == "text":
        f = QFont("Microsoft YaHei UI")
        f.setPixelSize(34)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor("#3a3a3c"))
        p.drawText(pm.rect(), Qt.AlignmentFlag.AlignCenter, "T")
    elif kind == "arrow":
        p.drawLine(QPointF(14, 42), QPointF(40, 16))
        p.setBrush(QColor("#3a3a3c"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(QPolygonF([QPointF(46, 10), QPointF(30, 13),
                                 QPointF(43, 26)]))
    elif kind == "rect":
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(11, 15, 34, 27, 5, 5)
    elif kind == "ellipse":
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(28, 28), 18, 15)
    p.end()
    return QIcon(pm)


class TracerWorker(QObject):
    finished = Signal(int, object)

    def __init__(self, generation: int, rgb: np.ndarray):
        super().__init__()
        self.generation = generation
        self.rgb = rgb

    def run(self) -> None:
        try:
            tracer = LineTracer(self.rgb)
        except Exception:
            tracer = None
        self.finished.emit(self.generation, tracer)



class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(1320, 880)
        self.setStyleSheet(STYLE)

        self.canvas = Canvas(self)
        self.canvas.before_mutation = self._push_history
        self.canvas.after_mutation = self._mark_dirty
        self.canvas.on_drop = self._on_drop
        self.canvas.selection_changed.connect(self._sync_property_bar)
        self.canvas.hint_changed.connect(self._set_hint)
        self.canvas.zoom_changed.connect(self._set_zoom_label)

        self.current_image: QImage | None = None
        self.image_name = ""
        self.project_path: Path | None = None
        self.dirty = False
        self.undo_stack: list[str] = []
        self.redo_stack: list[str] = []
        self._syncing = False
        self._burst_pushed = False
        self._tracer_gen = 0
        self._threads: list[QThread] = []
        self._workers: list = []  # 必须持有引用，否则 worker 被 GC 回收

        self._build_menus()
        self._build_layout()
        self._build_statusbar()
        self._set_tool("select")
        self._update_title()
        self._update_undo_actions()

    # ------------------------------------------------------------ 界面构建
    def _build_menus(self) -> None:
        mb = self.menuBar()
        m_file = mb.addMenu("文件")
        self._add_action(m_file, "打开图片/工程…", "Ctrl+O", self.open_file)
        self._add_action(m_file, "粘贴剪贴板图片", "Ctrl+V", self.paste_image)
        m_file.addSeparator()
        self._add_action(m_file, "保存工程", "Ctrl+S", self.save_project)
        self._add_action(m_file, "工程另存为…", "Ctrl+Shift+S",
                         lambda: self.save_project(save_as=True))
        m_file.addSeparator()
        self._add_action(m_file, "导出图片…", "Ctrl+E", self.export_image)
        self._add_action(m_file, "复制结果到剪贴板", "Ctrl+Shift+C",
                         self.copy_result)
        m_file.addSeparator()
        self._add_action(m_file, "退出", None, self.close)

        m_edit = mb.addMenu("编辑")
        self.act_undo = self._add_action(m_edit, "撤销", "Ctrl+Z", self.undo)
        self.act_redo = self._add_action(m_edit, "重做", "Ctrl+Y", self.redo)
        m_edit.addSeparator()
        self._add_action(m_edit, "删除选中对象", "Del",
                         self.canvas.delete_selected)

        m_view = mb.addMenu("视图")
        self._add_action(m_view, "适应窗口", "Ctrl+0", self.canvas.fit_view)
        self._add_action(m_view, "100% 显示", "Ctrl+1", self.canvas.zoom_100)
        self._add_action(m_view, "放大", "Ctrl++",
                         lambda: self.canvas.zoom_by(1.25))
        self._add_action(m_view, "缩小", "Ctrl+-",
                         lambda: self.canvas.zoom_by(0.8))

        m_help = mb.addMenu("帮助")
        self._add_action(m_help, "使用说明", None, self.show_help)
        self._add_action(m_help, "关于", None, self.show_about)

    def _add_action(self, menu, text, shortcut, slot):
        act = QAction(text, self)
        if shortcut:
            act.setShortcut(QKeySequence(shortcut))
            # 快捷键统一在 keyPressEvent 处理，避免与文字编辑冲突；
            # 这里仅用于菜单上显示
            act.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
        act.triggered.connect(slot)
        menu.addAction(act)
        return act

    def _build_layout(self) -> None:
        central = QWidget(self)
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        toolbar = QFrame(central)
        toolbar.setObjectName("toolbar")
        toolbar.setFixedWidth(78)
        tlay = QVBoxLayout(toolbar)
        tlay.setContentsMargins(7, 10, 7, 10)
        tlay.setSpacing(4)
        self.tool_buttons = {}
        group = QButtonGroup(self)
        group.setExclusive(True)
        for tool, label in [("select", "选择 V"), ("path", "着色 L"),
                            ("brush", "画笔 B"), ("text", "文字 T"),
                            ("arrow", "箭头 A"), ("rect", "矩形 R"),
                            ("ellipse", "圆形 C")]:
            btn = QToolButton(toolbar)
            btn.setIcon(make_icon(tool))
            btn.setIconSize(QSize(28, 28))
            btn.setText(label)
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            btn.setCheckable(True)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.setFixedHeight(60)
            btn.clicked.connect(lambda _=False, t=tool: self._set_tool(t))
            group.addButton(btn)
            tlay.addWidget(btn)
            self.tool_buttons[tool] = btn
        tlay.addStretch(1)
        root.addWidget(toolbar)

        right = QWidget(central)
        rlay = QVBoxLayout(right)
        rlay.setContentsMargins(0, 0, 0, 0)
        rlay.setSpacing(0)
        rlay.addWidget(self._build_property_bar(right))
        rlay.addWidget(self.canvas, 1)
        root.addWidget(right, 1)
        self.setCentralWidget(central)

    def _build_property_bar(self, parent) -> QFrame:
        bar = QFrame(parent)
        bar.setObjectName("propbar")
        bar.setFixedHeight(52)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(14, 6, 14, 6)
        lay.setSpacing(10)

        self.swatch_group = QButtonGroup(self)
        self.swatch_group.setExclusive(True)
        self.swatches = {}
        for hex_color, name in PRESET_COLORS:
            btn = QPushButton(bar)
            btn.setFixedSize(26, 26)
            btn.setCheckable(True)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.setToolTip(name)
            btn.setStyleSheet(
                f"QPushButton{{background:{hex_color};border:2px solid #ffffff;"
                f"border-radius:13px;}}"
                f"QPushButton:checked{{border:2.5px solid #0071e3;}}"
                f"QPushButton:hover{{border:2px solid #b9d6f7;}}")
            btn.clicked.connect(lambda _=False, c=hex_color: self._set_color(c))
            self.swatch_group.addButton(btn)
            lay.addWidget(btn)
            self.swatches[hex_color] = btn
        self.custom_color_btn = QPushButton("自定义", bar)
        self.custom_color_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.custom_color_btn.clicked.connect(self._pick_custom_color)
        lay.addWidget(self.custom_color_btn)

        vline = QFrame(bar)
        vline.setFrameShape(QFrame.Shape.VLine)
        vline.setStyleSheet("color:#e3e3e8;")
        lay.addWidget(vline)

        self.width_label = QLabel("线宽", bar)
        lay.addWidget(self.width_label)
        self.width_slider = QSlider(Qt.Orientation.Horizontal, bar)
        self.width_slider.setRange(1, 40)
        self.width_slider.setFixedWidth(110)
        self.width_slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.width_slider.valueChanged.connect(self._on_width_changed)
        self.width_slider.sliderReleased.connect(self._end_burst)
        lay.addWidget(self.width_slider)
        self.width_spin = QSpinBox(bar)
        self.width_spin.setRange(1, 60)
        self.width_spin.setFixedWidth(58)
        self.width_spin.valueChanged.connect(self._on_width_changed)
        self.width_spin.editingFinished.connect(self._end_burst)
        lay.addWidget(self.width_spin)

        self.opacity_label = QLabel("不透明度", bar)
        lay.addWidget(self.opacity_label)
        self.opacity_slider = QSlider(Qt.Orientation.Horizontal, bar)
        self.opacity_slider.setRange(10, 100)
        self.opacity_slider.setFixedWidth(100)
        self.opacity_slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.opacity_slider.valueChanged.connect(self._on_opacity_changed)
        self.opacity_slider.sliderReleased.connect(self._end_burst)
        lay.addWidget(self.opacity_slider)
        self.opacity_value = QLabel("65%", bar)
        self.opacity_value.setFixedWidth(40)
        lay.addWidget(self.opacity_value)

        self.font_label = QLabel("字号", bar)
        lay.addWidget(self.font_label)
        self.font_spin = QSpinBox(bar)
        self.font_spin.setRange(10, 160)
        self.font_spin.setFixedWidth(62)
        self.font_spin.valueChanged.connect(self._on_font_changed)
        self.font_spin.editingFinished.connect(self._end_burst)
        lay.addWidget(self.font_spin)
        self.boxed_check = QCheckBox("带边框", bar)
        self.boxed_check.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.boxed_check.toggled.connect(self._on_boxed_changed)
        lay.addWidget(self.boxed_check)

        lay.addStretch(1)
        fit_btn = QPushButton("适应窗口", bar)
        fit_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        fit_btn.clicked.connect(self.canvas.fit_view)
        lay.addWidget(fit_btn)
        zoom_btn = QPushButton("100%", bar)
        zoom_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        zoom_btn.clicked.connect(self.canvas.zoom_100)
        lay.addWidget(zoom_btn)
        return bar

    def _build_statusbar(self) -> None:
        bar = QStatusBar(self)
        self.hint_label = QLabel("", bar)
        bar.addWidget(self.hint_label, 1)
        self.progress = QProgressBar(bar)
        self.progress.setRange(0, 0)
        self.progress.setFixedWidth(140)
        self.progress.hide()
        bar.addPermanentWidget(self.progress)
        self.zoom_label = QLabel("", bar)
        self.zoom_label.setFixedWidth(64)
        self.zoom_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        bar.addPermanentWidget(self.zoom_label)
        self.setStatusBar(bar)

    # ------------------------------------------------------------ 工具与属性
    def _set_tool(self, tool: str) -> None:
        self.canvas.set_tool(tool)
        self.tool_buttons[tool].setChecked(True)
        self._sync_property_bar()
        self.canvas.setFocus()

    def _set_hint(self, text: str) -> None:
        self.hint_label.setText(text)

    def _set_zoom_label(self, scale: float) -> None:
        self.zoom_label.setText(f"{scale * 100:.0f}%")

    def _sync_property_bar(self) -> None:
        sel = self.canvas.selected_object()
        kind = sel.type if sel else self.canvas.tool
        is_text = kind == "text"
        for w in (self.width_label, self.width_slider, self.width_spin):
            w.setVisible(not is_text)
        for w in (self.font_label, self.font_spin, self.boxed_check):
            w.setVisible(is_text)
        self._syncing = True
        try:
            if sel is not None:
                color, width = sel.color, sel.width
                opacity, font_size, boxed = sel.opacity, sel.font_size, sel.boxed
            else:
                s = self.canvas.style
                color, width = s["color"], s["width"]
                opacity, font_size, boxed = s["opacity"], s["font_size"], s["boxed"]
            for hex_color, btn in self.swatches.items():
                btn.setChecked(hex_color.lower() == color.lower())
            self.width_slider.setValue(int(round(width)))
            self.width_spin.setValue(int(round(width)))
            self.opacity_slider.setValue(int(round(opacity * 100)))
            self.opacity_value.setText(f"{int(round(opacity * 100))}%")
            self.font_spin.setValue(int(round(font_size)))
            self.boxed_check.setChecked(boxed)
        finally:
            self._syncing = False

    def _apply_to_selected(self, **kwargs) -> None:
        sel = self.canvas.selected_object()
        if sel is None:
            return
        if not self._burst_pushed:
            self._push_history()
            self._burst_pushed = True
        for k, v in kwargs.items():
            setattr(sel, k, v)
        self.dirty = True
        self._update_title()
        self.canvas.update()

    def _end_burst(self) -> None:
        self._burst_pushed = False
        self.canvas.setFocus()

    def _set_color(self, color: str) -> None:
        self.canvas.style["color"] = color
        sel = self.canvas.selected_object()
        if sel is not None:
            self._push_history()
            sel.color = color
            self.dirty = True
            self._update_title()
            self.canvas.update()
        self.canvas.setFocus()

    def _pick_custom_color(self) -> None:
        color = QColorDialog.getColor(QColor(self.canvas.style["color"]),
                                      self, "选择颜色")
        if color.isValid():
            for btn in self.swatches.values():
                btn.setChecked(False)
            self._set_color(color.name())

    def _on_width_changed(self, value: int) -> None:
        if self._syncing:
            return
        self.canvas.style["width"] = float(value)
        self._syncing = True
        self.width_slider.setValue(value)
        self.width_spin.setValue(value)
        self._syncing = False
        self._apply_to_selected(width=float(value))

    def _on_opacity_changed(self, value: int) -> None:
        if self._syncing:
            return
        opacity = value / 100.0
        self.canvas.style["opacity"] = opacity
        self.opacity_value.setText(f"{value}%")
        self._apply_to_selected(opacity=opacity)

    def _on_font_changed(self, value: int) -> None:
        if self._syncing:
            return
        self.canvas.style["font_size"] = float(value)
        self._apply_to_selected(font_size=float(value))

    def _on_boxed_changed(self, checked: bool) -> None:
        if self._syncing:
            return
        self.canvas.style["boxed"] = checked
        sel = self.canvas.selected_object()
        if sel is not None and sel.type == "text":
            self._push_history()
            sel.boxed = checked
            self.dirty = True
            self._update_title()
            self.canvas.update()
        self.canvas.setFocus()

    # ------------------------------------------------------------ 历史
    def _snapshot(self) -> str:
        return json.dumps([o.to_dict() for o in self.canvas.objects],
                          ensure_ascii=False)

    def _push_history(self) -> None:
        snap = self._snapshot()
        if self.undo_stack and self.undo_stack[-1] == snap:
            return
        self.undo_stack.append(snap)
        if len(self.undo_stack) > 100:
            self.undo_stack.pop(0)
        self.redo_stack.clear()
        self._update_undo_actions()

    def _restore(self, snap: str) -> None:
        self.canvas.objects = [AnnObject.from_dict(d) for d in json.loads(snap)]
        if self.canvas.selected_object() is None:
            self.canvas.selected_id = None
        self.dirty = True
        self._update_title()
        self.canvas.selection_changed.emit()
        self.canvas.update()

    def undo(self) -> None:
        if not self.undo_stack:
            return
        self.redo_stack.append(self._snapshot())
        self._restore(self.undo_stack.pop())
        self._update_undo_actions()

    def redo(self) -> None:
        if not self.redo_stack:
            return
        self.undo_stack.append(self._snapshot())
        self._restore(self.redo_stack.pop())
        self._update_undo_actions()

    def _update_undo_actions(self) -> None:
        self.act_undo.setEnabled(bool(self.undo_stack))
        self.act_redo.setEnabled(bool(self.redo_stack))

    def _mark_dirty(self) -> None:
        self.dirty = True
        self._update_title()

    def _update_title(self) -> None:
        name = self.project_path.name if self.project_path else self.image_name
        title = APP_NAME
        if name:
            title += f" — {name}"
        if self.dirty:
            title += " *"
        self.setWindowTitle(title)

    # ------------------------------------------------------------ 图片加载
    def _confirm_discard(self) -> bool:
        if not self.dirty:
            return True
        ret = QMessageBox.question(
            self, "未保存的修改",
            "当前有未保存的修改，继续将丢失这些修改。是否继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        return ret == QMessageBox.StandardButton.Yes

    def open_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "打开图片或工程", "",
            "图片与工程 (*.jpg *.jpeg *.png *.bmp *.wcp);;"
            "图片 (*.jpg *.jpeg *.png *.bmp);;工程文件 (*.wcp)")
        if path:
            self.load_path(Path(path))

    def load_path(self, path: Path) -> None:
        if not self._confirm_discard():
            return
        if path.suffix.lower() == PROJECT_EXT:
            self._load_project(path)
            return
        image = QImage(str(path))
        if image.isNull():
            QMessageBox.warning(self, "打开失败", f"无法读取图片：{path.name}")
            return
        self.project_path = None
        self._set_image(image, path.name)

    def paste_image(self) -> None:
        image = QApplication.clipboard().image()
        if image.isNull():
            self._set_hint("剪贴板里没有图片")
            return
        if not self._confirm_discard():
            return
        self.project_path = None
        self._set_image(image, "剪贴板图片")

    def _on_drop(self, mime) -> None:
        if mime.hasUrls():
            for url in mime.urls():
                if url.isLocalFile():
                    self.load_path(Path(url.toLocalFile()))
                    return
        if mime.hasImage():
            image = QImage(mime.imageData())
            if not image.isNull() and self._confirm_discard():
                self.project_path = None
                self._set_image(image, "拖入的图片")

    def _set_image(self, image: QImage, name: str,
                   objects: list | None = None) -> None:
        self.current_image = image.convertToFormat(QImage.Format.Format_RGB888)
        self.image_name = name
        self.canvas.set_image(QPixmap.fromImage(self.current_image))
        if objects is not None:
            self.canvas.objects = objects
            self.canvas.update()
        self.undo_stack.clear()
        self.redo_stack.clear()
        self._update_undo_actions()
        self.dirty = False
        self._update_title()
        self._sync_property_bar()
        self._start_tracer()
        self.canvas.setFocus()

    def _start_tracer(self) -> None:
        self._tracer_gen += 1
        gen = self._tracer_gen
        rgb = qimage_to_numpy(self.current_image)
        worker = TracerWorker(gen, rgb)
        thread = QThread(self)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._on_tracer_done)
        worker.finished.connect(thread.quit)
        thread.finished.connect(
            lambda t=thread, w=worker: (self._threads.remove(t)
                                        if t in self._threads else None,
                                        self._workers.remove(w)
                                        if w in self._workers else None))
        self._threads.append(thread)
        self._workers.append(worker)
        self.progress.show()
        thread.start()

    def _on_tracer_done(self, generation: int, tracer) -> None:
        if generation != self._tracer_gen:
            return
        self.progress.hide()
        self.canvas.tracer = tracer
        self.canvas.tracer_ready = tracer is not None
        self.canvas._emit_hint()
        self.canvas.update()

    # ------------------------------------------------------------ 工程文件
    def save_project(self, save_as: bool = False) -> None:
        if self.current_image is None:
            QMessageBox.information(self, "提示", "还没有打开图片")
            return
        path = self.project_path
        if save_as or path is None:
            default = str(Path(self.image_name).with_suffix(PROJECT_EXT)) \
                if self.image_name else f"未命名{PROJECT_EXT}"
            chosen, _ = QFileDialog.getSaveFileName(
                self, "保存工程", default, f"工程文件 (*{PROJECT_EXT})")
            if not chosen:
                return
            path = Path(chosen)
            if path.suffix.lower() != PROJECT_EXT:
                path = path.with_suffix(PROJECT_EXT)
        buf = QBuffer()
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        self.current_image.save(buf, "PNG")
        data = {
            "app": APP_NAME, "version": 1,
            "image_name": self.image_name,
            "image_png_base64": base64.b64encode(
                bytes(buf.data())).decode("ascii"),
            "objects": [o.to_dict() for o in self.canvas.objects],
        }
        try:
            path.write_text(json.dumps(data, ensure_ascii=False),
                            encoding="utf-8")
        except OSError as e:
            QMessageBox.warning(self, "保存失败", str(e))
            return
        self.project_path = path
        self.dirty = False
        self._update_title()
        self._set_hint(f"工程已保存：{path.name}")

    def _load_project(self, path: Path) -> None:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            raw = base64.b64decode(data["image_png_base64"])
            image = QImage.fromData(QByteArray(raw), "PNG")
            if image.isNull():
                raise ValueError("工程内图片损坏")
            objects = [AnnObject.from_dict(d) for d in data.get("objects", [])]
        except Exception as e:
            QMessageBox.warning(self, "打开工程失败", str(e))
            return
        self.project_path = path
        self._set_image(image, data.get("image_name", path.name),
                        objects=objects)
        self._update_title()

    # ------------------------------------------------------------ 导出
    def export_image(self) -> None:
        img = self.canvas.render_to_image()
        if img is None:
            QMessageBox.information(self, "提示", "还没有打开图片")
            return
        default = str(Path(self.image_name).with_suffix("")) + "_着色.png" \
            if self.image_name else "着色结果.png"
        path, _selected = QFileDialog.getSaveFileName(
            self, "导出图片", default, "PNG 图片 (*.png);;JPG 图片 (*.jpg)")
        if not path:
            return
        fmt = "JPG" if path.lower().endswith((".jpg", ".jpeg")) else "PNG"
        if not img.save(path, fmt, 92 if fmt == "JPG" else -1):
            QMessageBox.warning(self, "导出失败", f"无法写入：{path}")
            return
        self._set_hint(f"已导出：{Path(path).name}")

    def copy_result(self) -> None:
        img = self.canvas.render_to_image()
        if img is None:
            QMessageBox.information(self, "提示", "还没有打开图片")
            return
        QApplication.clipboard().setImage(img)
        self._set_hint("着色结果已复制到剪贴板，可直接粘贴到报告或 PPT")

    # ------------------------------------------------------------ 键盘
    def keyPressEvent(self, event) -> None:
        focus = QApplication.focusWidget()
        in_text_input = isinstance(
            focus, (QPlainTextEdit, QLineEdit, QAbstractSpinBox))
        key = event.key()
        mods = event.modifiers()
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)

        if ctrl and key == Qt.Key.Key_O:
            self.open_file()
        elif ctrl and shift and key == Qt.Key.Key_S:
            self.save_project(save_as=True)
        elif ctrl and key == Qt.Key.Key_S:
            self.save_project()
        elif ctrl and key == Qt.Key.Key_E:
            self.export_image()
        elif in_text_input:
            super().keyPressEvent(event)
        elif ctrl and shift and key == Qt.Key.Key_C:
            self.copy_result()
        elif ctrl and key == Qt.Key.Key_Z:
            self.undo()
        elif ctrl and key == Qt.Key.Key_Y:
            self.redo()
        elif ctrl and key == Qt.Key.Key_V:
            self.paste_image()
        elif ctrl and key == Qt.Key.Key_0:
            self.canvas.fit_view()
        elif ctrl and key == Qt.Key.Key_1:
            self.canvas.zoom_100()
        elif ctrl and key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.canvas.zoom_by(1.25)
        elif ctrl and key == Qt.Key.Key_Minus:
            self.canvas.zoom_by(0.8)
        elif key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.canvas.delete_selected()
        elif not ctrl and not mods:
            tool_keys = {Qt.Key.Key_V: "select", Qt.Key.Key_L: "path",
                         Qt.Key.Key_B: "brush", Qt.Key.Key_T: "text",
                         Qt.Key.Key_A: "arrow", Qt.Key.Key_R: "rect",
                         Qt.Key.Key_C: "ellipse"}
            if key in tool_keys:
                self._set_tool(tool_keys[key])
            else:
                super().keyPressEvent(event)
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event) -> None:
        if self._confirm_discard():
            for thread in self._threads:
                thread.quit()
                thread.wait(3000)
            event.accept()
        else:
            event.ignore()

    # ------------------------------------------------------------ 帮助
    def show_help(self) -> None:
        QMessageBox.information(self, "使用说明", HELP_TEXT)

    def show_about(self) -> None:
        QMessageBox.information(
            self, "关于",
            f"{APP_NAME} v1.0\n\n沿原图线路自动吸附追踪着色，"
            "辅以文字、箭头、框选标注，专为系统原理图/线路图分析设计。")


HELP_TEXT = """【线路着色（核心功能）】
1. 按 L 或点左侧「着色」，在线路上点击起点（会自动吸附到线路中心）；
2. 移动鼠标，彩色路径会沿原图黑线实时预览；
3. 遇到弯折或分支路口，点击添加途经点引导方向；
4. 双击或按回车完成，右键撤销上一个途经点，Esc 取消。
虚线、断线处会自动用直线连接（预览时以虚线显示）。

【其他工具】
画笔 B：自由涂抹补线。文字 T：点击放置，可带边框。
箭头 A：拖动创建实心箭头。矩形 R / 圆形 C：拖动框选部件。
选择 V：点选对象拖动移动，拖手柄缩放/调箭头方向，Del 删除。
所有标注都是独立对象，可改色、改线宽、改透明度，不破坏原图。

【视图】滚轮缩放，空格拖动或中键/右键拖动平移，Ctrl+0 适应窗口，Ctrl+1 100%。

【文件】Ctrl+O 打开图片，Ctrl+V 粘贴截图，拖拽图片也可打开。
Ctrl+S 保存工程（.wcp，可再次打开继续编辑），Ctrl+E 导出图片，
Ctrl+Shift+C 复制结果到剪贴板。撤销 Ctrl+Z，重做 Ctrl+Y。"""


def qimage_to_numpy(image: QImage) -> np.ndarray:
    img = image.convertToFormat(QImage.Format.Format_RGB888)
    w, h = img.width(), img.height()
    arr = np.frombuffer(img.bits(), dtype=np.uint8)
    arr = arr.reshape(h, img.bytesPerLine())[:, : w * 3]
    return arr.reshape(h, w, 3).copy()
