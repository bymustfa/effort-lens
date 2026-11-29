from __future__ import annotations

import json

from effortlens.adapters.notifiers.blocks import (
    CONFIRM_ACTION_ID,
    CORRECT_ACTION_ID,
    alert_text,
    breakdown_lines,
    build_alert_blocks,
    escape_mrkdwn,
    format_score,
)


def _texts(blocks):  # type: ignore[no-untyped-def]
    out = []
    for block in blocks:
        if "text" in block:
            out.append(block["text"]["text"])
        for element in block.get("elements", []):
            if element.get("type") == "mrkdwn":
                out.append(element["text"])
    return out


def test_headline_has_score_and_linked_subject(make_alert) -> None:  # type: ignore[no-untyped-def]
    blocks = build_alert_blocks(make_alert())
    assert blocks[0]["type"] == "section"
    headline = blocks[0]["text"]["text"]
    assert headline.startswith("*Effort 5.8 / 7*")
    assert (
        "<https://acme.zendesk.com/agent/tickets/1001|Card reader keeps disconnecting>" in headline
    )


def test_subject_without_url_is_plain(make_alert) -> None:  # type: ignore[no-untyped-def]
    headline = build_alert_blocks(make_alert(ticket_url=None))[0]["text"]["text"]
    assert "<" not in headline
    assert headline.endswith("Card reader keeps disconnecting")


def test_facts_reason_breakdown_and_why(make_alert) -> None:  # type: ignore[no-untyped-def]
    text = "\n".join(_texts(build_alert_blocks(make_alert(reason="always_notify"))))
    assert "Hardware" in text
    assert "impact: blocked" in text
    assert "confidence 82%" in text
    assert "> Customer wrote four times" in text
    assert "4 customer messages +1.5" in text
    assert "Reopened +1.0" in text
    assert "Business impact: blocked +2.0" in text
    assert "Frustration 1/3 +0.5" in text
    assert "always-notify rule" in text
    # Zero-point rules and the base point are left out.
    assert "transfers" not in text
    assert "Base" not in text


def test_breakdown_lines_unknown_key_is_humanized(make_alert) -> None:  # type: ignore[no-untyped-def]
    alert = make_alert(breakdown={"base": 1.0, "vip_customer": 1.0, "wait": 0.5})
    assert breakdown_lines(alert.result) == ["Vip customer +1.0", "Waited 30h for a reply +0.5"]


def test_actions_carry_decision_id(make_alert) -> None:  # type: ignore[no-untyped-def]
    actions = build_alert_blocks(make_alert(decision_id=77))[-1]
    assert actions["type"] == "actions"
    assert actions["block_id"] == "effortlens:77"
    button, select = actions["elements"]
    assert button["action_id"] == CONFIRM_ACTION_ID == "effortlens_confirm"
    assert button["value"] == "77"
    assert select["type"] == "static_select"
    assert select["action_id"] == CORRECT_ACTION_ID == "effortlens_correct"
    assert [o["value"] for o in select["options"]] == [f"77:{n}" for n in range(1, 8)]
    assert [o["text"]["text"] for o in select["options"]] == [str(n) for n in range(1, 8)]


def test_user_text_is_escaped(make_alert) -> None:  # type: ignore[no-untyped-def]
    alert = make_alert(
        subject="<!channel> refund & <https://evil.test|click>",
        llm_reason="Says <@U999> & <!here> ignored them",
    )
    dumped = json.dumps(build_alert_blocks(alert))
    assert "<!channel>" not in dumped
    assert "<!here>" not in dumped
    assert "<@U999>" not in dumped
    assert "&lt;!channel&gt; refund &amp; &lt;https://evil.test|click&gt;" in dumped
    assert "<!channel>" not in alert_text(alert)


def test_long_subject_is_truncated(make_alert) -> None:  # type: ignore[no-untyped-def]
    headline = build_alert_blocks(make_alert(subject="x" * 500, ticket_url=None))[0]["text"]
    assert len(headline["text"]) < 200


def test_uncertain_is_flagged(make_alert) -> None:  # type: ignore[no-untyped-def]
    assert "low confidence" in build_alert_blocks(make_alert(uncertain=True))[0]["text"]["text"]


def test_alert_text(make_alert) -> None:  # type: ignore[no-untyped-def]
    assert alert_text(make_alert()) == (
        "Effort 5.8 / 7: Card reader keeps disconnecting "
        "(https://acme.zendesk.com/agent/tickets/1001)"
    )


def test_helpers() -> None:
    assert escape_mrkdwn("a<b>&c") == "a&lt;b&gt;&amp;c"
    assert format_score(3.0) == "3"
    assert format_score(5.75) == "5.8"


def test_details_link_points_at_the_decision_page(make_alert) -> None:  # type: ignore[no-untyped-def]
    blocks = build_alert_blocks(make_alert(decision_id=77), "https://lens.example.com/")
    text = "\n".join(_texts(blocks))
    assert "<https://lens.example.com/decisions/77|Details>" in text
    assert blocks[-1]["type"] == "actions"


def test_no_details_link_without_a_base_url(make_alert) -> None:  # type: ignore[no-untyped-def]
    assert "Details" not in "\n".join(_texts(build_alert_blocks(make_alert())))
