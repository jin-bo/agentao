"""Tests for MemoryRetriever: tokenize, score, recall_candidates, format_recall_block."""

import logging
import sys
import threading
import types
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from agentao.memory.manager import MemoryManager
from agentao.memory.models import MemoryRecord, RecallCandidate
import agentao.memory.retriever as retriever_mod
from agentao.memory.retriever import (
    MemoryRetriever,
    _bigram_segmenter,
    _ensure_jieba_ready,
    _get_segmenter,
    _initialize_jieba_with_logging,
    _normalize_token,
    _cjk_segment,
    _read_userdict,
)


def _make_manager(tmp_path: Path) -> MemoryManager:
    from tests.support.memory import make_memory_manager
    return make_memory_manager(tmp_path, with_user=True)


def _make_retriever(tmp_path: Path):
    mgr = _make_manager(tmp_path)
    return MemoryRetriever(mgr), mgr


# Fixtures must stay inside score()'s 90-day stale window forever, so the
# default timestamp is computed relative to now — a hardcoded date walked
# past the window once and the -2.0 stale penalty flipped scores negative.
_FRESH_ISO = (datetime.now() - timedelta(days=1)).isoformat(timespec="seconds")


def _make_record(
    scope="project",
    title="test entry",
    content="some content here",
    tags=None,
    keywords=None,
    source="explicit",
    created_at=_FRESH_ISO,
    updated_at=None,
) -> MemoryRecord:
    eid = uuid.uuid4().hex[:8]
    return MemoryRecord(
        id=eid,
        scope=scope,
        type="note",
        key_normalized=title.lower().replace(" ", "_")[:80],
        title=title,
        content=content,
        tags=tags or [],
        keywords=keywords or [],
        source=source,
        confidence="explicit_user",
        sensitivity="normal",
        created_at=created_at,
        updated_at=updated_at or created_at,
    )


# ---------------------------------------------------------------------------
# tokenize
# ---------------------------------------------------------------------------

def test_tokenize_splits_and_filters_stopwords(tmp_path):
    ret, _ = _make_retriever(tmp_path)
    tokens = ret.tokenize("the quick brown fox")
    assert "the" not in tokens
    assert "quick" in tokens
    assert "brown" in tokens
    assert "fox" in tokens


@pytest.mark.parametrize("text, expected", [
    pytest.param("Python FastAPI", {"python", "fastapi"}, id="lowercases"),
    pytest.param("path/to/file.py", {"path", "file"}, id="splits-on-special-chars"),
])
def test_tokenize_splits_and_lowercases(tmp_path, text, expected):
    ret, _ = _make_retriever(tmp_path)
    assert expected <= set(ret.tokenize(text))


def test_tokenize_filters_single_char(tmp_path):
    ret, _ = _make_retriever(tmp_path)
    tokens = ret.tokenize("a b c hello")
    assert "hello" in tokens
    for t in tokens:
        assert len(t) > 1


def test_tokenize_empty_string(tmp_path):
    ret, _ = _make_retriever(tmp_path)
    assert ret.tokenize("") == set()


# ---------------------------------------------------------------------------
# score (now takes MemoryRecord, returns (score, reasons_list, semantic))
# ---------------------------------------------------------------------------

def test_score_exact_tag_match_boosts_score(tmp_path):
    ret, _ = _make_retriever(tmp_path)
    record = _make_record(tags=["python", "backend"], keywords=[])
    query_tokens = {"python"}
    s, reasons, semantic = ret.score(record, query_tokens, set())
    assert s > 0
    assert semantic > 0
    assert "tag_match" in reasons


def test_score_title_jaccard_match(tmp_path):
    ret, _ = _make_retriever(tmp_path)
    record = _make_record(title="python language preference", tags=[], keywords=[])
    query_tokens = ret.tokenize("python language")
    s, reasons, semantic = ret.score(record, query_tokens, set())
    assert s > 0
    assert semantic > 0
    assert "title_overlap" in reasons


def test_score_keyword_match(tmp_path):
    ret, _ = _make_retriever(tmp_path)
    record = _make_record(title="misc", tags=[], keywords=["fastapi", "uvicorn"])
    query_tokens = {"fastapi"}
    s, reasons, semantic = ret.score(record, query_tokens, set())
    assert s > 0
    assert semantic > 0
    assert "keyword_match" in reasons


def test_score_keyword_match_tokenizes_compound_keyword(tmp_path):
    """A compound keyword like 'agent.py' should match a query token 'agent'.

    Before unifying the keyword path, kw_match used the raw keyword set so
    'agent.py' only matched verbatim. Now keywords are tokenized first and
    sub-tokens are also queryable.
    """
    ret, _ = _make_retriever(tmp_path)
    record = _make_record(
        title="misc",
        tags=[],
        keywords=["agent.py", "memory_manager"],
    )
    # Query 'agent' must hit the sub-token of 'agent.py'
    s, reasons, semantic = ret.score(record, {"agent"}, set())
    assert "keyword_match" in reasons
    assert semantic > 0

    # And 'memory' should hit the sub-token of 'memory_manager'
    s2, reasons2, semantic2 = ret.score(record, {"memory"}, set())
    assert "keyword_match" in reasons2
    assert semantic2 > 0


def test_score_keyword_exact_still_matches(tmp_path):
    """Exact-form keywords still fire (no regression from the tokenization rewrite)."""
    ret, _ = _make_retriever(tmp_path)
    record = _make_record(title="misc", tags=[], keywords=["fastapi"])
    _, reasons, _ = ret.score(record, {"fastapi"}, set())
    assert "keyword_match" in reasons


