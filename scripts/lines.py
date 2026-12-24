# 明細が、原本の頁の表の上から何行目かを数える（見出しは数えず、すぐ下の行を1行目とする。空の行や線で消された行も1行と数える）
# locate(con, home) → {行: (何行目, 印刷された行番号, 推定か)}
import sys, os, re, json
from collections import Counter, defaultdict
from statistics import median
_a = sys.argv; sys.argv = [_a[0], "", ""]; from parse_pages import role, nz; sys.argv = _a

def locate(con, home, keys):
    want = defaultdict(list); out = {}
    for k in keys: r, p, i = k.split(":"); want[r, int(p)].append((k, int(i)))
    for rid in {r for r, _ in want}:
        f = os.path.join(home, "読み取り", f"{rid}.jsonl")
        if not os.path.exists(f): continue
        for l in open(f, encoding="utf-8"):
            d = json.loads(l); K = (d["rid"], d["page"]); rows = d["rows"]
            if K not in want: continue
            hdr = None
            for i, r in enumerate(rows):
                R = [role(c["t"]) for c in r["cells"]]
                if "amt" in R and (sum(1 for a in R if a) >= 3 or "what" in R or "name" in R): hdr = i; break
            if hdr is None:  # 見出しの字が読めない頁は、金額の並ぶ最初の行から数えて「推定」とする
                z = next((i for i, r in enumerate(rows) if any(re.search(r"\d[,.]?\d{3}", c["t"]) for c in r["cells"])), 0)
                for k, i in want[K]:
                    if z <= i < len(rows): out[k] = (i - z + 1, None, True)
                continue
            hs = [r["y"][1] - r["y"][0] for r in rows[hdr + 1:hdr + 16]]; m = median(hs) if hs else 1; top = rows[hdr]["y"][1]
            nx = next((c["x"] for c in rows[hdr]["cells"] if role(c["t"]) == "no"), None); read = {}
            if nx:
                for i, r in enumerate(rows[hdr + 1:], hdr + 1):
                    t = next((nz(c["t"]) for c in r["cells"] if c["x"] == nx), "")
                    if t.isdigit() and len(t) < 5: read[i] = int(t)
            base, n = Counter(v - (i - hdr) for i, v in read.items()).most_common(1)[0] if read else (0, 0); good = n >= 3 and n >= .75 * len(read)
            by = lambda i: round((sum(rows[i]["y"]) / 2 - top) / m + .5)  # 高さから数えた行。行が割れたりくっついたりすると、数えた行とずれる
            split = any(by(i) != i - hdr for _, i in want[K] if hdr < i < len(rows))
            for k, i in want[K]:
                if not hdr < i < len(rows): continue
                if good: out[k] = (i - hdr, i - hdr + base, False)
                elif not split: out[k] = (i - hdr, None, False)
                else: out[k] = (max(1, by(i)) if any(h < .6 * m for h in hs) else i - hdr, read.get(i), True)
    return out
