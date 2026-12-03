"""Probe eight frames in the same Wikimedia-detected cut, with one camera."""
from pathlib import Path
import hashlib
import json
import subprocess
import sys
import pycolmap

root = Path(sys.argv[1])
source = root / 'studio-k-480p.vp9.webm'
expected_sha256 = '9de0b33684350db10d708415441f2e6ba50481d7cae9b5a9adbc0d0de2fe6cad'
with source.open('rb') as file:
    video_sha256 = hashlib.file_digest(file, 'sha256').hexdigest()
if video_sha256 != expected_sha256:
    raise ValueError(f'Unexpected official Commons 480p file checksum: {video_sha256}')
out = root / 'studio-k-berliner-dom-probe'
frames = out / 'frames'
models = out / 'models'
frames.mkdir(parents=True)
models.mkdir()
times = [6.66, 7.02, 7.38, 7.74, 8.10, 8.46, 8.82, 9.18]
assert 6.526 < min(times) < max(times) < 9.366
for index, time in enumerate(times, 1):
    subprocess.run([
        'ffmpeg', '-v', 'error', '-nostdin', '-ss', f'{time:.2f}', '-threads', '1',
        '-i', str(source), '-an', '-vf', 'setsar=1', '-frames:v', '1', '-q:v', '2',
        '-threads', '1', '-update', '1', str(frames / f'{index:02}.jpg')
    ], check=True)
database = out / 'frames.db'
options = pycolmap.FeatureExtractionOptions()
options.num_threads = 2
options.sift.max_num_features = 3000
pycolmap.extract_features(database, frames, camera_mode=pycolmap.CameraMode.SINGLE,
                          extraction_options=options, device=pycolmap.Device.cpu)
matching = pycolmap.FeatureMatchingOptions()
matching.num_threads = 2
pairing = pycolmap.SequentialPairingOptions()
pairing.overlap = 6
pairing.num_threads = 2
pycolmap.match_sequential(database, matching, pairing, device=pycolmap.Device.cpu)
options = pycolmap.IncrementalPipelineOptions()
options.num_threads = 2
options.max_num_models = 6
options.min_model_size = 3
result = pycolmap.incremental_mapping(database, frames, models, options)
reports = [
    dict(id=key, registeredImages=model.num_reg_images(), points3D=model.num_points3D(),
         meanReprojectionErrorPixels=model.compute_mean_reprojection_error(),
         meanTrackLength=model.compute_mean_track_length(),
         registeredPhotoNames=sorted(model.image(i).name for i in model.reg_image_ids()))
    for key, model in sorted(result.items())
]
if result:
    best = max(result.values(), key=lambda x: (x.num_reg_images(), x.num_points3D()))
    best.export_PLY(out / 'sparse.ply')
report = {'seekSeconds':times,'videoSha256':video_sha256,
          'frameSha256':{f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in sorted(frames.glob('*.jpg'))},
          'colmapVersion':pycolmap.__version__,'isGeoreferenced':False,'reconstructions':reports}
(out / 'probe.json').write_text(json.dumps(report,indent=2,allow_nan=False)+'\n')
print(json.dumps(report),flush=True)
if not result:
    raise SystemExit('No sparse model in the targeted video shot.')
