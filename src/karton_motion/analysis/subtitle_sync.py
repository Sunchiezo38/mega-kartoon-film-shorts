"""Compare required source subtitles against independently recognized local speech."""
from __future__ import annotations

from difflib import SequenceMatcher
import re
import statistics
from ..ingest.subtitles import selected_cues, check_coverage


def tokens(text):
    words=re.findall(r"[\w']+",text.casefold(),re.UNICODE)
    return [re.sub(r"(.)\1{2,}",r"\1",word) for word in words]


def verify_subtitles(document, transcript, start, end):
    segments=[segment for segment in transcript["segments"] if segment["start"]<end and segment["end"]>start]
    anchors=[]
    missed=[]
    for cue in selected_cues(document,start,end):
        expected=tokens(cue.text)
        if len(expected)<2:
            continue
        choices=[]
        for index,segment in enumerate(segments):
            if abs(segment["start"]-cue.start_ms/1000)>5:
                continue
            variants=[[segment]]
            if index+1<len(segments) and segments[index+1]["start"]<cue.end_ms/1000+1:
                variants.append([segment,segments[index+1]])
            for nearby in variants:
                heard=tokens(" ".join(item["text"] for item in nearby))
                overlap=len(set(expected)&set(heard))/max(1,len(set(expected)))
                similarity=SequenceMatcher(None,expected,heard).ratio()
                score=0.65*overlap+0.35*similarity
                offset=segment["start"]-cue.start_ms/1000
                choices.append((score,offset,score-min(.35,abs(offset)*.08)))
        if choices:
            score,offset,_=max(choices,key=lambda item:item[2])
            if score>=0.55:
                anchors.append({"source_start":cue.start_ms/1000,"offset_seconds":round(offset,3),"text_match":round(score,3)})
                continue
        missed.append([cue.start_ms/1000,cue.end_ms/1000])
    offsets=[item["offset_seconds"] for item in anchors]
    median=statistics.median(offsets) if offsets else None
    drift=None
    if len(anchors)>=4:
        middle=len(anchors)//2
        drift=statistics.median(item["offset_seconds"] for item in anchors[middle:])-statistics.median(item["offset_seconds"] for item in anchors[:middle])
    # Short interrupted hesitations have unstable ASR timestamps. Keep them in
    # the review report, but judge substantial mismatch using complete speech.
    # Never discard short negations, commands or other complete utterances.
    hesitations=[segment for segment in segments if segment["text"].strip().endswith(("...","…"))
                 and len(tokens(segment["text"]))<=2 and segment["end"]-segment["start"]<=1]
    complete=[segment for segment in segments if segment not in hesitations]
    coverage=check_coverage(document,complete,start,end)
    sufficient=len(anchors)>=min(3,max(1,len(segments)))
    passed=coverage["passed"] and sufficient and median is not None and abs(median)<=1.5 and (drift is None or abs(drift)<=1.5)
    return {"passed":bool(passed),"method":"local ASR against source-language subtitles; sampled phrase anchors",
            "anchors":anchors,"median_offset_seconds":median,"drift_seconds":drift,"unmatched_intervals":missed,
            "coverage":coverage,"language":document.language,
            "all_speech_coverage":check_coverage(document,segments,start,end),
            "uncertain_hesitation_intervals":[[segment["start"],segment["end"]] for segment in hesitations],
            "listening_review_required":bool(hesitations or missed),
            "limits":"Text overlap checks synchronization, not translation quality or perfect word alignment"}


def translation_timing(reference, translated, start, end):
    source=selected_cues(reference,start,end)
    target=selected_cues(translated,start,end)
    missing=[]
    for cue in source:
        if not any(abs(cue.start_ms-other.start_ms)<=500 and abs(cue.end_ms-other.end_ms)<=500 for other in target):
            missing.append([cue.start_ms/1000,cue.end_ms/1000])
    return {"passed":not missing and bool(target),"unmatched_intervals":missing,
            "translation_semantics_reviewed":False,"method":"compare supplied translation cue boundaries to source-language track"}
