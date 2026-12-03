"""CJK character classes shared by memory recall, proposal keys and memory keys.

Standard library only, imported by ``retriever``, ``crystallizer`` and
``guards``. The three must agree: a character one of them leaves out splits
or vanishes from a token or a key, and two phrases that differ only in it
then collide.

Each name is a regex character-class *body* (no brackets), to be combined
as ``f'[{CJK_CHARS}]'``.
"""

# Han: CJK Unified Ideographs, Extension A, Compatibility Ideographs, the
# iteration marks 々 〆 〇 (U+3005-U+3007), and the supplementary planes
# (Extension B through J, U+20000-U+3347F). Kana and hangul are separate.
# Only U+4E00-U+9FD5 (jieba's own Han range) is reliably kept in words by both
# segmenters (rjieba also keeps Extension A, jieba does not); every other Han
# character is ``UNSEGMENTED_HAN_CHARS``.
UNSEGMENTED_HAN_CHARS = (
    '\u9fd6-\u9fff\u3400-\u4dbf\uf900-\ufaff\u3005-\u3007\U00020000-\U0003347f'
)
HAN_CHARS = '\u4e00-\u9fd5' + UNSEGMENTED_HAN_CHARS
# Han + kana (U+3040-U+30FF) + hangul syllables (U+AC00-U+D7AF).
CJK_CHARS = HAN_CHARS + '\u3040-\u30ff\uac00-\ud7af'
# What a key keeps: CJK less the katakana middle dot ・ (U+30FB), a word
# separator, so ポスト・グレス and ポスト グレス get one key. Recall's kana runs
# end at ・ for the same reason (``retriever._KANA_HANGUL_RUN_RE``).
KEY_CJK_CHARS = HAN_CHARS + '\u3040-\u30fa\u30fc-\u30ff\uac00-\ud7af'
