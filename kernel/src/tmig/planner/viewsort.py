"""檢視者在檢視上改的排序（Tableau 檢視上的排序圖示）：

- 量值的座標軸、Measure Names 的標題：點一下以這個量值由大到小排序對面架上最內層的離散維度，再點一下由小到大，
  第三下清除排序。與 Tableau 從座標軸排序相同，是巢狀排序（外層維度的每個值之內各自排序）。
- 離散維度的欄位標籤：依字母順序（點的順序相同：遞減、遞增、清除）。

點的順序、最內層的維度與巢狀排序依 Tableau 的說明「Sort Data in a Visualization」
（https://help.tableau.com/current/pro/desktop/en-us/sortgroup_sorting_computed_howto.htm ，2026-12-19 查閱）。

排序記在檢視狀態（QueryState.sorts），查詢時套用到工作表上（with_sorts）——不改報表本身。sort_info 列出這張
工作表上可以這樣排序的座標軸與標籤，以及目前的排序，給檢視器放排序圖示。
"""

from __future__ import annotations

from tmig.ir.models import IR, SPECIAL_FIELDS, FieldUse, Sort, Worksheet
from tmig.ir.models import MEASURE_NAMES as MEASURE_NAMES_FIELD
from tmig.planner.state import SortValue, use_key


def _fields(ir: IR, worksheet: Worksheet) -> dict[str, tuple[str, str]]:
    """這張工作表的資料源的欄位：id →（顯示名稱，角色）。"""
    source = next((d for d in ir.datasources if d.id == worksheet.datasource), None)
    return {f.id: (f.caption, f.role) for f in (source.fields if source else [])}


def _is_measure(use: FieldUse, fields: dict[str, tuple[str, str]]) -> bool:
    """可以當排序依據的量值：彙總的欄位或彙總的計算欄位；Table Calculation 與預測的結果不算（Tableau 的
    「依欄位排序」也不能選 Table Calculation）。"""
    if use.field in SPECIAL_FIELDS or use.table_calc is not None or use.forecast is not None:
        return False
    if use.agg is not None:
        return use.agg not in ("attr", "collect")
    return fields.get(use.field, ("", ""))[1] == "measure"


def _is_dimension(use: FieldUse, fields: dict[str, tuple[str, str]]) -> bool:
    """可以排序的維度：架上離散的維度（連續的日期、量值與 Measure Names 不算）。"""
    if use.field in SPECIAL_FIELDS or use.continuous or use.table_calc is not None:
        return False
    return use.agg is None and fields.get(use.field, ("", ""))[1] != "measure"


def _measures(worksheet: Worksheet, fields: dict[str, tuple[str, str]]) -> dict[str, FieldUse]:
    """工作表上的量值：欄位鍵 → 欄位的用法（排序依據只能是其中之一）。"""
    uses = [*worksheet.rows, *worksheet.columns, *worksheet.measure_values, *worksheet.marks.uses()]
    for pane in worksheet.panes:
        uses += pane.marks.uses()
    return {use_key(u): u for u in uses if _is_measure(u, fields)}


def _label(use: FieldUse, fields: dict[str, tuple[str, str]]) -> str:
    text = fields.get(use.field, (use.field, ""))[0]
    return f"{use.date.unit.upper()}({text})" if use.date is not None else text


