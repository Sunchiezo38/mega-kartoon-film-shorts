import cv2
import numpy as np
from PIL import Image

from karton_motion.framing.privacy import Masks, apply_masks
from karton_motion.privacy.tracking import private_regions, track_region, overlap_fraction, expanded


def fixture_frames(count=60):
    frames, boxes = [], []
    for number in range(count):
        gray = np.full((240, 480), 40, np.uint8)
        x, y = 35+number*2, 75+round(8*np.sin(number/15))
        cv2.rectangle(gray, (x, y), (x+215, y+42), 240, -1)
        cv2.putText(gray, "4111 1111 1111 1111", (x+4, y+27), cv2.FONT_HERSHEY_SIMPLEX, .52, 10, 1, cv2.LINE_AA)
        frames.append(gray)
        boxes.append((x/480, y/240, 215/480, 42/240))
    return frames, boxes


def test_bidirectional_mask_covers_moving_synthetic_card_on_every_frame():
    frames, boxes = fixture_frames()
    seed = len(frames)//2
    times = [index/30 for index in range(len(frames))]
    track, report = track_region(frames, times, seed, {"box": boxes[seed], "kind": "payment_card", "confidence": .99},
                                 0, len(frames)/30, "synthetic")
    assert report["fallback"] is None
    for timestamp, box, gray in zip(times, boxes, frames):
        assert overlap_fraction(box, expanded(track.box_at(timestamp), track.padding)) > .995
        masked = apply_masks(Image.fromarray(gray).convert("RGB"), timestamp, Masks(source_sha256="synthetic", tracks=[track]))
        x, y, w, h = box
        inner = np.array(masked)[round(y*240)+2:round((y+h)*240)-2, round(x*480)+2:round((x+w)*480)-2]
        assert inner.max() < 50


def test_lost_track_is_opaque_and_reported_not_silently_extrapolated():
    frames, boxes = fixture_frames(30)
    for index in range(20, 30):
        frames[index] = np.zeros_like(frames[index])
    times = [index/30 for index in range(30)]
    track, report = track_region(frames, times, 10, {"box": boxes[10], "kind": "email", "confidence": .98}, 0, 1, "lost")
    assert report["fallback"] == "opaque_full_frame"
    assert report["uncertain_intervals"]
    assert track.box_at(29/30) == (0, 0, 1, 1)
    assert report["human_review_required"]


def test_field_label_covers_separate_unrecognized_value():
    regions = private_regions([{"text": "Email:", "confidence": .99, "box": [.1, .2, .1, .04]},
                               {"text": "unreadab1e", "confidence": .48, "box": [.22, .2, .3, .04]},
                               {"text": "Public title", "confidence": .99, "box": [.1, .6, .2, .05]}])
    assert len(regions) == 2
    assert all("text" not in item for item in regions)


def test_masked_source_stays_private_in_crop_fit_and_both_split_windows():
    from PIL import ImageDraw
    from karton_motion.domain.media import CropPoint, RenderStyle
    from karton_motion.framing.privacy import MaskPoint, MaskTrack
    from karton_motion.render.timeline import Clip
    from karton_motion.render.design import compose_timeline
    image = Image.new("RGB", (1280,720), "#101820")
    draw = ImageDraw.Draw(image)
    boxes = [(.22,.38,.18,.18), (.62,.38,.18,.18)]
    tracks = []
    for index,(x,y,w,h) in enumerate(boxes):
        draw.rectangle((round(x*1280),round(y*720),round((x+w)*1280),round((y+h)*720)),fill="#FF0000")
        tracks.append(MaskTrack(id=str(index),kind="synthetic",start=0,end=1,
                                keyframes=[MaskPoint(time=0,box=(x,y,w,h)),MaskPoint(time=1,box=(x,y,w,h))]))
    masks = Masks(source_sha256="synthetic",tracks=tracks)
    for layout in ("fit","crop","cinema","split"):
        clip = Clip(source_start=0,source_end=1,output_start=0,output_end=30,layout=layout,
                    crop=[CropPoint(frame=n,center_x=.31,center_y=.47,width=.45,secondary_x=.71,secondary_y=.47) for n in (0,30)])
        unmasked = np.array(compose_timeline(image,clip,10,RenderStyle()))
        masked = np.array(compose_timeline(apply_masks(image,10/30,masks),clip,10,RenderStyle()))
        private_pixels = lambda a: (a[:,:,0]>180)&(a[:,:,1]<30)&(a[:,:,2]<30)
        assert private_pixels(unmasked).any(), layout
        assert not private_pixels(masked).any(), layout
    assert np.array_equal(np.array(apply_masks(image,1,masks)),np.array(image))
