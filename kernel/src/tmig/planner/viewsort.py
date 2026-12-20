"""檢視者在檢視上改的排序（Tableau 檢視上的排序圖示）：

- 量值的座標軸、Measure Names 的標題：點一下以這個量值由大到小排序對面架上最內層的離散維度，再點一下由小到大，
  第三下清除排序。與 Tableau 從座標軸排序相同，是巢狀排序（外層維度的每個值之內各自排序）。
- 維度成員的標題（例如欄標題「東部」）：以那個成員的資料排序對面架上最內層的離散維度——列是子類別、欄是地區時，
  點「東部」是子類別依東部的量值排序。
- 離散維度的欄位標籤：依字母順序，或從旁邊的選單選檢視上的一個量值來排序（不是巢狀：各窗格的順序相同）。
- 作者在工作表選單取消「顯示排序控制項」（Worksheet.sort_controls 為 False）時沒有這些圖示，檢視狀態帶來的排序
  也不套用。

點的順序、最內層的維度、座標軸是巢狀而欄位標籤不是，依 Tableau 的說明「Sort Data in a Visualization」
（https://help.tableau.com/current/pro/desktop/en-us/sortgroup_sorting_computed_howto.htm ，2026-12-19、12-20 查閱）。
說明沒有寫明的（推定）：從標題排序是不是巢狀（這裡與座標軸相同，是巢狀）、檢視上有好幾個量值時從標題排序用哪一個
（這裡用第一個：欄列架上的先，再來是 Measure Values 與標記卡上的；說明只提到工具列的排序用最左邊的量值）。

排序記在檢視狀態（QueryState.sorts），查詢時套用到工作表上（with_sorts）——不改報表本身。sort_info 列出這張
工作表上可以這樣排序的座標軸、標題與標籤，以及目前的排序，給檢視器放排序圖示。
"""

from __future__ import annotations

from tmig.ir.models import IR, SPECIAL_FIELDS, DataField, FieldUse, Sort, SortScope, Worksheet
from tmig.ir.models import MEASURE_NAMES as MEASURE_NAMES_FIELD
from tmig.planner.state import SortValue, use_key


def _fields(ir: IR, worksheet: Worksheet) -> dict[str, DataField]:
    """這張工作表的資料源的欄位。"""
    source = next((d for d in ir.datasources if d.id == worksheet.datasource), None)
    return {f.id: f for f in (source.fields if source else [])}


def _role(use: FieldUse, fields: dict[str, DataField]) -> str:
    found = fields.get(use.field)
    return found.role if found is not None else ""


def _is_measure(use: FieldUse, fields: dict[str, DataField]) -> bool:
    """可以當排序依據的量值：彙總的欄位或彙總的計算欄位；Table Calculation 與預測的結果不算（Tableau 的
    「依欄位排序」也不能選 Table Calculation）。"""
    if use.field in SPECIAL_FIELDS or use.table_calc is not None or use.forecast is not None:
        return False
    if use.agg is not None:
        return use.agg not in ("attr", "collect")
    return _role(use, fields) == "measure"


def _is_dimension(use: FieldUse, fields: dict[str, DataField]) -> bool:
    """可以排序的維度：架上離散的維度（連續的日期、量值與 Measure Names 不算）。"""
    if use.field in SPECIAL_FIELDS or use.continuous or use.table_calc is not None:
        return False
    return use.agg is None and _role(use, fields) != "measure"


def _measures(worksheet: Worksheet, fields: dict[str, DataField]) -> dict[str, FieldUse]:
    """工作表上的量值：欄位鍵 → 欄位的用法（排序依據只能是其中之一）。順序是欄列架、Measure Values、標記卡。"""
    uses = [*worksheet.rows, *worksheet.columns, *worksheet.measure_values, *worksheet.marks.uses()]
    for pane in worksheet.panes:
        uses += pane.marks.uses()
    return {use_key(u): u for u in uses if _is_measure(u, fields)}


def _label(use: FieldUse, fields: dict[str, DataField]) -> str:
    """欄位的名稱，與 Tableau 膠囊的寫法相同（YEAR(Order Date)、SUM(Sales)）。"""
    from tmig.render.datasource import use_caption

    return use_caption(use, fields)


def _shelves(
    worksheet: Worksheet, fields: dict[str, DataField]
) -> tuple[list[FieldUse], list[FieldUse]]:
    """列架、欄架上可以排序的離散維度（由外層到內層）。"""
    rows = [u for u in worksheet.rows if _is_dimension(u, fields)]
    columns = [u for u in worksheet.columns if _is_dimension(u, fields)]
    return rows, columns


