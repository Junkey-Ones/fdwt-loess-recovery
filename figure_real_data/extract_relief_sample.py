from pathlib import Path
import zipfile,sqlite3,json
import numpy as np
from shapely import from_wkb, contains_xy
root=Path.cwd();out=root/'figure_real_data'
with sqlite3.connect(root/'data/frozen/study_area/2026-12-03_深层水主分析/study_area.gpkg') as c:b=c.execute('select geom from study_area').fetchone()[0]
g=from_wkb(bytes(b[8+{0:0,1:32,2:48,3:48,4:64}[(b[3]>>1)&7]:]))
xs=np.arange(102.05,115,.1);ys=np.arange(34.05,41,.1);X,Y=np.meshgrid(xs,ys);inside=contains_xy(g,X,Y);elev=np.full(X.shape,np.nan)
for la in range(34,41):
 for lo in range(102,115):
  mask=inside & (np.floor(X)==lo) & (np.floor(Y)==la)
  if not mask.any():continue
  path=root/f'data/raw/nasadem/HGT.001/NASADEM_HGT_n{la:02d}e{lo:03d}.zip'
  if not path.exists():continue
  with zipfile.ZipFile(path) as z:
   with z.open(f'n{la:02d}e{lo:03d}.hgt') as f:a=np.frombuffer(f.read(),dtype='>i2').reshape(3601,3601)
  r=np.rint((la+1-Y[mask])*3600).astype(int);col=np.rint((X[mask]-lo)*3600).astype(int);v=a[r,col].astype(float);v[v==-32768]=np.nan;elev[mask]=v
points=[[round(float(x),3),round(float(y),3),int(z)] for x,y,z in zip(X.ravel(),Y.ravel(),elev.ravel()) if np.isfinite(z)]
(out/'assets/nasadem_relief_sample.json').write_text(json.dumps(points,separators=(',',':')),encoding='utf-8')
print('samples',len(points),'inside',int(inside.sum()),'missing',int(inside.sum()-len(points)))
