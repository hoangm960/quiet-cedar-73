from types import SimpleNamespace

import pytest

from optisign import uploader


def test_optibot_prompt_verbatim():
    expected = (
        "You are OptiBot, the customer-support bot for OptiSigns.com.\n"
        "• Tone: helpful, factual, concise.\n"
        "• Only answer using the uploaded docs.\n"
        "• Max 5 bullet points; else link to the doc.\n"
        '• Cite up to 3 "Article URL:" lines per reply.'
    )
    assert uploader.OPTIBOT_SYSTEM_PROMPT == expected


def test_get_api_key_accepts_docker_alias(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("API_KEY", "alias-key")
    assert uploader.get_api_key() == "alias-key"

    monkeypatch.delenv("API_KEY", raising=False)
    with pytest.raises(RuntimeError):
        uploader.get_api_key()


def test_estimate_chunks(tmp_path):
    short = tmp_path / "short.md"
    short.write_text("word " * 300, encoding="utf-8")
    assert uploader.estimate_chunks(short) == 1

    medium = tmp_path / "medium.md"
    medium.write_text("word " * 550, encoding="utf-8")
    assert uploader.estimate_chunks(medium) == 2

    long = tmp_path / "long.md"
    long.write_text("word " * 551, encoding="utf-8")
    assert uploader.estimate_chunks(long) == 3


class FakeDocuments:
    def __init__(self, docs):
        self.docs = docs
        self.deleted = []

    def list(self, parent):
        return list(self.docs)

    def delete(self, name, config=None):
        assert config == {"force": True}
        self.deleted.append(name)
        self.docs = [d for d in self.docs if d.name != name]


class FakeClient:
    def __init__(self, docs):
        self.documents = FakeDocuments(docs)
        self.file_search_stores = SimpleNamespace(documents=self.documents)


def test_delete_documents_uses_force():
    docs = [SimpleNamespace(name="store/documents/a", display_name="a.md")]
    client = FakeClient(docs)

    deleted = uploader.delete_documents(client, "store", ["store/documents/a"])
    assert deleted == 1
    assert client.documents.deleted == ["store/documents/a"]


def test_reconcile_removes_duplicates_and_stale():
    from datetime import datetime, timezone

    older = datetime(2026, 1, 1, tzinfo=timezone.utc)
    newer = datetime(2026, 2, 1, tzinfo=timezone.utc)
    docs = [
        SimpleNamespace(
            name="store/documents/a-old", display_name="a.md", create_time=older
        ),
        SimpleNamespace(
            name="store/documents/a-new", display_name="a.md", create_time=newer
        ),
        SimpleNamespace(
            name="store/documents/stale", display_name="stale.md", create_time=newer
        ),
    ]
    client = FakeClient(docs)

    result = uploader.reconcile_documents(client, "store", {"a.md"})

    assert result == {"duplicates_removed": 1, "stale_removed": 1}
    assert set(client.documents.deleted) == {
        "store/documents/a-old",
        "store/documents/stale",
    }


def test_extract_citations_dedupes_and_limits_to_three():
    def chunk(text):
        return SimpleNamespace(
            retrieved_context=SimpleNamespace(text=text)
        )

    response = SimpleNamespace(
        candidates=[
            SimpleNamespace(
                grounding_metadata=SimpleNamespace(
                    grounding_chunks=[
                        chunk("Article URL: https://a.test/1\nbody"),
                        chunk("Article URL: https://a.test/1\nmore"),
                        chunk("Article URL: https://a.test/2"),
                        chunk("Article URL: https://a.test/3"),
                        chunk("Article URL: https://a.test/4"),
                    ]
                )
            )
        ]
    )
    assert uploader.extract_citations(response) == [
        "https://a.test/1",
        "https://a.test/2",
        "https://a.test/3",
    ]


def test_upload_files_continues_after_failure(monkeypatch, tmp_path):
    good = tmp_path / "good.md"
    good.write_text("hello world", encoding="utf-8")
    bad = tmp_path / "bad.md"
    bad.write_text("broken", encoding="utf-8")

    class Op:
        def __init__(self, done, error=None):
            self.done = done
            self.error = error

    class Stores:
        def upload_to_file_search_store(self, *, file, file_search_store_name, config):
            if file.endswith("bad.md"):
                raise RuntimeError("boom")
            return Op(True)

        def get(self, *, name):
            return SimpleNamespace(active_documents_count=1)

    class Operations:
        def get(self, op):
            return op

    client = SimpleNamespace(
        file_search_stores=Stores(),
        operations=Operations(),
    )
    monkeypatch.setattr(uploader, "get_client", lambda: client)

    result = uploader.upload_files([good, bad], store_name="store")

    assert result["files"] == 1
    assert result["failed"] == 1
    assert result["uploaded_names"] == ["good.md"]
    assert result["chunks"] == 1
    assert result["active_documents"] == 1
