# 読んだままの文字（read/*.jsonl）→ 明細。元の文字は残し、自動の直しは1件ずつ理由つきで記録する。何度でもやり直せる。
#   python3 parse_pages.py KIT_HOME 読み取りフォルダ
# 作る表: pages（頁ごとの種類と検算）/ entries（明細。raw_* が読んだまま、ほかが自動で直した値）/ auto_fixes（直しの記録）
#        corrections（人の訂正。ここでは消さない）/ entries_final（訂正を反映した明細）
import sys, os, json, re, glob, sqlite3, itertools, unicodedata
from collections import Counter, defaultdict
HOME, SRC = sys.argv[1:3]
RR = {}  # 2回目の読み（reread.py の出力。欄ごとに大きくして読んだもの）
if len(sys.argv) > 3 and os.path.exists(sys.argv[3]):
    for _l in open(sys.argv[3], encoding="utf-8"):
        _d = json.loads(_l); RR.setdefault((_d["key"], _d["c"]), []).append(_d["t"])
GLYPH = str.maketrans("长额举满资规费备别项关团连义东动务处贺边广价热调报组织经术车银华险专业书员问间门见贸购赠讲谢张刘杨马鸟龙岛县兴产办协邮电话钱铁铃营场墙译议订证设访词语读谈请课诸赛轮输达远运进过还适选递邯", "長額挙満資規費備別項関団連義東動務処賀辺広価熱調報組織経術車銀華険専業書員問間門見貿購贈講謝張劉楊馬鳥龍島県興産弁協郵電話銭鉄鈴営場墻訳議訂証設訪詞語読談請課諸賽輪輸達遠運進過還適選逓部")
LET = str.maketrans("OoCcDQeＯＣZzSsIl|!iBbg", "000000000225511111" + "889")
DITTO = re.compile(r"^[\s∥‖Il1ⅠⅡⅢiH|!〃″”\"“'’‘`´、,・·:;.\-ー—~ノリハ/\\（）()\[\]々Uu]*$")
nz = lambda s: re.sub(r"[\s\u3000]", "", s or "")
def role(t):
    t = nz(t).translate(GLYPH)
    if re.search(r"行番号|^番号$", t): return "no"
    if re.search(r"年月日|開催日|収入日|月日", t) and "住所" not in t: return "date"
    if re.search(r"住所|所在地|事務所の所|開催場所", t): return "addr"
    if re.search(r"職業|代表者の氏", t): return "occ"
    if re.search(r"氏名|名称|借入先|入先", t): return "name"
    if re.search(r"金.*[額额]|^[金額]$|収入の金額", t): return "amt"
    if re.search(r"目的|摘要|^摘|項目$|支出項目|事業の種類|種類", t): return "what"
    if re.search(r"備考|^備|^考$", t): return "note"
    if re.search(r"者の数|人数", t): return "count"
KIND = [("kofu_in", r"交付金に係る収入|から供与された"), ("kofu_out", r"交付金に係る支出の内訳|に対して供与した交付金に係る支出"), ("party_in", r"対価の支払を?した者|パーティーの対価に係る収入の内訳|対価に係る収入の内"),
        ("kifu_in", r"[寄奇]附の内訳|寄附者の氏名|寄付者の氏名|政党匿名寄附"), ("sonota_in", r"その他の収入"), ("loan_in", r"借入金|借入先"), ("jigyo_in", r"事業による収入|機関紙誌の発行その他の事業"),
        ("katsudo_out", r"政治活動費の内訳"), ("keijo_out", r"経常経費.{0,14}の内訳|人件費を除"), ("sum_out", r"支出の総括表|支出項目別金額"),
        ("asset", r"資産等"), ("sum", r"収支の.{1,3}$|収支の状|収支の総括|収入総額"), ("oath", r"宣誓|添付書類"), ("cover", r"収支報告書|政治団体の区分|政治団体の名称"), ("audit", r"監査")]
NOKIND = {"1": "cover", "2": "sum", "3": "jigyo_in", "4": "loan_in", "5": "kofu_in", "6": "sonota_in", "7": "kifu_in", "8": "kifu_in", "9": "kifu_in", "10": "party_in", "11": "party_in", "12": "party_in", "13": "sum_out", "14": "keijo_out", "15": "katsudo_out", "16": "kofu_out", "17": "asset", "18": "asset", "19": "asset", "20": "oath"}
DIR = {k: "IN" if k.endswith("_in") else "OUT" for k in ("kofu_in", "kofu_out", "party_in", "kifu_in", "sonota_in", "loan_in", "jigyo_in", "katsudo_out", "keijo_out")}

