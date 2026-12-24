# 収支報告書を集めて、出した側と受け取った側の帳簿を突き合わせる道具の入口。使い方は README.md
#   python kit.py <命令> ...      （命令の一覧は python kit.py -h）
# データは data/ にたまる（環境変数 KIT_HOME で変えられる）。原本PDFは消さない・書き換えない。
import sys, os, re, csv, json, time, sqlite3, hashlib, html, argparse, subprocess, unicodedata, urllib.parse, urllib.request
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE); ROOT = os.path.dirname(HERE)
HOME = os.path.abspath(os.environ.get("KIT_HOME", os.path.join(ROOT, "data"))); DB = os.path.join(HOME, "akane.db"); READ = os.path.join(HOME, "読み取り")
UA = {"User-Agent": "akane-kit/1.0 (political funds cross-check; low rate)"}
WAIT = max(5, int(os.environ.get("KIT_WAIT", "10")))  # 公的なサイトに負担をかけないための間隔（秒）
SCHEMA = """
CREATE TABLE IF NOT EXISTS organizations(org_id INTEGER PRIMARY KEY, canonical_name TEXT UNIQUE NOT NULL, note TEXT);
CREATE TABLE IF NOT EXISTS reports(report_id INTEGER PRIMARY KEY, org_id INTEGER REFERENCES organizations, year INTEGER, source_url TEXT UNIQUE, pdf_path TEXT, sha256 TEXT, pages INTEGER, fetched_at TEXT);
CREATE TABLE IF NOT EXISTS report_corrections(report_id INT PRIMARY KEY, corrected_at TEXT, url TEXT, pdf_path TEXT, note TEXT, sha256 TEXT, fetched_at TEXT);
CREATE TABLE IF NOT EXISTS corrections(id INTEGER PRIMARY KEY, key TEXT NOT NULL, field TEXT NOT NULL, old TEXT, value TEXT, reason TEXT, who TEXT, at TEXT DEFAULT CURRENT_TIMESTAMP, revoked_at TEXT);
CREATE TABLE IF NOT EXISTS name_rules(ledger TEXT DEFAULT '', raw TEXT, name TEXT, type TEXT, evidence TEXT, status TEXT DEFAULT '推定', at TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(ledger,raw));
CREATE TABLE IF NOT EXISTS checked_pages(rid TEXT, page INT, note TEXT, at TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(rid,page));
CREATE TABLE IF NOT EXISTS void_pages(rid TEXT, page INT, reason TEXT, PRIMARY KEY(rid,page));
CREATE TABLE IF NOT EXISTS manual_entries(key TEXT PRIMARY KEY, date TEXT, amount INT, name TEXT, addr TEXT, what TEXT, note TEXT, reason TEXT, at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS dropped(report_id INTEGER PRIMARY KEY, reason TEXT, at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS renames(old TEXT PRIMARY KEY, new TEXT, evidence TEXT, at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS settled(key TEXT PRIMARY KEY, reason TEXT, at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS manual_summary(rid TEXT PRIMARY KEY, prev INT, income INT, total_out INT, reason TEXT, at TEXT DEFAULT CURRENT_TIMESTAMP);
"""
def db():
    os.makedirs(os.path.join(HOME, "pdfs"), exist_ok=True); con = sqlite3.connect(DB, timeout=60); con.executescript(SCHEMA); return con
def norm(s): return re.sub(r"\s", "", unicodedata.normalize("NFKC", s or ""))
def die(m): print(m); sys.exit(1)
def get(url):
    time.sleep(WAIT)
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=120) as r: return r.read()
    except Exception as e:
        die(f"取れませんでした: {url}\n  理由: {e}\n  通信が許されていないAIの場合は、人がブラウザでPDFを保存して渡し、`kit.py add` で登録してください（README「通信できないとき」）。")

def manifest():
    f = os.path.join(ROOT, "sources", "原本一覧.csv")
    return list(csv.DictReader(open(f, encoding="utf-8-sig"))) if os.path.exists(f) else []
