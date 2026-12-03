"""降噪参数盲态选择、完整对照和边界失败门的合成测试。
作者：Codex。版本：2026-11-28。输入：合成像元；输出：pytest结果。
运行：python -m pytest tests/scr_check_denoise_validation.py。
"""
import json
import numpy as np
import pytest
from workflow.run_module import load_config, DEFAULT_CONFIG
from src.M6.scr_validate_denoise import audit_source_years, evaluate_series, split_block, abrupt_validation, run_blind_validation, validation_gate, stable_seed, mask_exact_gaps, paired_window_trend_errors, production_year_eligibility


def test_production_year_eligibility_does_not_depend_on_smoothing_success():
    params=load_config(DEFAULT_CONFIG)
    row=dict(grid_id="g",year=2005,vegetation_product="mcd15a3h",phenology_mode="dynamic",
             mask_version=params["lai"]["mask_version"],qc_version=params["lai"]["qc_version"],
             annual_valid=True,temporal_coverage=.8,spatial_coverage=.8,denoise_status="failed")
    assert production_year_eligibility([row],params,phenology_mode="dynamic")[("g",2005)] is True
    assert production_year_eligibility([dict(row,temporal_coverage=.6)],params,phenology_mode="dynamic")[("g",2005)] is False
    with pytest.raises(ValueError,match="资格重复"):
        production_year_eligibility([row,row],params,phenology_mode="dynamic")


def test_four_of_five_trend_uses_actual_years_and_shared_original_support():
    base=[];candidate=[]
    for year in range(2003,2008):
        t=year-2003
        common=dict(sample_id="p",grid_id="g",block_id="b",year=year,gap_slots=1,mask_fraction=.1,
                    reference_annual=2.*t,status="passed")
        base.append(dict(common,estimated_annual=2.5*t))
        candidate.append(dict(common,estimated_annual=3.*t))
    base[2].update(status="reference_coverage_failed",reference_annual=None,estimated_annual=None)
    candidate[2].update(status="reference_coverage_failed",reference_annual=None,estimated_annual=None)
    original={("g",year):year!=2005 for year in range(2003,2008)}
    settings=dict(width=5,required_years=4,year_bounds=(2003,2007),original_eligibility=original)
    rows=paired_window_trend_errors(base,candidate,**settings)
    assert len(rows)==1 and rows[0]["valid_years"]==[2003,2004,2006,2007]
    assert rows[0]["baseline_error"]==.5 and rows[0]["candidate_error"]==1.
    assert paired_window_trend_errors(base,candidate,**{**settings,"required_years":5})==[]
    # 原始QA合格但严格参考缺失，不是允许缺少的原始年份。
    original["g",2005]=True
    assert paired_window_trend_errors(base,candidate,**settings)==[]
    # 原本合格的年份若候选失败，不允许通过减少该年份凑足4/5。
    base[2].update(status="passed",reference_annual=4.,estimated_annual=5.)
    candidate[2].update(status="failed",reference_annual=4.,estimated_annual=None)
    assert paired_window_trend_errors(base,candidate,**settings)==[]


def test_four_of_five_allows_originally_missing_window_end():
    base=[];candidate=[]
    for year in range(2003,2007):
        common=dict(sample_id="p",grid_id="g",block_id="b",year=year,gap_slots=1,mask_fraction=.1,
                    reference_annual=float(year),estimated_annual=float(year),status="passed")
        base.append(common);candidate.append(dict(common))
    original={("g",year):year!=2007 for year in range(2003,2008)}
    rows=paired_window_trend_errors(base,candidate,width=5,required_years=4,year_bounds=(2003,2007),original_eligibility=original)
    assert len(rows)==1 and rows[0]["window_end_year"]==2007 and rows[0]["candidate_error"]==0


