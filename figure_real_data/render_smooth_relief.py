"""利用已抽样 NASADEM 数据生成平滑、夸张高程的地形纹理。"""
from pathlib import Path
import json
import numpy as np
from scipy.ndimage import gaussian_filter
from scipy.spatial import cKDTree
from pyproj import Proj
from matplotlib import pyplot as plt, tri, colors
from matplotlib.colors import LightSource
p=Path(__file__).parent
raw=np.array(json.loads((p/'assets/nasadem_relief_sample.json').read_text(encoding='utf-8')))
xs=np.round(raw[:,0],2);ys=np.round(raw[:,1],2)
xidx=np.rint((xs-102.05)*10).astype(int);yidx=np.rint((ys-34.05)*10).astype(int)
grid=np.zeros((70,130));valid=np.zeros_like(grid);grid[yidx,xidx]=raw[:,2];valid[yidx,xidx]=1
# 边界附近使用归一化卷积，避免缺测当作零海拔。
sigma=1.15
smooth=gaussian_filter(grid,sigma)/np.maximum(gaussian_filter(valid,sigma),1e-8)
z=smooth[yidx,xidx]
# 色彩采用高程并以坡度计算太阳照明；这是展示性平滑，不是原始 DEM。
dy,dx=np.gradient(smooth,11100,9000);hill=LightSource(azdeg=315,altdeg=42).hillshade(smooth,vert_exag=32,dx=9000,dy=11100)
h=hill[yidx,xidx]; pjt=Proj(proj='aea',lat_1=25,lat_2=47,lat_0=37.4,lon_0=107.6,R=6371008.8)
x,y=pjt(xs,ys);x=x/6371008.8*2650;y=-y/6371008.8*2650
X=355+x*1.02-y*.24;Y=132+y*.62+x*.05-z*.007
T=tri.Triangulation(X,Y)
# 不跨越地理边界连接不相邻网格。
pts=np.column_stack([xs,ys]);v=pts[T.triangles];dist=np.max(np.linalg.norm(v-np.roll(v,1,axis=1),axis=2),axis=1);T.set_mask(dist>.17)
cmap=colors.LinearSegmentedColormap.from_list('loess',['#355a43','#708552','#b69d67','#c7a882','#eee0bd'])
base=cmap(np.clip((z-200)/3000,0,1));factor=.55+.75*h
base[:,:3]=np.clip(base[:,:3]*factor[:,None],0,1)
fig=plt.figure(figsize=(11,6),dpi=180,frameon=False);ax=fig.add_axes([0,0,1,1]);ax.set_axis_off();ax.set_xlim(95,655);ax.set_ylim(260,-40)
# Gouraud 三角插值使高程色与光照连续变化。
import matplotlib.collections as mc
poly=mc.TriMesh(T,antialiased=True);poly.set_facecolors(base);ax.add_collection(poly)
fig.savefig(p/'assets/nasadem_relief_smooth.png',transparent=True,dpi=180);plt.close(fig)
print('samples',len(raw),'elevation range',round(z.min()),round(z.max()))