def check_hash(url, sha):
    """配布元が読んだときの原本と、同じ中身かを照らす"""
    m = [r for r in manifest() if r["入手先URL"] == url]
    if m: print("  原本一覧と照合:", "同じ中身です" if m[0]["sha256"] == sha else f"★ちがう中身です。元のファイルが差し替わった可能性があります（一覧 {m[0]['sha256'][:12]}… / 今回 {sha[:12]}…）")
    elif any(r["sha256"] == sha for r in manifest()): print("  原本一覧と照合: 同じ中身です")
    else: print("  原本一覧と照合: 一覧にない原本です（問題ありません。ハッシュ値は記録しました）")

def save(data, name, year, tag=""):
    import pdfimg
    if data[:5] != b"%PDF-": die("PDFではありません（エラーの頁などが返ってきています）")
    sha = hashlib.sha256(data).hexdigest(); rel = os.path.join("pdfs", f"{sha[:12]}_{re.sub(r'[^0-9A-Za-z一-龥ぁ-んァ-ヶー々]', '', name)}_{year}{tag}.pdf"); dst = os.path.join(HOME, rel)
    if not os.path.exists(dst): open(dst, "wb").write(data)
    return sha, rel, pdfimg.count(dst)
def register(con, data, name, year, url):
    name = unicodedata.normalize("NFKC", name).strip(); old = con.execute("SELECT report_id FROM reports WHERE source_url=? OR sha256=?", (url, hashlib.sha256(data).hexdigest())).fetchone()
    if old: print(f"登録済み: 報告書{old[0]}"); return old[0]
    sha, rel, n = save(data, name, year)
    con.execute("INSERT OR IGNORE INTO organizations(canonical_name) VALUES(?)", (name,)); oid = con.execute("SELECT org_id FROM organizations WHERE canonical_name=?", (name,)).fetchone()[0]
    rid = con.execute("INSERT INTO reports(org_id,year,source_url,pdf_path,sha256,pages,fetched_at) VALUES(?,?,?,?,?,?,datetime('now'))", (oid, year, url, rel, sha, n)).lastrowid
    con.commit(); print(f"報告書{rid}: {name} {year}年 {n}頁"); check_hash(url, sha); return rid

def search(name, year=None, most=10, by="dantai"):
    """[{name, urls（分冊なら全冊）, pref 選管, kind 区分, rep 代表者, year 年}]。結果が何頁もあるときは続きも見る。by="name" なら代表者・候補者の人名で探す"""
    out = []; tx = lambda x: html.unescape(re.sub(r"<[^>]+>", "", x)).strip()
    for n in range(1, most + 1):
        h = get("https://search.openpolitics.or.jp/reports?" + urllib.parse.urlencode({by: name, **({"year": year} if year else {}), **({"page": n} if n > 1 else {})})).decode("utf-8", "replace")
        for it in h.split('class="resource-item"')[1:]:
            m = re.search(r'href="(https://pdf\.openpolitics\.or\.jp/[^"]+)"[^>]*>([^<]+)<', it)
            if not m: continue
            tag = [tx(x) for x in re.findall(r"<li[^>]*>(.*?)</li>", it.split("<dl")[0], re.S)]; k = next((i for i, x in enumerate(tag) if re.fullmatch(r"\d{4}年分", x)), 0); rep = re.search(r"代表者</dt><dd[^>]*>(.*?)</dd>", it, re.S)
            out.append({"name": tx(m[2]).replace("（PDF）", "").strip(), "urls": list(dict.fromkeys(re.findall(r'href="(https://pdf\.openpolitics\.or\.jp/[^"]+)"', it))), "year": int(tag[k][:4]) if tag and tag[k][:4].isdigit() else year, "pref": tag[k + 1] if len(tag) > k + 1 else "", "kind": tag[k + 2] if len(tag) > k + 2 else "", "rep": tx(rep[1]) if rep else ""})
        t = re.search(r"(\d+)\s*/\s*(\d+)</span>", h)
        if 'rel="next"' not in h: break
        print(f"  検索結果 {n}頁目" + (f"/全{t[2]}頁" if t else ""), flush=True)
    else: print(f"★検索結果が多いので、{most}頁目で止めました。名前をくわしくして探し直してください")
    if not out and "openpolitics" in h and "検索結果" not in h: print("★検索の頁の形が変わった可能性があります。ブラウザで探して add で登録してください")
    return out
