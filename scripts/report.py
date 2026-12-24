# 突き合わせの結果を data/結果/ に書き出す: python3 report.py HOME
import sys, os, csv, json, sqlite3, shutil
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cv2, numpy as np
import pdfimg
GOOD = ("一致", "日付だけずれ"); REST = GOOD + ("確認できない", "説明がついた")  # 要確認に出さないもの

def image(con, home, rid, page, box=None, crop=False):
    """頁の画像。box（傾きを直した200dpiの座標）があれば赤い枠を付ける"""
    f = con.execute("SELECT pdf_path FROM report_corrections WHERE report_id=?" if rid.endswith("c") else "SELECT pdf_path FROM reports WHERE report_id=?", (rid.rstrip("c"),)).fetchone()
    g = pdfimg.render(os.path.join(home, f[0]), page, 200); H, W = g.shape; sk = (con.execute("SELECT skew FROM pages WHERE rid=? AND page=?", (rid, page)).fetchone() or [0])[0]
    if sk: g = cv2.warpAffine(g, cv2.getRotationMatrix2D((W / 2, H / 2), sk, 1), (W, H), flags=cv2.INTER_LINEAR, borderValue=255)
    im = cv2.cvtColor(g, cv2.COLOR_GRAY2BGR)
    if box:
        x0, y0, x1, y1 = map(int, box.split(",")); cv2.rectangle(im, (x0, y0), (x1, y1), (0, 0, 230), 3)
        if crop: h = y1 - y0; im = im[max(0, y0 - 3 * h):y1 + 3 * h, max(0, x0 - 20):x1 + 20]
    return im
def save(f, im): open(f, "wb").write(cv2.imencode(".png", im)[1].tobytes())  # 日本語のパスでも書けるように

