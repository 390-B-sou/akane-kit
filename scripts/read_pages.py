# 収支報告書PDFの全頁を読み、「読んだままの文字」を残す（直しは一切しない。直しは parse_pages.py が別に行う）
#   python3 read_pages.py KIT_HOME 出力フォルダ [report_id[:頁] ...]
# 出力: read/<id>.jsonl … 1頁1行 {"rid","page","w","h","ink","lines":[{t,s,b}],"rows":[{y,cells:[{x,t,s,box}]}]}
#   lines = 頁にある文字すべて（表の外も含む）、rows = 罫線で切った表。座標は200dpi。途中で止めても、済んだ頁は飛ばす。
import sys, os, json, sqlite3, logging
os.environ["OMP_NUM_THREADS"] = "1"
import cv2, numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pdfimg
from concurrent.futures import ProcessPoolExecutor, as_completed
cv2.setNumThreads(1)
DPI = 200
_e = None

def engine():
    global _e
    if _e is None:
        logging.disable(logging.CRITICAL)
        from rapidocr import RapidOCR
        _e = RapidOCR(params={"EngineConfig.onnxruntime.intra_op_num_threads": 1, "EngineConfig.onnxruntime.inter_op_num_threads": 1,
                              "Global.use_cls": False, "Rec.rec_batch_num": 1}); _e._load_rec_model()
        _e.text_rec.rec_image_shape = [3, 48, 160]  # 短い文字の余白を減らして速くする（結果はほぼ同じ）
    return _e

def runs(prof, thr, gap=3):
    pos = []
    for i in np.where(prof > thr)[0]:
        if pos and i - pos[-1][-1] <= gap: pos[-1].append(i)
        else: pos.append([i])
    return [int(np.mean(p)) for p in pos]

