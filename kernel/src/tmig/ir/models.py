"""IR 的資料模型（v0.3）。

IR 是唯一的報表定義：解析器寫入，其他模組只讀，任何模組都不回頭讀 .twb。
規則見 Spec「IR v0 資料合約」：

- 每個實體帶穩定的 ``id`` 與 ``source_ref``（在 .twb 中的 XPath）
- 欄位一律以 ``id`` 參照；計算欄位同時保存原文 ``formula`` 與語法樹 ``ast``
- dashboard 座標存換算後的像素值
- 無法辨識的元素放進 ``unsupported``，不得默默丟棄；不影響數字、刻意略過的元素放進 ``ignored``
- 欄位異動必須升 ``ir_version``，並重新產生 ``kernel/schema/``；擴充階段內的相容增補（新增選填欄位）
  沿用 0.3，但同樣要重新產生 Schema 與 golden IR

跨實體的參照（欄位、參數、工作表、Table Calculation）由 ``integrity`` 檢查。
"""

from __future__ import annotations

from typing import Annotated, Any, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    model_serializer,
    model_validator,
)

IR_VERSION = "0.3"

Id = Annotated[
    str,
    Field(
        pattern=r"^[a-z][a-z0-9_]{0,63}$",
        description="穩定 id：小寫英數字與底線，以字母開頭，最長 64 字元",
    ),
]
SourceRef = Annotated[str, Field(min_length=1, description="此實體在 .twb 中的 XPath")]
Scalar = StrictBool | StrictInt | StrictFloat | StrictStr | None
"""常值。日期與時間一律以 ISO 8601 字串表示。"""

DataType = Literal["string", "integer", "real", "boolean", "date", "datetime", "spatial"]
"""spatial：空間資料（Shapefile 等空間檔案的 Geometry、MAKEPOINT 等空間函式的結果），以 WKT 文字存放。"""
Role = Literal["dimension", "measure"]
Aggregation = Literal[
    "sum",
    "avg",
    "min",
    "max",
    "count",
    "countd",
    "median",
    "attr",
    "stdev",
    "stdevp",
    "var",
    "varp",
    "pct5",
    "pct10",
    "pct25",
    "pct50",
    "pct75",
    "pct90",
    "pct95",
    "collect",
]
"""pct5…pct95：百分位數（Tableau 彙總選單的 Percentile，以內插計算，同 PERCENTILE 函式）；
collect：空間資料的彙總（COLLECT，合成一個形狀）。"""
PERCENTILES: dict[str, int] = {f"pct{p}": p for p in (5, 10, 25, 50, 75, 90, 95)}
"""百分位數彙總 → 百分位（0–100）。"""
DatePart = Literal["year", "quarter", "month", "week", "weekday", "day", "hour", "minute", "second"]
WeekDay = Literal["sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday"]
CalcLevel = Literal["row", "aggregate", "lod", "table_calc"]
MEASURE_NAMES = "measure_names"
MEASURE_VALUES = "measure_values"
LATITUDE_GENERATED = "latitude_generated"
LONGITUDE_GENERATED = "longitude_generated"
GEOMETRY_GENERATED = "geometry_generated"
GENERATED_FIELDS = frozenset({LATITUDE_GENERATED, LONGITUDE_GENERATED, GEOMETRY_GENERATED})
"""Tableau 依地理角色產生的 Latitude (generated)、Longitude (generated)、Geometry (generated)：
不是資料源的欄位，位置與形狀在查詢之後依檢視中的地理欄位找出（tmig.geo）。"""
SPECIAL_FIELDS = frozenset({MEASURE_NAMES, MEASURE_VALUES, *GENERATED_FIELDS})
"""Measure Names／Values 與產生的地理欄位：不是資料源的欄位，只出現在工作表的欄列架與標記卡。"""
GeoRole = Literal["country", "state", "county", "city", "zip", "latitude", "longitude"]
"""地理角色（Tableau 的 semantic-role）：國家、州／省、郡（美國）、城市、郵遞區號、緯度、經度。"""

FilterStage = Literal[
    "extract", "datasource", "context", "top_n", "dimension", "measure", "table_calc"
]
"""篩選所屬的運算階段，依 Tableau 的運算順序排列。"""


class IRModel(BaseModel):
    """所有 IR 實體的基底：不允許未定義的欄位。"""

    model_config = ConfigDict(extra="forbid")


def _unset(value: object) -> bool:
    """沒有設定（None）的選用欄位不寫進 JSON：golden IR 與舊的 IR 檔不因新欄位而改變。"""
    return value is None


# ---------------------------------------------------------------- 欄位使用


class DateDerivation(IRModel):
    """日期欄位作為維度時的衍生方式。"""

    kind: Literal["part", "trunc"] = Field(
        description="part＝日期部分（如 YEAR 得到 2025），trunc＝截斷到單位（如年-月）"
    )
    unit: DatePart


ForecastResultType = Literal[
    "trend", "precision", "precision_percent", "quality", "upper", "lower", "none"
]
"""預測的量值在膠囊選單「預測結果」中選的結果類型（Tableau 的 Forecast Result）：趨勢（去掉季節成分的估計值）、
精度（預測區間與估計值的距離）、精度 %（精度占估計值的百分比）、品質（0–100）、上層／較低預測區間，
none 為「無」（這個量值不預測）。實際值與預測值是預設（None）。"""


class FieldUse(IRModel):
    """欄列架、標記編碼、篩選、排序與控制項中的一次欄位使用。"""

    field: Id = Field(description="欄位 id")
    agg: Aggregation | None = Field(default=None, description="彙總方式；None 表示不彙總")
    date: DateDerivation | None = Field(default=None, description="日期衍生；只用於日期維度")
    continuous: bool = Field(default=False, description="True＝連續（綠色），False＝離散（藍色）")
    table_calc: Id | None = Field(default=None, description="套用的 Table Calculation id")
    forecast: ForecastResultType | None = Field(
        default=None,
        description="預測的結果類型（工作表有預測時，量值膠囊的「預測結果」）；None 為實際值與預測值",
    )

    @model_validator(mode="after")
    def _agg_or_date(self) -> Self:
        if self.agg is not None and self.date is not None:
            raise ValueError("agg 與 date 不能同時設定")
        if self.forecast is not None and self.date is not None:
            raise ValueError("預測的結果類型只用於量值，不能與 date 同時設定")
        return self

    @model_serializer(mode="wrap")
    def _omit_default_forecast(self, handler: SerializerFunctionWrapHandler) -> Any:
        """forecast 是 None（絕大多數的膠囊）時不寫出：IR 的 JSON、golden IR 與編輯器收送的膠囊都與加上這個
        欄位之前相同（讀取時沒有就是 None）。"""
        data = handler(self)
        if self.forecast is None and isinstance(data, dict):
            data.pop("forecast", None)
        return data


class ParamRef(IRModel):
    """以參數取代常值，例如 Top N 的 N。"""

    parameter: Id


# ---------------------------------------------------------------- 資料源


class GeoAlias(IRModel):
    """「編輯位置」中指定的對應：資料中的值 → 地名。"""

    value: str
    location: str


class MemberAlias(IRModel):
    """別名：維度成員或參數值的顯示名稱（Tableau 的成員別名、參數的「顯示為」）。"""

    value: Scalar = Field(description="原始值；Null 的別名為 null")
    label: str = Field(description="顯示的名稱")


class SetMembers(IRModel):
    """固定成員的集合：列出的成員在集合中（mode 為 exclude 時，列出的以外在集合中）。

    查詢時以解析器產生的布林公式（DataField.calc）計算；成員另外列在這裡，供集合動作改變成員時使用。"""

    kind: Literal["members"]
    mode: Literal["include", "exclude"] = "include"
    members: list[list[Scalar]] = Field(
        default_factory=list, description="每個成員在各層級的值（與 levels 對應）"
    )


class SetTop(IRModel):
    """Top N 集合：依彙總公式排名，取前（或後）N 個成員；mode、values 為排名前先選取的成員。"""

    kind: Literal["top_n"]
    direction: Literal["top", "bottom"]
    count: Annotated[StrictInt, Field(gt=0)] | ParamRef
    by: str = Field(min_length=1, description="排名依據的 Tableau 彙總公式，例如 SUM([Sales])")
    mode: Literal["include", "exclude", "all"] = "all"
    values: list[Scalar] = Field(default_factory=list)


class SetCondition(IRModel):
    """條件集合：彙總條件成立的成員，例如 SUM([Profit]) > 0；mode、values 為先選取的成員。"""

    kind: Literal["condition"]
    condition: str = Field(min_length=1, description="Tableau 彙總公式（布林）")
    mode: Literal["include", "exclude", "all"] = "all"
    values: list[Scalar] = Field(default_factory=list)


class SetCombined(IRModel):
    """合併集合（Tableau 的「建立合併集合」）：同一個維度上兩個集合的聯集、交集或差集。

    查詢時以布林公式（DataField.calc，例如 [A] AND NOT [B]）計算，來源集合的成員改變時跟著改變。"""

    kind: Literal["combined"]
    left: Id
    right: Id
    op: Literal["union", "intersect", "left_only", "right_only"] = Field(
        description="union＝兩個集合的所有成員，intersect＝共同的成員，left_only＝左側集合中不在右側的成員，"
        "right_only＝右側集合中不在左側的成員"
    )


SetRule = Annotated[SetMembers | SetTop | SetCondition | SetCombined, Field(discriminator="kind")]


class FieldSet(IRModel):
    """集合：維度成員（或成員的組合）是否在集合中，值為 TRUE／FALSE（Tableau 顯示為 In／Out）。

    Top N 與條件集合與 Top N、條件篩選相同，以內容篩選後、維度篩選前的資料決定成員；
    固定成員的集合只看成員本身。"""

    levels: list[FieldUse] = Field(min_length=1, description="集合所在的維度")
    rule: SetRule


def set_control_allowed(field_set: FieldSet | None) -> bool:
    """可以放集合控制項的集合：單一維度的固定成員、Top N 與條件集合（控制項改變「一般」分頁的選取，
    Top N 與條件照樣套用）；多個維度的固定成員集合（列出的成員組合可以勾選或取消，mode 要是 include）。"""
    if field_set is None:
        return False
    rule = field_set.rule
    if len(field_set.levels) == 1:
        return rule.kind in ("members", "top_n", "condition")
    return rule.kind == "members" and rule.mode == "include"


class GroupItem(IRModel):
    """群組中的一組：這些來源欄位的成員（Null 也可以是成員）顯示為 name。"""

    name: Scalar
    members: list[Scalar] = Field(min_length=1)


class FieldGroup(IRModel):
    """群組（Tableau 的 categorical-bin）：來源欄位的成員對應到群組的名稱，其餘成員歸入「其他」
    （other）或維持原值（other 為 None）。查詢時以等價的公式（DataField.calc）計算；定義另外記在
    這裡，供編輯器的「編輯群組」使用。"""

    source: Id = Field(description="來源欄位的 id")
    groups: list[GroupItem] = Field(default_factory=list)
    other: Scalar = Field(default=None, description="「其他」的名稱；None 為其餘成員維持原值")


class FieldBin(IRModel):
    """數值分組（Tableau 的 bin）：值為所在區間的下限（從 peg 起每 size 一格）。查詢時以等價的公式
    （DataField.calc）計算；定義另外記在這裡，供編輯器的「編輯數值分組」使用。"""

    source: Id = Field(description="來源欄位的 id")
    size: Annotated[float, Field(gt=0)] | ParamRef
    peg: float = 0


class Calc(IRModel):
    """計算欄位。解析器只填 formula；ast 與 level 由公式引擎（B2）補上。"""

    formula: str = Field(min_length=1, description="公式原文")
    ast: dict[str, Any] | None = Field(default=None, description="語法樹，格式由公式引擎定義")
    level: CalcLevel | None = Field(
        default=None, description="計算層級，決定在運算順序的哪一步執行"
    )


class DataField(IRModel):
    """資料源中的一個欄位，可以是原始欄位或計算欄位。"""

    id: Id
    name: str = Field(min_length=1, description="Tableau 內部名稱，例如 [Calculation_123]")
    caption: str = Field(min_length=1, description="顯示名稱")
    role: Role
    datatype: DataType
    default_agg: Aggregation | None = None
    format: str | None = Field(default=None, description="Tableau 數字或日期格式字串原文")
    hidden: bool = False
    column: str | None = Field(default=None, description="萃取資料表中的實體欄位；計算欄位為 None")
    table: str | None = Field(
        default=None,
        description="Live 連線時欄位所屬的資料表（關聯樹中資料表的名稱）；萃取只有一張表，為 None；"
        "Relationship 模型中為所屬的邏輯資料表（object id）",
    )
    physical_table: str | None = Field(
        default=None,
        description="Relationship 模型中，邏輯資料表內含 join（實體層）時欄位所屬的實體資料表"
        "（join 樹中資料表的名稱）；其他情形為 None",
    )
    calc: Calc | None = None
    set: FieldSet | None = Field(
        default=None,
        description="集合（布林）：固定成員的集合同時有 calc（成員的公式），"
        "Top N 與條件集合沒有 calc，查詢時另外計算成員",
    )
    aliases: list[MemberAlias] = Field(
        default_factory=list,
        description="成員別名：只改變維度成員的顯示（標題、標籤、篩選控制項），"
        "篩選、排序與計算仍用原始值",
    )
    geo_role: GeoRole | None = Field(
        default=None,
        description="地理角色：放到檢視中時以 Latitude／Longitude (generated) 畫成地圖",
    )
    geo_aliases: list[GeoAlias] = Field(
        default_factory=list,
        description="「編輯位置」中指定的對應（比對不到或比對錯誤的值 → 地名）",
    )
    group: FieldGroup | None = Field(
        default=None, description="群組的定義（查詢時以 calc 的等價公式計算）"
    )
    bin: FieldBin | None = Field(
        default=None, description="數值分組的定義（查詢時以 calc 的等價公式計算）"
    )
    comment: str | None = Field(
        default=None, description="註解（Tableau 的「預設屬性＞註解」）：資料窗格的提示"
    )
    fiscal_year_start: int | None = Field(
        default=None,
        ge=1,
        le=12,
        description="日期欄位自訂的會計年度起始月（預設屬性）；None 沿用資料源的設定",
    )
    combined: list[Id] | None = Field(
        default=None,
        description="合併欄位（Combined Field）的組成欄位：值為各欄位的值以「, 」連接（calc）",
    )
    relationship_calc: bool = Field(
        default=False,
        description="關聯計算（Tableau 2020.2 起關聯條件的一邊可以是公式）：只用在 Relationship 模型的"
        "關聯條件，table 為所屬的邏輯資料表，公式只能用到這張資料表的欄位；資料窗格不顯示",
    )
    ad_hoc: bool = Field(
        default=False,
        description="臨時計算（直接在架上輸入的公式）：只存在用到它的工作表，資料窗格不顯示；"
        "caption 為公式的原文",
    )
    default_color: ColorPalette | None = Field(
        default=None,
        description="預設屬性＞色彩：這個欄位放到色彩上、工作表沒有另外設定時的色彩設定",
    )
    default_shapes: list[ShapeAssignment] = Field(
        default_factory=list,
        description="預設屬性＞形狀：這個欄位放到形狀上、工作表沒有另外設定時各成員的形狀",
    )
    default_sort: FieldSort | None = Field(
        default=None,
        description="預設屬性＞排序：這個維度在工作表上沒有另外排序時的順序",
    )
    total_using: Literal["sum", "avg", "min", "max"] | None = Field(
        default=None,
        description="預設屬性＞總計使用：這個量值的總計與小計沒有另外設定時的計算方式（VisualTotal）；"
        "None 為自動（在較粗的詳細程度重新彙總）",
    )
    source_ref: SourceRef

    @model_validator(mode="after")
    def _column_or_calc(self) -> Self:
        # 固定成員與合併的集合以公式（calc）計算；Top N 與條件集合查詢時才算出成員
        computed = self.set is not None and self.set.rule.kind in ("top_n", "condition")
        if sum(x for x in (self.column is not None, self.calc is not None, computed)) != 1:
            raise ValueError(
                "欄位必須剛好有 column（一般欄位）、calc（計算欄位）或 Top N、條件集合其中之一"
            )
        if self.set is not None and self.datatype != "boolean":
            raise ValueError("集合的型別必須是 boolean")
        if (self.group is not None or self.bin is not None) and self.calc is None:
            raise ValueError("群組與數值分組必須有等價的公式（calc）")
        if self.group is not None and self.bin is not None:
            raise ValueError("欄位不能同時是群組與數值分組")
        return self


Dialect = Literal[
    "oracle",
    "databricks",
    "spark",
    "postgres",
    "redshift",
    "tsql",
    "mysql",
    "snowflake",
    "trino",
    "athena",
    "bigquery",
    "teradata",
    "hive",
    "impala",
    "db2",
    "hana",
    "duckdb",
]
"""SQL 方言（SQLGlot 的方言名稱）。"""


class TableRelation(IRModel):
    """來源資料庫中的一張資料表；name 是它在關聯樹中的名稱（欄位以它區分所屬的資料表）。"""

    kind: Literal["table"]
    name: str = Field(min_length=1)
    table: list[str] = Field(min_length=1, description="限定名稱的各段，例如 [HR, EMPLOYEES]")


