"""Dynamic recall: score memory records against query; return top-k RecallCandidates."""

import logging
import re
import threading
import traceback
import warnings
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional, Set, Tuple, TYPE_CHECKING

# The CJK word segmenter is deferred (P0.5): importing this module is on the
# path of constructing ``Agentao(...)``, but a segmenter's dict-load cost (and
# the wheel itself) only materializes on the recall scoring hot path. Embedded
# hosts that swap MemoryStore typically never reach it.
#
# Backends, first that imports wins (``_get_segmenter``):
#   1. ``rjieba`` — the ``[i18n]`` extra. jieba-rs bindings: same dictionary
#      and segmentation as jieba, prebuilt abi3 wheels, no compile warnings.
#   2. ``jieba`` — kept as a fallback so a host that installed it (pre-0.5.24
#      ``[i18n]``, or directly) keeps word-level recall unchanged.
#   3. character bigrams — no dependency; recall still works, with some extra
#      false matches. Logged once.
#
# A PEP 562 ``__getattr__`` exposes ``agentao.memory.retriever.jieba`` for
# tests / patching without loading the module at import time.
if TYPE_CHECKING:
    import jieba as _jieba_t

_JIEBA_MODULE = None


def _import_jieba():
    """Import ``jieba`` with its compile-time ``SyntaxWarning``s suppressed.

    jieba 0.42.1 — the latest *and* last PyPI release (Jan 2020) — uses
    non-raw regex string literals (e.g. ``"\\."``, ``"\\s"``), which Python
    3.12 flags as ``SyntaxWarning: invalid escape sequence`` when it first
    compiles jieba's modules. The warnings are cosmetic (the regexes work)
    and there is no fixed upstream release to upgrade to, so we mute them at
    the single import chokepoint. ``jieba/__init__.py`` does
    ``from . import finalseg`` at the top, so all three offending modules
    compile during this one import — wrapping it covers every warning.

    The result is cached so the ``warnings.catch_warnings()`` block — which
    mutates the *process-global* warning filters and is not thread-safe —
    runs only on the genuine first import, not on every recall. Subsequent
    calls return the cached module without touching the global filter state.

    Raises ``ImportError`` (unchanged) if jieba is not installed, so
    ``_get_segmenter`` falls through to the bigram backend.
    """
    global _JIEBA_MODULE
    if _JIEBA_MODULE is not None:
        return _JIEBA_MODULE
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=SyntaxWarning)
        import jieba
    _JIEBA_MODULE = jieba
    return jieba


def __getattr__(name: str):
    if name == "jieba":
        # jieba is optional (``[i18n]`` installs it only where rjieba has no
        # wheel: PyPy, Windows on ARM64 and other uncommon platforms).
        # Report a missing one as a missing attribute, so ``hasattr`` /
        # ``getattr(..., None)`` work.
        try:
            return _import_jieba()
        except ImportError as exc:
            raise AttributeError(
                f"module 'agentao.memory.retriever' has no attribute {name!r} "
                "(jieba is not installed)"
            ) from exc
    raise AttributeError(f"module 'agentao.memory.retriever' has no attribute {name!r}")


from agentao.logging_utils import capture_third_party_output
from agentao.paths import user_root

from .models import MemoryRecord, RecallCandidate

if TYPE_CHECKING:
    from .manager import MemoryManager

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# jieba lazy initialization
# ---------------------------------------------------------------------------

_JIEBA_INITIALIZED = False
_USERDICT_PATH = user_root() / "userdict.txt"


def _initialize_jieba_with_logging() -> None:
    """Run jieba initialization without leaking its progress messages to the terminal."""
    jieba = _import_jieba()

    capture_third_party_output(
        runner=jieba.initialize,
        source_logger_names=("jieba",),
        target_logger=logger,
        target_level=logging.DEBUG,
        prefix="jieba: ",
    )