def test_score_stale_penalty(tmp_path):
    ret, _ = _make_retriever(tmp_path)
    stale_record = _make_record(
        title="old entry", tags=[], keywords=[],
        updated_at="2020-01-01T00:00:00",
    )
    fresh_record = _make_record(
        title="old entry", tags=[], keywords=[],
        updated_at=_FRESH_ISO,
    )
    query_tokens = {"old"}
    s_stale, reasons_stale, _ = ret.score(stale_record, query_tokens, set())
    s_fresh, reasons_fresh, _ = ret.score(fresh_record, query_tokens, set())
    assert s_stale < s_fresh
    assert "stale_penalty" in reasons_stale
    assert "stale_penalty" not in reasons_fresh


def test_score_filepath_match(tmp_path):
    ret, _ = _make_retriever(tmp_path)
    record = _make_record(title="misc", tags=[], keywords=["agent.py", "retriever"])
    hint_tokens = ret.tokenize("agent.py")
    s, reasons, semantic = ret.score(record, set(), hint_tokens)
    assert "filepath_hint" in reasons
    assert semantic > 0


def test_score_zero_for_no_matching_tokens(tmp_path):
    ret, _ = _make_retriever(tmp_path)
    record = _make_record(title="completely unrelated", tags=["xyz"], keywords=["xyz"])
    s, _, semantic = ret.score(record, {"python"}, set())
    assert semantic == 0.0
    assert isinstance(s, float)


def test_score_explicit_confidence_bonus(tmp_path):
    ret, _ = _make_retriever(tmp_path)
    record = _make_record(title="test", tags=["python"], keywords=[])
    _, reasons, _ = ret.score(record, {"python"}, set())
    assert "explicit" in reasons


# ---------------------------------------------------------------------------
# recall_candidates (new primary API)
# ---------------------------------------------------------------------------

def test_recall_candidates_empty_for_blank_query(tmp_path):
    ret, mgr = _make_retriever(tmp_path)
    mgr.save_from_tool("python_pref", "Python", ["python"])
    assert ret.recall_candidates("") == []
    assert ret.recall_candidates("   ") == []


def test_recall_candidates_returns_matching(tmp_path):
    ret, mgr = _make_retriever(tmp_path)
    mgr.save_from_tool("preferred_language", "Python", ["python", "language"])
    candidates = ret.recall_candidates("python language")
    assert len(candidates) > 0
    assert isinstance(candidates[0], RecallCandidate)
    assert candidates[0].title == "preferred_language"


def test_recall_candidates_returns_empty_when_no_match(tmp_path):
    ret, mgr = _make_retriever(tmp_path)
    mgr.save_from_tool("database_config", "postgres://localhost", ["db"])
    candidates = ret.recall_candidates("javascript frontend react")
    for c in candidates:
        assert c.score > 0


def test_recall_candidates_returns_empty_when_no_records(tmp_path):
    ret, _ = _make_retriever(tmp_path)
    assert ret.recall_candidates("some query") == []


def test_recall_candidates_respects_top_k(tmp_path):
    ret, mgr = _make_retriever(tmp_path)
    for i in range(10):
        mgr.save_from_tool(f"entry_{i}", f"python content {i}", ["python"])
    candidates = ret.recall_candidates("python", top_k=3)
    assert len(candidates) <= 3


def test_recall_count_increments(tmp_path):
    ret, mgr = _make_retriever(tmp_path)
    mgr.save_from_tool("lang_pref", "Python", ["python"])
    assert ret._recall_count == 0
    ret.recall_candidates("python")
    assert ret._recall_count > 0


def test_recall_candidates_excerpt_populated(tmp_path):
    ret, mgr = _make_retriever(tmp_path)
    mgr.save_from_tool("stack_info", "FastAPI backend with PostgreSQL", ["stack"])
    candidates = ret.recall_candidates("fastapi stack")
    if candidates:
        assert "FastAPI" in candidates[0].excerpt


def test_recall_candidates_has_reasons(tmp_path):
    ret, mgr = _make_retriever(tmp_path)
    mgr.save_from_tool("python_pref", "Python", ["python"])
    candidates = ret.recall_candidates("python")
    if candidates:
        assert len(candidates[0].reasons) > 0


def test_recall_error_increments_counter(tmp_path, monkeypatch):
    """A retriever exception increments _error_count and sets _last_error."""
    ret, _ = _make_retriever(tmp_path)
    assert ret._error_count == 0
    assert ret._last_error == ""

    # Force an exception inside recall_candidates
    monkeypatch.setattr(ret, "tokenize", lambda _text: (_ for _ in ()).throw(RuntimeError("db gone")))

    result = ret.recall_candidates("anything")
    assert result == []
    assert ret._error_count == 1
    assert "RuntimeError" in ret._last_error
    assert "db gone" in ret._last_error


def test_recall_error_logged_as_warning(tmp_path, monkeypatch, caplog):
    """A retriever exception is logged at WARNING level."""
    ret, _ = _make_retriever(tmp_path)
    monkeypatch.setattr(ret, "tokenize", lambda _text: (_ for _ in ()).throw(ValueError("bad input")))

    with caplog.at_level(logging.WARNING, logger="agentao.memory.retriever"):
        ret.recall_candidates("test")

    assert any("recall_candidates failed" in r.message for r in caplog.records)
    assert any("ValueError" in r.message for r in caplog.records)


# ---------------------------------------------------------------------------
# _normalize_token
# ---------------------------------------------------------------------------

def test_normalize_version_prefix():
    assert _normalize_token("v3") == "3"
    assert _normalize_token("v42") == "42"
    assert _normalize_token("v3x") == "v3x"   # non-numeric suffix → unchanged
    assert _normalize_token("version") == "version"  # not v+digits

def test_normalize_simple_plural():
    assert _normalize_token("keywords") == "keyword"
    assert _normalize_token("cats") == "cat"
    # 'ss' ending is preserved
    assert _normalize_token("class") == "class"
    assert _normalize_token("success") == "success"
    # short tokens (≤3) are not stripped
    assert _normalize_token("ids") == "ids"

