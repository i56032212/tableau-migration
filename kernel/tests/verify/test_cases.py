from __future__ import annotations

from pathlib import Path

import pytest

from tmig.ir import load_ir
from tmig.verify.cases import (
    CasesError,
    CaseSpec,
    case_state,
    load_cases,
    split_values,
    url_state,
)

ROOT = Path(__file__).resolve().parents[3]
DEMO = ROOT / "fixtures" / "superstore_demo"


@pytest.fixture(scope="module")
def ir():
    return load_ir(DEMO / "golden.ir.json")


def test_demo_cases_file() -> None:
    cases = load_cases(DEMO / "cases.yaml")
    assert cases.workbook == "wb_superstore_demo"
    assert [c.name for c in cases.cases] == [
        "default",
        "office_supplies",
        "year_2024",
        "consumer_top2",
    ]
    assert [s.worksheet for s in cases.sheets] == [
        "ws_sales_by_region",
        "ws_monthly_profit",
        "ws_region_share_by_year",
        "ws_sub_category_profit",
    ]
    with pytest.raises(CasesError, match="找不到篩選組合"):
        cases.case("nope")


def test_url_params_to_state(ir) -> None:
    state = case_state(
        ir,
        CaseSpec(
            name="x",
            url_params={
                "Category": "Furniture,Office Supplies",
                "YEAR(Order Date)": "2023,2024",
                "前 N 名": 2,
            },
        ),
    )
    assert state.filters["f_category"].values == ["Furniture", "Office Supplies"]
    assert state.filters["year(f_order_date)"].values == [2023, 2024]
    assert state.parameters == {"p_parameter_1": 2}


def test_dates_and_escaped_commas(ir) -> None:
    state = case_state(
        ir, CaseSpec(name="x", url_params={"Order Date": "2024-01-02,2024-03-04 00:00:00"})
    )
    assert state.filters["f_order_date"].values == ["2024-01-02", "2024-03-04"]
    assert split_values(r"a\,b,c") == ["a,b", "c"]


def test_names_are_case_sensitive(ir) -> None:
    with pytest.raises(CasesError, match="大小寫須相符"):
        case_state(ir, CaseSpec(name="x", url_params={"category": "Furniture"}))


def test_invalid_values(ir) -> None:
    with pytest.raises(CasesError, match="不是 integer"):
        case_state(ir, CaseSpec(name="x", url_params={"Quantity": "many"}))


def test_view_url_params(ir) -> None:
    """檢視的網址參數（Tableau 的 ?Region=West）：規則與 cases.yaml 的相同。"""
    result = url_state(
        ir,
        [
            ("Region", "West,East"),
            ("YEAR(Order Date)", "2024"),
            ("前 N 名", "3"),
        ],
        today="2024-12-31",
    )
    assert result.state.filters["f_region"].values == ["West", "East"]
    assert result.state.filters["year(f_order_date)"].values == [2024]
    assert result.state.parameters == {"p_parameter_1": 3}
    assert result.state.today == "2024-12-31"
    assert result.applied == ["Region", "YEAR(Order Date)", "前 N 名"]
    assert result.ignored == []
    # 與 cases.yaml 的結果相同
    same = case_state(
        ir,
        CaseSpec(
            name="x",
            url_params={"Region": "West,East", "YEAR(Order Date)": 2024, "前 N 名": 3},
        ),
        "2024-12-31",
    )
    assert result.state == same