def _ensure_jieba_ready() -> None:
    """Lazy-init jieba: load user dict on first call, idempotent.

    jieba.initialize() forces dict load up-front (~1s) instead of paying the
    cost on first cut. The optional ``~/.agentao/userdict.txt`` file lets users
    add project names, technical terms, and proper nouns that the default
    dictionary doesn't know.
    """
    jieba = _import_jieba()

    global _JIEBA_INITIALIZED
    if _JIEBA_INITIALIZED:
        return
    _initialize_jieba_with_logging()
    try:
        # ``Path.exists`` raises on EACCES: keep it inside the try, or every
        # CJK recall fails on a home directory the process cannot read.
        if _USERDICT_PATH.exists():
            jieba.load_userdict(str(_USERDICT_PATH))
    except Exception as exc:
        logger.warning("Failed to load userdict at %s: %s", _USERDICT_PATH, exc)
    _JIEBA_INITIALIZED = True

# ---------------------------------------------------------------------------
# Text processing constants
# ---------------------------------------------------------------------------

_STOPWORDS = frozenset({
    "a", "an", "the", "is", "are", "was", "were", "be", "been",
    "have", "has", "had", "do", "does", "did", "will", "would",
    "can", "could", "should", "may", "might", "shall", "to", "of",
    "in", "for", "on", "with", "at", "by", "from", "as", "into",
    "and", "or", "but", "not", "no", "so", "if", "then", "that",
    "this", "it", "its", "i", "you", "we", "they", "my", "your",
})

# Split on whitespace, path separators, punctuation, and common operators.
_SPLIT_RE = re.compile(r'[\s/\\_\-.,:;|@#$%^&*()+=\[\]{}<>?!\'\"]+')

# Han: CJK Unified Ideographs, Extension A, Compatibility Ideographs, the
# iteration marks 々 〆 〇 (U+3005-U+3007), and the supplementary planes
# (Extension B through J, U+20000-U+3347F). Kana and hangul are separate.
# Only U+4E00-U+9FD5 (jieba's own Han range) is reliably kept in words by both
# segmenters (rjieba also keeps Extension A, jieba does not); every other Han
# character is ``_UNSEGMENTED_HAN_CHARS``.
_UNSEGMENTED_HAN_CHARS = (
    '\u9fd6-\u9fff\u3400-\u4dbf\uf900-\ufaff\u3005-\u3007\U00020000-\U0003347f'
)
_HAN_CHARS = '\u4e00-\u9fd5' + _UNSEGMENTED_HAN_CHARS
_CJK_CHARS = _HAN_CHARS + '\u3040-\u30ff\uac00-\ud7af'
_CJK_RE = re.compile(f'[{_CJK_CHARS}]')

# Insert a space at Latin↔CJK boundaries so the Latin tokenizer splits them cleanly.
_CJK_BOUNDARY_RE = re.compile(
    f'(?<=[a-zA-Z\\d])(?=[{_CJK_CHARS}])'
    f'|(?<=[{_CJK_CHARS}])(?=[a-zA-Z\\d])'
)

# Characters of content used for content-path indexing.
_CONTENT_SNIPPET_LEN = 500


# A run of Han characters goes to the word segmenter. A run of kana or hangul
# goes to character bigrams on every backend: jieba's dictionary is Chinese, so
# rjieba and jieba split kana and hangul into single characters, which the
# length filter then drops.
_HAN_RUN_RE = re.compile(f'[{_HAN_CHARS}]+')
# Han characters outside U+4E00-U+9FD5: the iteration marks, Extension A, the
# end of the basic block, the Compatibility Ideographs and the supplementary
# planes. A segmenter may cut each one off as a single character (人々 → 人,
# 々; jieba also does this to everything else here), which the length filter drops, so
# ``_cjk_segment`` also adds the pairs each forms with its neighbours.
_UNSEGMENTED_HAN_RE = re.compile(f'[{_UNSEGMENTED_HAN_CHARS}]')
# U+30FB (katakana middle dot, a word separator) ends a run, so it never
# lands inside a bigram. Kana and hangul are separate runs, so no bigram
# straddles the two scripts.
_KANA_HANGUL_RUN_RE = re.compile(r'[\u3040-\u30fa\u30fc-\u30ff]+|[\uac00-\ud7af]+')

