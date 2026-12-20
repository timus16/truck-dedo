from pathlib import Path
from typing import Any, Dict, List

import yaml

DATA_DIR = Path(__file__).resolve().parents[1] / "data"

ALL_INTENTS = {
    "greet",
    "buy_vehicle",
    "sell_vehicle",
    "photo_request",
    "join_group",
    "location",
    "price",
    "loan",
    "available",
    "followup",
    "thankyou",
    "bot_challenge",
    "out_of_scope",
}


def _load(name: str) -> Dict[str, Any]:
    with open(DATA_DIR / name, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _examples(entry: Dict[str, Any]) -> List[str]:
    examples = entry["examples"]
    if isinstance(examples, str):
        return [
            line.strip()[2:]
            for line in examples.splitlines()
            if line.strip().startswith("- ")
        ]
    return list(examples)


def test_every_intent_has_enough_examples():
    data = _load("nlu.yml")
    counts = {entry["intent"]: len(_examples(entry)) for entry in data["nlu"]}
    missing = ALL_INTENTS - set(counts)
    assert not missing, f"intents missing from nlu.yml: {missing}"
    for intent, count in counts.items():
        assert count >= 20, f"intent {intent} has only {count} examples"


def test_nlu_has_entity_annotations():
    data = _load("nlu.yml")
    annotated = 0
    for entry in data["nlu"]:
        for example in _examples(entry):
            if "](" in example:
                annotated += 1
    assert annotated >= 20


def test_buyer_story_exists():
    data = _load("stories.yml")
    stories = {story["story"]: story for story in data["stories"]}
    assert "buyer journey" in stories
    actions = [step.get("action") for step in stories["buyer journey"]["steps"]]
    assert "action_vehicle_search" in actions
    assert "action_answer_question" in actions
    assert "utter_thankyou" in actions


def test_seller_story_exists():
    data = _load("stories.yml")
    stories = {story["story"]: story for story in data["stories"]}
    assert "seller journey with form" in stories
    steps = stories["seller journey with form"]["steps"]
    flattened = [str(step) for step in steps]
    assert any("seller_request_form" in item for item in flattened)
    assert "action_submit_seller_request" in [step.get("action") for step in steps]


def test_group_and_location_stories_exist():
    data = _load("stories.yml")
    names = {story["story"] for story in data["stories"]}
    assert "join transport group journey" in names
    assert "location sharing journey" in names


def test_out_of_scope_story_exists():
    data = _load("stories.yml")
    names = {story["story"] for story in data["stories"]}
    assert "out of scope story" in names


def test_rules_cover_required_behaviours():
    data = _load("rules.yml")
    rules = data["rules"]
    rule_texts = [yaml.safe_dump(rule) for rule in rules]
    joined = "\n".join(rule_texts)
    assert "action_welcome" in joined
    assert "action_main_menu" in joined
    assert "action_vehicle_search" in joined
    assert "nlu_fallback" in joined
    assert "action_default_fallback" in joined
    assert "action_answer_question" in joined
    assert "utter_thankyou" in joined
    assert len(rules) >= 5