class SqlRelation(IRModel):
    """自訂 SQL：以來源資料庫的方言寫成，原文照送。"""

    kind: Literal["sql"]
    name: str = Field(min_length=1)
    sql: str = Field(min_length=1)


class JoinTerm(IRModel):
    """join 條件的一邊：資料表的實體欄位、常值（例如 1 = [T].[dummy] 這種全部配對的寫法），或 join 計算
    （Tableau 的公式，以 [資料表].[欄位] 參照實體欄位）。"""

    table: str | None = Field(default=None, description="資料表名稱；常值時為 None")
    column: str | None = None
    literal: Scalar = None
    formula: str | None = Field(
        default=None, description='join 計算的公式，例如 IF [Begin].[Type] = "begin" THEN 1 END'
    )

    @model_validator(mode="after")
    def _check(self) -> Self:
        if (self.table is None) != (self.column is None):
            raise ValueError("欄位必須同時有 table 與 column")
        given = [self.table is not None, self.literal is not None, self.formula is not None]
        if sum(given) > 1:
            raise ValueError("欄位、常值與 join 計算只能擇一")
        return self


class JoinCondition(IRModel):
    """join 條件：左右兩邊以 op 比較；intersects 是空間 join（兩邊的形狀在空間上相交，Tableau 2018.2 起）。"""

    left: JoinTerm
    op: Literal["=", "!=", "<", "<=", ">", ">=", "intersects"] = "="
    right: JoinTerm


class JoinRelation(IRModel):
    kind: Literal["join"]
    join: Literal["inner", "left", "right", "full"]
    left: Relation
    right: Relation
    on: list[JoinCondition] = Field(min_length=1, description="以 AND 連接")


class PivotColumn(IRModel):
    column: str = Field(min_length=1, description="來源資料表中被樞紐的欄位")
    label: str = Field(description="樞紐後名稱欄的值（Tableau 的 Pivot Field Names）")


class PivotRelation(IRModel):
    """資料源的樞紐（Tableau 的 Pivot，欄轉成列）：來源的每一列對每個樞紐的欄位各成一列，names 欄是欄位的
    名稱、values 欄是它的值（Null 也保留）；其他的欄位照樣帶著。來源的欄位（parent-name 是來源資料表）與
    樞紐產生的兩欄（parent-name 是樞紐）都從樞紐的子查詢取得。"""

    kind: Literal["pivot"]
    name: str = Field(min_length=1, description="樞紐在關聯樹中的名稱（例如 Pivot）")
    source: Annotated[TableRelation | SqlRelation, Field(discriminator="kind")] = Field(
        description="被樞紐的資料表或自訂 SQL"
    )
    names: str = Field(min_length=1, description="名稱欄（預設 Pivot Field Names）")
    values: str = Field(min_length=1, description="值欄（預設 Pivot Field Values）")
    datatype: DataType = Field(description="值欄的型別")
    columns: list[PivotColumn] = Field(min_length=1)


class UnionColumn(IRModel):
    name: str = Field(min_length=1)
    datatype: DataType


class UnionPart(IRModel):
    """聯集中的一張資料表。"""

    relation: Annotated[TableRelation | SqlRelation, Field(discriminator="kind")]
    columns: list[UnionColumn] | None = Field(
        default=None,
        description="這張資料表的欄位（檔案記下的欄名與型別）；沒有記下時為 None，視為有聯集的所有欄位",
    )
    sheet: str | None = Field(default=None, description="Excel 的工作表名稱（Sheet 欄的值）")
    path: str | None = Field(default=None, description="檔案的路徑（Path 欄的值）")


class UnionWildcard(IRModel):
    """萬用字元聯集（Tableau 的 Wildcard union，<relation type='batch-union'>）的搜尋條件：parts 是依它找到的
    檔案與工作表（報表封裝或建立時的快照）。"""

    files: str = Field(
        min_length=1, description="檔名的模式（* 為任意字元，不分大小寫），例如 Superstore - *.xlsx"
    )
    sheets: str | None = Field(default=None, description="Excel 工作表名稱的模式；None 為全部")
    recursive: bool = Field(default=False, description="含子資料夾")


class UnionRelation(IRModel):
    """聯集（Tableau 的 union）：資料表上下相接，欄位依名稱對應（沒有這一欄的資料表為 Null）。
    另有來源的欄位：Table Name（資料表的名稱）、Sheet（Excel 的工作表）與 Path（檔案的路徑）。
    聯集的欄位（parent-name 是聯集）依資料源中用到的欄位決定。"""

    kind: Literal["union"]
    name: str = Field(min_length=1)
    parts: list[UnionPart] = Field(min_length=1)
    wildcard: UnionWildcard | None = Field(
        default=None, description="萬用字元聯集的搜尋條件；一般的聯集為 None"
    )


class ProjectColumn(IRModel):
    name: str = Field(min_length=1, description="新欄位的名稱")
    formula: str = Field(
        min_length=1,
        description="新欄位的公式（Tableau 的公式，以 [資料表].[欄位] 參照來源的欄位）",
    )


class ProjectRelation(IRModel):
    """在來源上加上計算的欄位（Tableau 的 project，例如聯集中「合併不相符的欄位」）：來源的欄位照樣帶著，
    新欄位的 parent-name 是 project 的名稱。"""

    kind: Literal["project"]
    name: str = Field(default="Project", min_length=1)
    source: Relation
    columns: list[ProjectColumn] = Field(min_length=1)


Relation = Annotated[
    TableRelation | SqlRelation | JoinRelation | PivotRelation | UnionRelation | ProjectRelation,
    Field(discriminator="kind"),
]
JoinRelation.model_rebuild()
PivotRelation.model_rebuild()
UnionPart.model_rebuild()
ProjectRelation.model_rebuild()


class LogicalTable(IRModel):
    """Relationship 模型的邏輯資料表（object-graph 的 object）。"""

    id: str = Field(
        min_length=1, description="Tableau 的 object id，欄位的 table 以它表示所屬的邏輯資料表"
    )
    caption: str = Field(min_length=1)
    relation: Relation = Field(description="實體的資料表、自訂 SQL 或 join 樹")


class RelationshipCondition(IRModel):
    """關聯條件：兩張邏輯資料表的欄位（欄位 id）以 op 比較。"""

    left: str = Field(min_length=1, description="left 資料表的欄位 id")
    op: Literal["=", "!=", "<", "<=", ">", ">="] = "="
    right: str = Field(min_length=1, description="right 資料表的欄位 id")


class Relationship(IRModel):
    """兩張邏輯資料表之間的關聯。效能選項（基數與參考完整性）只是記下來的設定：查詢一律以最保守的方式
    計算（多對多、部分記錄相符——量值在自己的資料表彙總、不相符的列保留），設定與資料相符時數字與
    Tableau 相同。"""

    left: str = Field(min_length=1, description="邏輯資料表 id")
    right: str = Field(min_length=1, description="邏輯資料表 id")
    on: list[RelationshipCondition] = Field(min_length=1, description="以 AND 連接")
    left_unique: bool = Field(
        default=False,
        description="效能選項的基數：左邊的資料表是「一」（關聯欄位的值不重複）；預設是「多」",
    )
    right_unique: bool = Field(default=False, description="右邊的資料表是「一」")
    left_complete: bool = Field(
        default=False,
        description="效能選項的參考完整性：左邊的資料表「所有記錄相符」；預設是「部分記錄相符」",
    )
    right_complete: bool = Field(default=False, description="右邊的資料表「所有記錄相符」")


class ModelRelation(IRModel):
    """Relationship 模型（Tableau 2020.2 以後的資料模型）：多張邏輯資料表以關聯連成一棵樹。

    查詢時只取檢視用到的資料表；量值在自己的資料表彙總，不因其他資料表的一對多而重複計算。
    """

    kind: Literal["model"]
    name: str = Field(default="model", min_length=1)
    tables: list[LogicalTable] = Field(min_length=2)
    relationships: list[Relationship] = Field(min_length=1)


TopRelation = Annotated[
    TableRelation
    | SqlRelation
    | JoinRelation
    | PivotRelation
    | UnionRelation
    | ProjectRelation
    | ModelRelation,
    Field(discriminator="kind"),
]


class LiveConnection(IRModel):
    """資料在來源資料庫（Live 連線，或萃取的來源）。只記連線資訊，不含帳號、密碼或權杖：
    憑證由部署環境依 connection_id 提供。"""

    kind: Literal["live"]
    connection_id: str = Field(
        pattern=r"^[a-z0-9_]+$", description="連線代號：部署環境以它找對應的憑證"
    )
    dbclass: str = Field(min_length=1, description="Tableau 的連線類型，例如 oracle、databricks")
    dialect: Dialect | None = Field(default=None, description="None＝尚不支援的連線類型")
    server: str | None = None
    port: int | None = None
    database: str | None = Field(
        default=None, description="資料庫；Oracle 為服務名稱，Databricks 為 catalog"
    )
    schema_name: str | None = Field(default=None, description="預設的結構描述")
    http_path: str | None = Field(default=None, description="Databricks 的 SQL warehouse 路徑")
    authentication: str | None = Field(default=None, description="Tableau 記錄的驗證方式")
    initial_sql: str | None = Field(
        default=None,
        max_length=100_000,
        description="Initial SQL（Tableau 連線的 one-time-sql）：連上資料庫時執行一次的 SQL，原樣送給資料庫；"
        "可以用 [TableauServerUser]、[TableauServerUserFull]、[TableauApp]、[TableauVersion]、"
        "[WorkbookName] 與 <ServerOnly>…</ServerOnly>（見 tmig.data.initial_sql）",
    )
    relation: TopRelation | None = Field(
        default=None, description="資料表、自訂 SQL、join 樹或 Relationship 模型"
    )


class SourceColumn(IRModel):
    """萃取中的一欄在來源的位置（萃取 metadata-record 的 family 與 remote-alias）。"""

    field: Id = Field(description="欄位 id；萃取中的欄名為該欄位的 column")
    relation: str | None = Field(
        default=None, description="來源關聯樹中的資料表（relation 的 name）；單一資料表時可省略"
    )
    column: str = Field(min_length=1, description="來源的欄名")


class ExtractRefresh(IRModel):
    """萃取層從來源資料庫重建萃取時需要的資訊（N7）；來源連線見 ExtractConnection.source。"""

    columns: list[SourceColumn] = Field(min_length=1)
    increment: Id | None = Field(
        default=None,
        description="增量更新的欄位（Tableau 的 increment-key）；None 表示只能完整更新",
    )
    row_limit: int | None = Field(
        default=None, description="萃取只取前 N 筆或抽樣（extract count）；None 表示全部"
    )
    top_rows: int | None = Field(
        default=None,
        gt=0,
        description="編輯器設定的「只取前 N 筆」：更新萃取時每張資料表只取來源的前 N 列（LIMIT）；"
        "從 Tableau 開啟的萃取是 row_limit（當時取到哪些列無法重現，不能更新）",
    )
    aggregate: bool = Field(
        default=False,
        description="彙總可見維度的資料（萃取設定的「彙總可見維度的資料」）：更新時依沒有隱藏的維度分組，"
        "預設彙總是總和、最小值、最大值的量值先彙總；隱藏的欄位在萃取中是 Null",
    )


class ExtractConnection(IRModel):
    """資料位於 .twbx 內的 .hyper 檔（嵌入式 Extract）。"""

    kind: Literal["extract"]
    hyper_file: str = Field(min_length=1, description=".twbx 內的路徑，一律用 /")
    table: str = Field(min_length=1, description="資料表，例如 Extract.Extract")
    model: ModelRelation | None = Field(
        default=None,
        description="Relationship 模型的萃取：每張邏輯資料表一張資料表（table 為第一張）",
    )
    source: LiveConnection | None = Field(
        default=None, description="萃取的來源資料庫（萃取層定時更新時使用）"
    )
    refresh: ExtractRefresh | None = Field(
        default=None, description="萃取各欄在來源的位置與更新方式；來源無法解析時為 None"
    )


FILE_SCHEMA = "Files"
"""檔案型資料源匯入 DuckDB 後的結構描述：每張資料表為 Files.<資料表名稱>。"""


class FileColumn(IRModel):
    """檔案中的一欄：Tableau 讀取時給的欄名與型別（依欄的順序）。"""

    name: str = Field(min_length=1)
    datatype: DataType


class FileTable(IRModel):
    """檔案型資料源中的一張資料表：Excel 的工作表、文字檔（CSV 等）、空間檔案（Shapefile、GeoJSON、
    KML、TopoJSON），或 .hyper 檔中的資料表（直接以 .hyper 為來源、有 join 或多個 .hyper 檔時；
    只有一張資料表時與萃取相同）。

    跨資料庫的 join（Tableau 的 cross-database join，資料源有多個連線）：資料庫的資料表或自訂 SQL 也是
    一張 FileTable（format 為 live，connection 為它的連線，table 為限定名稱或 sql 為自訂 SQL），查詢時從
    資料庫取回、與檔案的資料表在本機合併（tmig.data.federated）。"""

    name: str = Field(min_length=1, description="關聯樹中的資料表名稱（relation 的 name）")
    format: Literal["excel", "text", "hyper", "spatial", "live"]
    path: str = Field(
        min_length=1,
        description=".twbx 內的路徑，一律用 /；資料庫的資料表為 live:<連線代號>",
    )
    connection: LiveConnection | None = Field(
        default=None,
        description="跨資料庫的 join：資料庫的資料表所在的連線（沒有 relation；憑證依 connection_id）",
    )
    sql: str | None = Field(
        default=None, description="跨資料庫的 join：資料庫的自訂 SQL（以該資料庫的方言寫成）"
    )
    layer: str | None = Field(
        default=None,
        description="空間檔案的圖層：壓縮檔中的 Shapefile、TopoJSON 的物件（Tableau 的資料表名稱）",
    )
    sheet: str | None = Field(default=None, description="Excel 的工作表（或具名範圍）")
    table: list[str] | None = Field(
        default=None,
        description=".hyper 檔中的資料表（結構描述、資料表），例如 [public, Art]；資料庫的資料表的限定名稱",
    )
    cells: str | None = Field(
        default=None, description="Excel 的資料範圍，例如 A1:U10195；None 表示整張工作表"
    )
    header: bool = Field(default=True, description="第一列是欄名")
    interpreted: bool = Field(
        default=False,
        description="資料解譯器（Data Interpreter）：範圍中依記下的欄名找標題列（空白的欄名為 F<第幾欄>），"
        "標題列之前的列（標題、說明）與之後空白的列不算",
    )
    separator: str = Field(default=",", min_length=1, description="文字檔的分隔字元")
    charset: str = Field(default="UTF-8", min_length=1, description="文字檔的字元集")
    locale: str | None = Field(default=None, description="文字檔的地區設定（數字與日期的寫法）")
    columns: list[FileColumn] = Field(min_length=1)


class FileConnection(IRModel):
    """資料在 .twbx 內的檔案（Excel、文字檔、空間檔案、.hyper）且沒有萃取：匯入時依 Tableau 讀到的欄位
    型別讀進 DuckDB（每張資料表一張 Files.<name>；.hyper 依它本身的型別），之後與萃取相同在本機查詢。檔案的
    內容是報表封裝時的快照（與 Tableau Server 上的 .twbx 相同）。"""

    kind: Literal["file"]
    tables: list[FileTable] = Field(min_length=1)
    relation: TopRelation = Field(
        description="資料表（table 為 [Files, name]）、join 樹或 Relationship 模型"
    )


Connection = Annotated[
    ExtractConnection | LiveConnection | FileConnection, Field(discriminator="kind")
]


LIVE_PATH_PREFIX = "live:"
"""跨資料庫的 join 中資料庫的資料表在 FileTable.path 的寫法：live:<連線代號>。"""


def remote_tables(
    connection: ExtractConnection | LiveConnection | FileConnection,
) -> list[FileTable]:
    """跨資料庫的 join：檔案型資料源中資料庫的資料表與自訂 SQL（查詢時從資料庫取回）。"""
    if not isinstance(connection, FileConnection):
        return []
    return [t for t in connection.tables if t.format == "live"]


def local_tables(connection: FileConnection) -> list[FileTable]:
    """檔案型資料源中的檔案（匯入 DuckDB 的資料表）。"""
    return [t for t in connection.tables if t.format != "live"]


def is_federated(connection: ExtractConnection | LiveConnection | FileConnection) -> bool:
    """跨資料庫的 join：檔案型資料源中有資料庫的資料表。"""
    return bool(remote_tables(connection))


def source_connections(
    connection: ExtractConnection | LiveConnection | FileConnection,
) -> list[LiveConnection]:
    """查詢時要連的資料庫：Live 連線本身，或跨資料庫的 join 中各資料庫（依連線代號只列一次）。"""
    if isinstance(connection, LiveConnection):
        return [connection]
    found: dict[str, LiveConnection] = {}
    for table in remote_tables(connection):
        if table.connection is not None:
            found.setdefault(table.connection.connection_id, table.connection)
    return list(found.values())


def has_local_data(connection: ExtractConnection | LiveConnection | FileConnection) -> bool:
    """資料在 .twbx 內（萃取或檔案）：匯入 DuckDB 後在本機查詢。跨資料庫的 join 只有資料庫的資料表時
    不需要匯入。"""
    if isinstance(connection, FileConnection):
        return bool(local_tables(connection))
    return isinstance(connection, ExtractConnection)


