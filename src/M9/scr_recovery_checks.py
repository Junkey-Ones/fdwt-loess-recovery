"""严格同起点解除对照与三源降水分类。"""
from src.M7.scr_supplement import contrast, regress, valid


def same_anchor(matches, main, alternatives, cohort, reader, source, params):
    horizon = params["q3_vertical"]["followup"]
    threshold = params["q3_vertical"]["dry_percentile"]
    left = {r["episode_id"]:r for r in main}
    right = {r["episode_id"]:r for r in alternatives}
    by_id = {r["episode_id"]:r for r in cohort}
    events = []
    for pair in matches:
        if pair["delta_tmin"] != 0:
            continue
        a,b = left[pair["main_episode_id"]],right[pair["alt_episode_id"]]
        if any(a[k] != b[k] for k in ("t_min","grid_id","support_id","grid_version")):
            raise ValueError("同起点对照错配")
        events.append(a)
    if (len({e["episode_id"] for e in events}) != len(events)
            or len({m["alt_episode_id"] for m in matches if m["delta_tmin"]==0}) != len(events)):
        raise ValueError("同起点事件未一对一匹配")
    keys = [[(e["grid_id"],e["t_min"]+j) for j in range(horizon+1)] for e in events]
    wanted = set().union(*keys)
    def load(table):
        values = {}
        for r in reader(table,events,["deep_smp"]):
            key = r["grid_id"],r["t_abs"]
            if key in wanted:
                if key in values:
                    raise ValueError("产品候记录重复")
                values[key] = r["deep_smp"]
        return values
    era, gldas = load("grid_pentad"),load(source)
    data = []
    for e, window in zip(events,keys):
        if not all(valid(v.get(k)) for v in (era,gldas) for k in window):
            continue
        start = window[0]
        if max(era[start],gldas[start]) <= threshold:
            data.append((by_id[e["episode_id"]],max(gldas[k] for k in window[1:]) > threshold,
                         max(era[k] for k in window[1:]) > threshold,1,gldas[start]-era[start]))
    return contrast("same_anchor","all",len(events),data,params)


def agreement(subsets, params):
    maps = [{r["episode_id"]:r for r in rows} for rows in subsets]
    if len(maps) != 3 or any(len(m) != len(rows) or m.keys() != maps[0].keys()
                             for m,rows in zip(maps,subsets)):
        raise ValueError("三源共同样本主键不一致")
    sample = []
    for key, r in maps[0].items():
        if any(m[key][k] != r[k] for m in maps for k in ("grid_id","year","storage_change_mm","block_id","season_sin","season_cos","smp_min","deep_smp_min")):
            raise ValueError("三源共同样本结局不一致")
        code = sum(int(m[key]["early_extreme"]) << j for j,m in enumerate(maps))
        sample.append(dict(r, agreement=code))
    yield from regress("agreement",sample,"agreement","storage_change_mm",True,params)
