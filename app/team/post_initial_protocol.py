# 环节：初评后三阶段赋权；用途：先完整独立初评，再由Leader不受同伴适用性意见限制地选项赋权。
import copy

from app.context.visual import VISUAL_GUIDANCE, visual_context
from app.domain.models import now
from app.rubrics.reviews import REVIEW_POLICY
from app.team.lead_protocol import LEADER, PERSPECTIVES, LeaderProtocol, initialize_protocol
from app.team.prompts_post_initial import INITIAL_ALL, STAGE_PROMPTS
from app.team.protocol_models import Plan
from app.team.state import event
from app.team.tools import TeamTools
from app.team.weights import average_stage_weights, normalize_weights

PROTOCOL_V2 = "leader-review-v2"
WEIGHT_POLICY = "three-stage-normalize-mean-v1"
INITIAL_GROUPS = {
    "evaluator:effectiveness": ({"D3"}, "专业信息咨询 Agent"),
    "evaluator:empathy": ({"D1", "D4"}, "情感-评价支持 Agent"),
    "evaluator:collaboration": ({"D2", "D5", "D6"}, "行动与资源支持 Agent"),
}


def initialize_post_initial(skills, run_id):
    team = initialize_protocol(skills, run_id)
    team.update(protocol=PROTOCOL_V2, phase="initial", weighting_stages={})
    team["prompt_version"] = "post-initial-prompts-2.2.0"
    team["review_policy"] = REVIEW_POLICY
    team["grouped_initial"] = True
    mids = list(skills["metrics"])
    for current in team["tasks"].values():
        current.update(metric_ids=mids, skills_read=True)
    for agent, (dimensions, name) in INITIAL_GROUPS.items():
        team["tasks"][agent].update(
            metric_ids=[mid for mid in mids if skills["metrics"][mid]["dimension_id"] in dimensions],
            perspective=name,
        )
    return team


