# 名寄せと突き合わせ（日付の制限なし）。 python3 link.py KIT_HOME [台帳.csv]
# 作る表: variants（使った表記の揺れ・読み違いの一覧）/ links（A→bの1件ごとの判定）
# name_rules（人が決めた読み替え）と corrections（訂正）は消さない。
import sys, os, re, csv, sqlite3, unicodedata, itertools, datetime
from collections import defaultdict, Counter
from difflib import SequenceMatcher
HOME = sys.argv[1]; DAICHO = sys.argv[2] if len(sys.argv) > 2 else None
KN = {c: i for i, c in enumerate("〇一二三四五六七八九")}
def kan(m):
    s = m.group(1)
    if "十" in s: a, b = s.split("十", 1); n = (KN.get(a, 1) if a else 1) * 10 + (KN.get(b, 0) if b else 0)
    else: n = int("".join(str(KN[c]) for c in s))
    return "第" + str(n)
VAR = str.maketrans("縣區會黨澤濱邊邉齋齊髙﨑ヶ舘參總淸惠克每竝絲", "県区会党沢浜辺辺斎斉高崎ケ館参総清恵党毎並総")
def key(n):
    s = unicodedata.normalize("NFKC", n or "").translate(VAR)
    s = re.sub(r"[\s·・.,、。･'’`\"“”:;|\-ー—_=~*「」『』\[\]]", "", s)
    s = re.sub(r"^(?:百|自由自)?由民主党", "自由民主党", s).replace("宫", "宮").replace("福商県", "福岡県").replace("菌科医師", "歯科医師").replace("敕郡", "東京都")
    s = re.sub(r"^[\d一]{1,2}(?=自由民主党|立憲民主党)", "", s)  # 行番号のまぎれ込み
    s = re.sub(r"(支部|連合会|後援会|政経会)[\d一ノ/／βr了{}]{1,2}$", r"\1", s)  # 末尾の罫線や汚れ
    s = re.sub(r"([市区郡])r?第[1一]一支部$", r"\1第一支部", s).replace("東r区", "東区")
    s = re.sub(r"第([〇一二三四五六七八九十]+)", kan, s)
    s = s.replace("自民党", "自由民主党")
    s = re.sub(r"[速遠违]盟", "連盟", s); s = re.sub(r"[速违]合会", "連合会", s); s = re.sub(r"[统絲統]支部", "総支部", s)  # よく出る字形の読み違い
    return s
def short(k):
    s = re.sub(r"\([^)]*\)", "", k)
    s = re.sub(r"((?:総支部|支部|連合会|後援会))(?:総支部長|支部長|会長|代表者?|会計責任者).*$", r"\1", s)  # 「〇〇総支部 総支部長 〇〇」
    s = re.sub(r"^立憲民主党(東京都?|東京都)総?支部連合会$", "立憲民主党東京都総支部連合会", s)
    s = re.sub(r"第(\d+)総支部$", lambda m: f"第{m[1]}区総支部" if "選挙区" not in s and "比例" not in s else m[0], s)
    if "自由民主党" in s: s = "自民:" + re.sub(r"自由民主党|支部$", "", s)
    return s
NUM = lambda s: re.findall(r"\d+", s)
PREF = "北海道|青森|岩手|宮城|秋田|山形|福島|茨城|栃木|群馬|埼玉|千葉|東京|神奈川|新潟|富山|石川|福井|山梨|長野|岐阜|静岡|愛知|三重|滋賀|京都|大阪|兵庫|奈良|和歌山|鳥取|島根|岡山|広島|山口|徳島|香川|愛媛|高知|福岡|佐賀|長崎|熊本|大分|宮崎|鹿児島|沖縄"
RISK = set("東西南北中上下大小新第一二三市区町村郡前後0123456789")
def near(a, b):
    """同じ長さで1文字だけちがうときに限り、読み違いとみなす。数字・方角・都道府県など、別団体になりうる字がちがうときは認めない"""
    if len(a) != len(b) or len(a) < 9 or NUM(a) != NUM(b): return 0
    d = [(x, y) for x, y in zip(a, b) if x != y]
    if len(d) != 1 or d[0][0] in RISK and d[0][1] in RISK: return 0
    if re.search(PREF, a) and re.search(PREF, b) and re.search(PREF, a)[0] != re.search(PREF, b)[0]: return 0
    return 1 - 1 / len(a)
