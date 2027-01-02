#!/usr/bin/env python3
"""BOOS Legacy Import dev.1: strictly read-only live inventory and plan."""
import argparse
import collections
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import unittest

CFG = Path("/etc/bens-socat-dual")
PREFIX = "bens-socat-dual-"

def run(*args):
    return subprocess.run(args, check=True, capture_output=True, text=True,
                          timeout=25, env={**os.environ, "LC_ALL": "C"}).stdout

def unique(pairs):
    data = {}
    for k, v in pairs:
        if k in data:
            raise ValueError("duplicate JSON key")
        data[k] = v
    return data

def read_json(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 4*1024*1024:
        raise ValueError("unsafe or missing config: " + str(path))
    return json.loads(path.read_text(), object_pairs_hook=unique)

def load_state():
    if CFG.is_symlink() or not CFG.is_dir():
        raise ValueError("existing dual manager configuration not found")
    index = read_json(CFG / "relay-ids.v1")
    if set(index) != {"schema", "ports"} or index["schema"] != 1:
        raise ValueError("invalid fixed index")
    ids = index["ports"]
    if not isinstance(ids, dict) or any(not re.fullmatch(r"[1-9][0-9]{0,4}", k)
        or not 1024 <= int(k) <= 65535 or type(v) is not int
        for k, v in ids.items()) or set(ids.values()) != set(range(1,len(ids)+1)):
        raise ValueError("invalid or duplicate fixed IDs")
    rules = {}
    for p in CFG.glob("*.json"):
        r = read_json(p)
        if (p.stem not in ids or type(r.get("port")) is not int
            or str(r["port"]) != p.stem or set(r) != {"port","host","dest","ingress","egress"}
            or r["ingress"] not in ("4","6","dual") or r["egress"] not in ("4","6","auto")
            or not isinstance(r["host"],str) or type(r["dest"]) is not int
            or not 1 <= r["dest"] <= 65535):
            raise ValueError("invalid managed rule: " + p.name)
        rules[p.stem] = r
    return ids, rules

def parse_argv(argv):
    if not argv or argv[0] not in ("/usr/bin/socat","/bin/socat","socat"):
        raise ValueError("unexpected executable")
    # Only screenshot-observed TCP4 relay shape; never interpret shell or commands.
    head, tail = argv[-2:]
    a = re.fullmatch(r"TCP4-LISTEN:([0-9]+)(?:,(.*))?",head)
    b = re.fullmatch(r"TCP4:([A-Za-z0-9.-]+):([0-9]+)(?:,(.*))?",tail)
    if not a or not b:
        raise ValueError("unsupported address syntax (manual review)")
    p, dest = int(a[1]), int(b[2])
    if not (1024 <= p <= 65535 and 1 <= dest <= 65535):
        raise ValueError("invalid port")
    left, right = (a[2] or "").split(","), (b[3] or "").split(",")
    flags = argv[1:-2]
    canonical = (not flags and left == ["reuseaddr","fork","keepalive"]
                 and right == ["connect-timeout=10","keepalive"])
    return {"port":p,"host":b[1],"dest":dest,"ingress":"4","egress":"4",
            "original_argv":argv,"canonical_options":canonical}

def collect():
    ids, rules = load_state()
    sockets = collections.defaultdict(list)
    for line in run("ss","-H","-ltnp").splitlines():
        fields = line.split()
        if len(fields) < 5 or fields[0] != "LISTEN":
            raise ValueError("unexpected ss output")
        addr, port = fields[3].rsplit(":",1)
        if not port.isdigit():
            raise ValueError("unexpected listener port")
        sockets[str(int(port))].append({"bind":addr,
            "pids":sorted({int(p) for p in re.findall(r"pid=([0-9]+)",line)}),
            "socat_pids":sorted({int(p) for p in re.findall(r'"socat",pid=([0-9]+)',line)})})
    candidates = []
    for port, listeners in sorted(sockets.items(), key=lambda x:int(x[0])):
        for pid in sorted({pid for l in listeners for pid in l["socat_pids"]}):
            proc = Path("/proc") / str(pid)
            argv = [os.fsdecode(v) for v in (proc/"cmdline").read_bytes().split(b"\0") if v]
            groups = (proc/"cgroup").read_text().splitlines()
            units = {part for line in groups for part in line.split("/") if re.fullmatch(r"[A-Za-z0-9_.@-]+\.service",part)}
            row = {"port":int(port),"pid":pid,"listeners":listeners,"argv":argv}
            if len(units) == 1:
                unit = next(iter(units))
                fields = run("systemctl","show","--no-pager",
                    "--property=Id,MainPID,ActiveState,UnitFileState,FragmentPath,DropInPaths,ExecStart,NeedDaemonReload", "--",unit)
                row["service"] = dict(l.split("=",1) for l in fields.splitlines() if "=" in l)
            else:
                row["service"] = {}
            candidates.append(row)
    unit_files = [line for line in run("systemctl","list-unit-files","--type=service","--no-legend","--no-pager").splitlines()
                  if "socat" in line.split()[0].lower()] 
    return ids, rules, candidates, sorted(unit_files)

def plan(ids, rules, rows):
    next_id = len(ids)+1
    report = []
    counts = collections.Counter(r["port"] for r in rows)
    for row in sorted(rows, key=lambda r:(r["port"],r["pid"])):
        port = str(row["port"])
        service = row["service"]
        item = {"port":row["port"],"unit":service.get("Id"),"enabled":service.get("UnitFileState","unknown"),
                "original_argv":row["argv"],"existing_id":ids.get(port)}
        try:
            r = parse_argv(row["argv"])
        except (ValueError, IndexError):
            item["status"] = "REVIEW_UNSUPPORTED"
            report.append(item); continue
        item["destination"] = f'{r["host"]}:{r["dest"]}'
        same_pid = (len(row["listeners"]) == 1 and row["listeners"][0]["bind"] in ("0.0.0.0","*")
                    and row["listeners"][0]["pids"] == [row["pid"]])
        owner = (service.get("MainPID") == str(row["pid"]) and service.get("ActiveState") == "active"
                 and bool(service.get("FragmentPath")) and service.get("DropInPaths") == ""
                 and service.get("NeedDaemonReload") == "no" and bool(service.get("ExecStart")))
        if counts[row["port"]] != 1 or r["port"] != row["port"] or not same_pid or not owner:
            status = "REVIEW_OWNER_OR_CONFLICT"
        elif port in rules:
            same = rules[port] == {k:r[k] for k in ("port","host","dest","ingress","egress")}
            status = "SKIP_MANAGED" if same and service.get("Id")==PREFIX+port+".service" and r["canonical_options"] else "REVIEW_MANAGED_CONFLICT"
        elif port in ids:
            status = "REVIEW_RESERVED_ID"
        elif service.get("Id","").startswith(PREFIX):
            status = "REVIEW_ORPHAN_DUAL"
        else:
            item["proposed_id"] = next_id
            next_id += 1
            status = "PREVIEW_NEW" if r["canonical_options"] and service.get("UnitFileState") == "enabled" else "REVIEW_LEGACY_OPTIONS_OR_STATE"
        item["status"] = status
        report.append(item)
    return report

class Tests(unittest.TestCase):
    def test_legacy(self):
        a = ["/usr/bin/socat","-b65536","-d","TCP4-LISTEN:25445,reuseaddr,fork","TCP4:example.invalid:80,connect-timeout=10"]
        self.assertFalse(parse_argv(a)["canonical_options"])
    def test_dangerous(self):
        with self.assertRaises(ValueError): parse_argv(["/usr/bin/socat","TCP4-LISTEN:25445","EXEC:sh"])
    def test_plan(self):
        def row(p, unit, flags=None):
            a = ["/usr/bin/socat"] + (flags or []) + [f"TCP4-LISTEN:{p},reuseaddr,fork,keepalive","TCP4:example.invalid:80,connect-timeout=10,keepalive"]
            return {"port":p,"pid":42,"argv":a,"listeners":[{"bind":"0.0.0.0","pids":[42]}],
                    "service":{"Id":unit,"MainPID":"42","ActiveState":"active","UnitFileState":"enabled",
                        "FragmentPath":"/etc/systemd/system/"+unit,"DropInPaths":"","NeedDaemonReload":"no","ExecStart":"present"}}
        ids = {"25453":1,"27501":2}
        rules = {"27501":{"port":27501,"host":"example.invalid","dest":80,"ingress":"4","egress":"4"}}
        rows = [row(25453,"old.service"),row(27501,PREFIX+"27501.service"),row(25445,"other.service",["-b65536"]),row(25446,"new.service")]
        results = {r["port"]:r for r in plan(ids,rules,rows)}
        self.assertEqual(results[25453]["status"],"REVIEW_RESERVED_ID")
        self.assertEqual(results[27501]["status"],"SKIP_MANAGED")
        self.assertEqual(results[25445]["status"],"REVIEW_LEGACY_OPTIONS_OR_STATE")
        self.assertEqual(results[25446]["status"],"PREVIEW_NEW")
        self.assertEqual(results[25446]["proposed_id"],4)
        rows[2]["listeners"][0]["pids"].append(43)
        self.assertEqual(plan(ids,rules,rows)[0]["status"],"REVIEW_OWNER_OR_CONFLICT")

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run",action="store_true")
    mode.add_argument("--self-test",action="store_true")
    args = ap.parse_args()
    if args.self_test:
        test = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Tests))
        return 0 if test.wasSuccessful() else 1
    if os.geteuid() != 0:
        raise ValueError("root required to identify listening PID ownership")
    first = collect()
    if first != collect():
        raise ValueError("inventory changed during capture; retry")
    ids, rules, rows, units = first
    report = plan(ids,rules,rows)
    print(json.dumps({"status":"LEGACY_IMPORT_DRY_RUN_ONLY","counts":dict(collections.Counter(r["status"] for r in report)),
                      "reserved_ids":{p:i for p,i in ids.items() if p not in rules},
                      "rows":report,"unit_files":units,"production_applied":False},ensure_ascii=False,indent=2))
    return 0

if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as e:
        print("REFUSED:", e,file=sys.stderr);sys.exit(2)