def test_trend_stratum_requires_same_cover_in_used_years():
    base=[dict(sample_id="p",grid_id="g",block_id="b",year=y,gap_slots=1,mask_fraction=.1,
               land_cover="forest" if y==2005 else "grass",reference_annual=float(y),
               estimated_annual=float(y),status="passed") for y in range(2003,2008)]
    candidate=[dict(row) for row in base]
    eligible={("g",year):year!=2005 for year in range(2003,2008)}
    settings=dict(width=5,required_years=4,year_bounds=(2003,2007),original_eligibility=eligible)
    assert paired_window_trend_errors(base,candidate,**settings)[0]["land_cover"]=="grass"
    eligible["g",2005]=True
    assert paired_window_trend_errors(base,candidate,**settings)[0]["land_cover"] is None


def test_four_year_gate_has_separate_evidence_from_five_year_gate():
    params=load_config(DEFAULT_CONFIG)
    params["lai"]["denoise_validation"]["bootstrap_n"]=20
    rows=[]
    for block in range(10):
        for year in range(2003,2008):
            original_valid=year!=2005
            common=dict(sample_id=f"p{block}",grid_id=f"g{block}",block_id=f"b{block}",land_cover="grass",
                year=year,split="validation",phase="selection",gap_slots=1,mask_fraction=.1,
                reference_annual=2. if original_valid else None,
                status="passed" if original_valid else "reference_coverage_failed")
            for candidate,factor in (("none",.1),("whittaker_1",.05)):
                error=factor*(year-2002) if original_valid else None
                rows.append(dict(common,candidate=candidate,annual_error=error,
                                 estimated_annual=2.+error if original_valid else None))
    original={(f"g{block}",year):year!=2005 for block in range(10) for year in range(2003,2008)}
    four=next(r for r in validation_gate(rows,params,required_years=4,original_eligibility=original) if r["candidate"]=="whittaker_1")
    five=next(r for r in validation_gate(rows,params,required_years=5,original_eligibility=original) if r["candidate"]=="whittaker_1")
    assert four["preliminary_pass"] and four["valid_years_required"]==4
    assert not five["preliminary_pass"] and five["trend_rmse"] is None


def test_masked_gaps_have_exact_lengths_and_do_not_extend_original_gaps():
    valid=np.ones(92,dtype=bool);valid[40:43]=False
    for gap in (1,2,4):
        for fraction in (.1,.2,.3):
            hidden,target=mask_exact_gaps(valid,gap,fraction,np.random.default_rng(19))
            assert hidden is not None and target<=hidden.sum()<target+gap
            combined=~valid | hidden
            transitions=np.diff(np.r_[False,combined,False].astype(int))
            runs=list(zip(np.flatnonzero(transitions==1),np.flatnonzero(transitions==-1)))
            assert all(end-start==gap for start,end in runs if hidden[start:end].any())
            assert np.all(valid[hidden])


def test_unavailable_exact_mask_retains_all_candidate_failure_rows():
    params=load_config(DEFAULT_CONFIG)
    params["lai"]["denoise_validation"].update(gap_lengths=[4],masking_fractions=[.3])
    data=records(params,"development",[2003])
    data[0]["raw_values"]=json.dumps(([20,20,255]*6)+[20,20])
    # 调整覆盖门使本测试专门检查无法构造4槽位缺口，而非原始覆盖不足。
    params["lai"]["annual_time_cover_min"]=.5
    rows=evaluate_series(data,params)
    assert len(rows)==8 and all(row["status"]=="mask_unavailable" for row in rows)
    assert all(row["annual_error"] is None and row["n_hidden_requested"]>0 and row["n_failed_slots"] is None for row in rows)


def test_reference_coverage_loss_is_audited_but_not_attributed_to_candidate():
    params=load_config(DEFAULT_CONFIG)
    params["lai"]["denoise_validation"].update(gap_lengths=[1],masking_fractions=[.1],bootstrap_n=2)
    data=records(params,"development",[2003])
    data[0]["raw_values"]=json.dumps([20]*4+[255]*16)
    rows=evaluate_series(data,params)
    assert len(rows)==8
    assert all(r["status"]=="reference_coverage_failed" and r["reference_temporal_coverage"]==.2 for r in rows)
    gate=next(r for r in validation_gate(rows,params,split="development") if r["candidate"]=="whittaker_1")
    assert gate["n_reference_ineligible"]==1 and gate["n_requested"]==0 and not gate["preliminary_pass"]


