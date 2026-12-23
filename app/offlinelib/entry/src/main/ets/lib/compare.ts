/**
 * 内容对照：并排抽取两份材料里的事实差异。
 *
 * 只做「呈现」，不做「裁决」：
 *   - 抽取日期、时间、地点、金额、变更词、编号六类事实；
 *   - 逐类给出 A 独有、B 独有的值以及值所在的原句；
 *   - 原文没有明确日期时，不按导入顺序推断哪份有效——由用户看原句后判断。
 * 全部是确定性规则（正则 + 切词），零依赖，ArkTS 可用。
 */

import { DocItem } from './types';
import { isDuplicateText } from './relation';
import { terms, isIdentifierTerm } from './tokenize';

export type FactKind = 'date' | 'time' | 'place' | 'amount' | 'change' | 'identifier' | 'schedule';

export const FACT_KINDS: FactKind[] = ['date', 'time', 'place', 'amount', 'change', 'identifier'];

export interface Fact {
  kind: FactKind;
  value: string;
  sentence: string;
}

export interface FactDiff {
  kind: FactKind;
  onlyA: string[];
  onlyB: string[];
  sentencesA: string[];
  sentencesB: string[];
}

export interface ComparisonResult {
  aId: string;
  bId: string;
  sentencesA: string[];
  sentencesB: string[];
  diffs: FactDiff[];
  /** 忽略首尾空白后相同。 */
  identical: boolean;
  /** 正文相同或仅增加转发前缀。 */
  duplicate: boolean;
  /** 存在事实差异。 */
  hasConflict: boolean;
}

/** 按句号、问号、叹号、分号、换行切句，保留原句（去掉首尾空白）。 */
export function splitSentences(text: string): string[] {
  const out: string[] = [];
  let cur = '';
  for (let i = 0; i < text.length; i++) {
    const ch = text.charAt(i);
    if (ch === '\n' || ch === '\r') {
      if (cur.trim().length > 0) {
        out.push(cur.trim());
      }
      cur = '';
      continue;
    }
    cur += ch;
    if (ch === '。' || ch === '！' || ch === '？' || ch === '；' || ch === '!' || ch === '?' || ch === ';') {
      if (cur.trim().length > 0) {
        out.push(cur.trim());
      }
      cur = '';
    }
  }
  if (cur.trim().length > 0) {
    out.push(cur.trim());
  }
  return out;
}

function pushUnique(list: string[], value: string): void {
  if (value.length > 0 && list.indexOf(value) < 0) {
    list.push(value);
  }
}

function collectRegex(sentence: string, re: RegExp, out: string[]): void {
  re.lastIndex = 0;
  let m: RegExpExecArray | null = re.exec(sentence);
  while (m !== null) {
    pushUnique(out, m[0].trim());
    if (m[0].length === 0) {
      re.lastIndex += 1;
    }
    m = re.exec(sentence);
  }
}

/**
 * 去掉地点匹配前面顺带吃进来的介词/动词（「在东楼301」→「东楼301」、「至西楼205」→「西楼205」）。
 */
function cleanPlace(value: string): string {
  value = value.replace(/^[一二三四五六日天](?=[东西南北中]楼)/, '');
  const leading = '在至到于从去往是为的了';
  let v = value.trim();
  while (v.length > 1 && leading.indexOf(v.charAt(0)) >= 0) {
    v = v.substring(1);
  }
  return v;
}

/** 抽取一句话里的各类事实值（去重、保持出现顺序）。 */
export function extractFromSentence(sentence: string): Fact[] {
  const facts: Fact[] = [];

  const dates: string[] = [];
  collectRegex(sentence,
    /\d{4}[-/年]\d{1,2}[-/月]\d{1,2}日?|\d{1,2}月\d{1,2}日|(?:周|星期)[一二三四五六日天]/g, dates);
  for (let i = 0; i < dates.length; i++) {
    facts.push({ kind: 'date', value: dates[i], sentence: sentence });
  }

  const times: string[] = [];
  collectRegex(sentence,
    /(?:[01]?\d|2[0-3])[:：][0-5]\d|(?:上午|下午|中午|晚上|凌晨|早上)?[零一二两三四五六七八九十\d]{1,3}点(?:半|[零一二三四五六七八九十\d]{1,3}分)?|上午|下午|中午|晚上|凌晨|早上/g,
    times);
  for (let i = 0; i < times.length; i++) {
    facts.push({ kind: 'time', value: times[i], sentence: sentence });
  }

  const places: string[] = [];
  collectRegex(sentence,
    /[东西南北中]?[\u4e00-\u9fa5]{0,2}(?:楼|室|厅|馆|校区|教室)\s*[A-Za-z0-9]{0,6}/g, places);
  for (let i = 0; i < places.length; i++) {
    facts.push({ kind: 'place', value: cleanPlace(places[i]), sentence: sentence });
  }

  const amounts: string[] = [];
  collectRegex(sentence, /[+-]?\d+(?:\.\d+)?\s*(?:万元|元|块)/g, amounts);
  for (let i = 0; i < amounts.length; i++) {
    facts.push({ kind: 'amount', value: amounts[i], sentence: sentence });
  }

  const changes: string[] = [];
  collectRegex(sentence,
    /改至|改为|变更为|变更|取消|延期|推迟|暂停|不再|无需|不得|禁止|作废|仍然有效/g, changes);
  for (let i = 0; i < changes.length; i++) {
    facts.push({ kind: 'change', value: changes[i], sentence: sentence });
  }

  // 金额、日期、时间和房间号已单独展示，不再作为编号重复报告。
  let remainder = sentence;
  for (let i = 0; i < facts.length; i++) {
    remainder = remainder.split(facts[i].value).join(' ');
  }
  const ts = terms(remainder);
  const ids: string[] = [];
  for (let i = 0; i < ts.length; i++) {
    if (isIdentifierTerm(ts[i])) {
      pushUnique(ids, ts[i]);
    }
  }
  for (let i = 0; i < ids.length; i++) {
    facts.push({ kind: 'identifier', value: ids[i], sentence: sentence });
  }

  return facts;
}

