"""Retriever 门禁：search 返回 CaseHit（可读字段），不泄漏内部 dense 向量/tokens；
并测 candidate_ids 布尔掩码 + min_raw_sim 原始 cosine 拒识。"""
from dataquality_agent.rag.embedder import BagOfWordsEmbedder
from dataquality_agent.rag.query import CaseQuery
from dataquality_agent.rag.retriever import Retriever

VOCAB = ["orders", "主键", "重复", "价格", "负值", "完全", "无关", "的", "新", "故障"]


def _retriever() -> Retriever:
    r = Retriever(BagOfWordsEmbedder(VOCAB))
    r.index([
        {"id": "a", "text": "orders 主键重复", "type": "duplicate", "table": "orders", "column": "order_id", "root_cause": "脏数据注入"},
        {"id": "b", "text": "orders 价格负值", "type": "value_range", "table": "orders", "column": "price", "root_cause": "脏数据注入"},
    ])
    return r


def test_search_returns_readable_cases_only():
    """search 返回 CaseHit，结构上不含 dense/tokens → 不会泄漏内部向量。"""
    ret = Retriever(BagOfWordsEmbedder(["orders", "主键", "重复"]))
    ret.index([
        {"id": "duplicate_orders", "text": "orders 主键重复"},
        {"id": "orphan_order_items", "text": "order_items 孤儿外键"},
    ])
    results = ret.search("orders 主键重复", k=2)
    assert results, "应命中案例"
    for r in results:
        assert not hasattr(r, "dense") and not hasattr(r, "emb") and not hasattr(r, "tokens"), "泄漏内部向量/tokens"
        assert r.id and r.text


def test_search_candidate_ids_masks():
    hits = _retriever().search(CaseQuery(text="orders 主键重复"), k=3, candidate_ids={"a"})
    assert [h.id for h in hits] == ["a"]


def test_search_min_raw_sim_rejects_ood():
    r = Retriever(BagOfWordsEmbedder(VOCAB))
    r.index([{"id": "a", "text": "orders 主键重复", "type": "duplicate", "table": "orders", "column": "order_id", "root_cause": "脏数据注入"}])
    hits = r.search(CaseQuery(text="完全无关的新故障"), k=3, min_raw_sim=0.45)
    assert hits == []  # 原始余弦太低 → 拒识，而非用 RRF 排名分放行


def test_search_returns_casehit_fields():
    hits = _retriever().search(CaseQuery(text="orders 主键重复"), k=1)
    assert hits[0].type == "duplicate" and hits[0].table == "orders"


def test_search_candidate_ids_none_equals_full_and_empty_returns_none():
    r = _retriever()
    full = r.search(CaseQuery(text="orders"), k=3)
    none = r.search(CaseQuery(text="orders"), k=3, candidate_ids=None)
    empty = r.search(CaseQuery(text="orders"), k=3, candidate_ids=set())
    assert [h.id for h in full] == [h.id for h in none]
    assert empty == []


def test_search_stamps_filtered_by():
    hits = _retriever().search(CaseQuery(text="orders 主键重复"), k=1,
                               candidate_ids={"a"}, filtered_by="lineage_neighbor")
    assert hits[0].filtered_by == "lineage_neighbor"


def test_mask_schema_masks_index_and_query():
    """带 mask_schema 时，表/列名被掩码成占位符，跨表同构故障对齐（层3 变量掩码接线）。"""
    schema = {"tables": {"orders", "payments"}, "columns": {"order_id", "payment_id"}}
    vocab = ["target_table", "target_col", "主键", "键重", "重复"]
    r = Retriever(BagOfWordsEmbedder(vocab), mask_schema=schema)
    r.index([{"id": "a", "text": "orders.order_id 主键重复", "type": "duplicate",
              "table": "orders", "column": "order_id"}])
    hits = r.search(CaseQuery(text="payments.payment_id 主键重复"), k=1)
    assert hits and hits[0].id == "a"  # orders/payments 掩码后同为 target_table.target_col


def test_casehit_text_is_unmasked():
    """CaseHit.text 返回原文（未掩码），LLM 看到真实案例而非占位符。"""
    schema = {"tables": {"orders"}, "columns": {"order_id"}}
    vocab = ["target_table", "target_col", "主键", "键重", "重复"]
    r = Retriever(BagOfWordsEmbedder(vocab), mask_schema=schema)
    r.index([{"id": "a", "text": "orders.order_id 主键重复", "type": "duplicate",
              "table": "orders", "column": "order_id"}])
    hits = r.search(CaseQuery(text="orders.order_id 主键重复"), k=1)
    assert hits[0].text == "orders.order_id 主键重复"  # 原文，不是 target_table...


def test_index_fold_collapses():
    """index(fold=True 默认) 折叠同签名近重复案例，verified_count 累计。"""
    r = Retriever(BagOfWordsEmbedder(["x"]))
    r.index([
        {"id": "a1", "text": "x", "type": "null_rate", "table": "orders", "column": "c", "root_cause": "r"},
        {"id": "a2", "text": "y", "type": "null_rate", "table": "orders", "column": "c", "root_cause": "r"},
    ])
    assert len(r.docs) == 1
    assert r.docs[0]["verified_count"] == 2


def test_index_fold_false_keeps_all():
    """fold=False 保留全部（消融实验对比「有/无层1」用）。"""
    r = Retriever(BagOfWordsEmbedder(["x"]))
    r.index([
        {"id": "a1", "text": "x", "type": "null_rate", "table": "orders", "column": "c", "root_cause": "r"},
        {"id": "a2", "text": "y", "type": "null_rate", "table": "orders", "column": "c", "root_cause": "r"},
    ], fold=False)
    assert len(r.docs) == 2
