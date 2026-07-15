"""
印章检测工具：分析PDF扫描件中的公章位置和完整性

支持两种检测模式：
  1. 红色印章检测（默认）：HSV颜色空间红色检测，适用于彩色扫描
  2. 灰度印章检测（--mode grayscale）：检测暗色圆形区域（印章压痕），
     适用于黑白打印+扫描件（公章在灰度图中呈深色圆形区域）

检测逻辑（红色模式）：
  1. 直接对所有页面执行HSV红色检测，不预设彩色/灰度门禁
  2. 对检测到的红色区域做空间分布分析，判断印章完整性
  3. 完整性评估维度：红色像素量、长宽比、半径CV（是否呈圆形分布）、填充率

检测逻辑（灰度模式）：
  1. 高斯模糊降噪 + OTSU自适应阈值分离墨迹/纸张
  2. scipy.ndimage 连通域分析，提取暗色区域
  3. 基于面积、圆形度（4πA/P²）、Extent（bbox填充率）筛选类印章区域

完整性分级：
  - complete: 红色像素充足（或暗色区域圆形度≥0.5），呈圆形/椭圆形分布
  - partial: 存在但分布不均
  - trace: 微量，不足以构成完整印章

Usage:
    python seal_detector.py <pages_dir> <output_json> [--mode auto|red|grayscale]
    python seal_detector.py /tmp/bid_pages/ /tmp/bid_seal_report.json
    python seal_detector.py /tmp/bid_pages/ /tmp/bid_seal_report.json --mode grayscale
"""

import sys
import os
import json
import numpy as np
from PIL import Image
from PIL.Image import fromarray


def analyze_red_distribution(red_mask: np.ndarray, h: int, w: int) -> dict:
    """Analyze red pixel spatial distribution to assess seal completeness."""
    rows, cols = np.where(red_mask)
    pixel_count = len(rows)

    if pixel_count < 30:
        return {
            "grade": "trace",
            "pixel_count": pixel_count,
            "pct_of_page": round(pixel_count / max(1, h * w) * 100, 4),
            "aspect_ratio": 0,
            "radius_cv": 0,
            "fill_ratio": 0,
            "mean_radius_px": 0,
        }

    # Centroid
    cy, cx = float(rows.mean()), float(cols.mean())

    # Radii from centroid
    dists = np.sqrt((rows - cy) ** 2 + (cols - cx) ** 2)
    mean_radius = float(dists.mean())
    radius_std = float(dists.std())

    # Bounding box
    y1, y2 = int(rows.min()), int(rows.max())
    x1, x2 = int(cols.min()), int(cols.max())
    bbox_w = x2 - x1 + 1
    bbox_h = y2 - y1 + 1

    # Aspect ratio
    aspect = max(bbox_w, bbox_h) / max(1, min(bbox_w, bbox_h))

    # How filled is the bounding box
    fill = pixel_count / max(1, bbox_w * bbox_h)

    # Coefficient of variation of radius (low = even distribution around center)
    radius_cv = radius_std / max(1, mean_radius)

    # --- Completeness grading ---
    # Size-dependent criteria:
    #   Large stamps (>=50000 px): full criteria including radius_cv
    #   Small stamps (<50000 px): pixel count + aspect ratio only
    #     (radius_cv is unreliable for small stamps due to small-sample math)
    if pixel_count >= 50000:
        is_complete = (
            aspect < 4.5
            and radius_cv < 0.75
            and fill > 0.005
        )
    elif pixel_count >= 3000:
        is_complete = (
            aspect < 4.5
            and fill > 0.005
        )
    else:
        is_complete = False

    # Partial: has red but doesn't meet completeness criteria
    is_partial = pixel_count > 100 and not is_complete

    if is_complete:
        grade = "complete"
    elif is_partial:
        grade = "partial"
    else:
        grade = "trace"

    return {
        "grade": grade,
        "pixel_count": pixel_count,
        "pct_of_page": round(pixel_count / max(1, h * w) * 100, 4),
        "aspect_ratio": round(aspect, 2),
        "radius_cv": round(radius_cv, 3),
        "fill_ratio": round(fill, 3),
        "mean_radius_px": round(mean_radius, 1),
        "centroid": [round(cx), round(cy)],
        "bbox": [x1, y1, x2, y2],
    }