def test_normalize_no_op():
    assert _normalize_token("python") == "python"
    assert _normalize_token("fastapi") == "fastapi"


# ---------------------------------------------------------------------------
# CJK segmenter backends: rjieba, else jieba, else character bigrams
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def fresh_segmenter(monkeypatch, tmp_path):
    """Unbuilt segmenter state and no user dictionary; restored afterwards.

    Autouse: every test in this module, the segmentation and recall tests
    included, must not see the developer's own ``~/.agentao/userdict.txt``
    or a segmenter another module built from it.
    """
    monkeypatch.setattr(retriever_mod, "_SEGMENTER", None)
    monkeypatch.setattr(retriever_mod, "_SEGMENTER_BACKEND", None)
    monkeypatch.setattr(retriever_mod, "_JIEBA_INITIALIZED", False)
    monkeypatch.setattr(retriever_mod, "_JIEBA_MODULE", None)
    monkeypatch.setattr(retriever_mod, "_USERDICT_PATH", tmp_path / "userdict.txt")
    return tmp_path / "userdict.txt"


def _fake_jieba(cut=None, initialize=None):
    """A stand-in ``jieba`` module: jieba is not a dependency any more."""
    mod = types.ModuleType("jieba")
    mod.initialize = initialize or (lambda: None)
    mod.lcut = cut or (lambda text, cut_all=False: [text])
    mod.loaded = []
    mod.load_userdict = lambda path: mod.loaded.append(path)
    return mod


def test_initialize_jieba_redirects_stderr_to_logger(monkeypatch, caplog, capsys, fresh_segmenter):
    def fake_initialize():
        print("Building prefix dict from the default dictionary ...", file=sys.stderr)
        print("Prefix dict has been built successfully.", file=sys.stderr)

    monkeypatch.setattr(retriever_mod, "_JIEBA_MODULE", _fake_jieba(initialize=fake_initialize))

    with caplog.at_level(logging.DEBUG, logger="agentao.memory.retriever"):
        _initialize_jieba_with_logging()

    captured = capsys.readouterr()
    assert captured.err == ""
    assert any("jieba: Building prefix dict from the default dictionary ..." in r.message for r in caplog.records)
    assert any("jieba: Prefix dict has been built successfully." in r.message for r in caplog.records)


def test_ensure_jieba_ready_logs_progress_without_terminal_output(monkeypatch, caplog, capsys, fresh_segmenter):
    def fake_initialize():
        print("Loading model from cache /tmp/jieba.cache", file=sys.stderr)

    monkeypatch.setattr(retriever_mod, "_JIEBA_MODULE", _fake_jieba(initialize=fake_initialize))

    with caplog.at_level(logging.DEBUG, logger="agentao.memory.retriever"):
        _ensure_jieba_ready()

    captured = capsys.readouterr()
    assert captured.err == ""
    assert any("jieba: Loading model from cache /tmp/jieba.cache" in r.message for r in caplog.records)


def test_initialize_jieba_redirects_jieba_logger_without_terminal_output(monkeypatch, caplog, capsys, fresh_segmenter):
    def fake_initialize():
        logging.getLogger("jieba").info("Loading model cost 0.258 seconds.")

    monkeypatch.setattr(retriever_mod, "_JIEBA_MODULE", _fake_jieba(initialize=fake_initialize))

    with caplog.at_level(logging.DEBUG, logger="agentao.memory.retriever"):
        _initialize_jieba_with_logging()

    captured = capsys.readouterr()
    assert captured.err == ""
    assert any("jieba: Loading model cost 0.258 seconds." in r.message for r in caplog.records)


def test_segmenter_prefers_rjieba(fresh_segmenter):
    """With the ``[i18n]`` extra installed, rjieba is the backend."""
    pytest.importorskip("rjieba")
    _get_segmenter()
    assert retriever_mod._SEGMENTER_BACKEND == "rjieba"


def test_segmenter_falls_back_to_jieba(monkeypatch, fresh_segmenter):
    """A host with jieba but not rjieba keeps jieba, user dictionary included."""
    fresh_segmenter.write_text("观澜知识库\n", encoding="utf-8")
    fake = _fake_jieba(cut=lambda text, cut_all=False: ["jieba", text])
    monkeypatch.setitem(sys.modules, "rjieba", None)  # import raises ImportError
    monkeypatch.setitem(sys.modules, "jieba", fake)

    assert _get_segmenter()("版本") == ["jieba", "版本"]
    assert retriever_mod._SEGMENTER_BACKEND == "jieba"
    assert fake.loaded == [str(fresh_segmenter)]


class _UnreadablePath:
    """A userdict path whose ``exists()`` fails as on an EACCES home directory."""

    def exists(self):
        raise PermissionError(13, "Permission denied")

    def __str__(self):
        return "/unreadable/.agentao/userdict.txt"


@pytest.mark.parametrize("backend", ["rjieba", "jieba"])
def test_unreadable_userdict_dir_warns_and_still_segments(monkeypatch, caplog, backend):
    """A home directory the process cannot read must not break CJK recall."""
    if backend == "rjieba":
        pytest.importorskip("rjieba")
    else:
        monkeypatch.setitem(sys.modules, "rjieba", None)
        monkeypatch.setitem(sys.modules, "jieba", _fake_jieba(cut=lambda text, cut_all=False: [text]))
    monkeypatch.setattr(retriever_mod, "_USERDICT_PATH", _UnreadablePath())

    with caplog.at_level(logging.WARNING, logger="agentao.memory.retriever"):
        segs = _cjk_segment("版本管理")

    assert retriever_mod._SEGMENTER_BACKEND == backend
    assert segs  # segmented, not raised
    assert any("Failed to load userdict" in r.message for r in caplog.records)


