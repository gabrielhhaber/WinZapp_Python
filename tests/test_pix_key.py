"""A Pix key sent in a chat is not an order update.

Reported 2026-12-09: a Pix key sent from the phone to a group showed in WinZapp
as "Order update, reference 4WX72TE5PPD: payment requested, total R$ 0.00"
although nobody had made an order. The log held only the type
(`orderUpdateMessage`), so these fixtures follow the shape WinZapp itself sends
(`neonize_bridge/interactive_send.py` pix_params, from wa-js sendPixKeyMessage):
what tells a key from an order is a `pix_static_code` payment setting and an
order without an amount.
"""

import json
import logging
from types import SimpleNamespace

import pytest

from core import commerce, pix_key
from core.commerce import ORDER_UPDATE_MESSAGE_TYPE
from tests.locales import load_strings, registered_locale_codes

KEY = "a1b2c3d4-0000-4000-8000-123456789abc"
STRINGS = load_strings("en-US")
I18N = SimpleNamespace(t=lambda key: STRINGS[key].replace("&", ""))


def pix_params(key_type="EVP", name="Maria Silva", key=KEY, instructions="", **over):
    params = {
        "order": {"items": [{"name": "", "retailer_id": "custom-item-4WX72TE5PPD",
                             "amount": {"offset": 1, "value": 0}, "quantity": 0}],
                  "order_type": "ORDER_WITHOUT_AMOUNT", "status": "payment_requested",
                  "subtotal": {"value": 0, "offset": 1}},
        "total_amount": {"value": 0, "offset": 1}, "reference_id": "4WX72TE5PPD",
        "payment_settings": [
            {"type": "pix_static_code",
             "pix_static_code": {"key_type": key_type, "merchant_name": name, "key": key}},
            {"type": "cards", "cards": {"enabled": False}}],
        "external_payment_configurations": [
            {"payment_instruction": instructions, "type": "payment_instruction"}],
        "additional_note": "", "currency": "BRL", "type": "physical-goods"}
    params.update(over)
    return params


def raw_update(params, flow="payment_info", from_me=False):
    return {"id": f"{'true' if from_me else 'false'}_111-0@g.us_3EB0PIXPIXPIXPIXPIX", "type": "interactive",
            "nativeFlowName": flow, "fromMe": from_me,
            "interactivePayload": {"buttons": [{"name": flow, "buttonParamsJson": json.dumps(params)}]}}


def stored(params, from_me=False, flow="payment_info"):
    """The message as WinZapp keeps it: what order_update_payload kept."""
    payload = commerce.order_update_payload(raw_update(params, flow, from_me))
    return {"messageType": ORDER_UPDATE_MESSAGE_TYPE, "key": {"fromMe": from_me},
            "message": {ORDER_UPDATE_MESSAGE_TYPE: payload}}


def test_a_pix_key_is_read_from_its_payment_setting():
    assert pix_key.pix_from_params(pix_params(instructions="Pay before Friday")) == {
        "key": KEY, "keyType": "EVP", "name": "Maria Silva", "instructions": "Pay before Friday"}


def test_a_pix_key_is_kept_as_a_key_and_not_as_an_order():
    payload = commerce.order_update_payload(raw_update(pix_params()))
    assert payload["pix"]["key"] == KEY and payload["pix"]["name"] == "Maria Silva"
    assert payload["items"] == [], "the placeholder item of a key is nothing to list"
    assert payload["reference"] == "4WX72TE5PPD" and payload["total"] == 0


def test_an_order_update_has_no_pix_in_it():
    payload = commerce.order_update_payload(raw_update(
        {"reference_id": "REF1", "order": {"status": "shipped"}}, flow="order_status"))
    assert "pix" not in payload


