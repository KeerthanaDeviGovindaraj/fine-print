"""Unit tests for topic/license config validation and tagger examples
(Req 3.2, 3.7, 3.9, 12.3, 12.10, 12.20)."""

from __future__ import annotations

import pytest
import yaml

from collect.common.license_config import LicenseConfigError, load_license_config
from collect.common.topic_config import (
    IN_SCOPE_TOPICS,
    TopicConfig,
    TopicConfigError,
    load_topic_config,
)
from collect.common.topic_tagger import OUT_OF_SCOPE, TopicTagger


def _write_topics(tmp_path, entries):
    p = tmp_path / "topics.yaml"
    p.write_text(yaml.safe_dump({"topics": entries}), encoding="utf-8")
    return p


def _valid_entries():
    return [{"name": t, "keywords": [f"kw-{t}"]} for t in IN_SCOPE_TOPICS]


def _with(name, **changes):
    entries = _valid_entries()
    for e in entries:
        if e["name"] == name:
            e.update(changes)
    return entries


def test_topic_config_validation(tmp_path):
    cfg = load_topic_config(_write_topics(tmp_path, _valid_entries()))
    assert [n for n, _ in cfg.topics] == list(IN_SCOPE_TOPICS)

    # missing topic
    with pytest.raises(TopicConfigError, match="missing"):
        load_topic_config(_write_topics(tmp_path, _valid_entries()[:-1]))
    # duplicate
    with pytest.raises(TopicConfigError, match="more than once"):
        load_topic_config(_write_topics(tmp_path, _valid_entries() + [_valid_entries()[0]]))
    # unknown topic
    with pytest.raises(TopicConfigError, match="unknown topic"):
        load_topic_config(
            _write_topics(tmp_path, _valid_entries() + [{"name": "yoga", "keywords": ["a"]}])
        )
    # empty keyword list
    with pytest.raises(TopicConfigError, match="keywords"):
        load_topic_config(_write_topics(tmp_path, _with("sleep", keywords=[])))
    # 201 keywords
    with pytest.raises(TopicConfigError, match="201"):
        load_topic_config(
            _write_topics(tmp_path, _with("sleep", keywords=[f"k{i}" for i in range(201)]))
        )
    # 200 keywords is allowed
    load_topic_config(
        _write_topics(tmp_path, _with("sleep", keywords=[f"k{i}" for i in range(200)]))
    )
    # empty keyword (also whitespace-only)
    for bad in ("", "   "):
        with pytest.raises(TopicConfigError, match="keyword"):
            load_topic_config(_write_topics(tmp_path, _with("sleep", keywords=["ok", bad])))


def _tagger(**kw):
    topics = {t: ["zzzunused"] for t in IN_SCOPE_TOPICS}
    topics.update(kw)
    return TopicTagger(TopicConfig(topics=tuple((n, tuple(k)) for n, k in topics.items())))


def test_topic_tagger_examples():
    t = _tagger(supplements=["supplement"])
    assert t.tag("Supplements work") == "supplements"
    assert t.tag("This is supplementary") == OUT_OF_SCOPE

    t = _tagger(nutrition=["box"])
    assert t.tag("Two boxes") == "nutrition"
    assert t.tag("It was boxed") == OUT_OF_SCOPE

    t = _tagger(supplements=["vitamin d"])
    assert t.tag("VITAMIN   D helps") == "supplements"
    assert t.tag("vitamin ds") == "supplements"
    assert t.tag("vitamin D3") == OUT_OF_SCOPE

    # first topic in config order wins
    a = TopicTagger(TopicConfig(topics=(("sleep", ("rest",)), ("exercise", ("rest",)))))
    b = TopicTagger(TopicConfig(topics=(("exercise", ("rest",)), ("sleep", ("rest",)))))
    assert a.tag("rest well") == "sleep"
    assert b.tag("rest well") == "exercise"


def _write_lic(tmp_path, text):
    p = tmp_path / "licenses.yaml"
    p.write_text(text, encoding="utf-8")
    return p


def test_license_config_errors(tmp_path):
    with pytest.raises(LicenseConfigError, match="not found"):
        load_license_config(tmp_path / "nope.yaml")

    with pytest.raises(LicenseConfigError, match="parse"):
        load_license_config(_write_lic(tmp_path, "a: [unclosed\n"))

    cfg = load_license_config(
        _write_lic(
            tmp_path,
            "good: {license: MIT, redistributable: true}\n"
            "badlic: {license: 5, redistributable: true}\n"
            "badred: {license: MIT, redistributable: 'yes'}\n",
        )
    )
    entry = cfg.require("good")
    assert entry.license == "MIT" and entry.redistributable is True
    with pytest.raises(LicenseConfigError, match="no license entry"):
        cfg.require("absent")
    with pytest.raises(LicenseConfigError, match="license"):
        cfg.require("badlic")
    with pytest.raises(LicenseConfigError, match="redistributable"):
        cfg.require("badred")