# jieba's user-dictionary line grammar: ``word [freq] [tag]``.
_USERDICT_LINE_RE = re.compile(r'^(.+?)( [0-9]+)?( [a-z]+)?$')

# The process-wide CJK segmenter, built once under the lock (``_get_segmenter``).
# ``_SEGMENTER_BACKEND`` names it: "rjieba", "jieba" or "bigram".
_SEGMENTER: Optional[Callable[[str], List[str]]] = None
_SEGMENTER_BACKEND: Optional[str] = None
_SEGMENTER_LOCK = threading.Lock()


# ---------------------------------------------------------------------------
# Token normalization helpers
# ---------------------------------------------------------------------------

def _normalize_token(token: str) -> str:
    """Light normalization applied to each Latin token.

    Two rules (both additive — the original token is retained alongside):

    1. Version prefix: strip leading 'v' from purely numeric version tokens.
       ``v3`` → ``3``, ``v42`` → ``42``.  ``v3.11`` is already split by
       ``_SPLIT_RE`` before reaching here, so only the single-segment form
       arrives (e.g. ``v3`` or ``11``).

    2. Simple English plural: strip trailing ``s`` from tokens longer than
       3 chars that do not end in ``ss`` (avoids mangling ``class``,
       ``success``).  This handles the common ``keywords`` → ``keyword``
       case.  We intentionally keep this minimal to avoid false stems.
    """
    # Rule 1: version prefix (v3, v42, …)
    if len(token) >= 2 and token[0] == "v" and token[1:].isdigit():
        return token[1:]
    # Rule 2: trailing -s (not -ss), length guard avoids mangling short words
    if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


def _read_userdict(path: Path) -> List[Tuple[str, Optional[int], Optional[str]]]:
    """Parse a jieba-format user dictionary: one ``word [freq] [tag]`` per line.

    Mirrors jieba's own line grammar (``^(.+?)( [0-9]+)?( [a-z]+)?$``) so
    one ``userdict.txt`` works with either backend. Blank lines are skipped
    and a UTF-8 BOM is tolerated.
    """
    entries: List[Tuple[str, Optional[int], Optional[str]]] = []
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line:
            continue
        m = _USERDICT_LINE_RE.match(line)
        if m is None:  # pragma: no cover — the word group matches any non-empty line
            continue
        word, freq, tag = m.groups()
        entries.append((
            word.strip(),
            int(freq) if freq is not None else None,
            tag.strip() if tag is not None else None,
        ))
    return entries


def _build_rjieba_segmenter() -> Callable[[str], List[str]]:
    """Build the rjieba segmenter, with ``~/.agentao/userdict.txt`` applied.

    ``import rjieba`` already builds a default instance (``rjieba.cut``) with
    the whole dictionary, about 25 MB. With no user dictionary, that instance
    is used as is, so the process holds one copy. Agentao never calls
    ``add_word`` on it. The user-dictionary words go into a private instance
    instead, never into the default one that other code in the process shares.

    Every ``add_word`` happens here, before the instance is published: an
    ``add_word`` that overlaps a ``cut`` on another thread raises
    ``RuntimeError: Already borrowed``. Concurrent ``cut`` calls are safe.
    Raises ``ImportError`` if rjieba is not installed.
    """
    import rjieba

    try:
        # ``Path.exists`` raises on EACCES; a raise here would escape
        # ``_get_segmenter`` and fail every CJK recall.
        if not _USERDICT_PATH.exists():
            return rjieba.cut
        entries = _read_userdict(_USERDICT_PATH)
    except Exception as exc:
        logger.warning("Failed to load userdict at %s: %s", _USERDICT_PATH, exc)
        return rjieba.cut
    if not entries:
        return rjieba.cut
    instance = rjieba.Jieba()
    # One entry rjieba refuses (a frequency too big for its integer type)
    # skips that entry only, not the rest of the file.
    for word, freq, tag in entries:
        try:
            instance.add_word(word, freq, tag)
        except Exception as exc:
            logger.warning(
                "Skipped userdict entry %r at %s: %s", word, _USERDICT_PATH, exc
            )
    return instance.cut