@pytest.mark.parametrize("params", [
    # A charge that accepts Pix among its methods has a total: it is an order.
    pix_params(order={"order_type": "ORDER", "status": "pending", "items": []},
               total_amount={"value": 2500, "offset": 100}),
    # No Pix setting: whatever it is, it is not a key.
    pix_params(payment_settings=[{"type": "cards", "cards": {"enabled": True}}]),
    pix_params(payment_settings=None),
    pix_params(payment_settings="pix_static_code"),
    pix_params(payment_settings=[{"type": "pix_static_code", "pix_static_code": {"key": ""}}]),
    pix_params(payment_settings=[{"type": "pix_static_code", "pix_static_code": "key"}]),
    pix_params(payment_settings=["pix_static_code", None, 3]),
    pix_params(total_amount="0", order={"order_type": "ORDER"}),
])
def test_what_is_not_a_pix_key_is_not_taken_for_one(params):
    assert pix_key.pix_from_params(params) is None
    assert "pix" not in commerce.order_update_payload(raw_update(params))


def test_anything_that_is_not_a_dict_is_not_a_pix_key():
    for data in (None, [], "pix", 3):
        assert pix_key.pix_from_params(data) is None


def test_a_zero_total_with_no_order_type_is_still_a_key():
    """WhatsApp may leave `order_type` out; the zero total and the setting say it."""
    params = pix_params(order={"status": "payment_requested"})
    assert pix_key.pix_from_params(params)["key"] == KEY


def test_what_a_modified_client_sends_is_bounded():
    found = pix_key.pix_from_params(pix_params(key="k" * 500, name="n" * 500, instructions="i" * 5000,
                                               key_type="evp"))
    assert len(found["key"]) == pix_key.KEY_LIMIT and len(found["name"]) == pix_key.NAME_LIMIT
    assert len(found["instructions"]) == pix_key.INSTRUCTIONS_LIMIT and found["keyType"] == "EVP"


def test_a_zero_amount_message_that_is_not_a_key_is_logged_without_any_value(caplog):
    """If WhatsApp sends a key in a shape this does not know, the log shows the
    shape — never the key, the name or the reference."""
    params = pix_params(payment_settings=[{"type": "pix_dynamic_code", "pix_dynamic_code": {"key": KEY}}],
                        reference_id="SECRETREF")
    with caplog.at_level(logging.INFO):
        commerce.order_update_payload(raw_update(params))
    text = caplog.text
    assert "zero_amount_order_update" in text and "pix_dynamic_code" in text and "ORDER_WITHOUT_AMOUNT" in text
    assert KEY not in text and "SECRETREF" not in text and "Maria" not in text


def test_a_recognised_key_and_an_ordinary_update_log_nothing(caplog):
    with caplog.at_level(logging.INFO):
        commerce.order_update_payload(raw_update(pix_params()))
        commerce.order_update_payload(raw_update(
            {"reference_id": "REF1", "order": {"status": "shipped"}}, flow="order_status"))
    assert "zero_amount" not in caplog.text and KEY not in caplog.text


# ── what a row and the details say ─────────────────────────────────────────

@pytest.mark.parametrize("key_type, said", [
    ("CPF", "CPF"), ("CNPJ", "CNPJ"), ("PHONE", "phone"), ("EMAIL", "email"), ("EVP", "random key")])
def test_a_row_says_what_kind_of_key_and_whose_but_not_the_key(key_type, said):
    msg = stored(pix_params(key_type=key_type))
    label = commerce.message_label(msg, I18N)
    assert label == f"Pix key received: {said}, Maria Silva"
    assert KEY not in label and "Order update" not in label and "R$" not in label


def test_a_key_the_account_sent_says_so():
    assert commerce.message_label(stored(pix_params(), from_me=True), I18N).startswith("Pix key sent: ")


def test_a_key_type_nobody_knows_is_left_out_not_guessed():
    assert commerce.message_label(stored(pix_params(key_type="QRCODE")), I18N) == "Pix key received: Maria Silva"
    assert commerce.message_label(stored(pix_params(key_type="QRCODE", name="")), I18N) == "Pix key received"