def main(home):
    con = sqlite3.connect(os.path.join(home, "akane.db")); q = lambda s, *a: con.execute(s, a).fetchall(); out = os.path.join(home, "結果"); crop = os.path.join(out, "切り抜き")
    shutil.rmtree(crop, ignore_errors=True); os.makedirs(crop)
    def w(name, head, rows):
        with open(os.path.join(out, name), "w", newline="", encoding="utf-8-sig") as f: x = csv.writer(f); x.writerow(head); x.writerows(rows)
        return len(rows)
    url = {str(i): u for i, u in q("SELECT report_id,source_url FROM reports")}; url.update({f"{i}c": u for i, u in q("SELECT report_id,url FROM report_corrections")})
    src = lambda k: (lambda r, p, _: f"報告書{r} {p}頁 {url.get(r, '')}#page={p}")(*k.split(":")) if k else ""
    bad = {(r, p) for r, p, c in q("SELECT rid,page,check_ FROM pages") if c and not c.startswith("一致") and c != "章の合計と一致"}; fixed = set(); flag = dict(q("SELECT key,flag FROM entries")); bb = dict(q("SELECT key,bbox FROM entries"))
    for r, p in list(bad):  # 直したあとの明細で、もう一度、頁の計と照らす
        s, n = q("SELECT COALESCE(sum(amount),0),sum(corrected) FROM entries_final WHERE rid=? AND page=?", r, p)[0]; st, oth, tot = q("SELECT stated,COALESCE(other,0),total FROM pages WHERE rid=? AND page=?", r, p)[0]
        add = q("SELECT count(*) FROM manual_entries WHERE key LIKE ?", f"{r}:{p}:%")[0][0]; dele = q("SELECT count(*) FROM corrections WHERE key LIKE ? AND field='delete' AND revoked_at IS NULL", f"{r}:{p}:%")[0][0]
        if (n or add or dele) and s and (s in (st, tot) or oth and s + oth in (st, tot)) or q("SELECT 1 FROM checked_pages WHERE rid=? AND page=?", r, p): bad.discard((r, p)); fixed.add((r, p))
    flag = {k: "／".join(w for w in (f or "").split("／") if w and not (tuple([k.split(":")[0], int(k.split(":")[1])]) in fixed and w.startswith("頁の小計"))) for k, f in flag.items()}
    L = q("SELECT id,a,b,year,out_date,out_amount,in_date,in_amount,status,note,out_key,in_key FROM links ORDER BY status,COALESCE(out_amount,in_amount) DESC"); rows = []
    for r in L:
        warn = [("出した側" if k == r[10] else "受けた側") + "の読み取りに不安あり" for k in r[10:12] if k and ((k.split(":")[0], int(k.split(":")[1])) in bad or flag.get(k))]
        pic = []
        if r[8] not in REST:
            for k in r[10:12]:
                if k and bb.get(k): f = f"{r[0]}_{k.replace(':', '-')}.png"; save(os.path.join(crop, f), image(con, home, k.split(":")[0], int(k.split(":")[1]), bb[k], True)); pic.append(f)
        rows.append((r[0], r[8], *r[1:8], r[9], "／".join(warn), r[10], src(r[10]), r[11], src(r[11]), " ".join(pic)))
    head = "番号 判定 出した側 受けた側 年 出した日 出した額 受けた日 受けた額 注記 読み取りの注意 出した側の行 出した側の原本 受けた側の行 受けた側の原本 切り抜き".split()
    w("突き合わせ.csv", head, rows); chk = [r for r in rows if r[1] not in REST]; w("要確認.csv", head, chk)
    loaded = {n for n, in q("SELECT DISTINCT name FROM filers")}; nx = {}
    for _, a, b, y, od, oa, idt, ia, st, note, *_k in L:
        if st != "確認できない" or not note.startswith("相手の"): continue
        n = b if oa is not None else a; z = nx.setdefault((n, y), [0, 0, "この年だけ未読" if n in loaded else ""]); z[0] += 1; z[1] += oa or ia or 0
    w("次に読む候補.csv", ["団体名", "年", "出てくる回数", "金額の計", "メモ"], [(*k, *v) for k, v in sorted(nx.items(), key=lambda x: (-x[1][0], -x[1][1]))])
    nm = dict((r, n) for r, n in q("SELECT rid,name FROM filers"))
    c1 = w("読み取りの検算.csv", ["報告書", "団体", "頁", "結果", "読んだ計", "頁に書かれた計"], [(r, nm.get(r), p, c, s, t) for r, p, c, s, t in q("SELECT rid,page,check_,sum,stated FROM pages WHERE check_<>'' ORDER BY rid,page") if (r, p) in bad])
    w("収支の総括.csv", ["報告書", "団体", "年", "頁", "収入総額", "前年からの繰越", "本年の収入", "支出総額", "翌年への繰越", "足し算の確かめ"], [(r, nm.get(r), *z) for r, *z in q("SELECT rid,year,page,total_in,prev,income,total_out,next,check_ FROM summary ORDER BY report_id")])
    w("名寄せ.csv", ["帳簿", "読んだ文字", "取り込んだ名前", "種類", "確かさ", "件数", "例の行", "根拠"], q("SELECT ledger,raw,name,type,status,n,example_key,evidence FROM variants WHERE type<>'同じ' AND (name IN(SELECT a FROM links) OR name IN(SELECT b FROM links)) ORDER BY status DESC,n DESC"))
    w("訂正の記録.csv", ["種類", "行・頁", "項目", "元の読み", "直した値", "理由", "だれが", "いつ", "取り消し"], q("SELECT '訂正',key,field,old,value,reason,who,at,revoked_at FROM corrections UNION ALL SELECT '足した行',key,'','',COALESCE(date,'')||' '||amount||' '||name,reason,'',at,'' FROM manual_entries UNION ALL SELECT '数えない頁',rid||':'||page,'','','',reason,'','','' FROM void_pages UNION ALL SELECT '読み替え',ledger,'name',raw,name,evidence,status,at,'' FROM name_rules UNION ALL SELECT '外した報告書',report_id,'','','',reason,'',at,'' FROM dropped UNION ALL SELECT '改称',old,'name',old,new,evidence,'',at,'' FROM renames UNION ALL SELECT '説明がついた',key,'','','',reason,'',at,'' FROM settled"))
    cnt = {s: {"件数": n, "金額": a} for s, n, a in q("SELECT status,count(*),sum(COALESCE(out_amount,in_amount)) FROM links GROUP BY 1")}
    P = q("SELECT count(*),sum(check_ LIKE '一致%' OR check_='章の合計と一致'),sum(check_<>'') FROM pages")[0]
    o = {"読んだ報告書": [f"{r}: {n} {y}年" for r, n, y in q("SELECT rid,name,year FROM filers WHERE used=1 ORDER BY report_id")], "頁数": P[0], "小計の検算": f"{(P[2] or 0) - len(bad)}頁が一致 / 検算できる{P[2] or 0}頁" + (f"（うち{len(fixed)}頁は、直したあと、または目で見て一致）" if fixed else ""), "判定": cnt}
    json.dump(o, open(os.path.join(out, "概要.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    same = {}  # 同じ年で、総括の金額も頁数も同じ報告書 → 党の新旧の名前などで、二重に公開されているもの
    for r, n, *z in q("SELECT f.rid,f.name,f.year,s.prev,s.income,s.total_out,(SELECT count(*) FROM pages p WHERE p.rid=f.rid) FROM filers f JOIN summary s USING(rid) WHERE f.used AND s.income+s.total_out>0"): same.setdefault(tuple(z), []).append((r, n))
    for k, v in same.items():
        if len(v) > 1: print(f"★{k[0]}年の" + "と".join(f"報告書{r}（{n}）" for r, n in v) + "は、総括の金額と頁数が同じです。同じ報告書が二重に公開されているなら、原本を見て、片方を drop してください")
    for r, ps in q("SELECT rid,group_concat(page,'・') FROM pages WHERE form_no='2' AND kind='sum' GROUP BY rid HAVING count(*)>1"): print(f"★報告書{r}（{nm.get(r)}）は「収支の総括」が{ps}頁にあります。差し替え前の頁が一緒に綴じられていると、同じ取引を二重に数えます。原本を見て、古いほうの頁を void してください")
    print(json.dumps(o, ensure_ascii=False, indent=1)); print(f"要確認 {len(chk)}件（うち読み取りに不安あり {sum(1 for r in chk if r[10])}件）、検算の合わない頁 {c1}。結果は {out}")
if __name__ == "__main__": main(sys.argv[1])
