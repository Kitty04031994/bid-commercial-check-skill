"""
PDF渲染工具：将PDF每页渲染为PNG图像
使用PyMuPDF (fitz) 进行×3超采样（72DPI → 216DPI）
输出到指定目录：page_001.png, page_002.png ...

Usage:
    python pdf_render.py <input.pdf> <output_dir> [scale=3]
    python pdf_render.py "C:/path/to/bid.pdf" /tmp/bid_pages/ 3
"""

import sys
import os
from pathlib import Path


def render_pdf(pdf_path: str, output_dir: str, scale: float = 3.0) -> dict:
    """Render each page of a PDF to PNG images with scaling."""
    import fitz  # PyMuPDF

    pdf_path = os.path.abspath(pdf_path)
    output_dir = os.path.abspath(output_dir)
    os.makedirs(output_dir, exist_ok=True)

    doc = fitz.open(pdf_path)
    total_pages = doc.page_count
    results = []

    for page_num in range(total_pages):
        page = doc[page_num]
        # Apply scaling matrix for higher resolution
        matrix = fitz.Matrix(scale, scale)
        pix = page.get_pixmap(matrix=matrix)

        # Save as PNG with zero-padded page number
        filename = f"page_{page_num + 1:03d}.png"
        filepath = os.path.join(output_dir, filename)
        pix.save(filepath)

        results.append({
            "page": page_num + 1,
            "file": filepath,
            "width": pix.width,
            "height": pix.height,
            "size_bytes": os.path.getsize(filepath),
        })

    doc.close()

    return {
        "total_pages": total_pages,
        "output_dir": output_dir,
        "scale": scale,
        "dpi": round(72 * scale),
        "pages": results,
    }


def main():
    if len(sys.argv) < 3:
        print("Usage: python pdf_render.py <input.pdf> <output_dir> [scale=3]")
        sys.exit(1)

    pdf_path = sys.argv[1]
    output_dir = sys.argv[2]
    scale = float(sys.argv[3]) if len(sys.argv) > 3 else 3.0

    if not os.path.exists(pdf_path):
        print(f"Error: PDF not found: {pdf_path}")
        sys.exit(1)

    report = render_pdf(pdf_path, output_dir, scale)

    print(f"Rendered {report['total_pages']} pages to {report['output_dir']}")
    print(f"Scale: {report['scale']}x ({report['dpi']} DPI)")
    print(f"Pages: {report['total_pages']}")
    print(f"First page: {report['pages'][0]['file']} ({report['pages'][0]['width']}x{report['pages'][0]['height']})")
    print(f"Total size: {sum(p['size_bytes'] for p in report['pages']) / 1024 / 1024:.1f} MB")


if __name__ == "__main__":
    main()
