"""Evidence-bound local candidate selection with deterministic timing and rejection."""
from __future__ import annotations

import base64
from difflib import SequenceMatcher
import io
import json
import math
from pathlib import Path
import re
from typing import Literal
import cv2
import numpy as np
from PIL import Image, ImageDraw
from pydantic import Field, ValidationError
from ..analysis.semantic_model import LocalSemanticModel, model_identity
from ..analysis.subtitle_sync import verify_subtitles, translation_timing
from ..config import Strict, ManualEpisode
from ..ingest.subtitles import SubtitleDocument
from ..storage.cache import Cache
from ..storage.offline import OfflineGuard
from ..util import atomic_json, log, digest

VERSION = "selection-v1-evidence-pairs"
Rating = Literal[0, 1, 2, 3, 4]


class Proposal(Strict):
    title: str = Field(min_length=1, max_length=70)
    beginning: str = Field(min_length=1, max_length=220)
    development: str = Field(min_length=1, max_length=220)
    resolution: str = Field(min_length=1, max_length=220)
    evidence_ids: list[int] = Field(min_length=2, max_length=5)
    hooks: list[str] = Field(min_length=3, max_length=3)
    selected_hook: Literal[0, 1, 2]
    hook_reason: str = Field(min_length=1, max_length=220)
    pair_id: str


class Proposals(Strict):
    candidates: list[Proposal] = Field(max_length=2)
    rejected_reason: str


class Review(Strict):
    explanation: str = Field(max_length=500)
    ending_status: Literal["resolved", "unresolved", "uncertain"]
    context_status: Literal["standalone", "needs_context", "uncertain"]
    hooks_status: list[Literal["supported", "unsupported", "uncertain"]] = Field(min_length=3, max_length=3)
    interest: Rating
    completeness: Rating
    confidence: Rating


class VisualReview(Strict):
    description: str = Field(max_length=300)
    framing: Rating
    confidence: Rating
    sensitive_data_possible: bool


def speech_units(analysis):
    document = analysis.get("subtitle_document")
    if document:
        return [{"id": index, "start": cue["start_ms"]/1000, "end": cue["end_ms"]/1000, "text": cue["text"]}
                for index, cue in enumerate(document["cues"])]
    return [{"id": index, "start": cue["start"], "end": cue["end"], "text": cue["text"].strip()}
            for index, cue in enumerate(analysis["transcript"]["segments"]) if cue["text"].strip()]


def candidate_pairs(units, duration, config):
    pairs = []
    minimum = config.export.duration if config.export.strict_duration else config.export.min_duration
    maximum = config.export.duration if config.export.strict_duration else config.export.max_duration
    for first, beginning in enumerate(units):
        # Keep a short natural lead, without reintroducing a preceding sentence.
        start = max(0, beginning["start"]-.18,
                    units[first-1]["end"] if first else 0)
        if start > beginning["start"]+.001:
            continue
        for last in range(first+1, len(units)):
            closing = units[last]
            if closing["end"]-start > maximum:
                break
            next_start = units[last+1]["start"] if last+1 < len(units) else duration
            end = min(duration, closing["end"]+2.5, next_start)
            if end < closing["end"]:
                continue
            if config.export.strict_duration:
                wanted = start+config.export.duration
                if not closing["end"]+.08 <= wanted <= min(next_start-.08, closing["end"]+3, duration):
                    continue
                end = wanted
            if minimum-1e-6 <= end-start <= maximum+1e-6:
                pairs.append({"id": f"p{len(pairs):04d}", "first": beginning["id"], "last": closing["id"],
                              "start": round(start, 6), "end": round(end, 6),
                              "duration": round(end-start, 3)})
    return pairs


