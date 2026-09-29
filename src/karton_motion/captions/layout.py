from PIL import ImageDraw
from ..motion.renderer import font,wrap
from ..render.timeline import frame


def overlaps(a,b,c,d):
    return max(a,c)<min(b,d)


def groups(transcript,timeline,mutes,font_path):
    words=[]
    for clip in timeline.clips:
        for segment in transcript["segments"]:
            for word in segment["words"]:
                a,b=word["start"],word["end"]
                if a<clip.source_start or b>clip.source_end or b<=a:continue
                if any(overlaps(a,b,x,y) for x,y in mutes):continue
                words.append({"text":word["word"],"start":clip.source_to_frame(a),"end":clip.source_to_frame(b)})
    result=[];current=[]
    face=font(font_path,46)
    for word in words:
        prospective=" ".join(x["text"] for x in current+[word])
        if current and (len(current)>=7 or word["end"]-current[0]["start"]>90 or len(wrap(prospective,face,880))>2 or word["start"]-current[-1]["end"]>18):
            result.append(current);current=[]
        current.append(word)
    if current:result.append(current)
    return [{"start":x[0]["start"],"end":max(x[-1]["end"],x[0]["start"]+1),"words":x} for x in result]


def draw_captions(image,cues,index,font_path,ad_box=None):
    cue=next((g for g in cues if g["start"]<=index<g["end"]),None)
    if not cue:return image
    out=image.copy();d=ImageDraw.Draw(out);face=font(font_path,46)
    rows=[[]]
    for word in cue["words"]:
        row=rows[-1]
        if row and face.getlength(" ".join(x["text"] for x in row+[word]))>880:
            rows.append([])
        rows[-1].append(word)
    if len(rows)>2:raise ValueError("Субтитры не поместились в две строки")
    y=1440 if ad_box is None else (ad_box[1]-175 if ad_box[1]>=900 else ad_box[1]+ad_box[3]+45)
    if y<150 or y+150>1670:raise ValueError("Конфликт субтитров и рекламы: нужна другая компоновка")
    for row_num,row in enumerate(rows):
        text=" ".join(w["text"] for w in row)
        x=(1080-face.getlength(text))/2
        yy=y+row_num*66
        d.rounded_rectangle((x-16,yy-6,1080-x+16,yy+60),radius=12,fill="#17251D")
        for word in row:
            color="#D5EF51" if word["start"]<=index<word["end"] else "#FFFFFF"
            d.text((round(x),yy),word["text"],font=face,fill=color)
            x+=face.getlength(word["text"]+" ")
    return out


def srt(cues):
    def stamp(n):
        ms=round(n*1000/30);sec,ms=divmod(ms,1000);minutes,sec=divmod(sec,60);hours,minutes=divmod(minutes,60)
        return f"{hours:02}:{minutes:02}:{sec:02},{ms:03}"
    return "\n\n".join(f"{i+1}\n{stamp(g['start'])} --> {stamp(g['end'])}\n"+" ".join(w["text"] for w in g["words"]) for i,g in enumerate(cues))+"\n"
