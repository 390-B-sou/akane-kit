# 結果を、1つのHTML（総括・突き合わせの結果・明細）にまとめる: python3 matome.py HOME [起点の団体名]
# 数字はすべて akane.db から入れる。文章は data/結果/まとめ文.md（あれば）から入れる。一般の個人の名前は入れない。
import sys, os, re, json, base64, sqlite3, datetime
from collections import defaultdict
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import cv2
import report, lines
from link import POL
REL = re.compile(r"宗教法人|神社|寺院|教会|教団|大社|^.{2,8}山.{1,3}寺$|稲荷|神宮|八幡宮|天満宮|本願寺")
FOR = re.compile(r"^[A-Za-z .,&'\-]{4,}$|大使館|領事館|(Ltd|LLC|Inc|GmbH|Limited)\.?$|共和国|連邦")
KIND = {"kifu_in": "寄附の内訳", "kofu_in": "交付金の収入", "kofu_out": "交付金の支出", "katsudo_out": "政治活動費の内訳", "keijo_out": "経常経費の内訳", "loan_in": "借入金", "party_in": "パーティーの収入", "jigyo_in": "事業の収入", "sonota_in": "その他の収入"}
MAXPIC = 120  # 切り抜きの上限（ファイルを重くしないため、確認の要るものから入れる）

def texts(f):
    """まとめ文.md を「## 見出し」ごとに分ける。見出しが 3:12:5 の形なら、その行の取引に付ける説明"""
    T = defaultdict(list); h = None
    if os.path.exists(f):
        for l in open(f, encoding="utf-8-sig"):
            if m := re.match(r"##\s*(.+?)\s*$", l): h = m[1]
            elif h and l.strip(): T[h].append(l.strip())
    return dict(T)
def party(n): return bool(re.search("党", n)) and not re.search("後援会|の会$", n)
def person(sec): return "個人" in sec.split("区分")[-1] and not re.search("法人|政治団体", sec.split("区分")[-1])