class DatasourceSettings(IRModel):
    week_start: WeekDay = Field(description="週起始日，影響週數與 DATETRUNC('week')")
    fiscal_year_start: int = Field(
        default=1,
        ge=1,
        le=12,
        description="會計年度的起始月（1 為一月，即日曆年）：檢視中日期的年、季、週數與年、季的截斷依會計"
        "年度計算，會計年度以結束的年份命名（四月起算時 2004 年 6 月屬於 FY 2005）",
    )


# ---------------------------------------------------------------- 篩選


class MemberRange(IRModel):
    """連續的一段成員（含頭尾）：在篩選清單中連續勾選時，Tableau 記成從 start 到 end。"""

    start: Scalar
    end: Scalar


class CategoricalFilter(IRModel):
    """以值清單篩選。mode 為 all 時不過濾。"""

    kind: Literal["categorical"]
    id: Id
    field: FieldUse
    stage: FilterStage
    mode: Literal["include", "exclude", "all"]
    values: list[Scalar] = Field(default_factory=list)
    ranges: list[MemberRange] = Field(
        default_factory=list,
        description="另外列出的連續成員（與 values 一起只保留或排除），依值的大小比較",
    )
    group: str | None = Field(
        default=None,
        description="篩選群組：同一群組的篩選一起變更（Tableau 的「套用到選取的工作表」與全域篩選）",
    )
    latest: bool = Field(
        default=False,
        description="開啟報表時篩選到最新的值（<preset type='last-values'>）：開啟時以欄位目前的最大值"
        "取代存檔時的選取（tmig.planner.dynamic）",
    )
    source_ref: SourceRef

    @model_validator(mode="after")
    def _check(self) -> Self:
        # measure、table_calc：以離散的彙總計算欄位篩選（每個標記的值是否在清單中）
        if self.stage == "top_n":
            raise ValueError(f"categorical 篩選不能屬於 {self.stage} 階段")
        if self.mode == "all" and (self.values or self.ranges):
            raise ValueError("mode 為 all 時 values、ranges 必須為空")
        return self


class RangeFilter(IRModel):
    """以範圍篩選；min、max 為 None 表示該側不設限。"""

    kind: Literal["range"]
    id: Id
    field: FieldUse
    stage: FilterStage
    min: Scalar = None
    max: Scalar = None
    include_null: bool = False
    only_null: bool = Field(
        default=False,
        description="只保留 Null 值（篩選對話框「特殊值」分頁的「Null 值」）；min、max 必須是 None",
    )
    group: str | None = Field(
        default=None,
        description="篩選群組：同一群組的篩選一起變更（Tableau 的「套用到選取的工作表」與全域篩選）",
    )
    source_ref: SourceRef

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.stage == "top_n":
            raise ValueError("range 篩選不能屬於 top_n 階段")
        if self.only_null and (self.min is not None or self.max is not None):
            raise ValueError("只保留 Null 值的篩選不能有範圍")
        return self


class TopNFilter(IRModel):
    """依某個彙總運算式取前 N 或後 N；mode、values 為排名前先選取的成員（篩選對話框的「一般」頁）。"""

    kind: Literal["top_n"]
    id: Id
    field: FieldUse = Field(description="被篩選的維度")
    stage: FilterStage
    direction: Literal["top", "bottom"]
    count: Annotated[StrictInt, Field(gt=0)] | ParamRef
    by: str = Field(min_length=1, description="排名依據的 Tableau 彙總公式，例如 SUM([Sales])")
    mode: Literal["include", "exclude", "all"] = "all"
    values: list[Scalar] = Field(default_factory=list)
    group: str | None = Field(
        default=None,
        description="篩選群組：同一群組的篩選一起變更（Tableau 的「套用到選取的工作表」與全域篩選）",
    )
    source_ref: SourceRef

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.stage not in ("context", "top_n"):
            raise ValueError(f"top_n 篩選不能屬於 {self.stage} 階段")
        return self


class ConditionFilter(IRModel):
    """依條件篩選維度的成員（篩選對話框的「萬用字元」與「條件」頁）。

    condition 為 Tableau 公式：列層級公式逐列判斷（萬用字元，例如 CONTAINS([Region], "a")）；
    彙總公式在該維度的層級計算（例如 SUM([Sales]) > 100），與 Top N 一樣以內容篩選後、
    其他維度篩選前的資料計算。mode、values 為先選取的成員。
    """

    kind: Literal["condition"]
    id: Id
    field: FieldUse = Field(description="被篩選的維度")
    stage: FilterStage
    condition: str = Field(min_length=1, description="條件的 Tableau 公式")
    mode: Literal["include", "exclude", "all"] = "all"
    values: list[Scalar] = Field(default_factory=list)
    group: str | None = Field(default=None, description="篩選群組（見 CategoricalFilter.group）")
    source_ref: SourceRef

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.stage not in ("extract", "datasource", "context", "dimension"):
            raise ValueError(f"condition 篩選不能屬於 {self.stage} 階段")
        if self.mode == "all" and self.values:
            raise ValueError("mode 為 all 時 values 必須為空")
        return self


RelativePeriod = Literal["year", "quarter", "month", "week", "day"]


class RelativeDateFilter(IRModel):
    """相對日期：基準日所在期間往前（負數）或往後的 first 到 last 個期間，例如最近 3 個月為 -2 到 0。

    基準日為 anchor；沒有 anchor 時為查詢時的今天（計算比對時為抓取預期結果的日期）。
    """

    kind: Literal["relative_date"]
    id: Id
    field: FieldUse
    stage: FilterStage
    period: RelativePeriod
    first: StrictInt
    last: StrictInt
    include_future: bool = Field(default=True, description="false 時只保留到基準日（含）")
    include_null: bool = False
    anchor: str | None = Field(default=None, description="固定的基準日（ISO 日期）")
    group: str | None = Field(default=None, description="篩選群組（見 CategoricalFilter.group）")
    source_ref: SourceRef

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.stage not in ("extract", "datasource", "context", "dimension"):
            raise ValueError(f"relative_date 篩選不能屬於 {self.stage} 階段")
        if self.first > self.last:
            raise ValueError("first 不能大於 last")
        return self


class TupleFilter(IRModel):
    """依多個欄位的值組合篩選：篩選動作在目標工作表上的篩選、排除（Exclude）與只保留（Keep Only）。

    mode 為 all 時不過濾；include 而 tuples 為空表示全部排除（篩選動作清除時「排除所有值」）。
    """

    kind: Literal["tuple"]
    id: Id
    fields: list[FieldUse] = Field(min_length=1)
    stage: FilterStage
    mode: Literal["include", "exclude", "all"]
    tuples: list[list[Scalar]] = Field(default_factory=list)
    action: Id | None = Field(
        default=None, description="篩選動作的 id：選取來源工作表的標記時，以選取的值取代 tuples"
    )
    source_fields: list[Id] | None = Field(
        default=None,
        description="跨資料源的篩選動作：fields 各欄位在來源工作表的資料源中對應的欄位 id（依序）；"
        "None 表示來源與目標是同一個資料源",
    )
    group: str | None = Field(default=None, description="篩選群組（見 CategoricalFilter.group）")
    tooltip: bool = Field(
        default=False,
        description="工具提示中的工作表（Viz in Tooltip）自動產生的篩選：直接檢視時依存檔的狀態；"
        "在來源工作表的工具提示中改以滑過的標記篩選",
    )
    source_ref: SourceRef

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.stage not in ("context", "dimension"):
            raise ValueError(f"tuple 篩選不能屬於 {self.stage} 階段")
        if self.source_fields is not None and len(self.source_fields) != len(self.fields):
            raise ValueError("source_fields 的長度必須與 fields 相同")
        if self.mode == "all" and self.tuples:
            raise ValueError("mode 為 all 時 tuples 必須為空")
        if any(len(t) != len(self.fields) for t in self.tuples):
            raise ValueError("每個 tuple 的長度必須與 fields 相同")
        return self


Filter = Annotated[
    CategoricalFilter
    | RangeFilter
    | TopNFilter
    | TupleFilter
    | ConditionFilter
    | RelativeDateFilter,
    Field(discriminator="kind"),
]
FieldFilter = CategoricalFilter | RangeFilter | TopNFilter | ConditionFilter | RelativeDateFilter
"""單一欄位的篩選（TupleFilter 以外）。"""


class PublishedSource(IRModel):
    """Published Data Source：定義已由 .tdsx 併入報表（N8），原本在 Tableau Server 上。"""

    content_url: str = Field(min_length=1, description="資料源在 Tableau Server 上的網址名稱")
    site: str | None = None
    revision: str | None = None


class Hierarchy(IRModel):
    """階層（Tableau 的 drill-path）：由上到下的維度；檢視上可以向下切入到下一層、向上收合。"""

    name: str = Field(min_length=1)
    fields: list[Id] = Field(min_length=1, description="由上到下的欄位 id")


class FieldFolder(IRModel):
    """資料窗格的資料夾（Tableau 的「資料夾」）：只影響資料窗格中欄位的分組，不影響查詢。"""

    name: str = Field(min_length=1)
    fields: list[Id] = Field(
        default_factory=list, description="資料夾中的欄位 id（依資料窗格中的順序）"
    )
    role: Literal["dimension", "measure"] | None = Field(
        default=None,
        description="2020.2 以前的資料夾分在維度或量值之下（<folder role='dimensions'>）；"
        "None 為不分（2020.2 起的 <folders-common>）",
    )


class GeoSettings(IRModel):
    """資料源的地理設定（Tableau 的「編輯位置」，.twb 資料源的 semantic-values）：檢視中沒有國家、州時
    比對的範圍。"""

    country: str | None = Field(default=None, description="預設的國家（地名）")
    state: str | None = Field(default=None, description="預設的州、省（地名）")


class ImageCondition(IRModel):
    """背景圖片的條件（背景圖片對話框「選項」的「只在下列條件成立時顯示圖片」）：檢視中這個欄位有這個值。"""

    field: FieldUse = Field(description="條件的欄位（維度）")
    value: Scalar


class BackgroundImage(IRModel):
    """背景圖片（地圖＞背景圖片）：畫在標記之下的圖片，左右、上下的邊對應 X、Y 欄位的值。工作表的欄架上有
    X 欄位、列架上有 Y 欄位（連續）時顯示，工作表可以停用（Worksheet.background_images_off）。"""

    id: Id
    name: str = Field(min_length=1, description="圖片的名稱（對話框中的名稱）")
    image: str = Field(
        min_length=1, description="圖片檔在報表中的路徑（.twbx 內的 Image/…，或報表套件的 files/）"
    )
    x: Id = Field(description="對應到圖片左右的欄位")
    left: float
    right: float
    y: Id = Field(description="對應到圖片上下的欄位")
    top: float
    bottom: float
    washout: float = Field(default=0, ge=0, le=1, description="淡化：0 為原色，1 為全白")
    lock_aspect: bool = Field(
        default=True, description="鎖定外觀比例：圖片保持原本的寬高比（在對應的範圍內置中）"
    )
    show_entire: bool = Field(
        default=False, description="一律顯示整張圖片：座標軸的自動範圍包含整張圖片"
    )
    conditions: list[ImageCondition] = Field(
        default_factory=list, description="都成立時才顯示；空的表示一律顯示"
    )
    source_ref: SourceRef


class Datasource(IRModel):
    id: Id
    name: str = Field(min_length=1, description="Tableau 內部名稱")
    caption: str = Field(min_length=1)
    connection: Connection
    settings: DatasourceSettings
    fields: list[DataField] = Field(min_length=1)
    filters: list[Filter] = Field(default_factory=list, description="萃取篩選與資料源篩選")
    hierarchies: list[Hierarchy] = Field(
        default_factory=list, description="階層；每個欄位最多屬於一個階層"
    )
    folders: list[FieldFolder] = Field(
        default_factory=list, description="資料窗格的資料夾；每個欄位最多在一個資料夾中"
    )
    published: PublishedSource | None = Field(
        default=None, description="來自 Published Data Source（已併入）；嵌入報表的資料源為 None"
    )
    geo: GeoSettings | None = Field(default=None, description="地理設定（編輯位置）")
    background_images: list[BackgroundImage] = Field(
        default_factory=list, description="背景圖片（地圖＞背景圖片）"
    )
    source_ref: SourceRef

    @model_validator(mode="after")
    def _check(self) -> Self:
        for flt in self.filters:
            if flt.stage not in ("extract", "datasource"):
                raise ValueError(f"資料源上的篩選 {flt.id} 只能屬於 extract 或 datasource 階段")
        known = {f.id for f in self.fields}
        seen: set[str] = set()
        names: set[str] = set()
        for hierarchy in self.hierarchies:
            if hierarchy.name in names:
                raise ValueError(f"階層「{hierarchy.name}」重複")
            names.add(hierarchy.name)
            for field_id in hierarchy.fields:
                if field_id not in known:
                    raise ValueError(f"階層「{hierarchy.name}」的欄位 {field_id} 不在資料源中")
                if field_id in seen:
                    raise ValueError(f"欄位 {field_id} 屬於兩個階層")
                seen.add(field_id)
        folders: set[tuple[str, str | None]] = set()
        foldered: set[str] = set()
        for folder in self.folders:
            # 同名的資料夾可以分在維度與量值之下（2020.2 以前）
            if (folder.name, folder.role) in folders:
                raise ValueError(f"資料夾「{folder.name}」重複")
            folders.add((folder.name, folder.role))
            for field_id in folder.fields:
                if field_id not in known:
                    raise ValueError(f"資料夾「{folder.name}」的欄位 {field_id} 不在資料源中")
                if field_id in foldered:
                    raise ValueError(f"欄位 {field_id} 在兩個資料夾中")
                foldered.add(field_id)
        return self


# ---------------------------------------------------------------- 參數


class AllowedAll(IRModel):
    kind: Literal["all"]


class AllowedList(IRModel):
    kind: Literal["list"]
    values: list[Scalar] = Field(min_length=1)


class AllowedRange(IRModel):
    kind: Literal["range"]
    min: Scalar = None
    max: Scalar = None
    step: StrictInt | StrictFloat | None = None


Allowed = Annotated[AllowedAll | AllowedList | AllowedRange, Field(discriminator="kind")]


class Parameter(IRModel):
    id: Id
    name: str = Field(min_length=1, description="Tableau 內部名稱，例如 [Parameter 1]")
    caption: str = Field(min_length=1)
    datatype: DataType
    allowed: Allowed
    value: Scalar = Field(description="目前值")
    aliases: list[MemberAlias] = Field(
        default_factory=list, description="參數值的顯示名稱（控制項與標題中顯示）"
    )
    value_field: Id | None = Field(
        default=None,
        description="動態參數：開啟報表時目前值取自這個欄位（Tableau 的「開啟活頁簿時的值」，"
        ".twb 的 default-value-field）；欄位只有一個值時才取代 value",
    )
    domain_field: Id | None = Field(
        default=None,
        description="動態參數：開啟報表時允許值的清單或範圍取自這個欄位的值（「開啟活頁簿時」重新整理，"
        ".twb 的 source-field）",
    )
    source_ref: SourceRef

    @model_validator(mode="after")
    def _check_dynamic(self) -> Self:
        if self.domain_field is not None and self.allowed.kind == "all":
            raise ValueError("允許值取自欄位時必須是清單或範圍")
        return self


# ---------------------------------------------------------------- 工作表

TableCalcType = Literal[
    "running_total",
    "percent_of_total",
    "rank",
    "percentile",
    "difference",
    "percent_difference",
    "percent_from",
    "moving",
    "formula",
]
TableCalcPreset = Literal[
    "table_across",
    "table_down",
    "table_across_then_down",
    "table_down_then_across",
    "pane_across",
    "pane_down",
    "pane_across_then_down",
    "pane_down_then_across",
    "cell",
    "specific",
]
MarkType = Literal[
    "automatic",
    "bar",
    "line",
    "area",
    "circle",
    "square",
    "shape",
    "text",
    "pie",
    "gantt",
    "map",
    "polygon",
    "density",
]
"""map：填色地圖（Tableau 的 Map／Multipolygon）；density：密度圖（Tableau 的 Density／Heatmap）。"""


class NestedTableCalc(IRModel):
    """巢狀計算：公式中參照的另一個 Table Calculation 計算欄位，在這裡的計算方向
    （Tableau「編輯 Table Calculation」中「巢狀計算」各自的設定）。"""

    field: Id = Field(description="被參照的 Table Calculation 計算欄位")
    preset: TableCalcPreset
    addressing: list[Id] = Field(default_factory=list, description="解析後的計算方向欄位，依序")
    instances: list[FieldUse] = Field(
        default_factory=list,
        description="定址的欄位實例，依序；有值時以它為準（同一個欄位有多個實例時只定址其中幾個，"
        "例如窗格的計算只定址最內層的月、不含年）",
    )
    inferred: bool = False


class SecondaryTableCalc(IRModel):
    """次要計算（Tableau「編輯 Table Calculation」的「新增次要計算」）：主要計算（累計或移動計算）的結果
    再做一次表計算，例如累計之後的合計百分比。"""

    type: Literal[
        "difference", "percent_difference", "percent_from", "percent_of_total", "rank", "percentile"
    ]
    addressing: list[Id] = Field(
        default_factory=list,
        description="次要計算的計算方向欄位，依序；空的表示與主要計算相同",
    )
    options: dict[str, Scalar] = Field(
        default_factory=dict,
        description="與主要計算相同的寫法，例如差異的 relative_to、排名的 direction",
    )
    level: FieldUse | None = Field(
        default=None,
        description="次要計算的「計算層級」；與 restart 都沒有指定、也沒有自己的計算方向時沿用主要計算的。"
        "年初至今成長率：主要計算每年重新累計（restart 是年），次要計算在年的層級與前一年比較",
    )
    restart: FieldUse | None = Field(default=None, description="次要計算的「重新開始間隔」")


