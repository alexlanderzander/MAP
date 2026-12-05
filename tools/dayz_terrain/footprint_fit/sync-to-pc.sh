#!/bin/bash
# Resumable copy of the whole project (laser scans excluded) from the laptop to the Windows PC.
# Compares file lists (size), sends only missing/different files in ~1 GB tar batches, retries after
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
  find $PROJ -path "$PROJ/work/berlin-native/staging/whole-city-source-inventory/ALS" -prune -o -type f -printf '%s\t%p\n' > $W/laptop-files.tsv 2>/dev/null
  log "round $round: pc list"
  pc_list || { log "pc unreachable"; sleep 300; continue; }
  python3 - "$W" <<'EOF'
import sys
w = sys.argv[1]
pc = {}
for l in open(f"{w}/pc-files.tsv", encoding="utf-8", errors="replace"):
    s, p = l.rstrip("\n").split("\t", 1)
    pc[p] = int(s)
miss, size, batch, batches = [], 0, [], []
for l in open(f"{w}/laptop-files.tsv", encoding="utf-8", errors="surrogateescape"):
    s, p = l.rstrip("\n").split("\t", 1)
    if pc.get(p) != int(s):
        batch.append(p); size += int(s)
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