def show(i, r): print(f"  {i}. {r['name']}（{r['pref']}・{r['kind']}・代表者 {r['rep']}）" + (f" 全{len(r['urls'])}冊" if len(r["urls"]) > 1 else "") + f" {r['urls'][0]}")
def c_search(a):
    r = search(a.name, a.year); print(len(r), "件"); [show(i, x) for i, x in enumerate(r, 1)]
def c_person(a):
    r = [x for x in search(a.name, a.year, 30, "name")]; f = os.path.join(HOME, f"検索_{re.sub(r'[^0-9A-Za-z一-龥ぁ-んァ-ヶー々]', '', a.name)}.csv"); db().close()
    with open(f, "w", newline="", encoding="utf-8-sig") as w:
        c = csv.writer(w); c.writerow(["団体名", "年", "選管", "区分", "代表者", "冊", "入手先URL"])
        for x in r: [c.writerow([x["name"], x["year"], x["pref"], x["kind"], x["rep"], f"{i}/{len(x['urls'])}", u]) for i, u in enumerate(x["urls"], 1)]
    names = {}
    for x in r: names.setdefault((norm(x["name"]), x["pref"], x["rep"]), []).append(x["year"])
    print(len(r), "件"); [print(f"  {n}（{p}・代表者 {d}） {'・'.join(map(str, sorted(y)))}年") for (n, p, d), y in names.items()]
    print(f"一覧: {f}\n同姓同名の別人が混じることがあります。要らない行を消してから、kit.py getall で全部取れます。")
def c_getall(a):
    con = db(); R = list(csv.DictReader(open(a.csv, encoding="utf-8-sig"))); todo = [r for r in R if not con.execute("SELECT 1 FROM reports WHERE source_url=?", (r["入手先URL"],)).fetchone()]
    print(f"{len(R)}冊のうち、これから取るのは{len(todo)}冊（{len(todo) * (WAIT + 2) // 60 + 1}分ほど。途中で止めても、もう一度動かせば続きから）", flush=True)
    for r in todo: register(con, get(r["入手先URL"]), r["団体名"], int(r["年"]), r["入手先URL"]); sys.stdout.flush()
    n = con.execute("SELECT count(*),sum(pages) FROM reports").fetchone(); print(f"登録ずみ 全{n[0]}冊・{n[1]}頁")
def c_fetch(a):
    con = db(); r = search(a.name, a.year); hit = [x for x in r if norm(x["name"]) == norm(a.name)]
    if not hit:
        print(f"「{a.name}」{a.year}年と、名前がぴったり合う報告書がありません。" + ("似た候補:" if r else "似た候補もありません（未公開か、名前がちがう可能性。名前の一部で search してください）")); [show(i, x) for i, x in enumerate(r[:20], 1)]
        die("候補の中に同じ団体があれば、その名前で fetch してください。" if r else "")
    if len(hit) > 1 and not a.pick:
        print("★同じ名前の報告書が複数あります。同名の別団体や、出し直した版のことがあります:"); [show(i, x) for i, x in enumerate(hit, 1)]
        die("どれかを決めて --pick 番号 を付けてください。別団体も登録するときは --as \"名前（県名）\" で区別してください。")
    h = hit[(a.pick or 1) - 1]
    if len(h["urls"]) > 1: print(f"  {len(h['urls'])}冊に分かれているので、全冊を取ります")
    for u in h["urls"]:
        if o := con.execute("SELECT report_id FROM reports WHERE source_url=?", (u,)).fetchone(): print(f"登録済み: 報告書{o[0]}"); continue
        register(con, get(u), a.as_ or h["name"], a.year, u)
def read_src(p): return get(p) if p.startswith("http") else open(p, "rb").read()
def c_add(a): register(db(), read_src(a.pdf), a.name, a.year, a.url or (a.pdf if a.pdf.startswith("http") else "手元のファイル:" + os.path.basename(a.pdf)))
def c_revise(a):
    con = db(); r = con.execute("SELECT canonical_name,year FROM reports JOIN organizations USING(org_id) WHERE report_id=?", (a.report,)).fetchone() or die("その番号の報告書がありません")
    sha, rel, n = save(read_src(a.pdf), r[0], r[1], "_訂正版")
    if (o := con.execute("SELECT sha256 FROM report_corrections WHERE report_id=?", (a.report,)).fetchone()) and o[0] != sha and os.path.exists(f := os.path.join(READ, f"{a.report}c.jsonl")): os.replace(f, f + f".{o[0][:8]}.old")
    con.execute("INSERT OR REPLACE INTO report_corrections VALUES(?,?,?,?,?,?,datetime('now'))", (a.report, a.date, a.url or a.pdf, rel, a.note, sha)); con.commit()
    print(f"報告書{a.report}の訂正版を登録しました（{n}頁）。次の run から、突き合わせには訂正版を使います。元の版も残ります。"); check_hash(a.url or a.pdf, sha)