def windows(pairs, units, seconds):
    stride = max(15, seconds-50)
    buckets = {}
    for pair in pairs:
        buckets.setdefault(int(pair["start"]//stride), []).append(pair)
    for _, choices in sorted(buckets.items()):
        # Several boundary variants compete, not hundreds of arbitrary times.
        choices = sorted(choices, key=lambda p: (abs(p["duration"]-45), p["start"]))[:16]
        first, last = min(p["first"] for p in choices), max(p["last"] for p in choices)
        context = [unit for unit in units if first <= unit["id"] <= last]
        yield choices, context


def normalized_words(text):
    return re.findall(r"[\w']+", text.casefold())


def extractive_hooks(units):
    """Use complete supplied phrases; never remove negation to shorten a hook."""
    eligible=[]
    for unit in units:
        text=unit["text"].strip()
        if 12<=len(text)<=70 and 3<=len(text.split())<=10 and "@" not in text and not re.search(r"\d{6}",text):
            if text not in [item["text"] for item in eligible]:
                eligible.append(unit)
    if len(eligible)<3:
        return None
    selected=[eligible[0],eligible[len(eligible)//2],eligible[-1]]
    if len({item["text"] for item in selected})!=3:
        return None
    return {"hooks":[item["text"] for item in selected],"evidence_ids":[item["id"] for item in selected],
            "method":"complete verbatim source phrases; no invented words or missing negations"}


def grounded_episode(units, pair, proposal, score):
    """Keep model interpretations out of viewer-facing factual descriptions.

    A small model can confidently assign a line to the wrong speaker. Until
    speaker/action grounding is independently available, automatic titles,
    hooks and story summaries quote complete source phrases with timestamps.
    """
    evidence = []
    hooks = []
    for hook in proposal.hooks:
        match = next((unit for unit in units if normalized_words(unit["text"]) == normalized_words(hook)), None)
        if match is None:
            break
        evidence.append(match)
        hooks.append(match["text"].strip())
    if len(hooks) != 3 or len(set(hooks)) != 3:
        fallback = extractive_hooks(units)
        if fallback is None:
            return None
        hooks = fallback["hooks"]
        evidence = [next(unit for unit in units if unit["id"] == number) for number in fallback["evidence_ids"]]
    selected = min(range(3), key=lambda index: evidence[index]["start"])
    def quote(rows):
        return " ".join(f"[{row['start']:.3f}–{row['end']:.3f} с] «{row['text']}»" for row in rows)
    middle = max(1, len(units)//2)
    return ManualEpisode(start=pair["start"], end=pair["end"], title=hooks[selected], hooks=hooks,
                         selected_hook=selected,
                         reason=("Выбрана наиболее ранняя из трёх полных исходных реплик: она вводит ситуацию. "
                                 f"Оценка кандидата локальной моделью: {score:.3f}; её интерпретация требует просмотра. "
                                 "Хуки и описание используют исходные слова, без предположений о говорящем и скрытых действиях."),
                         beginning=quote(units[:1]), development=quote(units[middle:middle+1]), resolution=quote(units[-2:]))


def duplicate_reason(candidate, accepted, max_overlap):
    a, b = candidate["interval"]
    for other in accepted:
        x, y = other["interval"]
        overlap = max(0, min(b, y)-max(a, x))/min(b-a, y-x)
        if overlap > max_overlap:
            return "source_overlap"
        similarity = SequenceMatcher(None, normalized_words(candidate["transcript"]), normalized_words(other["transcript"])).ratio()
        if similarity > .88:
            return "text_duplicate"
        left, right = candidate.get("visual_hashes", []), other.get("visual_hashes", [])
        if left and right:
            distance = float(np.median([min((int(a, 16)^int(b, 16)).bit_count() for b in right) for a in left]))
            if distance <= 4 and similarity > .55:
                return "visual_and_text_duplicate"
    return None


def visual_evidence(config, pair):
    times = np.linspace(pair["start"]+.12, pair["end"]-.16, 4).tolist()
    capture = cv2.VideoCapture(str(config.source))
    sheet = Image.new("RGB", (960, 520), "#111317")
    hashes, sharpness, brightness = [], [], []
    try:
        for index, seconds in enumerate(times):
            capture.set(cv2.CAP_PROP_POS_MSEC, seconds*1000)
            ok, image = capture.read()
            if not ok:
                raise ValueError("Cannot decode candidate review frames")
            gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            small = cv2.resize(gray, (32, 32)).astype(np.float32)
            dct = cv2.dct(small)[:8, :8].flatten()
            bits = dct > np.median(dct[1:])
            hashes.append(f"{sum(int(bit)<<n for n,bit in enumerate(bits)):016x}")
            sharpness.append(float(cv2.Laplacian(cv2.resize(gray,(320,180)),cv2.CV_64F).var()))
            brightness.append(float(gray.mean()))
            frame = Image.fromarray(cv2.cvtColor(image, cv2.COLOR_BGR2RGB))
            frame.thumbnail((480, 230), Image.Resampling.LANCZOS)
            x, y = (index%2)*480, (index//2)*260
            sheet.paste(frame, (x+(480-frame.width)//2, y+30+(230-frame.height)//2))
            ImageDraw.Draw(sheet).text((x+12,y+7), f"{seconds:.2f} s", fill="white")
    finally:
        capture.release()
    target = config.work_dir/"local/selection-frames"/(pair["id"]+".jpg")
    target.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(target, quality=90)
    memory = io.BytesIO();sheet.save(memory, format="JPEG", quality=85)
    quality = min(1, math.log1p(float(np.median(sharpness)))/6)
    if sum(value < 8 for value in brightness) >= 2:
        quality *= .3
    return base64.b64encode(memory.getvalue()).decode(), {"visual_hashes": hashes, "sample_times": times,
                "sharpness": sharpness, "brightness": brightness, "quality": quality,
                "limits": "Four sampled frames do not certify action continuity or privacy"}


def select(config, analysis):
    units = speech_units(analysis)
    duration = float(analysis["probe"]["format"]["duration"])
    pairs = candidate_pairs(units, duration, config)
    if not pairs:
        atomic_json(config.work_dir/"local/selection.json", {"accepted": [], "rejected": [{"reason": "No complete speech intervals fit the configured duration budget"}]})
        raise ValueError("No complete intervals fit the duration budget; use a different source or duration profile")
    identity = model_identity(config)
    cache = Cache(config.cache_root)
    settings = {"units": units, "export": config.export.model_dump(), "editing": config.editing.model_dump(),
                "model": identity, "context": config.models.num_ctx, "seed": config.seed, "profile": config.content_profile,
                "selector_sha256": digest(Path(__file__)), "client_sha256": digest(Path(__file__).parents[1]/"analysis/semantic_model.py")}
    key = cache.key("selection", analysis["source_sha256"], settings, VERSION)
    saved = cache.get("selection", key)
    if saved:
        atomic_json(config.work_dir/"local/selection.json", {**saved, "cache_hit": True})
        return [ManualEpisode.model_validate(item["episode"]) for item in saved["accepted"]], saved
    proposed, rejected, calls = [], [], []
    with OfflineGuard(), LocalSemanticModel(config) as model:
        for window_index, (choices, context) in enumerate(windows(pairs, units, config.editing.semantic_window_seconds)):
            prompt = (
                "Из речи выбери до ДВУХ самостоятельных эпизодов. Начало должно вводить ситуацию, конец давать ответ/результат/шутку. "
                "Не бери середину незаконченного спора или продолжение без понятного контекста. Можно вернуть candidates=[]. "
                "Не начинай с зависимых ответов вроде «Я знаю» или «Да»: лучше целое обвинение, вопрос или объяснение. "
                "Не выбирай по близости к 45 секундам: все предложенные длительности уже подходят. "
                "Выбери pair_id только из вариантов: времена уже проверены движком. evidence_ids — номера реальных реплик внутри пары. "
                "Дай ровно 3 честных хука по-русски, каждый до 10 слов и 70 символов, без выдуманных цитат и событий. "
                "Сохраняй отрицания. Не используй имена, платёжные и контактные данные. Кратко опиши beginning, development, resolution и hook_reason. "
                "rejected_reason объясняет слабые варианты.\nРЕПЛИКИ:\n"+json.dumps(context, ensure_ascii=False)+
                "\nРАЗРЕШЁННЫЕ ПАРЫ:\n"+json.dumps([
                    {**pair,"opening":next(unit["text"] for unit in context if unit["id"]==pair["first"]),
                     "closing":next(unit["text"] for unit in context if unit["id"]==pair["last"])} for pair in choices], ensure_ascii=False))
            try:
                schema=Proposals.model_json_schema()
                schema["$defs"]["Proposal"]["properties"]["pair_id"]["enum"]=[pair["id"] for pair in choices]
                raw, metrics = model.generate(prompt, schema)
                calls.append(metrics)
                atomic_json(config.work_dir/f"local/selection-proposals/window-{window_index:02d}.json",{"proposal":raw,"metrics":metrics})
                proposal = Proposals.model_validate(raw)
            except (ValidationError, json.JSONDecodeError, ValueError) as error:
                rejected.append({"window": window_index, "reason": "invalid_model_proposal", "error_type": type(error).__name__})
                continue
            allowed = {pair["id"]: pair for pair in choices}
            for item in proposal.candidates:
                if len(proposed) >= config.editing.max_candidates:
                    break
                pair = allowed.get(item.pair_id)
                if pair is None or any(evidence not in {unit["id"] for unit in units if pair["first"] <= unit["id"] <= pair["last"]} for evidence in item.evidence_ids):
                    rejected.append({"pair_id": item.pair_id, "reason": "unverifiable_evidence"});continue
                if any(len(hook)>70 or len(hook.split())>10 for hook in item.hooks) or len(set(item.hooks)) != 3:
                    rejected.append({"pair_id": item.pair_id, "reason": "hooks_too_long_or_duplicated"});continue
                if any(p["proposal"].pair_id == item.pair_id for p in proposed):
                    continue
                proposed.append({"proposal": item, "pair": pair})
            if proposal.rejected_reason:
                rejected.append({"window": window_index, "reason": "editorial_observation", "detail": proposal.rejected_reason})
            log("selection", "proposed", window=window_index, candidates=len(proposed))
            if len(proposed) >= config.editing.max_candidates:
                break
        # A proposal may include the first line of an unrelated following scene.
        # Independently review the nearest shorter, cue-complete boundary too;
        # never trim a line or reuse the longer candidate's verdict.
        for entry in list(proposed):
            if len(proposed) >= config.editing.max_candidates:
                break
            original = entry["pair"]
            shorter = [pair for pair in pairs if pair["first"] == original["first"]
                       and original["end"]-6 <= pair["end"] < original["end"]
                       and not any(item["pair"]["id"] == pair["id"] for item in proposed)]
            if not shorter:
                continue
            pair = min(shorter, key=lambda value: value["end"])
            evidence = [number for number in entry["proposal"].evidence_ids if pair["first"] <= number <= pair["last"]]
            if not evidence:
                continue
            variant = entry["proposal"].model_copy(update={"pair_id": pair["id"], "evidence_ids": evidence})
            proposed.append({"proposal": variant, "pair": pair, "boundary_variant_of": original["id"]})
        reviewed = []
        for entry in proposed:
            item, pair = entry["proposal"], entry["pair"]
            selected = [unit for unit in units if pair["first"] <= unit["id"] <= pair["last"]]
            contact, visual = visual_evidence(config, pair)
            prompt = (
                "Независимо проверь короткий эпизод ПО СМЫСЛУ РЕПЛИК. Сначала explanation: назови постановку, ответ и остаётся ли незавершённый вопрос. "
                "Не считай предложение доказательством. ending_status=resolved если есть сказанная развязка, ответ или шутка; unresolved если мысль обрывается; uncertain если понять нельзя. "
                "context_status=standalone если зритель поймёт ситуацию из этих реплик. hooks_status — по порядку supported/unsupported/uncertain: нет ли выдумок, неверного отрицания или цитаты. "
                "Реплика подтверждает, что персонаж это сказал: для фразы о десяти минутах не нужен таймер в кадре. "
                "Развязка может быть сказанным ответом, шуткой или эмоциональной реакцией; не обязательно физическим действием. "
                "interest/completeness/confidence: целые 0..4 (0 плохо, 4 сильно). Вердикт должен соответствовать твоему explanation. Кадры проверяет отдельный этап.\n"
                "РЕПЛИКИ:"+json.dumps(selected, ensure_ascii=False)+"\nПРЕДЛОЖЕНИЕ:"+item.model_dump_json())
            try:
                raw, metrics = model.generate(prompt, Review.model_json_schema())
                calls.append(metrics)
                atomic_json(config.work_dir/f"local/selection-proposals/review-{pair['id']}.json",{"review":raw,"metrics":metrics})
                review = Review.model_validate(raw)
                visual_raw,visual_metrics=model.generate(
                    "Оцени только видимые четыре кадра. Опиши, что видно. framing и confidence — целые 0..4: можно ли сохранить значимые лица/действие в вертикальном видео, допустим fit или split. "
                    "sensitive_data_possible=true, если видны личные, контактные или платёжные данные. Не переписывай их. Не оценивай развязку сюжета по выборочным кадрам.",
                    VisualReview.model_json_schema(),[contact])
                calls.append(visual_metrics)
                visual_review=VisualReview.model_validate(visual_raw)
            except (ValidationError, ValueError, json.JSONDecodeError) as error:
                rejected.append({"pair_id": pair["id"], "reason": "invalid_visual_review", "error_type": type(error).__name__});continue
            components = {"interest": review.interest/4, "completeness": review.completeness/4,
                          "framing": visual_review.framing/4, "confidence": review.confidence/4, "image_quality": visual["quality"]}
            score = .30*components["interest"]+.32*components["completeness"]+.14*components["framing"]+.14*components["confidence"]+.10*components["image_quality"]
            reasons = []
            if review.ending_status!="resolved" or review.context_status!="standalone" or review.completeness < 3:
                reasons.append("incomplete_or_context_dependent")
            hook_fallback=None
            if not all(status=="supported" for status in review.hooks_status):
                hook_fallback=extractive_hooks(selected)
                if hook_fallback:
                    item.hooks=hook_fallback["hooks"]
                    item.selected_hook=0
                    item.hook_reason="Использована целая реплика из начала эпизода; альтернативы дословно взяты из исходных субтитров с сохранением отрицаний."
                else:
                    reasons.append("unsupported_hook")
            if score < config.editing.min_score:reasons.append("score_below_threshold")
            record = {"pair_id": pair["id"], "interval": [pair["start"],pair["end"]], "score": round(score,4),
                      "components": components, "review": review.model_dump(), "visual": visual,
                      "visual_review":visual_review.model_dump(),
                      "visual_hashes": visual["visual_hashes"], "transcript": " ".join(unit["text"] for unit in selected),
                      "evidence_ids": item.evidence_ids, "subtitle_sync": None,
                      "proposal":item.model_dump(),"hook_fallback":hook_fallback,
                      "boundary_variant_of":entry.get("boundary_variant_of")}
            if reasons:
                rejected.append({**record, "reasons": reasons});continue
            episode = grounded_episode(selected, pair, item, score)
            if episode is None:
                rejected.append({**record, "reasons": ["insufficient_grounded_hooks"]});continue
            record["model_interpretation_unverified"] = True
            record["public_description_method"] = "complete source quotes; model speaker/action attributions are not used"
            record["episode"] = episode.model_dump()
            reviewed.append(record)
    accepted = []
    for candidate in sorted(reviewed, key=lambda item: item["score"], reverse=True):
        duplicate = duplicate_reason(candidate, accepted, config.editing.max_overlap)
        if duplicate:
            rejected.append({**candidate, "reasons": [duplicate]});continue
        if len(accepted) >= config.export.count:
            rejected.append({**candidate, "reasons": ["output_limit"]});continue
        if config.mode=="film" and config.subtitles.verify_sync:
            # VAD can stretch sparse speech across removed silence. Verify each
            # complete candidate independently, with VAD off and original PTS.
            # The semantic model has been unloaded before ASR is loaded here.
            from ..analysis.local_models import transcribe
            start,end=candidate["interval"]
            with OfflineGuard():
                transcript=transcribe(config,analysis["source_sha256"],[(start,end)])
            reference=SubtitleDocument.model_validate(analysis["reference_document"])
            document=SubtitleDocument.model_validate(analysis["subtitle_document"])
            sync=verify_subtitles(reference,transcript,start,end)
            if document.sha256!=reference.sha256:
                sync["translation_timing"]=translation_timing(reference,document,start,end)
                sync["passed"] = bool(sync["passed"] and sync["translation_timing"]["passed"])
            sync["asr_scope"]="independent candidate interval, VAD disabled"
            candidate["subtitle_sync"]=sync
            if not sync["passed"]:
                rejected.append({**candidate,"reasons":["subtitle_sync_failed"]});continue
        accepted.append(candidate)
    report = {"schema_version": 1, "method": "local evidence-bound semantic selection and sampled visual review",
              "processor_version": VERSION, "model": identity, "accepted": accepted, "rejected": rejected,
              "enumerated_pairs": len(pairs), "proposed": len(proposed), "calls": calls,
              "cache_hit": False, "needs_human_review": True, "full_playback_reviewed": False}
    atomic_json(config.work_dir/"local/selection.json", report)
    if not accepted:
        raise ValueError("No candidate passed meaning, evidence and subtitle checks; see local/selection.json")
    cache.put("selection", key, report)
    return [ManualEpisode.model_validate(item["episode"]) for item in accepted], report
