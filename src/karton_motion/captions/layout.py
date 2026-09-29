from PIL import Image, ImageDraw
from ..motion.renderer import font,wrap
from ..render.timeline import frame
from ..domain.media import Caption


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


def balanced_lines(text, face, width=900, max_lines=2):
    text=" ".join(text.split())
    if face.getlength(text)<=width:
        return [text]
    if max_lines==1:
        raise ValueError("Subtitle phrase exceeds the configured line width")
    words=text.split()
    options=[]
    for split in range(1,len(words)):
        left,right=" ".join(words[:split])," ".join(words[split:])
        a,b=face.getlength(left),face.getlength(right)
        if max(a,b)<=width:
            penalty=abs(a-b)+ (150 if len(words[split-1])<=2 else 0)
            options.append((penalty,[left,right]))
    if not options:
        raise ValueError("Subtitle phrase requires more than two readable lines")
    return min(options,key=lambda item:item[0])[1]


def project_subtitles(document,timeline,font_path,size=58,max_lines=2,mutes=()):
    """Preserve phrase timestamps; do not invent word alignment from an SRT."""
    face=font(font_path,size)
    result=[]
    for cue in document.cues:
        a,b=cue.start_ms/1000,cue.end_ms/1000
        if any(overlaps(a,b,x,y) for x,y in mutes):
            continue
        mapped=[]
        for clip in timeline.clips:
            left,right=max(a,clip.source_start),min(b,clip.source_end)
            if right<=left:
                continue
            start,end=clip.source_to_frame(left),clip.source_to_frame(right)
            if mapped and mapped[-1][1]==start:
                mapped[-1][1]=end
            else:
                mapped.append([start,end])
        if not mapped:
            continue
        try:
            balanced_lines(cue.text,face,max_lines=max_lines)
            chunks=[cue.text]
        except ValueError:
            chunks=[];current=[]
            for word in cue.text.split():
                try:
                    balanced_lines(" ".join(current+[word]),face,max_lines=max_lines)
                except ValueError:
                    if not current:
                        raise ValueError("A subtitle token is too wide to display safely")
                    chunks.append(" ".join(current));current=[]
                current.append(word)
            if current:chunks.append(" ".join(current))
        for start,end in mapped:
            cursor=start
            total=sum(len(chunk) for chunk in chunks)
            used=0
            for index,chunk in enumerate(chunks):
                used+=len(chunk)
                boundary=end if index==len(chunks)-1 else start+round((end-start)*used/total)
                if boundary<=cursor:
                    raise ValueError("Subtitle phrase is too short for its readable text")
                result.append(Caption(start=cursor,end=boundary,text=chunk,highlight="phrase",origin="subtitle"))
                cursor=boundary
    result.sort(key=lambda cue:cue.start)
    for left,right in zip(result,result[1:]):
        if left.end>right.start:
            raise ValueError("Overlapping subtitle phrases: resolve the source dialogue before rendering")
    return result


def draw_timeline_captions(image,cues,index,font_path,style):
    cue=next((item for item in cues if item.start<=index<item.end),None)
    if cue is None:
        return image
    face=font(font_path,style.caption_size)
    lines=balanced_lines(cue.text,face,max_lines=style.caption_max_lines)
    line_height=style.caption_size+17
    block_width=round(max(face.getlength(line) for line in lines))+60
    block_height=len(lines)*line_height+28
    left=(1080-block_width)//2
    top=1632-block_height
    layer=Image.new("RGBA",image.size,(0,0,0,0));draw=ImageDraw.Draw(layer)
    draw.rounded_rectangle((left,top,left+block_width,top+block_height),radius=22,fill=(9,11,16,218))
    draw.rounded_rectangle((left,top+18,left+4,top+block_height-18),radius=2,fill=style.accent)
    for row,line in enumerate(lines):
        x=(1080-face.getlength(line))/2
        draw.text((round(x),top+11+row*line_height),line,font=face,fill="#F6F6F8",stroke_width=1,stroke_fill="#101115")
    return Image.alpha_composite(image.convert("RGBA"),layer).convert("RGB")


def export_srt(captions):
    def stamp(n):
        milliseconds=round(n*1000/30)
        seconds,ms=divmod(milliseconds,1000);minutes,seconds=divmod(seconds,60);hours,minutes=divmod(minutes,60)
        return f"{hours:02}:{minutes:02}:{seconds:02},{ms:03}"
    return "\n\n".join(f"{index+1}\n{stamp(cue.start)} --> {stamp(cue.end)}\n{cue.text}" for index,cue in enumerate(captions))+"\n"
