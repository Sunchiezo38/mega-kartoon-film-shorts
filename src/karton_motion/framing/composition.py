from PIL import Image,ImageFilter


class CropMotion:
    """Bounded camera motion; caller supplies a persistent subject, never raw detections."""
    def __init__(self, center=0.5):
        self.center=center
        self.velocity=0.0

    def update(self,target,*,cut=False,dt=1/30):
        if cut:
            self.center=max(0,min(1,target));self.velocity=0
            return self.center
        distance=target-self.center
        wanted=0 if abs(distance)<0.04 else max(-0.22,min(0.22,distance*2))
        self.velocity+=max(-0.5*dt,min(0.5*dt,wanted-self.velocity))
        self.center=max(0,min(1,self.center+self.velocity*dt))
        return self.center


def compose(image,layout="fit",center=0.5):
    if layout=="vertical":
        return image.resize((1080,1920),Image.Resampling.LANCZOS)
    if layout=="crop":
        w,h=image.size
        cw=min(w,round(h*9/16))
        x=max(0,min(w-cw,round(center*w-cw/2)))
        return image.crop((x,0,x+cw,h)).resize((1080,1920),Image.Resampling.LANCZOS)
    # Preserve the entire screen/formula; crop never discards meaning by default.
    bg=image.resize((1080,1920),Image.Resampling.BILINEAR).filter(ImageFilter.GaussianBlur(35))
    bg=Image.blend(bg,Image.new("RGB",bg.size,"#17251D"),0.65)
    fg=image.copy();fg.thumbnail((1080,1400),Image.Resampling.LANCZOS)
    bg.paste(fg,((1080-fg.width)//2,(1920-fg.height)//2))
    return bg
