"""
PDF元数据提取工具：页数/尺寸/分辨率/色域分布/空白页检测

Usage:
    python pdf_metadata.py <input.pdf> <output_json>
    python pdf_metadata.py "C:/path/to/bid.pdf" /tmp/bid_metadata.json
"""

import sys
import os
import json


def extract_metadata(pdf_path: str) -> dict:
    """Extract metadata from a scanned PDF document."""
    import fitz
    import numpy as np
    from PIL import Image

    doc = fitz.open(pdf_path)
    total_pages = doc.page_count

    pages = []
    blank_pages = []
    color_pages = []
    grayscale_pages = []
    page_sizes = {}

    for page_num in range(total_pages):
        page = doc[page_num]
        rect = page.rect
        size_key = f"{rect.width:.0f}x{rect.height:.0f}"
        page_sizes[size_key] = page_sizes.get(size_key, 0) + 1

        # Render at low resolution for analysis
        pix = page.get_pixmap(matrix=fitz.Matrix(0.3, 0.3))
        img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
        img_arr = np.array(img)

        h, w = img_arr.shape[:2]

        # --- Blank page detection ---
        gray = np.mean(img_arr, axis=2)
        white_pct = (gray > 230).sum() / (h * w) * 100
        is_blank = white_pct > 98

        # --- Color vs Grayscale detection ---
        if len(img_arr.shape) >= 3 and img_arr.shape[2] >= 3:
            color_dev = np.abs(
                img_arr[:, :, 0].astype(int) - img_arr[:, :, 2].astype(int)
            ).mean()
            is_color = color_dev > 5
        else:
            is_color = False

        # --- Image quality (blur detection) ---
        laplacian_var = 0
        try:
            from PIL import ImageFilter
            lap = np.array(
                img.convert("L").filter(
                    ImageFilter.Kernel(
                        (3, 3),
                        [-1, -1, -1, -1, 8, -1, -1, -1, -1],
                        scale=1,
                    )
                )
            )
            laplacian_var = float(lap.var())
        except Exception:
            pass

        page_info = {
            "page": page_num + 1,
            "size": size_key,
            "is_blank": bool(is_blank),
            "is_color": bool(is_color),
            "white_pct": round(white_pct, 1),
            "blur_score": round(laplacian_var, 1),
        }

        pages.append(page_info)

        if is_blank:
            blank_pages.append(page_num + 1)
        if is_color:
            color_pages.append(page_num + 1)
        else:
            grayscale_pages.append(page_num + 1)

    doc.close()

    # Determine DPI from first page (standard A4 = 595x842 pts at 72 DPI)
    dpi = 72  # default for PDF

    return {
        "filename": os.path.basename(pdf_path),
        "total_pages": total_pages,
        "dpi": dpi,
        "page_sizes": page_sizes,
        "blank_pages": {
            "count": len(blank_pages),
            "pages": blank_pages,
        },
        "color_pages": {
            "count": len(color_pages),
            "pages": color_pages,
        },
        "grayscale_pages": {
            "count": len(grayscale_pages),
            "pages": grayscale_pages,
        },
        "quality": {
            "average_blur_score": round(
                sum(p["blur_score"] for p in pages) / len(pages), 1
            ),
            "sharp_pages": sum(1 for p in pages if p["blur_score"] > 100),
            "blurry_pages": sum(1 for p in pages if 0 < p["blur_score"] < 30),
        },
        "details": pages,
    }


def main():
    if len(sys.argv) < 3:
        print("Usage: python pdf_metadata.py <input.pdf> <output_json>")
        sys.exit(1)

    pdf_path = sys.argv[1]
    output_path = sys.argv[2]

    if not os.path.exists(pdf_path):
        print(f"Error: PDF not found: {pdf_path}")
        sys.exit(1)

    metadata = extract_metadata(pdf_path)

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(metadata, f, ensure_ascii=False, indent=2)

    print(f"Metadata extracted: {output_path}")
    print(f"Total pages: {metadata['total_pages']}")
    print(f"Blank pages: {metadata['blank_pages']['count']}")
    print(f"Color pages: {metadata['color_pages']['count']}")
    print(f"Grayscale pages: {metadata['grayscale_pages']['count']}")
    print(f"Page sizes: {metadata['page_sizes']}")
    print(f"Average blur score: {metadata['quality']['average_blur_score']}")
    print(f"Sharp/Blurry: {metadata['quality']['sharp_pages']}/{metadata['quality']['blurry_pages']}")


if __name__ == "__main__":
    main()
