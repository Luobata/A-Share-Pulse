from ashare_pulse.tag_sync import (
    SourceOutcome,
    _make_tag,
    _merge_source_tags,
    _parse_ths_members_page,
    _tag_id,
)


def test_generated_tag_analysis_flags_limit_broad_concepts() -> None:
    settings = {
        "relationship_max_members": 250,
        "concept_relationship_max_members": 2,
        "sentiment_max_members": 5,
    }
    tag = _make_tag(
        source_id="source",
        external_id="concept-1",
        name="测试概念",
        category="concept",
        taxonomy="测试分类",
        members=["600001", "600002", "600003"],
        source_url="https://example.test",
        confidence="low",
        updated_at="2026-08-30",
        settings=settings,
    )

    assert tag is not None
    assert tag["members"] == ["sh600001", "sh600002", "sh600003"]
    assert tag["relationship_enabled"] is False
    assert tag["sentiment_enabled"] is True


def test_generated_tag_can_be_search_only_even_when_narrow() -> None:
    tag = _make_tag(
        source_id="legacy_source",
        external_id="legacy-1",
        name="历史分类",
        category="industry",
        taxonomy="历史口径",
        members=["600001", "600002"],
        source_url="https://example.test",
        confidence="low",
        updated_at="2026-08-30",
        settings={},
        relationship_allowed=False,
        sentiment_allowed=False,
    )

    assert tag is not None
    assert tag["relationship_enabled"] is False
    assert tag["sentiment_enabled"] is False


def test_partial_source_refresh_preserves_last_successful_groups() -> None:
    previous = [
        {"id": "auto_source_old", "source": "source", "name": "旧标签", "members": []},
        {"id": "auto_other_keep", "source": "other", "name": "其他", "members": []},
    ]
    outcome = SourceOutcome(
        source_id="source",
        label="测试源",
        tags=[{"id": "auto_source_new", "source": "source", "name": "新标签", "members": []}],
        errors=["一个板块失败"],
        complete=False,
    )

    merged, preserved = _merge_source_tags(previous, [outcome])

    assert {item["id"] for item in merged} == {
        "auto_source_old",
        "auto_source_new",
        "auto_other_keep",
    }
    assert preserved["source"] == 1


def test_ths_member_page_parser_deduplicates_codes_and_reads_page_count() -> None:
    html = """
    <a href="http://stockpage.10jqka.com.cn/688981/">688981</a>
    <a href="http://stockpage.10jqka.com.cn/688981">中芯国际</a>
    <a href="http://stockpage.10jqka.com.cn/002156/">002156</a>
    <span class="page_info">1/7</span>
    """

    members, pages = _parse_ths_members_page(html)

    assert members == ["688981", "002156"]
    assert pages == 7


def test_tag_id_keeps_chinese_external_ids_unique() -> None:
    first = _tag_id("official_exchange", "exchange_上交所")
    second = _tag_id("official_exchange", "exchange_深交所")

    assert first != second
    assert first == _tag_id("official_exchange", "exchange_上交所")
