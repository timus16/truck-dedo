from pathlib import Path

import yaml

DOMAIN_PATH = Path(__file__).resolve().parents[1] / "domain.yml"

REQUIRED_INTENTS = {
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

REQUIRED_ACTIONS = {
    "action_welcome",
    "action_main_menu",
    "action_vehicle_search",
    "action_submit_seller_request",
    "action_join_transport_group",
    "action_get_location",
    "action_answer_question",
    "action_schedule_followup",
    "action_default_fallback",
}

REQUIRED_FORMS = {"seller_request_form", "group_join_form"}

REQUIRED_RESPONSES = {
    "utter_welcome",
    "utter_main_menu",
    "utter_photo_prompt",
    "utter_seller_confirm",
    "utter_group_confirm",
    "utter_location_confirm",
    "utter_fallback_text",
    "utter_followup_ack",
    "utter_loan_info",
    "utter_price_info",
    "utter_available_info",
}


def load_domain():
    with open(DOMAIN_PATH, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def test_intents_present():
    domain = load_domain()
    assert REQUIRED_INTENTS.issubset(set(domain["intents"]))


def test_actions_present():
    domain = load_domain()
    assert REQUIRED_ACTIONS.issubset(set(domain["actions"]))


def test_forms_present():
    domain = load_domain()
    assert REQUIRED_FORMS.issubset(set(domain["forms"]))
    assert set(domain["forms"]["seller_request_form"]["required_slots"]) == {
        "seller_name",
        "vehicle_details",
        "vehicle_location",
    }
    assert set(domain["forms"]["group_join_form"]["required_slots"]) == {
        "member_name",
        "member_location",
    }


def test_responses_present():
    domain = load_domain()
    assert REQUIRED_RESPONSES.issubset(set(domain["responses"]))


def test_session_config():
    domain = load_domain()
    session_config = domain["session_config"]
    assert session_config["session_expiration_time"] == 60
    assert session_config["carry_over_slots"] is True


def test_entities_present():
    domain = load_domain()
    assert {"vehicle_make", "vehicle_model", "year", "price", "location"}.issubset(
        set(domain["entities"])
    )