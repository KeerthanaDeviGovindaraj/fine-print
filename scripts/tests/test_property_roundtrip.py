"""Property test: record JSON round trip."""

from __future__ import annotations

import json

from hypothesis import given
from hypothesis import strategies as st

from collect.common.records import (
    CandidateRecord,
    ClaimRecord,
    FactCheckRecord,
    LabelIngredientRecord,
    LicenseManifestEntry,
    RedditPostRecord,
    from_json_line,
    to_json_line,
)

# Full Unicode text, including U+2028/U+2029, quotes, backslashes and newlines.
# Surrogates are excluded because they cannot be encoded as UTF-8.
_text = st.text(alphabet=st.characters(blacklist_categories=("Cs",)))
_opt_text = st.none() | _text
_amount = st.none() | st.floats(min_value=0, allow_nan=False, allow_infinity=False)

_label_source = st.sampled_from(["verbatim", "derived"])
_claims = st.builds(ClaimRecord, _text, _text, _text, _text, _text, _label_source)
_fact_checks = st.builds(FactCheckRecord, _text, _text, _text, _text, _text)
_ingredients = st.builds(
    LabelIngredientRecord, _text, _text, _amount, _opt_text, _opt_text, st.booleans()
)
_reddit = st.builds(RedditPostRecord, _text, _text, _text, _text)
_manifest = st.builds(
    LicenseManifestEntry, _text, _text, _text, st.booleans(), _opt_text, _opt_text, _opt_text
)
_candidates = st.builds(
    CandidateRecord,
    _text,
    _text,
    _text,
    _text,
    _text,
    _label_source,
    _text,
    _text,
    st.booleans(),
)

_records = st.one_of(_claims, _fact_checks, _ingredients, _reddit, _manifest, _candidates)


# Feature: data-collection-scripts, Property 1: Record JSON round trip
# **Validates: Requirements 1.11, 4.8, 9.1, 10.16**
@given(_records)
def test_record_json_round_trip(record: object) -> None:
    line = to_json_line(record)
    assert line.endswith("\n") and line.count("\n") == 1
    assert "\u2028" not in line and "\u2029" not in line
    json.loads(line)  # valid JSON
    assert from_json_line(type(record), line) == record
