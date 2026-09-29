import pytest
from karton_motion.ingest.subtitles import read_subtitles, check_coverage


def test_cyrillic_bom_and_html_are_safe(tmp_path):
    path=tmp_path/"текст.srt"
    path.write_text('1\n00:00:01,125 --> 00:00:03,500\n<i>Привет, мир!</i>\n',encoding="utf-8-sig")
    document=read_subtitles(path)
    assert document.cues[0].text == "Привет, мир!"
    assert document.cues[0].start_ms == 1125


def test_ass_commas_and_vtt_settings(tmp_path):
    path=tmp_path/"dialogue.ass"
    path.write_text('[Events]\nFormat: Layer, Start, End, Style, Text\nDialogue: 0,0:00:01.00,0:00:03.50,Default,{\\b1}Hello, world!\\NSecond line',encoding="utf-8")
    assert read_subtitles(path,language="en").cues[0].text == "Hello, world! Second line"
    path=tmp_path/"text.vtt"
    path.write_text('WEBVTT\n\n00:01.125 --> 00:03.500 align:center\nHello',encoding="utf-8")
    assert read_subtitles(path,language="en").cues[0].end_ms == 3500


def test_empty_or_invalid_subtitles_never_become_silent_success(tmp_path):
    path=tmp_path/"bad.srt"
    for value in ("", "1\nno timestamps\ntext", "1\n00:00:03,000 --> 00:00:01,000\ntext"):
        path.write_text(value,encoding="utf-8")
        with pytest.raises(ValueError):
            read_subtitles(path)


def test_silent_action_is_not_missing_subtitles_but_uncovered_speech_is(tmp_path):
    path=tmp_path/"text.srt"
    path.write_text('1\n00:00:01,000 --> 00:00:03,000\nHello',encoding="utf-8")
    document=read_subtitles(path,language="en")
    assert check_coverage(document,[{"start":1,"end":3}],0,45)["passed"]
    assert not check_coverage(document,[{"start":20,"end":25}],0,45)["passed"]