def c_list(a):
    for r in db().execute("SELECT report_id,canonical_name,year,pages,sha256,source_url,(SELECT corrected_at FROM report_corrections c WHERE c.report_id=r.report_id) FROM reports r JOIN organizations USING(org_id) ORDER BY 1"): print(f"報告書{r[0]} {r[1]} {r[2]}年 {r[3]}頁 {r[4][:12]} {r[5]}" + (f" 訂正版あり（{r[6]}）" if r[6] else ""))
def c_verify(a):
    con = db(); bad = 0
    for i, p, s in con.execute("SELECT report_id,pdf_path,sha256 FROM reports UNION ALL SELECT report_id||'c',pdf_path,sha256 FROM report_corrections").fetchall():
        f = os.path.join(HOME, p); ok = os.path.exists(f) and hashlib.sha256(open(f, "rb").read()).hexdigest() == s; bad += not ok
        if not ok: print("★登録したときと中身がちがう、または無い:", i, p)
    print("確かめ終わり。問題", bad, "件")

def sh(*x):
    r = subprocess.run([sys.executable, os.path.join(HERE, x[0]), *x[1:]], env={**os.environ, "PYTHONUTF8": "1", "OMP_NUM_THREADS": "1"})
    if r.returncode: die(f"{x[0]} が途中で止まりました（終了コード {r.returncode}" + ("。外から止められたか、メモリ不足" if r.returncode < 0 or r.returncode == 137 else "") + "）。読み終えた分は残っているので、もう一度 run で続きから動きます")
def c_run(a):
    con = db()
    if not con.execute("SELECT 1 FROM reports").fetchone(): die("報告書がまだありません。先に fetch か add を。")
    con.close(); rr = os.path.join(HOME, "読み直し.jsonl"); dn = os.path.join(HOME, "読み直し済み.json"); t = time.time()
    sh("read_pages.py", HOME, READ)
    p = subprocess.run([sys.executable, os.path.join(HERE, "parse_pages.py"), HOME, READ, rr], capture_output=True, text=True, encoding="utf-8", env={**os.environ, "PYTHONUTF8": "1"})
    if p.returncode: die(p.stderr)
    done = {tuple(x) for x in json.load(open(dn))} if os.path.exists(dn) else set(); con = db()
    now = {(r, n) for r, n in con.execute("SELECT rid,page FROM pages")} - done; con.close()
    if now:  # 小計と合わない頁などを、欄ごとに大きくして読み直す
        json.dump(sorted(now), open(dn + ".new", "w")); os.environ["ONLY"] = dn + ".new"; sh("reread.py", HOME, READ, rr + ".new"); del os.environ["ONLY"]
        with open(rr, "a", encoding="utf-8") as w: w.write(open(rr + ".new", encoding="utf-8").read())
        json.dump(sorted(done | now), open(dn, "w")); os.remove(rr + ".new"); os.remove(dn + ".new")
    log = os.path.join(HOME, "run.log")
    with open(log, "w", encoding="utf-8") as w:
        for x in (["parse_pages.py", HOME, READ, rr], ["summary.py", HOME, READ], ["link.py", HOME] + ([os.path.abspath(a.master)] if a.master else [])):
            r = subprocess.run([sys.executable, os.path.join(HERE, x[0]), *x[1:]], stdout=w, stderr=subprocess.STDOUT, env={**os.environ, "PYTHONUTF8": "1"})
            if r.returncode: die(f"{x[0]} が途中で止まりました。{log} を見てください")
    sh("report.py", HOME); print(f"（{time.time() - t:.0f}秒）")