class TableCalcSort(IRModel):
    """表計算的自訂排序順序（「編輯 Table Calculation」指定維度時的「排序順序＞自訂」）：沿著計算方向的
    標記依這個彙總值排列，而不是依維度在檢視中的順序。"""

    by: FieldUse = Field(description="排序依據的彙總量值（可以不在檢視中）")
    order: Literal["asc", "desc"] = "asc"


class TableCalc(IRModel):
    """Table Calculation。type 為 formula 表示計算欄位內含 Table Calculation 函式。"""

    id: Id
    type: TableCalcType
    preset: TableCalcPreset = Field(description="Tableau 的計算方向設定")
    addressing: list[Id] = Field(default_factory=list, description="解析後的計算方向欄位，依序")
    instances: list[FieldUse] = Field(
        default_factory=list,
        description="定址的欄位實例，依序；有值時以它為準（同一個欄位有多個實例時只定址其中幾個，"
        "例如窗格的計算只定址最內層的月、不含年）",
    )
    level: FieldUse | None = Field(
        default=None,
        description="「計算層級」（level-address）：定址中比它更內層的維度改為分割，例如年增率在年的層級",
    )
    restart: FieldUse | None = Field(
        default=None,
        description="「重新開始間隔」（level-break）：定址中它與它之前的維度改為分割，例如年初至今",
    )
    inferred: bool = Field(default=False, description="計算方向是否依 Tableau 預設規則推定")
    options: dict[str, Scalar] = Field(default_factory=dict, description="例如 rank 的方式與方向")
    nested: list[NestedTableCalc] = Field(
        default_factory=list,
        description="巢狀計算各自的計算方向；公式參照的 Table Calculation 計算欄位沒有列出時與外層相同",
    )
    secondary: SecondaryTableCalc | None = Field(
        default=None, description="次要計算；只有累計與移動計算可以有"
    )
    sort: TableCalcSort | None = Field(
        default=None, description="自訂排序順序；None 為依維度在檢視中的順序"
    )
    source_ref: SourceRef

    @model_validator(mode="after")
    def _check_secondary(self) -> Self:
        if self.secondary is not None and self.type not in ("running_total", "moving"):
            raise ValueError("只有累計與移動計算可以有次要計算")
        return self


class SortScope(IRModel):
    """依欄位排序時排序值只取另一個維度的某個成員的資料（從檢視的標題排序：例如列是子類別、欄是地區時，
    點「東部」那一欄的排序圖示，子類別依東部的量值排序）。"""

    use: FieldUse = Field(description="限定的維度（欄、列架上的離散維度）")
    value: Scalar = Field(description="限定的成員")


class Sort(IRModel):
    field: Id = Field(description="被排序的維度欄位")
    kind: Literal["by_field", "alphabetic", "manual", "data_source"]
    order: Literal["asc", "desc"] = "asc"
    by: FieldUse | None = Field(default=None, description="kind 為 by_field 時的排序依據")
    nested: bool = Field(
        default=False,
        description="巢狀排序（Tableau 2018.2 起從座標軸、工具列排序的預設）：排序值在同一架上外層維度的"
        "每個值之內各自計算（各窗格各自排序）；預設以這個維度所有資料的值排序，各窗格的順序相同",
    )
    manual_values: list[Scalar] = Field(default_factory=list, description="kind 為 manual 時的順序")
    scope: list[SortScope] = Field(
        default_factory=list,
        description="kind 為 by_field 時：排序值只取這些維度成員的資料（從標題排序，見 SortScope）；"
        "空的是所有資料。目前只由檢視者在檢視上的排序產生（.twb 存出的寫法沒有樣本，解析器不寫）",
    )

    @model_validator(mode="after")
    def _check(self) -> Self:
        if (self.kind == "by_field") != (self.by is not None):
            raise ValueError("只有 kind 為 by_field 時必須、也只能指定 by")
        if self.nested and self.kind != "by_field":
            raise ValueError("只有依欄位排序可以是巢狀排序")
        if self.scope and self.kind != "by_field":
            raise ValueError("只有依欄位排序可以限定成員")
        if (self.kind == "manual") != bool(self.manual_values):
            raise ValueError("只有 kind 為 manual 時必須、也只能指定 manual_values")
        return self


class FieldSort(IRModel):
    """欄位預設的排序（預設屬性＞排序）：字母順序、依另一個欄位的彙總值，或手動排列的成員。"""

    kind: Literal["alphabetic", "manual", "by_field"]
    order: Literal["asc", "desc"] = "asc"
    manual_values: list[Scalar] = Field(default_factory=list, description="kind 為 manual 時的順序")
    by: FieldUse | None = Field(
        default=None, description="kind 為 by_field 時的排序依據（同一個資料源的欄位與彙總）"
    )

    @model_validator(mode="after")
    def _check(self) -> Self:
        if (self.kind == "manual") != bool(self.manual_values):
            raise ValueError("只有 kind 為 manual 時必須、也只能指定 manual_values")
        if (self.kind == "by_field") != (self.by is not None):
            raise ValueError("只有 kind 為 by_field 時必須、也只能指定 by")
        return self


class MeasureAlias(IRModel):
    """Measure Names 的別名（資料源中設定）：量值在 Measure Names 的標題與圖例中顯示的名稱。"""

    use: FieldUse = Field(description="Measure Values 卡上的量值")
    label: str


class TextStyle(IRModel):
    """一段文字的格式（Tableau 格式化文字中 run 的屬性）；沒有寫的沿用預設。"""

    bold: bool | None = None
    italic: bool | None = None
    underline: bool | None = None
    size: float | None = Field(default=None, gt=0, description="字級（pt）")
    color: str | None = Field(default=None, description="#RRGGBB")
    font: str | None = Field(default=None, description="字型名稱，例如 Tableau Bold")
    align: Literal["left", "center", "right"] | None = Field(default=None, description="段落的對齊")


class TextRun(IRModel):
    """自訂文字的一段：文字、欄位的值（依格式顯示）或參數的值；依序串接成標籤或標題。"""

    text: str | None = None
    use: FieldUse | None = None
    parameter: Id | None = None
    style: TextStyle | None = None

    @model_validator(mode="after")
    def _one(self) -> Self:
        if sum(v is not None for v in (self.text, self.use, self.parameter)) != 1:
            raise ValueError("text、use、parameter 必須、也只能指定一個")
        return self


HexColor = Annotated[str, Field(pattern=r"^#[0-9a-f]{6}([0-9a-f]{2})?$")]
"""色彩：#rrggbb，可加上不透明度 #rrggbbaa（小寫）。"""

FontElement = Literal[
    "worksheet", "label", "cell", "field-labels", "title", "legend", "legend-title", "tooltip"
]
"""工作表上可以設定字型的元素（Tableau 的 Format > Font）：worksheet 為整張工作表的預設，label 為標題
成員與座標軸的刻度，cell 為文字表的儲存格，field-labels 為欄位標籤，title 為工作表標題。"""


class FontStyle(IRModel):
    """字型的設定；沒有寫的沿用上一層（活頁簿 → 工作表 → 元素 → 欄位）與 Tableau 的預設。"""

    family: str | None = Field(default=None, description="字型名稱，例如 Tableau Book、Arial")
    size: float | None = Field(default=None, gt=0, description="字級（pt）")
    bold: bool | None = None
    italic: bool | None = None


class ColorAssignment(IRModel):
    """離散色彩中指定給一個值的顏色。"""

    value: Scalar = Field(
        description="欄位的值（Null 為 None，日期為 ISO 8601 字串）；Measure Names 時為量值的欄位鍵"
    )
    color: HexColor


ShapeName = Literal[
    "circle",
    "square",
    "plus",
    "times",
    "asterisk",
    "diamond",
    "triangle",
    "down_triangle",
    "left_triangle",
    "right_triangle",
]
"""Tableau 預設形狀調色盤的形狀，依調色盤的順序。"""


SHAPE_FOLDER = "Shapes"
"""自訂的圖片形狀在報表的 files/ 下的資料夾：Shapes/<調色盤>/<檔名>（Tableau 的 My Tableau Repository\\Shapes）。"""
SHAPE_IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".svg")
"""可以當作形狀的圖片（瀏覽器可以顯示的格式；Tableau 另有 TIFF，不支援）。"""


def shape_image_error(path: str) -> str | None:
    """自訂形狀的圖片路徑不正確時的說明：要在 Shapes/ 下、不能跳出資料夾、是支援的圖片格式。"""
    parts = path.split("/")
    if len(parts) < 2 or parts[0] != SHAPE_FOLDER or "\\" in path:
        return f"自訂形狀的圖片要在 {SHAPE_FOLDER}/ 下（{SHAPE_FOLDER}/<調色盤>/<檔名>）：{path}"
    if any(part in ("", ".", "..") or ":" in part for part in parts):
        return f"自訂形狀的圖片路徑不正確：{path}"
    if not path.lower().endswith(SHAPE_IMAGE_SUFFIXES):
        return f"自訂形狀的圖片要是 {'、'.join(SHAPE_IMAGE_SUFFIXES)} 檔：{path}"
    return None


class MarkShape(IRModel):
    """一個形狀：Tableau 預設調色盤的形狀，或自訂的圖片形狀（Tableau 的自訂形狀調色盤）。

    image 是報表的 files/ 下的圖片（Shapes/<調色盤>/<檔名>）；有圖片時 shape 是找不到圖片時的替代。"""

    shape: ShapeName = "circle"
    image: str | None = Field(
        default=None,
        max_length=300,
        description="自訂的圖片形狀：報表 files/ 下的路徑，例如 Shapes/KPI/up.png；None 為內建的形狀",
    )

    @model_validator(mode="after")
    def _image_path(self) -> Self:
        problem = shape_image_error(self.image) if self.image is not None else None
        if problem is not None:
            raise ValueError(problem)
        return self


class ShapeAssignment(MarkShape):
    """形狀欄位中指定給一個值的形狀（Tableau 的「編輯形狀」）。"""

    value: Scalar = Field(description="欄位的值（Null 為 None，日期為 ISO 8601 字串）")


class ColorPalette(IRModel):
    """顏色欄位的色彩設定（Tableau 的「編輯色彩」）。

    離散：指定給各值的顏色，其餘的值依 palette 的順序。連續：內建色盤（palette）或自訂的顏色（colors），
    可以反轉、分段，並指定範圍的起訖與發散色盤的中心。"""

    kind: Literal["discrete", "continuous"]
    palette: str | None = Field(
        default=None, description="Tableau 內建色盤的內部名稱，例如 tableau10_10_0、blue_10_0"
    )
    assignments: list[ColorAssignment] = Field(default_factory=list)
    colors: list[HexColor] = Field(
        default_factory=list, description="自訂的連續色盤，由小到大；空的表示用 palette"
    )
    diverging: bool = Field(default=False, description="自訂的連續色盤是發散型（有中心）")
    reverse: bool = False
    steps: int | None = Field(default=None, ge=2, description="分段色彩的段數；None 為連續")
    start: float | None = Field(default=None, description="範圍的起點；None 依資料的最小值")
    end: float | None = Field(default=None, description="範圍的終點；None 依資料的最大值")
    center: float | None = Field(default=None, description="發散色盤的中心；None 為 0")
    full_range: bool = Field(
        default=False,
        description="發散色盤兩端都用到最深的顏色（Use Full Color Range）；"
        "預設離中心較近的一端只用到相同比例的深淺",
    )


# 欄位的預設屬性用到後面才定義的型別（色彩、形狀、排序）
DataField.model_rebuild()
Datasource.model_rebuild()


class TooltipSheet(IRModel):
    """工具提示中的工作表（Viz in Tooltip）：滑過標記時，工具提示中顯示另一張工作表，以標記的值篩選。

    .twb 的工具提示文字中的 <Sheet name="…" maxwidth="300" maxheight="300" filter="<All Fields>">。"""

    worksheet: Id = Field(description="工具提示中顯示的工作表")
    max_width: int = Field(default=300, gt=0, description="最大寬度（像素）")
    max_height: int = Field(default=300, gt=0, description="最大高度（像素）")
    fields: list[FieldUse] | None = Field(
        default=None,
        description="以標記的哪些欄位篩選（這張工作表上的維度）；None 為所有欄位（<All Fields>），"
        "空的清單不篩選",
    )


class DensityStyle(IRModel):
    """密度標記的色彩設定（Tableau 的「色彩」卡：配色與強度）。"""

    palette: str | None = Field(
        default=None, description="Tableau 的密度配色名稱；None 為預設的藍色"
    )
    intensity: float | None = Field(
        default=None, ge=0, le=1, description="強度：越高最高的密度越低、顏色越鮮明；None 為預設"
    )


LabelMarks = Literal["all", "min_max", "line_ends", "selected", "highlighted"]
LabelScope = Literal["pane", "cell", "table", "line"]


class MarkLabels(IRModel):
    """標記卡「標籤」的設定（.twb 中標記的 mark-labels-* 格式）。"""

    show: bool | None = Field(
        default=None,
        description="顯示標記標籤；None 依預設（標籤上有欄位時顯示）。顯示但標籤上沒有欄位時，"
        "與 Tableau 相同標示座標軸上的量值（圓餅為角度的量值、地圖為地名）",
    )
    marks: LabelMarks = Field(
        default="all",
        description="加上標籤的標記：全部、最小值／最大值、線條的兩端、選取的、醒目提示的",
    )
    scope: LabelScope = Field(
        default="pane", description="最小值／最大值的範圍：窗格、儲存格、整個表格、每條線"
    )
    field: FieldUse | None = Field(
        default=None,
        description="最小值／最大值依據的量值；None 為座標軸上的量值（沒有時為標籤上的量值）",
    )
    minimum: bool = Field(default=True, description="標示最小值")
    maximum: bool = Field(default=True, description="標示最大值")
    first: bool = Field(default=True, description="標示線條的起點")
    last: bool = Field(default=True, description="標示線條的終點")
    overlap: bool = Field(
        default=False,
        description="允許標籤與其他標記重疊；否則與 Tableau 相同，互相重疊的標籤只顯示先畫的",
    )
    direction: Literal["up", "down"] | None = Field(
        default=None,
        description="標籤的文字方向（標籤對齊的「方向」）：up＝由下往上（逆時針轉 90 度），down＝由上往下；"
        "None 為橫寫",
    )
    wrap: bool = Field(
        default=False,
        description="標籤換行（標籤對齊的「換行：開」）：超過 LABEL_WRAP_WIDTH 像素的文字在空白、標點"
        "與全形字之間換行；預設不換行",
    )


