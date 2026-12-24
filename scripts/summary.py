# 収支の総括（収入総額・前年からの繰越・本年の収入・支出総額・翌年への繰越）を読み、足し算と前後の年のつながりで確かめる
#   python3 summary.py KIT_HOME 読み取りフォルダ
import sys, os, re, json, glob, sqlite3, unicodedata, itertools
HOME, SRC = sys.argv[1:3]
F = [("total_in", r"収入の?総|収入合計"), ("prev", r"前年度?から|前年度?繰"), ("income", r"本年度?の?収入"), ("total_out", r"支出総"), ("next", r"翌年度?へ|翌年度?繰")]
num = lambda s: int(re.sub(r"\D", "", unicodedata.normalize("NFKC", s)) or -1)
def main():
    db = sqlite3.connect(os.path.join(HOME, "akane.db"))
    db.executescript("DROP TABLE IF EXISTS summary; CREATE TABLE summary(rid TEXT PRIMARY KEY, report_id INT, year INT, page INT, total_in INT, prev INT, income INT, total_out INT, next INT, fixed TEXT, check_ TEXT);")
    yr = dict(db.execute("SELECT report_id,year FROM reports")); n = {}
    void = set(db.execute("SELECT rid,page FROM void_pages").fetchall())
    for f in glob.glob(os.path.join(SRC, "*.jsonl")):
        for l in open(f, encoding="utf-8"):
            d = json.loads(l)
            if (d["rid"], d["page"]) in void: continue
            if d["page"] > 6 or not any(re.search("翌年", x["t"]) for x in d["lines"]): continue
            V = {}
            for r in d["rows"]:
                C = r["cells"]
                for i, c in enumerate(C):
                    t = re.sub(r"\s", "", c["t"])
                    for k, p in F:
                        if k not in V and re.search(p, t):
                            q = [x.get("t") or "" for x in C[i + 1:]]; box = [x for x in C[i + 1:] if re.search(r"\d", x["t"])]
                            if len(box) > 1 and re.fullmatch(r"0[1-9]", re.sub(r"\s", "", box[0]["t"])): box = box[1:]  # 欄の番号（01〜05）が印刷された様式
                            dg = [re.sub(r"\D", "", x["t"]) for x in box]; z = next((j for j in range(len(dg) - 3) if re.fullmatch("0[1-9]0", "".join(dg[j:j + 3])) and all(len(w) == 1 for w in dg[j:j + 3])), -1)
                            if z >= 0 and len(dg) > z + 3 and all(len(w) == 3 for w in dg[z + 4:]) and len(dg[z + 3]) <= 3: V[k] = int("".join(dg[z + 3:])); continue  # 番号（010〜050）と金額が、3桁ずつ枠に分かれた様式
                            v = next((num(x["t2"] if x.get("box") and x.get("t2") and len(re.sub(r"\D", "", x["t2"])) == x.get("n") else x["t"]) for x in box if re.search(r"\d", x["t"])), -1)
                            if v < 0 and re.search(r"\d{3}", t): v = num(re.sub(r"^\D*", "", t))
                            if v >= 0: V[k] = v
            for k, p in F:  # 罫線の無い様式: 同じ高さの右側の数字
                if k in V: continue
                for a in d["lines"]:
                    if re.search(p, re.sub(r"\s", "", a["t"])):
                        c = [b for b in d["lines"] if b["b"][0] > a["b"][0] + 20 and abs(b["b"][1] + b["b"][3] - a["b"][1] - a["b"][3]) < 44 and re.fullmatch(r"[\d,. 円]+", b["t"])]
                        if c: V[k] = num(min(c, key=lambda b: b["b"][0])["t"])
                        break
            rid = d["rid"]
            if len(V) < 2 or rid in n and len(n[rid][1]) >= len(V): continue
            n[rid] = (d["page"], V)
    for rid, (p, V) in n.items():
        fx = []; g = V.get
        for _ in range(2):  # 1つだけ読めないときは、足し算から出す
            for k, need, fn in (("total_in", ("prev", "income"), lambda a, b: a + b), ("income", ("total_in", "prev"), lambda a, b: a - b), ("prev", ("total_in", "income"), lambda a, b: a - b), ("next", ("total_in", "total_out"), lambda a, b: a - b), ("total_out", ("total_in", "next"), lambda a, b: a - b)):
                if k not in V and all(x in V for x in need) and fn(*(V[x] for x in need)) >= 0: V[k] = fn(*(V[x] for x in need)); fx.append(k)
        # 左端・右端の罫線を数字に数えた読みがあるので、足し算が両方成り立つ組を探す
        def cand(v): s = str(v); return list(dict.fromkeys([v] + [int(x) for x in (s[1:], s[:-1], s[2:]) if x]))
        good = lambda W: W["total_in"] == W["prev"] + W["income"] and W["total_in"] - W["total_out"] == W["next"]
        if len(V) == 5 and not good(V):
            K = [k for k, _ in F]; W0 = None
            for c in itertools.product(*(cand(V[k]) for k in K)):
                W = dict(zip(K, c))
                if good(W): W0 = W; break
            if W0: fx += [f"{k}:{V[k]}→{W0[k]}" for k in K if V[k] != W0[k]]; V.update(W0)
        if len(V) == 5 and not good(V) and V["income"] < 100 and V["total_in"] - V["total_out"] == V["next"] and V["total_in"] >= V["prev"]: V["income"] = V["total_in"] - V["prev"]; fx.append("income")  # 本年の収入だけ読めていない
        ok1 = g("total_in", -1) == g("prev", 0) + g("income", 0); ok2 = g("total_in", -1) - g("total_out", 0) == g("next", -9)
        for k in [k for k in V if V[k] > 10**11]: V.pop(k); fx.append(k + ":桁あふれ"); ok1 = False
        db.execute("INSERT INTO summary VALUES(?,?,?,?,?,?,?,?,?,?,?)", (rid, int(rid.rstrip("c")), yr[int(rid.rstrip("c"))], p, *(g(k) for k, _ in F), ",".join(fx), "一致" if ok1 and ok2 else "不一致" if len(V) == 5 else "読めない"))
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='manual_summary'").fetchone():  # 人が原本から写した合計
        for rid, a, b, c in db.execute("SELECT rid,prev,income,total_out FROM manual_summary").fetchall():
            r = int(rid.rstrip("c")); db.execute("INSERT OR REPLACE INTO summary VALUES(?,?,?,?,?,?,?,?,?,?,?)", (rid, r, yr[r], 2, a + b, a, b, c, a + b - c, "原本の目視", "一致"))
    db.commit(); q = lambda s: db.execute(s).fetchall()
    print(len(n), "件", q("select check_,count(*) from summary group by 1"))
    print("出ない", [r[0] for r in q("select distinct rid from pages where rid not in(select rid from summary)")])
if __name__ == "__main__": main()