def deskew(g):
    """横罫線の高さを左寄りと右寄りで比べて傾きを測り、0.08度以上なら水平に直す"""
    H, W = g.shape; bw = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)[1]
    hm = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (30, 1)))
    xs = np.where(hm.sum(0) / 255 >= 4)[0]
    if len(xs) < W * .3: return g, 0.0
    a, b = xs[0], xs[-1]; w = (b - a) // 5; f = lambda x: cv2.GaussianBlur(hm[:, x:x + w].sum(1).astype(np.float32).reshape(-1, 1), (1, 5), 0).ravel()
    L, R = f(a + w // 2), f(b - w - w // 2); dist = b - a - 2 * w; m = int(dist * .05)
    sc = [float((L[max(0, -k):H - max(0, k)] * R[max(0, k):H - max(0, -k)]).sum()) for k in range(-m, m + 1)]
    # 行の間隔ぶんずれた所でも線は重なるので、最大に近い山のうち、いちばん傾きの小さいものを採る
    top = [i for i in range(len(sc)) if sc[i] >= max(sc) * .7 and sc[i] == max(sc[max(i - 3, 0):i + 4])]
    k = min(top, key=lambda i: abs(i - m)) - m; t = float(np.degrees(np.arctan2(k, dist)))
    if abs(t) < .08 or max(sc) <= 0: return g, 0.0
    return cv2.warpAffine(g, cv2.getRotationMatrix2D((W / 2, H / 2), t, 1), (W, H), flags=cv2.INTER_LINEAR, borderValue=255), round(t, 3)

def digits(s, d):
    """桁の枠ごとに数字だけを抜き出して詰めて並べる（枠線の消し残りに強い）。戻り値は画像と、字の入った枠の数"""
    h, w = s.shape; n = max(1, round(w / d)); d = w / n; q = []
    for k in range(n):
        z = s[int(h * .14):h - 1, int(k * d) + 3:int((k + 1) * d) - 2]
        if z.size == 0: continue
        m, lab, st, _ = cv2.connectedComponentsWithStats((z < 140).astype(np.uint8), connectivity=8); keep = np.full(z.shape, 255, np.uint8); ok = False
        for i in range(1, m):
            if st[i, 3] >= h * .25 and st[i, 4] >= 12 and not (st[i, 2] <= 2 and st[i, 3] > h * .7): keep[lab == i] = z[lab == i]; ok = True
        if ok:
            xs = np.where((keep < 140).any(0))[0]; q.append(keep[:, max(xs[0] - 3, 0):xs[-1] + 4])
    return (cv2.hconcat(q) if q else None), len(q)

def grid(g):
    """罫線から表の行とセルを出す。桁ごとの点線の枠が並ぶ金額欄は1つにまとめ、box=桁の幅 を付ける"""
    bw = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)[1]; H, W = bw.shape
    k = lambda w, h: cv2.getStructuringElement(cv2.MORPH_RECT, (w, h))
    hm = cv2.morphologyEx(bw, cv2.MORPH_OPEN, k(W // 30, 1)); vm = cv2.morphologyEx(bw, cv2.MORPH_OPEN, k(1, max(H // 60, 12)))
    ys = runs(cv2.dilate(hm, k(1, 3)).sum(1) / 255, W * .08); bands = []
    fat = cv2.dilate(bw, k(5, 1))  # わずかな傾きを許す
    for y0, y1 in zip(ys, ys[1:]):
        if y1 - y0 < 16: continue
        t = max(2, int((y1 - y0) * .08)); cov = fat[y0 + t:y1 - t].mean(0) / 255
        thin = bw[y0 + t:y1 - t].mean(0) / 255  # 線の太さの中心を出すため
        c = [(x, float(cov[max(x - 1, 0):x + 2].max())) for x in runs(cov, .5, 2)]
        bands.append((y0, y1, c, thin))
    strong = sorted(x for *_, c, _t in bands for x, v in c if v >= .93); cl = []
    for x in strong:
        if cl and x - cl[-1][-1] <= 5: cl[-1].append(x)
        else: cl.append([x])
    cons = [float(np.median(q)) for q in cl if len(q) >= 3]  # 3行以上に通っている縦線
    # 桁の点線: 表の高さ方向に黒が続く列が、同じ幅で6本以上並ぶ範囲
    boxes = []
    if len(bands) >= 4:
        ya, yb = bands[0][0], bands[-1][1]; vs = runs(fat[ya:yb].mean(0) / 255, .3, 3); i = 0
        while i < len(vs) - 1:
            d = vs[i + 1] - vs[i]; j = i + 1; cnt = 1
            while True:  # 縦に並んだ数字も線に見えることがあるので、間の余分な線は飛ばす
                nx = next((z for z in range(j + 1, len(vs)) if abs(vs[z] - vs[j] - d) <= 5), None)
                if nx is None: break
                j = nx; cnt += 1
            if cnt >= 6 and 14 <= d <= W * .035:
                # 右どなりの「年・月・日」も同じ幅のことがある → 見出しの「金額」欄の右端までにする
                ends = [q for *_, c, _t in bands for (x, v), (q, w) in zip([z for z in c if z[1] >= .93], [z for z in c if z[1] >= .93][1:]) if abs(x - vs[i]) <= 12 and max(d * 5, (vs[j] - vs[i]) * .65) <= q - x]  # 3桁ごとの太い線では切らない
                boxes.append((vs[i], min([vs[j] + 12] + ends), d)); i = j
            else: i += 1
    rows = []
    for y0, y1, c, _t in bands:
        xs = [x for x, v in c if v >= .97 and any(abs(x - q) <= 10 for q in cons) or v >= .99 or v >= .6 and any(abs(x - q) <= 8 for q in cons)]
        cs = [[a, b, 0] for a, b in zip(xs, xs[1:]) if b - a > 13]
        for a, b, d in boxes:
            inn = [q for q in cs if q[0] >= a - 12 and q[1] <= b + 12]
            if len(inn) >= 1 and inn[-1][1] - inn[0][0] > (b - a) * .7:
                n = cs.index(inn[0]); cs = cs[:n] + [[inn[0][0], inn[-1][1], d]] + cs[n + len(inn):]
        if cs: rows.append({"y": [y0, y1], "cells": cs})
    return rows, hm, vm

def page(a):
    rid, p, pdf = a
    g = pdfimg.render(pdf, p, DPI); H, W = g.shape
    out = {"rid": rid, "page": p, "w": W, "h": H, "ink": round(float((g < 128).mean()), 5), "lines": [], "rows": []}
    if out["ink"] < .0004: return out  # 白紙
    g, out["skew"] = deskew(g)  # 座標は傾きを直した後のもの
    rows, hm, vm = grid(g)
    c = g.copy(); c[cv2.dilate(cv2.bitwise_or(hm, cv2.morphologyEx(vm, cv2.MORPH_OPEN, np.ones((max(H // 25, 30), 1), np.uint8))), np.ones((3, 3), np.uint8)) > 0] = 255
    e = engine(); bgr = cv2.cvtColor(cv2.resize(c, None, fx=.5, fy=.5, interpolation=cv2.INTER_AREA), cv2.COLOR_GRAY2BGR)  # 文字の場所探しは半分の大きさで足りる
    det = e(bgr, use_det=True, use_rec=False, use_cls=False)
    bx = [] if det.boxes is None else [(int(b[:, 0].min() * 2), int(b[:, 1].min() * 2), int(b[:, 0].max() * 2), int(b[:, 1].max() * 2)) for b in det.boxes]
    jobs = []  # (x0,y0,x1,y1,行,セル)
    def rowof(cy): return next((i for i, r in enumerate(rows) if r["y"][0] <= cy < r["y"][1]), None)
    boxed = {(i, j) for i, r in enumerate(rows) for j, q in enumerate(r["cells"]) if q[2]}
    for x0, y0, x1, y1 in bx:
        i = rowof((y0 + y1) / 2)
        if i is None: jobs.append((x0, y0, x1, y1, None, None)); continue
        hit = False
        for j, (a0, a1, b) in enumerate(rows[i]["cells"]):  # 縦の罫線をまたいだ文字のかたまりは、罫線で切り分ける
            l, r = max(x0, a0), min(x1, a1)
            if r - l < max(5, min(12, (x1 - x0) * .3)): continue
            hit = True
            if (i, j) in boxed: continue
            s = c[y0:y1, l + 2:r - 1]
            if s.size and (s < 128).sum() >= 12:
                jobs.append((l + 2 if l == a0 else l, y0, r - 1 if r == a1 else r, y1, i, j))
        if not hit: jobs.append((x0, y0, x1, y1, i, None))
    for i, j in boxed:
        a0, a1, _ = rows[i]["cells"][j]; y0, y1 = rows[i]["y"]; jobs.append((a0 + 3, y0 + 3, a1 - 2, y1 - 2, i, j))
    imgs, keep, alt = [], [], {}
    for q in jobs:
        x0, y0, x1, y1, i, j = q; s = c[max(y0, 0):y1, max(x0, 0):x1]
        if (i, j) in boxed:  # 桁の点線を消す
            z, n = digits(s, rows[i]["cells"][j][2])
            if n: imgs.append(cv2.cvtColor(cv2.copyMakeBorder(z, 4, 4, 8, 8, cv2.BORDER_CONSTANT, value=255), cv2.COLOR_GRAY2BGR)); keep.append((n, i, j))
            s = s.copy(); s[: int((y1 - y0) * .16)] = 255
            for x in np.where((s < 128).mean(0) > .45)[0]: s[:, max(x - 1, 0):x + 2] = 255
            if (s < 128).sum() < 12: continue
        if s.shape[0] < 5 or s.shape[1] < 3: continue
        s = cv2.copyMakeBorder(s, 3, 3, 6, 6, cv2.BORDER_CONSTANT, value=255); imgs.append(cv2.cvtColor(s, cv2.COLOR_GRAY2BGR)); keep.append(q)
    if not imgs: out["rows"] = [{"y": r["y"], "cells": [{"x": q[:2], "t": "", "s": 1, **({"box": 1} if q[2] else {})} for q in r["cells"]]} for r in rows]; return out
    from rapidocr.ch_ppocr_rec import TextRecInput
    R = e.text_rec(TextRecInput(img=imgs)); cell = {}
    for q, t, s in zip(keep, R.txts, R.scores):
        if len(q) == 3: alt[q[1], q[2]] = {"t2": t, "n": q[0]}; continue  # 枠ごとに詰めて読んだ値と、字の入った枠の数
        x0, y0, x1, y1, i, j = q; L = {"t": t, "s": round(float(s), 2), "b": [x0, y0, x1, y1]}; out["lines"].append(L)
        if j is not None and t: cell.setdefault((i, j), []).append(L)
    for i, r in enumerate(rows):
        cs = []
        for j, q in enumerate(r["cells"]):
            L = cell.get((i, j), []); L.sort(key=lambda l: l["b"][1]); ls = []
            for l in L:  # 同じ段の文字は左から並べる
                if ls and l["b"][1] < (ls[-1][0]["b"][1] + ls[-1][0]["b"][3]) / 2: ls[-1].append(l)
                else: ls.append([l])
            t = "\n".join("".join(z["t"] for z in sorted(k, key=lambda z: z["b"][0])) for k in ls)
            cs.append({"x": q[:2], "t": t, "s": min([l["s"] for l in L], default=1), **({"box": 1, **alt.get((i, j), {})} if q[2] else {})})
        out["rows"].append({"y": r["y"], "cells": cs})
    return out

def main():
    home, dst = sys.argv[1:3]; os.makedirs(dst, exist_ok=True); con = sqlite3.connect(os.path.join(home, "akane.db"))
    J = [(str(r), os.path.join(home, p), n) for r, p, n in con.execute("SELECT report_id,pdf_path,pages FROM reports")]
    for r, p in con.execute("SELECT report_id,pdf_path FROM report_corrections"):
        n = pdfimg.count(os.path.join(home, p))
        J.append((f"{r}c", os.path.join(home, p), n))  # c = 訂正版
    want = {}
    for a in sys.argv[3:]:
        r, _, p = a.partition(":"); want.setdefault(r, set()).update([int(p)] if p else [])
    jobs = []
    for r, pdf, n in J:
        if want and r not in want: continue
        f = os.path.join(dst, f"{r}.jsonl"); done = {json.loads(l)["page"] for l in open(f, encoding="utf-8")} if os.path.exists(f) else set()
        jobs += [(r, p, pdf) for p in range(1, n + 1) if p not in done and (not want.get(r) or p in want[r])]
    print("これから読む頁", len(jobs), flush=True); k = 0
    with ProcessPoolExecutor(int(os.environ.get("WORKERS", os.cpu_count()))) as ex:
        for f in as_completed([ex.submit(page, j) for j in jobs]):
            o = f.result(); k += 1
            with open(os.path.join(dst, f"{o['rid']}.jsonl"), "a", encoding="utf-8") as w: w.write(json.dumps(o, ensure_ascii=False) + "\n")
            if k % 20 == 0: print(k, "/", len(jobs), flush=True)
    print("完了", k)
if __name__ == "__main__": main()
