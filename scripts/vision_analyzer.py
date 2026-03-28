#!/usr/bin/env python3
"""
Vision Analyzer - 予約スケジュール画像から日付・時間・記号（◯/×）を自動抽出
OpenCVの色検出+コンター解析で記号を識別（OCR不使用）
"""

import cv2
import numpy as np
import json
import os
from pathlib import Path


class ReservationAnalyzer:
    """予約スケジュール画像の解析クラス"""

    TIME_LABELS = [
        "15:30", "16:00", "16:30", "17:00", "17:30",
        "18:00", "18:30", "19:00", "19:30", "20:00",
        "20:30", "21:00", "21:30",
    ]

    DAY_LABELS = ["木", "金", "土", "日", "月", "火"]

    def __init__(self, image_path: str):
        self.image_path = image_path
        self.image = cv2.imread(image_path)
        if self.image is None:
            raise ValueError(f"画像を読み込めません: {image_path}")
        self.h, self.w = self.image.shape[:2]
        self.hsv = cv2.cvtColor(self.image, cv2.COLOR_BGR2HSV)
        self.gray = cv2.cvtColor(self.image, cv2.COLOR_BGR2GRAY)

        self.header_y_range = None
        self.col_centers = []
        self.row_centers = []
        self.circles = []

    # ------------------------------------------------------------------
    # Step 1: Header detection
    # ------------------------------------------------------------------
    def detect_header_bar(self):
        """緑ヘッダー領域を検出"""
        lower = np.array([35, 80, 80])
        upper = np.array([85, 255, 255])
        mask = cv2.inRange(self.hsv, lower, upper)

        top = mask[: self.h // 3, :]
        row_ratio = np.sum(top > 0, axis=1) / self.w

        green_rows = np.where(row_ratio > 0.5)[0]
        if len(green_rows) > 0:
            self.header_y_range = (int(green_rows[0]), int(green_rows[-1]))
        else:
            # Fallback: assume header is at ~17-22% of image height
            self.header_y_range = (int(self.h * 0.17), int(self.h * 0.22))

        print(f"  ヘッダーバー: y={self.header_y_range[0]}-{self.header_y_range[1]}")
        return self.header_y_range

    # ------------------------------------------------------------------
    # Step 2: Green circle (◯) detection
    # ------------------------------------------------------------------
    def detect_green_circles(self):
        """HSVフィルタ + コンター解析で◯を検出"""
        lower = np.array([35, 50, 50])
        upper = np.array([85, 255, 255])
        mask = cv2.inRange(self.hsv, lower, upper)

        # Exclude header + day-label rows and bottom bar
        # Use smaller offset to avoid cutting into the first data row (15:30)
        grid_top = self.header_y_range[1] + int(self.h * 0.06)
        mask[:grid_top, :] = 0
        mask[int(self.h * 0.92):, :] = 0

        # Morphological cleanup
        kern = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kern, iterations=2)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kern)

        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

        circles = []
        for cnt in contours:
            area = cv2.contourArea(cnt)
            if area < 150:
                continue
            peri = cv2.arcLength(cnt, True)
            if peri == 0:
                continue
            circ = 4 * np.pi * area / (peri * peri)
            if circ > 0.25:
                M = cv2.moments(cnt)
                if M["m00"] > 0:
                    cx = int(M["m10"] / M["m00"])
                    cy = int(M["m01"] / M["m00"])
                    circles.append((cx, cy, area))

        self.circles = circles
        print(f"  緑◯検出数: {len(circles)}")
        return circles

    # ------------------------------------------------------------------
    # Step 3: Grid construction
    # ------------------------------------------------------------------
    def build_grid(self):
        """検出した◯の座標をクラスタリングしてグリッド構造を推定"""
        if not self.circles:
            return False

        xs = sorted(c[0] for c in self.circles)
        ys = sorted(c[1] for c in self.circles)

        self.col_centers = self._cluster_1d(xs, min_gap=50)
        self.row_centers = self._cluster_1d(ys, min_gap=50)

        # Fill gaps if rows/columns are missing (e.g. a column has many ×)
        if len(self.col_centers) >= 2:
            avg_gap = np.mean(np.diff(self.col_centers))
            self.col_centers = self._fill_gaps(self.col_centers, avg_gap, expected=6)

        if len(self.row_centers) >= 2:
            avg_gap = np.mean(np.diff(self.row_centers))
            self.row_centers = self._fill_gaps(self.row_centers, avg_gap, expected=13)

        print(f"  グリッド: {len(self.row_centers)}行 × {len(self.col_centers)}列")
        return True

    @staticmethod
    def _cluster_1d(values, min_gap=50):
        """1次元座標をクラスタリング"""
        if not values:
            return []
        clusters = []
        current = [values[0]]
        for v in values[1:]:
            if v - current[-1] < min_gap:
                current.append(v)
            else:
                clusters.append(int(np.mean(current)))
                current = [v]
        clusters.append(int(np.mean(current)))
        return clusters

    @staticmethod
    def _fill_gaps(centers, avg_gap, expected):
        """クラスタリング結果にギャップがあれば補間（先頭・末尾・中間）"""
        if len(centers) >= expected:
            return centers[:expected]

        filled = list(centers)

        # Insert missing centers between existing ones
        i = 0
        while i < len(filled) - 1 and len(filled) < expected:
            gap = filled[i + 1] - filled[i]
            if gap > avg_gap * 1.5:
                filled.insert(i + 1, int(filled[i] + avg_gap))
            i += 1

        # Prepend at beginning if still short
        while len(filled) < expected:
            filled.insert(0, int(filled[0] - avg_gap))

        return filled[:expected]

    # ------------------------------------------------------------------
    # Step 4: Cell classification
    # ------------------------------------------------------------------
    def classify_cell(self, cx, cy, radius=40):
        """各セルの緑ピクセル数・暗色ピクセル数で◯/×を判定"""
        y1 = max(0, cy - radius)
        y2 = min(self.h, cy + radius)
        x1 = max(0, cx - radius)
        x2 = min(self.w, cx + radius)

        roi_hsv = self.hsv[y1:y2, x1:x2]
        roi_gray = self.gray[y1:y2, x1:x2]
        total = roi_hsv.shape[0] * roi_hsv.shape[1]
        if total == 0:
            return "unknown"

        # --- Green pixels → ◯ ---
        green_mask = cv2.inRange(roi_hsv, np.array([35, 50, 50]), np.array([85, 255, 255]))
        green_ratio = cv2.countNonZero(green_mask) / total

        if green_ratio > 0.02:
            return "◯"

        # --- Dark pixels → × ---
        # × characters are drawn in dark gray/black against a light background.
        # Count pixels darker than typical background (background is >180).
        dark_count = int(np.sum(roi_gray < 150))
        # Exclude very-light-gray regions that are just cell borders
        # Focus on truly dark strokes
        stroke_count = int(np.sum((roi_gray >= 40) & (roi_gray < 140)))
        dark_ratio = stroke_count / total

        if dark_ratio > 0.01:
            return "×"

        return "empty"

    # ------------------------------------------------------------------
    # Step 5: Weekend column detection
    # ------------------------------------------------------------------
    def detect_weekend_columns(self):
        """土日の背景色（青/ピンク）で列を特定"""
        if not self.col_centers or not self.row_centers:
            return {}

        weekend_map = {}
        # Sample from many rows for robustness
        sample_ys = self.row_centers[2:10]

        for col_i, cx in enumerate(self.col_centers):
            b_vals, r_vals = [], []

            for ry in sample_ys:
                # Sample at cell edges (where the color strip is visible)
                for dx in (-60, -55, -50, 50, 55, 60):
                    sx = max(0, min(self.w - 1, cx + dx))
                    sy = max(0, min(self.h - 1, ry))
                    pixel = self.image[sy, sx]
                    b_vals.append(int(pixel[0]))
                    r_vals.append(int(pixel[2]))

            avg_b = np.mean(b_vals)
            avg_r = np.mean(r_vals)

            # Subtle blue tint → Saturday / subtle pink tint → Sunday
            if avg_b > avg_r + 4 and avg_b > 240:
                weekend_map[col_i] = "土"
            elif avg_r > avg_b + 4 and avg_r > 240:
                weekend_map[col_i] = "日"

        print(f"  週末列検出: {weekend_map}")
        return weekend_map

    # ------------------------------------------------------------------
    # Step 6: Date mapping from weekend anchors
    # ------------------------------------------------------------------
    def _infer_date_mapping(self, weekend_map):
        """週末列情報から全列の日付を推定"""
        base_date = 19  # default: col-0 = 19日

        for col_i, day_name in weekend_map.items():
            if day_name == "土":
                base_date = 21 - col_i
                break
            elif day_name == "日":
                base_date = 22 - col_i
                break

        mapping = {}
        for i in range(len(self.col_centers)):
            day_label = self.DAY_LABELS[i] if i < len(self.DAY_LABELS) else "?"
            mapping[i] = (day_label, base_date + i)
        return mapping

    # ------------------------------------------------------------------
    # Pipeline
    # ------------------------------------------------------------------
    def analyze(self):
        """全パイプライン実行、JSON出力"""
        print(f"\n{'=' * 50}")
        print(f"画像解析: {os.path.basename(self.image_path)}")
        print(f"  サイズ: {self.w}×{self.h}px")
        print(f"{'=' * 50}")

        self.detect_header_bar()
        self.detect_green_circles()

        if not self.build_grid():
            print("  エラー: グリッド構築失敗")
            return None

        weekend_map = self.detect_weekend_columns()
        date_map = self._infer_date_mapping(weekend_map)

        # Extract date from filename (e.g. ProjectA_20260318)
        stem = Path(self.image_path).stem
        date_str = ""
        for part in stem.split("_"):
            if part.isdigit() and len(part) == 8:
                y, m, d = part[:4], part[4:6], part[6:8]
                date_str = f"{y}-{m}-{d}"
                break

        result = {
            "image": os.path.basename(self.image_path),
            "date_range_start": date_str,
            "grid": f"{len(self.row_centers)}行×{len(self.col_centers)}列",
            "schedule": {},
        }

        for col_i, cx in enumerate(self.col_centers):
            day_label, date_num = date_map.get(col_i, ("?", 0))
            day_key = f"{day_label}/{date_num}"
            slots = {}

            for row_i, cy in enumerate(self.row_centers):
                time_label = (
                    self.TIME_LABELS[row_i]
                    if row_i < len(self.TIME_LABELS)
                    else f"row{row_i}"
                )
                slots[time_label] = self.classify_cell(cx, cy)

            result["schedule"][day_key] = slots

        # Summary per day
        result["summary"] = {}
        for day_key, slots in result["schedule"].items():
            circles = sum(1 for v in slots.values() if v == "◯")
            crosses = sum(1 for v in slots.values() if v == "×")
            cross_times = sorted(
                [t for t, v in slots.items() if v == "×"],
                key=lambda t: t,
            )

            if crosses > 0:
                result["summary"][day_key] = (
                    f"◯={circles}, ×={crosses} ({', '.join(cross_times)})"
                )
            else:
                result["summary"][day_key] = f"全◯ ({circles}スロット)"

        return result


def main():
    base_dir = Path(__file__).parent.parent
    images_dir = base_dir / "images"
    data_dir = base_dir / "data"
    data_dir.mkdir(exist_ok=True)

    image_files = sorted(
        f
        for f in images_dir.iterdir()
        if f.suffix.lower() in (".png", ".jpg", ".jpeg")
    )

    if not image_files:
        print("画像ファイルが見つかりません")
        return

    print(f"処理対象: {len(image_files)} 画像")

    for image_path in image_files:
        analyzer = ReservationAnalyzer(str(image_path))
        result = analyzer.analyze()

        if result:
            output_path = data_dir / (image_path.stem + ".json")
            with open(output_path, "w", encoding="utf-8") as f:
                json.dump(result, f, ensure_ascii=False, indent=2)

            print(f"\n  → {output_path}")
            print("\n  === サマリー ===")
            for day, info in result["summary"].items():
                print(f"    {day}: {info}")

    print("\n完了")


if __name__ == "__main__":
    main()
