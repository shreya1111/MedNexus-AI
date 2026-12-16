from pathlib import Path

import pytest

from app.core.config import settings
from tests.conftest import API

PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n"


def _upload(client, headers, name="note.txt", content=b"Hypertension is high blood pressure.", mime="text/plain", **params):
    return client.post(
        f"{API}/documents/upload",
        headers=headers,
        files={"file": (name, content, mime)},
        params=params,
    )


async def test_upload_text_document_is_processed(client, user_a):
    r = await _upload(client, user_a.headers)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["status"] == "completed"

    r = await client.get(f"{API}/documents", headers=user_a.headers)
    assert r.json()["total"] == 1
    assert r.json()["documents"][0]["original_filename"] == "note.txt"


@pytest.mark.parametrize(
    "name,content",
    [
        ("malware.exe", b"MZ\x90\x00"),
        ("report.docx", b"PK\x03\x04docx"),  # not supported by the processing pipeline
        ("page.html", b"<script>alert(1)</script>"),
        ("noextension", b"hello"),
    ],
)
async def test_disallowed_extensions_are_rejected(client, user_a, name, content):
    r = await _upload(client, user_a.headers, name=name, content=content, mime="application/pdf")
    assert r.status_code == 422


async def test_content_type_header_is_not_trusted(client, user_a):
    """A script renamed to .pdf with a PDF content type must be rejected."""
    r = await _upload(client, user_a.headers, name="evil.pdf", content=b"#!/bin/sh\nrm -rf /", mime="application/pdf")
    assert r.status_code == 422
    assert "does not match" in r.json()["error"]


async def test_binary_data_is_rejected_for_text_extensions(client, user_a):
    r = await _upload(client, user_a.headers, name="fake.txt", content=b"abc\x00\x01\x02binary")
    assert r.status_code == 422


async def test_empty_file_is_rejected(client, user_a):
    assert (await _upload(client, user_a.headers, content=b"")).status_code == 422


async def test_oversized_file_is_rejected(client, user_a):
    big = b"a" * (settings.MAX_UPLOAD_SIZE + 10)
    r = await _upload(client, user_a.headers, content=big)
    assert r.status_code in (413, 422)


async def test_valid_pdf_magic_bytes_are_accepted_for_storage(client, user_a):
    r = await _upload(client, user_a.headers, name="scan.pdf", content=PDF_BYTES, mime="application/pdf")
    assert r.status_code == 201  # stored; processing may fail on a stub PDF


async def test_path_traversal_in_filename_cannot_escape_upload_dir(client, user_a):
    r = await _upload(client, user_a.headers, name="../../../../etc/passwd.txt")
    assert r.status_code == 201
    doc = (await client.get(f"{API}/documents", headers=user_a.headers)).json()["documents"][0]
    assert "/" not in doc["original_filename"] and ".." not in doc["original_filename"]
    assert "/" not in doc["filename"] and "\\" not in doc["filename"]


async def test_documents_are_isolated_between_users(client, user_a, user_b):
    doc_id = (await _upload(client, user_a.headers)).json()["id"]

    for method, path in [
        ("get", f"/documents/{doc_id}"),
        ("get", f"/documents/{doc_id}/download"),
        ("delete", f"/documents/{doc_id}"),
    ]:
        r = await getattr(client, method)(f"{API}{path}", headers=user_b.headers)
        assert r.status_code == 404, (method, path)

    r = await client.put(
        f"{API}/documents/{doc_id}/rename", headers=user_b.headers, json={"new_filename": "stolen"}
    )
    assert r.status_code == 404
    assert (await client.get(f"{API}/documents", headers=user_b.headers)).json()["total"] == 0


async def test_download_is_an_attachment_and_nosniff(client, user_a):
    doc_id = (await _upload(client, user_a.headers)).json()["id"]
    r = await client.get(f"{API}/documents/{doc_id}/download", headers=user_a.headers)
    assert r.status_code == 200
    assert r.headers["content-disposition"].startswith("attachment")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.content == b"Hypertension is high blood pressure."


async def test_rename_keeps_extension_and_strips_paths(client, user_a):
    doc_id = (await _upload(client, user_a.headers)).json()["id"]
    r = await client.put(
        f"{API}/documents/{doc_id}/rename", headers=user_a.headers, json={"new_filename": "../../evil"}
    )
    assert r.status_code == 200
    assert r.json()["original_filename"] == "evil.txt"


async def test_detail_does_not_leak_server_paths(client, user_a):
    doc_id = (await _upload(client, user_a.headers)).json()["id"]
    r = await client.get(f"{API}/documents/{doc_id}", headers=user_a.headers)
    meta = r.json()["metadata"] or {}
    assert not {"input_path", "output_path", "metadata_path"} & set(meta)
    assert str(settings.UPLOAD_DIR) not in r.text


async def test_delete_removes_stored_files(client, user_a):
    doc_id = (await _upload(client, user_a.headers)).json()["id"]
    stored = next(Path(settings.UPLOAD_DIR, "documents").glob("*.txt"))
    assert stored.exists()

    assert (await client.delete(f"{API}/documents/{doc_id}", headers=user_a.headers)).status_code == 204
    assert not stored.exists()
    assert (await client.get(f"{API}/documents/{doc_id}", headers=user_a.headers)).status_code == 404


async def test_stats_reflect_uploads(client, user_a):
    await _upload(client, user_a.headers)
    r = await client.get(f"{API}/documents/stats", headers=user_a.headers)
    assert r.json()["total_documents"] == 1
    assert r.json()["processed_documents"] == 1


async def test_reserved_source_name_is_rejected(client, user_a):
    assert (await _upload(client, user_a.headers, source="medical_report")).status_code == 422


async def test_upload_requires_authentication(client):
    r = await client.post(f"{API}/documents/upload", files={"file": ("a.txt", b"x", "text/plain")})
    assert r.status_code == 401
