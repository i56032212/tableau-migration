"""Tableau 的網址（``/views/<workbook>/<view>``）對應到這裡的報表與 view。

移轉之前留在信件、入口網站與書籤裡的 Tableau 連結長這樣::

    https://<server>/views/<workbook 的網址名稱>/<view 的網址名稱>?Region=West
    https://<server>/#/views/…　https://<server>/t/<站台>/views/…　https://<server>/#/site/<站台>/views/…

新平台接手原來的主機名稱之後，檢視器把這樣的路徑交給 ``GET /api/tableau-view`` 找出對應的報表與 view，再換到
自己的網址（查詢字串照搬：網址參數的篩選見 tmig.verify.cases.url_state）。

網址名稱的來源，依可靠的程度：

1. 從 Tableau Server 匯出的（exported）：權限檔的 ``content_url``、``view_url_name``（tools/tableau_server 的匯出）；
   cases.yaml 的 ``tableau_views_url`` 與 ``sheets`` 的 ``view``
2. 沒有匯出的資料時依名稱推定（name）：Tableau 的網址名稱是名稱去掉空白與標點（「Sales by Region」→
   ``SalesbyRegion``）。兩邊都去掉文字與數字以外的字元、不分大小寫之後相同才算；名稱不是英數字的，Tableau 另外
   編號（例如 ``sheet0``），推定不出來

有兩個以上符合時無法判斷，當作找不到：不猜。
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Literal

Matched = Literal["exported", "name"]


def url_key(text: str) -> str:
    """依名稱推定時比對用的鍵：只留文字與數字，不分大小寫。"""
    return "".join(ch for ch in text if ch.isalnum()).casefold()


@dataclass(frozen=True)
class Named:
    """一份報表或一個 view 在 Tableau 上可能的名稱。"""

    exported: frozenset[str]
    """從 Tableau Server 匯出的網址名稱。"""
    names: frozenset[str]
    """給人看的名稱與這裡的代號（推定用）。"""


def named(exported: Iterable[str | None], names: Iterable[str | None]) -> Named:
    return Named(frozenset(n for n in exported if n), frozenset(n for n in names if n))


def find[T](items: Sequence[tuple[T, Named]], url_name: str) -> tuple[T, Matched] | None:
    """網址名稱對應的那一個：先比匯出的網址名稱（不分大小寫），沒有才依名稱推定；不只一個符合時 None。"""
    wanted = url_name.casefold()
    exact = [item for item, known in items if any(n.casefold() == wanted for n in known.exported)]
    if len(exact) == 1:
        return exact[0], "exported"
    if exact:
        return None
    key = url_key(url_name)
    if not key:
        return None
    guessed = [item for item, known in items if any(url_key(n) == key for n in known.names)]
    return (guessed[0], "name") if len(guessed) == 1 else None
