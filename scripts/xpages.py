# 大きな×印で消された頁を探す: python3 xpages.py KIT_HOME OUT.json
import sys,os,json,sqlite3
from concurrent.futures import ProcessPoolExecutor
import cv2,numpy as np
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
import pdfimg
def one(a):
    rid,pdf=a; out=[]
    for p in range(1,pdfimg.count(pdf)+1):
        g=pdfimg.render(pdf,p,60); H,W=g.shape; b=cv2.threshold(g,190,255,cv2.THRESH_BINARY_INV)[1]
        L=cv2.HoughLinesP(b,1,np.pi/360,90,minLineLength=int(min(H,W)*.45),maxLineGap=6); up=dn=0
        for x0,y0,x1,y1 in (L.reshape(-1,4) if L is not None else []):
            s=np.degrees(np.arctan2(float(y1-y0),float(x1-x0))); n=np.hypot(x1-x0,y1-y0)
            if 15<s<75: dn=max(dn,n)
            if -75<s<-15: up=max(up,n)
        if up or dn: out.append([rid,p,round(up/min(H,W),2),round(dn/min(H,W),2)])
    return out
if __name__=="__main__":
    h=sys.argv[1]; d=sqlite3.connect(h+"/akane.db"); P=[(str(r),os.path.join(h,p)) for r,p in d.execute("select report_id,pdf_path from reports")]+[(f"{r}c",os.path.join(h,p)) for r,p in d.execute("select report_id,pdf_path from report_corrections")]
    P.sort(key=lambda x:-os.path.getsize(x[1]))
    with ProcessPoolExecutor(int(os.environ.get("WORKERS",os.cpu_count()))) as e: R=[x for r in e.map(one,P) for x in r]
    json.dump(R,open(sys.argv[2],"w"))