def analyze_dark_blob_distribution(dark_mask: np.ndarray, h: int, w: int) -> dict:
    """Analyze dark blob spatial distribution to assess seal completeness in grayscale.

    For B&W printed+scanned documents, seals appear as dark circular regions.
    Detects them via connected component analysis with circularity filtering.

    Uses scipy.ndimage for component labeling and morphology.
    """
    from scipy import ndimage

    # Label connected components
    labeled, num_features = ndimage.label(dark_mask)

    min_area = int(h * w * 0.0008)  # 0.08% of page (~1800px at 216 DPI)
    max_area = int(h * w * 0.15)    # 15% of page

    candidates = []
    for i in range(1, num_features + 1):
        component = (labeled == i)
        area = int(component.sum())

        if area < min_area or area > max_area:
            continue

        # Bounding box
        rows, cols = np.where(component)
        y1, y2 = int(rows.min()), int(rows.max())
        x1, x2 = int(cols.min()), int(cols.max())
        bbox_w = max(1, x2 - x1 + 1)
        bbox_h = max(1, y2 - y1 + 1)

        # Perimeter via boundary pixels (erosion subtraction)
        eroded = ndimage.binary_erosion(component, iterations=1)
        boundary = component & ~eroded
        perimeter = max(1, int(boundary.sum()))

        # Circularity: 4πA/P² (1.0 = perfect circle)
        circularity = 4.0 * np.pi * area / (perimeter * perimeter)

        # Extent: area / bbox area (π/4 ≈ 0.785 for circle in square bbox)
        extent = area / max(1, bbox_w * bbox_h)

        # Aspect ratio
        aspect = max(bbox_w, bbox_h) / min(bbox_w, bbox_h)

        candidates.append({
            "area_px": area,
            "circularity": round(float(circularity), 3),
            "aspect_ratio": round(float(aspect), 2),
            "extent": round(float(extent), 3),
            "bbox": [int(x1), int(y1), int(x2), int(y2)],
            "centroid": [int((x1 + x2) / 2), int((y1 + y2) / 2)],
            "pct_of_page": round(area / max(1, h * w) * 100, 4),
        })

    # Sort by area descending
    candidates.sort(key=lambda c: c["area_px"], reverse=True)

    if not candidates:
        return {
            "grade": "none",
            "pixel_count": 0,
            "circularity": 0,
            "extent": 0,
            "aspect_ratio": 0,
            "candidates": [],
        }

    best = candidates[0]

    # Grade based on size and shape
    if best["circularity"] > 0.45 and best["extent"] > 0.35 and best["area_px"] >= min_area * 4:
        grade = "complete"
    elif best["circularity"] > 0.25 and best["area_px"] >= min_area * 2:
        grade = "partial"
    elif best["area_px"] >= min_area:
        grade = "trace"
    else:
        grade = "none"

    return {
        "grade": grade,
        "pixel_count": best["area_px"],
        "circularity": best["circularity"],
        "extent": best["extent"],
        "aspect_ratio": best["aspect_ratio"],
        "candidates": candidates[:5],
    }


