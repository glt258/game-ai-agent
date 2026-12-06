"""Regression tests for isolated Canon candidate projections during previews."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Event, current_thread
from types import SimpleNamespace

import pytest

from web.services.canon import CanonReadApplication
from web.services.character_canon_updates import CanonCharacterUpdateApplication


def _resolver(characters: dict[str, dict[str, object]]) -> SimpleNamespace:
    return SimpleNamespace(
        characters=characters,
        factions={},
        lore={},
        projects={},
        cases={},
        incidents={},
    )


def _application(
    canonical_characters: dict[str, dict[str, object]],
    checker_characters: dict[str, dict[str, object]],
) -> tuple[CanonCharacterUpdateApplication, CanonReadApplication, SimpleNamespace]:
    reader = CanonReadApplication(
        _resolver(canonical_characters),
        SimpleNamespace(canon={}),
    )
    checker_resolver = _resolver(checker_characters)
    checker = SimpleNamespace(context=SimpleNamespace(resolver=checker_resolver))
    return CanonCharacterUpdateApplication(None, reader, checker), reader, checker_resolver


def test_candidate_preview_does_not_leak_into_concurrent_canon_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = {"name": {"display_name": "Synthetic Original"}}
    canonical_characters = {"synthetic-character": original}
    checker_characters = {"synthetic-character": original}
    application, reader, checker_resolver = _application(
        canonical_characters,
        checker_characters,
    )
    preview_started = Event()
    continue_preview = Event()

    def observe_candidate_projection(read_application, entity_id: str) -> str:
        name = read_application.resolver.characters[entity_id]["name"]["display_name"]
        if current_thread().name.startswith("ThreadPoolExecutor"):
            preview_started.set()
            if not continue_preview.wait(timeout=5):
                raise TimeoutError("candidate preview was not released by the test")
        return name

    monkeypatch.setattr(CanonReadApplication, "get", observe_candidate_projection)
    with ThreadPoolExecutor(max_workers=1) as executor:
        preview = executor.submit(
            application._detail_for_candidate,
            "synthetic-character",
            {"name": {"display_name": "Synthetic Candidate"}},
        )
        try:
            assert preview_started.wait(timeout=5)
            assert (
                reader.resolver.characters["synthetic-character"]["name"]["display_name"]
                == "Synthetic Original"
            )
            assert (
                checker_resolver.characters["synthetic-character"]["name"]["display_name"]
                == "Synthetic Original"
            )
        finally:
            continue_preview.set()

        assert preview.result(timeout=5) == "Synthetic Candidate"

    assert canonical_characters["synthetic-character"]["name"]["display_name"] == "Synthetic Original"
    assert checker_characters["synthetic-character"]["name"]["display_name"] == "Synthetic Original"


def test_candidate_projection_failure_does_not_mutate_shared_resolvers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = {"name": {"display_name": "Synthetic Original"}}
    canonical_characters = {"synthetic-character": original}
    checker_characters: dict[str, dict[str, object]] = {}
    application, reader, checker_resolver = _application(
        canonical_characters,
        checker_characters,
    )

    def fail_projection(_read_application, _entity_id: str) -> str:
        raise RuntimeError("synthetic projection failure")

    monkeypatch.setattr(CanonReadApplication, "get", fail_projection)
    with pytest.raises(RuntimeError, match="synthetic projection failure"):
        application._detail_for_candidate(
            "synthetic-character",
            {"name": {"display_name": "Synthetic Candidate"}},
        )

    assert reader.resolver.characters == {"synthetic-character": original}
    assert reader._records["synthetic-character"].data == original
    assert checker_resolver.characters == {}
