#!/usr/bin/env python3
"""One command per landmark: video segment -> georeferenced, cropped, textured glTF + DayZ P3D (+ PAA).

  landmark_pipeline.py TOOLS.json SEGMENTS.json NAME [--from STEP] [--work DIR]

TOOLS.json   paths of the executables (Windows PC and Linux/CUDA containers only differ here):
             {"ffmpeg": ..., "colmap": ..., "openmvs_dir": ..., "blender": ..., "a3ob": ...,
              "image_to_paa": ... (optional), "video": ..., "work": ..., "landmarks": ..., "gpu": false}
SEGMENTS.json  {"rotes_rathaus": {"start": "0:12:15", "duration": 32, "fps": 3}, ...}
             landmarks/<NAME>.json holds the ALKIS footprint (see make_landmarks.py).

Steps (each skipped when its output exists, unless --from names it or an earlier step):
  frames   ffmpeg: fps sampling, bottom 16 % cropped away (watermark), 2560 px wide
  sparse   COLMAP features + sequential matching + mapper; the model with most images is used
  dense    COLMAP undistort -> OpenMVS densify (level 1) -> mesh -> texture (OBJ)
  align    align.py (up/ground/scale/heading from footprint) + parts.py (collision boxes)
  export   Blender: crop, LOD0-2 with baked texture, glTF + P3D; check render
  paa      DayZ ImageToPAA (Windows) for the texture
Timings and the fit score go to <work>/<NAME>/pipeline.json; a fit score below 0.35 marks the run as
"needs_review" (the model is still exported, but not placed automatically).
"""

import argparse
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

STEPS = ["frames", "sparse", "dense", "align", "export", "paa"]
HERE = Path(__file__).resolve().parent