def with_sorts(ir: IR, worksheet: str, sorts: list[SortValue]) -> IR:
    """工作表套用檢視者改的排序：取代同一個維度原本的排序；清除（order 為 None）時這個維度沒有排序。

    worksheet 是套用故事點與切入之後的工作表。維度不在欄、列架上，或排序依據不是工作表上的量值時，這一項不套用
    （與 Tableau 把欄位移出檢視時排序跟著消失相同）：切入後排序下一層再收合、報表改版後舊的分享連結與自訂檢視
    都會留下這樣的排序，不該讓檢視查不出來。排序依據只會是工作表上已有的量值，狀態裡不帶公式。"""
    sheet = next((w for w in ir.worksheets if w.id == worksheet), None)
    if sheet is None or not sorts:
        return ir
    fields = _fields(ir, sheet)
    dims = {u.field for u in [*sheet.rows, *sheet.columns] if _is_dimension(u, fields)}
    measures = _measures(sheet, fields)
    changed: dict[str, Sort | None] = {}
    for value in sorts:
        if value.field not in dims:
            continue
        if value.order is None:
            changed[value.field] = None
        elif value.by is None:
            changed[value.field] = Sort(field=value.field, kind="alphabetic", order=value.order)
        else:
            by = measures.get(value.by)
            if by is None:
                continue
            changed[value.field] = Sort(
                field=value.field, kind="by_field", order=value.order, by=by, nested=True
            )
    if not changed:
        return ir
    kept = [s for s in sheet.sorts if s.field not in changed]
    update = sheet.model_copy(
        update={"sorts": [*kept, *(s for s in changed.values() if s is not None)]}
    )
    return ir.model_copy(
        update={"worksheets": [update if w.id == worksheet else w for w in ir.worksheets]}
    )


def sort_info(ir: IR, worksheet: Worksheet) -> dict[str, object]:
    """這張工作表上檢視者可以排序的地方與目前的排序（worksheet 是套用檢視狀態之後的工作表）：

    - axes：量值的座標軸——key 是量值的欄位鍵，field、label 是點了之後被排序的維度，order 是目前是否正以
      這個量值排序
    - labels：離散維度的欄位標籤——key 是維度的欄位鍵，order 是目前是否依字母順序排序
    - measure_names：Measure Names 的標題在欄或列上時，各個量值的欄位鍵（依 Measure Values 卡上的順序；
      不能當排序依據的是 None）與被排序的維度
    """
    fields = _fields(ir, worksheet)
    current = {s.field: s for s in worksheet.sorts}
    rows = [u for u in worksheet.rows if _is_dimension(u, fields)]
    columns = [u for u in worksheet.columns if _is_dimension(u, fields)]
    measures = _measures(worksheet, fields)

    def order_by(target: FieldUse, key: str) -> str | None:
        sort = current.get(target.field)
        if sort is None or sort.kind != "by_field" or sort.by is None or use_key(sort.by) != key:
            return None
        return sort.order

    axes: list[dict[str, object]] = []
    for shelf, uses, opposite in (
        ("columns", worksheet.columns, rows),
        ("rows", worksheet.rows, columns),
    ):
        if not opposite:
            continue
        target = opposite[-1]
        for use in uses:
            key = use_key(use)
            if key not in measures or any(a["key"] == key for a in axes):
                continue
            axes.append(
                {
                    "key": key,
                    "shelf": shelf,
                    "field": target.field,
                    "label": _label(target, fields),
                    "order": order_by(target, key),
                }
            )
    labels: list[dict[str, object]] = []
    for shelf, uses in (("rows", rows), ("columns", columns)):
        for use in uses:
            if any(item["field"] == use.field for item in labels):
                continue
            sort = current.get(use.field)
            labels.append(
                {
                    "key": use_key(use),
                    "shelf": shelf,
                    "field": use.field,
                    "label": _label(use, fields),
                    "order": sort.order if sort is not None and sort.kind == "alphabetic" else None,
                }
            )
    info: dict[str, object] = {"axes": axes, "labels": labels, "measure_names": None}
    for shelf, uses, opposite in (
        ("columns", worksheet.columns, rows),
        ("rows", worksheet.rows, columns),
    ):
        if opposite and any(u.field == MEASURE_NAMES_FIELD for u in uses):
            target = opposite[-1]
            keys = [
                use_key(u) if _is_measure(u, fields) else None for u in worksheet.measure_values
            ]
            info["measure_names"] = {
                "shelf": shelf,
                "field": target.field,
                "label": _label(target, fields),
                "keys": keys,
                "orders": [order_by(target, k) if k is not None else None for k in keys],
            }
            break
    return info


__all__ = ["sort_info", "with_sorts"]
