from karton_motion.config import Config
from karton_motion.motion.director import direct
from karton_motion.motion.renderer import panel, offset


def test_reading_phase_is_stable_and_inside_safe_zone():
    spec=direct(Config(source="example.mp4"))
    assert spec.frames==135
    x,y,w,h=spec.box
    assert y>=150 and y+h<=1670 and x>=80 and x+w<=1000
    assert offset(9,135)==offset(100,135)==0
    assert offset(0,135)>=1000 and offset(134,135)>=1000
    assert panel(spec).size==(w+40,h+40)