def test_masked_coverage_cannot_be_restored_by_smoothing():
    params=load_config(DEFAULT_CONFIG)
    params["lai"]["denoise_validation"].update(gap_lengths=[1],masking_fractions=[.2],bootstrap_n=2)
    data=records(params,"development",[2003])
    data[0]["raw_values"]=json.dumps([20]*16+[255]*4)
    rows=evaluate_series(data,params)
    assert len(rows)==8 and all(row["reference_temporal_coverage"]==.8 for row in rows)
    assert all(row["masked_temporal_coverage"]==.6 and row["status"]=="masked_coverage_failed" for row in rows)
    assert all(row["estimated_annual"] is None and row["n_failed_slots"] is None for row in rows)
    gate=next(row for row in validation_gate(rows,params,split="development") if row["candidate"]=="whittaker_1")
    assert gate["n_requested"]==1 and gate["n_paired"]==0 and gate["computable_fraction"]==0


def records(params, split, years):
    block = next(str(i) for i in range(1000) if split_block(str(i),params)==split)
    return [dict(sample_id="g:h00v00:0",grid_id="g",block_id=block,land_cover="grass",year=year,
        raw_values=json.dumps((20+np.arange(20)*.5+(year-2003)).tolist()),
        pentad_weights=json.dumps([[[i,4]] for i in range(20)]),active_pentads=json.dumps(list(range(20))))
        for year in years]


def manifest(row):
    return [dict(sample_id=row["sample_id"],grid_id=row["grid_id"],block_id=row["block_id"],
                 land_cover=row["land_cover"],tile="h00v00",pixel_id=0,area_m2=1.)]


def test_masking_selection_uses_same_observations_and_reports_failures():
    params=load_config(DEFAULT_CONFIG)
    params["lai"]["denoise_validation"].update(gap_lengths=[1],masking_fractions=[.1],bootstrap_n=2)
    output=evaluate_series(records(params,"validation",[2003]),params)
    assert len(output)==8
    assert len({(r["reference_annual"],r["n_hidden"]) for r in output})==1
    assert all(r["n_failed_slots"]==r["n_failed_short"]+r["n_failed_rank"]+r["n_failed_numerical"] for r in output)
    none=next(r for r in output if r["candidate"]=="none")
    assert none["n_hidden_predicted"]==0 and none["hidden_mae"] is None
    assert all(r["phase"]=="selection" for r in output)


def test_gate_rejects_missing_duplicate_or_mismatched_candidate_cases():
    params=load_config(DEFAULT_CONFIG)
    params["lai"]["denoise_validation"].update(gap_lengths=[1],masking_fractions=[.1],bootstrap_n=2)
    data=records(params,"validation",[2003,2004])
    rows=evaluate_series(data,params)
    target=next(i for i,row in enumerate(rows) if row["candidate"]=="whittaker_1")
    omitted=rows[:target]+rows[target+1:]
    with pytest.raises(ValueError,match="案例集合不一致"):
        validation_gate(omitted,params)
    with pytest.raises(ValueError,match="重复候选案例"):
        validation_gate(rows+[dict(rows[target])],params)
    mismatched=[dict(row) for row in rows]
    mismatched[target]["block_id"]="other"
    with pytest.raises(ValueError,match="参考身份不一致"):
        validation_gate(mismatched,params)
    mismatched=[dict(row) for row in rows]
    mismatched[target]["status"]="reference_coverage_failed"
    with pytest.raises(ValueError,match="参考资格不一致"):
        validation_gate(mismatched,params)


