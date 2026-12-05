#!/bin/bash
# Resumable copy of the whole project (laser scans excluded) from the laptop to the Windows PC.
# Compares file lists, sends only files missing on the PC (never overwrites; repos excluded) in ~1 GB tar batches, retries after
# network drops until nothing is missing.  Usage: sync-to-pc.sh   (run as a systemd --user unit)
set -u
BASE=/home/elixio/Documents/Codex/2026-11-30
PROJ=dayz-lan-project-handoff-goal-and
H=test@192.168.178.127
W=/tmp/claude-1000/sync
mkdir -p $W
SSH="ssh -o BatchMode=yes -o ConnectTimeout=20 -o ServerAliveInterval=15 -o ServerAliveCountMax=4"
log() { echo "[$(date +%T)] $*" >> $W/sync.log; }
cd $BASE

pc_list() {
  for i in $(seq 1 20); do
    timeout 3600 $SSH $H "C:\\Users\\test\\dayz-venv\\Scripts\\python.exe E:\\riffy-jobs\\pc_files.py E:\\dayz-lan-project E:\\riffy-jobs\\pc-files.tsv" && \
    timeout 900 scp -q -o BatchMode=yes $H:E:/riffy-jobs/pc-files.tsv $W/pc-files.tsv && return 0
    log "pc list failed, retry $i"; sleep 30
  done
  return 1
}

for round in $(seq 1 10); do
  log "round $round: laptop list"
  if [ "$round" = 1 ] && [ -n "$(find $W/laptop-files.tsv -mmin -240 2>/dev/null)" ]; then log "reuse recent laptop list"; else
  find $PROJ -path "$PROJ/work/berlin-native/staging/whole-city-source-inventory/ALS" -prune -o -type f -printf '%s\t%p\n' > $W/laptop-files.tsv 2>/dev/null; fi
  log "round $round: pc list"
  if [ "$round" = 1 ] && [ -n "$(find $W/pc-files.tsv -mmin -240 2>/dev/null)" ]; then log "reuse recent pc list"; else
  pc_list || { log "pc unreachable"; sleep 300; continue; }; fi
  python3 - "$W" <<'EOF'
import sys
w = sys.argv[1]
pc = {}
for l in open(f"{w}/pc-files.tsv", encoding="utf-8", errors="replace"):
    s, p = l.rstrip("\n").split("\t", 1)
    pc[p] = int(s)
# only MISSING files: never overwrite what exists on the PC (repos and build state are newer there);
# git repos are synced with git, not copied. Small/important folders first, old test builds last.
SKIP = ("/work/berlin-native/MAP/", "/work/berlin-native/riffy/")
import os
# ChatGPT's per-test duplicates (98 DayZ server copies, 187 binarize copies, old test builds): not copied unless SYNC_FULL=1
JUNK = ("/test-prep/", "-offline-acceptance", "-loot-diagnostics", "-loot-checks", "/compat/pfx/", "/compat/",
        "/DayZServer/", "/dta/", "native-compiler", "/previous-", "/Binarize/bin", "/server-files/")
FULL = os.environ.get("SYNC_FULL") == "1"
def prio(p):
    if "/test-prep/" in p: return 3
    if "/staging/" in p: return 2
    return 1
todo = []
for l in open(f"{w}/laptop-files.tsv", encoding="utf-8", errors="surrogateescape"):
    s, p = l.rstrip("\n").split("\t", 1)
    if p not in pc and not any(k in p for k in SKIP) and (FULL or not any(k in p for k in JUNK)):
        todo.append((prio(p), p, int(s)))
todo.sort(key=lambda t: (t[0], t[1]))
size, batch, batches = 0, [], []
for _, p, n in todo:
    batch.append(p); size += n
    if size > 1_000_000_000:
        batches.append(batch); batch, size = [], 0
if batch:
    batches.append(batch)
for i, b in enumerate(batches):
    open(f"{w}/batch-{i:05}.txt", "w", encoding="utf-8", errors="surrogateescape").write("\n".join(b) + "\n")
print(sum(len(b) for b in batches), len(batches))
EOF
  n=$(ls $W/batch-*.txt 2>/dev/null | wc -l)
  log "round $round: $n batches to send"
  [ "$n" -eq 0 ] && { log "DONE: PC has every file"; exit 0; }
  for b in $W/batch-*.txt; do
    for try in 1 2 3 4 5; do
      if tar -cf - -T "$b" --no-recursion 2>>$W/tar-errors.log | timeout 7200 $SSH -c aes128-gcm@openssh.com $H \
           "C:\\Windows\\System32\\tar.exe -xf - -C E:/dayz-lan-project"; then
        rm -f "$b"; log "sent $(basename $b)"; break
      fi
      log "batch $(basename $b) failed (try $try)"; sleep 30
    done
  done
  rm -f $W/batch-*.txt
done
log "gave up after 10 rounds"
