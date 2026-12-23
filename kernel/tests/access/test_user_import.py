"""匯入使用者的 CSV（Tableau Server「Import Users」的檔案格式）。"""

from __future__ import annotations

import pytest

from tmig.access.user_import import (
    MAX_LINES,
    ImportLine,
    UserImportError,
    decode,
    parse,
    site_role,
    split_username,
)


def test_site_role_follows_the_documented_table() -> None:
    # 文件的對照表（CSV settings and site roles）
    assert site_role("Creator", "System", "yes") == "SiteAdministratorCreator"
    assert site_role("Creator", "Site", "yes") == "SiteAdministratorCreator"
    assert site_role("Explorer", "Site", "yes") == "SiteAdministratorExplorer"
    assert site_role("Creator", "None", "yes") == "Creator"
    assert site_role("Explorer", "None", "yes") == "ExplorerCanPublish"
    assert site_role("Explorer", "None", "no") == "Explorer"
    assert site_role("Viewer", "None", "no") == "Viewer"
    assert site_role("Unlicensed", "None", "no") == "Unlicensed"
    # 不分大小寫；發布權限 true／1、false／0 也可以
    assert site_role("explorer", "none", "TRUE") == "ExplorerCanPublish"
    assert site_role("EXPLORER", "", "1") == "ExplorerCanPublish"
    assert site_role("Explorer", "None", "0") == "Explorer"
    # 三欄都沒填：不指定
    assert site_role("", " ", "") is None
    # 推定的：沒填的授權等級是 Unlicensed；Creator 一律可以發布、Viewer 不能；System 當成站台管理員
    assert site_role("", "None", "yes") == "Unlicensed"
    assert site_role("Creator", "", "no") == "Creator"
    assert site_role("Viewer", "", "yes") == "Viewer"
    assert site_role("Explorer", "System", "") == "SiteAdministratorExplorer"
    assert site_role("Viewer", "System", "") == "SiteAdministratorCreator"
    for bad, text in (
        (("Admin", "", ""), "授權等級「Admin」不正確"),
        (("Viewer", "Server", ""), "管理員等級「Server」不正確"),
        (("Viewer", "", "maybe"), "發布權限「maybe」不正確"),
        (("Viewer", "Site", "yes"), "授權等級要是 Creator 或 Explorer"),
        (("", "Site", ""), "授權等級要是 Creator 或 Explorer"),
    ):
        with pytest.raises(ValueError, match=text):
            site_role(*bad)


def test_username_with_domain_and_escaped_at() -> None:
    assert split_username(" alice ") == ("alice", None)
    assert split_username("CORP\\alice") == ("alice", "CORP")
    assert split_username("adam@example") == ("adam", "example")
    # 名稱裡真的有 @：寫成 \0x40（文件的例子）
    assert split_username("user\\0x40fremont@mycompany.com") == ("user@fremont", "mycompany.com")
    assert split_username("user\\0x40fremont") == ("user@fremont", None)
    assert split_username("CORP\\") == ("", "CORP")


def test_parse_lines() -> None:
    text = (
        "henryw,secret1,Henry Wilson,Creator,None,yes,henryw@example.com\r\n"
        "\r\n"
        'freds,,"Shimizu, Fred",Explorer,None,no,\r\n'
        "alanw\r\n"
        "CORP\\michellek,,,Viewer\r\n"
        ",,No Name,Viewer,None,no,\r\n"
        "bad,,Bad Role,Guest,None,no,\r\n"
        "many,,,,,,,extra\r\n"
        "blank-extra,,,,,,,\r\n"
    )
    parsed = parse(text)
    assert not parsed.header
    assert parsed.lines == [
        ImportLine(
            1,
            name="henryw",
            full_name="Henry Wilson",
            email="henryw@example.com",
            site_role="Creator",
            password=True,
        ),
        # 引號裡的逗號是內容；空白行略過，行號照檔案裡的
        ImportLine(3, name="freds", full_name="Shimizu, Fred", site_role="Explorer"),
        ImportLine(4, name="alanw"),
        ImportLine(5, name="michellek", domain="CORP", site_role="Viewer"),
        ImportLine(6, problem="沒有使用者名稱"),
        ImportLine(
            7,
            name="bad",
            problem="授權等級「Guest」不正確（Creator、Explorer、Viewer 或 Unlicensed）",
        ),
        ImportLine(
            8,
            name="many",
            problem="欄位太多：最多 7 欄（使用者名稱、密碼、顯示名稱、授權等級、管理員等級、發布權限、email）",
        ),
        ImportLine(9, name="blank-extra"),
    ]
    # 密碼沒有讀進來
    assert "secret1" not in repr(parsed)


def test_header_row_is_skipped() -> None:
    parsed = parse("Username,Password,Display Name\nalice,,Alice\n")
    assert parsed.header and [(line.number, line.name) for line in parsed.lines] == [(2, "alice")]
    # 只有第一行；之後叫 username 的就是使用者
    again = parse("alice\nusername\n")
    assert not again.header and [line.name for line in again.lines] == ["alice", "username"]


def test_files_that_cannot_be_read() -> None:
    assert decode("\ufeff王小明,,王小明\n".encode()) == "王小明,,王小明\n"
    with pytest.raises(UserImportError, match="不是 UTF-8"):
        decode("王小明,,王小明\n".encode("big5"))
    with pytest.raises(UserImportError, match="沒有使用者"):
        parse("\n \n,,\n")
    with pytest.raises(UserImportError, match="不是文字檔"):
        parse("a\x00b\n")
    with pytest.raises(UserImportError, match="不是正確的 CSV"):
        parse('alice,"unterminated\n' + "x" * 200_000)
    with pytest.raises(UserImportError, match=f"超過 {MAX_LINES} 行"):
        parse("\n".join(f"user{i}" for i in range(MAX_LINES + 1)))