def c_scan(a):
    """線で消された頁と行の候補"""
    x, s = os.path.join(HOME, "x.json"), os.path.join(HOME, "s.json"); sh("xpages.py", HOME, x); sh("strike.py", HOME, s)
    X = [z for z in json.load(open(x)) if min(z[2:]) > 0]; S = json.load(open(s)); os.remove(x); os.remove(s)
    print("大きな×印の候補の頁（原本を見て、消された頁なら void）:", [f"{r}:{p}" for r, p, *_ in X] or "なし")
    print("二重線の候補の行（原本を見て、消された行なら fix <行> delete）:", [k for k, _ in S] or "なし")

def rebuild(): print("記録しました。`kit.py run` で結果に反映されます。")
def c_fix(a):
    con = db(); r = con.execute("SELECT date,amount,name,addr,occ,what,note FROM entries WHERE key=?", (a.key,)).fetchone() or die("その行がありません（例 3:12:5 ＝ 報告書3・12頁・5行目の欄）")
    F = ("date", "amount", "name", "addr", "occ", "what", "note")
    if a.field == "amount" and not a.value.isdigit(): die("金額は数字だけで")
    if a.field == "date" and not re.fullmatch(r"\d{4}-\d\d-\d\d", a.value): die("日付は 2025-06-10 の形で")
    con.execute("INSERT INTO corrections(key,field,old,value,reason,who) VALUES(?,?,?,?,?,?)", (a.key, a.field, "" if a.field == "delete" else str(r[F.index(a.field)] or ""), a.value, a.reason, a.who)); con.commit(); rebuild()
def c_fixes(a):
    con = db(); n = 0
    for r in csv.DictReader(open(a.csv, encoding="utf-8-sig")):
        x = con.execute("SELECT date,amount,name,addr,occ,what,note FROM entries WHERE key=?", (r["行"],)).fetchone()
        if not x or r["項目"] not in ("date", "amount", "name", "what", "note", "delete") or not r["理由"]: die(f"ここで止めました。1件も記録していません: {dict(r)}")
        if r["項目"] == "amount" and not r["値"].isdigit() or r["項目"] == "date" and not re.fullmatch(r"\d{4}-\d\d-\d\d", r["値"]): die(f"値の形がちがいます。1件も記録していません: {dict(r)}")
        old = "" if r["項目"] == "delete" else str(x[("date", "amount", "name", "addr", "occ", "what", "note").index(r["項目"])] or "")
        con.execute("INSERT INTO corrections(key,field,old,value,reason,who) VALUES(?,?,?,?,?,?)", (r["行"], r["項目"], old, r["値"], r["理由"], a.who)); n += 1
    con.commit(); print(n, "件"); rebuild()
def c_total(a):
    con = db(); con.execute("INSERT OR REPLACE INTO manual_summary(rid,prev,income,total_out,reason) VALUES(?,?,?,?,?)", (a.report, a.prev, a.income, a.out, a.reason)); con.commit(); rebuild()
def c_checked(a):
    con = db(); r, p = a.page.split(":"); con.execute("INSERT OR REPLACE INTO checked_pages(rid,page,note) VALUES(?,?,?)", (r, int(p), a.reason)); con.commit(); rebuild()
def c_unfix(a): con = db(); n = con.execute("UPDATE corrections SET revoked_at=datetime('now') WHERE key=? AND revoked_at IS NULL", (a.key,)).rowcount; con.commit(); print(n, "件を取り消しました"); rebuild()
def c_row(a):
    con = db(); r, p = a.page.split(":"); con.execute("SELECT 1 FROM pages WHERE rid=? AND page=?", (r, p)).fetchone() or die("その頁がありません")
    n = max([79] + [int(k.split(":")[2]) for k, in con.execute("SELECT key FROM manual_entries WHERE key LIKE ?", (a.page + ":%",))]) + 1
    con.execute("INSERT INTO manual_entries(key,date,amount,name,reason) VALUES(?,?,?,?,?)", (f"{a.page}:{n}", a.date, a.amount, a.name, a.reason)); con.commit(); print("足した行:", f"{a.page}:{n}"); rebuild()
