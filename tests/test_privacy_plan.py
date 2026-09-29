from karton_motion.privacy.plan import speech_mutes
from karton_motion.privacy.text import redact_tree


def test_private_subtitle_with_uncertain_alignment_mutes_complete_phrase():
    document={"cues":[{"start_ms":1000,"end_ms":3000,"text":"Contact alice@example.test"},
                      {"start_ms":5000,"end_ms":6000,"text":"This is not a payment."}]}
    mutes,report=speech_mutes({"segments":[]},document,0,8)
    assert mutes==[[.88,3.12]]
    assert report and "alice" not in str(report)
    assert report[0]["alignment"]=="whole phrase with 120 ms handles"


def test_exported_nested_credentials_are_removed_even_without_token_prefix():
    value={"metadata":{"api_key":"synthetic-credential","authorization":"anything-private"},
           "frame":450,"notes":"Not a secret."}
    result=redact_tree(value)
    assert "synthetic-credential" not in str(result) and "anything-private" not in str(result)
    assert result["frame"]==450