class PostInitialProtocol(LeaderProtocol):
    def _base(self, data, agent, purpose, requested):
        payload = super()._base(data, agent, purpose, requested)
        # Keep full sampled records in the run, never repeat them in every model call.
        auxiliary = visual_context(data["session"])
        payload["dialogue"]["service_context"] = dict(payload["dialogue"].get("service_context", {}))
        payload["dialogue"]["service_context"].pop("visual_observations", None)
        if auxiliary:
            payload["visual_auxiliary"] = auxiliary
        payload["protocol"] = PROTOCOL_V2
        if data["team"].get("grouped_initial"):
            payload.pop("finding_schema", None)
        if purpose == "initial_evaluation":
            payload.pop("weights", None)
            payload["initial_scope"] = ("assigned_dimensions" if data["team"].get("grouped_initial")
                                        else "all_catalog_metrics")
        return payload

    def _prepare_initial(self, data):
        team = data["team"]
        if "all_metrics_assigned" in team:
            return
        data["team_plan"] = {"planning_complete": False, "selected_metric_ids": [],
                             "weights": {}, "initial_metric_ids": list(data["skills"]["metrics"])}
        for current in team["tasks"].values():
            current["time_facts"] = TeamTools.time_facts(data["session"])
        for message in data["session"]["messages"]:
            if (message["message_kind"] == "dialogue" and message["modality"] == "text"
                    and message["role"] in {"doctor", "patient"} and message["content"].strip()):
                eid = "e-" + message["message_id"]
                team["evidence"][eid] = {"evidence_id": eid, "session_id": data["session"]["session_id"],
                    "message_id": message["message_id"], "turn_id": message["sequence"],
                    "speaker": message["role"], "original_text": message["content"],
                    "source_agent": "context_manager", "related_indicators": [], "created_at": now()}
        for agent in PERSPECTIVES:
            current = team["tasks"][agent]
            if team.get("grouped_initial"):
                # A configuration blocker is already a definitive reason to leave the score empty.
                for mid in current["metric_ids"]:
                    blockers = data["skills"]["metrics"][mid].get("scoring_blockers", [])
                    if blockers and mid not in current["findings"]:
                        self.tools.submit(data, agent, {"findings": [{
                            "metric_id": mid, "status": "NOT_EVALUABLE", "score": None,
                            "reason": "该指标的计分规则当前禁用数值评分，保留待复核。",
                            "review_rule_ids": blockers,
                        }]})
                        event(team, agent, "initial_scoring_blocked", {"metric_id": mid, "rules": blockers})
            self._send_once(data, "task:" + agent, LEADER, agent, "TASK_ASSIGNMENT",
                            {"metric_ids": current["metric_ids"],
                             "scope": "assigned_metrics_initial_only", "weighting": "not_yet_performed"})
        team["all_metrics_assigned"] = True

    async def _initial(self, data):
        self._prepare_initial(data)
        await super()._initial(data)
        if data["team"]["phase"] == "report":
            data["team"]["phase"] = "scenario"

    async def _ask(self, data, requests):
        # Keep the historical protocol's prompts immutable; only replace the v2 initial prompt.
        suffix = ("\n本协议的保留集合在全量初评之后由Leader确定，不受评价者适用性意见限制。"
                  "若当前保留项在初评中被标为不适用，必须按Leader问题重新核对触发事实，"
                  "可以有据修订也可以有据反对，不能仅沿用旧标记。权重为三阶段平均，无等权起点或±20%限幅。")
        requests = [(agent, purpose, INITIAL_ALL if purpose == "initial_evaluation"
                     else system.replace("和同一±20%约束", "") + suffix, payload, schema)
                    for agent, purpose, system, payload, schema in requests]
        if data["team"].get("review_policy") == REVIEW_POLICY:
            old_rule = ("初评、Leader报告和修订建议都遵守同一规则：review_rule_ids非空表示尚有待复核条件，\n"
                        "必须NOT_EVALUABLE且score=null；不能同时保留数值分。复核条件有据解决后再移除对应规则并评分。")
            new_rule = ("复核规则中blocks_score=false表示保留人工复核提醒，但允许有依据的数值评分；"
                        "其他规则默认阻断评分，未解决时用NOT_EVALUABLE和空分。每次声明待核查都要写出"
                        "具体原文疑点、缺少的信息和对适用性/锚点的影响，不能只因无法完全排除就留空。")
            new_rule += "仅有提醒规则不能作为留空理由；若仍不能评分，应指出具体阻断原因及对应规则。"
            scope = ("\n评价范围按dialogue.evaluation_scope确定。provided_dialogue时仅评价提交的"
                     "dialogue.messages，每次提交视为一轮；service_window时仍需尊重服务窗口完整性标记。"
                     "不要推断整个咨询或未来的表现。observation_complete只描述当前评价范围。"
                     "可以据已完成的具体互动评价回应质量；末尾未回复不等于超时或永远未回复。"
                     "一般性痛苦表达不自动触发D6，按明确触发条件核对上下文。"
                     "D1.2应先核对有无两处可比较的信息，一致时可给高分，不能因没有矛盾就判不适用。")
            scope += ("Leader应逐项核对待核查理由，不能指出具体原文缺口及对评分的影响时，"
                      "应重新检查适用性和锚点。真实缺口不能为凑总分删除。"
                      "history_complete=false本身不代表当前文本不完整；只有缺失历史确实影响本项"
                      "适用性或评分时才说明具体缺口，不要求为当前文本评价补齐历次咨询。")
            requests = [(a, purpose, system.replace(old_rule, new_rule).replace(
                "只要review_rule_ids非空，status必须为NOT_EVALUABLE且score=null；先解决待核查规则才能给数值分。",
                "") + scope, payload, schema) for a, purpose, system, payload, schema in requests]
        if data["team"].get("grouped_initial"):
            requests = [(agent, purpose, self._grouped_prompt(purpose, system), payload, schema)
                        for agent, purpose, system, payload, schema in requests]
        if visual_context(data["session"]):
            requests = [(a, p, system + VISUAL_GUIDANCE, payload, schema)
                        for a, p, system, payload, schema in requests]
        return await super()._ask(data, requests)

    @staticmethod
    def _grouped_prompt(purpose, system):
        if purpose == "initial_evaluation":
            return system.replace(
                "本协议先全指标独立初评，再由Leader选择和赋权。逐项评价完整候选库，当前批次只返回requested_metric_ids。",
                "本协议先按维度分工初评，再由Leader选择和赋权。只评本批requested_metric_ids，不替其他Agent初评。",
            )
        system = system.replace("三份全量初评", "三份分工初评（合计覆盖完整目录，每项一份）")
        system = system.replace(
            "阶段2评分与证据分布：查看三方初评、原文和已确认情境，检查状态、分差、证据与理由。\n"
            "分数接近或证据充分可以支持保留，但不是唯一条件；分差大、低分、难评不等于不重要。",
            "阶段2评分与证据分布：逐项核对负责人初评、原文与已确认情境。每项仅一份初评，"
            "依据证据与任务相关性决定是否保留；低分和难评不等于不重要。",
        ).replace("同分不等于事实正确。", "")
        system = system.replace(
            "不取多数票或平均来代替判断。score_gaps中的原始分差>=3必须在question提出有针对性的问题；\n"
            "分差小也要检查事实、证据、适用性冲突。不要直接要求统一数字或重跑所有项目。",
            "每项仅一份负责人初评。发现证据矛盾、适用性疑点或与负责人结论不一致时，在question明确核对事项。",
        ).replace("三方都须检查综合报告而非只审大分差。", "三方都须检查综合报告。")
        if purpose.startswith("evaluator_feedback_"):
            system += "\nown_initial和own_latest只包含你有记录的项目；没有初评的项目直接核对P0及原文，仍须提交反馈。"
            system += ("\n本批包含多个指标，每项都要返回反馈。reason尽量控制在60至120字，"
                       "用证据编号定位即可，不重复整段原文。只有需要提出具体新判断时才填revised_finding，"
                       "否则设为null。agree必须issue_type=none；仍有疑点请用disagree或insufficient。")
        return system

    def _gaps(self, data):
        if data["team"].get("grouped_initial"):
            return {}
        plan = data.get("team_plan", {})
        if not plan.get("planning_complete"):
            return super()._gaps({**data, "team_plan": {**plan, "selected_metric_ids": list(data["skills"]["metrics"])}})
        return super()._gaps(data)

    async def _scenario(self, data):
        await self._stage(data, "scenario", "distribution")

    async def _distribution(self, data):
        await self._stage(data, "distribution", "relevance")

    async def _relevance(self, data):
        await self._stage(data, "relevance", "selection")

    async def _stage(self, data, stage, next_phase):
        mids = list(data["skills"]["metrics"])
        purpose = "leader_weight_" + stage
        payload = self._base(data, LEADER, purpose, mids)
        payload.pop("weights", None)
        payload.pop("finding_schema", None)
        # Selection needs definitions and triggers, not scoring anchors or the
        # full per-metric execution manual. Keep the distribution request bounded.
        stage_fields = {"metric_id", "name", "dimension_id", "status", "definition",
                        "applicability", "scoring_blockers"}
        payload["frozen_skills"] = {
            mid: {key: value for key, value in spec.items() if key in stage_fields}
            for mid, spec in payload["frozen_skills"].items()
        }
        payload["previous_weighting_stages"] = copy.deepcopy(data["team"]["weighting_stages"])
        if stage == "distribution":
            finding_fields = {"metric_id", "status", "score", "reason", "evidence_ids",
                              "review_rule_ids"}
            payload["initial_evaluations"] = {
                agent: {mid: {key: value for key, value in finding.items()
                              if key in finding_fields}
                        for mid, finding in findings.items()}
                for agent, findings in data["team"]["initial_evaluations"].items()
            }
            if not data["team"].get("grouped_initial"):
                payload["score_gaps"] = data["team"]["initial_score_gaps"]
        # Scenario is committed before any score is exposed; relevance emphasizes patient needs.
        if stage == "relevance":
            payload["patient_statements"] = [m for m in payload["dialogue"]["messages"] if m["role"] == "patient"]
        results = await self._ask(data, [(LEADER, purpose, STAGE_PROMPTS[stage], payload, Plan.model_json_schema())])
        for agent, _, raw in results:
            if raw is None:
                continue
            try:
                proposal = Plan.model_validate(raw)
                ids = [item.metric_id for item in proposal.selected + proposal.excluded]
                if len(ids) != len(set(ids)) or set(ids) != set(mids):
                    raise ValueError("Every catalog metric must occur exactly once in this Leader stage")
                candidates = {item.metric_id: item.candidate_weight for item in proposal.selected}
                vector = normalize_weights(candidates)
                stored = {**proposal.model_dump(), "stage": stage, "weights": vector,
                          "candidate_weights": candidates}
                data["team"]["weighting_stages"][stage] = stored
                event(data["team"], LEADER, "weighting_stage_completed", copy.deepcopy(stored))
                data["team"]["phase"] = next_phase
            except (ValueError, TypeError, KeyError) as error:
                self._error(data, agent, purpose, stage, error)
        self._check_failed(data)

    async def _selection(self, data):
        team = data["team"]
        stages = [team["weighting_stages"][stage] for stage in ("scenario", "distribution", "relevance")]
        try:
            weights = average_stage_weights([stage["weights"] for stage in stages])
        except ValueError:
            # Do not silently divide by two or invent equal weights for a failed analysis.
            from app.team.lead_protocol import ProtocolStop
            raise ProtocolStop("weight_stage_incomplete") from None
        all_mids = list(data["skills"]["metrics"])
        reasons = {mid: "; ".join(item["reason"] for stage in stages for item in stage["selected"]
                                  if item["metric_id"] == mid) for mid in weights}
        data["team_plan"] = {
            "planning_complete": True, "policy": PROTOCOL_V2, "weight_policy": WEIGHT_POLICY,
            "selected_metric_ids": list(weights), "initial_metric_ids": all_mids,
            "weights": weights, "candidate_weights": weights, "weight_deviation": None,
            "context_summary": stages[0]["context_summary"],
            "selected": [{"metric_id": mid, "reason": reasons[mid], "candidate_weight": w}
                         for mid, w in weights.items()],
            "excluded": [{"metric_id": mid, "reason": "; ".join(item["reason"] for stage in stages
                          for item in stage["excluded"] if item["metric_id"] == mid)}
                         for mid in all_mids if mid not in weights],
            "weighting_stages": copy.deepcopy(stages),
        }
        for current in team["tasks"].values():
            # Preserve all original findings; only subsequent feedback is scoped to Leader's choice.
            current["metric_ids"] = list(weights)
        for agent in PERSPECTIVES:
            self._send_once(data, "selection:" + agent, LEADER, agent, "SELECTION_AND_WEIGHTS",
                            data["team_plan"])
        event(team, LEADER, "plan_frozen_after_initial", copy.deepcopy(data["team_plan"]))
        team["score_gaps"] = self._gaps(data)
        team["phase"] = "report"