def analyze_grayscale_seals(image_path: str) -> dict:
    """Detect dark circular blobs (seal impressions) in B&W scanned images.

    For B&W printed + scanned bid documents, official seals appear as dark
    circular regions. Uses OTSU-like adaptive thresholding + scipy connected
    component analysis with circularity filtering.

    Returns a dict structurally compatible with analyze_page_seals() output.
    """
    from scipy import ndimage

    img = Image.open(image_path)
    img_arr = np.array(img)
    h, w = img_arr.shape[:2]

    # Convert to grayscale
    if len(img_arr.shape) >= 3:
        gray = np.mean(img_arr[:, :, :3], axis=2).astype(np.float64)
    else:
        gray = img_arr.astype(np.float64)

    # Blank page detection
    white_pct = (gray > 230).sum() / (h * w) * 100
    is_blank = bool(white_pct > 98)

    if is_blank:
        return {
            "has_color_info": False,
            "is_blank": True,
            "has_seal": False,
            "seal_grade": "blank",
            "seal_candidates": [],
            "seal_types": [],
            "confidence": 1.0,
            "completeness": {"grade": "blank"},
            "notes": "空白页",
            "metrics": {"white_pct": round(float(white_pct), 1)},
        }

    # Step 1: Gaussian blur
    blurred = ndimage.gaussian_filter(gray, sigma=1.5)

    # Step 2: Adaptive threshold — separate dark ink from white paper
    mean_val = float(blurred.mean())
    std_val = float(blurred.std())
    threshold = max(30, min(200, mean_val - std_val * 0.35))
    dark_mask = blurred < threshold

    # Step 3: Morphological close to bridge gaps in seal outlines
    struct = ndimage.generate_binary_structure(2, 2)
    closed = ndimage.binary_closing(dark_mask, structure=struct, iterations=3)

    # Step 4: Remove isolated noise pixels (open)
    opened = ndimage.binary_opening(closed, structure=struct, iterations=1)

    # Step 5: Component analysis
    comp = analyze_dark_blob_distribution(opened, h, w)

    dark_pct = float(dark_mask.sum() / (h * w) * 100)

    if comp["grade"] == "none":
        return {
            "has_color_info": False,
            "is_blank": False,
            "has_seal": False,
            "seal_grade": "no_seal",
            "seal_candidates": [],
            "seal_types": [],
            "confidence": 0.0,
            "completeness": comp,
            "notes": "灰度模式下未检测到类印章暗色区域",
            "metrics": {"dark_pct": round(dark_pct, 2), "white_pct": round(float(white_pct), 1)},
        }

    best = comp["candidates"][0]

    # Assign grade and confidence
    if comp["grade"] == "complete":
        has_seal = True
        confidence = min(1.0, comp["pixel_count"] / 30000)
        notes = f"灰度检测: 完整类印章区域 {comp['pixel_count']}px, 圆形度{comp['circularity']:.2f}"
    elif comp["grade"] == "partial":
        has_seal = True
        confidence = 0.5
        notes = f"灰度检测: 部分类印章区域 {comp['pixel_count']}px, 圆形度{comp['circularity']:.2f}"
    elif comp["grade"] == "trace":
        has_seal = True
        confidence = 0.25
        notes = f"灰度检测: 疑似印章痕迹 {comp['pixel_count']}px, 圆形度{comp['circularity']:.2f}"
    else:
        has_seal = False
        confidence = 0.0
        notes = "灰度检测: 未检测到类印章区域"

    # Position semantics
    bot_count = sum(1 for c in comp["candidates"] if c["centroid"][1] > h * 0.75)
    top_count = sum(1 for c in comp["candidates"] if c["centroid"][1] < h * 0.15)

    seal_types = []
    if bot_count > 0:
        seal_types.append("footer-seal")
    if top_count > 0:
        seal_types.append("header-seal")
    if not seal_types and comp["candidates"]:
        seal_types.append("body-seal")

    return {
        "has_color_info": False,
        "is_blank": False,
        "has_seal": has_seal,
        "seal_grade": comp["grade"],
        "seal_candidates": comp["candidates"],
        "seal_types": seal_types,
        "confidence": round(confidence, 2),
        "completeness": comp,
        "notes": notes,
        "metrics": {
            "dark_pct": round(dark_pct, 2),
            "white_pct": round(float(white_pct), 1),
            "threshold": round(float(threshold), 1),
        },
    }
