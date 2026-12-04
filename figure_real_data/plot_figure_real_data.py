"""根据冻结结果复现参考图的五面板布局。"""
import csv
import json
import sqlite3
from shapely import from_wkb
from matplotlib.path import Path as MplPath
from matplotlib.patches import PathPatch
from pathlib import Path
import numpy as np
import matplotlib as mpl
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.patches import Polygon, Rectangle, FancyArrowPatch
from matplotlib.colors import LinearSegmentedColormap

ROOT = Path(__file__).resolve().parents[1]
OUT = Path(__file__).parent
BASE = ROOT / "outputs/2026-12-03_深层水主分析"

def read(path):
    with path.open(encoding="utf-8-sig",newline="") as f:
        return list(csv.DictReader(f))

def heading(fig,x,y,text):
    fig.text(x,y,text,fontsize=11.5,fontweight="bold",color="#191919")

def clean(ax):
    ax.spines[["top","right"]].set_visible(False)
    ax.tick_params(labelsize=7,length=2,pad=1)
    ax.grid(color="#bbb7a9",alpha=.45,lw=.5)
    ax.set_axisbelow(True)

def main():
    for n in ("msyh.ttc","msyhbd.ttc"):
        font_manager.fontManager.addfont("C:/Windows/Fonts/"+n)
    mpl.rcParams.update({"font.family":"Microsoft YaHei","font.size":8,"axes.linewidth":.6,
                         "pdf.fonttype":42,"axes.unicode_minus":False})
    q3=read(BASE/"tables/q3_vertical_estimates.csv")
    estimates={(r["estimand"],int(r["followup"])):r for r in q3}
    release=[estimates["deep_release_probability",i] for i in range(1,13)]
    risk=read(BASE/"tables/q1_recovery_risk.csv")
    freq=read(BASE/"figure_02/figure_02a_source.csv")
    grids=read(BASE/"figure_01/figure_01a_source.csv")
    fig=plt.figure(figsize=(16,9),facecolor="#f4f1e6")
    fig.text(.015,.968,"图 1　黄土高原骤旱恢复与深层土壤水亏缺（2003—2023 年）",
             fontsize=18,fontweight="bold",va="top")
    heading(fig,.015,.905,"A. 研究区边界与骤旱事件分布")
    heading(fig,.515,.905,"B. 样本与事件流程")
    heading(fig,.015,.55,"C. 深层土壤水亏缺响应（Q3）")
    heading(fig,.015,.286,"D. 根区恢复与极端降水时序（Q1 和 Q2）")
    heading(fig,.515,.286,"E. 极端降水与深层储量变化")

    # 使用本轮冻结的研究区几何，保持经纬度与事件格点的空间对应。
    ax=fig.add_axes([.155,.715,.305,.155],facecolor="none")
    gpkg=ROOT / "data/frozen/study_area/2026-12-03_深层水主分析/study_area.gpkg"
    with sqlite3.connect(gpkg) as conn:
        blob=conn.execute("SELECT geom FROM study_area LIMIT 1").fetchone()[0]
    envelope=(blob[3] >> 1) & 7
    offset=8+{0:0,1:32,2:48,3:48,4:64}[envelope]
    geom=from_wkb(bytes(blob[offset:]))
    polygons=list(geom.geoms) if geom.geom_type=="MultiPolygon" else [geom]
    for poly in polygons:
        xg,yg=poly.exterior.xy
        ax.fill(xg,yg,facecolor="#ebe4cf",edgecolor="#465b43",linewidth=.8,zorder=1)
    selected=[r for r in grids if r["event_count"] and r["mask_include"].lower()=="true"]
    lon=np.array([float(r["lon"]) for r in selected]);lat=np.array([float(r["lat"]) for r in selected])
    count=np.array([int(r["event_count"]) for r in selected])
    points=ax.scatter(lon,lat,c=count,s=3,cmap="YlGn",vmin=0,vmax=20,linewidths=0,zorder=2)
    ax.plot([103,114],[36.5,36.5],color="#a34230",lw=.9,zorder=3)
    ax.text(103,36.65,"A",fontsize=6,color="#a34230");ax.text(114,36.65,"A′",fontsize=6,color="#a34230")
    ax.set_aspect("equal");ax.set_xlabel("经度（°E）",fontsize=7);ax.set_ylabel("纬度（°N）",fontsize=7)
    ax.tick_params(labelsize=7);ax.set_title("冻结研究区边界与格点事件数",fontsize=8)
    cb=fig.colorbar(points,ax=ax,fraction=.035,pad=.02);cb.ax.tick_params(labelsize=7);cb.set_label("事件数 / 格点（颜色上限 20）",fontsize=7)
    # 中国定位图仅供内部核对：裁切范围及来源状态在图中注明。
    locator=fig.add_axes([.018,.745,.125,.12],facecolor="none")
    geo=json.loads((OUT/"assets/china_datav_100000_full.geojson").read_text(encoding="utf-8"))
    for feature in geo["features"]:
        g=feature.get("geometry") or {}; kind=g.get("type"); coords=g.get("coordinates",[])
        polys=[coords] if kind=="Polygon" else coords if kind=="MultiPolygon" else []
        for poly in polys:
            if poly and poly[0]:
                xy=np.asarray(poly[0]);locator.fill(xy[:,0],xy[:,1],facecolor="#dedfd4",edgecolor="#a5aca0",lw=.18)
    for poly in polygons:
        gx,gy=poly.exterior.xy;locator.fill(gx,gy,facecolor="#bd8a48",edgecolor="#7a5f35",lw=.3)
    locator.set(xlim=(73,135),ylim=(17,54));locator.set_aspect("equal");locator.set_xticks([]);locator.set_yticks([])
    locator.set_title("中国定位（南海未全显）",fontsize=6,pad=2)
    fig.text(.018,.727,"DataV；审图及坐标待核",fontsize=5.5,color="#555")

    profile=read(OUT/"nasadem_profile_36_5n.csv")
    px=np.array([float(t["longitude_deg_e"]) for t in profile])
    py=np.array([float(t["elevation_m"]) if t["elevation_m"] else np.nan for t in profile])
    pin=np.array([t["inside_frozen_study_area"]=="1" for t in profile])
    pa=fig.add_axes([.105,.605,.31,.065],facecolor="none")
    pa.fill_between(px,0,py,color="#d5c5a6",alpha=.7);pa.plot(px,py,color="#a49781",lw=.5)
    pa.plot(px,np.where(pin,py,np.nan),color="#a34230",lw=.7)
    pa.set(xlim=(103,114),ylim=(0,3000),xticks=[103,108,114],yticks=[0,2000])
    pa.tick_params(labelsize=6,length=2,pad=1);pa.set_ylabel("高程 m",fontsize=6)
    pa.set_xlabel("A → A′，36.5°N（经度 °E）",fontsize=6,labelpad=0)
    pa.set_title("NASADEM 地表高程；红线为研究区内",fontsize=6,pad=1)
    fig.text(.018,.575,"研究区为黄土高原与矩形交集；剖面为示例线，非区域平均",fontsize=6)

    flow=fig.add_axes([.53,.605,.445,.275],facecolor="none")
    flow.axis("off"); flow.set_xlim(0,1);flow.set_ylim(0,1)
    def box(x,y,w,h,color,title,detail):
        flow.add_patch(Rectangle((x,y),w,h,facecolor=color,edgecolor="#444",lw=.6))
        flow.text(x+w/2,y+h/2,title+"\n"+detail,ha="center",va="center",fontsize=8.5,fontweight="bold")
    box(.01,.40,.17,.30,"#c1bbb3","49,565","事件总数")
    box(.33,.40,.19,.30,"#cf8268","37,306","恢复风险队列")
    box(.69,.67,.24,.20,"#8ab795","9,749","最低候深层已干")
    box(.69,.36,.24,.20,"#98bfc8","37,304","降水关联完整样本")
    box(.33,.05,.19,.20,"#98b99a","35,883","条件 A 已恢复")
    box(.69,.05,.24,.20,"#d1d1cb","M9","跨产品复核待完成")
    for start,end in [((.18,.55),(.33,.55)),((.52,.59),(.69,.77)),
                      ((.52,.49),(.69,.46)),((.18,.44),(.33,.16))]:
        flow.add_patch(FancyArrowPatch(start,end,arrowstyle="-|>",mutation_scale=10,color="#7d8d7a",lw=2))
    flow.text(.69,.28,"独立队列与分析分支",fontsize=7,color="#555")

    dry=estimates["dry_at_root_recovery",0]
    ax=fig.add_axes([.035,.365,.11,.14],facecolor="none")
    ax.pie([float(dry["estimate"]),1-float(dry["estimate"])],startangle=180,counterclock=False,
           colors=["#b39240","#d5d5d3"],wedgeprops={"width":.30,"edgecolor":"#f4f1e6"})
    ax.text(0,0,f"{float(dry['estimate'])*100:.2f}%",ha="center",va="center",fontsize=10,fontweight="bold",color="#9c7c2f")
    ax.set_title("根区恢复时深层仍干\n（n＝35,883）",fontsize=8.5,fontweight="bold")
    fig.text(.035,.342,f"95% 区间 {float(dry['ci_low'])*100:.2f}%–{float(dry['ci_high'])*100:.2f}%",fontsize=7)

    ax=fig.add_axes([.205,.365,.135,.14],facecolor="none")
    xx=np.arange(13); yy=np.array([0]+[float(r["estimate"])*100 for r in release])
    lo=np.array([0]+[float(r["ci_low"])*100 for r in release]);hi=np.array([0]+[float(r["ci_high"])*100 for r in release])
    ax.fill_between(xx,lo,hi,step="post",color="#a9c4db",alpha=.8)
    ax.step(xx,yy,where="post",color="#326b9b",lw=1.8)
    ax.set(xlim=(0,12),ylim=(0,22),xticks=[0,3,6,9,12],yticks=[0,10,20],xlabel="最低候后时间（候）",ylabel="累计概率（%）")
    ax.set_title("12 候内深层亏缺解除\n（n＝9,749）",fontsize=8.5,fontweight="bold")
    ax.scatter([12],[yy[-1]],s=12,color="#326b9b",zorder=4)
    ax.text(9,16,f"{yy[-1]:.2f}%",color="#245782",fontweight="bold",fontsize=9);clean(ax)

    r=estimates["early_extreme_storage_difference",12]
    ax=fig.add_axes([.395,.365,.10,.14],facecolor="none")
    ax.axvline(0,color="#999",lw=.8,ls="--")
    v=float(r["estimate"]);lo=float(r["ci_low"]);hi=float(r["ci_high"])
    ax.errorbar(v,0,xerr=[[v-lo],[hi-v]],fmt="o",color="#468356",capsize=3,lw=2)
    ax.set(xlim=(-1,7.5),ylim=(-1,1),yticks=[],xlabel="调整后组间差（mm）")
    ax.set_title("早期极端降水关联",fontsize=8.5,fontweight="bold")
    ax.text(.95,.8,f"{v:+.2f} mm",transform=ax.transAxes,ha="right",color="#367244",fontweight="bold",fontsize=9)
    clean(ax)

    ax=fig.add_axes([.06,.155,.40,.09],facecolor="none")
    x=np.arange(13);y=np.array([0]+[float(r["cumulative_recovery"])*100 for r in risk])
    qlo=np.array([0]+[float(t["cumulative_ci_low"])*100 for t in risk])
    qhi=np.array([0]+[float(t["cumulative_ci_high"])*100 for t in risk])
    ax.fill_between(x,qlo,qhi,step="post",color="#9ebdc5",alpha=.8)
    ax.step(x,y,where="post",color="#355f80",lw=1.5)
    ax.set(xlim=(0,12),ylim=(0,100),xticks=[0,3,6,9,12],yticks=[0,50,100],ylabel="恢复概率（%）",xlabel="最低候后时间（候）")
    clean(ax)
    for field,position,title in [("Offset_FR",[.06,.045,.18,.065],"相对根区恢复候"),("Lag_FR",[.28,.045,.18,.065],"相对根区最低候")]:
        a=fig.add_axes(position,facecolor="none")
        subset=[q for q in freq if q["metric"]==field]
        if field=="Lag_FR":
            x=list(range(9));y=[sum(float(q["proportion"])*100 for q in subset if (int(q["pentad"])==i if i<8 else int(q["pentad"])>=8)) for i in x]
            a.set_xticks([0,2,4,6,8],["0","2","4","6","≥8"])
        else:
            x=[int(q["pentad"]) for q in subset];y=[float(q["proportion"])*100 for q in subset]
            a.set_xticks([-1,0,1])
        a.bar(x,y,color="#b4a067" if field=="Offset_FR" else "#6c9ba6",width=.8)
        a.set_title(title+"（n=15,842）",fontsize=8,fontweight="bold",pad=1);a.set_xlabel("候差",fontsize=7);a.set_ylabel("比例（%）",fontsize=6);clean(a)

    ax=fig.add_axes([.62,.09,.30,.14],facecolor="none")
    ax.axvline(0,color="#aaa",lw=.8,ls="--")
    ax.errorbar(v,0,xerr=[[v-lo],[hi-v]],fmt="o",color="#398156",capsize=4,lw=2)
    ax.set(xlim=(-1,8),ylim=(-1,1),yticks=[0],yticklabels=["深层净储量变化差"],xlabel="有早期极端降水组 − 无极端降水组（mm）")
    ax.text(v,.34,f"{v:+.2f} mm（{lo:.2f}–{hi:.2f}）",ha="center",color="#347449",fontsize=10,fontweight="bold")
    clean(ax)
    fig.text(.52,.035,"空间块自举与空间、年份双向聚类区间的包络",fontsize=8,color="#555")
    fig.savefig(OUT/"figure_real_data.png",dpi=180,facecolor=fig.get_facecolor())
    fig.savefig(OUT/"figure_real_data.svg",facecolor=fig.get_facecolor())
    fig.savefig(OUT/"figure_real_data.pdf",facecolor=fig.get_facecolor())

if __name__=="__main__":
    main()



