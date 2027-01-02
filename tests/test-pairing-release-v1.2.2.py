"""All test rule/port data are synthetic. No systemd, DNS, or VPS writes."""
import copy, importlib.util, pathlib, queue, sys, tempfile, threading, unittest
from unittest.mock import patch
ROOT=pathlib.Path(__file__).resolve().parents[1]

TMP=tempfile.TemporaryDirectory()
SRC=ROOT/"releases/v1.2.2/source"
sys.path.insert(0,str(SRC))
import migration as m
import legacy_manager as legacy
import pairing_plan as pairing
import direct_transfer as direct
import restore_transaction as tx
import release_manager as release
from restore_lab import atomic

def make(root,label,ids,rows,occupied=()):
    root.mkdir(); (root/"config").mkdir();(root/"units").mkdir()
    atomic(root/"config"/"relay-ids.v1",m.encode({"schema":1,"ports":{str(p):i for p,i in ids.items()}}))
    states={}
    for p,host,enabled,active in rows:
        rule=legacy.rule(p,"4",host,80,"4")
        atomic(root/"config"/f"{p}.json",m.encode(rule))
        atomic(root/"units"/legacy.unit_name(p),legacy.render(rule).encode())
        states[str(p)]={"enabled":enabled,"active":active}
    atomic(root/"inventory.json",m.encode({"schema":1,"complete":True,"label":label,
        "occupied_tcp_ports":sorted(set(occupied)|{int(p) for p,s in states.items() if s["active"]=="active"}),"service_states":states}))
    return m.snapshot(root)

class Driver:
    def __init__(self,root):self.root=root;self.calls=[]
    def snapshot(self):return m.snapshot(self.root)
    def preflight(self,r):self.calls.append(("preflight",r["port"]))
    def reload(self):self.calls.append(("reload",None))
    def apply_state(self,r,path,enabled,active):
        p=r["port"];self.calls.append(("start",p))
        f=self.root/"inventory.json";inv=m.decode(f.read_bytes())
        inv["service_states"][str(p)]={"enabled":enabled,"active":active}
        if active=="active":inv["occupied_tcp_ports"].append(p);inv["occupied_tcp_ports"].sort()
        atomic(f,m.encode(inv))
    def stop_disable(self,r,path):
        p=r["port"];self.calls.append(("stop",p))
        f=self.root/"inventory.json";inv=m.decode(f.read_bytes())
        inv["service_states"].pop(str(p),None)
        if p in inv["occupied_tcp_ports"]:inv["occupied_tcp_ports"].remove(p)
        atomic(f,m.encode(inv))