def test_view_url_params_skip_what_they_cannot_apply(ir) -> None:
    """認不得的參數略過並說明原因，其餘照樣套用；選項（冒號開頭、檢視器自己的）不是篩選。"""
    result = url_state(
        ir,
        [
            (":embed", "y"),
            (":toolbar", "no"),
            (":share", "sh123"),
            ("case", "default"),
            ("device", "phone"),
            ("category", "Furniture"),  # 大小寫不符
            ("Quantity", "many"),  # 型別不對
            ("Segment", ""),  # 沒有值
            ("MONTH(Nope)", "3"),  # 日期部分的欄位不存在
            ("Category", "Furniture"),
        ],
    )
    assert list(result.state.filters) == ["f_category"]
    assert result.applied == ["Category"]
    assert [name for name, _ in result.ignored] == [
        "category",
        "Quantity",
        "Segment",
        "MONTH(Nope)",
    ]
    reasons = dict(result.ignored)
    assert "大小寫須相符" in reasons["category"]
    assert "不是 integer" in reasons["Quantity"]
    assert reasons["Segment"] == "沒有值"
    # 只有選項的網址：沒有篩選，也沒有略過的
    empty = url_state(ir, [(":embed", "y"), ("case", "default")])
    assert empty.state.filters == {} and empty.applied == [] and empty.ignored == []


def test_view_url_params_repeated_names(ir) -> None:
    """同一個名稱出現幾次：篩選的值合在一起，參數取最後一個。"""
    result = url_state(
        ir, [("Region", "West"), ("Region", "East"), ("前 N 名", "2"), ("前 N 名", "5")]
    )
    assert result.state.filters["f_region"].values == ["West", "East"]
    assert result.state.parameters == {"p_parameter_1": 5}
    assert result.applied == ["Region", "前 N 名"]


def test_view_url_params_skip_aggregate_and_table_calculations(ir) -> None:
    """彙總計算與表計算的欄位：送出去會讓沒有這個篩選的工作表查詢失敗，網址上的略過。
    LOD 的計算逐列算得出來，可以篩選；cases.yaml 是針對報表寫的，不受這個限制。"""
    result = url_state(ir, [("利潤率", "0.5"), ("利潤排名", "1"), ("區域總銷售", "1000")])
    assert [name for name, _ in result.ignored] == ["利潤率", "利潤排名"]
    assert all("彙總計算或表計算" in reason for _, reason in result.ignored)
    assert result.applied == ["區域總銷售"]
    strict = case_state(ir, CaseSpec(name="x", url_params={"利潤排名": 1}))
    assert len(strict.filters) == 1


def test_url_params_apply_to_every_datasource(tmp_path: Path) -> None:
    """與 Tableau 相同：網址參數套用到所有資料源中同名的欄位，每張工作表只取自己資料源的欄位。"""
    from tmig.parser.workbook import parse_workbook
    from tmig.planner.state import apply_state

    from ..parser import builder as b

    second = "federated.test02"
    sheet = b.worksheet(
        "{name}",
        [
            b.instance("[Region]", "None", "[none:Region:nk]"),
            b.instance("[Sales]", "Sum", "[sum:Sales:qk]", "quantitative"),
        ],
        rows=b.ref("none:Region:nk"),
        cols=b.ref("sum:Sales:qk"),
    )
    sheets = sheet.replace("{name}", "Orders") + sheet.replace("{name}", "Returns").replace(
        b.DS, second
    )
    datasources = b.extract_datasource() + b.extract_datasource(name=second, caption="Returns")
    ir = parse_workbook(b.write_twb(tmp_path, b.workbook(datasources, sheets)))
    assert ir.unsupported == []
    first_ds, second_ds = ir.datasources
    region_ids = [
        next(f.id for f in ds.fields if f.caption == "Region") for ds in (first_ds, second_ds)
    ]
    assert region_ids[0] != region_ids[1]

    state = case_state(
        ir, CaseSpec(name="x", url_params={"Region": "East", "YEAR(Order Date)": 2024})
    )
    assert [state.filters[i].values for i in region_ids] == [["East"], ["East"]]
    assert len([k for k in state.filters if k.startswith("year(")]) == 2
    for worksheet, ds in zip(ir.worksheets, (first_ds, second_ds), strict=True):
        assert worksheet.datasource == ds.id
        effective = apply_state(ir, worksheet, state)
        own = {f.id for f in ds.fields}
        assert effective.applied and all(
            k.split("(")[-1].rstrip(")") in own for k in effective.applied
        )
        assert len(effective.skipped) == 2  # 另一個資料源的欄位
