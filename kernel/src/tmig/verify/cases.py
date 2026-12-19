"""cases.yaml：每張工作表要比對的篩選組合，以及網址參數 → 篩選狀態的轉換（E1、E3）。

網址參數的規則與 Tableau 相同：

- 名稱為欄位的顯示名稱，大小寫須相符；與參數的顯示名稱相同時設定參數
- 日期部分寫成 ``year(Order Date)``（函式名稱不分大小寫）
- 多個值以逗號分隔，值裡的逗號寫成 ``\\,``
- 日期寫成 ``yyyy-mm-dd`` 或 ``yyyy-mm-dd hh:mm:ss``

cases.yaml 的網址參數寫錯時直接失敗（``case_state``）；檢視的網址上的參數（``url_state``：既有的 Tableau
連結、使用者自己打的網址）認不得的略過並說明原因，其餘照樣套用。
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

from tmig.ir.models import IR, DataField, Parameter, Scalar
from tmig.parser.values import LiteralError, parse_literal
from tmig.planner.identity import Identity
from tmig.planner.state import DATE_PARTS, FilterValue, QueryState

_PART = re.compile(r"^(?P<fn>[A-Za-z]+)\((?P<name>.+)\)$")


class CasesError(ValueError):
    pass


class SheetSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    worksheet: str = Field(description="IR 的工作表 id")
    view: str = Field(description="Tableau 網址中的工作表名稱，例如 SalesbyRegion")


class CaseSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(pattern=r"^[A-Za-z0-9_\-]+$")
    url_params: dict[str, str | int | float | bool] = Field(default_factory=dict)
    note: str | None = None


class CasesFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workbook: str
    tableau_views_url: str | None = None
    fetched_at: str | None = None
    today: str | None = Field(
        default=None,
        pattern=r"^\d{4}-\d{2}-\d{2}$",
        description="相對日期篩選的基準日；沒有時取 fetched_at 的日期（Tableau 匯出預期結果的那一天）",
    )
    user: Identity | None = Field(
        default=None,
        description="抓取預期結果的 Tableau 帳號；報表用到使用者函式（列層級權限）時，以這個身分查詢",
    )
    sheets: list[SheetSpec]
    cases: list[CaseSpec]

    def as_of(self) -> str | None:
        """相對日期篩選的基準日：today，或抓取預期結果的日期。"""
        if self.today is not None:
            return self.today
        if self.fetched_at and re.match(r"^\d{4}-\d{2}-\d{2}", self.fetched_at):
            return self.fetched_at[:10]
        return None

    def case(self, name: str) -> CaseSpec:
        for case in self.cases:
            if case.name == name:
                return case
        raise CasesError(
            f"找不到篩選組合「{name}」；可用的有：{'、'.join(c.name for c in self.cases)}"
        )


def load_cases(path: str | Path) -> CasesFile:
    source = Path(path)
    if not source.is_file():
        raise CasesError(f"找不到 {source}")
    data = yaml.safe_load(source.read_text(encoding="utf-8")) or {}
    try:
        return CasesFile.model_validate(data)
    except ValueError as exc:
        raise CasesError(f"{source.name} 格式錯誤：{exc}") from exc


def split_values(text: str) -> list[str]:
    """以逗號分隔多個值；\\, 是值裡的逗號。"""
    values: list[str] = []
    current: list[str] = []
    i = 0
    while i < len(text):
        if text[i] == "\\" and i + 1 < len(text) and text[i + 1] == ",":
            current.append(",")
            i += 2
            continue
        if text[i] == ",":
            values.append("".join(current).strip())
            current = []
            i += 1
            continue
        current.append(text[i])
        i += 1
    values.append("".join(current).strip())
    return values


def _value(text: str, datatype: str) -> Scalar:
    if datatype == "string":
        return text
    try:
        return parse_literal(text, datatype)
    except LiteralError as exc:
        raise CasesError(f"值「{text}」不是 {datatype}：{exc}") from exc


def _names(ir: IR) -> tuple[dict[str, list[DataField]], dict[str, Parameter]]:
    """顯示名稱 → 欄位（每個資料源中同名的欄位）與參數。"""
    fields: dict[str, list[DataField]] = {}
    for ds in ir.datasources:
        for item in ds.fields:
            fields.setdefault(item.caption, []).append(item)
    return fields, {p.caption: p for p in ir.parameters}


def _apply_param(
    state: QueryState,
    fields: dict[str, list[DataField]],
    params: dict[str, Parameter],
    name: str,
    text: str,
    strict_rows: bool = False,
) -> None:
    """一個網址參數 → 篩選或參數的狀態；名稱不是欄位或參數、值的型別不對時 CasesError。

    strict_rows：彙總計算與表計算的欄位不接受。這類欄位的篩選只有在工作表本來就有同一個欄位的篩選時才
    算得出來（取代它的值），其他工作表會查詢失敗；cases.yaml 是針對報表寫的，可以這樣用，網址上的不行。
    """
    if name in params:
        param = params[name]
        state.parameters[param.id] = _value(text, param.datatype)
        return
    match = _PART.match(name)
    if match and match.group("fn").lower() in DATE_PARTS and match.group("name") in fields:
        part = match.group("fn").lower()
        values = [_value(v, "integer") for v in split_values(text)]
        for item in fields[match.group("name")]:
            state.filters[f"{part}({item.id})"] = FilterValue(mode="include", values=values)
        return
    if name not in fields:
        raise CasesError("不是欄位或參數的名稱（大小寫須相符）")
    if strict_rows:
        blocked = next((f for f in fields[name] if not _row_level(f)), None)
        if blocked is not None:
            raise CasesError("是彙總計算或表計算，網址參數只能篩選逐列算得出來的欄位")
    # 先把每個資料源中同名的欄位都轉好再寫入：有一個轉不了就整個參數不套用
    converted = {
        item.id: [_value(v, item.datatype) for v in split_values(text)] for item in fields[name]
    }
    for field_id, values in converted.items():
        state.filters[field_id] = FilterValue(mode="include", values=values)


def _row_level(item: DataField) -> bool:
    """欄位逐列算得出來（原始欄位、列層級的計算與 LOD）：可以當作維度階段的篩選。"""
    return item.calc is None or item.calc.level not in ("aggregate", "table_calc")


def case_state(ir: IR, case: CaseSpec, today: str | None = None) -> QueryState:
    """網址參數 → 篩選與參數狀態；today 為相對日期篩選的基準日（見 CasesFile.as_of）。

    與 Tableau 的網址參數相同，篩選套用到所有資料源中同名的欄位：每張工作表只取自己資料源的欄位
    （見 tmig.planner.state.apply_state）。
    """
    fields, params = _names(ir)
    state = QueryState(today=today)
    for name, raw in case.url_params.items():
        text = (
            raw if isinstance(raw, str) else str(raw).lower() if isinstance(raw, bool) else str(raw)
        )
        try:
            _apply_param(state, fields, params, name, text)
        except CasesError as exc:
            detail = str(exc)
            if name not in params and name not in fields and not _PART.match(name):
                detail += f"；欄位有：{'、'.join(sorted(fields))}"
            raise CasesError(f"篩選組合「{case.name}」的網址參數「{name}」{detail}") from exc
    return state


URL_OPTIONS = frozenset({"case", "device"})
"""檢視器自己的網址選項（篩選組合、裝置版面）：不是欄位的篩選。Tableau 的選項（``:embed``、``:toolbar``、
``:tabs``、``:refresh``…）與檢視器的 ``:device``、``:share`` 都以冒號開頭，一律不當作欄位。"""


@dataclass
class UrlState:
    """檢視的網址參數套用的結果。"""

    state: QueryState
    applied: list[str] = field(default_factory=list)
    """套用了的參數名稱（欄位或參數的顯示名稱）。"""
    ignored: list[tuple[str, str]] = field(default_factory=list)
    """沒有套用的參數：名稱與原因。"""


def url_state(ir: IR, params: Iterable[tuple[str, str]], today: str | None = None) -> UrlState:
    """檢視的網址參數（Tableau 的 ``?Region=West&YEAR(Order Date)=2024``）→ 篩選與參數狀態。

    規則與 case_state 相同（名稱是欄位或參數的顯示名稱、大小寫須相符，多個值以逗號分隔）。不同的是
    這裡的參數來自網址——移轉之前留在信件與入口網站裡的 Tableau 連結、使用者自己打的網址：

    - 以冒號開頭的（Tableau 與檢視器的選項）與檢視器自己的選項（URL_OPTIONS）不是篩選，不列入結果
    - 名稱不是這份報表的欄位或參數、值的型別不對、沒有值的參數略過，列在 ignored（附原因），其餘照樣
      套用；Tableau 遇到認不得的參數時也是照樣開啟檢視
    - 彙總計算與表計算的欄位略過（見 _apply_param 的 strict_rows）：送出去會讓沒有這個篩選的工作表查詢失敗
    - 同一個名稱出現幾次時值合在一起（參數取最後一個）
    """
    fields, parameters = _names(ir)
    result = UrlState(state=QueryState(today=today))
    merged: dict[str, list[str]] = {}
    for name, text in params:
        if name.startswith(":") or name in URL_OPTIONS:
            continue
        merged.setdefault(name, []).append(text)
    for name, texts in merged.items():
        texts = [t for t in texts if t.strip()]
        if not texts:
            result.ignored.append((name, "沒有值"))
            continue
        text = texts[-1] if name in parameters else ",".join(texts)
        try:
            _apply_param(result.state, fields, parameters, name, text, strict_rows=True)
        except CasesError as exc:
            result.ignored.append((name, str(exc)))
        else:
            result.applied.append(name)
    return result
