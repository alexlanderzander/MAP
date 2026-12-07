"""CPU keyframe intake for explicitly authorized local video references.

This stage deliberately never assigns a frame to a wall or declares a measured
3D reconstruction. Camera poses, visibility, rights and geometry registration
require independent downstream validation. Raw video stays out of the PBO.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import cv2
import numpy as np


def sha(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def validate_manifest(info, video):
    required=("building_id","source","captured_date","rights_basis","video_sha256")
    if any(not isinstance(info.get(k),str) or not info[k].strip() for k in required):
        raise ValueError("Video evidence requires building ID, source, capture date, rights basis and content hash")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}",info["building_id"]):
        raise ValueError("Unsafe building identity")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}",info["captured_date"]):
        raise ValueError("Record a capture date; do not infer it from upload")
    if info.get("reference_use_authorized") is not True:
        raise ValueError("No authorization for reference processing")
    if sha(video)!=info["video_sha256"]:
        raise ValueError("Video content hash mismatch")


def select(video, manifest, output, interval=.8, max_frames=96, min_sharpness=40.):
    validate_manifest(manifest,video)
    if not (.25<=interval<=10 and 1<=max_frames<=160 and 0<=min_sharpness<=500):
        raise ValueError("Keyframe bounds outside supported range")
    output=Path(output)
    if output.exists():
        raise ValueError("Use a new private keyframe directory")
    cap=cv2.VideoCapture(str(video))
    if not cap.isOpened():
        raise ValueError("Cannot decode authorized video")
    fps=float(cap.get(cv2.CAP_PROP_FPS))
    total=float(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    if not math.isfinite(fps) or fps<=0 or not math.isfinite(total) or total<1 or total/fps>900:
        cap.release()
        raise ValueError("Video must have a known frame rate and duration <=15 minutes")
    output.mkdir(parents=True)
    records=[]; skipped={"blur":0,"duplicate":0};last=None; frame_index=-1
    stride=max(1,round(fps*interval))
    try:
        # Sequential decoding preserves adjacency for later SfM matching.
        while len(records)<max_frames:
            ok=cap.grab()
            if not ok:break
            frame_index+=1
            if frame_index%stride:continue
            ok,frame=cap.retrieve()
            if not ok:break
            h,w=frame.shape[:2]
            gray=cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY)
            gray=cv2.resize(gray,(640,max(1,round(h*640/w))),interpolation=cv2.INTER_AREA)
            sharp=float(cv2.Laplacian(gray,cv2.CV_32F).var())
            if sharp<min_sharpness:
                skipped["blur"]+=1;continue
            thumb=cv2.resize(gray,(96,64),interpolation=cv2.INTER_AREA)
            # Cheap exact/near-static scene rejection. This is not camera pose.
            if last is not None and float(np.mean(cv2.absdiff(thumb,last)))<2.5:
                skipped["duplicate"]+=1;continue
            last=thumb
            name=f"frame_{frame_index:07d}.jpg"
            if max(h,w)>1600:
                scale=1600/max(h,w)
                frame=cv2.resize(frame,(round(w*scale),round(h*scale)),interpolation=cv2.INTER_AREA)
            if not cv2.imwrite(str(output/name),frame,[cv2.IMWRITE_JPEG_QUALITY,92]):
                raise OSError("Keyframe write failed")
            records.append({"file":name,"timestamp_s":round(frame_index/fps,5),
                            "frame_index":frame_index,"sharpness":round(sharp,3),
                            "sha256":sha(output/name),"width_px":frame.shape[1],"height_px":frame.shape[0]})
    finally:cap.release()
    result={"schema":"dayz.video-evidence.v1","source":manifest,
            "frame_count":len(records),"skipped":skipped,"frames":records,
            "video_decoder_fps":fps,"sample_interval_s":interval,
            "status":"UNREGISTERED_KEYFRAMES_ONLY","camera_poses_verified":False,
            "facade_assignment_verified":False,"photo_or_video_pixels_allowed_in_game":False,
            "eligible_for_geometry_reconstruction":False}
    (output/"video-evidence.json").write_text(json.dumps(result,indent=2,ensure_ascii=False)+"\n")
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--video",type=Path,required=True)
    p.add_argument("--manifest",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    a=p.parse_args()
    result=select(a.video,json.loads(a.manifest.read_text()),a.out)
    print(json.dumps({k:result[k] for k in ("frame_count","skipped","status")}))


if __name__=="__main__":main()
