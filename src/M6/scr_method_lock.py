"""脚本名：scr_method_lock.py（M6 · 主研究区方法证据检查）。

功能：核验已读取的主研究区方法门槛、科学设置与目标有效年方案。
作者：Codex。版本：2026-11-30。输入：主运行身份、回执、门表及两套配置。
输出：方法证据摘要；文件真实性与冻结身份须由调用方另行核验。
运行：由统一入口集成后调用；不读取或继承空间产物。
"""
from src.M6.scr_denoise_lai import method_identity
from hashlib import sha256
from pathlib import Path
import json
import csv
import yaml


def method_name(params):
    """生成已登记候选名；不接受关闭方法作为候选锁。"""
    cfg=params["lai"]["denoise"]
    identity=method_identity(params)
    if identity["denoise_method"]=="whittaker":return f"whittaker_{cfg['whittaker_lambda']}"
    if identity["denoise_method"]=="local_sg":return f"local_sg_{cfg['sg_window']}"
    raise ValueError("方法锁需要已登记的降噪候选。")


def scientific_settings(params, *, validation_source_none=False):
    """提取候选选择与暴露定义的共同设置，不包含研究区空间数据。"""
    lai=params["lai"]
    names=("denoise","denoise_validation","mask_version","qc_version","scale_factor","window_years",
           "main_requires_full","annual_time_cover_min","annual_space_cover_min","complete_years","exposure_years",
           "base_method","trend_method","no_future_fill")
    values={name:lai[name] for name in names}
    if validation_source_none:
        # 候选由门表锁定；none验证运行的当前生产方法和默认参数不决定候选枚举。
        values["denoise"]={key:value for key,value in lai["denoise"].items()
                           if key not in {"method","whittaker_lambda","sg_window"}}
    return dict(lai=values,random=params["random"],block_km=params["block"]["km"],
                relaxed_years=params["sensitivity"]["lai"]["relaxed_valid_years"],
                study_area=params["study_area"],grid=params["grid"],time=params["time"],clim=params["clim"],
                phenology=params["phenology"],mask=params["mask"],native_era5land=params["native_era5land"])


def check_primary_method_evidence(record, receipt, gate, primary_params, target_params, *, product, code_hash, required_years):
    """检查已验真证据的内容；不得以此函数替代文件哈希及回执链验证。"""
    if (record.get("study_area")!="loess_plateau" or not record.get("run_id")
            or record.get("study_area_audit",{}).get("formal_release") is not True
            or record.get("product_combo")!=product or record.get("code_hash")!=code_hash):
        raise ValueError("主评价研究区、边界、产品或代码身份不符合方法锁要求。")
    if receipt.get("module_id")!="M6" or receipt.get("run_id")!=record["run_id"] or receipt.get("status")!="passed":
        raise ValueError("主评价M6回执未通过或运行身份不一致。")
    source_none=primary_params["lai"]["denoise"]["method"]=="none"
    if not primary_params["lai"].get("denoise_validation",{}).get("enabled",False):
        raise ValueError("主评价未启用候选验证，不能作为方法锁证据。")
    if scientific_settings(primary_params,validation_source_none=source_none)!=scientific_settings(target_params,validation_source_none=source_none):
        raise ValueError("主评价与目标运行的候选、质量规则或验证设置不一致。")
    name=method_name(target_params)
    full=target_params["lai"]["main_requires_full"]
    relaxed=target_params["sensitivity"]["lai"]["relaxed_valid_years"]
    if required_years not in {full,relaxed}:raise ValueError("方法锁有效年方案未登记。")
    selected=[row for row in gate if row.get("valid_years_required")==full and row.get("split")=="development"
              and row.get("phase")=="selection" and row.get("release_status")=="selected_awaiting_validation"]
    if len(selected)!=1 or selected[0].get("candidate")!=name:
        raise ValueError("主评价必须锁定唯一且匹配的候选方法。")
    requirements=[(full,"development","selection","selected_awaiting_validation"),
                  (full,"validation","selection","validated_awaiting_holdout"),
                  (full,"holdout","evaluation","passed")]
    if required_years!=full:
        requirements += [(required_years,"development","selection","selected_awaiting_validation"),
                         (required_years,"validation","selection","validated_awaiting_holdout"),
                         (required_years,"holdout","evaluation","passed")]
    for years,split,phase,status in requirements:
        matching=[row for row in gate if row.get("candidate")==name and row.get("valid_years_required")==years
                  and row.get("split")==split and row.get("phase")==phase]
        if (len(matching)!=1 or matching[0].get("release_status")!=status
                or matching[0].get("preliminary_pass") is not True or matching[0].get("synthetic_pass") is not True):
            raise ValueError("主评价方法锁缺少匹配方案的完整开发、验证与留出证据。")
    return dict(candidate=name,primary_run_id=record["run_id"],primary_code_hash=code_hash,
                product_combo=product,valid_years_required=required_years,method_identity=method_identity(target_params))