def test_source_audit_catches_common_missing_year_and_allows_original_invalid():
    params=load_config(DEFAULT_CONFIG)
    rows=records(params,"development",range(2003,2008))
    original={("g",year):True for year in range(2003,2008)}
    audit_source_years(rows,original,(2003,2007))
    missing=[row for row in rows if row["year"]!=2005]
    with pytest.raises(ValueError,match="缺少验证源像元"):
        audit_source_years(missing,original,(2003,2007))
    original["g",2005]=False
    audit_source_years(missing,original,(2003,2007))
    del original["g",2005]
    with pytest.raises(ValueError,match="生产年资格未知"):
        audit_source_years(missing,original,(2003,2007))
    with pytest.raises(ValueError,match="像元年重复"):
        audit_source_years(rows+[rows[0]],{("g",y):True for y in range(2003,2008)},(2003,2007))


def test_source_audit_is_enforced_before_development_scoring():
    params=load_config(DEFAULT_CONFIG)
    data=records(params,"development",[2003,2004,2006,2007])
    original={("g",year):True for year in range(2003,2008)}
    with pytest.raises(ValueError,match="缺少验证源像元"):
        run_blind_validation(data,params,study_area="loess_plateau",original_eligibility=original,sample_manifest=manifest(data[0]))


def test_manifest_detects_pixel_absent_for_entire_stage():
    params=load_config(DEFAULT_CONFIG)
    data=records(params,"development",range(2003,2008))
    original={("g",year):True for year in range(2003,2008)}
    roster=manifest(data[0])
    roster.append({**roster[0],"sample_id":"g:h00v00:1","pixel_id":1})
    with pytest.raises(ValueError,match="缺少验证源像元"):
        run_blind_validation(data,params,study_area="loess_plateau",original_eligibility=original,sample_manifest=roster)
    with pytest.raises(ValueError,match="不在独立清单"):
        run_blind_validation(data,params,study_area="loess_plateau",original_eligibility=original,sample_manifest=[])
    with pytest.raises(ValueError,match="清单的身份或面积无效"):
        run_blind_validation(data,params,study_area="loess_plateau",original_eligibility=original,sample_manifest=roster+roster[:1])


def test_no_winner_means_holdout_unseen():
    params=load_config(DEFAULT_CONFIG)
    params["lai"]["denoise_validation"].update(gap_lengths=[1],masking_fractions=[.1],bootstrap_n=2,
                                                  synthetic_repetitions=2)
    data=(records(params,"development",range(2003,2008))+records(params,"validation",range(2003,2008))
          +records(params,"holdout",range(2008,2013)))
    output,gate=run_blind_validation(data,params,study_area="loess_plateau",original_eligibility={(r["grid_id"],r["year"]):True for r in data},sample_manifest=manifest(data[0]))
    assert gate and all(r["release_status"]!="passed" for r in gate)
    assert {r["phase"] for r in output}=={"selection"}
    assert {r["split"] for r in output}=={"development"}


def test_only_development_selects_candidate_and_failed_validation_stays_blind(monkeypatch):
    import src.M6.scr_validate_denoise as module
    monkeypatch.setattr(module,"audit_source_years",lambda *args: None)
    params=load_config(DEFAULT_CONFIG)
    series=(records(params,"development",[2003])+records(params,"validation",[2003])
            +records(params,"holdout",[2008]))
    accesses=[]
    def evaluate(items, params, *, allowed_candidates=None, report=None):
        split=split_block(items[0]["block_id"],params)
        accesses.append((split,allowed_candidates))
        return [{"split":split}]
    def gate(rows, params, *, split="validation", phase="selection",required_years=None,allowed_candidates=None,original_eligibility=None):
        if split=="development":
            return [dict(candidate="whittaker_1",preliminary_pass=True,trend_rmse=.1,annual_rmse=.1),
                    dict(candidate="whittaker_10",preliminary_pass=True,trend_rmse=.2,annual_rmse=.2)]
        return [dict(candidate="whittaker_1",preliminary_pass=False,trend_rmse=.3,annual_rmse=.3)]
    monkeypatch.setattr(module,"evaluate_series",evaluate)
    monkeypatch.setattr(module,"validation_gate",gate)
    monkeypatch.setattr(module,"abrupt_validation",lambda params:{
        "whittaker_1":{"synthetic_pass":True},"whittaker_10":{"synthetic_pass":True}})
    _,gates=module.run_blind_validation(series,params,study_area="loess_plateau",original_eligibility={},sample_manifest=[])
    assert accesses==[("development",None),("validation",{"none","whittaker_1"})]
    assert gates[-1]["release_status"]=="validation_failed"