def main(home, base=""):
    con = sqlite3.connect(os.path.join(home, "akane.db")); q = lambda s, *a: con.execute(s, a).fetchall(); out = os.path.join(home, "結果")
    F = q("SELECT rid,report_id,year,name FROM filers WHERE used ORDER BY report_id"); names = list(dict.fromkeys(r[3] for r in F))
    if not F: print("読んだ報告書がありません。先に run を"); sys.exit(1)
    if base and base not in names: print("起点の団体の報告書がありません。読んだ団体:", "、".join(names)); sys.exit(1)
    base = base or names[0]; src = {str(i): (u, p, None) for i, u, p in q("SELECT report_id,source_url,pages FROM reports")}
    for i, u, at in q("SELECT report_id,url,corrected_at FROM report_corrections"): src[f"{i}c"] = (u, q("SELECT count(*) FROM pages WHERE rid=?", f"{i}c")[0][0], at)
    web = lambda u: u if str(u).startswith("http") else ""
    S = {r[0]: r[1:] for r in q("SELECT rid,prev,income,total_out,next,check_ FROM summary")}
    orgs = {n: {} for n in names}
    for rid, _, y, n in F:  # 分冊は、総括のある冊の数字を使う
        o = orgs[n].setdefault(str(y), {"sum": None, "src": []}); u, p, at = src[rid]; o["src"].append([web(u), p, at])
        if rid in S and not (S[rid][4] != "一致" and max(v or 0 for v in S[rid][:4]) < 1000) and (not o["sum"] or (S[rid][1] or 0) > (o["sum"][1] or 0)): o["sum"] = list(S[rid])
    E = {r[0]: r[1:] for r in q("SELECT key,kind,name,what,bbox,section FROM entries_final")}; bad = {(r, p) for r, p, c in q("SELECT rid,page,check_ FROM pages") if c and not c.startswith("一致") and c != "章の合計と一致"}
    done = {(r, p) for r, p in q("SELECT rid,page FROM checked_pages")}
    L = []; need = []; at_ = lines.locate(con, home, {k for r in q("SELECT out_key,in_key FROM links") for k in r if k})
    for a, b, y, ok, ik, od, idt, oa, ia, st, note in q("SELECT a,b,year,out_key,in_key,out_date,in_date,out_amount,in_amount,status,note FROM links ORDER BY COALESCE(out_amount,in_amount) DESC"):
        side = []
        for k in (ok, ik):
            if not k: side.append(None); continue
            kd, nm, wh, bb, _ = E[k]; org = bool(POL.search(nm or "")); r, p, _ = k.split(":"); side.append([k, int(p), KIND.get(kd, ""), (wh or "") if org else "", web(src[r][0]), at_.get(k)])
            if org and bb: need.append(((st in ("一致", "確認できない")), -(oa or ia or 0), k))
        if m := re.match(r"相手の帳簿での名前: (.*?)（(\d+)頁）$", note or ""):
            if not POL.search(m[1]): note = f"相手の帳簿では、相手が政治団体でない名前になっている（{m[2]}頁）"
        L.append([a, b, y, *side, od, idt, oa, ia, st, note or ""])
    pics = {}
    for _, _, k in sorted(need)[:MAXPIC]:
        r, p, _ = k.split(":"); x0, y0, x1, y1 = map(int, E[k][3].split(",")); im = report.image(con, home, r, int(p))[max(0, y0 - 2):y1 + 2, max(0, x0 - 4):x1 + 4]
        if im.size:
            if im.shape[1] > 1000: im = cv2.resize(im, (1000, max(1, im.shape[0] * 1000 // im.shape[1])), interpolation=cv2.INTER_AREA)
            pics[k] = "data:image/jpeg;base64," + base64.b64encode(cv2.imencode(".jpg", cv2.cvtColor(im, cv2.COLOR_BGR2GRAY), [cv2.IMWRITE_JPEG_QUALITY, 55])[1].tobytes()).decode()
    # 要確認: 名前と金額だけで分かる範囲。個人の名前は出さず、頁だけを示す
    C = []; fn = {r[0]: (r[3], r[2]) for r in F}; ind = defaultdict(lambda: defaultdict(lambda: [0, set()]))
    for k, rid, page, kd, d, am, nm, sec, flag in q("SELECT key,rid,page,kind,date,amount,name,section,flag FROM entries_final WHERE dir='IN' AND kind IN('kifu_in','party_in') AND name<>''"):
        if rid not in fn or not am: continue
        n, y = fn[rid]; u = web(src[rid][0])
        if person(sec or ""):
            if (rid, page) not in bad or (rid, page) in done: z = ind[y, re.sub(r"\s", "", nm)][n]; z[0] += am; z[1].add((page, u))
            continue
        if REL.search(nm): C.append(["宗教法人", n, y, d, nm, am, [[page, u]], ""])
        if FOR.search(nm) and not flag: C.append(["海外の団体", n, y, d, nm, am, [[page, u]], ""])
    no = 0
    for (y, nm), v in sorted(ind.items(), key=lambda x: (x[0][0], -sum(z[0] for z in x[1].values()))):
        par = sum(z[0] for n, z in v.items() if party(n)); oth = sum(z[0] for n, z in v.items() if not party(n)); hit = []
        for n, (a, ps) in v.items():
            t = f"政党への寄附の合計 {par:,}円（上限は年2,000万円）" if party(n) and par > 20_000_000 else f"政党以外への寄附の合計 {oth:,}円（上限は年1,000万円）" if not party(n) and oth > 10_000_000 else "1つの政治団体への寄附が年150万円を超える。本人が代表の資金管理団体への自己資金は、この上限の対象外" if not party(n) and a > 1_500_000 else ""
            if t: hit.append((n, a, ps, t))
        if hit: no += 1
        for n, a, ps, t in hit: C.append(["限度額を超える個人", n, y, "", f"個人{no}", a, sorted(map(list, ps)), t])
    T = texts(os.path.join(out, "まとめ文.md")); keys = {k for l in L for k in (l[3] and l[3][0], l[4] and l[4][0]) if k}
    for h in T:
        if re.fullmatch(r"\w+:\d+:\d+", h) and h not in keys: print(f"★まとめ文.md の「## {h}」に当たる取引がありません")
        elif not re.fullmatch(r"\w+:\d+:\d+", h) and h not in ("結論", "まだ分からないこと", "調べた範囲"): print(f"★まとめ文.md の「## {h}」は、使わない見出しです（使えるのは 結論／調べた範囲／まだ分からないこと／行の番号）")
    fx = q("SELECT count(*) FROM corrections WHERE revoked_at IS NULL")[0][0]; pg = q("SELECT count(*) FROM pages WHERE rid IN (SELECT rid FROM filers WHERE used)")[0][0]
    left = [r for r in q("SELECT rid,page FROM pages WHERE rid IN (SELECT rid FROM filers WHERE used)") if r in bad and r not in done]
    D = {"base": base, "orgs": orgs, "links": L, "pics": pics, "checks": C, "text": T, "books": len(F), "pages": pg, "fixes": fx, "left": len(left), "at": datetime.date.today().isoformat()}
    h = open(os.path.join(HERE, "matome.html"), encoding="utf-8").read().replace("/*DATA*/", json.dumps(D, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c"))
    f = os.path.join(out, "まとめ.html"); open(f, "w", encoding="utf-8").write(h)
    print(f"{f}（{len(h.encode()) // 1024}KB・切り抜き{len(pics)}枚）" + ("" if T.get("結論") else "\n結論の文がまだありません。data/結果/まとめ文.md を書いて、もう一度 matome を動かしてください"))
if __name__ == "__main__": main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "")
