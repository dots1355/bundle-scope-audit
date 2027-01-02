"""Independent native Git LFS inventory + SQLite aggregate check for the pinned study."""
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import sys

repo, receipt = Path(sys.argv[1]), json.loads(Path(sys.argv[2]).read_text())
commit, = receipt["commits"]
output = subprocess.check_output(["git","lfs","ls-files","--debug",commit],cwd=repo,text=True)
pattern = re.compile(r"filepath: ([^\n]+)\n    size: ([0-9]+)\ncheckout: (?:true|false)\ndownload: (?:true|false)\n     oid: sha256 ([0-9a-f]{64})\n version: https://git-lfs.github.com/spec/v1\n\n")
rows = pattern.findall(output)
assert "".join(m.group() for m in pattern.finditer(output)) == output
con=sqlite3.connect(":memory:")
con.execute("create table pointers(path text primary key, n integer, oid text)")
con.executemany("insert into pointers values(?,?,?)",[(p,int(n),o) for p,n,o in rows])
total, distinct, path_bytes = con.execute("select count(*),count(distinct oid),sum(n) from pointers").fetchone()
conflicts=con.execute("select count(*) from (select oid from pointers group by oid having count(distinct n)>1)").fetchone()[0]
unique_bytes=con.execute("select sum(n) from (select oid,min(n) n from pointers group by oid having count(distinct n)=1)").fetchone()[0]
checks={"lfs_path_occurrences":total,"lfs_distinct_oid_count":distinct,
        "lfs_declared_path_bytes":path_bytes,"lfs_distinct_declared_bytes_nonconflicting":unique_bytes}
for k,v in checks.items():
    assert receipt[k]==v,(k,v,receipt[k])
# Independently compare every declared path/size/OID to the tool's detailed output.
detail=json.loads(subprocess.check_output([sys.executable,str(Path(__file__).with_name("external_scope.py")),str(repo),commit]))
assert {(r["path"],r["size"],r["oid"]) for r in detail["snapshots"][0]["lfs"]} == {(p,int(n),o) for p,n,o in rows}
print(json.dumps({"native_lfs_paths":total,"exact_path_oid_size_agreements":total,
                  "sql_aggregate_checks":len(checks),"conflicting_oids":conflicts},sort_keys=True,indent=2))