def test_passed_validation_evaluates_only_locked_candidate_in_holdout(monkeypatch):
    import src.M6.scr_validate_denoise as module
    monkeypatch.setattr(module,"audit_source_years",lambda *args: None)
    params=load_config(DEFAULT_CONFIG)
    series=(records(params,"development",[2003])+records(params,"validation",[2003])
            +records(params,"holdout",[2008]))
    accesses=[]
    def evaluate(items, params, *, allowed_candidates=None, report=None):
        split=split_block(items[0]["block_id"],params)
        accesses.append((split,allowed_candidates))
        return [{"split":split}]
    def gate(rows, params, *, split="validation", phase="selection",required_years=None,allowed_candidates=None,original_eligibility=None):
        return [dict(candidate="whittaker_1",preliminary_pass=True,trend_rmse=.1,annual_rmse=.1)]
    monkeypatch.setattr(module,"evaluate_series",evaluate)
    monkeypatch.setattr(module,"validation_gate",gate)
    monkeypatch.setattr(module,"abrupt_validation",lambda params:{"whittaker_1":{"synthetic_pass":True}})
    _,gates=module.run_blind_validation(series,params,study_area="loess_plateau",original_eligibility={},sample_manifest=[])
    assert accesses==[("development",None),("validation",{"none","whittaker_1"}),
                      ("holdout",{"none","whittaker_1"})]
    assert gates[-1]["release_status"]=="passed"


def test_rectangle_cannot_independently_select_or_release_candidate(monkeypatch):
    import src.M6.scr_validate_denoise as module
    monkeypatch.setattr(module,"audit_source_years",lambda *args: None)
    params=load_config(DEFAULT_CONFIG)
    series=records(params,"development",[2003])+records(params,"holdout",[2008])
    calls=[]
    def evaluate(items, params, *, allowed_candidates=None, report=None):
        calls.append([item["year"] for item in items])
        return [{"split":"development"}]
    monkeypatch.setattr(module,"evaluate_series",evaluate)
    monkeypatch.setattr(module,"validation_gate",lambda rows,params,**kw:[
        dict(candidate="whittaker_1",preliminary_pass=True,trend_rmse=.1,annual_rmse=.1)])
    def no_synthetic(*args):
        raise AssertionError("矩形研究区不能独立选择候选")
    monkeypatch.setattr(module,"abrupt_validation",no_synthetic)
    _,gate=module.run_blind_validation(series,params,study_area="rectangle",original_eligibility={},sample_manifest=[])
    assert calls==[[2003]]
    assert gate[0]["release_status"]=="primary_area_lock_required"


def test_rectangle_uses_only_verified_locked_method_for_sensitivity(monkeypatch):
    import src.M6.scr_validate_denoise as module
    monkeypatch.setattr(module,"audit_source_years",lambda *args: None)
    params=load_config(DEFAULT_CONFIG);params["lai"]["denoise"]["method"]="whittaker"
    series=(records(params,"development",[2003])+records(params,"validation",[2003])
            +records(params,"holdout",[2008]))
    calls=[]
    def evaluate(items,params,*,allowed_candidates=None,report=None):
        calls.append(allowed_candidates)
        return [{"year":items[0]["year"]}]
    def gate(rows,params,*,split,phase,required_years,allowed_candidates,original_eligibility):
        return [dict(candidate="whittaker_10",split=split,phase=phase,valid_years_required=required_years)]
    monkeypatch.setattr(module,"evaluate_series",evaluate)
    monkeypatch.setattr(module,"validation_gate",gate)
    evidence=dict(candidate="whittaker_10",valid_years_required=4)
    _,gate_rows=module.run_blind_validation(series,params,study_area="rectangle",method_lock_evidence=evidence,original_eligibility={},sample_manifest=[])
    assert calls==[{"none","whittaker_10"}]*3
    assert len(gate_rows)==3 and all(r["release_status"]=="rectangle_sensitivity_only" for r in gate_rows)
    with pytest.raises(ValueError,match="不一致"):
        module.run_blind_validation(series,params,study_area="rectangle",method_lock_evidence={**evidence,"candidate":"whittaker_100"},original_eligibility={},sample_manifest=[])