class Marks(IRModel):
    type: MarkType
    color: FieldUse | None = None
    color_palette: ColorPalette | None = Field(
        default=None, description="顏色欄位的色彩設定；None 依 Tableau 的自動色彩"
    )
    mark_color: HexColor | None = Field(
        default=None, description="沒有顏色欄位時標記的顏色（標記卡上的「色彩」）"
    )
    opacity: float | None = Field(
        default=None, ge=0, le=1, description="標記的不透明度；None 為不透明"
    )
    stroke: HexColor | None = Field(
        default=None, description="標記的框線顏色（色彩的「效果＞框線」）；None 為沒有框線"
    )
    halo: bool = Field(
        default=False,
        description="光暈（色彩的「效果＞光暈」）：沒有框線時，圓點、形狀與文字外圍加上白色的細邊，"
        "與背景、相鄰的標記分開",
    )
    markers: Literal["all", "none"] | None = Field(
        default=None,
        description="折線上的標記（色彩的「效果＞標記」）：all＝每個資料點畫出圓點，none＝不畫；"
        "None 為自動（不畫）",
    )
    color_more: list[FieldUse] = Field(
        default_factory=list,
        description="色彩上的其他維度（Tableau 可以把多個欄位放到色彩上，以欄位值的組合著色）：這些欄位"
        "同時在詳細資料（detail）中，color 為第一個欄位；圖例的成員是各欄位的值以「, 」連接",
    )
    label_font: FontStyle | None = Field(
        default=None, description="標記標籤的字型（標記卡的 datalabel）；None 依工作表"
    )
    label_match: bool = Field(
        default=False, description="標記標籤的顏色與標記相符（datalabel 的 color-mode='match'）"
    )
    trend: TrendLine | None = Field(default=None, description="趨勢線；None 為沒有")
    mark_size: float | None = Field(
        default=None,
        gt=0,
        description="標記卡「大小」滑桿的值（.twb 的 size）；None 為 Tableau 的預設（長條占列高的 75%）",
    )
    size: FieldUse | None = None
    label: list[FieldUse] = Field(default_factory=list)
    label_text: list[TextRun] = Field(
        default_factory=list,
        description="自訂的標籤文字（Tableau 的「標籤＞文字」）；空的表示依 label 的欄位顯示",
    )
    label_color: HexColor | None = Field(
        default=None, description="標記標籤的文字顏色；None 依工作表的文字顏色"
    )
    cell_align: Literal["left", "center", "right"] | None = Field(
        default=None,
        description="文字表儲存格中文字的水平對齊（Format > 窗格的對齊）；None 依工作表的設定或預設",
    )
    label_valign: Literal["top", "center", "bottom"] | None = Field(
        default=None,
        description="標記標籤的垂直對齊（標籤的「對齊」）：在標記的上方、中間或下方；None 為自動"
        "（水平對齊見 cell_align）",
    )
    detail: list[FieldUse] = Field(default_factory=list)
    tooltip: list[FieldUse] = Field(default_factory=list)
    tooltip_text: list[TextRun] = Field(
        default_factory=list,
        description="自訂的工具提示文字（Tableau 的「工具提示」編輯器）：文字、欄位值與參數值，各段帶著格式；"
        "空的表示列出檢視中各欄位的名稱與值",
    )
    tooltip_sheets: list[TooltipSheet] = Field(
        default_factory=list, description="工具提示中的工作表（Viz in Tooltip）"
    )
    shape: FieldUse | None = None
    shape_assignments: list[ShapeAssignment] = Field(
        default_factory=list,
        description="形狀欄位中指定給各值的形狀；其餘的值依預設形狀調色盤的順序",
    )
    mark_shape: MarkShape | None = Field(
        default=None,
        description="形狀上沒有欄位時所有標記的形狀（標記卡的「形狀」）；None 為預設的圓形",
    )
    angle: FieldUse | None = Field(default=None, description="圓餅每一塊的角度（wedge-size）")
    path: FieldUse | None = Field(default=None, description="折線或多邊形的連接順序")
    line_type: Literal["linear", "step", "jump"] = Field(
        default="linear",
        description="線的類型（標記卡「路徑」的線條類型）：linear＝直線連接，step＝階梯（水平線到下一個點再垂直），"
        "jump＝跳躍（只有水平線，不畫垂直的連接）",
    )
    geometry: FieldUse | None = Field(
        default=None,
        description="地圖上標記的形狀：Geometry (generated)（地理角色的區域），或空間欄位的 COLLECT"
        "（空間檔案的 Geometry、MAKEPOINT 等），畫成多邊形、線或點",
    )
    density: DensityStyle | None = Field(default=None, description="密度標記的配色與強度")
    labels: MarkLabels | None = Field(
        default=None, description="標記標籤的顯示設定（標籤卡）；None 為預設"
    )

    def uses(self) -> list[FieldUse]:
        """標記卡上的所有欄位使用。"""
        singles = [self.color, self.size, self.shape, self.angle, self.path, self.geometry]
        if self.labels is not None:
            singles.append(self.labels.field)
        return [u for u in singles if u is not None] + [*self.label, *self.detail, *self.tooltip]


class AnnotationPoint(IRModel):
    """註解的位置：量值座標軸上的值（x_axis、y_axis 為座標軸的量值，沒有該方向的座標軸時為 None），
    或一個標記（mark：維度的欄位鍵 → 值）。"""

    x: Scalar = None
    x_axis: FieldUse | None = None
    y: Scalar = None
    y_axis: FieldUse | None = None
    mark: dict[str, Scalar] | None = Field(
        default=None, description="標記的註解：標記的維度值（欄位鍵 → 值）"
    )


class Annotation(IRModel):
    """註解（Tableau 的「註解」：標記、點、區域）：圖上的文字，只影響圖表，不影響數字。

    標記與點的註解在 point 的位置畫一條線到文字（offset 為文字相對於位置的像素）；區域的註解在
    top_left 到 bottom_right 的方框中顯示文字。"""

    kind: Literal["mark", "point", "area"]
    text: list[TextRun] = Field(default_factory=list, description="文字（可含欄位與參數）")
    point: AnnotationPoint | None = None
    top_left: AnnotationPoint | None = None
    bottom_right: AnnotationPoint | None = None
    offset: tuple[int, int] = Field(default=(0, 0), description="文字相對於位置的像素（x、y）")


class ClusterSpec(IRModel):
    """叢集（分析 → 叢集）：依檢視中各標記的量值以 k-means 分組（tmig.planner.cluster）。叢集欄位是資料源中
    公式為 0 的整數欄位，查詢之後才填入叢集編號（1 起算；量值是 Null 的標記為 0「不分叢集」）。"""

    field: Id = Field(description="叢集欄位")
    measures: list[FieldUse] = Field(
        min_length=1,
        description="分析的量值（都在檢視中；取消彙總量值時是不彙總的量值，每一列資料一個標記）",
    )
    categories: list[FieldUse] = Field(
        default_factory=list,
        description="分析的維度（類別變數）：以 ATTR 在檢視的詳細程度彙總，可以不在檢視中",
    )
    count: int | None = Field(default=None, ge=1, description="叢集數；None 為自動")


ForecastComponent = Literal["none", "additive", "multiplicative"]


class Forecast(IRModel):
    """預測（分析 → 預測）：時間軸上的量值以指數平滑估計之後幾期（tmig.planner.forecast）。估計的列
    Forecast Indicator 為 Estimate；預測區間另外輸出。Tableau 的初始值與最佳化細節沒有公開，估計值可能
    與 Tableau 有些微差異。量值的結果類型（趨勢、精度等）在 FieldUse.forecast。"""

    measures: list[FieldUse] = Field(
        default_factory=list,
        description="預測的量值（FieldUse.forecast 為結果類型；同一個量值可以以不同的結果類型出現多次）",
    )
    indicator: Id | None = Field(
        default=None, description='Forecast Indicator 欄位（公式為 "Actual" 的字串欄位）'
    )
    model: Literal["auto", "auto_no_season", "custom"] = "auto"
    trend: ForecastComponent | None = None
    season: ForecastComponent | None = None
    length: Literal["auto", "next", "until"] = "auto"
    size: int | None = Field(default=None, ge=0, description="next、until 的期數")
    unit: DatePart | None = Field(default=None, description="next、until 的期間單位")
    ignore_last: int = Field(default=1, ge=0, description="忽略最後幾期（改以估計值呈現）")
    fill_zeros: bool = Field(default=False, description="缺少的期以 0 填補")
    confidence: float = Field(default=0.95, gt=0, lt=1, description="預測區間的信賴水準")
    bands: bool = Field(default=True, description="畫出預測區間")
    aggregate_by: DatePart | None = Field(
        default=None,
        exclude_if=_unset,
        description="預測選項指定的「彙總依據」（.twb 的 auto-forecast-agg='false' 與 forecast-agg）：估計的"
        "時間細度，比檢視細時估計之後彙總回檢視的期；None 為「自動」",
    )


class Pane(IRModel):
    """個別量值的標記卡：同一架上有多個量值（各自一個軸）或雙軸時，每個量值可以有自己的標記設定。"""

    measure: FieldUse = Field(description="這張標記卡對應的軸上量值")
    axis: Literal["rows", "columns"]
    dual: bool = Field(default=False, description="雙軸中的第二個軸（與前一個量值重疊）")
    marks: Marks


class ReferenceLine(IRModel):
    """參考線、參考區間、分布與盒鬚圖（分析的「參考線」）：在量值軸上畫出常數、參數或標記值的彙總
    （平均、總和、最小、最大、中位數），或一組值的分布（百分位數、平均 ± 標準差的倍數、分位數、
    信賴區間、彙總值的百分比），分布的各值之間塗上底色。兩條參考線以 paired 配成參考區間（之間塗上
    底色）。kind 為 boxplot 時是盒鬚圖。只影響圖表，不影響數字。"""

    id: str = Field(min_length=1, description="工作表內的編號，例如 refline0")
    axis: FieldUse = Field(description="畫在哪個量值的軸上")
    value: FieldUse | ParamRef | None = Field(
        default=None, description="計算的量值；參數時為參數的值；formula 為 constant 時為 None"
    )
    formula: Literal[
        "constant",
        "average",
        "sum",
        "total",
        "min",
        "max",
        "median",
        "percentile",
        "stdev",
        "quantiles",
        "confidence",
        "median_confidence",
    ]
    kind: Literal["line", "distribution", "boxplot"] = Field(
        default="line", description="參考線（一個值）、分布（多個值，之間塗上底色）或盒鬚圖"
    )
    constant: Scalar = None
    percentiles: list[Annotated[float, Field(ge=0, le=100)]] = Field(
        default_factory=list,
        description="formula 為 percentile 時，每個百分位數（0 到 100）各畫一條線",
    )
    factors: list[float] = Field(
        default_factory=list,
        description="formula 為 stdev 時，平均加上幾倍標準差（例如 -1、1），每個倍數各畫一條線",
    )
    percentages: list[float] = Field(
        default_factory=list,
        description="彙總值的百分比分布（例如平均的 50%、100%），每個百分比各一個值",
    )
    tiles: int | None = Field(default=None, ge=2, description="formula 為 quantiles 時的分位數個數")
    probability: float = Field(default=95, gt=0, lt=100, description="信賴區間的信賴水準（%）")
    sample: bool = Field(default=True, description="標準差為樣本（true）或母體")
    scope: Literal["table", "pane", "cell"]
    label: Literal["none", "automatic", "value", "computation", "custom"] = "automatic"
    label_text: str | None = Field(
        default=None, description="label 為 custom 時的文字，<Value> 代入值"
    )
    label_format: str | None = Field(
        default=None, description="標籤中值的數字格式（Tableau 的格式字串）；None 依量值的格式"
    )
    paired: str | None = Field(
        default=None, description="參考區間：與這條參考線（id）之間塗上底色（paired-id）"
    )
    fill_above: bool = Field(default=False, description="最大的值以上塗上底色（fill-above）")
    fill_below: bool = Field(default=False, description="最小的值以下塗上底色（fill-below）")
    line_visible: bool | None = Field(
        default=None, description="畫出線；None 依預設（參考線畫、分布與參考區間不畫）"
    )
    line_color: HexColor | None = None
    line_width: int | None = Field(default=None, ge=1)
    line_pattern: Literal["solid", "dashed", "dotted"] | None = None
    fill_color: HexColor | None = Field(
        default=None, description="參考區間與分布的底色（refband 的 fill-color）；None 依預設的灰色"
    )
    label_align: Literal["left", "center", "right"] | None = Field(
        default=None,
        description="標籤的水平對齊（refline 的 text-align）：縱向的線是標籤在線的左側、線上或右側，"
        "橫向的線是窗格的左、中、右；None 為自動",
    )
    label_valign: Literal["top", "center", "bottom"] | None = Field(
        default=None,
        description="標籤的垂直對齊（refline 的 vertical-align）：縱向的線是窗格的上、中、下，"
        "橫向的線是線的上方、線上或下方；None 為自動",
    )
    label_size: float | None = Field(
        default=None,
        gt=0,
        description="標籤的字級（點；refline 的 font-size）；None 依工作表的字型",
    )
    above_color: HexColor | None = Field(default=None, description="fill-above 的顏色")
    below_color: HexColor | None = Field(default=None, description="fill-below 的顏色")
    whiskers: Literal["standard", "minmax"] = Field(
        default="standard",
        description="盒鬚圖的鬚：standard 延伸到 1.5 倍四分位距內最遠的值，minmax 到最小與最大值",
    )
    hide_marks: bool = Field(
        default=False, description="盒鬚圖隱藏底下的標記（離群值除外，boxplot-mark-exclusion）"
    )
    source_ref: SourceRef


class Axis(IRModel):
    """一個欄位在欄架或列架上的座標軸（連續欄位）或標題（離散欄位的成員）設定：Tableau 的
    「編輯座標軸」與「顯示標題」。沒有寫的依預設（顯示、以欄位名稱為標題、範圍依資料）。"""

    use: FieldUse
    shelf: Literal["rows", "columns"]
    show: bool = Field(default=True, description="顯示座標軸或標題（Show Header）")
    title: str | None = Field(
        default=None, description="自訂的座標軸標題；空字串表示不顯示標題，None 依欄位名稱"
    )
    start: Scalar = Field(
        default=None, description="固定範圍的起點（數值，或日期的 ISO 8601 字串）；None 依資料"
    )
    end: Scalar = Field(default=None, description="固定範圍的終點；None 依資料")
    reverse: bool = Field(default=False, description="反轉座標軸")
    include_zero: bool = Field(default=True, description="自動範圍包含 0（Tableau 的預設）")
    synchronized: bool = Field(
        default=False, description="雙軸與前一個軸同步（Synchronize Axis）：兩個量值使用相同的刻度"
    )
    scale: Literal["linear", "log", "symlog"] = Field(
        default="linear",
        description="座標軸的刻度（編輯座標軸的「對數」）：線性、對數（只有正值）或對稱對數（可以有 0 與負值）",
    )
    ticks: bool = Field(
        default=True, description="顯示主要刻度與刻度標籤（編輯座標軸的「主要刻度：無」為 False）"
    )
    tick_spacing: float | None = Field(
        default=None, gt=0, description="主要刻度的固定間距（數值的座標軸）；None 為自動"
    )
    tick_origin: float | None = Field(default=None, description="固定間距的刻度的起點；None 為 0")
    minor_spacing: float | None = Field(
        default=None,
        gt=0,
        description="次要刻度的固定間距（編輯座標軸的「次要刻度：固定」）：主要刻度之間較短、沒有文字的刻度；"
        "主要刻度是固定間距（tick_spacing）時才畫，None 為沒有",
    )
    independent: bool = Field(
        default=False,
        description="各窗格獨立的座標軸範圍（編輯座標軸的「每列或每欄的獨立座標軸範圍」）：列架上的量值"
        "在每一列的窗格各自決定範圍，欄架上的量值在每一欄；預設所有窗格共用同一個範圍",
    )
    label_color: HexColor | None = Field(
        default=None, description="座標軸刻度或標題（離散欄位的成員）文字的顏色；None 依工作表"
    )
    size: int | None = Field(
        default=None,
        ge=0,
        description="標題或座標軸區域的寬度（列）或高度（欄），像素（拖曳標題邊界調整的大小）；None 依內容",
    )
    cell: int | None = Field(
        default=None,
        ge=1,
        description="離散欄位每個成員的高度（列）或寬度（欄），像素（Format > Cell Size）；None 依預設",
    )
    align: Literal["left", "center", "right"] | None = Field(
        default=None, description="列標題成員的水平對齊；None 依預設（靠左）"
    )
    font: FontStyle | None = Field(
        default=None, description="標題成員或座標軸刻度的字型（這個欄位的設定）；None 依工作表"
    )
    valign: Literal["top", "center", "bottom"] | None = Field(
        default=None,
        description="外層的標題成員在各組中的垂直位置；None 依工作表的設定或預設（上）",
    )
    angle: int | None = Field(
        default=None, description="標題成員的文字方向（度，-90 為由下往上）；None 為橫寫"
    )


class Banding(IRModel):
    """列或欄的色帶（格式設定的「網底＞列色帶、欄色帶」）：每 size 列（欄）為一段、隔段上色，
    窗格與標題可以不同顏色（None 為不上色）。"""

    pane: HexColor | None = None
    header: HexColor | None = None
    size: int = Field(default=1, ge=1, description="每一段的列（欄）數")
    level: int | None = Field(
        default=None,
        ge=1,
        description="色帶的層級（Tableau 的 band-level）：1 為每一列（欄），每加 1 往外一層標題，"
        "等於或大於標題的層數時以最外層標題的組為單位；None 為每一列（欄）",
    )


class TrendLine(IRModel):
    """趨勢線（分析的「趨勢線」）：以標記在連續座標軸上的位置做迴歸（縱軸的值對橫軸的值），每個窗格一條，
    依顏色分組時每個顏色一條；畫在資料的範圍內。"""

    fit: Literal["linear", "log", "exp", "power", "polynomial"] = "linear"
    degree: int = Field(default=3, ge=2, le=8, description="多項式的次數")
    by_color: bool = Field(default=True, description="依顏色分組（exclude-color='false'）")
    intercept: bool = Field(
        default=True, description="模型含截距；False 為「通過原點」（exclude-intercept='true'）"
    )
    confidence_bands: bool = Field(
        default=False, description="畫出 95% 信賴區間的上下兩條線（enable-confidence-bands）"
    )
    tooltips: bool = Field(
        default=True, description="停在線上時顯示模型的公式、R 平方與 P 值（enable-tooltips）"
    )
    excluded: list[FieldUse] = Field(
        default_factory=list,
        description="不分組的因子（<excluded-factors>）：這些維度的各個值共用一個模型",
    )
    color: HexColor | None = Field(default=None, description="線的顏色；None 依顏色分組或預設")
    width: int = Field(default=1, ge=1, description="線寬（像素）")
    pattern: Literal["solid", "dashed", "dotted"] = "solid"


class ZeroLine(IRModel):
    """零線（格式設定的「線條＞零線」）：連續座標軸的範圍包含 0 時畫在 0 的位置。Tableau 預設畫
    （1 像素的灰色點線，依 Tableau 的畫面量測）。"""

    color: HexColor = "#cbcbcb"
    width: int = Field(default=1, ge=1, description="線寬（像素）")
    pattern: Literal["solid", "dashed", "dotted"] = "dotted"


