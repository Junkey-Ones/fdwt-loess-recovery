"""单系数删除簇推断。方差逐项取最大值，不构造联合协方差。"""
import numpy as np
from scipy.special import expit
from scipy.stats import t

Q2 = "logit_exact_delete_max"
Q3 = "fwl_delete_max"
REVISION = "posthoc_delete_max_20261215"
FIELDS = ("delete_status", "delete_space", "delete_year", "delete_cell",
          "delete_n_space", "delete_n_year", "delete_n_cell", "delete_df", "delete_se")
EXTRA = FIELDS + ("legacy_method", "legacy_low", "legacy_high", "additive_low", "additive_high",
                  "scalar_wild_status", "scalar_wild_low", "scalar_wild_high", "scalar_wild_success")


def enabled(params):
    rule = params["infer"].get("delete_inference")
    if rule is None:
        return False
    if (rule["revision"], rule["q2"], rule["q3"]) != (REVISION, Q2, Q3):
        raise ValueError("未登记的删除簇推断版本")
    return True


def groups(space, years):
    if len(space) != len(years) or any(v is None for seq in (space, years) for v in seq):
        raise ValueError("聚类标签缺失或长度不一致")
    def code(values):
        index = {}
        return np.array([index.setdefault(v, len(index)) for v in values], dtype=int)
    return code(space), code(years), code(zip(space, years))


def variance(deleted):
    # (G-1)/G 乘各删除估计相对其均值的离差平方和
    return (len(deleted)-1)*np.var(deleted, axis=0)


def combine(parts, counts, alpha):
    a, b, c = np.asarray(parts, dtype=float)
    v = np.maximum.reduce([a, b, a+b-c])
    if not np.isfinite(parts).all() or np.any(v <= 0):
        raise ValueError("invalid_delete_variance")
    df = min(counts[:2])-1
    se = np.sqrt(v)
    return se, se*t.ppf(1-alpha/2, df)


def evidence(parts, counts, se):
    return dict(zip(FIELDS, ("available", *map(float, parts), *map(int, counts),
                             int(min(counts[:2])-1), float(se))))


def aggregate(x, g):
    return np.stack([np.bincount(g, weights=v) for v in x.T], axis=1)


def logit_delete(x, y, beta, space, years, params):
    """固定全样本编码和量纲。一步近似只作灵敏度，正式解逐簇重新估计。"""
    ids = groups(space, years)
    counts = [int(g.max())+1 for g in ids]
    if (counts[0] < params["infer"]["min_blocks"] or
            counts[1] < params["infer"]["year_score_bootstrap"]["min_clusters"] or min(counts)<2):
        raise ValueError("insufficient_clusters")
    p = expit(x@beta)
    if not np.isfinite(p).all() or np.max(abs(x.T@(y-p))) > 1e-5:
        raise ValueError("invalid_full_fit")
    wx = x*(p*(1-p))[:,None]
    h = x.T@wx
    exact, linear = [], []
    for label, g, count in zip(("space","year","cell"), ids, counts):
        scores = aggregate(x*(y-p)[:,None],g)
        loss = np.stack([aggregate(wx*v[:,None],g) for v in x.T],axis=1)
        info = h-loss
        if np.any(np.linalg.matrix_rank(info)<len(beta)):
            raise ValueError(f"{label}_rank_deficient")
        first = -np.linalg.solve(info,scores[...,None])[...,0]
        linear.append(variance(first))
        fits = []
        for k in range(count):
            keep = g != k
            xx, yy = x[keep], y[keep]
            co = beta+first[k]
            for _ in range(50):
                if not np.isfinite(co).all() or abs(co).max()>50:
                    break
                pr = expit(xx@co)
                score = xx.T@(yy-pr)
                retained = xx.T@(xx*(pr*(1-pr))[:,None])
                if np.linalg.matrix_rank(retained)<len(co):
                    break
                step = np.linalg.solve(retained, score)
                if abs(step).max()<1e-8 and abs(score).max()<1e-6:
                    fits.append(co+step)
                    break
                co = co+step
            if len(fits)!=k+1:
                raise ValueError(f"{label}_{k}_delete_fit_failed")
        exact.append(variance(np.stack(fits)))
    alpha = params["multiple_testing"]["family_alpha"]
    se,half = combine(exact,counts,alpha)
    approx = combine(linear,counts,alpha)[1]
    return se, half, approx, [evidence(v,counts,s) for v,s in zip(np.array(exact).T,se)]


def fwl_delete(x, y, space, years, fixed, point, alpha):
    """按年去均值，删除空间块或交叉单元时重算留存年份均值。目标为第一列降水。"""
    if not np.array_equal(years,fixed):
        raise ValueError("fixed_effect_cluster_mismatch")
    b,tg,c = groups(space,years)
    counts = [int(g.max())+1 for g in (b,tg,c)]
    if min(counts)<2:
        raise ValueError("insufficient_clusters")
    size = np.bincount(tg)
    A = x-(aggregate(x,tg)/size[:,None])[tg]
    z = y-(np.bincount(tg,weights=y)/size)[tg]
    coef,_,rank,_ = np.linalg.lstsq(A,z,rcond=None)
    if rank!=A.shape[1] or not np.isclose(coef[0],point,rtol=1e-8,atol=1e-8):
        raise ValueError("fwl_rank_or_estimate_mismatch")
    res = z-A@coef
    H = A.T@A
    # 每个交叉单元只隶属一个空间块和年份。整年删除无需修正其余年份均值。
    pos = np.unique(c,return_index=True)[1]
    cb,ct = b[pos],tg[pos]
    sx = aggregate(A,c)
    sr = np.bincount(c,weights=res)
    gram = np.stack([aggregate(A*v[:,None],c) for v in A.T],axis=1)
    score = aggregate(A*res[:,None],c)
    nleft = size[ct]-np.bincount(c)
    if np.any(nleft<=0):
        raise ValueError("empty_retained_year")
    adjusted = gram+sx[:,:,None]*sx[:,None,:]/nleft[:,None,None]
    adjusted_score = score+sx*(sr/nleft)[:,None]
    parts = []
    for label, g, loss, s in (("space",cb,adjusted,adjusted_score),
                               ("year",ct,gram,score),("cell",None,adjusted,adjusted_score)):
        if g is not None:
            loss = aggregate(loss.reshape(len(loss),-1),g).reshape(-1,*H.shape)
            s = aggregate(s,g)
        retained = H-loss
        if np.any(np.linalg.matrix_rank(retained)<len(coef)):
            raise ValueError(f"{label}_rank_deficient")
        change = np.linalg.solve(retained,s[...,None])[:,0,0]
        parts.append(variance(change))
    se, half = combine(parts,counts,alpha)
    return evidence(parts,counts,se),float(half)


def additive_half(x, y, space, fixed, alpha):
    """两种单向得分方差直接相加，仅作保守性对照。"""
    b, year, _ = groups(space, fixed)
    n = np.bincount(year)
    a = x-(aggregate(x,year)/n[:,None])[year]
    z = y-(np.bincount(year,weights=y)/n)[year]
    inv = np.linalg.pinv(a)
    score = inv[0]*(z-a@(inv@z))
    v = 0.
    for g in (b, year):
        sums = np.bincount(g,weights=score)
        v += (sums@sums)*len(sums)/(len(sums)-1)
    return float(t.ppf(1-alpha/2,min(b.max(),year.max()))*np.sqrt(v))