def c_rule(a):
    con = db(); con.execute("INSERT OR REPLACE INTO name_rules(ledger,raw,name,type,evidence,status) VALUES(?,?,?,?,?,?)", (a.ledger, a.raw, a.name, "表記の揺れ", a.evidence, "確認済み" if a.confirmed else "推定")); con.commit(); rebuild()
def c_void(a):
    con = db(); r, p = a.page.split(":"); con.execute("INSERT OR REPLACE INTO void_pages VALUES(?,?,?)", (r, int(p), a.reason)); con.commit(); rebuild()
def c_drop(a):
    con = db(); con.execute("SELECT 1 FROM reports WHERE report_id=?", (a.report,)).fetchone() or die("その番号の報告書がありません")
    if a.undo: con.execute("DELETE FROM dropped WHERE report_id=?", (a.report,))
    else: con.execute("INSERT OR REPLACE INTO dropped(report_id,reason) VALUES(?,?)", (a.report, a.reason))
    con.commit(); rebuild()
def c_rename(a): con = db(); con.execute("INSERT OR REPLACE INTO renames(old,new,evidence) VALUES(?,?,?)", (a.old, a.new, a.evidence)) if a.old != a.new else con.execute("DELETE FROM renames WHERE old=?", (a.old,)); con.commit(); rebuild()
def c_settle(a):
    con = db()
    for k in a.key.split(","):
        con.execute("SELECT 1 FROM links WHERE out_key=? OR in_key=?", (k, k)).fetchone() or die(f"突き合わせに {k} の行がありません。1件も記録していません")
        if a.undo: con.execute("DELETE FROM settled WHERE key=?", (k,))
        else: con.execute("INSERT OR REPLACE INTO settled(key,reason) VALUES(?,?)", (k, a.reason))
    con.commit(); rebuild()
def c_page(a):
    import cv2, report
    r, p, *k = a.page.split(":"); f = os.path.join(HOME, "結果", "頁"); os.makedirs(f, exist_ok=True); con = db(); f = os.path.join(f, a.page.replace(":", "-") + ".png")
    box = con.execute("SELECT bbox FROM entries WHERE key=?", (a.page,)).fetchone() if k else None
    report.save(f, report.image(con, HOME, r, int(p), box and box[0])); print(f)
def c_matome(a): sh("matome.py", HOME, *([a.base] if a.base else []))
def c_rows(a):
    con = db(); r, _, p = a.page.partition(":")
    for x in con.execute("SELECT key,kind,date,amount,name,what,flag FROM entries_final WHERE rid=?" + (" AND page=?" if p else "") + " ORDER BY page,row", (r, p) if p else (r,)): print(" | ".join(str(z or "") for z in x))
def c_text(a):
    r, p = a.page.split(":"); t = db().execute("SELECT text FROM pages WHERE rid=? AND page=?", (r, p)).fetchone(); print(t[0] if t else "その頁がありません")
def c_find(a):
    for x in db().execute("SELECT f.key,o.canonical_name,f.dir,f.date,f.amount,f.name,f.what FROM entries_final f JOIN reports USING(report_id) JOIN organizations o USING(org_id) WHERE f.amount=?", (a.amount,)): print(" | ".join(str(z or "") for z in x))