class Divider(IRModel):
    """列或欄的分隔線（格式設定的「框線＞列分隔線、欄分隔線」）：畫在前 level 層（1 為最外層）標題
    的成員改變處；level 為 None 時依 Tableau 的預設，即最內層以外的每一層（只有一層標題時不畫）；
    level 大於標題的層數時為每一列（欄）之間。"""

    color: HexColor = "#d4d4d4"
    width: int = Field(default=1, ge=1, description="線寬（像素）")
    level: int | None = Field(
        default=None,
        ge=1,
        description="分隔第幾層的標題；None 為最內層以外的每一層（Tableau 的預設）",
    )
    pattern: Literal["solid", "dashed", "dotted"] = Field(
        default="solid", description="線的樣式：實線、虛線、點線"
    )


class Border(IRModel):
    """儲存格或窗格的框線（格式設定的「框線」）：樣式、線寬與顏色。Tableau 預設沒有框線。"""

    pattern: Literal["solid", "dashed", "dotted"] = Field(
        default="solid", description="線的樣式：實線、虛線、點線"
    )
    width: int = Field(default=1, ge=1, description="線寬（像素）")
    color: HexColor = "#d4d4d4"


class TotalBorder(IRModel):
    """合計（小計）或總計的列（欄）的框線（格式設定的「框線」中列、欄的「合計」「總計」）：畫在這些列（欄）的
    兩側，窗格與標題區域都畫。同一個位置有不只一種線時，分隔線優先、其次總計、合計、窗格、儲存格（Tableau 的
    格式窗格中後面的設定蓋過前面的，推定）。"""

    shelf: Literal["rows", "columns"] = Field(description="列（合計的列）或欄（合計的欄）")
    kind: Literal["subtotal", "grand_total"] = Field(description="合計（小計）或總計")
    border: Border


class LineStyle(IRModel):
    """格線或座標軸線的樣式（格式設定的「線條＞格線、座標軸尺規」）：顏色、線寬與樣式（實線、虛線、點線）。
    線是否畫出另由 ShelfStyle 的 grid、axis 決定。"""

    color: HexColor | None = Field(
        default=None, description="線的顏色；None 為 Tableau 的預設（很淺的灰色）"
    )
    width: int = Field(default=1, ge=1, description="線寬（像素）")
    pattern: Literal["solid", "dashed", "dotted"] = "solid"


class ShelfStyle(IRModel):
    """一個方向（列＝縱軸、欄＝橫軸）的格式：格線、座標軸線與刻度是否顯示（Tableau 的格式設定），
    離散欄位的欄位標籤（標題上方或左側的欄位名稱）是否顯示，以及大小、色帶與分隔線。"""

    grid: bool = True
    axis: bool = True
    ticks: bool = True
    field_labels: bool = Field(default=True, description="顯示欄位標籤（Show Field Labels）")
    cell: int | None = Field(
        default=None,
        ge=1,
        description="每一列的高度（列）或每一欄的寬度（欄），像素（Format > Cell Size）；離散的標題沒有"
        "設定時依預設，連續的座標軸沒有設定時填滿",
    )
    banding: Banding | None = None
    divider: Divider | None = Field(
        default_factory=Divider, description="窗格的分隔線（Tableau 預設畫；None 為不畫）"
    )
    header_divider: Divider | None = Field(
        default_factory=Divider, description="標題的分隔線（Tableau 預設畫；None 為不畫）"
    )
    zero_line: ZeroLine | None = Field(
        default_factory=ZeroLine, description="零線（Tableau 預設畫；None 為不畫）"
    )
    grid_line: LineStyle | None = Field(
        default=None, description="格線的顏色、線寬與樣式；None 為預設（淺灰、1 像素的實線）"
    )
    axis_line: LineStyle | None = Field(
        default=None, description="座標軸線的顏色、線寬與樣式；None 為預設（淺灰、1 像素的實線）"
    )


FitMode = Literal["standard", "fit_width", "fit_height", "entire_view"]
"""工作表的顯示大小（Tableau 工具列的「調整」）：standard＝離散的列與欄維持固定的大小（超出時捲動），
連續的座標軸填滿；fit_width／fit_height 另外讓寬度／高度符合區塊；entire_view 兩者都符合。"""


class VisualTotal(IRModel):
    """總計的計算方式（Total Using）：這個量值的總計與小計是範圍內各標記的值再加總（或平均、最小、最大），
    不是在較粗的詳細程度重新彙總（column-instance 的 visual-totals）。"""

    use: FieldUse
    agg: Literal["sum", "avg", "min", "max"]


class BlendLink(IRModel):
    """Data Blending 的連結欄位：主要資料源與次要資料源中對應的維度（同名自動連結或自訂的關聯）。

    沒有日期衍生（date 為 None）時以欄位連結：檢視中主要資料源的這個欄位用了哪一種日期衍生（例如年），
    次要資料源的欄位就以同一種衍生分組。有日期衍生時（自訂關聯中的欄位實例，例如日）只在檢視用到
    同一種衍生時作用。"""

    primary: FieldUse
    secondary: FieldUse

    def secondary_for(self, use: FieldUse) -> FieldUse | None:
        """檢視中主要資料源的維度 use 讓這個連結作用時，次要資料源以哪一種使用分組；不作用時為 None。"""
        if use.field != self.primary.field or use.agg is not None or use.table_calc is not None:
            return None
        if self.primary.date is not None:
            same = use.date is not None and (use.date.kind, use.date.unit) == (
                self.primary.date.kind,
                self.primary.date.unit,
            )
            return self.secondary if same else None
        if use.date is None:
            return self.secondary
        if self.secondary.date is None:
            return FieldUse(field=self.secondary.field, date=use.date)
        return None


class Blend(IRModel):
    """Data Blending（資料混合）：工作表上用到次要資料源的量值。

    作用中的連結為主要資料源的連結欄位在檢視中（欄列架或標記卡上的維度）的那些；次要資料源依這些
    連結欄位分組彙總，再依連結欄位併到主要資料源的結果（LEFT JOIN：主要資料源沒有的值不出現，
    次要資料源沒有的值為 Null）。檢視中沒有連結欄位時不能混合。"""

    datasource: Id = Field(description="次要資料源")
    links: list[BlendLink] = Field(min_length=1, description="可用的連結（同名的維度或自訂關聯）")


MapStyle = Literal["light", "normal", "dark", "streets", "outdoors", "satellite"]
MapLayerName = Literal[
    "base",
    "water",
    "country_borders",
    "country_names",
    "state_borders",
    "state_names",
    "county_borders",
    "cities",
]
"""底圖的圖層：陸地、水域、國界、國名、州界、州名、郡界（美國）、城市名稱。"""


class MapViewport(IRModel):
    """地圖平移、縮放後存檔的顯示範圍（經緯度）；west、east 可以超出 ±180（Tableau 的地圖可以環繞世界）。"""

    west: float
    south: float = Field(ge=-90, le=90)
    east: float
    north: float = Field(ge=-90, le=90)

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.east <= self.west or self.north <= self.south:
            raise ValueError("地圖的顯示範圍是空的")
        return self


ControlType = Literal[
    "single_dropdown",
    "multi_dropdown",
    "single_list",
    "multi_list",
    "range_slider",
    "single_slider",
    "date_range",
    "type_in",
    "wildcard",
    "relative_date",
    "condition",
]
"""篩選控制項。wildcard 是「萬用字元比對」的卡片（輸入文字，名稱符合的值留下）；relative_date、condition
是相對日期與條件篩選的卡片（檢視者可以改期間；條件是萬用字元比對時輸入文字，其他的條件選成員）。"""


class ControlOptions(IRModel):
    """篩選控制項的自訂（篩選卡選單的值的範圍與「自訂」）。"""

    context_values: bool = Field(
        default=False,
        description="內容中的所有值：可選值只列出套用內容篩選（context）之後的值；relevant 為 True 時以它為準",
    )
    show_all: bool = Field(default=True, description="顯示「（全部）」的選項")
    show_search: bool = Field(default=True, description="成員多時顯示搜尋的輸入框（多選的清單）")
    show_exclude: bool = Field(
        default=False, description="顯示包含／排除的切換：排除時勾選的是要排除的值"
    )
    menu_exclude: bool = Field(
        default=True,
        description="篩選卡的選單上有「包含值／排除值」（Tableau 的「顯示包含／排除」，預設顯示）：檢視者可以把"
        "勾選的值改成排除；作者關掉時（show-exclude='false'）為 False",
    )
    show_apply: bool = Field(
        default=False, description="顯示套用按鈕：勾選之後按「套用」才篩選（多選的清單）"
    )


class SheetControl(IRModel):
    """工作表上顯示的控制項（Tableau 的「顯示篩選」「顯示參數」，工作表視窗的 <card>）：單獨檢視工作表時
    顯示在檢視的旁邊；dashboard 上的控制項是各自的區塊（Zone）。"""

    kind: Literal["filter", "parameter", "set"]
    field: FieldUse | None = Field(
        default=None,
        description="filter：篩選的欄位（工作表上要有這個篩選）；set：集合欄位（集合控制項，改變集合的成員）",
    )
    parameter: Id | None = Field(default=None, description="parameter：參數")
    control: ControlType
    relevant: bool = Field(
        default=False,
        description="篩選控制項「只顯示相關的值」：可選值只列出套用工作表上其他篩選之後還有資料的值；"
        "預設列出資料庫中所有的值",
    )
    options: ControlOptions | None = Field(
        default=None, description="篩選控制項的自訂；None 為預設"
    )

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.kind in ("filter", "set") and (self.field is None or self.parameter is not None):
            raise ValueError("篩選與集合控制項要有 field、不能有 parameter")
        if self.kind == "parameter" and (self.parameter is None or self.field is not None):
            raise ValueError("參數控制項要有 parameter、不能有 field")
        return self


class PageHistory(IRModel):
    """頁面的顯示歷程（頁面控制項的「顯示歷程」）：目前這一頁之外，也畫出之前幾頁的標記（淡化）或
    同一個標記在各頁之間的軌跡。只影響圖表；目前這一頁的數字不變。"""

    show: Literal["marks", "trails", "both"] = Field(
        default="marks",
        description="顯示之前各頁的標記、軌跡（同一個標記依頁面的順序連成線）或兩者",
    )
    length: int | None = Field(default=None, ge=1, description="顯示之前幾頁；None 為全部")
    fade: bool = Field(default=True, description="之前各頁的標記淡化")
    previous: list[Scalar] = Field(
        default_factory=list,
        description="查詢時由查詢服務填入：要一併顯示的之前各頁（依頁面的順序）；存檔的報表中是空的",
    )


class DropLines(IRModel):
    """下拉線（Tableau 的「分析＞下拉線」）：從標記畫到座標軸的線。"""

    x: bool = Field(default=True, description="畫到橫軸（從標記往下的垂直線）")
    y: bool = Field(default=True, description="畫到縱軸（從標記往左的水平線）")
    when: Literal["selected", "always"] = Field(
        default="selected",
        description="selected＝選取標記時才顯示（Tableau 的預設），always＝一律顯示",
    )
    labels: bool = Field(default=False, description="在座標軸上標示值（尚未畫出）")


class MapOptions(IRModel):
    """地圖的設定（地圖 → 背景地圖、地圖圖層，與存檔時的顯示範圍）。底圖由平台內建的地理資料畫出
    （Natural Earth），沒有街道、地形與衛星影像。"""

    style: MapStyle = Field(default="light", description="背景地圖的樣式")
    basemap: bool = Field(
        default=True,
        description="背景地圖（地圖＞背景地圖）；False 為「無」（<mapsource name=''>）：不畫底圖，經緯度以等距的"
        "座標畫出，背景圖片（地圖＞背景圖片）才顯示",
    )
    washout: float = Field(default=0, ge=0, le=1, description="淡化：0 為原色，1 為全白")
    layers: dict[MapLayerName, bool] = Field(
        default_factory=dict, description="與預設不同的底圖圖層（預設不顯示郡界與城市名稱）"
    )
    viewport: MapViewport | None = Field(
        default=None,
        description="平移、縮放後固定的顯示範圍；None 時與 Tableau 相同，依標記的位置自動縮放",
    )
    hide_unknown: bool = Field(
        default=False,
        description="篩選掉未知的位置（Tableau 的「篩選資料」：Latitude／Longitude (generated) 不是 Null）",
    )


class Animation(IRModel):
    """標記的動畫（Tableau 2020.1 起的「格式＞動畫」）：篩選、排序、頁面等改變時標記移到新的位置。活頁簿的預設
    與每張工作表各自的設定；工作表上沒有設定的項目（None）沿用活頁簿的預設。"""

    on: bool | None = Field(
        default=None, description="開或關（.twb 的 animation-on：ao-on、ao-off）"
    )
    duration: float | None = Field(
        default=None, ge=0, le=10, description="持續時間（秒，.twb 的 animation-duration）"
    )
    style: Literal["simultaneous", "sequential"] | None = Field(
        default=None,
        description="simultaneous＝同時（as-synced），sequential＝依序（as-phased：淡出、移動、淡入）",
    )


