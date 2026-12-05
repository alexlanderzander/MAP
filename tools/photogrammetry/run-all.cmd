@echo off
cd /d E:\riffy-photogrammetry\pipeline
for %%n in (%*) do (
  echo ===== %%n %date% %time% >> E:\riffy-photogrammetry\runs\all.log
  C:\Users\test\dayz-venv\Scripts\python.exe landmark_pipeline.py tools.windows.json segments.json %%n >> E:\riffy-photogrammetry\runs\all.log 2>&1
)
echo ALLDONE %date% %time% >> E:\riffy-photogrammetry\runs\all.log