def test_four_of_five_cannot_reuse_five_year_release_or_reselect(monkeypatch):
    import src.M6.scr_validate_denoise as module
    monkeypatch.setattr(module,"audit_source_years",lambda *args: None)
    params=load_config(DEFAULT_CONFIG)
    series=(records(params,"development",[2003])+records(params,"validation",[2003])
            +records(params,"holdout",[2008]))
    monkeypatch.setattr(module,"evaluate_series",lambda items,params,**kw:[{"year":items[0]["year"]}])
    def gate(rows,params,*,split="validation",phase="selection",required_years=None,allowed_candidates=None,original_eligibility=None):
        required=required_years or 5
        return [dict(candidate="whittaker_1",valid_years_required=required,
                     preliminary_pass=required==5,trend_rmse=.1,annual_rmse=.1)]
    monkeypatch.setattr(module,"validation_gate",gate)
    monkeypatch.setattr(module,"abrupt_validation",lambda params:{"whittaker_1":{"synthetic_pass":True}})
    _,gates=module.run_blind_validation(series,params,study_area="loess_plateau",original_eligibility={},sample_manifest=[])
    assert any(row["valid_years_required"]==5 and row["release_status"]=="passed" for row in gates)
    assert any(row["valid_years_required"]==4 and row["release_status"]=="development_failed" for row in gates)
    assert not any(row["valid_years_required"]==4 and row["release_status"]=="passed" for row in gates)
    assert {row["candidate"] for row in gates}=={"whittaker_1"}


def test_m7_gate_requires_matching_year_scheme_and_holdout():
    from workflow.run_downstream import candidate_gate_passed
    row=dict(candidate="whittaker_1",valid_years_required=5,split="holdout",phase="evaluation",release_status="passed")
    assert candidate_gate_passed([row],"whittaker_1",5)
    assert not candidate_gate_passed([row],"whittaker_1",4)
    assert not candidate_gate_passed([dict(row,split="validation")],"whittaker_1",5)
    assert not candidate_gate_passed([dict(row,valid_years_required=4,release_status="holdout_failed")],"whittaker_1",4)


def test_abrupt_synthetic_reproducible_and_flags_smoothed_jump():
    params=load_config(DEFAULT_CONFIG)
    params["lai"]["denoise_validation"]["synthetic_repetitions"]=5
    first=abrupt_validation(params)
    assert first==abrupt_validation(params)
    assert first["whittaker_1000"]["synthetic_pass"] is False


def test_abrupt_tail_gate_prevents_average_hiding_large_signal_loss(monkeypatch):
    import src.M6.scr_validate_denoise as module
    params=load_config(DEFAULT_CONFIG)
    params["lai"]["denoise_validation"]["synthetic_repetitions"]=20
    calls=[]
    def fitted(values, method):
        rep=len(calls)%20
        calls.append(rep)
        return np.r_[np.full(20,30.),np.full(20,50. if rep<2 else 70.)],{"n_failed":0}
    monkeypatch.setattr(module,"smooth_series",fitted)
    result=module.abrupt_validation(params)["none"]
    assert result["synthetic_jump_mae"]==2.
    assert result["synthetic_jump_error_tail"]==20.
    assert result["synthetic_pass"] is False


