from PIL import Image
from karton_motion.domain.media import CropPoint,RenderStyle
from karton_motion.render.timeline import Clip
from karton_motion.render.design import compose_timeline
from karton_motion.analysis.framing import split_headroom


def test_two_distant_subjects_remain_visible_in_split_composition():
    source=Image.new("RGB",(1920,800),"red")
    source.paste("blue",(960,0,1920,800))
    clip=Clip(source_start=0,source_end=3,output_start=0,output_end=90,layout="split",crop=[
        CropPoint(frame=0,center_x=.25,width=.4,secondary_x=.75,secondary_y=.5),
        CropPoint(frame=90,center_x=.25,width=.4,secondary_x=.75,secondary_y=.5)])
    image=compose_timeline(source,clip,45,RenderStyle())
    assert image.getpixel((540,600))==(255,0,0)
    assert image.getpixel((540,1200))==(0,0,255)


def test_rising_face_remains_inside_split_window_throughout_shot():
    primary = [[.36,.31,.10,.31], [.36,.17,.13,.39], [.35,.04,.16,.50]]
    secondary = [[.71,.08,.07,.22], [.72,.17,.09,.28]]
    width, cy, sy = split_headroom(primary, secondary, .38, 1920/800)
    height = width*(1920/800)/(1080/600)
    for boxes, center in ((primary, cy), (secondary, sy)):
        assert center-height/2 >= -1e-9
        assert center+height/2 <= 1+1e-9
        for x, y, w, h in boxes:
            assert center-height/2 <= max(0, y-.30*h)
            assert center+height/2 >= min(1, y+1.15*h)