/** 抽取整段文本的全部事实（逐句抽取，保留所在原句）。 */
export function extractFacts(text: string): Fact[] {
  const sentences = splitSentences(text);
  const out: Fact[] = [];
  for (let i = 0; i < sentences.length; i++) {
    const fs = extractFromSentence(sentences[i]);
    for (let j = 0; j < fs.length; j++) {
      out.push(fs[j]);
    }
  }
  return out;
}

function canonical(kind: FactKind, value: string): string {
  if (kind === 'date') {
    return value.replace('星期', '周').replace('周天', '周日')
      .replace(/[年月\/]/g, '-').replace(/日$/, '').replace(/-0(\d)/g, '-$1');
  }
  if (kind === 'time') {
    return value.replace('：', ':').replace(/^0(\d):/, '$1:');
  }
  if (kind === 'amount') {
    return value.replace(/\s/g, '').replace(/(\.\d*?)0+(?=万?元|块)/, '$1').replace(/\.(?=万?元|块)/, '');
  }
  return value;
}

function valuesOfKind(facts: Fact[], kind: FactKind): string[] {
  const out: string[] = [];
  for (let i = 0; i < facts.length; i++) {
    if (facts[i].kind === kind) {
      pushUnique(out, canonical(kind, facts[i].value));
    }
  }
  return out;
}

function sentencesWithValues(facts: Fact[], kind: FactKind, values: string[]): string[] {
  const out: string[] = [];
  for (let i = 0; i < facts.length; i++) {
    if (facts[i].kind !== kind) {
      continue;
    }
    if (values.indexOf(canonical(kind, facts[i].value)) >= 0) {
      pushUnique(out, facts[i].sentence);
    }
  }
  return out;
}

function schedules(facts: Fact[]): Fact[] {
  const groups = new Map<string, Fact[]>();
  facts.forEach((f: Fact) => {
    if (f.kind === 'date' || f.kind === 'place') {
      const group: Fact[] = groups.get(f.sentence) ?? [];
      group.push(f);
      groups.set(f.sentence, group);
    }
  });
  const result: Fact[] = [];
  groups.forEach((group: Fact[], sentence: string) => {
    if (group.length === 2 && group[0].kind === 'date' && group[1].kind === 'place') {
      result.push({ kind: 'schedule', value: canonical('date', group[0].value) + ' · ' + group[1].value, sentence: sentence });
    }
  });
  return result;
}

/** 比对两段文本：原句列表 + 各类事实差异。 */
export function compareTexts(aText: string, bText: string): ComparisonResult {
  const sentencesA = splitSentences(aText);
  const sentencesB = splitSentences(bText);
  const factsA = extractFacts(aText);
  const factsB = extractFacts(bText);
  const diffs: FactDiff[] = [];

  for (let k = 0; k < FACT_KINDS.length; k++) {
    const kind = FACT_KINDS[k];
    const va = valuesOfKind(factsA, kind);
    const vb = valuesOfKind(factsB, kind);
    const onlyA: string[] = [];
    const onlyB: string[] = [];
    for (let i = 0; i < va.length; i++) {
      if (vb.indexOf(va[i]) < 0) {
        onlyA.push(va[i]);
      }
    }
    for (let i = 0; i < vb.length; i++) {
      if (va.indexOf(vb[i]) < 0) {
        onlyB.push(vb[i]);
      }
    }
    if (onlyA.length === 0 && onlyB.length === 0) {
      continue;
    }
    diffs.push({
      kind: kind,
      onlyA: onlyA,
      onlyB: onlyB,
      sentencesA: sentencesWithValues(factsA, kind, onlyA),
      sentencesB: sentencesWithValues(factsB, kind, onlyB)
    });
  }

  // 字段集合相同也可能交换了日程。只比较同句中明确的一日期一地点。
  if (diffs.length === 0) {
    const left = schedules(factsA);
    const right = schedules(factsB);
    if (left.length >= 2 && right.length >= 2) {
      const changedA = left.filter((f: Fact) => !right.some((g: Fact) => g.value === f.value));
      const changedB = right.filter((f: Fact) => !left.some((g: Fact) => g.value === f.value));
      if (changedA.length > 0 && changedB.length > 0) {
        diffs.push({ kind: 'schedule', onlyA: changedA.map((f: Fact) => f.value),
          onlyB: changedB.map((f: Fact) => f.value), sentencesA: changedA.map((f: Fact) => f.sentence),
          sentencesB: changedB.map((f: Fact) => f.sentence) });
      }
    }
  }
  const na = aText.trim();
  const nb = bText.trim();
  const identical = na === nb;
  const duplicate = identical || isDuplicateText(aText, bText) || isDuplicateText(bText, aText);
  return {
    aId: '',
    bId: '',
    sentencesA: sentencesA,
    sentencesB: sentencesB,
    diffs: diffs,
    identical: identical,
    duplicate: duplicate,
    hasConflict: diffs.length > 0
  };
}

/** 比对两份资料。 */
export function compareDocuments(a: DocItem, b: DocItem): ComparisonResult {
  const r = compareTexts(a.text, b.text);
  r.aId = a.id;
  r.bId = b.id;
  return r;
}
