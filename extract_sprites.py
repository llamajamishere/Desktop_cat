"""Slices the sprite sheet into transparent per-frame PNGs (dev tool; frames are already shipped in cat_assets/)."""
import numpy as np, json, sys, os, glob
from PIL import Image
from scipy import ndimage as ndi
src = sys.argv[1] if len(sys.argv)>1 else '../generated_image_1797069053_0.png'
im = Image.open(src).convert('RGB'); a = np.asarray(im).astype(float); rgb=np.asarray(im)
H,W,_ = a.shape
bg = np.median(a[:, 560:3500].reshape(-1,3)[::97],axis=0)
near = (np.abs(a-bg).max(axis=2)<28)
loc = np.zeros_like(a)
for c in range(3):
    num = ndi.gaussian_filter(a[...,c]*near,60); den = ndi.gaussian_filter(near.astype(float),60)+1e-6
    loc[...,c]=num/den
fg = np.abs(a-loc).max(axis=2)>34
fg = ndi.binary_opening(fg,iterations=1)
fg[:, :300] = False; fg[1770:, :400]=False
names=['idle','walk','run','sit','sleep','jump','play','stretch']
counts=[6,6,6,5,5,4,6,4]
label_y=[160,455,728,1023,1300,1560,1900,2170]
lab,k=ndi.label(ndi.binary_dilation(fg,iterations=7))
objs=ndi.find_objects(lab)
comps=[]
for i,sl in enumerate(objs):
    area=int((fg[sl]&(lab[sl]==i+1)).sum())
    if area<150 or (sl[1].start+sl[1].stop)/2<420: continue
    cy=(sl[0].start+sl[0].stop)/2; cx=(sl[1].start+sl[1].stop)/2
    comps.append(dict(i=i+1,sl=sl,area=area,cy=cy,cx=cx,row=int(np.argmin([abs(cy-y) for y in label_y]))))
rows={n:[] for n in range(8)}
for c in comps: rows[c['row']].append(c)
frames={}
for r in range(8):
    cs=sorted(rows[r],key=lambda c:c['cx'])
    big=[c for c in cs if c['area']>6000]; small=[c for c in cs if c['area']<=6000]
    print(names[r],'big',len(big),'small',len(small),'expected',counts[r],[c['area'] for c in cs])
    frames[r]=(big,small)
os.makedirs('cat_assets',exist_ok=True)
for f in glob.glob('cat_assets/*.png'): os.remove(f)
S=0.42; meta={}
for r in range(8):
    big,small=frames[r]; meta[names[r]]=[]
    for n,b in enumerate(big):
        ids=[b['i']]
        for s in small:  # attach mouse etc.
            if abs(s['cx']-b['cx'])<400 and min(abs(s['cx']-c['cx']) for c in big)==abs(s['cx']-b['cx']) and s['area']>150: ids.append(s['i'])
        mask=np.isin(lab,ids)&fg
        ys,xs=np.where(mask); Y0,Y1,X0,X1=ys.min()-4,ys.max()+5,xs.min()-4,xs.max()+5
        m=ndi.binary_fill_holes(ndi.binary_closing(mask[Y0:Y1,X0:X1],iterations=2))
        m=ndi.binary_erosion(m,iterations=1)
        al=ndi.gaussian_filter(m.astype(float),0.8)
        rgba=np.dstack([rgb[Y0:Y1,X0:X1],(al*255).astype(np.uint8)]).astype(np.uint8)
        g=Image.fromarray(rgba,'RGBA'); g=g.resize((max(1,int(g.width*S)),max(1,int(g.height*S))),Image.LANCZOS)
        fn=f'{names[r]}_{n}.png'; g.save('cat_assets/'+fn); meta[names[r]].append(fn)
json.dump(meta,open('cat_assets/frames.json','w'),indent=1)
