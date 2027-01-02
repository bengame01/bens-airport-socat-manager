"""Cross-host pairing: source IDs are labels, target IDs are authoritative."""
import migration as m
import legacy_manager as legacy

POLICY="target_local_v1"

def plan(obj,target):
    src=m.validate_manifest(obj)
    orig=m.index({"schema":1,"ports":target["ids"]})
    merged=dict(orig)
    conflicts=[];actions=[]
    # Do not import any unselected or historical source index entries.
    for p,row in sorted(src["rules"].items(),key=lambda x:x[1]["id"]):
        existing=target["rules"].get(p)
        if existing is not None:
            if (p not in orig or existing["id"]!=orig[p] or
                existing["rule"]!=row["rule"] or
                existing["state"]["enabled"]!=row["state"]["enabled"]):
                conflicts.append(f"端口 {p} 現有設定／自啟狀態不同，拒絕覆蓋")
                continue
            actions.append({"id":orig[p],"source_id":row["id"],"port":int(p),
                "action":"SKIP_IDENTICAL","target_runtime_state":existing["state"]["active"]})
            continue
        if int(p) in target["occupied"]:
            conflicts.append(f"端口 {p} 已被其他服務監聽")
            continue
        if p not in merged:
            if len(merged)>=64512:
                conflicts.append("接收機固定編號已滿");continue
            merged[p]=len(merged)+1
        actions.append({"id":merged[p],"source_id":row["id"],"port":int(p),
            "action":"PREVIEW_NEW","rule":row["rule"],"unit_preview":legacy.render(row["rule"]),
            "desired_autostart_after_separate_approval":row["state"]["enabled"],
            "source_runtime_state":row["state"]["active"],"activation":"NOT_STARTED"})
    m.index({"schema":1,"ports":merged})
    return {"version":m.VERSION,"id_policy":POLICY,
        "status":"BLOCKED" if conflicts else "DRY_RUN_ONLY","source":src["source"],"target":target["label"],
        "selected_ids":src["selected_ids"],"conflicts":conflicts,"actions":actions,
        "target_before":{"index_sha256":target["index_sha256"],"inventory_sha256":target["inventory_sha256"],"ports":orig},
        "candidate_index":None if conflicts else {"schema":1,"ports":merged},
        "new_reserved_ports":[],"source_untouched":True,"production_ready":False,"applied":False,
        "warning":"跨機配對以接收機索引為準；只匯入選取規則。相同規則及自啟狀態保留接收機服務狀態、編號；不同配置拒絕覆蓋。"}