class Worksheet(IRModel):
    id: Id
    name: str = Field(min_length=1)
    datasource: Id
    rows: list[FieldUse] = Field(default_factory=list)
    columns: list[FieldUse] = Field(default_factory=list)
    marks: Marks
    panes: list[Pane] = Field(
        default_factory=list, description="個別量值的標記卡；空的表示所有量值共用 marks"
    )
    measure_values: list[FieldUse] = Field(
        default_factory=list, description="Measure Values 卡上的量值，依顯示順序"
    )
    measure_aliases: list[MeasureAlias] = Field(
        default_factory=list, description="Measure Names 的別名：量值在 Measure Names 中的顯示名稱"
    )
    filters: list[Filter] = Field(default_factory=list)
    sorts: list[Sort] = Field(default_factory=list)
    sort_controls: bool = Field(
        default=True,
        description="檢視上的排序圖示（工作表選單的「顯示排序控制項」）：False 時檢視者滑到座標軸、標題與"
        "欄位標籤上不會出現排序圖示（.twb 的 <view><hide-sort-controls />）",
    )
    table_calcs: list[TableCalc] = Field(default_factory=list)
    annotations: list[Annotation] = Field(
        default_factory=list, description="註解（標記、點、區域）：只影響圖表"
    )
    cluster: ClusterSpec | None = Field(default=None, description="叢集（分析 → 叢集）")
    forecast: Forecast | None = Field(default=None, description="預測（分析 → 預測）")
    reference_lines: list[ReferenceLine] = Field(default_factory=list)
    tooltips: bool = Field(
        default=True, description="滑過標記時顯示工具提示（工具提示編輯器的「顯示工具提示」）"
    )
    tooltip_mode: Literal["responsive", "hover"] = Field(
        default="responsive",
        description="工具提示出現的方式：responsive 為「回應式」（滑過立即顯示、跟著游標）；hover 為"
        "「暫留時」（停在標記上一會兒才顯示，留在原位）。.twb 的 tooltip-mode smooth／sticky",
    )
    tooltip_commands: bool = Field(
        default=True,
        description="包含命令按鈕：選取標記後工具提示上有「只保留」「排除」"
        "（.twb 的 <customized-tooltip show-buttons='false'> 為不包含）",
    )
    tooltip_select: bool = Field(
        default=True,
        description="允許依類別選取：選取標記後點工具提示中的維度值，選取這個值的所有標記",
    )
    formats: dict[str, str] = Field(
        default_factory=dict,
        description="工作表上設定的數字格式（欄位鍵 → Tableau 格式字串），優先於欄位的預設格式",
    )
    title: list[TextRun] = Field(
        default_factory=list,
        description="自訂的工作表標題（文字與參數的值）；空的表示以工作表名稱為標題",
    )
    caption: list[TextRun] = Field(
        default_factory=list,
        description="自訂的說明（Caption）文字：文字與參數的值；空的表示自動產生的說明（檢視的內容）",
    )
    caption_shown: bool = Field(
        default=False, description="顯示說明（工作表選單的「顯示說明」）：說明在檢視的下方"
    )
    summary_shown: bool = Field(
        default=False,
        description="顯示摘要卡（工作表選單的「顯示摘要」）：檢視中各量值的筆數、總和、平均、最小值、"
        "最大值與中位數；選取標記時只算選取的標記",
    )
    totals: list[Literal["rows", "columns"]] = Field(
        default_factory=list,
        description="總計（Grand Total）：rows＝列架加上總計列（每一欄的合計，在最下方），"
        "columns＝欄架加上總計欄（每一列的合計，在最右邊）",
    )
    totals_colored: bool = Field(
        default=False,
        description="依量值著色時總計也上色、納入色階的範圍（Tableau 色彩的「包含總計」）；"
        "預設與 Tableau 相同，總計不上色",
    )
    totals_top: bool = Field(
        default=False,
        description="欄總計在上方（Tableau 的「欄總計移至頂端」，<rows onTop='true'>）：列架的總計列與小計"
        "放在各組的資料之前；預設在最下方",
    )
    totals_left: bool = Field(
        default=False,
        description="列總計在左側（Tableau 的「列總計移至左側」，<cols onLeft='true'>）：欄架的總計欄與小計"
        "放在各組的資料之前；預設在最右邊",
    )
    percentages: (
        Literal["table", "column", "row", "pane", "row_in_pane", "column_in_pane", "cell"] | None
    ) = Field(
        default=None,
        description="百分比（Tableau 的「分析＞百分比」）：量值顯示成占範圍合計的比例——table 整個表、"
        "column 欄（每一欄的合計）、row 列、pane 窗格、row_in_pane 窗格中的列、column_in_pane 窗格中的欄、"
        "cell 儲存格；合計與總計相同，在範圍的詳細程度重新彙總。None 為不使用",
    )
    subtotals: list[FieldUse] = Field(
        default_factory=list,
        description="小計：欄列架上這些離散維度的每個值之後加一列（或一欄）合計，在去掉同一架上"
        "之後維度的詳細程度重新彙總（Tableau 的「自動」）",
    )
    visual_totals: list[VisualTotal] = Field(
        default_factory=list,
        description="總計與小計的計算方式改成畫面上各標記的值再彙總的量值（Total Using）",
    )
    axes: list[Axis] = Field(
        default_factory=list, description="座標軸與標題的設定（沒有設定的欄位依預設）"
    )
    row_style: ShelfStyle = Field(
        default_factory=ShelfStyle, description="列（縱軸）的格線、座標軸線、刻度與欄位標籤"
    )
    column_style: ShelfStyle = Field(
        default_factory=ShelfStyle, description="欄（橫軸）的格線、座標軸線、刻度與欄位標籤"
    )
    background: HexColor | None = Field(
        default=None, description="工作表的背景顏色；可以透明（#rrggbb00），None 為白色"
    )
    text_color: HexColor | None = Field(
        default=None,
        description="工作表文字的預設顏色（格式設定的「工作表」字型，或活頁簿的預設）：座標軸、"
        "標題、圖例與標記上的文字；None 為 Tableau 的預設",
    )
    cell_color: HexColor | None = Field(
        default=None, description="文字表儲存格中文字的顏色（「窗格」字型）；None 依 text_color"
    )
    field_fonts: dict[str, FontStyle] = Field(
        default_factory=dict,
        description="個別欄位在標記上（文字表、標籤）的字型（欄位鍵 → 字型；Format > 欄位的窗格字型），"
        "例如 KPI 的大數字",
    )
    field_colors: dict[str, HexColor] = Field(
        default_factory=dict, description="個別欄位在標記上的文字顏色（欄位鍵 → 顏色）"
    )
    cell_align: Literal["left", "center", "right"] | None = Field(
        default=None,
        description="文字表儲存格中文字的水平對齊（工作表 <style> 中的設定，標記卡的 cell_align 優先）；"
        "None 依 Tableau 的預設（有標題的文字表數字靠右、文字靠左，只有一格時置中）",
    )
    label_valign: Literal["top", "center", "bottom"] | None = Field(
        default=None, description="標題成員的垂直對齊（整張工作表的設定）；None 為上"
    )
    fonts: dict[FontElement, FontStyle] = Field(
        default_factory=dict,
        description="各元素的字型（活頁簿的設定在前、工作表的覆寫）；沒有設定的元素依 Tableau 的預設",
    )
    field_label_background: HexColor | None = Field(
        default=None, description="欄位標籤的背景顏色（列標題上方的欄位名稱）；None 為不上色"
    )
    title_background: HexColor | None = Field(
        default=None, description="工作表標題區域的背景顏色（Format > 標題的陰影）；None 為不上色"
    )
    fit: FitMode = Field(default="standard", description="工作表本身（工作表分頁）的顯示大小")
    disaggregated: bool = Field(
        default=False,
        description="取消彙總量值（Aggregate Measures 關閉）：量值不彙總，每一列資料是一個標記",
    )
    pages: FieldUse | None = Field(
        default=None,
        description="頁面架：每一頁是這個維度的一個值，檢視只顯示目前這一頁（等同這個值的維度篩選）",
    )
    page: Scalar = Field(
        default=None,
        description="目前的頁（Tableau 存檔時的頁面）；None 為第一頁（檢視器依可選值決定）",
    )
    page_history: PageHistory | None = Field(
        default=None, description="頁面的顯示歷程；None 為只顯示目前這一頁"
    )
    blends: list[Blend] = Field(
        default_factory=list,
        description="Data Blending：次要資料源與連結欄位；欄列架與標記卡上可以有這些資料源的量值",
    )
    map: MapOptions | None = Field(
        default=None, description="地圖的底圖設定；None 為預設（Light 樣式）"
    )
    background_images_off: list[Id] = Field(
        default_factory=list,
        description="這張工作表停用的背景圖片（資料源的 BackgroundImage.id；背景圖片對話框中取消勾選的）",
    )
    controls: list[SheetControl] = Field(
        default_factory=list,
        description="工作表上顯示的篩選與參數控制項（顯示篩選、顯示參數）",
    )
    drop_lines: DropLines | None = Field(
        default=None, description="下拉線；None 為不顯示（連續的座標軸才有下拉線）"
    )
    hidden: bool = Field(
        default=False,
        description="隱藏的工作表（工作表分頁的「隱藏工作表」，視窗的 hidden='true'）：只在 dashboard 與 Story 中"
        "使用，檢視器的工作表清單不列出；編輯時仍看得到",
    )
    tab_color: HexColor | None = Field(
        default=None, description="工作表分頁的顏色（分頁選單的「色彩」）；None 為沒有"
    )
    show_missing: list[FieldUse] = Field(
        default_factory=list,
        description="顯示遺漏的值（膠囊選單）：欄列架上的日期（部分、截斷）與數值分組，在最小值到最大值之間"
        "補上沒有資料的成員（標題與座標軸上看得到，標記是空的）",
    )
    tooltip_excluded: list[FieldUse] = Field(
        default_factory=list,
        description="不包含在工具提示中的欄位（膠囊選單取消「包含在工具提示中」）：自動產生的工具提示"
        "不列出它們；自訂的工具提示文字不受影響",
    )
    show_empty: list[Literal["rows", "columns"]] = Field(
        default_factory=list,
        description="表格版面的「顯示空的列」「顯示空的欄」：列架（欄架）上的離散維度，篩選之後還在資料中、"
        "但沒有標記的成員組合（例如被量值篩選濾掉的）也顯示標題，儲存格是空的",
    )
    null_text: str | None = Field(
        default=None,
        description="特殊值的文字（格式＞窗格＞特殊值）：量值是 Null 時在文字表與標籤上顯示的文字；"
        "None 為不顯示（空白）",
    )
    null_marks: Literal["connect", "zero"] | None = Field(
        default=None,
        description="座標軸上 Null 值的標記（特殊值＞標記）：connect＝隱藏並連接前後的點（折線不斷開），"
        "zero＝顯示在預設值（0）；None 為隱藏、折線在這裡斷開",
    )
    cell_border: Border | None = Field(
        default=None,
        description="儲存格的框線（格式＞框線＞儲存格）：每一列、每一欄之間與檢視的外框；None 為沒有",
    )
    pane_border: Border | None = Field(
        default=None,
        description="窗格的框線（格式＞框線＞窗格）：各窗格（最內層以外的標題成員改變處）之間與檢視的外框；"
        "只有一層標題時整張表是一個窗格，只有外框。None 為沒有",
    )
    header_border: Border | None = Field(
        default=None,
        description="表頭的框線（格式＞框線＞表頭）：標題區域中各標題成員之間（列標題的每一列、欄標題的每一欄"
        "之間，外層的成員跨過的列不切開）；None 為沒有",
    )
    total_borders: list[TotalBorder] = Field(
        default_factory=list,
        description="合計（小計）與總計的列、欄的框線（格式＞框線＞列、欄的「合計」「總計」）：畫在它們的兩側，"
        "窗格與標題區域都畫",
    )
    null_indicator: bool = Field(
        default=True,
        description="Null 值的標記隱藏（null_marks 為 None）時，在檢視的右下角顯示「N 個 Null」的指示器"
        "（Tableau 的「在指示器顯示」）；False 為不顯示（「隱藏指示器」）",
    )
    stack: Literal["on", "off"] | None = Field(
        default=None,
        description="堆疊標記（分析＞堆疊標記）：on＝一律堆疊（折線、圓點等也依標記卡上的維度累加），"
        "off＝不堆疊（長條與區域從 0 畫起、互相重疊）；None 為自動（長條與區域堆疊）",
    )
    animation: Animation | None = Field(
        default=None,
        exclude_if=_unset,
        description="這張工作表的動畫（格式＞動畫的「選取的工作表」）；None 與沒有設定的項目沿用活頁簿的預設",
    )
    source_ref: SourceRef

    @model_validator(mode="after")
    def _check(self) -> Self:
        for flt in self.filters:
            if flt.stage in ("extract", "datasource"):
                raise ValueError(f"工作表上的篩選 {flt.id} 不能屬於 {flt.stage} 階段")
        uses = [*self.rows, *self.columns, *self.marks.uses()]
        uses += [u for pane in self.panes for u in pane.marks.uses()]
        if any(u.field == MEASURE_VALUES for u in uses) and not self.measure_values:
            raise ValueError("用到 Measure Values 時必須列出 measure_values")
        return self


# ---------------------------------------------------------------- dashboard

ZoneKind = Literal[
    "container",
    "worksheet",
    "filter",
    "parameter",
    "legend",
    "page",
    "highlighter",
    "text",
    "image",
    "title",
    "blank",
    "button",
    "web",
    "set",
]

_ZONE_ATTRS = (
    "worksheet",
    "field",
    "parameter",
    "control",
    "legend",
    "text",
    "image",
    "button",
    "url",
)
_ZONE_REQUIRED: dict[str, tuple[str, ...]] = {
    "container": (),
    "worksheet": ("worksheet",),
    "filter": ("worksheet", "field", "control"),
    "parameter": ("parameter", "control"),
    "legend": ("worksheet", "legend"),
    "page": ("worksheet",),
    "highlighter": ("worksheet", "field"),
    "text": ("text",),
    "image": ("image",),
    "title": (),
    "blank": (),
    "button": ("button",),
    "web": (),
    # 集合控制項（Tableau 2020.2 的「顯示集合」）：field 為集合欄位
    "set": ("field",),
}


class Button(IRModel):
    """dashboard 按鈕（I2）：切換到 dashboard 或工作表、顯示或隱藏區塊、匯出。"""

    action: Literal["navigate", "toggle", "export"]
    target_dashboard: Id | None = Field(default=None, description="navigate：目標 dashboard")
    target_worksheet: Id | None = Field(default=None, description="navigate：目標工作表")
    target_story: Id | None = Field(default=None, description="navigate：目標 Story")
    zones: list[Id] = Field(
        default_factory=list, description="toggle：顯示或隱藏的區塊（同一個 dashboard 上）"
    )
    export: Literal["pdf", "image", "powerpoint"] | None = Field(
        default=None, description="export：匯出的格式"
    )
    caption: str | None = Field(default=None, description="文字按鈕的文字")
    tooltip: str | None = None
    image: str | None = Field(
        default=None, description="圖片按鈕在 .twbx 內的圖片路徑；toggle 時為區塊顯示中的圖片"
    )
    image_hidden: str | None = Field(default=None, description="toggle：區塊隱藏時的圖片")
    color: str | None = Field(default=None, description="文字顏色，例如 #ffffff")
    background: str | None = Field(default=None, description="背景顏色")

    @model_validator(mode="after")
    def _check(self) -> Self:
        targets = [
            t
            for t in (self.target_dashboard, self.target_worksheet, self.target_story)
            if t is not None
        ]
        if (self.action == "navigate") != (len(targets) == 1) or len(targets) > 1:
            raise ValueError("navigate 按鈕必須、也只能指定一個目標 dashboard、工作表或 Story")
        if (self.action == "toggle") != bool(self.zones):
            raise ValueError("只有 toggle 按鈕必須、也只能指定 zones")
        if (self.action == "export") != (self.export is not None):
            raise ValueError("只有 export 按鈕必須、也只能指定 export")
        return self


_ZONE_OPTIONAL: dict[str, tuple[str, ...]] = {"title": ("text",), "web": ("url",)}
"""網頁物件可以沒有網址：由網址動作載入（UrlAction.target）。"""


class ZoneStyle(IRModel):
    """dashboard 區塊的格式：背景、框線、外距（框線之外）與內距（框線之內），單位為像素。

    區塊的座標是含外距的範圍：背景與框線畫在外距之內，內容再往內縮內距（容器中的子區塊已依此
    定位）。沒有寫的部分為 0、沒有框線、透明的背景；Tableau 為並排的區塊寫出外距 4，浮動的區塊與
    容器通常不寫（沒有外距）。"""

    background: HexColor | None = None
    border: Literal["none", "solid", "dashed", "dotted"] = "none"
    border_width: int = Field(default=0, ge=0)
    border_color: HexColor | None = None
    margin: tuple[int, int, int, int] = Field(
        default=(0, 0, 0, 0), description="外距：上、右、下、左"
    )
    padding: tuple[int, int, int, int] = Field(
        default=(0, 0, 0, 0), description="內距：上、右、下、左"
    )


class Zone(IRModel):
    """dashboard 上的一個區塊；座標為換算後的像素值。"""

    id: Id
    kind: ZoneKind
    x: int = Field(ge=0)
    y: int = Field(ge=0)
    w: int = Field(ge=0)
    h: int = Field(ge=0)
    worksheet: Id | None = Field(default=None, description="工作表、篩選、圖例區塊所屬的工作表")
    field: FieldUse | None = Field(default=None, description="篩選控制項與醒目提示控制項的欄位")
    parameter: Id | None = Field(default=None, description="參數控制項的參數")
    control: ControlType | None = None
    relevant: bool = Field(
        default=False,
        description="篩選控制項「只顯示相關的值」（values='relevant'）：可選值只列出套用工作表上其他篩選之後"
        "還有資料的值",
    )
    options: ControlOptions | None = Field(
        default=None, description="篩選控制項的自訂；None 為預設"
    )
    legend: Literal["color", "size", "shape"] | None = None
    text: str | None = None
    content: list[TextRun] = Field(
        default_factory=list,
        description="文字物件與標題的內容：依序的文字（換行為 \\n）與參數目前的值，附各段的格式；"
        "空的表示只有 text",
    )
    image: str | None = Field(default=None, description=".twbx 內的圖片路徑")
    button: Button | None = None
    url: str | None = Field(
        default=None, description="網頁區塊的網址；沒有時是空白的網頁物件（由網址動作載入）"
    )
    children: list[Zone] = Field(default_factory=list, description="只有 container 可以有子區塊")
    layout: Literal["tiled", "horizontal", "vertical"] | None = Field(
        default=None,
        description="container 的排列：tiled＝子區塊各自定位（layout-basic），horizontal／vertical＝沿水平或垂直方向排列（layout-flow）",
    )
    fixed: int | None = Field(
        default=None, ge=0, description="固定大小（像素）：沿父容器排列方向的寬或高，視窗縮放時不變"
    )
    distribute: bool = Field(
        default=False,
        description="水平或垂直容器的「平均分配內容」（layout-strategy-id='distribute-evenly'）："
        "沒有固定大小的子區塊沿排列方向等分",
    )
    hidden: bool = Field(default=False, description="使用者隱藏的區塊（例如以按鈕切換顯示的容器）")
    show_title: bool = Field(default=True, description="工作表、篩選與參數控制項的區塊是否顯示標題")
    show_caption: bool = Field(
        default=False, description="工作表區塊是否顯示說明（Caption）；與工作表本身的設定無關"
    )
    style: ZoneStyle | None = Field(
        default=None, description="區塊的格式（背景、框線、外距與內距）；None 表示都沒有"
    )
    fit: FitMode | None = Field(
        default=None, description="工作表區塊中的顯示大小；None 依工作表本身的設定"
    )
    source_ref: SourceRef

    @model_validator(mode="after")
    def _check(self) -> Self:
        required = _ZONE_REQUIRED[self.kind]
        allowed = set(required) | set(_ZONE_OPTIONAL.get(self.kind, ()))
        missing = [name for name in required if getattr(self, name) is None]
        extra = [n for n in _ZONE_ATTRS if n not in allowed and getattr(self, n) is not None]
        problems: list[str] = []
        if missing:
            problems.append(f"缺少 {', '.join(missing)}")
        if extra:
            problems.append(f"不該有 {', '.join(extra)}")
        if self.children and self.kind != "container":
            problems.append("只有 container 可以有子區塊")
        if problems:
            raise ValueError(f"{self.kind} 區塊{'；'.join(problems)}")
        return self


class Size(IRModel):
    width: int = Field(gt=0)
    height: int = Field(gt=0)


DeviceKind = Literal["desktop", "tablet", "phone"]
DEVICE_SIZES: dict[str, tuple[int, int]] = {
    "desktop": (1000, 800),
    "tablet": (768, 1024),
    "phone": (375, 667),
}
"""沒有寫尺寸的裝置版面換算座標用的尺寸（Tableau 裝置預覽的一般裝置）。"""


class DeviceLayout(IRModel):
    """裝置專屬版面（Tableau 的 Device Layouts）：依檢視的畫面較短的一邊選用——500 像素以下為手機、
    501 到 800 為平板、超過 800 為桌面；沒有那個裝置的版面時手機改用平板的，都沒有時用預設的版面。
    版面中的區塊參照 dashboard 預設版面上的同樣的工作表與控制項（與 Tableau 相同）。"""

    device: DeviceKind
    sizing: Literal["default", "fixed", "automatic", "fit_width"] = Field(
        default="default",
        description="default＝與預設版面相同；fixed＝固定尺寸；automatic＝符合畫面（全部）；"
        "fit_width＝符合寬度，高度固定（可以上下捲動，手機常用）",
    )
    size: Size = Field(description="區塊座標換算時的尺寸（像素）；fit_width 時高度即為版面的高度")
    auto_generated: bool = Field(
        default=False, description="Tableau 自動產生的手機版面（隨預設版面自動調整）"
    )
    zones: list[Zone] = Field(default_factory=list)