def load_primary_method_evidence(root, lock, target_params, *, product, code_hash, required_years):
    """核对固定哈希、M0身份和M6冻结回执，再检查主评价方法证据内容。"""
    import pyarrow.parquet as pq
    from src.M1.scr_audit_era5land import digest
    from workflow.inherit_upstream import validate_receipt_chain
    from workflow.run_module import validate_alias

    root=Path(root).resolve()
    alias=validate_alias(lock["source_alias"])
    def checked(path, expected):
        path=path.resolve()
        if not path.is_relative_to(root) or not path.is_file() or digest(path)!=expected:
            raise ValueError("主评价方法证据文件不存在、越界或哈希不符。")
        return path
    protocol=checked(root/target_params["output"]["outputs"]/alias/"protocol_freeze.json",lock["protocol_sha256"])
    record=json.loads(protocol.read_bytes())
    if record.get("run_alias")!=alias or record.get("run_id")!=lock["source_run_id"]:
        raise ValueError("主评价方法证据运行别名或身份不一致。")
    index_path=(root/"metadata/run_index.csv").resolve()
    if not index_path.is_relative_to(root) or not index_path.is_file():
        raise ValueError("主评价运行登记缺失或越界。")
    with index_path.open(encoding="utf-8-sig",newline="") as stream:
        registrations=[row for row in csv.DictReader(stream) if row.get("run_alias")==alias]
    if len(registrations)!=1 or registrations[0].get("run_id")!=record["run_id"]:
        raise ValueError("主评价M0运行登记不唯一或身份不一致。")
    m0_path=checked(root/target_params["output"]["logs"]/alias/"module_io_M0.json",lock["m0_receipt_sha256"])
    m0=json.loads(m0_path.read_bytes())
    output_matches=[item for item in m0.get("output_files",[]) if item.get("path")==protocol.relative_to(root).as_posix()]
    if (m0.get("module_id")!="M0" or m0.get("status")!="passed" or m0.get("run_id")!=record["run_id"]
            or len(output_matches)!=1 or output_matches[0].get("sha256")!=lock["protocol_sha256"]):
        raise ValueError("主评价M0回执或冻结身份不一致。")
    for item in m0["output_files"]:
        checked(root/item["path"],item["sha256"])
    boundary_inputs=record.get("study_area_audit",{}).get("external_input_sha256",{})
    if not boundary_inputs:raise ValueError("主评价边界缺少原始输入哈希。")
    for path,expected in boundary_inputs.items():
        checked(root/path,expected)
    receipt_path=checked(root/target_params["output"]["logs"]/alias/"module_io_M6.json",lock["m6_receipt_sha256"])
    receipt=validate_receipt_chain(root,receipt_path,"M6",target_params,digest)
    if receipt.get("execution_mode")=="inherited_readonly":
        raise ValueError("主评价方法锁不接受继承的M6空间链回执。")
    if not receipt.get("input_files"):raise ValueError("主评价M6回执缺少输入证据。")
    for item in receipt["input_files"]:
        checked(root/item["path"],item["sha256"])
    matches=[entry for entry in receipt["output_files"] if Path(entry["path"]).name=="lai_denoise_gate.parquet"]
    if len(matches)!=1 or matches[0]["sha256"]!=lock["gate_sha256"]:
        raise ValueError("主评价M6回执缺少唯一匹配的方法门表。")
    gate_path=checked(root/matches[0]["path"],lock["gate_sha256"])
    expected_gate=(root/target_params["output"]["frozen"]/"downstream"/alias/"M6"/"lai_denoise_gate.parquet").resolve()
    if gate_path!=expected_gate:
        raise ValueError("主评价方法门表不属于该别名的M6冻结目录。")
    config_key=lock["source_config_path"]
    config_path=(root/config_key).resolve()
    if not config_path.is_relative_to(root) or config_path.relative_to(root).as_posix()!=config_key:
        raise ValueError("主评价配置路径越界或不规范。")
    config_text=record.get("input_snapshot",{}).get(config_key)
    expected_config=record.get("input_sha256",{}).get(config_key)
    if not isinstance(config_text,str) or sha256(config_text.encode("utf-8")).hexdigest()!=expected_config:
        raise ValueError("主评价配置快照与冻结哈希不一致。")
    try:
        primary_params=yaml.safe_load(config_text)
        gate=pq.read_table(gate_path).to_pylist()
    except (yaml.YAMLError, OSError, ValueError) as error:
        raise ValueError("主评价配置快照或方法门表无法读取。") from error
    evidence=check_primary_method_evidence(record,receipt,gate,primary_params,target_params,
        product=product,code_hash=code_hash,required_years=required_years)
    return {**evidence,"source_alias":alias,"protocol_sha256":lock["protocol_sha256"],
            "m0_receipt_sha256":lock["m0_receipt_sha256"],
            "m6_receipt_sha256":lock["m6_receipt_sha256"],"gate_sha256":lock["gate_sha256"]}


