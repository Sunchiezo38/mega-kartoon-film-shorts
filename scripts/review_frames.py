"""Export timestamped contact sheets; explicitly not a full playback review."""
from __future__ import annotations
import argparse
from pathlib import Path
import cv2
from PIL import Image,ImageDraw,ImageFont
from karton_motion.util import atomic_json,digest

parser=argparse.ArgumentParser()
parser.add_argument("video",type=Path)
parser.add_argument("--step",type=float,default=.5)
args=parser.parse_args()
if args.step<=0:
    raise ValueError("step must be positive")
folder=args.video.parent/"review"
folder.mkdir(parents=True,exist_ok=True)
capture=cv2.VideoCapture(str(args.video))
fps=capture.get(cv2.CAP_PROP_FPS);count=int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
step=max(1,round(args.step*fps))
font=ImageFont.truetype("C:/Windows/Fonts/arial.ttf",16)
sheet=None;pages=[];sampled=[];slot=0;page=0
for index in range(count):
    ok=capture.grab()
    if not ok:raise RuntimeError("Review decoder ended before the reported frame count")
    if index%step and index!=count-1:continue
    ok,bgr=capture.retrieve()
    if not ok:raise RuntimeError("Cannot retrieve review frame")
    if slot==0:sheet=Image.new("RGB",(1080,1512),"#101115")
    image=Image.fromarray(cv2.cvtColor(bgr,cv2.COLOR_BGR2RGB)).resize((270,480),Image.Resampling.LANCZOS)
    x=(slot%4)*270;y=(slot//4)*504
    sheet.paste(image,(x,y+24))
    ImageDraw.Draw(sheet).text((x+8,y+3),f"{index/fps:05.2f} s | frame {index}",font=font,fill="#d7f75b")
    sampled.append(index);slot+=1
    if slot==12 or index==count-1:
        path=folder/f"sheet-{page+1:02d}.jpg";sheet.save(path,quality=90)
        pages.append(path.name);page+=1;slot=0
capture.release()
atomic_json(folder/"manifest.json",{"video_sha256":digest(args.video),"sampled_frames":sampled,"pages":pages,
                                  "sample_step_seconds":step/fps,"full_playback":False,"audio_listened":False})
print(f"Created {len(pages)} sheets with {len(sampled)} timestamped frames")
