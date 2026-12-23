/**
 * 资料关联：把「同一件事」的多份材料找出来。
 *
 * 信号只来自文本本身（不联网、不调模型）：
 *   - 共享混合编号或长数字编号——强信号；
 *   - 共享至少 2 个双字/英文词项（同一主题、同一事项的表述）；
 *   - 文本二元组 Jaccard 相似度（近似重复）；
 *   - 仅多出转发前缀→ 判为另一份的重复转发。
 *
 * 只输出候选关联与「重复转发」标记，不做有效性判定：
 * 哪份是最终版、该采用哪条，交给用户对照原句后判断。
 *
 * ⚠️ 纯 TS，零依赖，ArkTS 可用。
 */

import { DocItem } from './types';
import { terms, isCJK, isIdentifierTerm } from './tokenize';

export type RelationKind = 'duplicate' | 'related';

export interface RelatedDoc {
  docId: string;
  /** duplicate = 这份是锚点资料的重复转发/副本；related = 同一事项的相关资料。 */
  relation: RelationKind;
  /** 归一化文本的二元组 Jaccard 相似度（0..1）。 */
  similarity: number;
  /** 共享的双字/英文词项（已去重）。 */
  sharedTerms: string[];
  /** 共享的编号词项（已去重）。 */
  sharedIds: string[];
}

/** 只保留 CJK 与字母数字，转小写，去空白、标点和其他符号。 */
export function normalizeText(text: string): string {
  const lower = text.toLowerCase();
  let out = '';
  for (let i = 0; i < lower.length; i++) {
    const ch = lower.charAt(i);
    const c = ch.charCodeAt(0);
    const isAlnum = (c >= 48 && c <= 57) || (c >= 97 && c <= 122);
    if (isAlnum || isCJK(ch)) {
      out += ch;
    }
  }
  return out;
}

function bigramSet(norm: string): Map<string, boolean> {
  const set: Map<string, boolean> = new Map<string, boolean>();
  if (norm.length === 0) {
    return set;
  }
  if (norm.length === 1) {
    set.set(norm, true);
    return set;
  }
  for (let i = 0; i + 1 < norm.length; i++) {
    set.set(norm.substring(i, i + 2), true);
  }
  return set;
}

/** 两份文本的二元组 Jaccard 相似度。任一为空返回 0。 */
export function textSimilarity(a: string, b: string): number {
  return similarityOfSets(bigramSet(normalizeText(a)), bigramSet(normalizeText(b)));
}

function similarityOfSets(sa: Map<string, boolean>, sb: Map<string, boolean>): number {
  if (sa.size === 0 || sb.size === 0) {
    return 0;
  }
  let inter = 0;
  sa.forEach((_v: boolean, k: string) => {
    if (sb.has(k)) {
      inter += 1;
    }
  });
  const union = sa.size + sb.size - inter;
  return union > 0 ? inter / union : 0;
}

/** 保留小数点、负号和追加说明，只允许明确的转发前缀。 */
export function isDuplicateText(anchorText: string, otherText: string): boolean {
  const a = anchorText.trim();
  const b = otherText.trim();
  return a.length >= 4 && (a === b || b.replace(/^转发(?:旧通知|通知|原文)?[：:]\s*/, '') === a);
}

function relationText(doc: DocItem): string {
  if (doc.title === '未命名资料' || doc.title.startsWith('图片导入 ')) {
    return doc.text;
  }
  return doc.title + ' ' + doc.text;
}

function uniqueTerms(text: string): string[] {
  const ts = terms(text);
  const seen: Map<string, boolean> = new Map<string, boolean>();
  const out: string[] = [];
  for (let i = 0; i < ts.length; i++) {
    const t = ts[i];
    if (t.length < 2) {
      continue;
    }
    if (seen.has(t)) {
      continue;
    }
    seen.set(t, true);
    out.push(t);
  }
  return out;
}

// 共享年份、金额或房间号不能单独建立关联。
function strongId(t: string): boolean {
  if (/^(19|20)\d{2}(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])$/.test(t)) {
    return false;
  }
  return isIdentifierTerm(t) && (/[a-zA-Z]/.test(t) || /^\d{8,}$/.test(t));
}

export function relationKeys(doc: DocItem): string[] {
  const body = uniqueTerms(doc.text);
  if (!body.some((t: string) => !isIdentifierTerm(t) || strongId(t))) {
    return [];
  }
  return uniqueTerms(relationText(doc)).filter((t: string) => !isIdentifierTerm(t) || strongId(t));
}

/**
 * 找出与 anchorId 同一事项的相关资料。
 *
 * threshold：文本二元组相似度达到该值也算相关（默认 0.3）。
 * 返回 duplicate 在前，其后按 similarity 降序、sharedTerms 数量降序。
 */
export function findRelatedDocuments(
  docs: DocItem[],
  anchorId: string,
  threshold: number = 0.3
): RelatedDoc[] {
  let anchor: DocItem | undefined = undefined;
  for (let i = 0; i < docs.length; i++) {
    if (docs[i].id === anchorId) {
      anchor = docs[i];
      break;
    }
  }
  if (anchor === undefined) {
    return [];
  }
  const anchorText = anchor.text;
  const anchorGrams = bigramSet(normalizeText(anchorText));
  const anchorTerms = uniqueTerms(relationText(anchor));
  const anchorIds = anchorTerms.filter(strongId);
  const anchorTermSet: Map<string, boolean> = new Map<string, boolean>();
  for (let i = 0; i < anchorTerms.length; i++) {
    if (!isIdentifierTerm(anchorTerms[i])) {
      anchorTermSet.set(anchorTerms[i], true);
    }
  }
  const anchorIdSet: Map<string, boolean> = new Map<string, boolean>();
  for (let i = 0; i < anchorIds.length; i++) {
    anchorIdSet.set(anchorIds[i], true);
  }

  const out: RelatedDoc[] = [];
  for (let i = 0; i < docs.length; i++) {
    const d = docs[i];
    if (d.id === anchor.id) {
      continue;
    }
    const duplicate = isDuplicateText(anchorText, d.text);
    const similarity = similarityOfSets(anchorGrams, bigramSet(normalizeText(d.text)));
    const otherTerms = uniqueTerms(relationText(d));
    const sharedTerms: string[] = [];
    for (let j = 0; j < otherTerms.length; j++) {
      const t = otherTerms[j];
      if (isIdentifierTerm(t)) {
        continue;
      }
      if (anchorTermSet.has(t)) {
        sharedTerms.push(t);
      }
    }
    const otherIds = otherTerms.filter(strongId);
    const sharedIds: string[] = [];
    for (let j = 0; j < otherIds.length; j++) {
      if (anchorIdSet.has(otherIds[j])) {
        sharedIds.push(otherIds[j]);
      }
    }
    const related = duplicate || (sharedTerms.length > 0 && similarity >= threshold)
      || sharedIds.length > 0 || sharedTerms.length >= 2;
    if (!related) {
      continue;
    }
    out.push({
      docId: d.id,
      relation: duplicate ? 'duplicate' : 'related',
      similarity: similarity,
      sharedTerms: sharedTerms,
      sharedIds: sharedIds
    });
  }
  out.sort((a: RelatedDoc, b: RelatedDoc) => {
    if (a.relation !== b.relation) {
      return a.relation === 'duplicate' ? -1 : 1;
    }
    if (b.similarity !== a.similarity) {
      return b.similarity - a.similarity;
    }
    return b.sharedTerms.length - a.sharedTerms.length;
  });
  return out;
}