def amounts(c):
    """金額の読みの候補（先頭がいちばん確からしいもの）"""
    d = lambda s: re.sub(r"\D", "", unicodedata.normalize("NFKC", s or "").translate(LET) if c.get("box") else unicodedata.normalize("NFKC", s or ""))
    if not c.get("box"): v = [d(c["t"])]
    else:
        a, b, n = d(c["t"]), d(c.get("t2")), c.get("n", 0)
        v = [x for x in sorted({a, b} - {""}, key=lambda x: (len(x) != n, x != a))]
        if a and re.search(r"[^\d,.\s]", c["t"]) and b and not re.search(r"[^\d,.\s]", c.get("t2", "")) and len(b) == n: v = [b] + [x for x in v if x != b]
        # はっきり読めた数字だけの読みを先にする。先頭が0の読みは、最初の桁を落としているので使わない
        if a and a[0] != "0" and c.get("s", 0) >= .95 and re.fullmatch(r"[\d,.\s]+", c["t"]): v = [a] + [x for x in v if x != a]
        v = [x for x in v if x[0] != "0"] or v[:1]
    v = [x for x in v if x and len(x) <= 11]; v = [x for x in v if int(x) < 5 * 10**8] or v
    return [int(x) for x in v]

def todate(s, year):
    """(日付, 注意)"""
    t = unicodedata.normalize("NFKC", s).replace("元年", "1年")
    if "?" in t: return "", "日付が読めない"
    q = re.findall(r"\d+", t)
    if len(q) == 3 and len(q[2]) == 3 or len(q) == 3 and len(q[2]) == 2 and int(q[2]) > 31: q[2] = q[2][:-1]; tail = "末尾の罫線を数字から除いた"
    else: tail = ""
    if len(q) == 2 and len("".join(q)) >= 4 + (year > 2027): q = ["".join(q)]
    if len(q) == 1 and 3 <= len(q[0]) <= 6:  # 区切りが読めなかった
        y = next((str(v) for v in ((year - 2018, year - 1988) if year >= 2019 else (year - 1988,)) if v > 0 and q[0].startswith(str(v))), "0"); z = q[0][len(y):] if q[0].startswith(y) else ""
        opt = [(int(z[:i]), int(z[i:])) for i in (1, 2) if z[:i] and z[i:]] if z else []
        opt = [(m, d) for m, d in opt if 1 <= m <= 12 and 1 <= d <= 31 and len(str(d)) == len(z) - len(str(m))]
        return (f"{year}-{opt[0][0]:02d}-{opt[0][1]:02d}", "区切りを推定") if len(opt) == 1 else ("", "日付が読めない")
    if len(q) < 3: return "", "日付が読めない"
    y, m, d = map(int, q[:3]); Y = y if y > 1900 else y + 1988 if year < 2019 or y + 1988 == year else y + 2018  # 2018年分までと、2019年分の「31年」は平成
    if not (1 <= m <= 12 and 1 <= d <= 31): return "", "日付が読めない"
    return f"{Y}-{m:02d}-{d:02d}", (tail if Y == year else "年が報告書とちがう")