def run(cmd, log, cwd=None):
    with open(log, "a", encoding="utf-8", errors="replace") as f:
        f.write("\n$ " + " ".join(map(str, cmd)) + "\n")
        f.flush()
        r = subprocess.run(list(map(str, cmd)), cwd=cwd, stdout=f, stderr=subprocess.STDOUT)
    if r.returncode != 0:
        raise SystemExit(f"step failed ({r.returncode}): {cmd[0]} - see {log}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("tools"); ap.add_argument("segments"); ap.add_argument("name")
    ap.add_argument("--from", dest="start", choices=STEPS)
    ap.add_argument("--until", choices=STEPS)
    a = ap.parse_args()
    t = json.loads(Path(a.tools).read_text())
    seg = json.loads(Path(a.segments).read_text())[a.name]
    w = Path(t["work"]) / a.name
    w.mkdir(parents=True, exist_ok=True)
    log = w / "pipeline.log"
    state_path = w / "pipeline.json"
    state = json.loads(state_path.read_text()) if state_path.exists() else {"timings": {}}
    force = set(STEPS[STEPS.index(a.start):]) if a.start else set()
    last = STEPS.index(a.until) if a.until else len(STEPS) - 1
    py = sys.executable
    mvs = Path(t["openmvs_dir"])
    ext = ".exe" if sys.platform == "win32" else ""
    gpu = "1" if t.get("gpu") else "0"
    landmark = Path(t["landmarks"]) / f"{a.name}.json"
    out = w / "out"

    def step(name, done_marker, fn):
        if STEPS.index(name) > last:
            return
        if name not in force and done_marker.exists():
            return
        t0 = time.time()
        print(f"[{time.strftime('%H:%M:%S')}] {a.name}: {name}", flush=True)
        fn()
        state["timings"][name] = round(time.time() - t0, 1)
        state_path.write_text(json.dumps(state, indent=1))

    def frames():
        img = w / "images"
        if img.exists():
            shutil.rmtree(img)
        img.mkdir()
        run([t["ffmpeg"], "-hide_banner", "-loglevel", "error", "-ss", seg["start"], "-t", seg["duration"],
             "-i", t["video"], "-vf", f"fps={seg.get('fps', 3)},crop=iw:trunc(ih*0.84/2)*2:0:0,scale=2560:-2",
             "-q:v", "2", img / "f%04d.jpg"], log)
        state["frames"] = len(list(img.glob("*.jpg")))

    def sparse():
        db = w / "db.db"
        for p in (db, w / "sparse"):
            if p.is_dir():
                shutil.rmtree(p)
            elif p.exists():
                p.unlink()
        (w / "sparse").mkdir()
        run([t["colmap"], "feature_extractor", "--database_path", db, "--image_path", w / "images",
             "--ImageReader.single_camera", "1", "--FeatureExtraction.use_gpu", gpu,
             "--FeatureExtraction.max_image_size", "1600", "--SiftExtraction.max_num_features", "4096"], log)
        run([t["colmap"], "sequential_matcher", "--database_path", db, "--FeatureMatching.use_gpu", gpu,
             "--SequentialMatching.overlap", "15"], log)
        try:      # global SfM (GLOMAP in COLMAP 4): minutes instead of incremental bundle adjustment
            run([t["colmap"], "global_mapper", "--database_path", db, "--image_path", w / "images",
                 "--output_path", w / "sparse"], log)
            state["mapper"] = "global"
        except SystemExit:
            run([t["colmap"], "mapper", "--database_path", db, "--image_path", w / "images",
                 "--output_path", w / "sparse"], log)
            state["mapper"] = "incremental"
        models = [d for d in (w / "sparse").iterdir() if (d / "images.bin").exists()]
        if not models:
            raise SystemExit("COLMAP reconstructed nothing")
        best = max(models, key=lambda d: (d / "images.bin").stat().st_size)
        state["sparse_model"] = best.name
        (w / "sparse_best.txt").write_text(best.name)

    def dense():
        d = w / "dense"
        if d.exists():
            shutil.rmtree(d)
        best = (w / "sparse_best.txt").read_text().strip()
        run([t["colmap"], "image_undistorter", "--image_path", w / "images", "--input_path", w / "sparse" / best,
             "--output_path", d, "--output_type", "COLMAP"], log)
        run([mvs / f"InterfaceCOLMAP{ext}", "-i", ".", "-o", "scene.mvs", "--image-folder", "images"], log, cwd=d)
        run([mvs / f"DensifyPointCloud{ext}", "scene.mvs", "--resolution-level", str(seg.get("dense_level", 1))], log, cwd=d)
        run([mvs / f"ReconstructMesh{ext}", "scene_dense.mvs"], log, cwd=d)
        run([mvs / f"TextureMesh{ext}", "scene_dense.mvs", "-m", "scene_dense_mesh.ply", "-o", "scene_textured.mvs",
             "--export-type", "obj",
             # seam leveling in the OpenMVS 2.4 Windows build blacks out every chart: keep it off
             "--global-seam-leveling", "0", "--local-seam-leveling", "0"], log, cwd=d)
        if not (d / "scene_textured.obj").exists():
            raise SystemExit("OpenMVS produced no textured mesh")

    def align():
        d = w / "dense"
        run([py, HERE / "align.py", d / "scene_dense.ply", d / "sparse", landmark, w / "align.json",
             "--preview", w / "align.png"], log)
        run([py, HERE / "parts.py", d / "scene_dense.ply", landmark, w / "align.json", w / "parts.json"], log)
        al = json.loads((w / "align.json").read_text())
        state["fit"] = {k: al[k] for k in ("score", "iou", "wall_fit", "height_m", "heading_deg")}
        exp = al.get("expected_height_m")
        height_ok = exp is None or abs(al["height_m"] - exp) <= 0.25 * exp
        state["status"] = "ok" if al["score"] >= 0.35 and height_ok and exp is not None else "needs_review"
        state["fit"]["expected_height_m"] = exp

    def export():
        prefix = f"riffy\\berlinfull\\models\\landmarks\\{a.name}"
        run([t["blender"], "-b", "--factory-startup", "--python-exit-code", "1", "--python", HERE / "blender_landmark.py",
             "--", w / "dense" / "scene_textured.obj", w / "align.json", w / "parts.json", a.name, out, prefix,
             t["a3ob"]], log)
        run([t["blender"], "-b", "--factory-startup", "--python-exit-code", "1", "--python", HERE / "render_check.py",
             "--", out / f"{a.name}.glb", out / "check.png", "--size", "640"], log)
        state["export"] = json.loads((out / f"{a.name}.report.json").read_text())

    def paa():
        if not t.get("image_to_paa"):
            state["paa"] = "skipped (no ImageToPAA configured)"
            return
        run([t["image_to_paa"], out / f"{a.name}_co.png", out / f"{a.name}_co.paa"], log)

    step("frames", w / "images" / "f0001.jpg", frames)
    step("sparse", w / "sparse_best.txt", sparse)
    step("dense", w / "dense" / "scene_textured.obj", dense)
    step("align", w / "parts.json", align)
    step("export", out / "check.png", export)
    step("paa", out / f"{a.name}_co.paa", paa)
    state["total_seconds"] = round(sum(state["timings"].values()), 1)
    state_path.write_text(json.dumps(state, indent=1))
    print(json.dumps({k: state.get(k) for k in ("status", "fit", "timings", "total_seconds")}))


if __name__ == "__main__":
    main()
