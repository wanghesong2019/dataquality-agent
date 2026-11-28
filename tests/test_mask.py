"""变量掩码 mask_tokens 的测试：上下文敏感、防误杀通用词、长词优先、日期/长数字掩码。"""
from dataquality_agent.rag.mask import mask_tokens


def test_masks_snake_case_and_camel_columns():
    out = mask_tokens("orders.order_status 主键重复", {"orders"}, {"order_status"}, "order_status")
    assert "order_status" not in out and "target_col" in out


def test_does_not_mask_bare_common_words():
    text = "upstream job status failed due to type mismatch"
    out = mask_tokens(text, set(), {"status", "type"}, None)
    assert "status" in out and "type" in out  # 裸通用词不被毁容


def test_masks_backtick_and_qualified_identifiers():
    out = mask_tokens("`status` = 1 OR orders.status = 0", {"orders"}, {"status"}, "status")
    assert "status" not in out  # 被包裹/限定后才掩码


def test_masks_dates_and_long_ids():
    out = mask_tokens("分区 2026-11-28 行 id=1234567890123", set(), set(), None)
    assert "2026-11-28" not in out and "1234567890123" not in out


def test_longest_match_first():
    # order_items 应先于 orders 被掩码，避免残留 "items"
    out = mask_tokens("order_items 价格负值", {"orders", "order_items"}, {"price"}, "price")
    assert "order_items" not in out and "orders" not in out
