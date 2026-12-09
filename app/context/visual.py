"""Bounded, non-scoring visual context. Invalid auxiliary input never blocks text work."""
from collections import Counter
import math

LABELS = {"angry", "disgust", "fear", "happy", "sad", "surprise", "neutral"}


def visual_context(session):
    context = session.get("service_context", {})
    observations = context.get("visual_observations", [])
    if not isinstance(observations, list):
        return []
    result = []
    for row in observations[:2]:
        try:
            if row.get("role_confirmed") is not True or row["role"] not in {"patient", "doctor"}:
                continue
            duration = float(row["duration_seconds"])
            if not math.isfinite(duration) or not 0 < duration <= 300:
                continue
            samples = []
            for sample in row["samples"][:120]:
                t = float(sample["seconds"])
                if math.isfinite(t) and 0 <= t < duration and sample["emotion"] in LABELS:
                    samples.append({"seconds": t, "emotion": sample["emotion"]})
            samples.sort(key=lambda sample: sample["seconds"])
            if not samples:
                continue
            def distribution(values):
                counts = Counter(item["emotion"] for item in values)
                return {key: round(count / len(values), 3) for key, count in counts.items()} if values else {}
            window = min(30, duration / 3)
            # Merge contiguous classifications, never call them the patient's true emotion.
            segments = []
            for sample in samples:
                if (segments and segments[-1]["emotion"] == sample["emotion"]
                        and sample["seconds"] - segments[-1]["end_seconds"] <= max(3, duration / 60)):
                    segments[-1]["end_seconds"] = sample["seconds"]
                    segments[-1]["sample_count"] += 1
                else:
                    segments.append({"start_seconds": sample["seconds"], "end_seconds": sample["seconds"],
                                     "emotion": sample["emotion"], "sample_count": 1})
            # Prefer sustained segments, and cap prompt size independently of video length.
            segments = [s for s in segments if s["sample_count"] >= 2][:16]
            ranges = []
            raw_ranges = context.get("dialogue_time_ranges", [])
            messages = {m["message_id"]: m for m in session["messages"]}
            for span in raw_ranges[:80] if isinstance(raw_ranges, list) else []:
                try:
                    start, end = float(span["start_seconds"]), float(span["end_seconds"])
                    if span.get("verified_by_user") is not True or span["message_id"] not in messages:
                        continue
                    if not all(math.isfinite(x) for x in (start, end)) or not 0 <= start < end <= duration:
                        continue
                    ranges.append({"message_id": span["message_id"], "start_seconds": start, "end_seconds": end})
                except (KeyError, TypeError, ValueError):
                    continue
            result.append({"role": row["role"], "role_confirmed": True, "duration_seconds": duration,
                           "model": "deepface-emotion", "valid_samples": len(samples),
                           "start_distribution": distribution([s for s in samples if s["seconds"] < window]),
                           "end_distribution": distribution([s for s in samples if s["seconds"] >= duration - window]),
                           "segments": segments, "dialogue_time_ranges": ranges,
                           "alignment": "user_verified_ranges" if ranges else "video_overview_only",
                           "discrepancy_note": str(row.get("discrepancy_note", ""))[:500]})
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
    return result


VISUAL_GUIDANCE = """
可选视觉线索仅供D4情绪回应的辅助核对。它是表情分类模型输出，不是真实心理状态或共情结论。
数值评分、适用性和证据引用仍须以具体对话文本与原量表锚点为依据，不凭表情改变权重或分数。
仅使用用户确认的人物角色。仅dialogue_time_ranges中用户核对过的范围可关联话轮；
没有时间范围时仅可作视频概览，不得推断某句话发生于某表情时刻或因果关系。
对照患者表情片段与已对齐的患者陈述、后续医生回应，核对其情境贴合程度；不得机械奖励笑脸或惩罚中性表情。
如果表情分类与文字不一致，在理由中保留具体时间和差异，建议查看原片段；可据文本评分时仍正常评分。
视觉缺失、识别失败、未对齐及仅视觉矛盾均不自动触发NOT_EVALUABLE、复核规则或D6风险；
只有原有文本规则的实质性缺口才阻断评分。视觉片段不能填入文字evidence_ids，仍引用原文证据编号。
"""
