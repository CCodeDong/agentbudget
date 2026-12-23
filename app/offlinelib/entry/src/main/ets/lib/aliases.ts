/**
 * 别名 / 缩写扩展。
 *
 * 为什么需要：中文切词是单字 + 二元组，纯词面匹配。
 * 「LRU」和「最近最少使用」没有任何共同词项，用户只记得缩写就查不到。
 * 这里维护一张小的、可扩充的别名表，查询时把扩展词追加到查询后面，
 * 其余流程（切词、倒排、BM25、高亮）完全复用，不另起一套检索。
 *
 * 边界：
 *   - 只是把全称/缩写一起查，不改变「按命中词高亮」的语义；
 *   - 别名表是静态数据，可在调用时传入自定义表覆盖内置表；
 *   - 只在 SearchOptions.expandAliases 开启时由 search() 调用。
 *
 * ⚠️ 纯函数，零依赖，ArkTS 可用。
 */

export interface AliasEntry {
  key: string;
  expansions: string[];
}

/** 内置别名表。键可以是英文缩写（按整词、不区分大小写匹配）或中文词（按子串匹配）。 */
export const DEFAULT_ALIASES: AliasEntry[] = [
  { key: 'lru', expansions: ['最近最少使用'] },
  { key: '最近最少使用', expansions: ['LRU'] },
  { key: 'ocr', expansions: ['文字识别'] },
  { key: '文字识别', expansions: ['OCR'] },
  { key: 'pdf', expansions: ['便携式文档'] }
];

function isAsciiKey(key: string): boolean {
  if (key.length === 0) {
    return false;
  }
  for (let i = 0; i < key.length; i++) {
    const c = key.charCodeAt(i);
    const isLower = c >= 97 && c <= 122;
    const isDigit = c >= 48 && c <= 57;
    if (!isLower && !isDigit) {
      return false;
    }
  }
  return true;
}

function isWordChar(c: string): boolean {
  if (c.length === 0) {
    return false;
  }
  const code = c.charCodeAt(0);
  return (code >= 48 && code <= 57) || (code >= 65 && code <= 90)
    || (code >= 97 && code <= 122) || code >= 0x4e00;
}

/** 查询（小写）里是否出现了整词 key（前后不是字母数字/汉字）。 */
function hasAsciiWord(lowerQuery: string, key: string): boolean {
  let from = 0;
  while (from <= lowerQuery.length - key.length) {
    const at = lowerQuery.indexOf(key, from);
    if (at < 0) {
      return false;
    }
    const before = at > 0 ? lowerQuery.charAt(at - 1) : '';
    const after = at + key.length < lowerQuery.length ? lowerQuery.charAt(at + key.length) : '';
    const okBefore = before === '' || !isWordChar(before);
    const okAfter = after === '' || !isWordChar(after);
    if (okBefore && okAfter) {
      return true;
    }
    from = at + 1;
  }
  return false;
}

/**
 * 展开查询：返回「原查询 + 命中的别名扩展词」。
 *
 * 不在查询里已有的词才追加；扩展词之间用空格分隔，交给原有切词处理。
 */
export function expandQuery(query: string, table: AliasEntry[] = DEFAULT_ALIASES): string {
  const lower = query.toLowerCase();
  const added: string[] = [];
  for (let i = 0; i < table.length; i++) {
    const entry = table[i];
    const key = entry.key;
    const lowerKey = key.toLowerCase();
    let matched = false;
    if (isAsciiKey(lowerKey)) {
      matched = hasAsciiWord(lower, lowerKey);
    } else {
      matched = query.indexOf(key) >= 0;
    }
    if (!matched) {
      continue;
    }
    for (let j = 0; j < entry.expansions.length; j++) {
      const ex = entry.expansions[j];
      if (ex.length === 0) {
        continue;
      }
      if (lower.indexOf(ex.toLowerCase()) >= 0) {
        continue;
      }
      if (added.indexOf(ex) < 0) {
        added.push(ex);
      }
    }
  }
  if (added.length === 0) {
    return query;
  }
  return query + ' ' + added.join(' ');
}
