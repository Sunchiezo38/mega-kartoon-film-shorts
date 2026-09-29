from karton_motion.analysis.subtitle_sync import verify_subtitles
from karton_motion.ingest.subtitles import SubtitleDocument,SubtitleCue


def test_repeated_short_reply_matches_nearest_occurrence():
    document=SubtitleDocument(sha256="synthetic",language="en",encoding="utf-8",cues=[
        SubtitleCue(start_ms=1000,end_ms=2000,text="I know."),
        SubtitleCue(start_ms=2100,end_ms=3500,text="You left me here."),
        SubtitleCue(start_ms=4000,end_ms=4500,text="I know.")])
    transcript={"segments":[{"start":1.1,"end":1.6,"text":"I know."},
                            {"start":2.2,"end":3.4,"text":"You left me here."},
                            {"start":4.1,"end":4.4,"text":"I know."}]}
    report=verify_subtitles(document,transcript,0,5)
    assert report["passed"]
    assert max(abs(anchor["offset_seconds"]) for anchor in report["anchors"])<0.2


def test_clear_missing_speech_and_negation_are_not_ignored():
    document=SubtitleDocument(sha256="synthetic",language="en",encoding="utf-8",cues=[
        SubtitleCue(start_ms=1000,end_ms=3000,text="Everything looks fine.")])
    transcript={"segments":[{"start":1.1,"end":2.8,"text":"Everything looks fine."},
                            {"start":5,"end":5.9,"text":"No!"}]}
    assert not verify_subtitles(document,transcript,0,8)["passed"]
