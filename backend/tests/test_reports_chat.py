from tests.conftest import API

REPORT_TEXT = b"Patient presents with elevated blood pressure. Fasting glucose 140 mg/dL."

STRUCTURED_ANSWER = """## Summary
The patient has elevated blood pressure and glucose.

## Findings
- Blood pressure elevated
- Fasting glucose 140 mg/dL

## Recommendations
1. Repeat glucose test
2. Lifestyle review

## Risks
- Cardiovascular disease
"""


def _upload_report(client, headers, content=REPORT_TEXT):
    return client.post(
        f"{API}/reports/upload", headers=headers, files={"file": ("labs.txt", content, "text/plain")}
    )


# --------------------------------------------------------------------------- #
# Reports
# --------------------------------------------------------------------------- #
async def test_report_upload_list_and_isolation(client, user_a, user_b):
    r = await _upload_report(client, user_a.headers)
    assert r.status_code == 201
    report_id = r.json()["id"]

    assert (await client.get(f"{API}/reports", headers=user_a.headers)).json()["total"] == 1
    assert (await client.get(f"{API}/reports", headers=user_b.headers)).json()["total"] == 0
    assert (await client.get(f"{API}/reports/{report_id}", headers=user_b.headers)).status_code == 404
    assert (await client.delete(f"{API}/reports/{report_id}", headers=user_b.headers)).status_code == 404


async def test_reports_and_documents_lists_are_separate(client, user_a):
    await _upload_report(client, user_a.headers)
    await client.post(
        f"{API}/documents/upload",
        headers=user_a.headers,
        files={"file": ("kb.txt", b"knowledge base text", "text/plain")},
    )
    assert (await client.get(f"{API}/reports", headers=user_a.headers)).json()["total"] == 1
    assert (await client.get(f"{API}/documents", headers=user_a.headers)).json()["total"] == 1


async def test_report_cannot_be_reached_through_documents_api(client, user_a):
    report_id = (await _upload_report(client, user_a.headers)).json()["id"]
    assert (await client.get(f"{API}/documents/{report_id}", headers=user_a.headers)).status_code == 404


async def test_analyze_report_and_repeat_analysis(client, user_a, fake_assistant):
    """Regression: a second analysis used to make GET /reports/{id} fail with a 500."""
    fake_assistant.answer = STRUCTURED_ANSWER
    report_id = (await _upload_report(client, user_a.headers)).json()["id"]

    first = await client.post(f"{API}/reports/{report_id}/analyze", headers=user_a.headers)
    assert first.status_code == 200, first.text
    body = first.json()
    assert "elevated blood pressure" in body["summary"]
    assert body["findings"] == ["Blood pressure elevated", "Fasting glucose 140 mg/dL"]
    assert body["recommendations"] == ["Repeat glucose test", "Lifestyle review"]
    assert body["risks"] == ["Cardiovascular disease"]

    second = await client.post(f"{API}/reports/{report_id}/analyze", headers=user_a.headers)
    assert second.status_code == 200

    detail = await client.get(f"{API}/reports/{report_id}", headers=user_a.headers)
    assert detail.status_code == 200
    assert detail.json()["analysis"]["findings"]

    # Each run uses its own throw-away session, which is cleaned up afterwards.
    sessions = {c["session_id"] for c in fake_assistant.calls}
    assert len(sessions) == 2
    assert set(fake_assistant.cleared) == sessions


async def test_analysis_error_text_is_not_stored_or_leaked(client, user_a, fake_assistant):
    fake_assistant.error = "401 Unauthorized: key sk-secret-123 invalid"
    report_id = (await _upload_report(client, user_a.headers)).json()["id"]
    r = await client.post(f"{API}/reports/{report_id}/analyze", headers=user_a.headers)
    assert r.status_code == 503
    assert "sk-secret" not in r.text


async def test_rate_limited_upstream_maps_to_429(client, user_a, fake_assistant):
    fake_assistant.error = "429 Too Many Requests"
    report_id = (await _upload_report(client, user_a.headers)).json()["id"]
    r = await client.post(f"{API}/reports/{report_id}/analyze", headers=user_a.headers)
    assert r.status_code == 429


def test_parser_does_not_treat_sentences_as_headings():
    from app.services.reports_service import ReportsService

    text = (
        "Summary\nNo risk factors were identified in this report.\n"
        "Findings\n- Normal\nRisks\n- None significant"
    )
    parsed = ReportsService._parse_analysis_response(text)
    assert parsed["summary"] == "No risk factors were identified in this report."
    assert parsed["findings"] == ["Normal"]
    assert parsed["risks"] == ["None significant"]


