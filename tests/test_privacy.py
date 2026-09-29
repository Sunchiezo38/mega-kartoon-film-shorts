import pytest
from PIL import Image
from karton_motion.framing.privacy import Masks,MaskTrack,MaskPoint,apply_masks,load_masks
from karton_motion.framing.composition import compose,CropMotion
from karton_motion.util import atomic_json


def test_moving_opaque_mask_before_fit():
    track=MaskTrack(id="card",kind="card",start=0,end=2,keyframes=[MaskPoint(time=0,box=(.1,.2,.2,.2)),MaskPoint(time=2,box=(.5,.2,.2,.2))])
    masks=Masks(source_sha256="x",tracks=[track])
    image=Image.new("RGB",(1000,500),"white")
    redacted=apply_masks(image,1,masks)
    assert redacted.getpixel((400,150))==(24,34,28)
    assert redacted.getpixel((100,450))==(255,255,255)
    assert compose(redacted).size==(1080,1920)
    assert not masks.reviewed(0,2)


def test_masks_cannot_be_reused_for_other_source(tmp_path):
    path=tmp_path/"masks.json"
    atomic_json(path,Masks(source_sha256="old",tracks=[]).model_dump())
    with pytest.raises(ValueError):load_masks(path,"changed")


def test_crop_acceleration_and_cut_reset():
    motion=CropMotion()
    centers=[motion.update(.95) for _ in range(60)]
    assert all(0<b-a<=.22/30+1e-8 for a,b in zip(centers,centers[1:]))
    assert motion.update(.2,cut=True)==.2
