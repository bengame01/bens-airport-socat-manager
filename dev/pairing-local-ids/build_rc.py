#!/usr/bin/env python3
"""Build disposable v1.2.2-dev.2 source/zipapp, never install or start services."""
import argparse, hashlib, pathlib, shutil, zipapp
HERE=pathlib.Path(__file__).resolve().parent
ROOT=HERE.parents[1]
EXPECTED={
"target_preflight.py":"b2d5287685053aede0fb84d2ec31c8a6587dd10a",
"target_restore.py":"582b70a700ecad110efae9cae6698856b01fff06",
"restore_transaction.py":"f6fed3bbbf674af6ba1bfa2734d328b3e5d2f788",
"direct_transfer.py":"c49b6ca88c6741558415d7405905ebcd415e3b1a",
"capture_readonly.py":"a197be266e1224b8d96c84b6af8077541233ec06",
"migration.py":"271b48bee020d8382114342ee5766545bf9c766e",
"restore_lab.py":"ee293940b864605d8c580696dba6923704dadd57",
"legacy_manager.py":"7a20fbb375006ae6ebc77012ef766250361e829e",
"ip_discovery.py":"7bdb5cd7cc47471f223bb9e0fdb64b03fb001ac1",
"__main__.py":"423948e3211e60fbdb1a058f7db18e0b72641ed2",
"release_manager.py":"4d92dd3f65b9cdf2f5a7a23eaae95405379ab094"}

def build(output):
    output=pathlib.Path(output)
    # Create only a new isolated directory; refuse overwrite.
    sources={}
    for name,expected in EXPECTED.items():
        version="v1.2.1" if name=="release_manager.py" else "v1.2.0"
        data=(ROOT/"releases"/version/"source"/name).read_bytes()
        if hashlib.sha1(b"blob "+str(len(data)).encode()+b"\0"+data).hexdigest()!=expected:
            raise ValueError("base source mismatch: "+name)
        sources[name]=data.decode()
    def edit(file,old,new):
        if sources[file].count(old)!=1:raise ValueError("unexpected patch context: "+file)
        sources[file]=sources[file].replace(old,new,1)
    d="direct_transfer.py"
    edit(d,"on_manifest=None):","on_manifest=None,planner=m.plan):")
    edit(d,"result=m.plan(obj,fresh)","result=planner(obj,fresh)")
    edit(d,"for a in p[\"actions\"]:print(f'{a[\"id\"]}. TCP {a[\"port\"]}: {a[\"action\"]}')",
        """for a in p["actions"]:
        mapping=f' (來源 #{a["source_id"]} → 本機 #{a["id"]})' if "source_id" in a else ""
        print(f'{a["id"]}. TCP {a["port"]}: {a["action"]}'+mapping)""")
    t="restore_transaction.py"
    edit(t,"import migration as m","import migration as m\nimport pairing_plan")
    edit(t,"def __init__(self,cfg,units,journals,lock,driver):","def __init__(self,cfg,units,journals,lock,driver,planner=m.plan):\n        self.planner=planner")
    edit(t,'if m.plan(d["object"],d["before"])!=d["plan"] or d["plan"]["status"]!="DRY_RUN_ONLY":',
        'planner=pairing_plan.plan if d["plan"].get("id_policy")==pairing_plan.POLICY else m.plan\n        if planner(d["object"],d["before"])!=d["plan"] or d["plan"]["status"]!="DRY_RUN_ONLY":')
    edit(t,"plan=m.plan(obj,before)","plan=self.planner(obj,before)")
    r="release_manager.py"
    edit(r,"import migration as m","import migration as m\nimport pairing_plan")
    edit(r,'VERSION="1.2.1"','VERSION="1.2.2-dev.2"')
    edit(r,"def __init__(self,obj):\n        super().__init__(legacy.CFG,legacy.UNITS,JOURNAL,LOCK,Driver(obj))",
        "def __init__(self,obj,planner=m.plan):\n        super().__init__(legacy.CFG,legacy.UNITS,JOURNAL,LOCK,Driver(obj),planner=planner)")
    edit(r,"def restore(obj,before,*,write=False,confirm=input):\n    plan=m.plan(obj,before);direct.show_plan(plan)",
        "def restore(obj,before,*,write=False,confirm=input,planner=m.plan):\n    plan=planner(obj,before);direct.show_plan(plan)")
    edit(r,'    print("將新建中轉及開機自啟（按來源狀態），備份後執行，原機不變。")',
        '''    if planner is pairing_plan.plan and all(a["action"]=="SKIP_IDENTICAL" for a in plan["actions"]):
        with locked():
            if snapshot()!=before:raise ValueError("目標已改變，請重新預覽")
        print("NO_CHANGE：所有中轉已存在，保留本機固定編號及服務狀態。")
        return {"status":"NO_CHANGE","new_count":0,"selected_ids":plan["selected_ids"]}
    print("將新建中轉及開機自啟（按來源狀態），備份後執行，原機不變。")''')
    edit(r,"out=Transaction(obj).apply(obj,before,confirmed=True)","out=Transaction(obj,planner=planner).apply(obj,before,confirmed=True)")
    edit(r,"on_manifest=lambda obj,before,plan:received.append((obj,before)))","on_manifest=lambda obj,before,plan:received.append((obj,before)),planner=pairing_plan.plan)")
    edit(r,"restore(*received[0],write=write)","restore(*received[0],write=write,planner=pairing_plan.plan)")
    edit(r,'m.digest(m.read(DEST))!=pre.EXPECTED',
        'm.digest(m.read(DEST)) not in (pre.EXPECTED,"23b0d22a3ff177fbef89c75daf89a1ed469cf8e06a00cc3b4f905161eeddd577")')
    # Preserve a normal shell exit outside Toolkit; inside Toolkit 90 means
    # exit the whole parent menu. Keep the two input strings distinct.
    edit(r,'        print("0. 退出")','        print("0. 返回選單\\n00. 退出")')
    edit(r,'            if choice=="0":return','            if choice=="0":return\n            if choice=="00":raise SystemExit(90 if os.environ.get("BOOS_TOOLKIT_NAV")=="1" else 0)')
    # Development candidate must never be installed or mutate production, even
    # if someone manually renames the zipapp to the live manager path.
    edit(r,"write=installed and not args.rc_readonly","write=False  # candidate: production writes disabled")
    sources["pairing_plan.py"]=(HERE/"pairing_plan.py").read_text()
    for name,source in sources.items():compile(source,name,"exec")
    output.mkdir(mode=0o700,parents=False,exist_ok=False)
    for name,source in sources.items():(output/name).write_text(source)
    return output

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("output",type=pathlib.Path)
    args=p.parse_args()
    dest=build(args.output)
    archive=dest.with_suffix(".pyz")
    if archive.exists():raise ValueError("archive already exists")
    zipapp.create_archive(dest,archive,interpreter="/usr/bin/env python3",compressed=True)
    print(archive)
