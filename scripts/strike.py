# 二重線などで消された行を探す（頁の計と合わない頁だけ）: python3 strike.py KIT_HOME OUT.json
import sys,os,json,sqlite3
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
import cv2,numpy as np
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
import pdfimg
def one(a):
    rid,p,pdf,sk,it=a; g=pdfimg.render(pdf,p,200); H,W=g.shape
    if sk: g=cv2.warpAffine(g,cv2.getRotationMatrix2D((W/2,H/2),sk,1),(W,H),flags=1,borderValue=255)
    out=[]
    for k,b in it:
        x0,y0,x1,y1=map(int,b.split(",")); h=y1-y0; s=g[y0+int(h*.22):y1-int(h*.22),x0:x1]
        if s.size==0: continue
        m=(s<170).astype(np.uint8); m=cv2.dilate(m,np.ones((3,1),np.uint8)); L=cv2.morphologyEx(m,cv2.MORPH_OPEN,np.ones((1,90),np.uint8))
        r=float((L.max(0)>0).mean())
        if r>.35: out.append([k,round(r,2)])
    return out
if __name__=="__main__":
    h=sys.argv[1]; d=sqlite3.connect(h+"/akane.db"); P={str(r):p for r,p in d.execute("select report_id,pdf_path from reports")}; P.update({f"{r}c":p for r,p in d.execute("select report_id,pdf_path from report_corrections")})
    G=defaultdict(list)
    for k,r,p,s,b in d.execute("select e.key,e.rid,e.page,p.skew,e.bbox from entries e join pages p on p.rid=e.rid and p.page=e.page where e.bbox<>'' and (p.check_ not like '一致%' or p.check_ like '%選び直し%' or p.check_ like '%不一致%' or p.check_='' or e.rid like '%c') "): G[r,p,s].append((k,b))
    T=[(r,p,os.path.join(h,P[r]),s,v) for (r,p,s),v in G.items()]
    with ProcessPoolExecutor(int(os.environ.get("WORKERS",os.cpu_count()))) as e: R=[x for r in e.map(one,T,chunksize=8) for x in r]
    json.dump(R,open(sys.argv[2],"w"))