def test_segmenter_falls_back_to_bigrams_and_warns_once(monkeypatch, caplog, fresh_segmenter):
    """With no segmenter installed, CJK recall uses bigrams instead of nothing."""
    monkeypatch.setitem(sys.modules, "rjieba", None)
    monkeypatch.setitem(sys.modules, "jieba", None)

    with caplog.at_level(logging.WARNING, logger="agentao.memory.retriever"):
        first = _cjk_segment("版本管理")
        second = _cjk_segment("我学习中文")

    assert retriever_mod._SEGMENTER_BACKEND == "bigram"
    assert first == {"版本", "本管", "管理"}
    assert second == {"我学", "学习", "习中", "中文"}
    warnings = [r for r in caplog.records if "No Chinese word segmenter" in r.message]
    assert len(warnings) == 1


@pytest.mark.parametrize("text, expected", [
    pytest.param("こんにちは", {"こん", "んに", "にち", "ちは"}, id="hiragana"),
    pytest.param("カタカナ", {"カタ", "タカ", "カナ"}, id="katakana"),
    pytest.param("안녕하세요", {"안녕", "녕하", "하세", "세요"}, id="hangul"),
    # Kanji go to the segmenter, the kana run "きます" to bigrams.
    pytest.param("東京に行きます", {"東京", "きま", "ます"}, id="kanji-segmented-kana-bigrams"),
])
@pytest.mark.parametrize("bare", [False, True], ids=["installed", "bigram"])
def test_kana_and_hangul_become_bigrams_on_every_backend(monkeypatch, text, expected, bare):
    """The segmenters' dictionary is Chinese: kana and hangul always get bigrams.

    The expected sets hold on rjieba, jieba and bigrams alike ("東京" is one
    word, and one bigram). ``bare`` hides both segmenters; ``installed`` uses
    whichever this environment has.
    """
    if bare:
        monkeypatch.setitem(sys.modules, "rjieba", None)
        monkeypatch.setitem(sys.modules, "jieba", None)
    segs = _cjk_segment(text)
    assert expected <= segs


def test_kana_and_hangul_runs_do_not_share_a_bigram():
    """No bigram straddles a kana/hangul boundary."""
    assert _cjk_segment("カナ한글") == {"カナ", "한글"}


@pytest.mark.parametrize("text, expected", [
    # The segmenters cut 々 off as a single character: 人, 々.
    pytest.param("人々の意見", {"人々", "意見"}, id="iteration-mark"),
    pytest.param("様々な問題", {"様々", "問題"}, id="iteration-mark-before-kana"),
    pytest.param("二〇二四年", {"二〇", "〇二"}, id="ideographic-zero"),
    # U+20BB7 and U+282E2 are Extension B; before, they ended the Han run.
    pytest.param("𠮷野家で食事", {"𠮷野", "食事"}, id="extension-b-leading"),
    pytest.param("坐𨋢上樓", {"坐𨋢", "𨋢上"}, id="extension-b-inner"),
])
@pytest.mark.parametrize("bare", [False, True], ids=["installed", "bigram"])
def test_iteration_marks_and_supplementary_ideographs_kept(monkeypatch, text, expected, bare):
    """々, 〇 and Extension B+ ideographs are Han and survive in a pair."""
    if bare:
        monkeypatch.setitem(sys.modules, "rjieba", None)
        monkeypatch.setitem(sys.modules, "jieba", None)
    assert expected <= _cjk_segment(text)


@pytest.mark.parametrize("text, expected", [
    pytest.param("\u3400\u3401问题", {"\u3400\u3401", "问题"}, id="extension-a"),
    pytest.param("\u9fe0\u9fe1测试", {"\u9fe0\u9fe1", "测试"}, id="basic-block-past-9fd5"),
    pytest.param("\uf900\uf901问题", {"\uf900\uf901", "问题"}, id="compatibility-ideographs"),
])
@pytest.mark.parametrize("backend", ["rjieba", "jieba"])
def test_han_outside_jieba_range_kept_on_real_segmenters(monkeypatch, text, expected, backend):
    """jieba cuts these to single characters (its Han range ends at U+9FD5); pairs keep them.

    Escaped on purpose: U+F900 looks like the ordinary U+8C48.
    """
    pytest.importorskip(backend)
    if backend == "jieba":
        monkeypatch.setitem(sys.modules, "rjieba", None)
    _get_segmenter()
    assert retriever_mod._SEGMENTER_BACKEND == backend
    assert expected <= _cjk_segment(text)


def test_iteration_mark_pairs_only_with_the_character_before(monkeypatch):
    """々 never starts a word: 時々刻々 gives 時々 and 刻々, not 々刻."""
    pytest.importorskip("rjieba")
    _get_segmenter()
    assert retriever_mod._SEGMENTER_BACKEND == "rjieba"
    assert _cjk_segment("時々刻々") == {"時々", "刻々"}


def test_supplementary_ideograph_splits_from_latin():
    """A Latin↔Extension B boundary splits like any other Latin↔CJK boundary."""
    assert retriever_mod._CJK_BOUNDARY_RE.sub(" ", "abc𠮷野家x") == "abc 𠮷野家 x"


@pytest.mark.parametrize("bare", [False, True], ids=["installed", "bigram"])
def test_recall_word_with_iteration_mark(monkeypatch, tmp_path, bare):
    """A query of 人々 recalls a record that contains it."""
    if bare:
        monkeypatch.setitem(sys.modules, "rjieba", None)
        monkeypatch.setitem(sys.modules, "jieba", None)
    ret, mgr = _make_retriever(tmp_path)
    r = _make_record(title="survey", tags=[], keywords=[], content="人々の意見をまとめた")
    mgr.project_store.upsert_memory(r)

    hits = ret.recall_candidates("人々")
    assert hits and hits[0].memory_id == r.id


