# 読めなかった・小計と合わない所だけを、欄ごと切り出して大きくし、もう一度読む（元の読みは消さず、別の層として残す）
#   python3 reread.py KIT_HOME 読み取りフォルダ 出力.jsonl   → parse_pages.py が 出力.jsonl を見て使う
# 出力: {"key":rid:頁:行,"c":列番号,"t":文字,"s":確からしさ,"v":読み方}
import sys, os, json, sqlite3
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cv2, numpy as np
import pdfimg, read_pages as rp

def work(a):
    rid, p, pdf, rows, todo = a
    g = pdfimg.render(pdf, p, 300)
    sk = rows["skew"]; H, W = g.shape
    if sk: g = cv2.warpAffine(g, cv2.getRotationMatrix2D((W / 2, H / 2), sk, 1), (W, H), flags=cv2.INTER_LINEAR, borderValue=255)
    imgs, keep = [], []
    for i, js in todo:
        r = rows["rows"][i]
        for j in js:
            x0, x1 = (round(v * 1.5) for v in r["cells"][j]["x"]); y0, y1 = (round(v * 1.5) for v in r["y"]); s = g[y0 + 4:y1 - 3, x0 + 5:x1 - 4]
            if s.size == 0: continue
            m, lab, st, _ = cv2.connectedComponentsWithStats((s < 140).astype(np.uint8), connectivity=8); k = np.full(s.shape, 255, np.uint8); h, w = s.shape
            for q in range(1, m):  # 罫線の残りと細かいごみを除く
                x, y, a_, b_, n = st[q]
                if n < 14 or b_ > h * .93 and a_ <= 4 or a_ > w * .8 and b_ <= 5 or (x <= 1 or x + a_ >= w - 1) and a_ <= 5: continue
                k[lab == q] = s[lab == q]
            ys, xs = np.where(k < 140)
            if len(xs) < 20: continue
            k = k[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
            for v, pad in (("a", 8), ("b", 16)):
                z = cv2.copyMakeBorder(k, pad, pad, pad * 2, pad * 2, cv2.BORDER_CONSTANT, value=255); z = cv2.resize(z, None, fx=48 / z.shape[0], fy=48 / z.shape[0], interpolation=cv2.INTER_AREA if z.shape[0] > 48 else cv2.INTER_CUBIC)
                imgs.append(cv2.cvtColor(z, cv2.COLOR_GRAY2BGR)); keep.append((i, j, v))
    if not imgs: return []
    from rapidocr.ch_ppocr_rec import TextRecInput
    R = rp.engine().text_rec(TextRecInput(img=imgs))
    return [{"key": f"{rid}:{p}:{i}", "c": j, "t": t, "s": round(float(s), 2), "v": v} for (i, j, v), t, s in zip(keep, R.txts, R.scores)]

def main():
    home, src, dst = sys.argv[1:4]; db = sqlite3.connect(os.path.join(home, "akane.db")); T = defaultdict(set)
    bad = {(r, p) for r, p in db.execute("SELECT rid,page FROM pages WHERE check_ LIKE '不一致%' OR check_ LIKE '小計が%'")}
    for k, f in db.execute("SELECT key,flag FROM entries WHERE flag LIKE '%日付%' OR flag LIKE '%名前が空欄%' OR flag LIKE '%〃の元%'"): r, p, i = k.split(":"); T[r, int(p)].add(int(i))
    for r, p in bad: T[r, p].add(-1)
    if os.environ.get("ONLY"): o = {tuple(x) for x in json.load(open(os.environ["ONLY"]))}; T = {k: v for k, v in T.items() if k in o}  # 読み直した頁だけ
    pdf = {str(r): p for r, p in db.execute("SELECT report_id,pdf_path FROM reports")}; pdf.update({f"{r}c": p for r, p in db.execute("SELECT report_id,pdf_path FROM report_corrections")})
    J = []; cache = {}
    for (r, p), rows in sorted(T.items()):
        if r not in cache: cache = {r: {d["page"]: d for d in map(json.loads, open(os.path.join(src, f"{r}.jsonl"), encoding="utf-8"))}}
        d = cache[r][p]; sys.modules["parse_pages"].mend(d); n = range(len(d["rows"])) if -1 in rows else sorted(i for i in rows if i < len(d["rows"]))
        J.append((r, p, os.path.join(home, pdf[r]), {"skew": d.get("skew", 0), "rows": d["rows"]}, [(i, range(len(d["rows"][i]["cells"]))) for i in n]))
    print("読み直す頁", len(J), flush=True)
    with ProcessPoolExecutor(int(os.environ.get("WORKERS", os.cpu_count()))) as ex, open(dst, "w", encoding="utf-8") as w:
        for o in ex.map(work, J, chunksize=2):
            for x in o: w.write(json.dumps(x, ensure_ascii=False) + "\n")
if __name__ == "__main__":
    A = sys.argv; sys.argv = [A[0], A[1], A[2]]; import parse_pages; sys.argv = A; main()