def test_parser_falls_back_to_whole_answer():
    from app.services.reports_service import ReportsService

    parsed = ReportsService._parse_analysis_response("Just a plain paragraph answer.")
    assert parsed["summary"] == "Just a plain paragraph answer."
    assert parsed["findings"] == []


async def test_delete_report_removes_analysis_and_files(client, user_a, fake_assistant):
    fake_assistant.answer = STRUCTURED_ANSWER
    report_id = (await _upload_report(client, user_a.headers)).json()["id"]
    await client.post(f"{API}/reports/{report_id}/analyze", headers=user_a.headers)

    assert (await client.delete(f"{API}/reports/{report_id}", headers=user_a.headers)).status_code == 204
    assert (await client.get(f"{API}/reports/{report_id}", headers=user_a.headers)).status_code == 404


# --------------------------------------------------------------------------- #
# Chat
# --------------------------------------------------------------------------- #
async def test_chat_creates_session_and_stores_history(client, user_a, fake_assistant):
    r = await client.post(f"{API}/chat", headers=user_a.headers, json={"message": "What is hypertension?"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["message"] == fake_assistant.answer
    session_id = body["session_id"]

    r = await client.post(
        f"{API}/chat", headers=user_a.headers, json={"message": "And treatment?", "session_id": session_id}
    )
    assert r.status_code == 200
    # The assistant received the earlier turn as history.
    assert len(fake_assistant.calls[-1]["history"]) == 2

    hist = await client.get(f"{API}/chat/history/{session_id}", headers=user_a.headers)
    assert hist.status_code == 200
    assert hist.json()["total_messages"] == 4
    assert [m["role"] for m in hist.json()["messages"]] == ["user", "assistant", "user", "assistant"]


async def test_chat_sessions_are_private(client, user_a, user_b, fake_assistant):
    session_id = (
        await client.post(f"{API}/chat", headers=user_a.headers, json={"message": "private question"})
    ).json()["session_id"]

    assert (await client.get(f"{API}/chat/history/{session_id}", headers=user_b.headers)).status_code == 404
    assert (await client.delete(f"{API}/chat/history/{session_id}", headers=user_b.headers)).status_code == 404
    r = await client.post(
        f"{API}/chat", headers=user_b.headers, json={"message": "hi", "session_id": session_id}
    )
    assert r.status_code == 404
    assert (await client.get(f"{API}/chat/history", headers=user_b.headers)).json()["total"] == 0


async def test_clear_history(client, user_a, fake_assistant):
    session_id = (
        await client.post(f"{API}/chat", headers=user_a.headers, json={"message": "hello"})
    ).json()["session_id"]
    assert (await client.delete(f"{API}/chat/history/{session_id}", headers=user_a.headers)).status_code == 204
    hist = await client.get(f"{API}/chat/history/{session_id}", headers=user_a.headers)
    assert hist.json()["total_messages"] == 0
    assert session_id in fake_assistant.cleared


async def test_chat_validates_input(client, user_a, fake_assistant):
    assert (await client.post(f"{API}/chat", headers=user_a.headers, json={"message": ""})).status_code == 422
    too_long = {"message": "x" * 5001}
    assert (await client.post(f"{API}/chat", headers=user_a.headers, json=too_long)).status_code == 422


async def test_chat_internal_errors_are_not_leaked(client, user_a, fake_assistant):
    def boom(*a, **k):
        raise RuntimeError("secret connection string postgres://admin:hunter2@db")

    fake_assistant.ask = boom
    r = await client.post(f"{API}/chat", headers=user_a.headers, json={"message": "hi"})
    assert r.status_code == 500
    assert "hunter2" not in r.text


async def test_chat_without_ai_stack_returns_503_not_500(client, user_a, monkeypatch):
    from app.core.exceptions import ExternalServiceError
    from app.services import chat_service

    def unavailable():
        raise ExternalServiceError("Chat service is unavailable")

    monkeypatch.setattr(chat_service, "_load_assistant_class", unavailable)
    r = await client.post(f"{API}/chat", headers=user_a.headers, json={"message": "hi"})
    assert r.status_code == 503


async def test_chat_requires_authentication(client):
    assert (await client.post(f"{API}/chat", json={"message": "hi"})).status_code == 401