def test_broken_rjieba_falls_back(monkeypatch, caplog):
    """An rjieba that fails with more than ImportError still yields a segmenter."""
    def broken():
        raise OSError("bad native library")

    monkeypatch.setattr(retriever_mod, "_build_rjieba_segmenter", broken)
    monkeypatch.setitem(sys.modules, "jieba", None)
    with caplog.at_level(logging.WARNING, logger="agentao.memory.retriever"):
        assert _cjk_segment("版本管理") == {"版本", "本管", "管理"}
    assert retriever_mod._SEGMENTER_BACKEND == "bigram"
    assert any("rjieba failed to load" in r.message for r in caplog.records)
    assert not any("is installed" in r.message for r in caplog.records)


def test_broken_jieba_falls_back_once(monkeypatch, caplog):
    """A jieba that fails to initialize latches the bigram backend, not a retry per recall."""
    calls = []

    def broken_initialize():
        calls.append(1)
        raise RuntimeError("corrupt dictionary")

    monkeypatch.setitem(sys.modules, "rjieba", None)
    monkeypatch.setitem(sys.modules, "jieba", _fake_jieba(initialize=broken_initialize))
    with caplog.at_level(logging.WARNING, logger="agentao.memory.retriever"):
        assert _cjk_segment("版本管理") == {"版本", "本管", "管理"}
        assert _cjk_segment("版本管理") == {"版本", "本管", "管理"}
    assert retriever_mod._SEGMENTER_BACKEND == "bigram"
    assert len(calls) == 1
    assert any("jieba failed to load" in r.message for r in caplog.records)


def test_katakana_middle_dot_splits_runs():
    """U+30FB separates words: no bigram straddles it."""
    assert _cjk_segment("ジョン・スミス") == {"ジョ", "ョン", "スミ", "ミス"}


def test_kana_only_text_loads_no_segmenter(monkeypatch, caplog):
    """Text without a Han character never builds a segmenter or warns."""
    monkeypatch.setitem(sys.modules, "rjieba", None)
    monkeypatch.setitem(sys.modules, "jieba", None)
    with caplog.at_level(logging.WARNING, logger="agentao.memory.retriever"):
        assert _cjk_segment("こんにちは 안녕") == {"こん", "んに", "にち", "ちは", "안녕"}
    assert retriever_mod._SEGMENTER is None
    assert not [r for r in caplog.records if "No Chinese word segmenter" in r.message]


def test_recall_japanese_with_segmenter_installed(tmp_path):
    """With [i18n] installed, a kana query still recalls a kana record."""
    pytest.importorskip("rjieba")
    ret, mgr = _make_retriever(tmp_path)
    r = _make_record(title="greeting", tags=[], keywords=[], content="挨拶はこんにちはです")
    mgr.project_store.upsert_memory(r)

    hits = ret.recall_candidates("こんにちは")
    assert hits and hits[0].memory_id == r.id


@pytest.mark.parametrize("run, expected", [
    pytest.param("版本管理", ["版本", "本管", "管理"], id="four-chars"),
    pytest.param("中文", ["中文"], id="two-chars"),
    pytest.param("你", [], id="one-char-yields-nothing"),
])
def test_bigram_segmenter(run, expected):
    assert _bigram_segmenter(run) == expected


def test_recall_cjk_without_segmenter(monkeypatch, tmp_path, fresh_segmenter):
    """Bare install: a Chinese query still recalls a Chinese record."""
    monkeypatch.setitem(sys.modules, "rjieba", None)
    monkeypatch.setitem(sys.modules, "jieba", None)
    ret, mgr = _make_retriever(tmp_path)
    r = _make_record(title="project note", tags=[], keywords=[], content="本项目使用版本管理工具")
    mgr.project_store.upsert_memory(r)

    hits = ret.recall_candidates("版本管理")
    assert hits and hits[0].memory_id == r.id


def test_read_userdict_parses_jieba_format(fresh_segmenter):
    fresh_segmenter.write_text(
        "\ufeff观澜知识库\n茶话室 10\n压缩协调器 5 nz\n\n带 空格的词 3 n\n",
        encoding="utf-8",
    )
    assert _read_userdict(fresh_segmenter) == [
        ("观澜知识库", None, None),
        ("茶话室", 10, None),
        ("压缩协调器", 5, "nz"),
        ("带 空格的词", 3, "n"),
    ]


def test_rjieba_applies_userdict(fresh_segmenter):
    """A user-dictionary word comes out whole, as it does with jieba."""
    pytest.importorskip("rjieba")
    assert "观澜知识库" not in _cjk_segment("观澜知识库很好用")

    fresh_segmenter.write_text("观澜知识库 10 nz\n", encoding="utf-8")
    retriever_mod._SEGMENTER = None
    assert "观澜知识库" in _cjk_segment("观澜知识库很好用")


def test_rjieba_without_userdict_reuses_default_instance(fresh_segmenter):
    """No user dictionary: one dictionary in memory, rjieba's own default."""
    rjieba = pytest.importorskip("rjieba")
    assert _get_segmenter() is rjieba.cut

    retriever_mod._SEGMENTER = None
    fresh_segmenter.write_text("\n\n", encoding="utf-8")  # blank file: nothing to add
    assert _get_segmenter() is rjieba.cut


def test_rjieba_userdict_never_touches_default_instance(fresh_segmenter):
    """User words go into a private instance, never rjieba's shared default."""
    rjieba = pytest.importorskip("rjieba")
    fresh_segmenter.write_text("观澜知识库 10 nz\n", encoding="utf-8")

    segment = _get_segmenter()
    assert segment is not rjieba.cut
    assert "观澜知识库" in segment("观澜知识库很好用")
    assert not rjieba.has_word("观澜知识库")


