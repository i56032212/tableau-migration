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
from tmig.ir.models import ConditionFilter, FieldUse, RelativeDateFilter
from tmig.planner.drill import apply_drill
from tmig.planner.state import (
    PatternValue,
    QueryState,
    SortValue,
    StateError,
    apply_state,
    relative_range,
    relative_ranges,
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


MATRIX = "ws_region_category_matrix"
# 這張工作表存檔時排除了兩格（West 的 Furniture、East 的 Technology）：排序值依排除之後的資料
SHOWN = """(SELECT * FROM us_orders WHERE NOT (
    ("Region" = 'West' AND "Category" = 'Furniture') OR ("Region" = 'East' AND "Category" = 'Technology')
))"""


def test_sort_from_a_header(ir: IR) -> None:
    """標題上的排序：欄標題（Category 的成員）排序列上的 Region，排序值只取那一欄的資料；列標題排序欄上的
    Category。沒有資料的成員排在最後。"""
    orders: dict[str, list[str]] = {}
    for category in ("Furniture", "Office Supplies", "Technology"):
        for order in ("desc", "asc"):
            sort = {
                "field": "f_region",
                "by": "sum(f_sales)",
                "order": order,
                "within": [{"key": "f_category", "value": category}],
            }
            rows = table(ir, MATRIX, {"sorts": [sort]}, "f_region")
            got = list(dict.fromkeys(r[0] for r in rows))
            want = [
                r[0]
                for r in oracle(
                    f'SELECT "Region" FROM {SHOWN} WHERE "Category" = \'{category}\' '
                    f'GROUP BY 1 ORDER BY SUM("Sales") {order}'
                )
            ]
            # 這一欄沒有資料的 Region（被排除的那一格）排在最後
            missing = [r for r in ("Central", "East", "South", "West") if r not in want]
            assert got == [*want, *missing], (category, order)
            orders[f"{category} {order}"] = got
    # 各欄的順序不一樣（不是都依整列的合計排序）
    assert len({tuple(v) for k, v in orders.items() if k.endswith("desc")}) > 1
    # 列標題：South 那一列的量值排序欄上的 Category
    sort = {
        "field": "f_category",
        "by": "sum(f_sales)",
        "order": "desc",
        "within": [{"key": "f_region", "value": "South"}],
    }
    rows = table(ir, MATRIX, {"sorts": [sort]}, "f_region", "f_category", "__order(columns)")
    want = [
        r[0]
        for r in oracle(
            f'SELECT "Category" FROM {SHOWN} WHERE "Region" = \'South\' '
            'GROUP BY 1 ORDER BY SUM("Sales") DESC'
        )
    ]
    assert [r[1] for r in rows if r[0] == "South"] == want
    # 欄的順序（圖表依它排列各欄）也跟著排序
    ranks = {category: rank for _, category, rank in rows}
    assert sorted(ranks, key=lambda c: ranks[c]) == want
    # 目前的排序：檢視器依 scoped 標出是哪一個標題
    changed = with_sorts(ir, MATRIX, [SortValue.model_validate(sort)])
    info = sort_info(changed, next(w for w in changed.worksheets if w.id == MATRIX))
    assert info["scoped"] == [
        {
            "field": "f_category",
            "by": "sum(f_sales)",
            "order": "desc",
            "within": [{"key": "f_region", "value": "South"}],
        }
    ]
    assert info["headers"] == [
        {
            "shelf": "columns",
            "keys": ["f_category"],
            "field": "f_region",
            "label": "Region",
            "by": "sum(f_sales)",
            "by_label": "SUM(Sales)",
        },
        {
            "shelf": "rows",
            "keys": ["f_region"],
            "field": "f_category",
            "label": "Category",
            "by": "sum(f_sales)",
            "by_label": "SUM(Sales)",
        },
    ]


def test_sort_from_a_header_ignores_what_is_not_a_header(ir: IR) -> None:
    """限定的成員要是對面架上的維度：同一個架上的、不在檢視上的、不是維度的都不套用（不會查不出來）。"""
    plain = table(ir, MATRIX, {}, "f_region", "f_category")
    for within in (
        [{"key": "f_region", "value": "West"}],
        [{"key": "f_segment", "value": "Consumer"}],
        [{"key": "sum(f_sales)", "value": 1}],
        [{"key": "f_category", "value": "Technology"}, {"key": "f_region", "value": "West"}],
    ):
        stale = {"field": "f_region", "by": "sum(f_sales)", "order": "desc", "within": within}
        assert with_sorts(ir, MATRIX, [SortValue.model_validate(stale)]) is ir
        assert table(ir, MATRIX, {"sorts": [stale]}, "f_region", "f_category") == plain
    # 成員的值只當成值比對：引號不會變成 SQL
    quoted = {
        "field": "f_region",
        "by": "sum(f_sales)",
        "order": "desc",
        "within": [{"key": "f_category", "value": "x' OR '1'='1"}],
    }
    rows = table(ir, MATRIX, {"sorts": [quoted]}, "f_region")
    assert list(dict.fromkeys(r[0] for r in rows)) == ["Central", "East", "South", "West"]
    with pytest.raises(ValueError, match="sql"):
        SortValue.model_validate({**quoted, "within": [{"key": "f_category", "sql": "1"}]})


def by_region(ir: IR) -> IR:
    """列架改成 Region、Category 的長條圖（內層的 Category 在每個 Region 裡都出現）。"""
    sheet = next(w for w in ir.worksheets if w.id == SUB)
    rows = [FieldUse(field="f_region"), FieldUse(field="f_category")]
    update = sheet.model_copy(update={"rows": rows})
    return ir.model_copy(
        update={"worksheets": [update if w.id == SUB else w for w in ir.worksheets]}
    )


def test_sort_from_a_field_label_by_a_measure(ir: IR) -> None:
    """欄位標籤的選單選一個量值排序：不是巢狀排序——依這個維度所有資料的值，各窗格（外層的每個值）的順序相同；
    從座標軸排序則是每個窗格各自排序。"""
    changed = by_region(ir)
    keys = ("f_region", "f_category", "sum(f_sales)")
    overall = [
        r[0]
        for r in oracle('SELECT "Category" FROM us_orders GROUP BY 1 ORDER BY SUM("Sales") DESC')
    ]
    cells = oracle('SELECT "Region", "Category", SUM("Sales") FROM us_orders GROUP BY 1, 2')

    def run(nested: bool) -> dict[str, list[Any]]:
        sort = {"field": "f_category", "by": "sum(f_sales)", "order": "desc", "nested": nested}
        parsed = QueryState.model_validate({"today": "2024-12-31", "sorts": [sort]})
        result = execute(
            DATA, worksheet_sql(with_sorts(changed, SUB, parsed.sorts), SUB, parsed).sql
        )
        index = [result.columns.index(k) for k in keys]
        return by_category([tuple(row[i] for i in index) for row in result.rows])

    flat = run(False)
    assert list(flat) == ["Central", "East", "South", "West"]
    for region, members in flat.items():
        assert [m[0] for m in members] == overall, region
    nested = run(True)
    for region, members in nested.items():
        wanted = sorted(
            ((c, v) for r, c, v in cells if r == region), key=lambda pair: pair[1], reverse=True
        )
        assert [m[0] for m in members] == [w[0] for w in wanted], region
    assert any([m[0] for m in members] != overall for members in nested.values())
    # 欄位標籤的選單列出檢視上的量值；目前依哪一個排序（巢狀的是座標軸的排序，不算在標籤上）
    sheet = next(w for w in changed.worksheets if w.id == SUB)
    labels = sort_info(changed, sheet)["labels"]
    assert isinstance(labels, list)
    assert [(item["key"], item["choices"], item["by"]) for item in labels] == [
        ("f_region", [{"key": "sum(f_sales)", "label": "SUM(Sales)"}], None),
        ("f_category", [{"key": "sum(f_sales)", "label": "SUM(Sales)"}], None),
    ]
    for is_nested, by, axis in (
        (False, {"key": "sum(f_sales)", "order": "asc"}, "asc"),
        (True, None, "asc"),
    ):
        value = SortValue(field="f_category", by="sum(f_sales)", order="asc", nested=is_nested)
        sorted_ir = with_sorts(changed, SUB, [value])
        info = sort_info(sorted_ir, next(w for w in sorted_ir.worksheets if w.id == SUB))
        assert info["labels"][1]["by"] == by  # type: ignore[index]
        assert info["axes"][0]["order"] == axis  # type: ignore[index]


def test_sort_controls_turned_off_by_the_author(ir: IR) -> None:
    """作者取消「顯示排序控制項」的工作表：沒有排序圖示，檢視狀態帶來的排序也不套用。"""
    sheet = next(w for w in ir.worksheets if w.id == SUB)
    off = ir.model_copy(
        update={
            "worksheets": [
                w.model_copy(update={"sort_controls": False}) if w.id == SUB else w
                for w in ir.worksheets
            ]
        }
    )
    assert sort_info(ir, sheet)["enabled"] is True
    assert sort_info(off, next(w for w in off.worksheets if w.id == SUB)) == {
        "enabled": False,
        "axes": [],
        "labels": [],
        "headers": [],
        "measure_names": None,
        "scoped": [],
    }
    sort = SortValue(field="f_sub_category", by="sum(f_sales)", order="desc")
    assert with_sorts(off, SUB, [sort]) is off
    assert with_sorts(ir, SUB, [sort]) is not ir


RECENT = "ws_recent_sales_by_category"


@pytest.mark.parametrize("period", ["year", "quarter", "month", "week", "day"])
@pytest.mark.parametrize(
    ("first", "last", "include_future"),
    [
        (0, 0, True),
        (0, 0, False),
        (-1, -1, True),
        (1, 1, True),
        (-2, 0, True),
        (0, 3, True),
        (-5, -2, True),
    ],
)
@pytest.mark.parametrize("today", ["2024-12-31", "2024-02-29", "2023-01-01", "2024-07-10"])
def test_relative_date_range_shown_on_the_card(
    ir: IR, period: str, first: int, last: int, include_future: bool, today: str
) -> None:
    """篩選卡上顯示的日期範圍與查詢實際用的條件相同：以範圍直接篩選資料，數字與這張工作表查出來的一樣。"""
    relative = {"period": period, "first": first, "last": last, "include_future": include_future}
    state = {"today": today, "filters": {"f_order_date": {"relative": relative}}}
    parsed = QueryState.model_validate(state)
    sheet = next(w for w in ir.worksheets if w.id == RECENT)
    found = relative_ranges(ir, sheet, parsed)
    assert list(found) == ["f_order_date"]
    start, end = found["f_order_date"]["start"], found["f_order_date"]["end"]
    result = execute(DATA, worksheet_sql(ir, RECENT, parsed).sql)
    index = [result.columns.index(k) for k in ("f_category", "sum(f_sales)")]
    got = [tuple(row[i] for i in index) for row in result.rows]
    want = oracle(
        'SELECT "Category", SUM("Sales") FROM us_orders '
        f"WHERE CAST(\"Order Date\" AS DATE) BETWEEN DATE '{start}' AND DATE '{end}' GROUP BY 1"
    )
    close(got, want)


def test_relative_date_range_week_start_and_anchor(ir: IR) -> None:
    """週的範圍依資料源的週起始日；篩選有固定的基準日時不看今天；不含未來時只到基準日。"""
    sheet = next(w for w in ir.worksheets if w.id == RECENT)
    original = next(f for f in sheet.filters if isinstance(f, RelativeDateFilter))
    week = original.model_copy(update={"period": "week", "first": 0, "last": 0, "anchor": None})
    # 2024-12-31 是星期二
    assert [d.isoformat() for d in relative_range(week, "2024-12-31", "sunday")] == [
        "2024-12-29",
        "2025-01-04",
    ]
    assert [d.isoformat() for d in relative_range(week, "2024-12-31", "monday")] == [
        "2024-12-30",
        "2025-01-05",
    ]
    assert [d.isoformat() for d in relative_range(week, "2024-12-31", "wednesday")] == [
        "2024-12-25",
        "2024-12-31",
    ]
    anchored = week.model_copy(update={"period": "quarter", "first": -1, "anchor": "2023-05-20"})
    assert [d.isoformat() for d in relative_range(anchored, "2024-12-31", "sunday")] == [
        "2023-01-01",
        "2023-06-30",
    ]
    to_date = anchored.model_copy(update={"include_future": False})
    assert relative_range(to_date, "2024-12-31", "sunday")[1].isoformat() == "2023-05-20"