def mend(d):
    """訂正線などで割れた行をつなぎ、行から漏れた文字を戻す。戻り値=どの行にも入らない金額らしき文字の数"""
    R = d["rows"]
    if len(R) < 3: return 0
    hs = sorted(r["y"][1] - r["y"][0] for r in R); med = hs[len(hs) // 2]
    cy = lambda l: (l["b"][1] + l["b"][3]) / 2
    cx = lambda l: (l["b"][0] + l["b"][2]) / 2
    left = [l for l in d["lines"] if R[0]["y"][0] < cy(l) < R[-1]["y"][1] and not any(r["y"][0] <= cy(l) < r["y"][1] for r in R)]
    for l in left:
        up = max((i for i, r in enumerate(R) if r["y"][1] <= cy(l)), default=None)
        if up is None or up + 1 >= len(R): continue
        a, b = R[up], R[up + 1]; ea, eb = (not any(re.search(r"\d[,.]\d{3}|〃|^[Ⅱ1I]{2}$", c["t"]) for c in r["cells"]) and r["y"][1] - r["y"][0] < med * .8 for r in (a, b))
        if ea and eb and b["y"][1] - a["y"][0] < med * 1.5: a["y"][1] = b["y"][1]; a["mend"] = 1; R.pop(up + 1)
        elif ea: a["y"][1] = b["y"][0]; a["mend"] = 1
        elif eb: b["y"][0] = a["y"][1]; b["mend"] = 1
        elif b["y"][0] - a["y"][1] > med * .5: R.insert(up + 1, {"y": [a["y"][1], b["y"][0]], "mend": 1, "cells": [{"x": list(c["x"]), "t": "", "s": 1} for c in a["cells"]]})
    for r in R:
        if not r.get("mend"): continue
        for c in r["cells"]:
            q = sorted((l for l in d["lines"] if r["y"][0] <= cy(l) < r["y"][1] and c["x"][0] <= cx(l) < c["x"][1]), key=lambda l: l["b"][0])
            if q and not c["t"]: c["t"] = "".join(l["t"] for l in q); c["s"] = min(l["s"] for l in q)
    return sum(1 for l in d["lines"] if R[0]["y"][0] < cy(l) < R[-1]["y"][1] and re.search(r"^\(?\d{1,3}([,.]\d{3})+", l["t"]) and not any(r["y"][0] <= cy(l) < r["y"][1] for r in R))

def main():
    db = sqlite3.connect(os.path.join(HOME, "akane.db"))
    db.executescript("""DROP TABLE IF EXISTS pages; DROP TABLE IF EXISTS entries; DROP TABLE IF EXISTS auto_fixes; DROP VIEW IF EXISTS entries_final;
    CREATE TABLE pages(rid TEXT, page INT, kind TEXT, form_no TEXT, section TEXT, n_text INT, n_rows INT, sum INT, stated INT, check_ TEXT, other INT, total INT, lost INT, skew REAL, text TEXT, PRIMARY KEY(rid,page));
    CREATE TABLE entries(key TEXT PRIMARY KEY, rid TEXT, report_id INT, page INT, row INT, kind TEXT, dir TEXT, section TEXT, date TEXT, amount INT, name TEXT, addr TEXT, occ TEXT, what TEXT, note TEXT,
      raw_date TEXT, raw_amount TEXT, raw_name TEXT, raw_addr TEXT, raw_occ TEXT, raw_what TEXT, raw_note TEXT, score REAL, flag TEXT, bbox TEXT);
    CREATE TABLE auto_fixes(key TEXT, field TEXT, raw TEXT, value TEXT, rule TEXT);
    CREATE TABLE IF NOT EXISTS corrections(id INTEGER PRIMARY KEY, key TEXT NOT NULL, field TEXT NOT NULL, old TEXT, value TEXT, reason TEXT, who TEXT, at TEXT DEFAULT CURRENT_TIMESTAMP, revoked_at TEXT);
    CREATE TABLE IF NOT EXISTS checked_pages(rid TEXT, page INT, note TEXT, at TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(rid,page));
    CREATE TABLE IF NOT EXISTS void_pages(rid TEXT, page INT, reason TEXT, PRIMARY KEY(rid,page));
    CREATE TABLE IF NOT EXISTS manual_entries(key TEXT PRIMARY KEY, date TEXT, amount INT, name TEXT, addr TEXT, what TEXT, note TEXT, reason TEXT, at TEXT DEFAULT CURRENT_TIMESTAMP);
    CREATE INDEX ix_e ON entries(report_id); CREATE INDEX ix_f ON auto_fixes(key);""")
    year = dict(db.execute("SELECT report_id,year FROM reports"))
    for f in sorted(glob.glob(os.path.join(SRC, "*.jsonl"))):
        P = {}
        for l in open(f, encoding="utf-8"):
            d = json.loads(l); P[d["page"]] = d
        cols_prev = {}; carry = {}; last_kind = None
        for p in sorted(P):
            d = P[p]; lost = mend(d); rid = d["rid"]; rep = int(rid.rstrip("c")); yr = year[rep]; H = d["h"]
            top = nz("".join(l["t"] for l in sorted(d["lines"], key=lambda l: (l["b"][1] // 12, l["b"][0])) if l["b"][1] < H * .3)).translate(GLYPH)
            m = re.search(r"その[)(（）]*(\d{1,2})", top); no = m.group(1) if m else ""
            if not d["lines"]: kind = "blank"
            else:
                t1 = nz("".join(l["t"] for l in d["lines"] if l["b"][1] < H * .22)).translate(GLYPH)
                kind = next((k for k, r in KIND if re.search(r, t1)), None) or NOKIND.get(no) or ("other" if len(d["lines"]) > 4 else "blank")
            # 語だけで決めると取り違える頁は、様式の番号で直す: 資産等の内訳にある借入金の残高、支出の欄にある借入金の返済など、選管のソフトの訂正履歴
            if no == "18" and kind == "loan_in": kind = "asset"
            if kind == "kofu_out" and re.search("支出の総括表|支出項目別金額", top): kind = "sum_out"  # 表の右端に「交付金に係る支出」の欄がある総括表
            if no == "15" and kind in ("loan_in", "jigyo_in"): kind = "katsudo_out"
            if re.search("訂正履[歴歷]|変更のあった項目名", top) and kind in DIR: kind = "other"
            # 見出し行 → 列の役割
            hdr = None
            for i, r in enumerate(d["rows"]):
                R = [(role(c["t"]), c["x"]) for c in r["cells"]]
                if sum(1 for a, _ in R if a) >= 3 and any(a == "amt" for a, _ in R) or kind in ("sonota_in", "loan_in", "jigyo_in") and any(a == "amt" for a, _ in R) and any(a in ("what", "name") for a, _ in R): hdr = i; break
            if hdr is not None: cols = [(a, x) for a, x in R if a]; cols_prev[kind] = cols
            elif kind in DIR and kind in cols_prev: cols = cols_prev[kind]; hdr = next((i for i, r in enumerate(d["rows"]) if any(re.search(r"\d[,.]?\d{3}", c["t"]) for c in r["cells"])), 0) - 1
            else: cols = []
            sec = nz("".join(c["t"] for r in d["rows"][:max(hdr, 0) if hdr is not None else 0] for c in r["cells"])).translate(GLYPH)[:120]
            if not sec: sec = top[:120]
            # 行番号の列に見出しが無い（名前の見出しの下に「01」「02」が入る）様式: 左端の細い欄に番号が並んでいたら、名前と混ぜない
            nm = next((x for a, x in cols if a == "name"), None); lead = [r["cells"][0] for r in d["rows"][(hdr + 1 if hdr is not None else 0):] if len(r["cells"]) >= 3]
            lead = [c for c in lead if nm and abs(c["x"][0] - nm[0]) < 15 and c["x"][1] - c["x"][0] < min(d["w"] * .06, (nm[1] - nm[0]) * .4)]
            numbered = len(lead) >= 2 and sum(bool(re.fullmatch(r"\d{1,3}", nz(c["t"]))) for c in lead) >= len(lead) * .6
            E, sub, total, other = [], None, None, 0
            if kind in DIR and cols:
                if kind != last_kind: carry = {}
                last_kind = kind; grp = 0
                for i, r in enumerate(d["rows"]):
                    if i <= hdr: continue
                    v = defaultdict(list); amt_c = None; dc = []; ac = []
                    for ci, c in enumerate(r["cells"]):
                        c["rr"] = RR.get((f"{rid}:{p}:{i}", ci), [])
                        if numbered and any(c is z for z in lead): continue
                        best = max(cols, key=lambda q: min(c["x"][1], q[1][1]) - max(c["x"][0], q[1][0])); ov = min(c["x"][1], best[1][1]) - max(c["x"][0], best[1][0])
                        if ov < (c["x"][1] - c["x"][0]) * .4: continue
                        if best[0] == "amt":
                            ac.append(c)
                            if amt_c is None or not amounts(amt_c): amt_c = c
                        elif c["t"]: v[best[0]].append(c)
                        if best[0] == "date": dc.append(c)
                    if len(ac) > 1 and not any(c.get("box") for c in ac) and sum(bool(re.search(r"\d", c["t"])) for c in ac) > 1:  # 金額欄が3桁ずつ（十億・百万・千・円）に分かれた様式は、つないで1つの金額にする
                        amt_c = {"x": [ac[0]["x"][0], ac[-1]["x"][1]], "t": "".join(c["t"].split("\n")[-1] for c in ac), "s": min(c["s"] for c in ac), "rr": ["".join(z) for z in zip(*[c["rr"] or ["", ""] for c in ac])]}
                    if amt_c is None: continue
                    A = amounts(amt_c)
                    A += [x for t in amt_c["rr"] if re.fullmatch(r"[\d,. 円¥\\]+", t) for x in amounts({"t": t}) if x not in A and x > 0]
                    seen = {k: [t for c in q for t in c["rr"]] for k, q in v.items()}; rdate = [" ".join(z) for z in zip(*[c["rr"] or ["?", "?"] for c in dc])] if dc else []; ncol = [c for c in r["cells"] if c["x"] == next((x for a, x in cols if a == "name"), None)]
                    if not v.get("name"):
                        nx = next((x for a, x in cols if a == "name"), None)
                        if nx: seen["name"] = [t for c in r["cells"] for t in c["rr"] if min(c["x"][1], nx[1]) - max(c["x"][0], nx[0]) > (c["x"][1] - c["x"][0]) * .4]
                    txt = {k: (" ".join if k == "date" else "".join)(c["t"].replace("\n", " " if k == "date" else "") for c in q) for k, q in v.items()}
                    lab = nz(txt.get("name", "") + txt.get("what", "") + ("" if v.get("name") or v.get("what") else txt.get("no", ""))).translate(GLYPH)
                    alltxt = nz("".join(txt.values())).translate(GLYPH)
                    solo = [nz(txt.get(k, "")).translate(GLYPH) for k in ("what", "no", "name")]
                    if any(re.search(r"^[(（]?合計[)）]?$|^総計$", x) for x in solo): total = A[0] if A else None; continue
                    if any(re.search(r"^.{0,2}他の(支出|収入|寄附|寄付).{0,1}$", x) for x in solo): other += A[0] if A else 0; continue
                    if any(re.search(r"([頁貢買のジ]の?[)）]?小計|(頁|ページ)の?計$|^小計$)", x) for x in solo): sub = A or None; continue
                    if re.search(r"頁の?小計|頁上記の?小計|ページ.?の?小?計|頁の?計$|[二こ]の[頁貢買]の", lab) or re.search(r"頁の小計", alltxt): sub = A or None; continue
                    if re.search(r"^[(（]?合計?[)）]?$|^合計|^総計|の合計", lab): total = A[0] if A else None; continue
                    if re.search(r"^その他の[寄支収]|万円(未満|以下)の|^その他$", lab): other += A[0] if A else 0; continue
                    if re.search(r"^[(（\[]?(小計|計|年間計|累計)[)）\]]?[(（]?$|^[(（]計|計[)）][(（]?$", lab): continue
                    if not A: continue
                    if sub is not None and not re.search(r"\d.*\d.*\d", txt.get("date", "")):  # 小計より下にあるのは「その他」と「合計」だけ
                        if "計" in lab or total is None and A[0] == other + sum(e["A"][0] for e in E): total = A[0]
                        elif not other: other = A[0]
                        elif total is None: total = A[0]
                        continue
                    if re.search(r"^[(（]", amt_c["t"]) and not re.search(r"\d", txt.get("date", "")): continue  # 名寄せごとの（計）
                    if E and not nz(txt.get("date")) and not re.search(r"[\u3040-\u9fff]", lab) and A[0] in (sum(e["A"][0] for e in E[grp:]), sum(e["A"][0] for e in E)): grp = len(E); continue
                    if E and re.search(r"[(（)）]", amt_c["t"]) and A[0] in (sum(e["A"][0] for e in E[grp:]), sum(e["A"][0] for e in E)): grp = len(E); continue
                    if A[0] == 0: continue
                    if amt_c.get("box") and A[0] < 200 and not re.search(r"\d", txt.get("date", "")): continue  # 空の枠の線を数字と読んだもの
                    if re.fullmatch(r"[1IlｌリⅠⅡ|/\s]*", amt_c["t"]) and not lab and not re.search(r"\d", txt.get("date", "")): continue  # 空の枠の縦線
                    key = f"{rid}:{p}:{i}"; e = {"key": key, "A": A, "flag": [], "fix": [], "row": i}
                    if len(A) > 1 and A[0] != A[1]: e["flag"].append("金額の読みが2通り")
                    if amt_c.get("box") and re.sub(r"[\s,.]", "", amt_c["t"]) != str(A[0]): e["fix"].append(("amount", amt_c["t"], str(A[0]), "1桁ずつの枠を読み直し"))
                    e["raw_amount"] = amt_c["t"] + (f" / {amt_c['t2']}" if amt_c.get("t2") else "")
                    for k in ("name", "addr", "occ", "what", "note"):
                        raw = txt.get(k, ""); s = re.sub(r"\s+", "", raw); g = s.translate(GLYPH)
                        if g != s: e["fix"].append((k, raw, g, "字形の直し（中国語の字体など）"))
                        s = g
                        if k == "name" and (not s or DITTO.match(s) and not carry.get(k)):  # 空欄や元の無い〃は、2回目の読みを使う
                            t = next((nz(t).translate(GLYPH) for t in seen.get("name", []) if len(nz(t)) >= 2 and not DITTO.match(nz(t))), "")
                            if t: e["fix"].append((k, raw, t, "欄を大きくして読み直した")); s = t
                        if s and DITTO.match(s) and (k != "note"):
                            if carry.get(k): e["fix"].append((k, raw, carry[k], "上の行と同じ（〃）")); s = carry[k]
                            else: e["flag"].append(f"{k}:〃の元が無い"); s = ""
                        elif not s and k == "name" and any(a == "name" for a, _ in cols) and carry.get(k) and kind != "loan_in":
                            e["fix"].append((k, "", carry[k], "空欄を上の行から補った")); e["flag"].append("名前が空欄"); s = carry[k]
                        if s and k != "note": carry[k] = s
                        e["raw_" + k] = raw; e[k] = s
                    one = [c["t"] for c in dc if re.fullmatch(r"[RＲHＨ令和平成]*\d{1,2}[./年]\d{1,2}[./月]\d{1,2}日?", nz(c["t"]))]  # 「R｜7.2.18｜（空）」のように、1つの欄に年月日がそろっている
                    if len(dc) > 1 and len(one) == 1: txt["date"] = one[0]
                    elif len(dc) == 3 and any(c["t"] for c in dc) and not all(DITTO.match(nz(c["t"])) for c in dc): txt["date"] = " ".join(nz(c["t"]).translate(LET) or "?" for c in dc)
                    raw = txt.get("date", ""); hasd = any(a == "date" for a, _ in cols)
                    if not hasd:
                        dt, w = todate(e["note"], yr) if re.search(r"\d.*[月./].*\d", e["note"]) else ("", "")
                        if dt: e["fix"].append(("date", e["raw_note"], dt, "備考欄から日付を取り出した"))
                        w = ""
                        q = re.search(r"日(?:に)?(.+?)(?:への|から|より|の事務所)", e["note"])
                        if kind == "sonota_in" and q and not e["name"]: e["name"] = q.group(1); e["fix"].append(("name", e["raw_note"], e["name"], "備考欄から相手の名前を取り出した"))
                    elif nz(raw) and DITTO.match(nz(raw)) and not re.search(r"1\D+1\D+1", raw) and carry.get("date"): dt, w = carry["date"], ""; e["fix"].append(("date", raw, dt, "上の行と同じ（〃）"))
                    else: dt, w = todate(raw, yr) if raw else ("", "日付が空欄")
                    if hasd and not dt:
                        for t in rdate:
                            t = re.sub(r"^\D*(?=\d)", "", t.strip()); m2 = re.match(r"[\d\s./|:年月,-]+", t)
                            d2, w2 = todate(m2[0], yr) if m2 else ("", "")
                            if d2 and w2 != "年が報告書とちがう": dt, w = d2, ""; e["fix"].append(("date", raw, d2, "欄を大きくして読み直した")); break
                    if w: e["flag"].append(w)
                    if w in ("区切りを推定", "末尾の罫線を数字から除いた"): e["fix"].append(("date", raw, dt, w))
                    if dt: carry["date"] = dt
                    e.update(date=dt, raw_date=raw, amount=A[0], score=min([c["s"] for q in v.values() for c in q] + [amt_c["s"]]))
                    xs = [c["x"] for c in r["cells"]]; e["bbox"] = f"{xs[0][0]},{r['y'][0]},{xs[-1][1]},{r['y'][1]}"; E.append(e)
            # 「氏名・総額」の行の下に「（内訳）」が並ぶ書き方: 総額の行は数えない
            i = 0; heads = []
            for i in range(len(E) - 2, -1, -1):
                if not E[i]["date"] and E[i]["raw_name"] and re.search("内訳", E[i + 1]["raw_name"]):
                    for q in E[i + 1:]:
                        if not q["date"] or q["raw_name"] and not re.search("内訳", q["raw_name"]): break
                        q["name"], q["addr"], q["occ"] = E[i]["name"], E[i]["addr"], E[i]["occ"]; q["fix"].append(("name", q["raw_name"], q["name"], "内訳の行に、上の総額の行の名前を入れた"))
                    heads.append(E.pop(i)["A"][0])
            i = 0
            while i < len(E):
                if not E[i]["date"] and E[i]["raw_name"] and i + 1 < len(E) and (re.search("内訳", E[i + 1]["raw_name"]) or not nz(E[i + 1]["raw_name"])):
                    t = 0
                    for j in range(i + 1, len(E)):
                        if not E[j]["date"]: break
                        t += E[j]["A"][0]
                        if t == E[i]["A"][0] and j > i:
                            for q in E[i + 1:j + 1]:
                                if re.search("内訳", q["raw_name"]) or not q["raw_name"]: q["name"], q["addr"], q["occ"] = E[i]["name"], E[i]["addr"], E[i]["occ"]; q["fix"].append(("name", q["raw_name"], q["name"], "内訳の行に、上の総額の行の名前を入れた"))
                            E.pop(i); i = j - 1; break
                i += 1
            # 頁の小計と照らす。読みが2通りある行は、小計に合う組み合わせを選ぶ
            chk = ""; S = sum(e["amount"] for e in E); st = sub[0] if sub else None
            if kind in DIR and (E or sub):
                if not sub and total is not None and total - other == S: sub = [S]; st = S
                if not sub: chk = "小計が読めない"
                elif S in sub: chk = "一致"; st = S
                elif heads and any(sum(heads) + x in sub for x in {0, *(sum(e["A"][0] for e in E if not e["raw_name"] and e["row"] < 0),)}): chk = "一致（総額の行の計）"
                else:
                    amb = [e for e in E if len(e["A"]) > 1][:14]; hit = None
                    for n in range(1, len(amb) + 1):
                        for cb in itertools.combinations(amb, n):
                            hit = next(([(e, x) for e, x in zip(cb, al)] for al in itertools.product(*([x for x in e["A"][1:4]] for e in cb)) if S + sum(x - e["A"][0] for e, x in zip(cb, al)) in sub), None) if n <= 4 else [(e, e["A"][1]) for e in cb] if S + sum(e["A"][1] - e["A"][0] for e in cb) in sub else None
                            if hit: break
                        if hit: break
                    if hit:
                        for e, x in hit: e["fix"].append(("amount", str(e["A"][0]), str(x), "頁の小計に合うほうの読みを選んだ")); e["amount"] = x
                        S = sum(e["amount"] for e in E); st = S; chk = "一致（選び直し）"
                    elif other and S + other in sub: chk = "一致"; st = S + other
                    else: chk = "不一致"
            if kind in DIR and not E and sum(any(re.search(r"\d[,.]\d{3}", c["t"]) for c in r["cells"]) and any(re.search(r"\d\s*[./年,]\s*\d{1,2}\s*[./月,]\s*\d", c["t"]) for c in r["cells"]) for r in d["rows"]) >= 1: chk = "明細を読めていない"
            for e in E:
                if chk.startswith("一致"): e["flag"] = [w for w in e["flag"] if not w.startswith("金額の読み")]
                elif chk: e["flag"].append("頁の小計と" + ("合わない" if chk == "不一致" else "照らせない"))
                db.execute("INSERT INTO entries VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (e["key"], rid, rep, p, e["row"], kind, DIR[kind], sec, e["date"], e["amount"], e["name"], e["addr"], e["occ"], e["what"], e["note"],
                           e["raw_date"], e["raw_amount"], e["raw_name"], e["raw_addr"], e["raw_occ"], e["raw_what"], e["raw_note"], e["score"], "／".join(e["flag"]), e["bbox"]))
                db.executemany("INSERT INTO auto_fixes VALUES(?,?,?,?,?)", [(e["key"], *x) for x in e["fix"]])
            db.execute("INSERT INTO pages VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (rid, p, kind, no, sec, len(d["lines"]), len(E), S if E else None, st, chk, other or None, total, lost, d.get("skew", 0), "\n".join(l["t"] for l in d["lines"])))
    # ×印で消された頁は数えない。拾えなかった行は、人が原本から写した manual_entries で足す
    db.execute("DELETE FROM entries WHERE EXISTS(SELECT 1 FROM void_pages v WHERE v.rid=entries.rid AND v.page=entries.page)")
    db.execute("UPDATE pages SET kind='void', check_='', sum=NULL, stated=NULL, other=NULL, total=NULL WHERE EXISTS(SELECT 1 FROM void_pages v WHERE v.rid=pages.rid AND v.page=pages.page)")
    db.execute("DELETE FROM entries WHERE COALESCE(date,'')='' AND amount<=200 AND kind IN('kifu_in','kofu_in','kofu_out','katsudo_out') AND flag LIKE '%合わない%'")  # 空の枠線を数字と読んだもの
    for k, dt, am, nm, ad, wh, nt in db.execute("SELECT key,date,amount,name,addr,what,note FROM manual_entries").fetchall():
        r, p, w = k.split(":"); z = db.execute("SELECT kind,section FROM pages WHERE rid=? AND page=?", (r, p)).fetchone()
        if not z or z[0] not in DIR: print("足せない", k, z); continue
        db.execute("INSERT OR REPLACE INTO entries(key,rid,report_id,page,row,kind,dir,section,date,amount,name,addr,what,note,raw_name,flag,bbox) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'','')", (k, r, int(r.rstrip("c")), int(p), int(w), z[0], DIR[z[0]], z[1], dt, am, nm, ad, wh, nt, nm))
    G = db.execute("SELECT rid,page,kind,check_,COALESCE(sum,0),COALESCE(other,0),total FROM pages ORDER BY rid,page").fetchall(); run = []; done = []
    for r in G:
        if r[2] not in DIR: run = []; continue
        if run and (run[-1][0] != r[0] or run[-1][2] != r[2]): run = []
        run.append(r)
        if r[6] is None or re.fullmatch(r"[01]{1,4}", str(r[6])) or r[6] < max(r[4], 1) and r[6] < 1000: continue  # 空の枠の縦線を拾ったもの
        full = sum(x[4] for x in run) + r[5]; ok = r[6] in (full, r[4] + r[5])
        if not ok and sum(x[4] for x in run) == r[6]: ok = True
        if not ok and not (r[3] or r[4] or r[5]) and all(x[3].startswith("一致") or not x[4] for x in run): ok = True  # 明細が無く「合計」だけの頁は、照らしようがない
        done += [("章の合計と一致" if ok else None, x[0], x[1]) for x in run if ok and x[3] in ("小計が読めない", "不一致") and (r[6] == full or x is r)]
        db.execute("UPDATE pages SET check_=check_||? WHERE rid=? AND page=?", ("" if ok else "・合計は不一致", r[0], r[1])) if not ok else None
        run = []
    for c, a, b in done:
        db.execute("UPDATE pages SET check_=? WHERE rid=? AND page=?", (c, a, b))
        db.execute("UPDATE entries SET flag=trim(replace(replace(replace(flag,'頁の小計と合わない',''),'頁の小計と照らせない',''),'金額の読みが2通り',''),'／') WHERE rid=? AND page=?", (a, b))
    F = ("date", "amount", "name", "addr", "occ", "what", "note")
    sel = ",".join(f"COALESCE((SELECT value FROM corrections c WHERE c.key=e.key AND c.field='{k}' AND revoked_at IS NULL ORDER BY id DESC LIMIT 1),e.{k}) AS {k}" for k in F).replace("COALESCE((SELECT value FROM corrections c WHERE c.key=e.key AND c.field='amount'", "COALESCE((SELECT CAST(value AS INTEGER) FROM corrections c WHERE c.key=e.key AND c.field='amount'")
    db.execute(f"CREATE VIEW entries_final AS SELECT e.key,e.rid,e.report_id,e.page,e.row,e.kind,e.dir,e.section,{sel},e.flag,e.bbox,EXISTS(SELECT 1 FROM corrections c WHERE c.key=e.key AND revoked_at IS NULL) AS corrected FROM entries e WHERE NOT EXISTS(SELECT 1 FROM corrections c WHERE c.key=e.key AND c.field='delete' AND revoked_at IS NULL)")
    db.commit()
    q = lambda s: db.execute(s).fetchall()
    print("頁", q("select count(*) from pages")[0][0], "明細", q("select count(*) from entries")[0][0])
    print("行に入らなかった金額", q("select count(*),sum(lost) from pages where lost>0"))
    print("種類", q("select kind,count(*),sum(n_rows) from pages group by 1 order by 2 desc"))
    print("検算", q("select kind,check_,count(*) from pages where check_<>'' group by 1,2"))
    print("直し", q("select rule,count(*) from auto_fixes group by 1 order by 2 desc"))
if __name__ == "__main__": main()