PARTY = ["自由民主党", "立憲民主党", "国民民主党", "日本維新の会", "公明党", "日本共産党", "れいわ新選組", "参政党", "社会民主党", "日本保守党"]
POL = re.compile(r"党|支部|後援会|の会$|を(支援|応援|支える|励ます)|連盟|政経|政治|研究会|市民と|つくる会|拓く|創る|歩む会|挑戦|連合会")

def gift(e):
    """「〇〇会」だけの名前は、寄附や交付金のときに限って政治団体とみなす（町内会・商工会などの会費と混ぜない）"""
    t = (e["what"] or "") + (e["note"] or "") + e["sec"].split("区分")[-1]
    return e["name"].endswith("会") and re.search("寄[附付]|交付|政治団体", t) and not re.search("自治会|町内会|商工会|協議会|委員会|保存会|商店会|老人会|体育会|理事会", e["name"])

LEARN = []
def main():
    LEARN.clear()
    db = sqlite3.connect(os.path.join(HOME, "akane.db")); q = lambda s, *a: db.execute(s, a).fetchall()
    db.executescript("""CREATE TABLE IF NOT EXISTS name_rules(ledger TEXT DEFAULT '', raw TEXT, name TEXT, type TEXT, evidence TEXT, status TEXT DEFAULT '推定', at TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(ledger,raw));
    DROP TABLE IF EXISTS variants; DROP TABLE IF EXISTS entry_names; CREATE TABLE entry_names(key TEXT PRIMARY KEY, raw TEXT, name TEXT); DROP TABLE IF EXISTS links; DROP TABLE IF EXISTS filers;
    CREATE TABLE filers(rid TEXT PRIMARY KEY, report_id INT, year INT, name TEXT, used INT);
    CREATE TABLE variants(ledger TEXT, raw TEXT, name TEXT, type TEXT, status TEXT, n INT, example_key TEXT, evidence TEXT DEFAULT '', PRIMARY KEY(ledger,raw,name));
    CREATE TABLE links(id INTEGER PRIMARY KEY, a TEXT, b TEXT, year INT, out_key TEXT, in_key TEXT, out_date TEXT, in_date TEXT, out_amount INT, in_amount INT, status TEXT, note TEXT);""")
    rids = {r[0] for r in q("SELECT DISTINCT rid FROM pages")}
    for i, y, n in q("SELECT report_id,year,canonical_name FROM reports JOIN organizations USING(org_id)"):
        for r in (str(i), f"{i}c"):
            if r in rids: db.execute("INSERT INTO filers VALUES(?,?,?,?,?)", (r, i, y, n, int(r.endswith("c") or f"{i}c" not in rids)))
    # 外した報告書（同じ報告書の二重の公開など）は使わない。改称した団体は、いまの名前にそろえる
    db.executescript("CREATE TABLE IF NOT EXISTS dropped(report_id INTEGER PRIMARY KEY, reason TEXT, at TEXT DEFAULT CURRENT_TIMESTAMP); CREATE TABLE IF NOT EXISTS renames(old TEXT PRIMARY KEY, new TEXT, evidence TEXT, at TEXT DEFAULT CURRENT_TIMESTAMP); CREATE TABLE IF NOT EXISTS settled(key TEXT PRIMARY KEY, reason TEXT, at TEXT DEFAULT CURRENT_TIMESTAMP)")
    db.execute("DELETE FROM filers WHERE report_id IN (SELECT report_id FROM dropped)"); al = dict(q("SELECT old,new FROM renames"))
    def now(n):
        for _ in range(9): n = al.get(n, n)
        return n
    db.executemany("UPDATE filers SET name=? WHERE name=?", [(now(o), o) for o in al])
    F = q("SELECT rid,report_id,year,name FROM filers WHERE used"); fname = {r[0]: r[3] for r in F}; have = {(r[3], r[2]) for r in F}; names = {r[3] for r in F}; every = names | {now(r[0]) for r in q("SELECT canonical_name FROM organizations WHERE org_id IN (SELECT org_id FROM reports)")}
    master = {short(key(o)): now(o) for o in al}
    for n in sorted(every): master.setdefault(short(key(n)), n)
    dai = {}
    if DAICHO:
        for r in csv.DictReader(open(DAICHO, encoding="utf-8-sig")): dai.setdefault(short(key(r["団体名"])), r["団体名"])
    for k, n in dai.items(): master.setdefault(k, now(n))
    # 略称は党によって別の団体を指すので、帳簿ごとに決められる（ledger が空の読み替えは、全帳簿に共通）
    rules = {(r[4], key(r[0])): r for r in q("SELECT raw,name,type,status,ledger,evidence FROM name_rules")}
    for p in PARTY:  # 「〇〇党」「〇〇党本部」とだけ書かれた相手は、党本部とみなす
        for w in (p, p + "本部"): rules.setdefault(("", key(w)), (w, p if p in every else p + "（党本部）", "表記の揺れ", "自動", "", "党の名前だけなので、党本部とみなした"))
    E = [dict(zip(("key", "rid", "rep", "page", "kind", "dir", "date", "amount", "name", "addr", "what", "note", "corr", "sec"), r)) for r in q("SELECT key,rid,report_id,page,kind,dir,date,amount,name,addr,what,note,corrected,section FROM entries_final") if r[1] in fname]
    cache = {}; byl = defaultdict(list)
    for k, n in master.items():
        if n in every: byl[len(k)].append(k)  # 近い字での推定は、報告書を読んだ団体に限る（別人の後援会と混ぜない）
    full = {key(n): n for n in every}
    def resolve(n, led=""): r = resolve0(n, led); return (now(r[0]), *r[1:])
    def resolve0(n, led):
        r = rules.get((led, key(n)))
        if r and led: return r[1], r[2], r[3]
        if n in cache: return cache[n]
        k = key(n); s = short(k); res = (None, None, "")
        if ("", k) in rules: r = rules["", k]; res = (r[1], r[2], r[3])
        elif s in master: res = (master[s], "同じ" if master[s] == n else "表記の揺れ", "自動")
        elif POL.search(n) and len(s) >= 5:
            c = sorted(((near(s, m), m) for m in byl[len(s)]), reverse=True)[:2]
            if c and c[0][0] and (len(c) < 2 or c[0][0] - c[1][0] > .03): res = (master[c[0][1]], "OCRの読み違い", "推定")
            else:
                c = sorted(((near(k, m), m) for m in full), reverse=True)[:2]
                if c and c[0][0] >= .85 and (len(c) < 2 or c[0][0] - c[1][0] > .03): res = (full[c[0][1]], "OCRの読み違い", "推定")
                for r in rules.values():
                    if not r[4] and near(k, key(r[0])) >= .85: res = (r[1], "OCRの読み違い", "推定")
        cache[n] = res; return res
    V = {}
    for e in E:
        e["A"] = fname[e["rid"]]; e["org"], ty, st = resolve(e["name"], e["A"]) if e["name"] else (None, None, "")
        e["ty"], e["st"] = ty, st
        # 名簿に無い政治団体らしき名前も、取引団体として数える（相手の報告書が無いので「確認できない」になる）
        if not e["org"] and e["name"] and e["kind"] in ("kofu_in", "kofu_out"): e["org"], e["self"] = e["name"], 1  # 交付金の相手は、必ず政党の本部か支部
        elif not e["org"] and e["name"] and (POL.search(e["name"]) or gift(e)) and not re.search(r"会社|[(（][株有同][)）]|㈱|㈲|法人|組合|協会|ホテル|新聞|監査", e["name"]) and (e["dir"] == "OUT" and re.search("寄[附付]|交付|会費|負担金|分担", (e["what"] or "") + (e["note"] or "") + e["sec"]) or e["dir"] == "IN" and re.search("政治団体", e["sec"].split("区分")[-1][:8] if "①" not in e["sec"] and "②" not in e["sec"] else ("政治団体" if "③" in e["sec"] else "")) or e["kind"] == "kifu_in" and not re.search("[①②③]", e["sec"]) and re.search("個人.*法人.*政治団体", e["sec"])): e["org"], e["self"] = e["name"], 1
    # 名簿に無い団体どうしも、罫線の汚れなどの違いだけなら1つの名前にまとめる（いちばん多い書き方、同数なら短い方）
    un = defaultdict(Counter)
    for e in E:
        if e.get("self"): un[short(key(e["name"]))][e["name"]] += 1
    for e in E:
        if e.get("self"): e["org"] = min(un[short(key(e["name"]))].items(), key=lambda x: (bool(re.search(r"[^ぁ-んァ-ヶ一-龥々ー（）]", x[0])), bool(re.search(r"(支部|会)一+$", x[0])), -x[1], len(x[0])))[0]
    # 名寄せリスト: 帳簿ごとに「読んだ文字 → 取り込んだ名前」。直しのない行も載せる。〃 と空欄は元の行に数える
    raw = dict(q("SELECT key,raw_name FROM entries")); fx = defaultdict(set); EN = []
    for k, r in q("SELECT key,rule FROM auto_fixes WHERE field='name'"): fx[k].add(r)
    for e in E:
        if not e["name"]: continue
        if fx[e["key"]] & {"上の行と同じ（〃）", "空欄を上の行から補った", "内訳の行に、上の総額の行の名前を入れた"}: r, inh = None, 1
        else: r, inh = raw[e["key"]] or e["name"], 0
        name = e["org"] or e["name"]; g = (e["A"], e["name"]) if inh else (e["A"], r)
        if inh:
            c = next((v for v in V if v[0] == e["A"] and v[2] == name), None) if (e["A"], e["name"], name) not in V else (e["A"], e["name"], name)
            if c: V[c][2] += 1; EN.append((e["key"], c[1], name)); continue
            r = e["name"]
        k = (e["A"], r, name); same = re.sub(r"\s", "", r) == re.sub(r"\s", "", name)
        ty = "同じ" if same else e["ty"] if e["ty"] not in (None, "同じ") else "OCRの読み違い"
        v = V.setdefault(k, [ty, "" if same else e["st"] or "自動", 0, e["key"]]); v[2] += 1; EN.append((e["key"], r, name))
    db.executemany("INSERT INTO entry_names VALUES(?,?,?)", EN)
    def why(led, raw, name, ty, st, k):  # なぜその名前にしたか（1行）
        if ty == "同じ": return ""
        r = rules.get((led, key(ename[k]))) or rules.get((led, key(raw))) or rules.get(("", key(ename[k])))
        if r and r[1] == name and r[5]: return r[5]
        if st == "推定": return {"旧い名前": "旧い名前と見た", "OCRの読み違い": f"字の形が「{name}」に近い"}.get(ty, "書き方が近い")
        return "原本を見て直した" if k in fixed else "略した書き方や記号のちがいだけ" if ty == "表記の揺れ" else ""
    ename = {e["key"]: e["name"] for e in E}; fixed = {k for k, in q("SELECT key FROM corrections WHERE field='name' AND revoked_at IS NULL")}
    db.executemany("INSERT OR IGNORE INTO variants VALUES(?,?,?,?,?,?,?,?)", [(*k, *v, why(*k, v[0], v[1], v[3])) for k, v in V.items()])
    yr = {r[0]: r[2] for r in F}; D = lambda s: datetime.date.fromisoformat(s) if s else None
    def dd(a, b):
        try: return abs((D(a) - D(b)).days)
        except Exception: return None
    # 同じ支出が「政治活動費の内訳」と「交付金の支出」の両方に載る書き方 → 片方だけ数える（分冊では別の冊に載る）
    tw = defaultdict(list)
    for e in E:
        if e["dir"] == "OUT": tw[(e["A"], yr[e["rid"]], e["date"], e["amount"], e["org"] or key(e["name"]))].append(e)
    for g in tw.values():
        k = [e for e in g if e["kind"] == "kofu_out"]; o = [e for e in g if e["kind"] != "kofu_out"]
        for e, z in zip(o, k): e["dup"] = 1; z["what"] = (z["what"] or "") + " " + (e["what"] or ""); z["sec"] = z["sec"] + " 区分" + e["sec"].split("区分")[-1]
    OUT = defaultdict(list); IN = defaultdict(list); byrep = defaultdict(list)
    for e in E:
        if e.get("dup"): continue
        byrep[(e["A"], e["dir"])].append(e)
        if e["org"] and e["org"] != e["A"]: (OUT if e["dir"] == "OUT" else IN)[(e["A"], e["org"]) if e["dir"] == "OUT" else (e["org"], e["A"])].append(e)
    res = []
    def add(a, b, o, i, st, note=""): res.append((a, b, yr[(o or i)["rid"]], o and o["key"], i and i["key"], o and o["date"], i and i["date"], o and o["amount"], i and i["amount"], st, note))
    for a, b in sorted(set(OUT) | set(IN)):
        if a not in names and b not in names: continue
        O, I = OUT[(a, b)][:], IN[(a, b)][:]
        def take(f, st):
            for x in O[:]:
                c = [(f(x, y), y) for y in I if x["amount"] == y["amount"]]; c = [z for z in c if z[0] is not None]
                if c: g, y = min(c, key=lambda z: z[0]); O.remove(x); I.remove(y); s, n = st(g, x, y); add(a, b, x, y, s, n)
        if a in names and b in names:
            take(lambda x, y: 0 if x["date"] and x["date"] == y["date"] else None, lambda g, x, y: ("一致", ""))
            take(lambda x, y: (lambda g: g if g is not None and g <= 14 else None)(dd(x["date"], y["date"])), lambda g, x, y: ("日付だけずれ", f"{g}日ちがい"))
            take(lambda x, y: (lambda g: 9999 if g is None else g if yr[x["rid"]] == yr[y["rid"]] else None)(dd(x["date"], y["date"])), lambda g, x, y: ("日付が大きくずれ（候補）", "日付が読めない" if g == 9999 else f"{g}日ちがい"))
            take(lambda x, y: (lambda g: g if g is not None and g <= 366 else None)(dd(x["date"], y["date"])), lambda g, x, y: ("年をまたぐ（候補）", f"{g}日ちがい"))
            # 分割・合算
            for P, Q, rev in ((O, I, 0), (I, O, 1)):
                for x in P[:]:
                    c = [y for y in Q if yr[y["rid"]] == yr[x["rid"]] and y["amount"] < x["amount"]][:16]; hit = None
                    for n in (2, 3, 4):
                        hit = next((s for s in itertools.combinations(c, n) if sum(y["amount"] for y in s) == x["amount"]), None)
                        if hit: break
                    if hit:
                        P.remove(x)
                        for y in hit: Q.remove(y); add(a, b, *((y, x) if rev else (x, y)), "分けて記載（候補）", f"{len(hit)}件の合計が{x['amount']:,}円")
        # 相手の帳簿の中に、同じ日・同じ額で名前だけちがう行があるか
        for x, side, who in [(x, "IN", b) for x in O] + [(y, "OUT", a) for y in I]:
            o, i = (x, None) if side == "IN" else (None, x); y0 = yr[x["rid"]]
            if who not in names: add(a, b, o, i, "確認できない", "相手の報告書を読んでいない"); continue
            if (who, y0) not in have: add(a, b, o, i, "確認できない", "相手のその年の報告書を読んでいない（未取得・未公開など）"); continue
            c = [z for z in byrep[(who, side)] if z["amount"] == x["amount"] and (z["org"] or "") not in names and yr[z["rid"]] == y0 and (dd(z["date"], x["date"]) or 0) <= 14] if x["amount"] % 100000 or x["date"] else []
            c = [z for z in c if z["date"] == x["date"] and not (z["org"] and "本部" not in z["org"]) or not z["date"] and not z["name"]] or [z for z in c if x["amount"] % 100000 and "本部" in (z["org"] or "")]
            if c:  # 日付と金額が同じで字も近い → その帳簿での読み違いとして覚える
                z = c[0]; T = a if side == "IN" else b; kz = re.sub(r"^\d+(?=\D)", "", key(z["name"])); kt = key(T)
                if z["date"] and z["date"] == x["date"] and z["name"] and SequenceMatcher(None, kz, kt).ratio() >= .6 and (T.endswith("連合会") and re.search("[連速]", kz) and not NUM(kz) or NUM(kt) and NUM(kz) == NUM(kt) or SequenceMatcher(None, kz, kt).ratio() >= .93) and kz not in full: LEARN.append((who, z["name"], T, "OCRの読み違い", f"相手の帳簿と日付・金額が一致（{x['key']}）、字も近い"))
            if c: z = c[0]; add(a, b, *((x, z) if side == "IN" else (z, x)), "名前がちがう（候補）", f"相手の帳簿での名前: {z['name'] or '読めない'}（{z['page']}頁）")
            elif side == "IN" and re.search("党員?費|負担金|分担金", w := (x["what"] or "") + (x["note"] or "") + x["sec"].split("区分")[-1]): add(a, b, o, i, "確認できない", "党費・負担金。受けた側は、党費や会費として合計だけを書いている可能性")
            elif side == "IN" and x["amount"] <= 200000 and re.search("会費|券|セミナー|パーティ|フォーラム|祝賀|懇親|総会|大会|集い|参加|新年|忘年|勉強会|研修", w): add(a, b, o, i, "確認できない", "会費・参加費。20万円以下のパーティー券などは、受けた側に名前を書かなくてよい")
            elif side == "IN" and x["amount"] <= 50000 and "支部" not in b and "連合会" not in b: add(a, b, o, i, "確認できない", "年5万円以下の寄附は、受けた側に名前を書かなくてよい")
            elif side == "IN" and x["amount"] < 100000 and re.search("家賃|共益費|賃料|賃借|電気|光熱|水道|ガス代|電話|事務所.*負担|按分", w): add(a, b, o, i, "確認できない", "事務所費などの分担。10万円未満なら、受けた側は「その他の収入」に合計だけを書ける")
            elif side == "OUT" and x["amount"] < 50000 and not (x["kind"] == "kofu_in" and any(z["kind"] == "kofu_out" and z["amount"] < 50000 and yr[z["rid"]] == y0 for z in byrep[(a, "OUT")])): add(a, b, o, i, "確認できない", "少額のため、払った側は内訳を書いていない可能性")
            else: add(a, b, o, i, "合わない", "受けた側に無い" if side == "IN" else "払った側に無い" + ("。5万円未満なので、払った側は、ほかの支出とまとめて合計だけを書いた可能性がある" if x["amount"] < 50000 else ""))
    # 残ったもの同士: 同じ相手・同じ日で金額だけちがう／同じ日・同じ額で相手の書き方だけちがう
    rest = [r for r in res if r[9] == "合わない" or r[10].startswith("少額のため")]; O = [r for r in rest if r[3]]; I = [r for r in rest if r[4]]; gone = set()
    for how in (0, 1):
        for o in O:
            if id(o) in gone or not o[5]: continue
            for i in I:
                if id(i) in gone or i[6] != o[5]: continue
                if how == 0 and o[:2] == i[:2] and abs(o[7] - i[8]) <= max(o[7], i[8]) * .5: st, no = "金額がちがう", f"{abs(o[7] - i[8]):,}円ちがい"
                elif how == 1 and o[7] == i[8] and o[1] == i[1]: st, no = "名前がちがう（候補）", f"受けた側の帳簿では、相手が「{i[0]}」"
                elif how == 1 and o[7] == i[8] and o[0] == i[0]: st, no = "名前がちがう（候補）", f"払った側の帳簿では、相手が「{o[1]}」"
                else: continue
                gone |= {id(o), id(i)}; res.append((*(o[:2] if how == 0 or o[0] != i[0] else i[:2]), o[2], o[3], i[4], o[5], i[6], o[7], i[8], st, no)); break
    res = [r for r in res if id(r) not in gone]
    sd = dict(q("SELECT key,reason FROM settled"))  # 原本で確かめて説明がついたもの
    res = [(*r[:9], "説明がついた", f"{sd.get(r[3]) or sd.get(r[4])}（機械の判定: {r[9]}）") if (r[3] in sd or r[4] in sd) and r[9] not in ("一致", "日付だけずれ") else r for r in res]
    db.executemany("INSERT INTO links(a,b,year,out_key,in_key,out_date,in_date,out_amount,in_amount,status,note) VALUES(?,?,?,?,?,?,?,?,?,?,?)", res)
    db.executemany("INSERT OR IGNORE INTO name_rules(ledger,raw,name,type,evidence) VALUES(?,?,?,?,?)", LEARN); db.commit()
    print("報告書", len(F), "団体", len(names), "明細", len(E), "名寄せの記録", q("select type,status,count(*),sum(n) from variants group by 1,2"))
    for r in q("select status,count(*),sum(coalesce(out_amount,in_amount)) from links group by 1 order by 2 desc"): print(r)
if __name__ == "__main__":
    main()
    if LEARN: print("覚えた読み違い", len(LEARN)); main()