class Test(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=pathlib.Path(self.tmp.name);self.target=self.root/"target"
        self.source=make(self.root/"source","SOURCE",{21002:1,21004:2,21006:3,21999:4,21008:5},
            [(21002,"two.example", "enabled","active"),(21004,"four.example","enabled","active"),(21006,"six.example","enabled","active"),(21008,"eight.example","enabled","active")])
        self.before=make(self.target,"TARGET",{21001:1,21002:2,21003:3,21004:4,21005:5,21006:6,21888:7},
            [(21002,"two.example","enabled","active"),(21004,"four.example","enabled","active"),(21006,"six.example","enabled","active")])
        self.obj=m.manifest(self.source,[1,2,3]);self.j=self.root/"journal";self.j.mkdir(mode=0o700);self.driver=Driver(self.target)
    def transaction(self,planner=pairing.plan):
        return tx.Transaction(self.target/"config",self.target/"units",self.j,self.root/"lock",self.driver,planner=planner)
    def test_duplicate_ids_skip(self):
        plan=pairing.plan(self.obj,self.before)
        self.assertEqual(plan["status"],"DRY_RUN_ONLY")
        self.assertEqual([(a["source_id"],a["id"],a["action"]) for a in plan["actions"]],[(1,2,"SKIP_IDENTICAL"),(2,4,"SKIP_IDENTICAL"),(3,6,"SKIP_IDENTICAL")])
        self.assertEqual(plan["candidate_index"]["ports"],self.before["ids"])
        self.assertEqual(m.plan(self.obj,self.before)["status"],"BLOCKED")
    def test_new_allocation_and_unselected_ids(self):
        plan=pairing.plan(m.manifest(self.source,[1,5]),self.before)
        self.assertEqual(plan["candidate_index"]["ports"],{**self.before["ids"],"21008":8})
        self.assertNotIn("21999",plan["candidate_index"]["ports"])
        self.assertEqual(plan["actions"][-1]["id"],8)
    def test_existing_target_reserved_id(self):
        source=make(self.root/"reserved","SOURCE",{21888:1},[(21888,"reserve.example","enabled","inactive")])
        self.assertEqual(pairing.plan(m.manifest(source),self.before)["actions"][0]["id"],7)
    def test_block_rule_change(self):
        snap=copy.deepcopy(self.before);snap["rules"]["21002"]["rule"]["host"]="other.example"
        self.assertEqual(pairing.plan(self.obj,snap)["status"],"BLOCKED")
    def test_block_autostart_change(self):
        snap=copy.deepcopy(self.before);snap["rules"]["21002"]["state"]["enabled"]="disabled"
        self.assertEqual(pairing.plan(self.obj,snap)["status"],"BLOCKED")
    def test_preserve_active_state(self):
        snap=copy.deepcopy(self.before);snap["rules"]["21002"]["state"]["active"]="inactive";snap["occupied"].remove(21002)
        self.assertEqual(pairing.plan(self.obj,snap)["actions"][0]["target_runtime_state"],"inactive")
    def test_block_occupied_unmanaged_port(self):
        snap=copy.deepcopy(self.before);snap["occupied"].append(21008)
        self.assertEqual(pairing.plan(m.manifest(self.source,[5]),snap)["status"],"BLOCKED")
    def test_new_transaction_preserves_existing(self):
        result=self.transaction().apply(m.manifest(self.source,[1,5]),self.before,confirmed=True)
        self.assertEqual(result["new_count"],1)
        self.assertEqual(self.driver.snapshot()["ids"]["21008"],8)
        self.assertEqual(self.driver.calls,[("preflight",21008),("reload",None),("start",21008)])
        for p,row in self.before["rules"].items():self.assertEqual(self.driver.snapshot()["rules"][p],row)
    def test_failure_rollback(self):
        def failure(stage):
            if stage=="state:21008":raise OSError("injected")
        with self.assertRaisesRegex(tx.JournalError,"ROLLED_BACK"):
            self.transaction().apply(m.manifest(self.source,[1,5]),self.before,confirmed=True,checkpoint=failure)
        self.assertEqual(self.driver.snapshot(),self.before)
        self.assertNotIn(("stop",21002),self.driver.calls)
    def test_crash_recover_new_policy(self):
        def crash(stage):
            if stage=="state:21008":raise tx.InjectedCrash()
        with self.assertRaises(tx.InjectedCrash):
            self.transaction().apply(m.manifest(self.source,[5]),self.before,confirmed=True,checkpoint=crash)
        self.assertEqual(self.transaction(m.plan).recover(),"ROLLED_BACK")
        self.assertEqual(self.driver.snapshot(),self.before)
    def test_old_strict_pending_journal_recovery(self):
        # Strict v1.2.1-compatible transaction on an empty receiver.
        root=self.root/"strict"
        old=make(root,"TARGET",{},[])
        driver=Driver(root)
        def crash(stage):
            if stage=="state:21002":raise tx.InjectedCrash()
        transaction=tx.Transaction(root/"config",root/"units",self.j,self.root/"lock",driver)
        with self.assertRaises(tx.InjectedCrash):
            transaction.apply(m.manifest(self.source,[1]),old,confirmed=True,checkpoint=crash)
        recovery=tx.Transaction(root/"config",root/"units",self.j,self.root/"lock",driver,planner=pairing.plan)
        self.assertEqual(recovery.recover(),"ROLLED_BACK")
        self.assertEqual(driver.snapshot(),old)
    def test_blocked_batch_writes_nothing(self):
        snap=copy.deepcopy(self.before);snap["occupied"].append(21008)
        with patch.object(release,"Transaction") as transaction,patch.object(release,"create_journal") as journal:
            with self.assertRaises(ValueError):
                release.restore(m.manifest(self.source,[1,5]),snap,write=True,planner=pairing.plan)
            transaction.assert_not_called();journal.assert_not_called()
    def test_rc_dry_run_writes_nothing(self):
        with patch.object(release,"Transaction") as transaction,patch.object(release,"create_journal") as journal:
            self.assertIsNone(release.restore(self.obj,self.before,write=False,planner=pairing.plan))
            transaction.assert_not_called();journal.assert_not_called()
    def test_production_noop_path_no_writes(self):
        import contextlib
        with patch.object(release,"locked",side_effect=contextlib.nullcontext),patch.object(release,"snapshot",return_value=self.before),patch.object(release,"Transaction") as transaction,patch.object(release,"create_journal") as journal:
            self.assertEqual(release.restore(self.obj,self.before,write=True,planner=pairing.plan)["status"],"NO_CHANGE")
            transaction.assert_not_called();journal.assert_not_called()
    def test_loopback_tls_receipt_from_old_sender(self):
        codes=queue.Queue();results=queue.Queue()
        def receiver():
            try:results.put(direct.receiver("127.0.0.1","127.0.0.1",0,lambda:self.before,codes.put,ttl=10,allow_ephemeral=True,planner=pairing.plan))
            except BaseException as e:results.put(e)
        th=threading.Thread(target=receiver,daemon=True);th.start()
        spec=importlib.util.spec_from_file_location("old_sender",ROOT/"releases/v1.2.0/source/direct_transfer.py")
        old=importlib.util.module_from_spec(spec);spec.loader.exec_module(old)
        rec=old.sender(codes.get(timeout=5),self.source,[1,2,3],confirmed=True,ttl=10)
        th.join(12)
        self.assertEqual(results.get(timeout=1),rec)
        self.assertEqual(rec["status"],"DRY_RUN_ONLY");self.assertEqual(rec["identical_count"],3);self.assertFalse(rec["applied"])

class Navigation(unittest.TestCase):
    def test_zero_returns_without_action(self):
        with patch("builtins.input",return_value="0"),patch.object(release,"legacy_action") as action,patch.object(release,"receive") as receive,patch("builtins.print") as output:
            self.assertIsNone(release.menu(False))
            output.assert_any_call("0. 返回選單\n00. 退出")
            action.assert_not_called();receive.assert_not_called()
    def test_double_zero_exit_inside_toolkit(self):
        with patch.dict(release.os.environ,{"BOOS_TOOLKIT_NAV":"1"}),patch("builtins.input",return_value="00"),patch.object(release,"legacy_action") as action,patch.object(release,"receive") as receive:
            with self.assertRaises(SystemExit) as e:release.menu(False)
            self.assertEqual(e.exception.code,90)
            action.assert_not_called();receive.assert_not_called()
    def test_double_zero_exit_standalone(self):
        with patch.dict(release.os.environ,{},clear=True),patch("builtins.input",return_value="00"):
            with self.assertRaises(SystemExit) as e:release.menu(False)
            self.assertEqual(e.exception.code,0)

class StableMain(unittest.TestCase):
    def test_release_gate(self):
        import contextlib
        for path,args,expected in ((str(release.DEST),["--no-auto-update"],True),("/tmp/independent.pyz",[],False),(str(release.DEST),["--rc-readonly"],False)):
            with patch.object(release.sys,"argv",[path]+args),patch.object(release,"require_root"),patch.object(release,"locked",side_effect=contextlib.nullcontext),patch.object(release.legacy,"verified_rules",return_value=[]),patch.object(release.legacy,"sync_ids") as ids,patch.object(release.legacy,"configure_interactive_signals"),patch.object(release,"menu") as menu:
                release.main()
                menu.assert_called_once_with(expected)
                self.assertEqual(ids.called,expected)
    def test_auto_update_reexec_preserves_parent_environment(self):
        import contextlib
        candidate=("1.2.3","a"*64,"b"*40)
        with patch.object(release.sys,"argv",[str(release.DEST)]),patch.object(release,"require_root"),patch.object(release,"locked",side_effect=contextlib.nullcontext),patch.object(release.legacy,"verified_rules",return_value=[]),patch.object(release.legacy,"sync_ids"),patch.object(release.legacy,"configure_interactive_signals"),patch.object(release.legacy,"check_update",return_value=(candidate,"new")),patch.object(release,"upgrade",return_value=True) as upgrade,patch.object(release.os,"execv",side_effect=SystemExit(0)) as execv,patch.dict(release.os.environ,{"BOOS_TOOLKIT_NAV":"1"}):
            with self.assertRaises(SystemExit):release.main()
            upgrade.assert_called_once()
            execv.assert_called_once_with(release.sys.executable,[release.sys.executable,str(release.DEST),"--no-auto-update"])
            self.assertEqual(release.os.environ["BOOS_TOOLKIT_NAV"],"1")
if __name__=="__main__":unittest.main(verbosity=2)
