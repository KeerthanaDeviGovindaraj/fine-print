"""Property test for keyword-based topic matching."""

import string

from hypothesis import given
from hypothesis import strategies as st

from collect.common.topic_config import IN_SCOPE_TOPICS, TopicConfig
from collect.common.topic_tagger import OUT_OF_SCOPE, TopicTagger

ALLOWED = set(IN_SCOPE_TOPICS) | {OUT_OF_SCOPE}
TOPIC_PREFIX = {"supplements": "a", "nutrition": "b", "sleep": "c", "exercise": "d"}

# Characters that are neither letters nor digits (ASCII only, so boundaries are unambiguous).
separators = st.text(alphabet=" \t\n.,;:!?-()[]\"'/", min_size=0, max_size=4)
ws_runs = st.text(alphabet=" \t\n\r", min_size=1, max_size=4)
words = st.text(alphabet=string.ascii_lowercase, min_size=2, max_size=8)
phrases = st.lists(words, min_size=1, max_size=3)
alnum_chars = st.sampled_from(string.ascii_letters + string.digits)
non_s_alnum = st.sampled_from([c for c in string.ascii_letters + string.digits if c not in "sS"])


def _recase(text: str, flips: list[bool]) -> str:
    return "".join(c.swapcase() if flips[i % len(flips)] else c for i, c in enumerate(text))


def _single_config(keywords: list[str]) -> TopicConfig:
    """Config whose only real keywords are in 'supplements'; others use unmatchable ones."""
    return TopicConfig(
        topics=(
            ("supplements", tuple(keywords)),
            ("nutrition", ("zz1",)),
            ("sleep", ("zz2",)),
            ("exercise", ("zz3",)),
        )
    )


def _keyword(topic: str, parts: list[str]) -> str:
    return " ".join([TOPIC_PREFIX[topic] + parts[0], *parts[1:]])


# Feature: data-collection-scripts, Property 8: Topic matching
@given(text=st.text(max_size=200), parts=phrases)
def test_result_is_always_one_of_five_values(text: str, parts: list[str]) -> None:
    """**Validates: Requirements 3.1**"""
    tagger = TopicTagger(_single_config([" ".join(parts)]))
    assert tagger.tag(text) in ALLOWED


# Feature: data-collection-scripts, Property 8: Topic matching
@given(
    parts=phrases,
    seps=st.lists(ws_runs, min_size=3, max_size=3),
    left=separators,
    right=separators,
    suffix=st.sampled_from(["", "s", "es", "S", "ES"]),
    flips=st.lists(st.booleans(), min_size=1, max_size=8),
)
def test_embedded_keyword_matches_case_whitespace_and_suffix(
    parts: list[str], seps: list[str], left: str, right: str, suffix: str, flips: list[bool]
) -> None:
    """**Validates: Requirements 3.3, 3.4, 3.5**"""
    keyword = " ".join(parts)
    tagger = TopicTagger(_single_config([keyword]))
    # Join words with arbitrary whitespace runs and arbitrary letter case.
    spaced = parts[0]
    for i, w in enumerate(parts[1:]):
        spaced += seps[i % len(seps)] + w
    text = f"{left}{_recase(spaced + suffix, flips)}{right}"
    assert tagger.tag(text) == "supplements"


# Feature: data-collection-scripts, Property 8: Topic matching
@given(
    parts=phrases,
    left=separators,
    right=separators,
    extra=non_s_alnum,
    side=st.sampled_from(["prefix", "suffix", "both"]),
)
def test_keyword_inside_longer_alphanumeric_run_does_not_match(
    parts: list[str], left: str, right: str, extra: str, side: str
) -> None:
    """**Validates: Requirements 3.5**"""
    keyword = " ".join(parts)
    tagger = TopicTagger(_single_config([keyword]))
    pre = extra if side in ("prefix", "both") else ""
    post = extra if side in ("suffix", "both") else ""
    text = f"{left}{pre}{keyword}{post}{right}"
    assert tagger.tag(text) == OUT_OF_SCOPE


# Feature: data-collection-scripts, Property 8: Topic matching
@given(
    kws=st.lists(phrases, min_size=1, max_size=5),
    text=st.text(alphabet=string.digits + " \t.,;:!?-", max_size=100),
)
def test_no_keyword_match_gives_out_of_scope(kws: list[list[str]], text: str) -> None:
    """**Validates: Requirements 3.6**"""
    # Keywords are letters only, text has no letters, so nothing can match.
    tagger = TopicTagger(_single_config([" ".join(k) for k in kws]))
    assert tagger.tag(text) == OUT_OF_SCOPE


# Feature: data-collection-scripts, Property 8: Topic matching
@given(
    order=st.permutations(list(IN_SCOPE_TOPICS)),
    matched=st.sets(st.sampled_from(list(IN_SCOPE_TOPICS)), min_size=1),
    parts=phrases,
    sep=separators.filter(bool),
)
def test_first_matching_topic_in_config_order_wins(
    order: list[str], matched: set[str], parts: list[str], sep: str
) -> None:
    """**Validates: Requirements 3.1, 3.9**"""
    config = TopicConfig(topics=tuple((t, (_keyword(t, parts),)) for t in order))
    tagger = TopicTagger(config)
    # Put the keywords in text in reverse config order to rule out text-position effects.
    text = sep.join(_keyword(t, parts) for t in reversed(order) if t in matched)
    expected = next(t for t in order if t in matched)
    assert tagger.tag(text) == expected


# Feature: data-collection-scripts, Property 8: Topic matching
@given(
    kws=st.lists(phrases, min_size=1, max_size=6, unique_by=tuple),
    shuffled=st.randoms(use_true_random=False),
    text=st.text(alphabet=string.ascii_lowercase + " .,", max_size=80),
    pick=st.integers(min_value=0, max_value=5),
)
def test_tagging_is_deterministic_and_keyword_order_independent(
    kws: list[list[str]], shuffled, text: str, pick: int
) -> None:
    """**Validates: Requirements 3.1, 3.9**"""
    keywords = [" ".join(k) for k in kws]
    # Make sure some inputs actually match.
    text = f"{text} {keywords[pick % len(keywords)]} "
    other = list(keywords)
    shuffled.shuffle(other)
    first = TopicTagger(_single_config(keywords))
    second = TopicTagger(_single_config(other))
    result = first.tag(text)
    assert result == first.tag(text)
    assert result == second.tag(text)
    assert result == "supplements"