def test_stratum_with_all_failed_candidates_cannot_disappear_from_gate():
    params=load_config(DEFAULT_CONFIG)
    params["lai"]["denoise_validation"].update(computable_min=.90, bootstrap_n=20)
    rows=[]
    for land, count in (("grass",100),("forest",10)):
        for block in range(count):
            for year in range(2003,2008):
                reference=2.
                err=(year-2002)*.1
                common=dict(sample_id=f"{land}:{block}",grid_id=f"{land}:{block}",
                    block_id=f"{land}:{block}",land_cover=land,year=year,split="validation",
                    phase="selection",gap_slots=1,mask_fraction=.1,reference_annual=reference)
                rows.append(dict(common,candidate="none",estimated_annual=reference+err,annual_error=err))
                value=None if land=="forest" else err/2
                rows.append(dict(common,candidate="whittaker_1",annual_error=value,
                                 estimated_annual=None if value is None else reference+value))
    def gate(data):
        return next(r for r in validation_gate(data,params) if r["candidate"]=="whittaker_1")
    grass=gate([r for r in rows if r["land_cover"]=="grass"])
    assert grass["preliminary_pass"] and json.loads(grass["preliminary_failure_reasons"])==[]
    result=gate(rows)
    assert result["computable_fraction"] >= .90
    assert not result["preliminary_pass"]
    assert "stratum_failed" in json.loads(result["preliminary_failure_reasons"])
    forest=next(x for x in json.loads(result["strata_diagnostics"]) if x["land_cover"]=="forest")
    assert forest["n_requested_blocks"]==10 and forest["n_paired_blocks"]==0
    assert forest["n_trend_blocks"]==0 and forest["status"]=="not_passed"
    assert "insufficient_paired_blocks" in forest["failure_reasons"]
    # 只有一个森林块有结果时，也不能将其当成有十个评价块的可靠分层。
    for row in rows:
        if row["land_cover"]=="forest" and row["block_id"]=="forest:0" and row["candidate"]=="whittaker_1":
            row["annual_error"]=(row["year"]-2002)*.05
            row["estimated_annual"]=row["reference_annual"]+row["annual_error"]
    assert not gate(rows)["preliminary_pass"]
    # 年度覆盖十个块，但其中九个块只有四年，不能视为十个趋势评价块。
    for row in rows:
        if row["land_cover"]=="forest" and row["candidate"]=="whittaker_1":
            row["annual_error"]=(row["year"]-2002)*.05
            row["estimated_annual"]=row["reference_annual"]+row["annual_error"]
    sparse=[r for r in rows if not (r["land_cover"]=="forest" and r["block_id"]!="forest:0" and r["year"]==2003)]
    result=gate(sparse)
    forest=next(x for x in json.loads(result["strata_diagnostics"]) if x["land_cover"]=="forest")
    assert forest["n_paired_blocks"]==10 and forest["n_trend_blocks"]==1
    assert forest["status"]=="not_passed" and not result["preliminary_pass"]
    assert "insufficient_trend_blocks" in forest["failure_reasons"]


def test_zero_baseline_trend_rmse_is_not_five_percent_improvement():
    params=load_config(DEFAULT_CONFIG)
    params["lai"]["denoise_validation"]["bootstrap_n"]=20
    rows=[]
    for block in range(12):
        for year in range(2003,2008):
            common=dict(sample_id=f"p{block}",grid_id=f"g{block}",block_id=f"b{block}",
                land_cover="grass",year=year,split="validation",phase="selection",gap_slots=1,
                mask_fraction=.1,reference_annual=float(year-2000),status="passed")
            for candidate,error in (("none",1.),("whittaker_1",.98)):
                rows.append(dict(common,candidate=candidate,annual_error=error,
                                 estimated_annual=common["reference_annual"]+error))
    result=next(row for row in validation_gate(rows,params) if row["candidate"]=="whittaker_1")
    assert result["baseline_trend_rmse"]==0 and result["trend_rmse"]==0
    assert result["annual_rmse"]==pytest.approx(.98) and result["annual_improvement_ci_low"]>0
    assert not result["preliminary_pass"]
    reasons=json.loads(result["preliminary_failure_reasons"])
    assert "relative_improvement_below_min" in reasons and "bootstrap_improvement_not_supported" not in reasons


