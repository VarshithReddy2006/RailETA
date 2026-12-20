"""Tests for Free Official Railway Helpline Directory, Support Dispatch, PII Masking & Admin Queue."""

from __future__ import annotations

import logging

from fastapi.testclient import TestClient
import pytest

from app.main import app
from app.schemas import (
    HelplineDirectoryResponse,
    HelplineTicketListResponse,
    HelplineTicketResponse,
)


def test_helpline_directory_context_aware_for_connection_risk() -> None:
    client = TestClient(app)

    normal = client.get("/v1/helpline/directory?train_id=12302&station_code=CNB")
    assert normal.status_code == 200
    parsed_normal = HelplineDirectoryResponse.model_validate(normal.json())
    assert parsed_normal.recommended_channel_id == "139_emergency"
    assert any(c.number == "139" for c in parsed_normal.channels)
    assert any(c.number == "14646" for c in parsed_normal.channels)
    assert any(c.number == "112" for c in parsed_normal.channels)
    assert any(cmd.command_text == "SPOT 12302" for cmd in parsed_normal.sms_commands)
    assert any(cmd.command_text == "AD 12302 CNB" for cmd in parsed_normal.sms_commands)
    assert "railmadad.indianrailways.gov.in" in parsed_normal.railmadad_url

    high_risk = client.get(
        "/v1/helpline/directory?train_id=12728&station_code=VSKP&risk_band=HIGH_RISK&pnr=1234567890"
    )
    assert high_risk.status_code == 200
    parsed_risk = HelplineDirectoryResponse.model_validate(high_risk.json())
    assert parsed_risk.recommended_channel_id == "14646_irctc"
    assert any(cmd.command_text == "PNR 1234567890" for cmd in parsed_risk.sms_commands)
    assert parsed_risk.mailto_tdr_uri and parsed_risk.mailto_tdr_uri.startswith("mailto:etickets@irctc.co.in")


def test_helpline_request_validation_masking_sns_and_admin_queue(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    client = TestClient(app)

    # Reject invalid mobile number
    bad_phone = client.post(
        "/v1/helpline/requests",
        json={
            "category": "FOG_DELAY_ASSISTANCE",
            "contact_method": "PHONE",
            "contact_value": "12345",
        },
    )
    assert bad_phone.status_code == 422

    # Mock SNS publisher to confirm AWS SNS alert dispatches without exposing raw phone
    published: list[tuple[str, str]] = []
    monkeypatch.setattr(
        "app.api.helpline_routes.get_sns_publisher",
        lambda: lambda subj, msg: published.append((subj, msg)),
    )

    secret_phone = "+919876543210"
    with caplog.at_level(logging.INFO, logger="raileta.helpline"):
        created = client.post(
            "/v1/helpline/requests",
            json={
                "category": "MISSED_CONNECTION_TDR",
                "contact_method": "PHONE",
                "contact_value": secret_phone,
                "train_id": "12302",
                "station_code": "CNB",
                "notes": "Need TDR help due to dense fog.",
            },
        )
    assert created.status_code == 200
    ticket = HelplineTicketResponse.model_validate(created.json())
    assert ticket.status == "OPEN"
    assert ticket.dispatch_mode == "SNS_OPERATOR_ALERT"
    assert ticket.contact_masked == "+91******3210"
    assert secret_phone not in created.text
    assert all(secret_phone not in rec.message for rec in caplog.records)
    assert len(published) == 1
    assert secret_phone not in published[0][1]

    # Admin routes enforce X-Admin-Key when set
    monkeypatch.setenv("ADMIN_API_KEY", "helpline-admin-secret")
    assert client.get("/v1/admin/helpline/requests").status_code == 401

    queue_res = client.get(
        "/v1/admin/helpline/requests",
        headers={"X-Admin-Key": "helpline-admin-secret"},
    )
    assert queue_res.status_code == 200
    queue = HelplineTicketListResponse.model_validate(queue_res.json())
    assert any(t.ticket_id == ticket.ticket_id for t in queue.tickets)

    # Admin resolves the ticket -> visible on passenger polling endpoint
    patch_res = client.patch(
        f"/v1/admin/helpline/requests/{ticket.ticket_id}",
        headers={"X-Admin-Key": "helpline-admin-secret"},
        json={
            "status": "RESOLVED",
            "operator_note": "Guided passenger to dial 14646 and file Rule 13(3) TDR before 11:30 IST.",
        },
    )
    assert patch_res.status_code == 200
    resolved = HelplineTicketResponse.model_validate(patch_res.json())
    assert resolved.status == "RESOLVED"
    assert "Rule 13(3)" in (resolved.operator_note or "")

    polled = client.get(f"/v1/helpline/requests/{ticket.ticket_id}")
    assert polled.status_code == 200
    assert HelplineTicketResponse.model_validate(polled.json()).status == "RESOLVED"


def test_helpline_rate_limit_blocks_excess_requests_per_ip() -> None:
    client = TestClient(app)
    payload = {
        "category": "GENERAL_SUPPORT",
        "contact_method": "EMAIL",
        "contact_value": "passenger@example.com",
        "train_id": "12728",
    }
    for _ in range(5):
        res = client.post("/v1/helpline/requests", json=payload)
        assert res.status_code == 200

    blocked = client.post("/v1/helpline/requests", json=payload)
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "HELPLINE_RATE_LIMITED"