def test_the_details_give_the_key_to_read_and_copy():
    msg = stored(pix_params(key_type="PHONE", key="+5564999990000", instructions="Pay before Friday"))
    assert commerce.order_update_description(msg, I18N).split("\n") == [
        "Pix key received: phone, Maria Silva", "Pix key: +5564999990000", "Instructions: Pay before Friday"]
    assert pix_key.pix_key_text(msg) == "+5564999990000"
    assert commerce.order_update_item_labels(msg, I18N) == []


def test_the_details_of_a_key_with_no_instructions_have_two_lines():
    assert len(commerce.order_update_description(stored(pix_params()), I18N).split("\n")) == 2


def test_a_message_that_is_not_a_key_has_no_key_to_copy():
    update = {"messageType": ORDER_UPDATE_MESSAGE_TYPE, "key": {"fromMe": False},
              "message": {ORDER_UPDATE_MESSAGE_TYPE: {"reference": "REF1", "status": "shipped", "payment": "",
                                                      "total": None, "currency": "", "subtotal": None,
                                                      "items": [], "method": ""}}}
    assert not pix_key.is_pix_key_message(update) and pix_key.pix_key_text(update) == ""
    assert commerce.message_label(update, I18N) == "Order update, reference REF1: Shipped"
    for other in (None, {}, {"messageType": "conversation"}, {"messageType": ORDER_UPDATE_MESSAGE_TYPE}):
        assert not pix_key.is_pix_key_message(other)


def test_an_update_stored_before_keys_were_told_apart_is_left_as_it_was():
    """Nothing in it says it was a key, and a guess would call a real free order one."""
    old = {"messageType": ORDER_UPDATE_MESSAGE_TYPE, "key": {"fromMe": True},
           "message": {ORDER_UPDATE_MESSAGE_TYPE: {
               "reference": "4WX72TE5PPD", "status": "payment_requested", "payment": "", "total": 0,
               "currency": "BRL", "subtotal": 0, "items": [{"name": "", "price": 0, "quantity": None}],
               "method": ""}}}
    assert not pix_key.is_pix_key_message(old)
    assert commerce.message_label(old, I18N).startswith("Order update, reference 4WX72TE5PPD")


def test_nobody_is_asked_whether_a_key_may_be_confirmed():
    received = stored(pix_params())
    assert not commerce.should_read_buyer(received, "false_111-0@g.us_3EB0PIXPIXPIXPIXPIX")
    order = dict(received, message={ORDER_UPDATE_MESSAGE_TYPE: {"reference": "R", "items": []}})
    assert commerce.should_read_buyer(order, "false_777@lid_3EB0AAAAAAAAAAAAAAAA")


# ── the catalogs ───────────────────────────────────────────────────────────

NEW_KEYS = {
    "commerce_pix_sent": set(), "commerce_pix_received": set(), "commerce_pix_type_phone": set(),
    "commerce_pix_type_email": set(), "commerce_pix_type_random": set(), "commerce_pix_key_line": {"key"},
    "commerce_pix_instructions": {"text"}, "commerce_pix_title": {"name"}, "commerce_pix_copy": set(),
    "commerce_pix_copied": set(), "commerce_pix_copy_failed": set(), "commerce_view_pix": set(),
}


@pytest.mark.parametrize("locale", registered_locale_codes())
def test_every_locale_says_every_pix_string_with_the_same_placeholders(locale):
    import string
    strings = load_strings(locale)
    for key, names in NEW_KEYS.items():
        assert strings[key].strip(), (locale, key)
        found = {field for _, field, _, _ in string.Formatter().parse(strings[key]) if field}
        assert found == names, (locale, key)


@pytest.mark.parametrize("locale", registered_locale_codes())
def test_the_copy_button_has_a_letter_of_its_own_in_its_window(locale):
    """The window of a Pix key: its details, the copy button and Close."""
    import re
    strings = load_strings(locale)
    letters = []
    for key in ("commerce_order_details", "commerce_pix_copy", "close"):
        found = re.search(r"&([^&])", strings[key].replace("&&", ""))
        assert found, (locale, key)
        letters.append(found.group(1).casefold())
    assert len(set(letters)) == len(letters), (locale, letters)