def test_block_bootstrap_matches_direct_paired_calculation():
    params=load_config(DEFAULT_CONFIG)
    params["lai"]["denoise_validation"]["bootstrap_n"]=30
    rows=[]
    for block in range(10):
        for year in range(2003,2008):
            base=.01*(block+1)*(year-2002)
            common=dict(sample_id=str(block),grid_id=str(block),block_id=f"{block:02}",land_cover="grass",
                        year=year,split="validation",phase="selection",gap_slots=1,mask_fraction=.1,reference_annual=2.)
            for candidate,error in (("none",base),("whittaker_1",base/2)):
                rows.append(dict(common,candidate=candidate,annual_error=error,estimated_annual=2.+error))
    result=next(r for r in validation_gate(rows,params) if r["candidate"]=="whittaker_1")
    rng=np.random.default_rng(stable_seed(params["random"]["seed"],"whittaker_1","validation","selection"))
    candidates=np.array([[r["annual_error"] for r in rows if r["candidate"]=="whittaker_1" and r["block_id"]==f"{i:02}"] for i in range(10)])
    baselines=2*candidates
    improvements=[]
    for _ in range(30):
        indexes=rng.integers(10,size=10)
        improvements.append(float(np.sqrt(np.mean(baselines[indexes]**2))-np.sqrt(np.mean(candidates[indexes]**2))))
    assert np.isclose(result["annual_improvement_ci_low"],np.quantile(improvements,.025))


def test_annual_rmse_gate_is_not_overwritten_by_final_trend_error():
    """趋势改善但年值稍变差时，整体不劣门应拒绝，即使分层退化未超过5%。"""
    params=load_config(DEFAULT_CONFIG)
    params["lai"]["denoise_validation"]["bootstrap_n"]=30
    rows=[]
    for block in range(10):
        for year in range(2003,2008):
            t=year-2002
            common=dict(sample_id=str(block),grid_id=str(block),block_id=f"{block:02}",land_cover="grass",
                year=year,split="validation",phase="selection",gap_slots=1,mask_fraction=.1,reference_annual=2.)
            for candidate,error in (("none",.1*t),("whittaker_1",.18+.05*t)):
                rows.append(dict(common,candidate=candidate,annual_error=error,estimated_annual=2.+error))
    result=next(row for row in validation_gate(rows,params) if row["candidate"]=="whittaker_1")
    baseline=np.array([.1*t for t in range(1,6)])
    candidate=np.array([.18+.05*t for t in range(1,6)])
    assert result["baseline_annual_rmse"]==pytest.approx(np.sqrt(np.mean(baseline**2)))
    assert result["annual_rmse"]==pytest.approx(np.sqrt(np.mean(candidate**2)))
    assert result["annual_rmse"]>result["baseline_annual_rmse"]
    assert result["trend_rmse"]<result["baseline_trend_rmse"]
    assert json.loads(result["strata_diagnostics"])[0]["status"]=="passed"
    assert not result["preliminary_pass"]


def test_trend_computability_uses_eligible_window_denominator():
    params=load_config(DEFAULT_CONFIG)
    params["lai"]["denoise_validation"]["bootstrap_n"]=20
    rows=[]
    for block in range(100):
        for year in range(2003,2008):
            t=year-2002
            common=dict(sample_id=str(block),grid_id=str(block),block_id=f"{block:03}",land_cover="grass",
                year=year,split="validation",phase="selection",gap_slots=1,mask_fraction=.1,reference_annual=2.)
            for candidate,error in (("none",.1*t),("whittaker_1",.05*t)):
                failed=candidate=="whittaker_1" and block<2 and year==2005
                rows.append(dict(common,candidate=candidate,annual_error=None if failed else error,
                                 estimated_annual=None if failed else 2.+error))
    result=next(row for row in validation_gate(rows,params) if row["candidate"]=="whittaker_1")
    assert result["computable_fraction"]==pytest.approx(.996)
    assert result["n_trend_requested"]==100 and result["n_trend_paired"]==98
    assert result["trend_computable_fraction"]==pytest.approx(.98)
    assert not result["preliminary_pass"]