class Dashboard(IRModel):
    id: Id
    name: str = Field(min_length=1)
    size: Size = Field(description="區塊座標換算時的尺寸（像素）；固定尺寸即為 dashboard 的大小")
    sizing: Literal["fixed", "automatic", "range"] = Field(
        default="fixed",
        description="fixed＝固定尺寸；automatic＝隨視窗縮放；range＝隨視窗縮放但限制在 min_size 與 max_size 之間",
    )
    min_size: Size | None = None
    max_size: Size | None = None
    background: HexColor | None = Field(
        default=None, description="dashboard 的背景顏色；None 為白色"
    )
    text_font: str | None = Field(
        default=None,
        description="文字物件與標題沒有指定字型時的字型（活頁簿格式的「全部」字型）；None 為 Tableau 的預設",
    )
    text_color: HexColor | None = Field(
        default=None,
        description="文字物件與標題沒有指定顏色時的文字顏色（活頁簿格式的「全部」字型）；None 為預設",
    )
    zones: list[Zone] = Field(default_factory=list)
    layouts: list[DeviceLayout] = Field(
        default_factory=list, description="裝置專屬版面（手機、平板、桌面），每種裝置最多一個"
    )
    source_ref: SourceRef

    @model_validator(mode="after")
    def _check_layouts(self) -> Self:
        devices = [layout.device for layout in self.layouts]
        if len(devices) != len(set(devices)):
            raise ValueError("同一種裝置只能有一個版面")
        return self


# ---------------------------------------------------------------- Story


Mark = dict[str, Scalar]
"""一個標記：欄位鍵 → 值（與 tmig.planner.state.QueryState.actions 相同的寫法）。"""


class StoryAction(IRModel):
    """故事點記下的篩選動作選取：以這些標記執行動作（篩選目標工作表）。"""

    action: Id
    marks: list[Mark] = Field(min_length=1)


class StoryFilter(IRModel):
    """故事點記下的工作表篩選：只保留（或排除）列出的值，或一段範圍（滑桿、日期範圍：mode 為 range，
    min、max 為 None 表示該側不設限）。"""

    worksheet: Id
    field: FieldUse
    mode: Literal["include", "exclude", "range"]
    values: list[Scalar] = Field(default_factory=list)
    min: Scalar = None
    max: Scalar = None
    include_null: bool | None = Field(
        default=None,
        description="range：範圍之外也保留 Null 值（Tableau 的 in-range-or-null）；None 表示與工作表的篩選相同",
    )

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.mode == "range" and self.values:
            raise ValueError("mode 為 range 時 values 必須為空")
        if self.mode != "range" and (
            self.min is not None or self.max is not None or self.include_null is not None
        ):
            raise ValueError("只有 mode 為 range 時可以指定 min、max 與 include_null")
        return self


class StoryNote(IRModel):
    """故事點上的文字物件（Story 編輯器的「拖曳以新增文字」）：浮在故事點內容上的說明文字方塊。"""

    text: list[TextRun] = Field(default_factory=list, description="文字（可含格式）")
    x: int = Field(default=20, ge=0, description="相對於故事點內容左上角的位置（像素）")
    y: int = Field(default=20, ge=0)
    w: int = Field(default=220, ge=20)
    h: int = Field(default=80, ge=20)


class StoryFormat(IRModel):
    """Story 的格式（Story＞格式）：整個 Story 的底色、標題、導覽與文字物件的樣式；None 為預設。"""

    background: HexColor | None = Field(default=None, description="Story 的底色")
    title_color: HexColor | None = None
    title_size: int | None = Field(default=None, ge=6, le=72, description="標題的字級（pt）")
    title_align: Literal["left", "center", "right"] | None = None
    navigator_background: HexColor | None = Field(default=None, description="導覽的底色")
    navigator_color: HexColor | None = Field(default=None, description="導覽文字的顏色")
    note_background: HexColor | None = Field(default=None, description="文字物件的底色")
    note_color: HexColor | None = Field(default=None, description="文字物件的文字顏色")


class StorySelection(IRModel):
    """故事點記下的選取：工作表上醒目顯示的標記。"""

    worksheet: Id
    marks: list[Mark] = Field(min_length=1)


class StoryShelfField(IRModel):
    """故事點加在欄列架上的欄位（<column delta-type='added' field=… index=…>）。"""

    use: FieldUse
    index: int = Field(
        default=0, ge=0, description="在架上的位置（0 起算，從架上移除的欄位先移除之後的位置）"
    )


class StorySheet(IRModel):
    """故事點記下的工作表狀態（檢視者的篩選狀態表示得了的篩選、選取、參數與頁之外的差異）：排序、
    欄列架上移除與加上的欄位、量值與 Top N 等篩選、移除的篩選、註解、座標軸（範圍、標題、文字方向）與
    地圖的顯示範圍。檢視故事點時套用在工作表目前的定義上（tmig.story.apply_story_sheet）：Tableau 的
    故事點與原本的工作表相連，工作表之後的修改也反映在故事點上。"""

    worksheet: Id
    sorts: list[Sort] = Field(
        default_factory=list, description="故事點改過的排序：取代工作表上同一個欄位的排序"
    )
    cleared_sorts: list[Id] = Field(
        default_factory=list,
        description="故事點清除的欄列架排序（從座標軸、工具列的排序，即巢狀排序）的欄位",
    )
    removed_rows: list[FieldUse] = Field(
        default_factory=list, description="故事點從列架上移除的欄位"
    )
    removed_columns: list[FieldUse] = Field(
        default_factory=list, description="故事點從欄架上移除的欄位"
    )
    added_rows: list[StoryShelfField] = Field(
        default_factory=list, description="故事點加在列架上的欄位（移除之後加上，依序）"
    )
    added_columns: list[StoryShelfField] = Field(
        default_factory=list, description="故事點加在欄架上的欄位（移除之後加上，依序）"
    )
    filters: list[Filter] = Field(
        default_factory=list,
        description="故事點的篩選中檢視者的篩選狀態表示不了的（量值的範圍與選取、Top N、條件）："
        "取代工作表上同一個欄位的篩選（沿用它的 id），工作表上沒有時加上",
    )
    removed_filters: list[Id] = Field(
        default_factory=list, description="故事點移除的工作表篩選（篩選的 id）"
    )
    annotations: list[Annotation] | None = Field(
        default=None,
        description="故事點中的註解（工作表的註解加上故事點新增、修改與刪除的）；None 表示與工作表相同",
    )
    axes: list[Axis] = Field(
        default_factory=list,
        description="故事點改過的座標軸設定（範圍、標題、文字方向）：取代工作表上同一個欄位、同一個架的",
    )
    viewport: MapViewport | None = Field(
        default=None, description="地圖平移、縮放後記下的顯示範圍；None 表示與工作表相同"
    )
    null_indicator: bool | None = Field(
        default=None,
        description="「N 個 Null」的指示器（Worksheet.null_indicator）；None 表示與工作表相同",
    )
    cleared_actions: list[Id] = Field(
        default_factory=list,
        description="故事點中顯示所有值的篩選動作：工作表上這個動作的篩選不套用存檔時的值（沒有選取時"
        "顯示所有的值；在故事點上選取標記時照常篩選）",
    )


class StoryPoint(IRModel):
    """故事點：顯示一個 dashboard 或工作表，以及與其預設狀態不同的篩選與選取。

    狀態取自擷取時記下的差異；擷取後又改過但沒有更新故事點時，取改過的狀態（與開啟報表時相同）。"""

    id: Id
    caption: str = Field(default="", description="導覽上的說明文字；空的表示以序號導覽")
    dashboard: Id | None = None
    worksheet: Id | None = None
    actions: list[StoryAction] = Field(default_factory=list)
    filters: list[StoryFilter] = Field(default_factory=list)
    selections: list[StorySelection] = Field(default_factory=list)
    parameters: dict[Id, Scalar] = Field(
        default_factory=dict, description="故事點記下的參數值：參數 id → 值"
    )
    texts: dict[str, list[TextRun]] = Field(
        default_factory=dict,
        description="故事點改過的 dashboard 文字物件：區塊 id → 內容（取代區塊原本的文字）",
    )
    notes: list[StoryNote] = Field(
        default_factory=list, description="故事點上的文字物件（浮在內容上的說明文字）"
    )
    pages: dict[Id, Scalar] = Field(
        default_factory=dict, description="故事點記下的頁面架目前的頁：工作表 id → 頁面欄位的值"
    )
    sheets: list[StorySheet] = Field(
        default_factory=list,
        description="故事點記下的工作表狀態（排序、欄列架、註解、座標軸與地圖的範圍）",
    )

    @model_validator(mode="after")
    def _one_target(self) -> Self:
        if (self.dashboard is None) == (self.worksheet is None):
            raise ValueError("故事點必須剛好顯示一個 dashboard 或工作表")
        return self


class Story(IRModel):
    """Story（故事）：依序切換的故事點。"""

    id: Id
    name: str = Field(min_length=1)
    title: str | None = Field(
        default=None, description="標題的文字；None 表示不顯示標題（沒有標題區塊）"
    )
    size: Size
    navigation: Literal["caption", "number", "dots"] = Field(
        default="caption", description="導覽的樣式：說明文字、序號或圓點"
    )
    arrows: bool = Field(default=True, description="導覽兩側是否有上一個、下一個的箭頭")
    format: StoryFormat | None = Field(default=None, description="Story 的格式；None 為預設")
    points: list[StoryPoint] = Field(min_length=1)
    active: Id | None = Field(
        default=None, description="開啟時顯示的故事點（儲存報表時停留的故事點）；None 表示第一個"
    )
    source_ref: SourceRef


# ---------------------------------------------------------------- 根


class Workbook(IRModel):
    id: Id
    name: str = Field(min_length=1)
    tableau_version: str | None = None
    animation: Animation | None = Field(
        default=None,
        exclude_if=_unset,
        description="活頁簿預設的動畫（格式＞動畫的「活頁簿預設」）；None 為關",
    )
    source_ref: SourceRef


class UrlField(IRModel):
    """網址動作的網址中的一個欄位參照，例如 <[Customer Name]>。"""

    placeholder: str = Field(min_length=1, description="網址中的原文，例如 <[Customer Name]>")
    key: str = Field(
        min_length=1, description="欄位鍵，例如 f_customer_name、sum(f_sales)；參數為 param:<id>"
    )


class UrlAction(IRModel):
    """網址動作：以選取的標記的值代入網址後開啟。"""

    template: str = Field(min_length=1, description="網址，欄位以 <[欄位]> 參照")
    fields: list[UrlField] = Field(default_factory=list, description="網址中的欄位參照")
    escape: bool = Field(default=True, description="代入的值是否以網址編碼")
    delimiter: str = Field(default=",", description="選取多個標記時值的分隔字元")
    target: Literal["auto", "browser", "zone"] = Field(
        default="auto",
        description="開啟的位置（Tableau 的 URL Target）：auto＝dashboard 上有網頁物件時載入其中（第一個），"
        "沒有時在新分頁開啟；browser＝一律在新的瀏覽器分頁；zone＝載入 dashboard 上指定的網頁物件",
    )
    zone: Id | None = Field(
        default=None, description="target 為 zone 時，動作所屬 dashboard 上網頁物件的區塊 id"
    )

    @model_validator(mode="after")
    def _check(self) -> Self:
        if (self.target == "zone") != (self.zone is not None):
            raise ValueError("只有 target 為 zone 時必須、也只能指定 zone")
        return self


class ParameterAction(IRModel):
    """參數動作：選取標記時，把標記的欄位值（多個標記時依 aggregation 彙總）設給參數。"""

    parameter: Id
    field: str = Field(min_length=1, description="來源欄位的欄位鍵")
    aggregation: Literal["attr", "sum", "avg", "min", "max", "count", "countd"] = "attr"
    clearing: Literal["keep", "assign"] = Field(
        default="keep", description="清除選取時：保留參數目前的值，或設成 clear_value"
    )
    clear_value: Scalar = None


class SetAction(IRModel):
    """集合動作：選取標記時，以標記在集合各層級的值改變集合的成員（固定成員的集合）。"""

    target: Id = Field(description="目標集合的欄位 id")
    behavior: Literal["assign", "add", "remove"] = Field(
        default="assign", description="以選取的值取代集合的成員、加入集合或從集合移除"
    )
    clearing: Literal["keep", "add_all", "remove_all"] = Field(
        default="keep", description="清除選取時：保留集合的成員、加入所有值、移除所有值"
    )


class HighlightAction(IRModel):
    """醒目提示動作：目標工作表中欄位值與選取的標記相同的標記醒目，其餘淡化（不影響數字）。"""

    fields: list[str] = Field(
        default_factory=list,
        description="比對的欄位（Tableau 存下的欄位顯示名稱）；空的表示所有欄位",
    )


class Action(IRModel):
    """Dashboard 的動作：選取（或滑過）來源工作表的標記時執行。

    - filter：以標記的欄位值篩選目標工作表；目標工作表上對應的篩選是 action 指向這個動作的
      TupleFilter，清除選取時依 clearing 處理
    - highlight：目標工作表中欄位值相同的標記醒目、其餘淡化（targets 為目標工作表）
    - url：以標記的欄位值代入網址後開啟
    - parameter：把標記的欄位值設給參數
    - navigate：切換到 target_dashboard 或 target_worksheet
    - set：以標記的欄位值改變集合的成員（用到這個集合的工作表隨之改變）
    """

    id: Id
    name: str = Field(min_length=1, description="Tableau 內部名稱，例如 [Action1_…]")
    caption: str
    kind: Literal["filter", "highlight", "url", "parameter", "navigate", "set"]
    url: UrlAction | None = None
    parameter: ParameterAction | None = None
    set_action: SetAction | None = None
    highlight: HighlightAction | None = None
    activation: Literal["select", "hover", "menu"]
    dashboard: Id | None = Field(
        default=None,
        description="動作所屬的 dashboard，只在這個 dashboard 上執行；None 表示工作表層級的動作（任何地方都執行）",
    )
    sources: list[Id] = Field(min_length=1, description="來源工作表")
    targets: list[Id] = Field(default_factory=list, description="目標工作表")
    target_dashboard: Id | None = Field(
        default=None,
        description="目標是另一個 dashboard 時，執行動作後切換到該 dashboard",
    )
    target_worksheet: Id | None = Field(
        default=None, description="切換動作的目標是工作表時，切換到該工作表"
    )
    target_story: Id | None = Field(
        default=None, description="切換動作的目標是 Story 時，切換到該 Story"
    )
    clearing: Literal["show_all", "exclude_all", "keep"] = Field(
        default="show_all",
        description="清除選取時：顯示所有值、排除所有值、保留篩選的值",
    )
    single_select: bool = Field(default=False, description="只在選取單一標記時執行")
    source_ref: SourceRef

    @model_validator(mode="after")
    def _check(self) -> Self:
        if (self.kind == "url") != (self.url is not None):
            raise ValueError("網址動作必須、也只有網址動作能指定 url")
        if (self.kind == "parameter") != (self.parameter is not None):
            raise ValueError("參數動作必須、也只有參數動作能指定 parameter")
        if (self.kind == "set") != (self.set_action is not None):
            raise ValueError("集合動作必須、也只有集合動作能指定 set_action")
        if (self.kind == "highlight") != (self.highlight is not None):
            raise ValueError("醒目提示動作必須、也只有醒目提示動作能指定 highlight")
        if self.kind not in ("filter", "highlight") and self.targets:
            raise ValueError("只有篩選與醒目提示動作有目標工作表")
        if self.kind == "navigate" and (
            sum(
                t is not None
                for t in (self.target_dashboard, self.target_worksheet, self.target_story)
            )
            != 1
        ):
            raise ValueError(
                "切換動作必須指定 target_dashboard、target_worksheet 或 target_story 其中之一"
            )
        if self.kind != "navigate" and self.target_story is not None:
            raise ValueError("只有切換動作能指定 target_story")
        return self


class Unsupported(IRModel):
    """解析器不認得或 v0 不支援的元素。有任何一筆，報表就進人工佇列。"""

    source_ref: SourceRef
    reason: str = Field(min_length=1)
    element: str | None = Field(default=None, description="XML 標籤名稱")
    xml: str | None = Field(default=None, description="原始 XML 片段，可截斷")


class IR(IRModel):
    """一份 workbook 的完整 IR。"""

    ir_version: Literal["0.3"]
    workbook: Workbook
    datasources: list[Datasource] = Field(min_length=1)
    parameters: list[Parameter] = Field(default_factory=list)
    worksheets: list[Worksheet] = Field(default_factory=list)
    dashboards: list[Dashboard] = Field(default_factory=list)
    actions: list[Action] = Field(default_factory=list)
    stories: list[Story] = Field(default_factory=list)
    unsupported: list[Unsupported] = Field(default_factory=list)
    ignored: list[Unsupported] = Field(
        default_factory=list, description="刻意略過、不影響數字的元素，例如格式、註解、醒目提示動作"
    )

    @model_validator(mode="after")
    def _check_references(self) -> Self:
        from tmig.ir.integrity import check_references

        errors = check_references(self)
        if errors:
            raise ValueError("IR 參照錯誤：\n- " + "\n- ".join(errors))
        return self