def resolve_rectangle_method_lock(root,plan,params,code_hash):
    """矩形候选须固定主评价；同区域候选可显式选择复用主评价证据。"""
    area=plan.get("study_area","rectangle")
    if params["lai"].get("denoise",{}).get("method","none")=="none":
        return None
    lock=params["lai"].get("method_lock")
    if area=="loess_plateau" and lock is None:return None
    if area not in {"rectangle","loess_plateau"}:raise ValueError("方法锁研究区未登记。")
    if not isinstance(lock,dict):raise ValueError("矩形降噪需要固定的黄土高原主评价方法证据。")
    if lock.get("source_alias")==plan.get("run_alias"):raise ValueError("方法锁来源不能是当前运行别名。")
    required=(params["sensitivity"]["lai"]["relaxed_valid_years"] if plan.get("variant")=="lai_four_of_five"
              else params["lai"]["main_requires_full"])
    return load_primary_method_evidence(root,lock,params,product=plan["product_combo"],code_hash=code_hash,
                                        required_years=required)


def verify_reusable_validation(source_series, source_manifest, source_eligibility,
                               target_series, target_manifest, target_eligibility):
    """比较同区域严格QA样本、空间清单和生产原始资格；不因重排而改变结果。"""
    def index(rows, fields, label):
        result={}
        for row in rows:
            key=tuple(row.get(field) for field in fields)
            if any(value is None for value in key) or key in result:
                raise ValueError(f"同区域验证证据的{label}身份缺失或重复。")
            result[key]=row
        return result
    for original,current,fields,label in (
        (source_series,target_series,("sample_id","year"),"年度序列"),
        (source_manifest,target_manifest,("sample_id",),"像元清单")):
        if index(original,fields,label)!=index(current,fields,label):
            raise ValueError(f"同区域验证证据的{label}与当前输入不一致。")
    if source_eligibility!=target_eligibility:
        raise ValueError("同区域验证证据的原始格点年资格不一致。")


