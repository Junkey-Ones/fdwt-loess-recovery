"""读取 Natural Earth 水系并贴合本图平滑高程；生成边缘高程。"""
from pathlib import Path
import zipfile,struct,sqlite3,json,re
import numpy as np
from scipy.ndimage import gaussian_filter,map_coordinates,distance_transform_edt
from pyproj import Proj
from shapely import from_wkb
from shapely.geometry import LineString,box
root=Path.cwd();p=root/'figure_real_data'
with sqlite3.connect(root/'data/frozen/study_area/2026-12-03_深层水主分析/study_area.gpkg') as c:b=c.execute('select geom from study_area').fetchone()[0]
area=from_wkb(bytes(b[8+{0:0,1:32,2:48,3:48,4:64}[(b[3]>>1)&7]:]))
raw=np.array(json.loads((p/'assets/nasadem_relief_sample.json').read_text(encoding='utf-8')))
xidx=np.rint((raw[:,0]-102.05)*10).astype(int);yidx=np.rint((raw[:,1]-34.05)*10).astype(int)
grid=np.zeros((70,130));valid=np.zeros_like(grid);grid[yidx,xidx]=raw[:,2];valid[yidx,xidx]=1
num=gaussian_filter(grid,1.15);den=gaussian_filter(valid,1.15);smooth=num/np.maximum(den,1e-8)
# 超出卷积支持的边界使用最近的有效平滑像元，确保侧壁边缘有高程。
covered=den>1e-5; nearest=distance_transform_edt(~covered,return_distances=False,return_indices=True);smooth=np.where(covered,smooth,smooth[tuple(nearest)])
def height(coords):
 xy=np.asarray(coords);return map_coordinates(smooth,[(xy[:,1]-34.05)*10,(xy[:,0]-102.05)*10],order=1,mode='nearest')
h=(p/'figure_1_original_layout_smooth.html').read_text(encoding='utf-8')
ring=json.loads(re.search(r'const loessPlateauLonLat = (\[.*?\]);',h).group(1)); edge=np.round(height(ring),2).tolist()
with zipfile.ZipFile(p/'assets/ne_10m_rivers_lake_centerlines.zip') as z:
 shp=next(n for n in z.namelist() if n.endswith('.shp')); data=z.read(shp)
lines=[];off=100
while off<len(data):
 if off+8>len(data):break
 _,words=struct.unpack_from('>2i',data,off);off+=8;rec=data[off:off+2*words];off+=2*words
 if len(rec)<44 or struct.unpack_from('<i',rec,0)[0]!=3:continue
 bounds=struct.unpack_from('<4d',rec,4)
 if bounds[2]<102 or bounds[0]>115 or bounds[3]<34 or bounds[1]>41:continue
 parts,n=struct.unpack_from('<2i',rec,36);idx=list(struct.unpack_from('<'+'i'*parts,rec,44))+[n];xyoff=44+4*parts
 xy=np.frombuffer(rec,dtype='<f8',offset=xyoff,count=2*n).reshape(-1,2)
 for start,end in zip(idx,idx[1:]):
  if end-start<2:continue
  geom=LineString(xy[start:end]).intersection(area)
  if geom.is_empty:continue
  chunks=list(geom.geoms) if hasattr(geom,'geoms') else [geom]
  for chunk in chunks:
   if chunk.geom_type!='LineString' or chunk.length<.05:continue
   chunk=chunk.segmentize(.03);coords=np.array(chunk.coords);z=height(coords)
   lines.append([[round(float(x),5),round(float(y),5),round(float(v),1)] for (x,y),v in zip(coords,z)])
payload={'edge':edge,'rivers':lines}
(p/'assets/terrain_waterways.json').write_text(json.dumps(payload,separators=(',',':')),encoding='utf-8')
print('boundary vertices',len(edge),'river segments',len(lines),'vertices',sum(map(len,lines)))
