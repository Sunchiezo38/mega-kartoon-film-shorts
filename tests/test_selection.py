from karton_motion.config import Config
from karton_motion.editorial.selection import candidate_pairs, duplicate_reason,extractive_hooks,grounded_episode,Proposal


def units():
    return [{"id":0,"start":1,"end":4,"text":"We need a solution."},
            {"id":1,"start":12,"end":17,"text":"First try failed."},
            {"id":2,"start":38,"end":42,"text":"The second method worked."},
            {"id":3,"start":50,"end":53,"text":"Another story."}]


def test_automatic_boundaries_include_complete_cues_and_natural_handles():
    rows=candidate_pairs(units(),60,Config(source="source.mp4"))
    assert rows
    for pair in rows:
        assert 42<=pair["end"]-pair["start"]<=48
        selected=[unit for unit in units() if pair["first"]<=unit["id"]<=pair["last"]]
        assert pair["start"]<=selected[0]["start"]
        assert pair["end"]>=selected[-1]["end"]
        assert all(not (unit["start"]<pair["start"]<unit["end"] or unit["start"]<pair["end"]<unit["end"]) for unit in units())


def test_strict_duration_is_possible_only_inside_existing_source_handles():
    config=Config(source="source.mp4",export={"duration":44,"strict_duration":True})
    rows=candidate_pairs(units(),60,config)
    assert rows and all(abs(pair["end"]-pair["start"]-44)<1e-6 for pair in rows)
    config.export.duration=47
    assert not candidate_pairs(units(),60,config)


def test_adjacent_cues_can_start_exactly_at_the_shared_boundary():
    data=[{"id":0,"start":0,"end":10,"text":"Previous context"},
          {"id":1,"start":10,"end":14,"text":"New independent statement"},
          {"id":2,"start":50,"end":52,"text":"Its full resolution"}]
    rows=candidate_pairs(data,60,Config(source="source.mp4"))
    assert any(pair["first"]==1 and pair["start"]==10 for pair in rows)


def test_fallback_hooks_are_whole_source_phrases_with_negation_intact():
    data=[{"id":i,"text":text} for i,text in enumerate([
        "The payment did NOT succeed.","I cancelled the entire purchase.","No money was sent to anyone."])]
    result=extractive_hooks(data)
    assert result["hooks"]==[item["text"] for item in data]
    assert "NOT" in result["hooks"][0]


def test_overlap_text_and_visual_duplicates_have_explanations():
    accepted=[{"interval":[0,45],"transcript":"A complete original story","visual_hashes":["0000000000000000"]}]
    assert duplicate_reason({"interval":[10,55],"transcript":"different"},accepted,.25)=="source_overlap"
    assert duplicate_reason({"interval":[60,105],"transcript":"A complete original story"},accepted,.25)=="text_duplicate"
    assert duplicate_reason({"interval":[60,105],"transcript":"A complete new story","visual_hashes":["0000000000000001"]},accepted,.25)=="visual_and_text_duplicate"
    assert duplicate_reason({"interval":[60,105],"transcript":"A different topic with its own conclusion","visual_hashes":["FFFFFFFFFFFFFFFF"]},accepted,.25) is None


def test_exported_story_does_not_repeat_unverified_model_speaker_or_action_claims():
    data = units()[:3]
    proposal = Proposal(pair_id="p0000", title="Invented rescue", beginning="A rescuer arrives",
                        development="Someone wins", resolution="The city is saved", evidence_ids=[0,2],
                        hooks=[unit["text"] for unit in data], selected_hook=2, hook_reason="Model interpretation")
    episode = grounded_episode(data, {"start":.82,"end":44.5}, proposal, .9)
    assert episode.selected_hook == 0
    assert "rescuer" not in episode.model_dump_json() and "city is saved" not in episode.model_dump_json()
    assert data[-1]["text"] in episode.resolution
    assert "38.000" in episode.resolution


def test_fresh_asr_numpy_timestamps_produce_json_serializable_verdicts():
    import json
    import numpy as np
    from karton_motion.ingest.subtitles import SubtitleDocument, SubtitleCue
    from karton_motion.analysis.subtitle_sync import verify_subtitles
    document = SubtitleDocument(sha256="synthetic", language="en", encoding="utf-8", cues=[
        SubtitleCue(start_ms=1000, end_ms=3000, text="The answer is correct.")])
    transcript = {"segments": [{"start": np.float64(1.05), "end": np.float64(2.95), "text": "The answer is correct."}]}
    report = verify_subtitles(document, transcript, 0, 4)
    assert report["passed"] is True
    assert json.loads(json.dumps(report))["coverage"]["passed"] is True