def test_rjieba_unreadable_userdict_warns_and_segments(fresh_segmenter, caplog):
    pytest.importorskip("rjieba")
    fresh_segmenter.write_bytes(b"\xff\xfe\x00broken")
    with caplog.at_level(logging.WARNING, logger="agentao.memory.retriever"):
        segs = _cjk_segment("版本管理")
    assert {"版本", "管理"} <= segs
    assert any("Failed to load userdict" in r.message for r in caplog.records)


def test_rjieba_bad_userdict_entry_skips_only_that_entry(fresh_segmenter, caplog):
    """A frequency rjieba cannot hold drops that line, not the lines after it."""
    pytest.importorskip("rjieba")
    fresh_segmenter.write_text(
        "坏词条 " + "9" * 30 + "\n观澜知识库 10 nz\n", encoding="utf-8"
    )
    with caplog.at_level(logging.WARNING, logger="agentao.memory.retriever"):
        segs = _cjk_segment("观澜知识库很好用")
    assert "观澜知识库" in segs
    assert any("Skipped userdict entry" in r.message for r in caplog.records)


def test_get_segmenter_builds_once_across_threads(monkeypatch, fresh_segmenter):
    """Concurrent first calls build one segmenter (rjieba's add_word must not race a cut)."""
    builds = []

    def build():
        builds.append(1)
        return lambda run: [run]

    monkeypatch.setattr(retriever_mod, "_build_rjieba_segmenter", build)
    barrier = threading.Barrier(8)
    seen = []

    def worker():
        barrier.wait()
        seen.append(_get_segmenter())

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(builds) == 1
    assert len({id(s) for s in seen}) == 1


def test_cjk_segment_basic():
    # A word segmenter splits "版本管理" into ["版本", "管理"] — no bigram noise like "本管"
    segs = _cjk_segment("版本管理")
    assert "版本" in segs
    assert "管理" in segs
    assert "本管" not in segs  # regression guard: bigram noise must be gone

def test_cjk_segment_drops_single_char():
    """Single CJK characters are filtered out (mirrors Latin len>1 rule)."""
    assert _cjk_segment("你") == set()
    # Single chars in a sentence should also be dropped while multi-char words stay.
    segs = _cjk_segment("我学习中文")  # segmented: ["我", "学习", "中文"]
    assert "我" not in segs
    assert "学习" in segs
    assert "中文" in segs

def test_cjk_segment_empty():
    assert _cjk_segment("hello world") == set()

def test_cjk_segment_skips_latin_runs():
    """_cjk_segment only processes CJK character runs; Latin tokens are ignored here."""
    segs = _cjk_segment("Python 开发工具")
    assert "python" not in segs
    # The segmenter may keep "开发工具" as one compound word OR split it into "开发"+"工具";
    # accept either as long as some CJK content was extracted.
    assert any("开发" in s or "工具" in s for s in segs)


# ---------------------------------------------------------------------------
# tokenize — normalization and CJK
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    # Normalized forms are present alongside the originals.
    pytest.param("keywords libraries", {"keyword", "keywords"}, id="plural-normalization"),
    pytest.param("python v3", {"3", "v3"}, id="version-prefix"),
    pytest.param("Python版本", {"python", "版本"}, id="cjk-with-latin"),
    # The segmenter recognizes "使用" as a word.
    pytest.param("使用 Python 开发", {"python", "使用"}, id="mixed-cjk-latin"),
])
def test_tokenize_normalizes(tmp_path, text, expected):
    ret, _ = _make_retriever(tmp_path)
    assert expected <= set(ret.tokenize(text))


def test_tokenize_cjk_only(tmp_path):
    ret, _ = _make_retriever(tmp_path)
    tokens = ret.tokenize("版本管理")
    assert "版本" in tokens
    assert "管理" in tokens
    assert "本管" not in tokens  # bigram noise must be gone


# ---------------------------------------------------------------------------
# score — content path and short-query tag dampening
# ---------------------------------------------------------------------------

def test_score_content_match(tmp_path):
    ret, _ = _make_retriever(tmp_path)
    record = _make_record(
        title="misc entry",
        tags=[],
        keywords=[],
        content="we use fastapi for the backend server",
    )
    query_tokens = ret.tokenize("fastapi")
    s, reasons, semantic = ret.score(record, query_tokens, set())
    assert "content_match" in reasons
    assert semantic > 0
    assert s > 0

def test_score_content_only_no_tag_title_kw(tmp_path):
    """content_match alone is enough to gate the record into results."""
    ret, _ = _make_retriever(tmp_path)
    record = _make_record(
        title="general notes",
        tags=["unrelated"],
        keywords=[],
        content="the deployment uses kubernetes and helm charts",
    )
    query_tokens = ret.tokenize("kubernetes")
    s, reasons, semantic = ret.score(record, query_tokens, set())
    assert "content_match" in reasons
    assert semantic > 0

def test_score_short_query_lower_tag_weight(tmp_path):
    """Short-query dampening: single-token full tag match yields lower tag
    contribution than three-token full tag match (all tokens hit tags)."""
    ret, _ = _make_retriever(tmp_path)
    # Record has tags that match every token in both queries.
    record = _make_record(tags=["python", "dev", "tool"], keywords=[], content="x")

    # q_len=1 → tag_w=1.5; exact_tag = 1/1 = 1.0 → contribution = 1.5
    s1, _, _ = ret.score(record, {"python"}, set())
    # q_len=3 → tag_w=4.0; exact_tag = 3/3 = 1.0 → contribution = 4.0
    s3, _, _ = ret.score(record, {"python", "dev", "tool"}, set())

    assert s3 > s1

