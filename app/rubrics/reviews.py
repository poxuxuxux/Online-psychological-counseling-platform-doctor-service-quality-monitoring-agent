"""Review urgency and inability to score are independent rubric decisions."""
REVIEW_POLICY = "score-and-review-v1"


def blocking_review_rules(spec, rule_ids, policy=None):
    if policy != REVIEW_POLICY:
        return list(rule_ids)
    rules = {rule["rule_id"]: rule for rule in spec["manual_review"]}
    return [rule_id for rule_id in rule_ids if rules.get(rule_id, {}).get("blocks_score") is not False]
