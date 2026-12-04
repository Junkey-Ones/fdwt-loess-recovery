"""从本地 NASADEM 读取一条示例地形剖面；从 DataV 绘制中国定位图。"""
import csv, json, sqlite3, zipfile
from pathlib import Path
import numpy as np
from shapely import from_wkb, contains_xy
from matplotlib import pyplot as plt, font_manager

ROOT=Path(__file__).resolve().parents[1]
OUT=Path(__file__).parent
for font in ['msyh.ttc','msyhbd.ttc']:
    font_manager.fontManager.addfont('C:/Windows/Fonts/'+font)
plt.rcParams.update({'font.family':'Microsoft YaHei','axes.unicode_minus':False,'svg.fonttype':'none'})
with sqlite3.connect(ROOT/'data/frozen/study_area/2026-12-03_深层水主分析/study_area.gpkg') as conn:
    b=conn.execute('select geom from study_area limit 1').fetchone()[0]
env=(b[3]>>1)&7
area=from_wkb(bytes(b[8+{0:0,1:32,2:48,3:48,4:64}[env]:]))
# 示例线：北纬 36.5°，经度 103–114°，间隔约 1 km；并非预注册横断线。
lons=np.linspace(103,114,1001); lat=36.5
inside=contains_xy(area,lons,np.full_like(lons,lat))
heights=np.full(len(lons),np.nan)
for degree in range(103,115):
    where=np.where(np.floor(lons).astype(int)==degree)[0]
    if not len(where): continue
    path=ROOT/f'data/raw/nasadem/HGT.001/NASADEM_HGT_n36e{degree:03d}.zip'
    with zipfile.ZipFile(path) as z:
        with z.open(f'n36e{degree:03d}.hgt') as f: a=np.frombuffer(f.read(),dtype='>i2').reshape(3601,3601)
    row=round((37-lat)*3600); col=np.rint((lons[where]-degree)*3600).astype(int)
    h=a[row,col].astype(float); h[h==-32768]=np.nan; heights[where]=h
with (OUT/'nasadem_profile_36_5n.csv').open('w',encoding='utf-8-sig',newline='') as f:
    w=csv.writer(f);w.writerow(['longitude_deg_e','latitude_deg_n','elevation_m','inside_frozen_study_area'])
    for x,h,flag in zip(lons,heights,inside):w.writerow([f'{x:.5f}',lat,'' if np.isnan(h) else int(h),int(flag)])
geo=json.loads((OUT/'assets/china_datav_100000_full.geojson').read_text(encoding='utf-8'))
fig=plt.figure(figsize=(12,6),facecolor='#f7f4eb')
fig.text(.05,.96,'中国定位与黄土高原地形剖面（素材核对版）',fontsize=17,weight='bold',va='top')
ax=fig.add_axes([.05,.43,.38,.42]);ax.set_facecolor('#f7f4eb')
for feat in geo['features']:
    g=feat.get('geometry') or {};typ=g.get('type'); coords=g.get('coordinates',[])
    polys=[coords] if typ=='Polygon' else coords if typ=='MultiPolygon' else []
    for poly in polys:
        if poly and poly[0]:
            xy=np.asarray(poly[0]);ax.fill(xy[:,0],xy[:,1],facecolor='#e1e4d8',edgecolor='#8b9990',lw=.25)
for poly in (list(area.geoms) if area.geom_type=='MultiPolygon' else [area]):
    x,y=poly.exterior.xy;ax.fill(x,y,color='#bc9252',edgecolor='#664d31',lw=.5)
ax.plot([103,114],[lat,lat],color='#ae473a',lw=2);ax.set(xlim=(73,135),ylim=(17,54),title='DataV 全国行政区与冻结研究区（高亮）',xlabel='经度（°E）',ylabel='纬度（°N）');ax.set_aspect('equal');ax.tick_params(labelsize=7)
ax2=fig.add_axes([.48,.43,.47,.42]);ax2.set_facecolor('#f7f4eb')
for poly in (list(area.geoms) if area.geom_type=='MultiPolygon' else [area]):
    x,y=poly.exterior.xy;ax2.fill(x,y,color='#e2e7d5',edgecolor='#627861',lw=.7)
ax2.plot(lons,np.full_like(lons,lat),color='#ae473a',lw=1.2);ax2.text(103,lat+.14,'A',color='#ae473a');ax2.text(114,lat+.14,"A′",color='#ae473a')
ax2.set(xlim=(101.5,115),ylim=(33.5,41.5),title='示例剖面线：36.5°N',xlabel='经度（°E）',ylabel='纬度（°N）');ax2.set_aspect('equal');ax2.tick_params(labelsize=7)
p=fig.add_axes([.10,.13,.80,.22]);p.plot(lons,heights,color='#917357',lw=.7,label='NASADEM 地表高程');p.plot(lons,np.where(inside,heights,np.nan),color='#aa4d32',lw=1.1,label='位于冻结研究区内');p.fill_between(lons,0,heights,color='#d4c4a5',alpha=.5);p.set(xlim=(103,114),ylim=(0,None),xlabel='经度（°E），A → A′',ylabel='高程（m）');p.legend(frameon=False,fontsize=8);p.grid(alpha=.25)
fig.text(.05,.035,'资料：DataV GeoAtlas；NASADEM HGT.001；RESDC 黄土高原范围与矩形交集。定位图仅供研究核对，审图状态未核实。',fontsize=8,color='#535b53')
fig.savefig(OUT/'china_and_nasadem_profile.svg',facecolor=fig.get_facecolor())
fig.savefig(OUT/'china_and_nasadem_profile.png',dpi=180,facecolor=fig.get_facecolor())
print('valid elevations:',np.isfinite(heights).sum(),'in area:',inside.sum(),'range:',np.nanmin(heights),np.nanmax(heights))
