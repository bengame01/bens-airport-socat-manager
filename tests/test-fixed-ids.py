#!/usr/bin/env python3
"""Isolated tests: no real systemctl, config paths or network requests."""
import contextlib
import hashlib
import importlib.machinery
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("manager", str(ROOT / "socat-manager-dual"))
spec = importlib.util.spec_from_loader(loader.name, loader)
m = importlib.util.module_from_spec(spec)
loader.exec_module(m)

class FixedIds(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.paths = patch.multiple(m, CFG=root/"cfg", BACKUP=root/"backup", UNITS=root/"units")
        self.paths.start()
        self.addCleanup(self.paths.stop)
        for d in (m.CFG, m.BACKUP, m.UNITS): d.mkdir()
        self.commands = patch.object(m, "run", return_value=subprocess.CompletedProcess([], 0, "active\n", ""))
        self.run = self.commands.start()
        self.addCleanup(self.commands.stop)
        self.capture = contextlib.redirect_stdout(io.StringIO())
        self.capture.__enter__()
        self.addCleanup(self.capture.__exit__, None, None, None)

    def relay(self, p, host="192.0.2.1"):
        rule = m.rule(p, "dual", host, 443, "4")
        m.config(p).write_text(json.dumps(rule))
        m.unit_path(p).write_text(m.render(rule))
        return rule

    def remove(self, p):
        m.config(p).unlink()
        m.unit_path(p).unlink()

    def test_migrate_preserves_old_ascending_numbers(self):
        self.relay(30000); self.relay(20000)
        before = {p:p.read_bytes() for p in [*m.CFG.glob("*.json"), *m.UNITS.glob("*")]}
        rows = m.list_rules(persist=True)
        self.assertEqual({i:r["port"] for i,r in rows.items()}, {1:20000,2:30000})
        self.assertEqual(before, {p:p.read_bytes() for p in before})
        self.assertTrue(all(call.args[1] in ("is-active","is-enabled") for call in self.run.call_args_list))

    def test_low_port_add_and_delete_never_renumber(self):
        self.relay(20000); self.relay(30000)
        m.list_rules(persist=True)
        self.relay(10000)
        self.assertEqual(m.list_rules(persist=True)[3]["port"], 10000)
        self.remove(20000)
        self.assertEqual(set(m.list_rules(persist=True)), {2,3})
        self.relay(25000)
        self.assertEqual(m.list_rules(persist=True)[4]["port"], 25000)
        self.relay(20000)
        self.assertEqual(m.list_rules(persist=True)[1]["port"], 20000)

    def test_readonly_preview_no_index_or_backup(self):
        self.relay(10000)
        self.assertEqual(m.list_rules(), {})
        self.assertFalse(m.id_path().exists())
        self.assertEqual(list(m.BACKUP.iterdir()), [])
        m.list_rules(persist=True)
        old = m.id_path().read_bytes()
        backups = list(m.BACKUP.iterdir())
        self.relay(9000)
        self.assertEqual(set(m.list_rules()), {1})
        self.assertEqual(m.id_path().read_bytes(), old)
        self.assertEqual(list(m.BACKUP.iterdir()), backups)

    def test_corrupt_index_refuses_reallocation(self):
        m.id_path().write_text('{"schema":1,"ports":{"1024":1,"1025":1}}')
        before = m.id_path().read_bytes()
        with self.assertRaises(ValueError): m.sync_ids([1026], persist=True)
        self.assertEqual(m.id_path().read_bytes(), before)

    def test_duplicate_json_key_rejected(self):
        m.id_path().write_text('{"schema":1,"ports":{"1024":1,"1024":2}}')
        with self.assertRaises(ValueError): m.load_ids()

    def test_missing_index_with_backup_refuses_renumber(self):
        m.sync_ids([20000], persist=True)
        m.id_path().unlink()
        with self.assertRaises(ValueError): m.sync_ids([30000], persist=True)

    def test_symlink_index_rejected(self):
        target=m.CFG/"other"; target.write_text("{}")
        m.id_path().symlink_to(target)
        with self.assertRaises(ValueError): m.load_ids()

    def test_mismatched_unit_not_selectable_and_existing_id_retained(self):
        self.relay(20000); self.relay(30000)
        m.list_rules(persist=True)
        m.unit_path(20000).write_text("unexpected")
        self.assertEqual(set(m.list_rules(persist=True)), {2})
        self.relay(20000)
        self.assertEqual(set(m.list_rules(persist=True)), {1,2})

    def test_gap_selection_targets_correct_rule(self):
        self.relay(20000); target=self.relay(30000)
        m.list_rules(persist=True)
        self.remove(20000)
        with patch.object(m, "check_update", return_value=(None,"offline")), patch.object(m,"act") as act, patch("builtins.input",side_effect=["7","1","7","2","0"]):
            m.interactive(auto_update=False)
        act.assert_called_once_with(30000,"delete",expected=target)

    def test_index_backup_checksum(self):
        m.sync_ids([30000], persist=True)
        snap=next(m.BACKUP.iterdir())
        for line in (snap/"SHA256SUMS").read_text().splitlines():
            digest,name=line.split("  ",1)
            self.assertEqual(hashlib.sha256((snap/name).read_bytes()).hexdigest(),digest)

    def test_update_mismatch_never_executes_installer(self):
        with patch.object(m,"download_update",return_value=b"wrong"), patch.object(m.subprocess,"run") as run:
            self.assertFalse(m.upgrade(("1.1.17","0"*64,"a"*40),"candidate"))
            run.assert_not_called()

    def test_installer_embeds_manager_exactly(self):
        installer=(ROOT/"install-dual.sh").read_text()
        embed=installer.split("cat <<'DUAL_SOURCE'\n",1)[1].split("\nDUAL_SOURCE",1)[0]+"\n"
        self.assertEqual(embed,(ROOT/"socat-manager-dual").read_text())
        subprocess.run(["bash","-n",str(ROOT/"install-dual.sh")],check=True)
        self.assertEqual(subprocess.check_output(["bash",str(ROOT/"install-dual.sh"),"--version"],text=True).strip(),m.VERSION)

if __name__ == "__main__": unittest.main(verbosity=2)
