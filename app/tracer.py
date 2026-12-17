"""线路追踪算法：二值化 -> 骨架化 -> 代价图 -> 最小代价寻路。

思路：
- 用 min(R,G,B) 作为“明度”，任何深色或高饱和彩色线条都算作线路；
- Otsu 二值化提取线条，骨架化得到单像素宽的线路中心线；
- 代价图：骨架上代价最低，离骨架越远代价按距离平方增长；
- 在代价图上寻路，路径自动贴合线路中心；断线/虚线处无骨架可走，
  代价梯度会使路径近似直线穿越缺口（满足“断线直线连接”）。
"""
from __future__ import annotations

import numpy as np
from scipy import ndimage

# 工作分辨率上限：超过则降采样计算骨架/代价图，坐标再映射回原图
MAX_WORK_DIM = 3000
# 代价函数 cost = 1 + COST_K * dist^2
COST_K = 0.04
# 距骨架超过该像素数（工作分辨率）视为“离线”路段，预览时画虚线
OFFLINE_DIST = 4.0


class LineTracer:
    """对一张图片预处理后，可反复做吸附与寻路。"""

    def __init__(self, rgb: np.ndarray):
        """rgb: HxWx3 uint8 数组（原图）。"""
        self.orig_h, self.orig_w = rgb.shape[:2]
        scale = min(1.0, MAX_WORK_DIM / max(self.orig_h, self.orig_w))
        self.scale = scale
        work = rgb
        if scale < 1.0:
            from PIL import Image

            img = Image.fromarray(rgb)
            work = np.asarray(
                img.resize(
                    (max(1, round(self.orig_w * scale)),
                     max(1, round(self.orig_h * scale))),
                    Image.LANCZOS,
                )
            )
        self.work_h, self.work_w = work.shape[:2]
        self._build(work)

    # ------------------------------------------------------------------ 构建
    def _build(self, work: np.ndarray) -> None:
        from skimage.filters import threshold_otsu
        from skimage.morphology import skeletonize

        # 明度：取三通道最小值，彩色线（红/绿/蓝等）同样被视为深色
        lightness = work.min(axis=2).astype(np.float32)
        darkness = 255.0 - lightness

        # Otsu 阈值；下限 50 防止把浅色底纹/噪点当线路，
        # 上限 200 防止浅灰线条被漏掉
        try:
            thr = float(threshold_otsu(darkness))
        except Exception:
            thr = 100.0
        thr = min(max(thr, 50.0), 200.0)
        binary = darkness > thr

        # 去掉小噪点（JPG 污点、扫描灰尘）
        min_size = max(6, int(12 * self.scale))
        if binary.any():
            binary = _remove_small(binary, min_size)
            # 轻微闭运算，桥接 1px 级别的断点
            binary = ndimage.binary_closing(binary, structure=np.ones((3, 3)))
            binary = _remove_small(binary, min_size)

        self.binary = binary
        if binary.any():
            self.skeleton = skeletonize(binary)
        else:
            self.skeleton = np.zeros_like(binary)

        # 距离变换：到最近骨架点的距离 + 最近点索引（用于吸附）
        if self.skeleton.any():
            dist, indices = ndimage.distance_transform_edt(
                ~self.skeleton, return_indices=True
            )
        else:
            dist = np.full(binary.shape, 1e6, dtype=np.float64)
            yy, xx = np.mgrid[0:binary.shape[0], 0:binary.shape[1]]
            indices = np.stack([yy, xx])
        self.dist_to_skeleton = dist.astype(np.float32)
        self.nearest_idx = indices  # [2, H, W] -> (row, col)

        # 代价图
        d = np.minimum(self.dist_to_skeleton, 200.0)
        self.cost = (1.0 + COST_K * d * d).astype(np.float64)
        # 半分辨率代价图（2x2 取最小，保留低代价骨架），用于实时预览寻路
        h, w = self.cost.shape
        self.cost_half = (
            self.cost[: h // 2 * 2, : w // 2 * 2]
            .reshape(h // 2, 2, w // 2, 2)
            .min(axis=(1, 3))
        )

    # ------------------------------------------------------------------ 坐标
    def to_work(self, x: float, y: float) -> tuple[float, float]:
        return x * self.scale, y * self.scale

    def to_orig(self, x: float, y: float) -> tuple[float, float]:
        return x / self.scale, y / self.scale

    # ------------------------------------------------------------------ 吸附
    def snap(self, x: float, y: float, radius: float = 60.0):
        """把原图坐标 (x, y) 吸附到最近的线路中心。

        返回 (sx, sy, snapped)：吸附后的原图坐标，以及是否在半径内吸附成功。
        radius 为原图坐标下的搜索半径。
        """
        wx, wy = self.to_work(x, y)
        cx = int(min(max(round(wx), 0), self.work_w - 1))
        cy = int(min(max(round(wy), 0), self.work_h - 1))
        if not self.skeleton.any():
            return x, y, False
        d = float(self.dist_to_skeleton[cy, cx])
        if d / self.scale > radius:
            return x, y, False
        ry = int(self.nearest_idx[0, cy, cx])
        rx = int(self.nearest_idx[1, cy, cx])
        sx, sy = self.to_orig(rx, ry)
        return sx, sy, True

    def dist_at_orig(self, x: float, y: float) -> float:
        """原图坐标点到最近骨架的距离（原图像素）。"""
        wx, wy = self.to_work(x, y)
        cx = int(min(max(round(wx), 0), self.work_w - 1))
        cy = int(min(max(round(wy), 0), self.work_h - 1))
        return float(self.dist_to_skeleton[cy, cx]) / self.scale

    # ------------------------------------------------------------------ 寻路
    def route(self, points: list[tuple[float, float]], preview: bool = False):
        """在途经点序列（原图坐标）之间逐段寻路。

        preview=True 时用半分辨率代价图快速寻路（鼠标移动预览）；
        正式确认时用全分辨率，保证贴线精度。
        返回 (path_points, gap_flags)：
        - path_points: 简化后的折线点（原图坐标）
        - gap_flags: 每段是否为“离线/断线”路段（预览画虚线）
        """
        if len(points) < 2:
            return list(points), []
        full: list[tuple[float, float]] = []
        for a, b in zip(points[:-1], points[1:]):
            seg = self._route_segment(a, b, preview=preview)
            if full and seg:
                seg = seg[1:]  # 去掉与上一段重复的连接点
            full.extend(seg)
        if len(full) < 2:
            return full, []
        simplified = _rdp(full, epsilon=1.6 / self.scale)
        if len(simplified) < 2:
            simplified = [full[0], full[-1]]
        gap_flags = []
        for a, b in zip(simplified[:-1], simplified[1:]):
            gap_flags.append(self._segment_is_gap(a, b))
        return simplified, gap_flags

    def _route_segment(self, a, b, preview: bool = False):
        """单段寻路。裁剪到起终点包围盒+边距内计算以提速；
        若路径贴到裁剪边界，说明真实路径可能绕出盒外，扩大边距重算。"""
        from skimage.graph import route_through_array

        factor = 0.5 if preview else 1.0
        cost = self.cost_half if preview else self.cost
        ch, cw = cost.shape
        ax, ay = self.to_work(*a)
        bx, by = self.to_work(*b)
        start = (min(max(round(ay * factor), 0), ch - 1),
                 min(max(round(ax * factor), 0), cw - 1))
        end = (min(max(round(by * factor), 0), ch - 1),
               min(max(round(bx * factor), 0), cw - 1))
        if start == end:
            return [a, b]

        margin = int(200 * factor) + 10
        path = None
        for _ in range(3):
            y0 = max(0, min(start[0], end[0]) - margin)
            y1 = min(ch, max(start[0], end[0]) + margin + 1)
            x0 = max(0, min(start[1], end[1]) - margin)
            x1 = min(cw, max(start[1], end[1]) + margin + 1)
            try:
                sub_path, _ = route_through_array(
                    cost[y0:y1, x0:x1],
                    (start[0] - y0, start[1] - x0),
                    (end[0] - y0, end[1] - x0),
                    fully_connected=True,
                )
            except Exception:
                return [a, b]
            path = [(r + y0, c + x0) for r, c in sub_path]
            # 路径是否贴到裁剪边界（且边界不是图像本身的边界）
            touches = any(
                (r - y0 <= 1 and y0 > 0) or (y1 - 1 - r <= 1 and y1 < ch)
                or (c - x0 <= 1 and x0 > 0) or (x1 - 1 - c <= 1 and x1 < cw)
                for r, c in path[1:-1]
            )
            if not touches:
                break
            margin *= 3
        pts = [self.to_orig(c / factor, r / factor) for r, c in path]
        # 端点精确落在用户点击（吸附后）的位置上
        pts[0] = a
        pts[-1] = b
        return pts

    def _segment_is_gap(self, a, b) -> bool:
        """采样线段中部，离骨架远则判定为断线/离线段。"""
        thresh = OFFLINE_DIST / self.scale
        for t in (0.3, 0.5, 0.7):
            x = a[0] + (b[0] - a[0]) * t
            y = a[1] + (b[1] - a[1]) * t
            if self.dist_at_orig(x, y) > thresh:
                return True
        return False


def _remove_small(binary: np.ndarray, min_size: int) -> np.ndarray:
    """去掉面积小于 min_size 的连通域。"""
    labels, n = ndimage.label(binary, structure=np.ones((3, 3)))
    if n == 0:
        return binary
    sizes = ndimage.sum_labels(binary, labels, index=np.arange(1, n + 1))
    keep = np.zeros(n + 1, dtype=bool)
    keep[1:] = sizes >= min_size
    return keep[labels]


def _rdp(points, epsilon):
    """Ramer-Douglas-Peucker 折线简化（迭代实现，避免递归深度问题）。"""
    if len(points) <= 2:
        return list(points)
    pts = np.asarray(points, dtype=np.float64)
    keep = np.zeros(len(pts), dtype=bool)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        i0, i1 = stack.pop()
        if i1 - i0 < 2:
            continue
        a, b = pts[i0], pts[i1]
        ab = b - a
        norm = np.hypot(*ab)
        seg = pts[i0 + 1:i1]
        if norm == 0:
            dists = np.hypot(*(seg - a).T)
        else:
            dists = np.abs(ab[0] * (seg[:, 1] - a[1])
                           - ab[1] * (seg[:, 0] - a[0])) / norm
        k = int(np.argmax(dists))
        if dists[k] > epsilon:
            idx = i0 + 1 + k
            keep[idx] = True
            stack.append((i0, idx))
            stack.append((idx, i1))
    return [tuple(p) for p in pts[keep]]