def _build_jieba_segmenter() -> Callable[[str], List[str]]:
    """Build the jieba segmenter. Raises ``ImportError`` if jieba is not installed."""
    jieba = _import_jieba()
    _ensure_jieba_ready()
    return lambda run: jieba.lcut(run, cut_all=False)


def _bigram_segmenter(run: str) -> List[str]:
    """Split a CJK run into overlapping character pairs (no dependency).

    ``"版本管理"`` → ``["版本", "本管", "管理"]``. A query and a record that
    share a word share its bigrams, so recall still works without a
    segmenter. The cost is extra matches on pairs that straddle two words.
    A one-character run yields nothing, like the single-character filter.
    """
    return [run[i:i + 2] for i in range(len(run) - 1)]


def _get_segmenter() -> Callable[[str], List[str]]:
    """Return the process-wide CJK segmenter, building it on first use."""
    global _SEGMENTER, _SEGMENTER_BACKEND
    if _SEGMENTER is not None:
        return _SEGMENTER
    with _SEGMENTER_LOCK:
        if _SEGMENTER is not None:
            return _SEGMENTER
        try:
            segmenter, backend = _build_rjieba_segmenter(), "rjieba"
        except Exception as exc:
            # A native extension can fail to load with more than ImportError
            # (OSError, RuntimeError). Fall through instead of failing, and
            # retrying, every CJK recall.
            rjieba_broken = not isinstance(exc, ImportError)
            if rjieba_broken:
                logger.warning("rjieba failed to load (%s); falling back", exc)
            try:
                segmenter, backend = _build_jieba_segmenter(), "jieba"
            except Exception as jieba_exc:
                # Same latch for jieba: a jieba that is installed but fails to
                # initialize must not re-run (and re-fail) on every recall.
                segmenter, backend = _bigram_segmenter, "bigram"
                if rjieba_broken or not isinstance(jieba_exc, ImportError):
                    if not isinstance(jieba_exc, ImportError):
                        logger.warning(
                            "jieba failed to load (%s); falling back", jieba_exc
                        )
                    logger.warning(
                        "No Chinese word segmenter could be loaded; CJK memory "
                        "recall uses character bigrams."
                    )
                else:
                    logger.warning(
                        "No Chinese word segmenter is installed; CJK memory recall "
                        "uses character bigrams. Run `pip install 'agentao[i18n]'` "
                        "for word-level recall."
                    )
        _SEGMENTER_BACKEND = backend
        _SEGMENTER = segmenter
    return segmenter


def _cjk_segment(text: str) -> set:
    """Segment CJK substrings; return the set of multi-char CJK words.

    Runs the segmenter only on CJK character runs (skipping Latin/ASCII regions
    which are handled by the Latin path). A word is kept if its first character
    is CJK AND its length >= 2 -- single CJK characters are intentionally
    dropped (mirrors the Latin path's len > 1 filter, since single Chinese
    chars are too ambiguous to carry useful retrieval signal and would flood
    the inverted index with high-frequency function words like "的"/"了").

    Han runs go to the word segmenter: rjieba, else jieba, else character
    bigrams (``_get_segmenter``). Kana and hangul runs always become character
    bigrams, because the segmenters' dictionary is Chinese. Text with no Han
    character never loads a segmenter. A Han character outside U+4E00-U+9FD5
    (々, 㐀, 𠮷) also yields the pairs it forms with its neighbours (々 only
    the pair with the character before it), because a segmenter may cut it off
    as a single character.
    """
    result: set = set()
    han_runs = _HAN_RUN_RE.findall(text)
    if han_runs:
        segment = _get_segmenter()
        for run in han_runs:
            for word in segment(run):
                if len(word) >= 2 and _CJK_RE.match(word):
                    result.add(word)
            for m in _UNSEGMENTED_HAN_RE.finditer(run):
                i = m.start()
                # 々 repeats the character before it and never starts a
                # word, so its pair with the next character is noise
                # (時々刻々 → 々刻).
                after = '' if m.group() == '\u3005' else run[i:i + 2]
                result.update(
                    pair for pair in (run[i - 1:i + 1] if i else '', after)
                    if len(pair) == 2
                )
    for run in _KANA_HANGUL_RUN_RE.findall(text):
        result.update(_bigram_segmenter(run))
    return result


