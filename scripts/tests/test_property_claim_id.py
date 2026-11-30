"""Property test for deterministic claim_id derivation."""

from hypothesis import given
from hypothesis import strategies as st

from collect.common.ids import derive_claim_id

dataset_names = st.text(
    alphabet=st.characters(min_codepoint=97, max_codepoint=122) | st.just("_"),
    min_size=1,
    max_size=20,
)
native_ids = st.text(min_size=0, max_size=100)


# Feature: data-collection-scripts, Property 2: Deterministic claim_id
@given(dataset=dataset_names, native_id=native_ids)
def test_same_inputs_give_same_id(dataset: str, native_id: str) -> None:
    """**Validates: Requirements 1.5**"""
    first = derive_claim_id(dataset, native_id)
    second = derive_claim_id(dataset, native_id)
    assert first == second
    assert first.startswith(f"{dataset}:")


# Feature: data-collection-scripts, Property 2: Deterministic claim_id
@given(
    dataset=dataset_names,
    native_id=native_ids,
    url_a=st.text(max_size=80),
    url_b=st.text(max_size=80),
)
def test_id_is_independent_of_source_url(
    dataset: str, native_id: str, url_a: str, url_b: str
) -> None:
    """**Validates: Requirements 1.5**

    The derivation takes no URL, so records fetched from different mirrors
    (url_a vs url_b) with the same native id get the same claim_id.
    """
    record_a = {"url": url_a, "claim_id": derive_claim_id(dataset, native_id)}
    record_b = {"url": url_b, "claim_id": derive_claim_id(dataset, native_id)}
    assert record_a["claim_id"] == record_b["claim_id"]


# Feature: data-collection-scripts, Property 2: Deterministic claim_id
@given(dataset=dataset_names, id_a=native_ids, id_b=native_ids)
def test_distinct_native_ids_give_distinct_ids(dataset: str, id_a: str, id_b: str) -> None:
    """**Validates: Requirements 1.5**"""
    if id_a == id_b:
        assert derive_claim_id(dataset, id_a) == derive_claim_id(dataset, id_b)
    else:
        assert derive_claim_id(dataset, id_a) != derive_claim_id(dataset, id_b)