if __name__ == "__main__":
    for s in (sys.stdout, sys.stderr): s.reconfigure(encoding="utf-8")
    P = argparse.ArgumentParser(description="収支報告書の突き合わせ"); S = P.add_subparsers(dest="c", required=True)
    def cmd(n, f, h, *args):
        q = S.add_parser(n, help=h); q.set_defaults(f=f)
        for x in args: q.add_argument(*(x[0] if isinstance(x[0], tuple) else (x[0],)), **x[1])
    PG = ("page", {"help": "報告書の番号:頁（例 3:12）"}); Y = ("year", {"type": int})
    cmd("search", c_search, "政治資金センターで団体名を探す", ("name", {}), ("year", {"type": int, "nargs": "?", "help": "省くと全部の年"}))
    cmd("fetch", c_fetch, "政治資金センターから原本PDFを取って登録する（分冊は全冊）", ("name", {}), Y, ("--pick", {"type": int, "help": "同じ名前が複数あるときの番号"}), ("--as", {"dest": "as_", "default": "", "help": "登録する名前（同名の別団体を分けるとき）"}))
    cmd("person", c_person, "代表者・候補者の人名で、関係する団体の報告書を全部の年から探す", ("name", {"help": "氏名（漢字）"}), ("--year", {"type": int}))
    cmd("getall", c_getall, "person で作った一覧のPDFをまとめて取る", ("csv", {}))
    cmd("add", c_add, "手元のPDF（またはURL）を登録する", ("pdf", {}), ("name", {}), Y, ("--url", {"default": "", "help": "入手先のURL"}))
    cmd("revise", c_revise, "訂正版のPDFを登録する", ("report", {"type": int}), ("pdf", {}), ("date", {"help": "訂正日"}), ("note", {"help": "何が変わったか"}), ("--url", {"default": ""}))
    cmd("list", c_list, "登録した報告書の一覧"); cmd("verify", c_verify, "原本が登録したときのままかを確かめる")
    cmd("run", c_run, "読み取り→検算→突き合わせ→結果の書き出し（済んだ頁は読み直さない）", ("--master", {"help": "団体の名簿CSV（列「団体名」）"}))
    cmd("scan", c_scan, "×印の頁・二重線の行の候補を探す")
    cmd("page", c_page, "原本の頁を画像にする（3:12:5 のように行まで書くと赤枠が付く）", PG); cmd("rows", c_rows, "読み取った明細を見る（3 または 3:12）", PG); cmd("text", c_text, "頁の文字をすべて見る", PG)
    cmd("find", c_find, "金額で全帳簿を探す", ("amount", {"type": int}))
    cmd("fix", c_fix, "読み違いを直す（元の読みは残る）", ("key", {"help": "行（例 3:12:5）"}), ("field", {"choices": ["date", "amount", "name", "what", "note", "delete"]}), ("value", {"help": "正しい値（delete のときは - ）"}), ("reason", {"help": "理由（原本で何を見たか）"}), ("--who", {"default": "AI"}))
    cmd("fixes", c_fixes, "CSV（列: 行,項目,値,理由）でまとめて直す", ("csv", {}), ("--who", {"default": "AI"}))
    cmd("total", c_total, "収支の総括を原本から写す", ("report", {"help": "報告書の番号"}), ("prev", {"type": int, "help": "前年からの繰越"}), ("income", {"type": int, "help": "本年の収入"}), ("out", {"type": int, "help": "支出総額"}), ("reason", {}))
    cmd("checked", c_checked, "頁の計を原本で確かめたことを記録する（検算の一覧から外れる）", PG, ("reason", {}))
    cmd("unfix", c_unfix, "その行の直しを取り消す", ("key", {}))
    cmd("addrow", c_row, "機械が拾えなかった行を足す", PG, ("date", {}), ("amount", {"type": int}), ("name", {}), ("reason", {}))
    cmd("rule", c_rule, "同じ団体の別の書き方を登録する", ("raw", {"help": "帳簿での書き方"}), ("name", {"help": "正式な名前"}), ("evidence", {"help": "根拠"}), ("--ledger", {"default": "", "help": "この団体の帳簿だけで使うとき、その団体名"}), ("--confirmed", {"action": "store_true", "help": "人が原本で確かめた"}))
    cmd("void", c_void, "線で消された頁を数えないようにする", PG, ("reason", {}))
    cmd("matome", c_matome, "結果を、見て分かる1つのHTML（data/結果/まとめ.html）にする", ("--base", {"default": "", "help": "起点の団体名（省くと最初に登録した団体）"}))
    cmd("drop", c_drop, "報告書を丸ごと数えないようにする（同じ報告書が二重に公開されているとき）", ("report", {"type": int}), ("reason", {}), ("--undo", {"action": "store_true"}))
    cmd("rename", c_rename, "改称した団体を、1つの団体として扱う（同じ名前を2つ書くと取り消し）", ("old", {"help": "旧い名前"}), ("new", {"help": "新しい名前"}), ("evidence", {"help": "根拠"}))
    cmd("settle", c_settle, "原本で確かめて説明がついた食い違いを記録する（要確認から外れ、件数は「説明がついた」に入る）", ("key", {"help": "行（例 3:12:5。カンマ区切りで複数）"}), ("reason", {"help": "何で説明がついたか"}), ("--undo", {"action": "store_true"}))
    a = P.parse_args(); a.f(a)