# ---------------------------------------------------------------------------
# Utilities
# ---------------------------------------------------------------------------

def _jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _days_since(iso_str: str) -> float:
    """Days since an ISO 8601 date string (treats naive datetimes as UTC)."""
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return max(0.0, (datetime.now(timezone.utc) - dt).total_seconds() / 86400)
    except Exception:
        return 0.0


# ---------------------------------------------------------------------------
# Inverted-index data structures
# ---------------------------------------------------------------------------

@dataclass
class _RecordTokenBundle:
    """Pre-tokenized fields for a single memory record, cached in the index."""
    title_tokens: Set[str] = field(default_factory=set)
    content_tokens: Set[str] = field(default_factory=set)
    kw_tokens: Set[str] = field(default_factory=set)
    tags: Set[str] = field(default_factory=set)
    all_tokens: Set[str] = field(default_factory=set)  # union, for inverted index


# ---------------------------------------------------------------------------
# Retriever
# ---------------------------------------------------------------------------

class MemoryRetriever:
    """Score memory records against a user query and return top-k candidates.

    Four index paths per record:

    - **tag path**     — exact overlap between query tokens and record tags
    - **title path**   — Jaccard similarity between query tokens and title tokens
    - **keyword path** — fraction of query tokens found in record keywords
    - **content path** — fraction of query tokens found in first 500 chars of content

    Plus: filepath context hint, recency bonus, stale penalty.

    Short-query dampening: when the query has ≤ 2 meaningful tokens the tag
    weight is reduced (4.0 → 2.5 → 1.5) to prevent a single matching tag from
    dominating the ranking.
    """

    def __init__(self, manager: "MemoryManager"):
        self._manager = manager
        self._recall_count: int = 0   # session-scoped hit counter for /memory status
        self._error_count: int = 0    # total recall errors this session
        self._last_error: str = ""    # one-line summary of the most recent error

        # Inverted-index state — invalidated when manager.write_version or a
        # store's change counter advances. ``_index_built`` is separate from
        # the records so an empty store is cached too.
        self._index_version: object = None
        self._index_built: bool = False
        self._inverted: Dict[str, Set[str]] = {}              # token -> set of record IDs
        self._bundles_by_id: Dict[str, _RecordTokenBundle] = {}
        self._records_by_id: Dict[str, MemoryRecord] = {}

    # ------------------------------------------------------------------
    # Index management
    # ------------------------------------------------------------------

    def _build_bundle(self, record: MemoryRecord) -> _RecordTokenBundle:
        """Compute all token sets for a record (mirrors score()'s tokenization)."""
        title_tokens = self.tokenize(record.title)
        content_tokens = self.tokenize(record.content[:_CONTENT_SNIPPET_LEN])
        kw_tokens: Set[str] = {k.lower() for k in record.keywords}
        for k in record.keywords:
            kw_tokens.update(self.tokenize(k))
        tags = {t.lower() for t in record.tags}
        all_tokens = title_tokens | content_tokens | kw_tokens | tags
        return _RecordTokenBundle(
            title_tokens=title_tokens,
            content_tokens=content_tokens,
            kw_tokens=kw_tokens,
            tags=tags,
            all_tokens=all_tokens,
        )

    def _rebuild_index_if_stale(self) -> None:
        """Rebuild the inverted index whenever the memories may have changed.

        The key pairs ``manager.write_version`` (this manager's writes) with
        ``manager.store_change_version()`` (writes by any manager or process on
        the same store). The key is read *before* the records, so a write that
        lands in between leaves a stale key and the next call rebuilds again.

        An empty index is cached only when every store reports its version. A
        store that cannot (``None``) keeps the older behaviour of re-reading
        while the index is empty, which is how it ever sees another writer.
        """
        store_versions = self._manager.store_change_version()
        current = (self._manager.write_version, store_versions)
        if (
            self._index_built
            and current == self._index_version
            and (self._records_by_id or None not in store_versions)
        ):
            return
        self._index_built = False
        failures_before = getattr(self._manager, "read_failures", None)
        records = self._manager.get_all_entries()
        failures_after = getattr(self._manager, "read_failures", None)
        self._inverted.clear()
        self._bundles_by_id.clear()
        self._records_by_id.clear()
        for r in records:
            bundle = self._build_bundle(r)
            self._bundles_by_id[r.id] = bundle
            self._records_by_id[r.id] = r
            for tok in bundle.all_tokens:
                self._inverted.setdefault(tok, set()).add(r.id)
        self._index_version = current
        # A store that failed to read gave no records, which is not the same
        # as having none: cached, that empty (or one-store) index would stand
        # until the next write, long after a lock cleared. Use it this turn and
        # read again on the next.
        read_failed = (
            isinstance(failures_before, int)
            and isinstance(failures_after, int)
            and failures_after != failures_before
        )
        self._index_built = not read_failed

    def tokenize(self, text: str) -> set:
        """Tokenize *text* with CJK word segmentation and light normalization.

        Latin/ASCII path
        ~~~~~~~~~~~~~~~~
        Split on whitespace and punctuation (``_SPLIT_RE``), lowercase, remove
        stopwords and single-character tokens.  For each surviving token both
        the raw form and its ``_normalize_token()`` result are added so that
        exact matches and normalized matches both fire independently.

        CJK path
        ~~~~~~~~
        Segment each run of Han characters into words (rjieba, else jieba,
        else character bigrams — see ``_get_segmenter``). Kana and hangul
        runs become character bigrams on every backend.
        Single-character CJK words are filtered out (same len > 1 rule as the
        Latin path) to avoid flooding the index with high-frequency function
        words.  Custom domain terms can be added via ``~/.agentao/userdict.txt``.

        The two paths are unioned; a mixed string like ``"Python版本管理"`` yields
        tokens from both paths.
        """
        tokens: set = set()

        # Insert spaces at Latin↔CJK boundaries before splitting, so that a
        # mixed string like "Python版本" splits into ["python", "版本"] rather
        # than staying as one token.
        prepped = _CJK_BOUNDARY_RE.sub(" ", text)

        # --- Latin/ASCII path ---
        for raw in _SPLIT_RE.split(prepped.lower()):
            if not raw or len(raw) <= 1 or raw in _STOPWORDS:
                continue
            tokens.add(raw)
            norm = _normalize_token(raw)
            if norm != raw:
                tokens.add(norm)

        # --- CJK path (segmentation of CJK runs in the original text) ---
        # Skip the segmenter import + lazy-init entirely for pure-Latin text,
        # so the common case pays no cost and the no-segmenter warning fires
        # only when some text actually contains CJK characters.
        if _CJK_RE.search(text):
            tokens.update(_cjk_segment(text))

        return tokens

    def score(
        self,
        record: MemoryRecord,
        query_tokens: set,
        hint_tokens: set,
        bundle: Optional[_RecordTokenBundle] = None,
    ) -> tuple:
        """Return ``(total_score, reasons, semantic_signal)`` for a record.

        When ``bundle`` is provided (the fast path used by ``recall_candidates``)
        the per-record token sets are reused from the inverted-index cache;
        otherwise they are computed on the fly. Direct callers (tests) can omit
        ``bundle`` and rely on lazy tokenization.

        Factors
        -------
        tag_w × exact_tag   tag_w=4.0 (|q|≥3) / 2.5 (|q|=2) / 1.5 (|q|=1)
        3.0  × title_j      Jaccard similarity, query vs title tokens
        2.0  × kw_match     fraction of query tokens found in *tokenized* keywords
                            (so a keyword like ``"agent.py"`` matches a query
                            token ``"agent"`` — symmetric with the title path)
        1.0  × content_m    fraction of query tokens in content snippet (500 chars)
        2.0  × fp_match     context-hint tokens intersect tokenized keywords
        1.0  × recency      1 / (1 + days_since/30)
        -2.0 × stale        penalty when record not updated for >90 days

        ``semantic_signal`` = sum of the five path hits (used as gating filter;
        a record with signal == 0 is excluded from results entirely).
        """
        if bundle is None:
            bundle = self._build_bundle(record)
        tags = bundle.tags
        title_tokens = bundle.title_tokens
        content_tokens = bundle.content_tokens
        kw_tokens = bundle.kw_tokens

        q_len = len(query_tokens)
        tag_w = 4.0 if q_len >= 3 else (2.5 if q_len == 2 else 1.5)

        exact_tag  = len(query_tokens & tags) / max(q_len, 1)
        title_j    = _jaccard(query_tokens, title_tokens)
        kw_match   = len(query_tokens & kw_tokens) / max(q_len, 1)
        content_m  = len(query_tokens & content_tokens) / max(q_len, 1)
        fp_match   = 1.0 if (hint_tokens & kw_tokens) else 0.0
        recency    = 1.0 / (1.0 + _days_since(record.updated_at) / 30)
        stale      = 1.0 if _days_since(record.updated_at) > 90 else 0.0

        total = (tag_w * exact_tag + 3.0 * title_j + 2.0 * kw_match
                 + 1.0 * content_m + 2.0 * fp_match + 1.0 * recency
                 - 2.0 * stale)

        reasons: list = []
        if exact_tag > 0:  reasons.append("tag_match")
        if title_j > 0:    reasons.append("title_overlap")
        if kw_match > 0:   reasons.append("keyword_match")
        if content_m > 0:  reasons.append("content_match")
        if fp_match:        reasons.append("filepath_hint")
        if stale:           reasons.append("stale_penalty")
        if record.confidence == "explicit_user":
            reasons.append("explicit")

        semantic = exact_tag + title_j + kw_match + content_m + fp_match
        return total, reasons, semantic

    def recall_candidates(
        self,
        query: str,
        context_hints: Optional[List[str]] = None,
        top_k: int = 5,
        exclude_ids: Optional[Set[str]] = None,
    ) -> List[RecallCandidate]:
        """Score memory records against query + hints; return top-k candidates.

        Steps:
        1. Tokenize query and context_hints
        2. Rebuild inverted index if memory store has changed since last call
        3. Look up candidate record IDs via the inverted index (token union)
        4. Score only the candidate subset; keep those with semantic > 0
        5. Sort descending; take top_k
        """
        if not query.strip():
            return []
        try:
            query_tokens = self.tokenize(query)
            hint_tokens = self.tokenize(" ".join(context_hints or []))
            if not query_tokens and not hint_tokens:
                return []

            self._rebuild_index_if_stale()
            if not self._records_by_id:
                return []

            # Candidate set = union of records hit by any query/hint token.
            candidate_ids: Set[str] = set()
            for tok in query_tokens | hint_tokens:
                ids = self._inverted.get(tok)
                if ids:
                    candidate_ids |= ids
            if not candidate_ids:
                return []

            _excluded = exclude_ids or set()
            scored = []
            for rid in candidate_ids:
                if rid in _excluded:
                    continue
                record = self._records_by_id.get(rid)
                if record is None:
                    continue
                bundle = self._bundles_by_id.get(rid)
                s, reasons, semantic = self.score(
                    record, query_tokens, hint_tokens, bundle=bundle
                )
                if semantic > 0:
                    scored.append((s, reasons, record))
            if not scored:
                return []

            scored.sort(key=lambda x: -x[0])
            hits = []
            for s, reasons, record in scored[:top_k]:
                excerpt = record.content[:200]
                hits.append(RecallCandidate(
                    memory_id=record.id,
                    scope=record.scope,
                    type=record.type,
                    title=record.title,
                    excerpt=excerpt,
                    score=s,
                    reasons=reasons,
                ))
            self._recall_count += len(hits)
            return hits
        except Exception as exc:
            self._error_count += 1
            self._last_error = f"{type(exc).__name__}: {exc}"
            logger.warning(
                "recall_candidates failed (error #%d): %s\n%s",
                self._error_count,
                self._last_error,
                traceback.format_exc().rstrip(),
            )
            return []
