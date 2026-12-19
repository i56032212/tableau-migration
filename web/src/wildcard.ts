// 萬用字元篩選（Tableau 篩選對話框的「萬用字元」頁、篩選卡的 Wildcard Match）：條件公式 ↔ 比對方式與文字。
// 檢視器的控制項用它從工作表原本的條件看出目前的文字；檢視者改了之後只把比對方式與文字送給查詢服務，
// 條件的公式由查詢服務產生（tmig.planner.state 的 wildcard_condition）。

import type { PatternValue } from "./types";

export const WILDCARD_MATCHES: [PatternValue["match"], string][] = [
  ["contains", "包含"],
  ["starts", "開頭為"],
  ["ends", "結尾為"],
  ["exact", "完全符合"],
];

const STRING = `('(?:[^']|'')*'|"(?:[^"]|"")*")`;
const escapeRegExp = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** 字串常值（單引號或雙引號，引號重複兩次表示引號本身）的內容。 */
function literal(text: string): string {
  const quote = text[0];
  return text.slice(1, -1).split(quote + quote).join(quote);
}

/** 去掉包住整個式子的括號（字串常值裡的括號不算）。 */
function unwrap(text: string): string {
  let body = text.trim();
  for (;;) {
    if (!body.startsWith("(") || !body.endsWith(")")) return body;
    let depth = 0;
    let quote = "";
    let closes = -1;
    for (let i = 0; i < body.length; i++) {
      const ch = body[i];
      if (quote) {
        if (ch === quote) quote = "";
      } else if (ch === "'" || ch === '"') quote = ch;
      else if (ch === "(") depth++;
      else if (ch === ")" && --depth === 0) {
        closes = i;
        break;
      }
    }
    if (closes !== body.length - 1) return body;
    body = body.slice(1, -1).trim();
  }
}

/**
 * 條件公式是不是這個欄位（ref 是公式中的寫法，例如 [Customer Name]）的萬用字元比對：是的話為比對方式、文字與
 * 是否排除。認得篩選對話框寫的幾種寫法（有沒有 LOWER、單引號或雙引號、排除時的 ISNULL(…) OR NOT …）。
 */
export function parseWildcard(condition: string, ref: string): PatternValue | null {
  const field = escapeRegExp(ref.startsWith("[") ? ref : `[${ref}]`);
  const value = `(?:LOWER\\(\\s*${field}\\s*\\)|${field})`;
  const text = `(?:LOWER\\(\\s*${STRING}\\s*\\)|${STRING})`;
  const call = (name: string) => new RegExp(`^${name}\\(\\s*${value}\\s*,\\s*${text}\\s*\\)$`, "i");
  const forms: [PatternValue["match"], RegExp][] = [
    ["contains", call("CONTAINS")],
    ["starts", call("STARTSWITH")],
    ["ends", call("ENDSWITH")],
    ["exact", new RegExp(`^${value}\\s*==?\\s*${text}$`, "i")],
  ];
  let body = unwrap(condition);
  let exclude = false;
  const nullable = new RegExp(`^ISNULL\\(\\s*${field}\\s*\\)\\s+OR\\s+([\\s\\S]+)$`, "i").exec(body);
  const negated = /^NOT\b\s*([\s\S]+)$/i.exec(unwrap(nullable ? nullable[1] : body));
  if (negated) {
    exclude = true;
    body = unwrap(negated[1]);
  } else if (nullable) return null;
  for (const [match, pattern] of forms) {
    const found = pattern.exec(body);
    if (found) return { match, text: literal(found[1] ?? found[2]), exclude };
  }
  return null;
}

/**
 * 檢視者輸入的文字 → 比對方式與文字：開頭或結尾的 * 是萬用字元（Tableau 的說明以 tab* 為例：選出開頭是 tab 的值；
 * https://help.tableau.com/current/pro/desktop/en-us/filtering.htm ）——tab* 是開頭為、*tab 是結尾為、*tab* 是包含；
 * 沒有 * 時照控制項目前的比對方式（文件沒寫，推定）。中間的 * 當成一般的字元。
 */
export function patternOf(input: string, current: PatternValue): PatternValue {
  const text = input.trim();
  const leading = text.startsWith("*");
  const trailing = text.length > 1 && text.endsWith("*");
  if (!leading && !trailing) return { ...current, text };
  const inner = text.slice(leading ? 1 : 0, trailing ? -1 : undefined);
  if (!inner) return { ...current, text: "" };
  return { ...current, match: leading && trailing ? "contains" : trailing ? "starts" : "ends", text: inner };
}