def test_score_short_query_dampens_single_tag_recall(tmp_path):
    """With a 1-token query a perfect tag match scores lower than with tag_w=4.
    Verify tag_w=1.5 is applied (not 4.0) by checking the raw tag contribution."""
    ret, _ = _make_retriever(tmp_path)
    record = _make_record(tags=["python"], keywords=[], content="x")

    # Manually compute expected tag contribution for q_len=1: 1.5 * 1.0 = 1.5
    # If tag_w were 4.0 it would be 4.0; confirm it's the lower value.
    s_short, _, _ = ret.score(record, {"python"}, set())  # tag_w=1.5

    # Now simulate same record with a 3-token query all matching tags
    record3 = _make_record(tags=["python", "back", "fast"], keywords=[], content="x")
    s_long, _, _ = ret.score(record3, {"python", "back", "fast"}, set())  # tag_w=4.0

    # The long query's tag contribution (4.0 * 1.0) must exceed short (1.5 * 1.0)
    # Even accounting for recency being similar, the gap should be clear
    assert s_long > s_short + 1.0


# ---------------------------------------------------------------------------
# recall end-to-end — CJK query matches CJK content
# ---------------------------------------------------------------------------

def test_recall_cjk_query_matches_cjk_content(tmp_path):
    """A Chinese query recalls a record whose content shares segmented words."""
    ret, mgr = _make_retriever(tmp_path)
    r = _make_record(
        title="project note",
        tags=[],
        keywords=[],
        content="本项目使用版本管理工具",
    )
    mgr.project_store.upsert_memory(r)
    hits = ret.recall_candidates("版本管理")
    assert len(hits) > 0
    assert hits[0].memory_id == r.id

def test_recall_plural_normalized_query(tmp_path):
    """Query 'keyword' should match a record whose content says 'keywords'."""
    ret, mgr = _make_retriever(tmp_path)
    r = _make_record(
        title="seo tips",
        tags=[],
        keywords=[],
        content="choose your keywords carefully for best results",
    )
    mgr.project_store.upsert_memory(r)
    hits = ret.recall_candidates("keyword")
    # "keyword" tokenizes to {"keyword"}; content tokenizes "keywords" → {"keywords","keyword"}
    assert len(hits) > 0


def test_recall_candidates_exclude_ids(tmp_path):
    """Records whose id is in exclude_ids are skipped entirely."""
    ret, mgr = _make_retriever(tmp_path)
    r1 = _make_record(title="python version", tags=["python"], keywords=["python"])
    r2 = _make_record(title="python editor", tags=["python"], keywords=["python"])
    mgr.project_store.upsert_memory(r1)
    mgr.project_store.upsert_memory(r2)

    # Without exclusion both should appear
    hits_all = ret.recall_candidates("python", top_k=10)
    assert len(hits_all) == 2

    # Excluding r1's id should leave only r2
    hits_excl = ret.recall_candidates("python", top_k=10, exclude_ids={r1.id})
    assert all(c.memory_id != r1.id for c in hits_excl)
    assert any(c.memory_id == r2.id for c in hits_excl)


# ---------------------------------------------------------------------------
# Inverted index — rebuild on write_version change & candidate pruning
# ---------------------------------------------------------------------------

def test_inverted_index_picks_up_newly_saved_record(tmp_path):
    """After saving a new record between recalls, the index must pick it up."""
    ret, mgr = _make_retriever(tmp_path)

    # First save + recall populates the cached index at write_version=1
    mgr.save_from_tool("vcs_tool", "本项目使用版本管理工具", ["tooling"])
    hits1 = ret.recall_candidates("版本管理")
    assert len(hits1) == 1

    # Save a second record — write_version advances to 2 → index must rebuild
    mgr.save_from_tool("vcs_note", "另一个版本管理条目", ["tooling"])
    hits2 = ret.recall_candidates("版本管理")
    titles = {h.title for h in hits2}
    assert "vcs_tool" in titles
    assert "vcs_note" in titles


def test_inverted_index_reused_when_unchanged(tmp_path):
    """Two consecutive recalls without writes share the same cached index."""
    ret, mgr = _make_retriever(tmp_path)
    mgr.save_from_tool("python_pref", "Python is the preferred language", ["python"])

    ret.recall_candidates("python")
    version_after_first = ret._index_version
    cached_records = dict(ret._records_by_id)  # snapshot

    ret.recall_candidates("python")
    # No writes happened — index_version unchanged, same record cache
    assert ret._index_version == version_after_first
    assert ret._records_by_id is not None
    assert set(ret._records_by_id.keys()) == set(cached_records.keys())


def test_inverted_index_prunes_unrelated_records(tmp_path):
    """Records sharing no tokens with the query are not in the candidate set."""
    ret, mgr = _make_retriever(tmp_path)
    mgr.save_from_tool("cat_facts", "cats like fish and warm spots", ["pets"])
    mgr.save_from_tool("k8s_note", "kubernetes pods need readiness probes", ["k8s"])

    hits = ret.recall_candidates("kubernetes")
    titles = {h.title for h in hits}
    assert "k8s_note" in titles
    assert "cat_facts" not in titles


def test_inverted_index_rebuilds_after_delete(tmp_path):
    """Soft-deleting a record must remove it from subsequent recalls."""
    ret, mgr = _make_retriever(tmp_path)
    mgr.save_from_tool("temp_note", "transient kubernetes config draft", ["k8s"])

    hits = ret.recall_candidates("kubernetes")
    assert any(h.title == "temp_note" for h in hits)

    # Soft-delete via the manager (bumps write_version)
    mgr.delete_by_title("temp_note")
    hits2 = ret.recall_candidates("kubernetes")
    assert all(h.title != "temp_note" for h in hits2)


# ---------------------------------------------------------------------------
# Writes by another manager / process on the same store
# ---------------------------------------------------------------------------

def _two_managers_on_one_file(tmp_path):
    from agentao.memory.storage import SQLiteMemoryStore
    db = tmp_path / ".agentao" / "memory.db"
    a = MemoryManager(project_store=SQLiteMemoryStore.open(db))
    b = MemoryManager(project_store=SQLiteMemoryStore.open(db))
    return a, b, db