def analyze_page_seals(image_path: str, mode: str = "auto") -> dict:
    """Detect seals on a single page. Supports red (color) and grayscale (B&W) modes.

    Args:
        image_path: Path to page image (PNG/JPG)
        mode: Detection mode:
            - "auto": auto-detect based on color deviation (default)
            - "red": HSV red detection for color scans
            - "grayscale": dark blob detection for B&W scans
    """
    img = Image.open(image_path)
    img_arr = np.array(img)
    h, w = img_arr.shape[:2]

    # --- Dispatch to grayscale mode when appropriate ---
    is_single_channel = len(img_arr.shape) < 3

    if mode == "grayscale" or is_single_channel:
        return analyze_grayscale_seals(image_path)

    if mode == "auto" and not is_single_channel:
        # Quick color deviation check
        r = img_arr[:, :, 0].astype(float)
        b = img_arr[:, :, 2].astype(float)
        color_dev = np.abs(r - b).mean()
        if color_dev < 5:
            # Nearly grayscale — use blob detection
            return analyze_grayscale_seals(image_path)

    # --- Red mode: RGB channels ---
    r, g, b = img_arr[:, :, 0].astype(float), img_arr[:, :, 1].astype(float), img_arr[:, :, 2].astype(float)
    gray_arr = (r + g + b) / 3

    # --- Blank page detection ---
    white_pct = (gray_arr > 230).sum() / (h * w) * 100
    is_blank = bool(white_pct > 98)

    if is_blank:
        return {
            "has_color_info": True,
            "is_blank": True,
            "has_seal": False,
            "seal_grade": "blank",
            "seal_candidates": [],
            "seal_types": [],
            "confidence": 1.0,
            "notes": "空白页",
            "metrics": {"white_pct": round(float(white_pct), 1)},
        }

    # --- HSV red detection ---
    hsv = np.array(fromarray(img_arr).convert("HSV"))
    lower_red1 = (hsv[:, :, 0] >= 0) & (hsv[:, :, 0] <= 10)
    lower_red2 = (hsv[:, :, 0] >= 170) & (hsv[:, :, 0] <= 180)
    saturation_ok = hsv[:, :, 1] > 60
    value_ok = hsv[:, :, 2] > 60

    red_mask = (lower_red1 | lower_red2) & saturation_ok & value_ok
    red_pct = red_mask.sum() / (h * w) * 100

    # --- Spatial distribution analysis for completeness ---
    completeness = analyze_red_distribution(red_mask, h, w)
    seal_grade = completeness["grade"]

    # --- Find red regions via sliding grid ---
    seal_candidates = []
    grid_size = 40
    for gy in range(0, h - grid_size, grid_size // 2):
        for gx in range(0, w - grid_size, grid_size // 2):
            cell = red_mask[gy:gy+grid_size, gx:gx+grid_size]
            cell_red_pct = cell.sum() / cell.size
            if cell_red_pct > 0.3:
                seal_candidates.append({
                    "x": int(gx / w * 100), "y": int(gy / h * 100),
                    "w": int(grid_size / w * 100), "h": int(grid_size / h * 100),
                    "red_density": round(float(cell_red_pct), 3),
                })

    # --- Determine seal presence and confidence ---
    if seal_grade == "complete":
        has_seal = True
        confidence = min(1.0, completeness["pixel_count"] / 15000)
        notes = f"完整印章: {completeness['pixel_count']}像素, 半径{completeness['mean_radius_px']:.0f}px"
    elif seal_grade == "partial":
        has_seal = True
        confidence = 0.5
        notes = f"部分印章: {completeness['pixel_count']}像素, 分布不完整"
    elif seal_grade == "trace":
        has_seal = True if red_pct > 0.02 else False
        confidence = 0.2 if has_seal else 0.0
        notes = f"微量红色 ({red_pct:.3f}%), 可能为边缘或污渍"
    else:
        has_seal = False
        confidence = 0.0
        notes = "未检测到红色印章"

    # --- Color info for reference ---
    rg_dev = np.abs(r - g).mean()
    gb_dev = np.abs(g - b).mean()
    br_dev = np.abs(b - r).mean()
    max_dev = max(rg_dev, gb_dev, br_dev)
    has_color_info = bool(max_dev > 3)

    # --- Position semantics ---
    bot_zone = slice(int(h * 0.80), h)
    top_zone = slice(0, int(h * 0.15))
    bot_red = red_mask[bot_zone, :].sum() / max(1, red_mask[bot_zone, :].size) * 100
    top_red = red_mask[top_zone, :].sum() / max(1, red_mask[top_zone, :].size) * 100

    seal_types = []
    if bot_red > 1:
        seal_types.append("footer-seal")
    if top_red > 1:
        seal_types.append("header-seal")
    if has_seal and not seal_types:
        seal_types.append("body-seal")

    return {
        "has_color_info": has_color_info,
        "is_blank": False,
        "has_seal": bool(has_seal),
        "seal_grade": seal_grade,
        "seal_candidates": seal_candidates[:20],
        "seal_types": seal_types,
        "confidence": round(confidence, 2),
        "completeness": completeness,
        "notes": notes,
        "metrics": {
            "red_pct": round(float(red_pct), 4),
            "color_deviation": round(float(max_dev), 2),
            "white_pct": round(float(white_pct), 1),
            "bottom_red_pct": round(float(bot_red), 4),
            "top_red_pct": round(float(top_red), 4),
        },
    }


def scan_directory(pages_dir: str, mode: str = "auto") -> list:
    """Scan all page images and detect seals."""
    import glob

    image_files = sorted(
        glob.glob(os.path.join(pages_dir, "page_*.png"))
        + glob.glob(os.path.join(pages_dir, "page_*.jpg"))
    )

    if not image_files:
        all_files = sorted(os.listdir(pages_dir))
        image_files = [
            os.path.join(pages_dir, f)
            for f in all_files
            if f.lower().endswith((".png", ".jpg", ".jpeg"))
        ]

    results = []
    for filepath in image_files:
        filename = os.path.basename(filepath)
        try:
            page_num = int("".join(c for c in filename if c.isdigit()))
        except ValueError:
            page_num = 0

        try:
            analysis = analyze_page_seals(filepath, mode=mode)
            analysis["page"] = page_num
            analysis["file"] = filepath
            results.append(analysis)
        except Exception as e:
            results.append({
                "page": page_num,
                "file": filepath,
                "error": str(e),
            })

    return results


def main():
    if len(sys.argv) < 3:
        print("Usage: python seal_detector.py <pages_dir> <output_json> [--mode auto|red|grayscale]")
        sys.exit(1)

    pages_dir = sys.argv[1]
    output_path = sys.argv[2]

    # Parse optional --mode argument
    mode = "auto"
    if "--mode" in sys.argv:
        idx = sys.argv.index("--mode")
        if idx + 1 < len(sys.argv):
            mode = sys.argv[idx + 1]
    if mode not in ("auto", "red", "grayscale"):
        print(f"Error: invalid mode '{mode}'. Use auto, red, or grayscale.")
        sys.exit(1)

    if not os.path.isdir(pages_dir):
        print(f"Error: directory not found: {pages_dir}")
        sys.exit(1)

    print(f"模式: {mode}")
    results = scan_directory(pages_dir, mode=mode)

    total = len(results)
    blanks = sum(1 for r in results if r.get("is_blank"))
    non_blank = total - blanks

    # Grade distribution
    complete = sum(1 for r in results if r.get("seal_grade") == "complete" and not r.get("is_blank"))
    partial = sum(1 for r in results if r.get("seal_grade") == "partial" and not r.get("is_blank"))
    trace = sum(1 for r in results if r.get("seal_grade") == "trace" and not r.get("is_blank"))
    no_seal = sum(1 for r in results if not r.get("has_seal") and not r.get("is_blank"))

    # Avg completeness metrics for complete seals
    complete_entries = [r for r in results if r.get("seal_grade") == "complete" and not r.get("is_blank")]
    avg_pixels = sum(r["completeness"]["pixel_count"] for r in complete_entries) / max(1, len(complete_entries))
    if complete_entries and "radius_cv" in complete_entries[0]["completeness"]:
        avg_radius = sum(r["completeness"]["mean_radius_px"] for r in complete_entries) / max(1, len(complete_entries))
        avg_detail = f", 平均半径: {avg_radius:.1f}px"
    else:
        avg_circularity = sum(r["completeness"].get("circularity", 0) for r in complete_entries) / max(1, len(complete_entries))
        avg_detail = f", 平均圆形度: {avg_circularity:.2f}"

    output = {
        "total_pages": total,
        "blank_pages": blanks,
        "non_blank_pages": non_blank,
        "seal_summary": {
            "complete": complete,
            "partial": partial,
            "trace": trace,
            "no_seal": no_seal,
            "total_with_seal": complete + partial + trace,
        },
        "completeness_rate": round(complete / max(1, non_blank) * 100, 1),
        "avg_complete_seal": {
            "avg_pixels": round(avg_pixels, 0),
            "avg_radius_px": round(avg_radius, 1),
        },
        "pages_incomplete": sorted([
            r["page"] for r in results
            if r.get("seal_grade") in ("partial", "trace")
            and not r.get("is_blank")
        ]),
        "details": results,
    }

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    print("=== 印章检测报告（含完整性评估）===")
    print(f"总页数: {total}")
    print(f"空白页: {blanks}")
    print(f"非空白页: {non_blank}")
    print("---")
    print(f"完整印章: {complete} 页 ({complete/max(1,non_blank)*100:.1f}%)")
    print(f"部分印章: {partial} 页")
    print(f"微量红色: {trace} 页")
    print(f"无印章: {no_seal} 页")
    print(f"完整印章平均像素: {avg_pixels:.0f}, 平均半径: {avg_radius:.1f}px")
    print(f"输出: {output_path}")


if __name__ == "__main__":
    main()