def with_sorts(ir: IR, worksheet: str, sorts: list[SortValue]) -> IR:
    """工作表套用檢視者改的排序：取代同一個維度原本的排序；清除（order 為 None）時這個維度沒有排序。

    worksheet 是套用故事點與切入之後的工作表。維度不在欄、列架上、排序依據不是工作表上的量值，或限定的成員
    不是另一個架上的維度時，這一項不套用（與 Tableau 把欄位移出檢視時排序跟著消失相同）：切入後排序下一層再收合、
    報表改版後舊的分享連結與自訂檢視都會留下這樣的排序，不該讓檢視查不出來。排序依據只會是工作表上已有的量值、
    限定的只是維度成員的值，狀態裡不帶公式。作者關掉排序控制項的工作表不套用任何一項。"""
    sheet = next((w for w in ir.worksheets if w.id == worksheet), None)
    if sheet is None or not sorts or not sheet.sort_controls:
        return ir
    fields = _fields(ir, sheet)
    rows, columns = _shelves(sheet, fields)
    shelf_of = {u.field: "rows" for u in rows} | {u.field: "columns" for u in columns}
    by_key = {use_key(u): u for u in [*rows, *columns]}
    measures = _measures(sheet, fields)
    changed: dict[str, Sort | None] = {}
    for value in sorts:
        if value.field not in shelf_of:
            continue
        if value.order is None:
            changed[value.field] = None
        elif value.by is None:
            changed[value.field] = Sort(field=value.field, kind="alphabetic", order=value.order)
        else:
            by = measures.get(value.by)
            scope = [by_key.get(m.key) for m in value.within]
            # 限定的成員是對面架上的維度（標題在哪個架上，排序的就是另一個架上的維度）
            if by is None or any(
                u is None or shelf_of[u.field] == shelf_of[value.field] for u in scope
            ):
                continue
            changed[value.field] = Sort(
                field=value.field,
                kind="by_field",
                order=value.order,
                by=by,
                nested=value.nested,
                scope=[
                    SortScope(use=u, value=m.value)
                    for u, m in zip(scope, value.within, strict=True)
                    if u is not None
                ],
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

    - enabled：作者有沒有關掉排序控制項；False 時其餘都是空的
    - axes：量值的座標軸——key 是量值的欄位鍵，field、label 是點了之後被排序的維度，order 是目前是否正以
      這個量值排序（限定成員的排序不算）
    - labels：離散維度的欄位標籤——key 是維度的欄位鍵，order 是目前是否依字母順序排序；choices 是選單裡可以選來
      排序的量值，by 是目前（不是巢狀、沒有限定成員地）依哪一個量值排序與方向
    - headers：維度成員的標題——shelf 上的維度（keys，由外層到內層）的標題可以排序對面架上最內層的維度（field、
      label），依 by 這個量值
    - measure_names：Measure Names 的標題在欄或列上時，各個量值的欄位鍵（依 Measure Values 卡上的順序；
      不能當排序依據的是 None）與被排序的維度
    - scoped：目前限定成員的排序（從標題排的），給檢視器標出是哪一個標題
    """
    info: dict[str, object] = {
        "enabled": worksheet.sort_controls,
        "axes": [],
        "labels": [],
        "headers": [],
        "measure_names": None,
        "scoped": [],
    }
    if not worksheet.sort_controls:
        return info
    fields = _fields(ir, worksheet)
    current = {s.field: s for s in worksheet.sorts}
    rows, columns = _shelves(worksheet, fields)
    measures = _measures(worksheet, fields)

    def order_by(target: FieldUse, key: str) -> str | None:
        sort = current.get(target.field)
        if sort is None or sort.kind != "by_field" or sort.by is None or sort.scope:
            return None
        return sort.order if use_key(sort.by) == key else None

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
    info["axes"] = axes
    choices = [{"key": key, "label": _label(use, fields)} for key, use in measures.items()]
    labels: list[dict[str, object]] = []
    for shelf, uses in (("rows", rows), ("columns", columns)):
        for use in uses:
            if any(item["field"] == use.field for item in labels):
                continue
            sort = current.get(use.field)
            by: dict[str, object] | None = None
            if (
                sort is not None
                and sort.kind == "by_field"
                and sort.by is not None
                and not sort.nested
                and not sort.scope
                and use_key(sort.by) in measures
            ):
                by = {"key": use_key(sort.by), "order": sort.order}
            labels.append(
                {
                    "key": use_key(use),
                    "shelf": shelf,
                    "field": use.field,
                    "label": _label(use, fields),
                    "order": sort.order if sort is not None and sort.kind == "alphabetic" else None,
                    "choices": choices,
                    "by": by,
                }
            )
    info["labels"] = labels
    first = next(iter(measures), None)
    headers: list[dict[str, object]] = []
    for shelf, uses, opposite in (("columns", columns, rows), ("rows", rows, columns)):
        if not uses or not opposite or first is None:
            continue
        target = opposite[-1]
        headers.append(
            {
                "shelf": shelf,
                "keys": [use_key(u) for u in uses],
                "field": target.field,
                "label": _label(target, fields),
                "by": first,
                "by_label": _label(measures[first], fields),
            }
        )
    info["headers"] = headers
    info["scoped"] = [
        {
            "field": s.field,
            "by": use_key(s.by),
            "order": s.order,
            "within": [{"key": use_key(m.use), "value": m.value} for m in s.scope],
        }
        for s in worksheet.sorts
        if s.kind == "by_field" and s.by is not None and s.scope
    ]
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
