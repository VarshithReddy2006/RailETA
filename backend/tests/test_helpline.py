"""Tests for Official Railway Helpline Directory, Security, Privacy, Token Ownership & Admin Queue."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
import pytest

from app.api.routes import get_journey_repository
from app.main import app
from app.schemas import (
    HelplineDirectoryResponse,
    HelplineTicketCreateResponse,
    HelplineTicketListResponse,
    HelplineTicketPublicResponse,
)


def test_helpline_directory_no_demo_fallback_and_uses_std_codes() -> None:
    client = TestClient(app)

    # Without journey -> placeholders, no fake 12302/CNB
    blank = client.get("/v1/helpline/directory")
    assert blank.status_code == 200
    parsed_blank = HelplineDirectoryResponse.model_validate(blank.json())
    assert parsed_blank.has_journey_context is False
    assert "12302" not in parsed_blank.prefilled_complaint_summary
    assert any(cmd.command_text == "SPOT <TRAIN-NO>" for cmd in parsed_blank.sms_commands)
    assert any(cmd.command_text == "AD <TRAIN-NO> <STD-CODE>" for cmd in parsed_blank.sms_commands)
    assert "Plan a journey" in parsed_blank.recommended_reason
    assert "8044647999" not in blank.text
    assert "Rule 13(3)" not in blank.text
    assert "100% Free" not in blank.text
    assert "RefundCancellationRules.pdf" in parsed_blank.refund_rules_url
    for ch in parsed_blank.channels:
        assert ch.last_verified
        assert ch.source_url.startswith("https://")
    enquiry = next(c for c in parsed_blank.channels if c.id == "139_general")
    assert any("menu may vary" in s.lower() for s in enquiry.ivr_steps)

    # With known station CNB -> resolves STD code 0512 (not CNB)
    cnb = client.get("/v1/helpline/directory?train_id=12302&station_code=CNB&risk_band=HIGH_RISK")
    assert cnb.status_code == 200
    parsed_cnb = HelplineDirectoryResponse.model_validate(cnb.json())
    assert parsed_cnb.has_journey_context is True
    assert parsed_cnb.resolved_std_code == "0512"
    assert parsed_cnb.recommended_channel_id == "14646_irctc"
    assert any(cmd.command_text == "SPOT 12302" for cmd in parsed_cnb.sms_commands)
    assert any(cmd.command_text == "AD 12302 0512" for cmd in parsed_cnb.sms_commands)
    assert parsed_cnb.mailto_tdr_uri and parsed_cnb.mailto_tdr_uri.startswith("mailto:etickets@irctc.co.in")

    # Unknown station code -> keeps <STD-CODE> placeholder + explanation
    unk = client.get("/v1/helpline/directory?train_id=12728&station_code=ZZZZ")
    assert unk.status_code == 200
    parsed_unk = HelplineDirectoryResponse.model_validate(unk.json())
    assert parsed_unk.resolved_std_code is None
    assert any(cmd.command_text == "AD 12728 <STD-CODE>" for cmd in parsed_unk.sms_commands)


def test_emergency_category_rejected_with_422_and_notes_pii_redacted(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    client = TestClient(app)

    # Emergency category must be rejected with 422 telling passenger to dial 139/112
    emg = client.post(
        "/v1/helpline/requests",
        json={
            "category": "EMERGENCY_139_ESCALATION",
            "train_id": "12302",
            "notes": "Medical emergency",
        },
    )
    assert emg.status_code == 422
    assert "139" in emg.text and "112" in emg.text

    # Setting passenger SNS_TOPIC_ARN alone must NEVER receive helpline alerts
    monkeypatch.setenv("SNS_TOPIC_ARN", "arn:aws:sns:ap-south-1:123456789012:passenger-alerts")
    no_helpline_sns = client.post(
        "/v1/helpline/requests",
        json={
            "category": "FOG_DELAY_ASSISTANCE",
            "train_id": "12302",
            "notes": "Checking delay status",
        },
    )
    assert no_helpline_sns.status_code == 200
    repo = get_journey_repository()
    stored_no_sns = repo.get_helpline_ticket(no_helpline_sns.json()["ticket_id"])
    assert stored_no_sns is not None
    assert stored_no_sns["dispatch_mode"] == "OPERATOR_QUEUE"

    # Dedicated helpline SNS topic receives PII-redacted summary
    published: list[tuple[str, str]] = []
    monkeypatch.setattr(
        "app.api.helpline_routes.get_helpline_sns_publisher",
        lambda: lambda subj, msg: published.append((subj, msg)),
    )

    secret_phone = "9876543210"
    secret_email = "passenger@example.com"
    secret_pnr = "4123456789"
    with caplog.at_level(logging.INFO, logger="raileta.helpline"):
        res = client.post(
            "/v1/helpline/requests",
            json={
                "category": "MISSED_CONNECTION_TDR",
                "train_id": "12302",
                "station_code": "CNB",
                "notes": f"Call +91 {secret_phone}, PNR {secret_pnr}, email {secret_email}",
            },
        )
    assert res.status_code == 200
    created = HelplineTicketCreateResponse.model_validate(res.json())
    assert secret_phone not in created.notes
    assert secret_email not in created.notes
    assert secret_pnr not in created.notes
    assert "+91******3210" in created.notes
    assert "******6789" in created.notes
    assert "dispatch_mode" not in res.json()
    assert "callback" not in res.text.lower()

    # Check DynamoDB record + SNS payload + logs also have zero raw PII
    raw_stored = repo.get_helpline_ticket(created.ticket_id)
    assert raw_stored is not None
    assert raw_stored["dispatch_mode"] == "SNS_OPERATOR_ALERT"
    assert secret_phone not in raw_stored["notes"]
    assert secret_email not in raw_stored["notes"]
    assert secret_pnr not in raw_stored["notes"]
    assert len(published) == 1
    assert secret_phone not in published[0][1]
    assert secret_email not in published[0][1]
    assert secret_pnr not in published[0][1]
    assert all(secret_phone not in rec.message and secret_pnr not in rec.message for rec in caplog.records)


def test_ticket_token_ownership_and_atomic_admin_update_preserves_ttl(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = TestClient(app)

    res = client.post(
        "/v1/helpline/requests",
        json={
            "category": "MISSED_CONNECTION_TDR",
            "train_id": "12728",
            "station_code": "VSKP",
            "notes": "Missed connection window.",
        },
    )
    assert res.status_code == 200
    created = HelplineTicketCreateResponse.model_validate(res.json())
    assert created.access_token

    # GET without token or wrong token returns 404
    assert client.get(f"/v1/helpline/requests/{created.ticket_id}").status_code == 404
    assert (
        client.get(
            f"/v1/helpline/requests/{created.ticket_id}",
            headers={"X-Ticket-Token": "wrong-token"},
        ).status_code
        == 404
    )

    # GET with valid token succeeds and hides operator-only fields
    ok_get = client.get(
        f"/v1/helpline/requests/{created.ticket_id}",
        headers={"X-Ticket-Token": created.access_token},
    )
    assert ok_get.status_code == 200
    ok_body = ok_get.json()
    HelplineTicketPublicResponse.model_validate(ok_body)
    assert "dispatch_mode" not in ok_body
    assert "access_token_hash" not in ok_body
    assert "access_token" not in ok_body

    # Capture original TTL before admin atomic update
    repo = get_journey_repository()
    raw_item_before = repo._table.get_item(
        Key={"PK": "HELPLINE#TICKETS", "SK": f"TICKET#{created.ticket_id}"}
    )["Item"]
    original_ttl = int(raw_item_before["ttl"])

    monkeypatch.setenv("ADMIN_API_KEY", "helpline-admin-secret")
    assert client.get("/v1/admin/helpline/requests").status_code == 401
    assert (
        client.patch(
            "/v1/admin/helpline/requests/hlp_missing999",
            headers={"X-Admin-Key": "helpline-admin-secret"},
            json={"status": "RESOLVED", "operator_note": "n/a"},
        ).status_code
        == 404
    )

    patch_res = client.patch(
        f"/v1/admin/helpline/requests/{created.ticket_id}",
        headers={"X-Admin-Key": "helpline-admin-secret"},
        json={
            "status": "RESOLVED",
            "operator_note": "See official IRCTC refund rules PDF for TDR filing window.",
        },
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["status"] == "RESOLVED"

    # TTL & token hash must stay preserved after atomic update_item
    raw_item_after = repo._table.get_item(
        Key={"PK": "HELPLINE#TICKETS", "SK": f"TICKET#{created.ticket_id}"}
    )["Item"]
    assert int(raw_item_after["ttl"]) == original_ttl
    assert raw_item_after["payload"]["access_token_hash"] == raw_item_before["payload"]["access_token_hash"]

    # Token still authenticates passenger polling after update
    polled = client.get(
        f"/v1/helpline/requests/{created.ticket_id}",
        headers={"X-Ticket-Token": created.access_token},
    )
    assert polled.status_code == 200
    assert polled.json()["status"] == "RESOLVED"

    # Admin status/category filters & DynamoDB keyset pagination (sk: cursor)
    res2 = client.post(
        "/v1/helpline/requests",
        json={"category": "GENERAL_SUPPORT", "train_id": "12302", "notes": "Platform help"},
    )
    res3 = client.post(
        "/v1/helpline/requests",
        json={"category": "GENERAL_SUPPORT", "train_id": "12728", "notes": "Coach help"},
    )
    assert res2.status_code == 200 and res3.status_code == 200

    page1 = client.get(
        "/v1/admin/helpline/requests?status=OPEN&limit=1",
        headers={"X-Admin-Key": "helpline-admin-secret"},
    )
    assert page1.status_code == 200
    parsed_p1 = HelplineTicketListResponse.model_validate(page1.json())
    assert len(parsed_p1.tickets) == 1
    assert parsed_p1.tickets[0].status == "OPEN"
    assert parsed_p1.next_cursor and parsed_p1.next_cursor.startswith("after:hlp_")

    page2 = client.get(
        f"/v1/admin/helpline/requests?status=OPEN&limit=1&cursor={parsed_p1.next_cursor}",
        headers={"X-Admin-Key": "helpline-admin-secret"},
    )
    assert page2.status_code == 200
    parsed_p2 = HelplineTicketListResponse.model_validate(page2.json())
    assert len(parsed_p2.tickets) == 1
    assert parsed_p2.tickets[0].ticket_id != parsed_p1.tickets[0].ticket_id


def test_spoofed_x_forwarded_for_cannot_bypass_rate_limit_and_uses_apigw_source_ip() -> None:
    client = TestClient(app)
    payload = {"category": "GENERAL_SUPPORT", "train_id": "12728", "notes": "Help needed"}

    for i in range(5):
        res = client.post(
            "/v1/helpline/requests",
            json=payload,
            headers={"X-Forwarded-For": f"203.0.113.{10 + i}"},
        )
        assert res.status_code == 200

    blocked = client.post(
        "/v1/helpline/requests",
        json=payload,
        headers={"X-Forwarded-For": "198.51.100.99"},
    )
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "HELPLINE_RATE_LIMITED"

    # Verify _client_ip prefers API Gateway sourceIp when running under Mangum
    from types import SimpleNamespace
    from app.api.helpline_routes import _client_ip

    fake_req = SimpleNamespace(
        scope={"aws.event": {"requestContext": {"http": {"sourceIp": "198.51.100.77"}}}},
        client=SimpleNamespace(host="127.0.0.1"),
        headers={"x-forwarded-for": "1.2.3.4"},
    )
    assert _client_ip(fake_req) == "198.51.100.77"  # type: ignore[arg-type]
