# PDFの1頁を白黒の画像にする。pdftoppm（poppler）があればそれを、無ければ pypdfium2 を使う
import subprocess, shutil, os
import cv2, numpy as np
POPPLER = None if os.environ.get("NO_POPPLER") else shutil.which("pdftoppm")

def render(pdf, page, dpi):
    if POPPLER:
        raw = subprocess.run([POPPLER, "-q", "-r", str(dpi), "-gray", "-f", str(page), "-l", str(page), pdf], capture_output=True, check=True).stdout
        return cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_GRAYSCALE)
    import pypdfium2
    d = pypdfium2.PdfDocument(pdf)
    try:
        a = np.array(d[page - 1].render(scale=dpi / 72, grayscale=True).to_numpy())
        return a[:, :, 0].copy() if a.ndim == 3 else a
    finally: d.close()

def count(pdf):
    import pypdfium2
    d = pypdfium2.PdfDocument(pdf); n = len(d); d.close(); return n