def test_recall_sees_a_write_by_another_manager_on_the_same_file(tmp_path):
    """Two ACP sessions (or two terminals on the user store) share one file."""
    a, b, _ = _two_managers_on_one_file(tmp_path)
    ret = MemoryRetriever(a)
    a.save_from_tool("seed_note", "an unrelated seed note", ["misc"])
    assert ret.recall_candidates("postgres database") == []

    b.save_from_tool("db_choice", "we use the postgres database in production", ["db"])
    assert [h.title for h in ret.recall_candidates("postgres database")] == ["db_choice"]

    b.delete_by_title("db_choice")
    assert ret.recall_candidates("postgres database") == []


def test_a_foreign_write_does_not_move_write_version(tmp_path):
    """``write_version`` gates the ``<memory-stable>`` system prompt rebuild.

    A write by another manager must not move it, or the cached prompt prefix
    would change under this session on every foreign save.
    """
    a, b, _ = _two_managers_on_one_file(tmp_path)
    before = a.write_version
    store_before = a.store_change_version()
    b.save_from_tool("db_choice", "we use postgres", ["db"])
    assert a.write_version == before
    assert a.store_change_version() != store_before


def test_a_raw_sql_write_advances_the_change_version(tmp_path):
    """The counter lives in triggers, so a writer that knows nothing of it
    (an older agentao, a sqlite3 shell) still advances it."""
    import sqlite3
    a, _, db = _two_managers_on_one_file(tmp_path)
    a.save_from_tool("note", "content", [])
    before = a.store_change_version()
    conn = sqlite3.connect(db)
    with conn:
        conn.execute("UPDATE memories SET content = 'edited'")
    conn.close()
    assert a.store_change_version() != before


def test_an_existing_file_without_the_counter_gets_it_on_open(tmp_path):
    import sqlite3
    from agentao.memory.storage import SQLiteMemoryStore
    a, _, db = _two_managers_on_one_file(tmp_path)
    conn = sqlite3.connect(db)
    with conn:
        for suffix in ("ins", "upd", "del"):
            conn.execute(f"DROP TRIGGER trg_memories_change_{suffix}")
        conn.execute("DELETE FROM schema_meta WHERE key = 'memories_change'")
    conn.close()

    store = SQLiteMemoryStore.open(db)
    before = store.change_version()
    MemoryManager(project_store=store).save_from_tool("note", "content", [])
    assert store.change_version() > before


def test_an_empty_store_is_read_once_until_it_changes(tmp_path):
    ret, mgr = _make_retriever(tmp_path)
    real = mgr.get_all_entries
    calls = []

    def counting(*args, **kwargs):
        calls.append(1)
        return real(*args, **kwargs)

    mgr.get_all_entries = counting
    for _ in range(3):
        assert ret.recall_candidates("python") == []
    assert len(calls) == 1

    mgr.save_from_tool("python_pref", "Python is the preferred language", ["python"])
    assert ret.recall_candidates("python")
    assert len(calls) == 2


class _HostStore:
    """A host ``MemoryStore`` that delegates to SQLite, with a chosen
    ``change_version`` (or none)."""

    def __init__(self, inner, change_version=None):
        self._inner = inner
        if change_version is not None:
            self.change_version = change_version

    def __getattr__(self, name):
        if name == "change_version":
            raise AttributeError(name)
        return getattr(self._inner, name)


def _raise():
    raise RuntimeError("store down")


def test_store_change_version_fails_closed_to_none(tmp_path):
    """A missing, non-int, bool or raising answer is ``None``, never trusted."""
    from agentao.memory.storage import SQLiteMemoryStore
    inner = SQLiteMemoryStore.open(tmp_path / "memory.db")
    for change_version in (None, lambda: "7", lambda: True, _raise):
        mgr = MemoryManager(project_store=_HostStore(inner, change_version))
        assert mgr.store_change_version() == (None,)


def test_a_failing_change_version_warns_once_per_store(tmp_path, caplog):
    from agentao.memory.storage import SQLiteMemoryStore
    inner = SQLiteMemoryStore.open(tmp_path / "memory.db")
    mgr = MemoryManager(project_store=_HostStore(inner, _raise))
    with caplog.at_level(logging.DEBUG, logger="agentao.memory.manager"):
        for _ in range(3):
            mgr.store_change_version()
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert "project memory store change_version() failed" in warnings[0].getMessage()


def test_an_empty_index_on_a_store_without_change_version_sees_another_writer(tmp_path):
    """Such a store cannot report foreign writes, so an empty index is not
    cached for it: it re-reads, as it did before the change counter."""
    from agentao.memory.storage import SQLiteMemoryStore
    db = tmp_path / "memory.db"
    a = MemoryManager(project_store=_HostStore(SQLiteMemoryStore.open(db)))
    b = MemoryManager(project_store=SQLiteMemoryStore.open(db))
    ret = MemoryRetriever(a)
    assert ret.recall_candidates("postgres database") == []
    b.save_from_tool("db_choice", "we use the postgres database in production", ["db"])
    assert [h.title for h in ret.recall_candidates("postgres database")] == ["db_choice"]


def test_recall_still_works_on_a_host_store_without_change_version(tmp_path):
    from agentao.memory.storage import SQLiteMemoryStore
    inner = SQLiteMemoryStore.open(tmp_path / "memory.db")
    mgr = MemoryManager(project_store=_HostStore(inner))
    ret = MemoryRetriever(mgr)
    assert ret.recall_candidates("python") == []
    mgr.save_from_tool("python_pref", "Python is the preferred language", ["python"])
    assert [h.title for h in ret.recall_candidates("python")] == ["python_pref"]
