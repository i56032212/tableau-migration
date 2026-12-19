"""檢視者在檢視器上改的東西（tmig.planner.state、tmig.planner.viewsort）：萬用字元比對輸入的文字、相對日期的期間、
條件篩選的控制項選取的成員，以及座標軸與欄位標籤上的排序。

數字以直接對萃取資料下的 SQL 核對（不經過篩選與排序的實作）。資料是 fixtures/superstore_features。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import duckdb
import pytest

from tmig.data.executor import execute
from tmig.ir import IR, load_ir
from tmig.ir.models import ConditionFilter, RelativeDateFilter
from tmig.planner.drill import apply_drill
from tmig.planner.state import (
    PatternValue,
    QueryState,
    SortValue,
    StateError,
    apply_state,
    wildcard_condition,
)
from tmig.planner.viewsort import sort_info, with_sorts
from tmig.sqlgen.query import worksheet_sql
from tmig.verify.run import ensure_data

FEATURES = Path(__file__).resolve().parents[3] / "fixtures" / "superstore_features"
DATA = FEATURES / "data" / "ds_orders.duckdb"


@pytest.fixture(scope="module")
def ir() -> IR:
    loaded = load_ir(FEATURES / "golden.ir.json")
    ensure_data(FEATURES, loaded)
    return loaded


def oracle(sql: str) -> list[tuple[Any, ...]]:
    """直接對萃取的資料下 SQL。us_orders 是套用資料源篩選（Country/Region = United States）之後的資料。"""
    rows = """WITH us_orders AS (
        SELECT * FROM "Extract"."Extract" WHERE "Country/Region" = 'United States'
    ) """
    with duckdb.connect(str(DATA), read_only=True) as con:
        return con.execute(rows + sql).fetchall()


def table(ir: IR, worksheet: str, state: dict[str, Any], *keys: str) -> list[tuple[Any, ...]]:
    """工作表以這個狀態查詢的結果：依序取 keys 這幾欄。"""
    parsed = QueryState.model_validate({"today": "2024-12-31", **state})
    query = worksheet_sql(with_sorts(ir, worksheet, parsed.sorts), worksheet, parsed)
    result = execute(DATA, query.sql)
    index = [result.columns.index(k) for k in keys]
    return [tuple(row[i] for i in index) for row in result.rows]


def close(got: list[tuple[Any, ...]], want: list[tuple[Any, ...]]) -> None:
    assert sorted(r[0] for r in got) == sorted(r[0] for r in want)
    expected = dict(want)
    for name, value in got:
        assert value == pytest.approx(expected[name], rel=1e-9), name


SON = "ws_son_customers_by_region"


@pytest.mark.parametrize(
    ("match", "text", "where"),
    [
        ("contains", "SON", "contains(lower(\"Customer Name\"), 'son')"),
        ("starts", "aa", "starts_with(lower(\"Customer Name\"), 'aa')"),
        ("ends", "er", "ends_with(lower(\"Customer Name\"), 'er')"),
        ("exact", "aaron bergman", "lower(\"Customer Name\") = 'aaron bergman'"),
        # 引號與 LIKE 的萬用字元都是一般的字元
        ("contains", "o'", "contains(lower(\"Customer Name\"), 'o''')"),
        ("contains", "%", "contains(lower(\"Customer Name\"), '%')"),
    ],
)
def test_wildcard_text_replaces_the_condition(ir: IR, match: str, text: str, where: str) -> None:
    state = {"filters": {"f_customer_name": {"pattern": {"match": match, "text": text}}}}
    got = table(ir, SON, state, "f_region", "sum(f_sales)")
    want = oracle(f'SELECT "Region", SUM("Sales") FROM us_orders WHERE {where} GROUP BY 1')
    close(got, want)
    if text != "%":
        assert got, "這個條件應該有符合的客戶"


def test_wildcard_exclude_and_empty_text(ir: IR) -> None:
    pattern = {"match": "contains", "text": "son", "exclude": True}
    got = table(
        ir, SON, {"filters": {"f_customer_name": {"pattern": pattern}}}, "f_region", "sum(f_sales)"
    )
    want = oracle(
        'SELECT "Region", SUM("Sales") FROM us_orders '
        'WHERE "Customer Name" IS NULL OR NOT contains(lower("Customer Name"), \'son\') GROUP BY 1'
    )
    close(got, want)
    # 清空文字：沒有條件，所有的客戶
    empty = {"filters": {"f_customer_name": {"pattern": {"text": ""}}}}
    everything = oracle('SELECT "Region", SUM("Sales") FROM us_orders GROUP BY 1')
    close(table(ir, SON, empty, "f_region", "sum(f_sales)"), everything)
    sheet = next(w for w in ir.worksheets if w.id == SON)
    filters = apply_state(ir, sheet, QueryState.model_validate(empty)).filters
    assert [f.kind for f in filters] == ["categorical"]


def test_wildcard_formula_is_built_from_the_field_not_from_the_viewer(ir: IR) -> None:
    """狀態只帶比對方式與文字；公式由欄位組出來，文字一律是字串常值。"""
    field = next(f for f in ir.datasources[0].fields if f.id == "f_customer_name")
    formula = wildcard_condition(field, PatternValue(match="contains", text="') OR TRUE OR ('"))
    assert formula == "CONTAINS(LOWER([Customer Name]), LOWER(''') OR TRUE OR ('''))"
    state = {"filters": {"f_customer_name": {"pattern": {"text": "') OR TRUE OR ('"}}}}
    assert table(ir, SON, state, "f_region", "sum(f_sales)") == []
    with pytest.raises(ValueError, match="condition"):
        QueryState.model_validate({"filters": {"f_customer_name": {"condition": "TRUE"}}})
    sheet = next(w for w in ir.worksheets if w.id == SON)
    for key in ("f_order_date", "year(f_order_date)"):
        bad = QueryState.model_validate({"filters": {key: {"pattern": {"text": "a"}}}})
        with pytest.raises(StateError, match="不是字串"):
            apply_state(ir, sheet, bad)


RECENT = "ws_recent_sales_by_category"


@pytest.mark.parametrize(
    ("relative", "today", "where"),
    [
        # 存檔時的設定：最近 3 個月（含本月）
        (
            None,
            "2024-12-31",
            "\"Order Date\" >= DATE '2024-10-01' AND \"Order Date\" < DATE '2025-01-01'",
        ),
        (
            {"period": "year", "first": 0, "last": 0, "include_future": False},
            "2024-06-15",
            "\"Order Date\" >= DATE '2024-01-01' AND \"Order Date\" <= DATE '2024-06-15'",
        ),
        (
            {"period": "year", "first": -1, "last": -1},
            "2024-06-15",
            "\"Order Date\" >= DATE '2023-01-01' AND \"Order Date\" < DATE '2024-01-01'",
        ),
        (
            {"period": "quarter", "first": -1, "last": 0},
            "2024-08-20",
            "\"Order Date\" >= DATE '2024-04-01' AND \"Order Date\" < DATE '2024-10-01'",
        ),
        (
            {"period": "day", "first": -6, "last": 0},
            "2024-03-10",
            "\"Order Date\" >= DATE '2024-03-04' AND \"Order Date\" <= DATE '2024-03-10'",
        ),
    ],
)
def test_relative_date_chosen_by_the_viewer(
    ir: IR, relative: dict[str, Any] | None, today: str, where: str
) -> None:
    filters = {} if relative is None else {"f_order_date": {"relative": relative}}
    got = table(ir, RECENT, {"today": today, "filters": filters}, "f_category", "sum(f_sales)")
    want = oracle(f'SELECT "Category", SUM("Sales") FROM us_orders WHERE {where} GROUP BY 1')
    close(got, want)
    assert got


def test_relative_date_keeps_the_rest_of_the_filter(ir: IR) -> None:
    sheet = next(w for w in ir.worksheets if w.id == RECENT)
    original = next(f for f in sheet.filters if isinstance(f, RelativeDateFilter))
    value = {"period": "week", "first": 0, "last": 1}
    state = QueryState.model_validate({"filters": {"f_order_date": {"relative": value}}})
    changed = next(
        f for f in apply_state(ir, sheet, state).filters if isinstance(f, RelativeDateFilter)
    )
    assert (changed.period, changed.first, changed.last, changed.include_future) == (
        "week",
        0,
        1,
        True,
    )
    assert (changed.id, changed.stage, changed.anchor, changed.include_null) == (
        original.id,
        original.stage,
        original.anchor,
        original.include_null,
    )
    with pytest.raises(ValueError, match="first 不能大於 last"):
        QueryState.model_validate(
            {"filters": {"f_order_date": {"relative": {"period": "day", "first": 1, "last": 0}}}}
        )
    not_a_date = QueryState.model_validate(
        {"filters": {"f_category": {"relative": {"period": "day", "first": 0, "last": 0}}}}
    )
    with pytest.raises(StateError, match="不是日期"):
        apply_state(ir, sheet, not_a_date)


def test_selection_on_a_condition_filter_keeps_the_condition(ir: IR) -> None:
    """條件篩選（依公式）的控制項選的是先選取的成員：條件照樣套用。"""
    worksheet = "ws_big_customers_by_segment"
    big = oracle(
        'SELECT "Customer Name", ANY_VALUE("Segment") FROM us_orders '
        'GROUP BY 1 HAVING SUM("Sales") > 5000 ORDER BY 1'
    )
    small = oracle(
        'SELECT "Customer Name" FROM us_orders GROUP BY 1 HAVING SUM("Sales") <= 5000 ORDER BY 1'
    )
    picked = [big[0][0], big[1][0], small[0][0]]
    state = {"filters": {"f_customer_name": {"mode": "include", "values": picked}}}
    sheet = next(w for w in ir.worksheets if w.id == worksheet)
    kept = apply_state(ir, sheet, QueryState.model_validate(state)).filters
    condition = next(f for f in kept if isinstance(f, ConditionFilter))
    assert condition.condition == "SUM([Sales]) > 5000"
    assert (condition.mode, condition.values) == ("include", picked)
    got = dict(table(ir, worksheet, state, "f_segment", "countd(f_customer_name)"))
    want: dict[str, int] = {}
    for _, segment in big[:2]:
        want[segment] = want.get(segment, 0) + 1
    assert got == want


SUB = "ws_sub_category_sales"


def by_category(rows: list[tuple[Any, ...]]) -> dict[str, list[Any]]:
    groups: dict[str, list[Any]] = {}
    for category, *rest in rows:
        groups.setdefault(category, []).append(rest[0] if len(rest) == 1 else tuple(rest))
    return groups


def test_sort_from_an_axis(ir: IR) -> None:
    """座標軸上的排序：以這個量值排序最內層的維度，外層的每個值之內各自排序（巢狀排序）。"""
    keys = ("f_category", "f_sub_category", "sum(f_sales)")
    totals = oracle('SELECT "Category", "Sub-Category", SUM("Sales") FROM us_orders GROUP BY 1, 2')
    for order in ("desc", "asc"):
        sort = {"field": "f_sub_category", "by": "sum(f_sales)", "order": order}
        rows = table(ir, SUB, {"sorts": [sort]}, *keys)
        assert [r[0] for r in rows] == sorted(r[0] for r in rows), "外層的 Category 順序不變"
        for category, members in by_category(rows).items():
            wanted = sorted(
                ((sub, sales) for cat, sub, sales in totals if cat == category),
                key=lambda pair: pair[1],
                reverse=order == "desc",
            )
            assert [m[0] for m in members] == [w[0] for w in wanted], (order, category)
    # 清除：回到資料源的順序（字母順序）
    cleared = table(
        ir, SUB, {"sorts": [{"field": "f_sub_category", "by": None, "order": None}]}, *keys
    )
    assert cleared == table(ir, SUB, {}, *keys)
    for members in by_category(cleared).values():
        assert [m[0] for m in members] == sorted(m[0] for m in members)


def test_sort_from_a_field_label_and_bad_requests(ir: IR) -> None:
    keys = ("f_category", "f_sub_category")
    rows = table(ir, SUB, {"sorts": [{"field": "f_category", "order": "desc"}]}, *keys)
    categories = list(dict.fromkeys(r[0] for r in rows))
    assert categories == sorted(categories, reverse=True)
    # 兩個維度各自排序
    both = [
        {"field": "f_category", "order": "desc"},
        {"field": "f_sub_category", "by": "sum(f_sales)", "order": "desc"},
    ]
    rows = table(ir, SUB, {"sorts": both}, "f_category", "f_sub_category", "sum(f_sales)")
    assert list(dict.fromkeys(r[0] for r in rows)) == categories
    for members in by_category(rows).values():
        sales = [m[1] for m in members]
        assert sales == sorted(sales, reverse=True)
    # 同一個維度後來的排序取代前面的
    last = [
        {"field": "f_category", "order": "desc"},
        {"field": "f_category", "order": "asc"},
    ]
    rows = table(ir, SUB, {"sorts": last}, *keys)
    assert list(dict.fromkeys(r[0] for r in rows)) == sorted(categories)
    # 不在欄、列架上的維度、不是工作表上的量值：這一項不套用（切入後收合、報表改版後留下的排序），其餘照常
    for stale in (
        {"field": "f_region", "order": "asc"},
        {"field": "f_sales", "order": "asc"},
        {"field": "f_category", "by": "sum(f_profit)", "order": "asc"},
        {"field": "f_category", "by": "f_customer_name", "order": "asc"},
    ):
        assert with_sorts(ir, SUB, [SortValue.model_validate(stale)]) is ir
        mixed = [stale, {"field": "f_category", "order": "desc"}]
        rows = table(ir, SUB, {"sorts": mixed}, *keys)
        assert list(dict.fromkeys(r[0] for r in rows)) == categories
    assert with_sorts(ir, SUB, []) is ir
    # 狀態只有欄位鍵與方向，沒有公式
    with pytest.raises(ValueError, match="sql"):
        SortValue.model_validate({"field": "f_category", "sql": "1"})


def test_sort_on_a_drilled_level(ir: IR) -> None:
    """切入後排序下一層：排序在切入之後套用；收合之後這個排序沒有東西可以排，檢視照常查得出來。"""
    sheet = "ws_category_detail"
    sort = {"field": "f_sub_category", "by": "sum(f_sales)", "order": "desc"}

    def query(drill: dict[str, int], *keys: str) -> list[tuple[Any, ...]]:
        state = QueryState.model_validate({"today": "2024-12-31", "drill": drill, "sorts": [sort]})
        shown = with_sorts(apply_drill(ir, sheet, state.drill), sheet, state.sorts)
        result = execute(DATA, worksheet_sql(shown, sheet, state).sql)
        return [tuple(row[result.columns.index(k)] for k in keys) for row in result.rows]

    rows = query({"f_category": 1}, "f_category", "f_sub_category", "sum(f_sales)")
    groups = by_category(rows)
    assert list(groups) == ["Furniture", "Office Supplies", "Technology"]
    for members in groups.values():
        sales = [m[1] for m in members]
        assert sales == sorted(sales, reverse=True) and len(sales) > 1
    drilled = apply_drill(ir, sheet, {"f_category": 1})
    info = sort_info(drilled, next(w for w in drilled.worksheets if w.id == sheet))
    assert [(a["key"], a["field"]) for a in info["axes"]] == [("sum(f_sales)", "f_sub_category")]  # type: ignore[union-attr]
    collapsed = query({}, "f_category", "sum(f_sales)")
    assert [r[0] for r in collapsed] == ["Furniture", "Office Supplies", "Technology"]


def test_sort_info_lists_what_can_be_sorted(ir: IR) -> None:
    sheet = next(w for w in ir.worksheets if w.id == SUB)
    info = sort_info(ir, sheet)
    assert info["axes"] == [
        {
            "key": "sum(f_sales)",
            "shelf": "columns",
            "field": "f_sub_category",
            "label": "Sub-Category",
            "order": None,
        }
    ]
    assert [(item["key"], item["shelf"], item["order"]) for item in info["labels"]] == [  # type: ignore[union-attr]
        ("f_category", "rows", None),
        ("f_sub_category", "rows", None),
    ]
    assert info["measure_names"] is None
    sorts = [
        SortValue(field="f_sub_category", by="sum(f_sales)", order="asc"),
        SortValue(field="f_category", order="desc"),
    ]
    changed = with_sorts(ir, SUB, sorts)
    info = sort_info(changed, next(w for w in changed.worksheets if w.id == SUB))
    assert info["axes"][0]["order"] == "asc"  # type: ignore[index]
    assert [item["order"] for item in info["labels"]] == ["desc", None]  # type: ignore[union-attr]
    # Measure Names 在欄上：各量值的標題可以排序列上的維度；不是彙總量值的（計算欄位的比率也算量值）照樣列出
    kpis = next(w for w in ir.worksheets if w.id == "ws_segment_kpis")
    names = sort_info(ir, kpis)["measure_names"]
    assert isinstance(names, dict)
    assert (names["shelf"], names["field"], names["label"]) == ("columns", "f_segment", "Segment")
    assert names["keys"][:3] == ["sum(f_sales)", "sum(f_profit)", "countd(f_order_id)"]
    rows = table(
        ir,
        "ws_segment_kpis",
        {"sorts": [{"field": "f_segment", "by": "sum(f_profit)", "order": "asc"}]},
        "f_segment",
    )
    profit = oracle('SELECT "Segment", SUM("Profit") FROM us_orders GROUP BY 1 ORDER BY 2')
    assert list(dict.fromkeys(r[0] for r in rows)) == [p[0] for p in profit]
    # 連續的日期軸沒有可以排序的維度
    line = next(w for w in ir.worksheets if w.id == "ws_monthly_sales_vs_profit")
    assert sort_info(ir, line)["axes"] == []