def load_reusable_validation(root, lock, params, target_series, target_manifest, target_eligibility, *, phenology_mode):
    """只读同区域已冻结验证表，逐项核对当前验证输入后返回证据。"""
    import pyarrow.parquet as pq
    from src.M1.scr_audit_era5land import digest
    from src.M6.scr_validate_denoise import production_year_eligibility
    from workflow.inherit_upstream import validate_receipt_chain
    from workflow.run_module import validate_alias
    root=Path(root).resolve();alias=validate_alias(lock["source_alias"])
    receipt_path=(root/params["output"]["logs"]/alias/"module_io_M6.json").resolve()
    if (not receipt_path.is_relative_to(root) or not receipt_path.is_file()
            or digest(receipt_path)!=lock["m6_receipt_sha256"]):
        raise ValueError("同区域验证来源M6回执不存在或哈希不符。")
    receipt=validate_receipt_chain(root,receipt_path,"M6",params,digest)
    if (receipt.get("module_id")!="M6" or receipt.get("run_id")!=lock["source_run_id"]
            or receipt.get("status")!="passed" or receipt.get("execution_mode")=="inherited_readonly"):
        raise ValueError("同区域验证来源M6身份或状态不符。")
    directory=(root/params["output"]["frozen"]/"downstream"/alias/"M6").resolve()
    def table(name):
        path=(directory/f"{name}.parquet").resolve()
        if not path.is_relative_to(root):raise ValueError("同区域验证来源路径越界。")
        expected=path.relative_to(root).as_posix()
        entries=[item for item in receipt["output_files"] if item.get("path")==expected]
        if len(entries)!=1 or not path.is_file() or digest(path)!=entries[0].get("sha256"):
            raise ValueError(f"同区域验证来源表缺失或哈希不符：{name}")
        return pq.read_table(path).to_pylist(),entries[0]["sha256"]
    source_series,series_hash=table("lai_validation_series")
    source_manifest,manifest_hash=table("lai_validation_manifest")
    source_annual,annual_hash=table("vegetation_grid_year")
    validation,validation_hash=table("lai_denoise_validation")
    gate,gate_hash=table("lai_denoise_gate")
    if gate_hash!=lock["gate_sha256"]:raise ValueError("同区域验证门表与方法锁不符。")
    eligibility=production_year_eligibility(source_annual,params,phenology_mode=phenology_mode)
    verify_reusable_validation(source_series,source_manifest,eligibility,target_series,target_manifest,target_eligibility)
    hashes=dict(lai_validation_series=series_hash,lai_validation_manifest=manifest_hash,
                vegetation_grid_year=annual_hash,lai_denoise_validation=validation_hash,lai_denoise_gate=gate_hash)
    evidence=[dict(path=receipt_path.relative_to(root).as_posix(),sha256=lock["m6_receipt_sha256"])]
    evidence.extend(dict(path=(directory/f"{name}.parquet").relative_to(root).as_posix(),sha256=value)
                    for name,value in hashes.items())
    return validation,gate,dict(source_alias=alias,series_sha256=series_hash,manifest_sha256=manifest_hash,
        annual_sha256=annual_hash,validation_sha256=validation_hash,gate_sha256=gate_hash,input_files=evidence)


def verify_reuse_provenance(root, lock, params, proof, target_inputs):
    """核对冻结来源证据及全量原始文件身份；返回须加入目标回执的输入。"""
    from src.M1.scr_audit_era5land import digest
    from workflow.inherit_upstream import validate_receipt_chain
    from workflow.run_module import validate_alias
    root=Path(root).resolve();alias=validate_alias(lock["source_alias"])
    if not isinstance(proof,dict) or proof.get("source_alias")!=alias:
        raise ValueError("同区域验证复用来源身份不一致。")
    receipt_path=(root/params["output"]["logs"]/alias/"module_io_M6.json").resolve()
    if (not receipt_path.is_relative_to(root) or not receipt_path.is_file()
            or digest(receipt_path)!=lock["m6_receipt_sha256"]):
        raise ValueError("同区域验证来源回执哈希不符。")
    receipt=validate_receipt_chain(root,receipt_path,"M6",params,digest)
    if receipt.get("run_id")!=lock["source_run_id"] or receipt.get("status")!="passed":
        raise ValueError("同区域验证来源回执身份或状态不符。")
    directory=(root/params["output"]["frozen"]/"downstream"/alias/"M6").resolve()
    names=("lai_validation_series","lai_validation_manifest","vegetation_grid_year",
           "lai_denoise_validation","lai_denoise_gate")
    expected=[dict(path=receipt_path.relative_to(root).as_posix(),sha256=lock["m6_receipt_sha256"])]
    for name in names:
        path=(directory/f"{name}.parquet").resolve()
        if not path.is_relative_to(root):raise ValueError("同区域验证来源路径越界。")
        relative=path.relative_to(root).as_posix()
        matches=[item for item in receipt["output_files"] if item.get("path")==relative]
        if len(matches)!=1:raise ValueError(f"同区域验证来源表登记不唯一：{name}")
        expected.append(dict(path=relative,sha256=matches[0]["sha256"]))
    if proof.get("input_files")!=expected or expected[-1]["sha256"]!=lock["gate_sha256"]:
        raise ValueError("同区域验证复用证据与来源回执不一致。")
    def raw_files(items):
        result={}
        for item in items:
            path=(root/item["path"]).resolve()
            if path.is_relative_to(root/"data/raw"):
                key=path.relative_to(root).as_posix();value=item["sha256"]
                if key in result and result[key]!=value:raise ValueError("原始文件登记哈希冲突。")
                result[key]=value
        return result
    source_raw=raw_files(receipt.get("input_files",[]));target_raw=raw_files(target_inputs)
    if not source_raw or source_raw!=target_raw:
        raise ValueError("同区域验证来源与目标的原始文件身份不一致。")
    return expected
