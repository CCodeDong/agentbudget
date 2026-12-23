/**
 * 三个方向的增强测试：智能检索 / 资料关联 / 内容对照。
 *
 * 复用同一批 6 份构造材料（与 docs/离线资料库-产品局限与竞品调研.md 第三节一致）：
 *   1 答辩通知   2 场地变更   3 群聊转发   4 课程要求   5 缓存复习   6 耳机保修凭证
 *
 * RUN: python tools/olib.py test
 */

import { test } from 'node:test';
import assert from 'node:assert/strict';

import { LibraryService } from '../src/pipeline';
import { FakeOcrEngine } from '../src/ocr';
import { DocItem, SearchOptions, Hit } from '../src/types';
import { expandQuery, DEFAULT_ALIASES } from '../src/aliases';
import { isIdentifierTerm } from '../src/tokenize';
import { groupHitsByDocument } from '../src/search';
import { normalizeText, textSimilarity, findRelatedDocuments, isDuplicateText } from '../src/relation';
import { compareDocuments, compareTexts, extractFacts, splitSentences } from '../src/compare';

const BUDGET = { latencyBudgetMs: 100000, memoryBudgetKb: 1000000, batteryPercent: 90 };
const OPTS_AUTO: SearchOptions = { topK: 0, minK: 1, maxK: 20, mergeAdjacent: true };
const OPTS_EXPAND: SearchOptions = { topK: 20, minK: 1, maxK: 20, mergeAdjacent: true };
const OPTS_SMART: SearchOptions = {
  topK: 0, minK: 1, maxK: 20, mergeAdjacent: true,
  titleWeight: 2, expandAliases: true, exactIdBoost: true
};

const MATERIALS: DocItem[] = [
  { id: 'd1', title: '答辩通知', source: 'note', uri: 'note://1', addedAt: 1,
    text: '移动应用答辩定于周五下午两点在东楼301举行。' },
  { id: 'd2', title: '场地变更', source: 'note', uri: 'note://2', addedAt: 2,
    text: '移动应用答辩改至西楼205，时间不变。' },
  { id: 'd3', title: '群聊转发', source: 'note', uri: 'note://3', addedAt: 3,
    text: '转发旧通知：移动应用答辩定于周五下午两点在东楼301举行。' },
  { id: 'd4', title: '课程要求', source: 'note', uri: 'note://4', addedAt: 4,
    text: '移动应用答辩需携带学生证。' },
  { id: 'd5', title: '缓存复习', source: 'note', uri: 'note://5', addedAt: 5,
    text: '最近最少使用算法会淘汰最久未访问的页面。' },
  { id: 'd6', title: '耳机保修凭证', source: 'note', uri: 'note://6', addedAt: 6,
    text: '商品编号 AB923，购买日期五月一日。' }
];

async function buildService(docs: DocItem[]): Promise<LibraryService> {
  const svc = new LibraryService(new FakeOcrEngine());
  for (let i = 0; i < docs.length; i++) {
    const d = docs[i];
    await svc.importDocument({ title: d.title, source: 'note', uri: d.uri, text: d.text });
  }
  return svc;
}

function docIdsOf(hits: Hit[]): string[] {
  return hits.map((h: Hit) => h.chunk.docId);
}

// ---------------------------------------------------------------------------
// 智能检索
// ---------------------------------------------------------------------------

test('基础：isIdentifierTerm 识别含数字且长度>=2 的词项', () => {
  assert.equal(isIdentifierTerm('ab923'), true);
  assert.equal(isIdentifierTerm('301'), true);
  assert.equal(isIdentifierTerm('a'), false);
  assert.equal(isIdentifierTerm('lru'), false);
  assert.equal(isIdentifierTerm('答辩'), false);
});

test('智能检索：标题只出现在标题里的查询默认查不到，开启 titleWeight 后命中', async () => {
  const svc = await buildService(MATERIALS);
  const off = svc.query('缓存复习', BUDGET, OPTS_AUTO);
  assert.equal(off.hits.length, 0, '默认不索引标题，保持旧行为');

  const on = svc.query('缓存复习', BUDGET, { ...OPTS_AUTO, titleWeight: 2 });
  assert.ok(on.hits.length >= 1, '开启标题权重后应命中');
  assert.equal(on.hits[0].chunk.docId, 'd5');
  assert.equal(on.hits[0].chunk.text, '缓存复习');
  assert.equal(on.hits[0].chunk.id, 'd5#title');
  assert.ok(on.hits[0].spans.length > 0, '标题命中也要有高亮区间');
});

test('智能检索：标题命中不会和正文块被 mergeAdjacentHits 合并', async () => {
  // 正文和标题都含「预算调度」，两条命中应保持各自独立
  const svc = await buildService([
    { id: 'x', title: '预算调度笔记', source: 'note', uri: 'u', addedAt: 1,
      text: '预算调度是本文主题，正文继续说明。' }
  ]);
  const r = svc.query('预算调度', BUDGET,
    { topK: 10, minK: 1, maxK: 10, mergeAdjacent: true, titleWeight: 2 });
  assert.ok(r.hits.length >= 1);
  for (let i = 0; i < r.hits.length; i++) {
    const id = r.hits[i].chunk.id;
    assert.ok(id === 'x#title' || id.indexOf('x#title') < 0,
      '标题命中不应被拼进正文块');
  }
});

test('智能检索：删除 / 替换 / load 后标题索引同步', async () => {
  const svc = await buildService(MATERIALS);
  const opts: SearchOptions = { topK: 5, minK: 1, maxK: 5, titleWeight: 2 };
  assert.ok(svc.query('缓存复习', BUDGET, opts).hits.length >= 1);

  // 删除后标题索引也要失效
  const d5 = svc.documents().filter((d: DocItem) => d.title === '缓存复习')[0];
  assert.equal(svc.removeDocument(d5.id), true);
  assert.equal(svc.query('缓存复习', BUDGET, opts).hits.length, 0);

  // 替换标题后旧标题失效、新标题可查
  const d1 = svc.documents().filter((d: DocItem) => d.title === '答辩通知')[0];
  await svc.replaceDocument(d1.id, {
    title: '考试安排', source: 'note', uri: 'note://new', text: d1.text
  });
  const oldTitleHits = svc.query('答辩通知', BUDGET, opts).hits;
  let hasOldTitleChunk = false;
  for (let i = 0; i < oldTitleHits.length; i++) {
    if (oldTitleHits[i].chunk.id === d1.id + '#title') {
      hasOldTitleChunk = true;
    }
  }
  assert.equal(hasOldTitleChunk, false, '旧标题的标题命中应已移除');
  const newTitleHits = svc.query('考试安排', BUDGET, opts).hits;
  let hasNewTitle = false;
  for (let i = 0; i < newTitleHits.length; i++) {
    if (newTitleHits[i].chunk.docId === d1.id) {
      hasNewTitle = true;
    }
  }
  assert.equal(hasNewTitle, true, '新标题应可查');

  // load 重建索引后标题仍可查
  const json = svc.save();
  const svc2 = new LibraryService(new FakeOcrEngine());
  svc2.load(json);
  assert.ok(svc2.query('考试安排', BUDGET, opts).hits.length >= 1);
  assert.ok(svc2.query('耳机保修', BUDGET, opts).hits.length >= 1);
});

test('智能检索：别名扩展 LRU → 最近最少使用', async () => {
  assert.equal(expandQuery('LRU'), 'LRU 最近最少使用');
  assert.equal(expandQuery('lru'), 'lru 最近最少使用');
  assert.equal(expandQuery('不要乱扩展'), '不要乱扩展');
  assert.ok(DEFAULT_ALIASES.length >= 2);
  // 整词匹配：xlru 不应命中 lru
  assert.equal(expandQuery('xlru'), 'xlru');

  const svc = await buildService(MATERIALS);
  const off = svc.query('LRU', BUDGET, OPTS_AUTO);
  assert.equal(off.hits.length, 0, '关闭别名时 LRU 查不到全称');
  const on = svc.query('LRU', BUDGET, { ...OPTS_AUTO, expandAliases: true });
  assert.ok(on.hits.length >= 1);
  assert.equal(on.hits[0].chunk.docId, 'd5');
});

test('智能检索：编号精确命中加分', async () => {
  const svc = await buildService([
    { id: 'n1', title: '普通说明', source: 'note', uri: 'u1', addedAt: 1,
      text: '资料编号说明：编号只是形式，本段没有具体值。' },
    { id: 'n2', title: '保修凭证', source: 'note', uri: 'u2', addedAt: 2,
      text: '商品编号 AB923，购买日期五月一日。' }
  ]);
  const noBoost = svc.query('编号 AB923', BUDGET, { topK: 5, minK: 1, maxK: 5 });
  assert.ok(noBoost.hits.some((h: Hit) => h.chunk.text.indexOf('AB923') >= 0));
  const boosted = svc.query('编号 AB923', BUDGET,
    { topK: 5, minK: 1, maxK: 5, exactIdBoost: true });
  assert.ok(boosted.hits[0].chunk.text.indexOf('AB923') >= 0, '开启编号加权后精确编号排第一');
});

test('智能检索：展开其余匹配能看到被 k 截掉的改址通知', async () => {
  const svc = await buildService(MATERIALS);
  const base = svc.query('答辩地点', BUDGET, OPTS_AUTO);
  const baseIds = docIdsOf(base.hits);
  assert.equal(baseIds.indexOf('d2') < 0, true, '默认 k 截断时看不到改址通知');

  const expanded = svc.query('答辩地点', BUDGET, OPTS_EXPAND);
  const expIds = docIdsOf(expanded.hits);
  assert.ok(expIds.indexOf('d2') >= 0, '展开其余匹配应包含改址通知 d2');
  assert.ok(expIds.indexOf('d4') >= 0, '展开其余匹配应包含课程要求 d4');
  assert.ok(expIds.indexOf('d1') >= 0, '原通知仍在');
});

test('智能检索：标题 + 别名 + 编号一起开启的综合查询', async () => {
  const svc = await buildService(MATERIALS);
  const titleHit = svc.query('耳机保修', BUDGET, OPTS_SMART);
  assert.equal(titleHit.hits[0].chunk.docId, 'd6');

  const idHit = svc.query('AB923', BUDGET, OPTS_SMART);
  assert.equal(idHit.hits[0].chunk.docId, 'd6', '精确编号在综合模式下仍排第一');

  const aliasHit = svc.query('lru', BUDGET, OPTS_SMART);
  assert.equal(aliasHit.hits[0].chunk.docId, 'd5');
});

test('智能检索：groupHitsByDocument 按资料聚合且不丢命中块', async () => {
  const svc = await buildService(MATERIALS);
  const r = svc.query('移动应用答辩', BUDGET, { topK: 20, minK: 1, maxK: 20, mergeAdjacent: true });
  const groups = groupHitsByDocument(r.hits);
  let total = 0;
  for (let i = 0; i < groups.length; i++) {
    total += groups[i].hits.length;
    assert.equal(groups[i].best.chunk.docId, groups[i].docId);
    assert.equal(groups[i].score, groups[i].best.score);
    if (i > 0) {
      assert.ok(groups[i - 1].score >= groups[i].score, '组间按最高分降序');
    }
  }
  assert.equal(total, r.hits.length, '聚合不丢任何命中块');
  const ids = groups.map((g) => g.docId);
  assert.equal(new Set(ids).size, ids.length, '每份资料只出现一组');
});

// ---------------------------------------------------------------------------
// 资料关联
// ---------------------------------------------------------------------------

test('关联：normalizeText 去标点空白、保留中文与字母数字并小写', () => {
  assert.equal(normalizeText('AB923，购买 日期！'), 'ab923购买日期');
  assert.equal(textSimilarity('同一段文字', '同一段文字'), 1);
  assert.equal(textSimilarity('', '任何内容'), 0);
});

test('关联：1/2/3/4 归为同一事项，5/6 不相关，3 判为 1 的重复转发', () => {
  const rel = findRelatedDocuments(MATERIALS, 'd1');
  const ids = rel.map((r) => r.docId);
  assert.deepEqual(ids.slice().sort(), ['d2', 'd3', 'd4']);
  const d3 = rel.filter((r) => r.docId === 'd3')[0];
  assert.equal(d3.relation, 'duplicate', '转发旧通知是 d1 的副本');
  const d2 = rel.filter((r) => r.docId === 'd2')[0];
  assert.equal(d2.relation, 'related');
  assert.ok(d2.sharedTerms.indexOf('答辩') >= 0, '共享主题词');
  assert.equal(ids.indexOf('d5') < 0, true);
  assert.equal(ids.indexOf('d6') < 0, true);
  // 重复项排在相关项前面
  assert.equal(rel[0].relation, 'duplicate');
});

test('关联：仅允许明确的转发前缀', () => {
  assert.equal(isDuplicateText('移动应用答辩定于周五下午两点在东楼301举行。',
    '转发旧通知：移动应用答辩定于周五下午两点在东楼301举行。'), true);
  assert.equal(isDuplicateText('转发旧通知：移动应用答辩定于周五下午两点在东楼301举行。',
    '移动应用答辩定于周五下午两点在东楼301举行。'), false);
  assert.equal(isDuplicateText('短文本', '短文本的更长版本'), false, '锚点太短不判重');
});

test('关联：共享编号可作为同一事项的强信号', () => {
  const docs: DocItem[] = [
    { id: 'a', title: '订单', source: 'note', uri: 'u', addedAt: 1, text: '设备编号 AB923 的发票与订单。' },
    { id: 'b', title: '发票', source: 'note', uri: 'u', addedAt: 2, text: '凭证记录：AB923，金额三百元。' },
    { id: 'c', title: '无关', source: 'note', uri: 'u', addedAt: 3, text: '这是一份完全无关的课程笔记。' }
  ];
  const rel = findRelatedDocuments(docs, 'a');
  assert.equal(rel.length, 1);
  assert.equal(rel[0].docId, 'b');
  assert.ok(rel[0].sharedIds.indexOf('ab923') >= 0);
});

// ---------------------------------------------------------------------------
// 内容对照
// ---------------------------------------------------------------------------

test('对照：splitSentences 按标点与换行切句并保留原句', () => {
  const ss = splitSentences('第一句。第二句！第三句？\n第四句');
  assert.deepEqual(ss, ['第一句。', '第二句！', '第三句？', '第四句']);
});

test('对照：抽取日期、时间、地点、金额、变更词与编号', () => {
  const facts = extractFacts('会议改至西楼205，周五下午两点开始，费用50元，编号 AB923。');
  const kinds = new Set(facts.map((f) => f.kind));
  assert.ok(kinds.has('place'));
  assert.ok(kinds.has('date'));
  assert.ok(kinds.has('time'));
  assert.ok(kinds.has('amount'));
  assert.ok(kinds.has('change'));
  assert.ok(kinds.has('identifier'));
  const place = facts.filter((f) => f.kind === 'place').map((f) => f.value);
  assert.ok(place.some((v) => v.indexOf('西楼205') >= 0), '地点值包含西楼205');
});

test('对照：原通知 vs 改址通知能看出地点和变更词差异', () => {
  const r = compareDocuments(MATERIALS[0], MATERIALS[1]);
  const kinds = r.diffs.map((d) => d.kind);
  assert.ok(kinds.indexOf('place') >= 0, '应有地点差异');
  assert.ok(kinds.indexOf('change') >= 0, '应有变更词差异（改至）');
  const place = r.diffs.filter((d) => d.kind === 'place')[0];
  assert.deepEqual(place.onlyA, ['东楼301']);
  assert.deepEqual(place.onlyB, ['西楼205']);
  assert.ok(place.sentencesA[0].indexOf('东楼301') >= 0);
  assert.ok(place.sentencesB[0].indexOf('西楼205') >= 0);
  assert.equal(r.hasConflict, true);
  assert.equal(r.identical, false);
  assert.equal(r.aId, 'd1');
  assert.equal(r.bId, 'd2');
  assert.ok(r.sentencesA.length >= 1 && r.sentencesB.length >= 1);
});

test('对照：相同文本 identical，重复转发 duplicate', () => {
  const same = compareTexts(MATERIALS[0].text, MATERIALS[0].text);
  assert.equal(same.identical, true);
  assert.equal(same.diffs.length, 0);
  assert.equal(same.hasConflict, false);

  const forward = compareDocuments(MATERIALS[0], MATERIALS[2]);
  assert.equal(forward.identical, false);
  assert.equal(forward.duplicate, true, '转发旧通知包含原通知全文');
  assert.equal(forward.diffs.length, 0, '事实相同，无差异项');

  const reverse = compareDocuments(MATERIALS[2], MATERIALS[0]);
  assert.equal(reverse.duplicate, true);
});

test('对照：追加更正和否定不能被当成副本', () => {
  const original = '答辩地点为东楼301。';
  for (const updated of [original + '更正：改至西楼205。', '取消：' + original]) {
    assert.equal(compareTexts(original, updated).duplicate, false);
    assert.equal(compareTexts(updated, original).duplicate, false);
    assert.equal(compareTexts(original, updated).hasConflict, true);
  }
});

test('对照：金额中的小数点不能被归一化掉', () => {
  const result = compareTexts('费用为1.50元', '费用为150元');
  assert.equal(result.identical, false);
  assert.equal(result.duplicate, false);
  assert.equal(result.hasConflict, true);
});

test('关联：共同年份、短数字不能单独建立关联', () => {
  const a: DocItem = { id: 'a', title: '', source: 'note', uri: 'a', addedAt: 1, text: '2026年报销清单' };
  const b: DocItem = { id: 'b', title: '', source: 'note', uri: 'b', addedAt: 2, text: '2026届毕业典礼' };
  assert.equal(findRelatedDocuments([a, b], 'a').length, 0);
  a.text = '301教室'; b.text = '301元';
  assert.equal(findRelatedDocuments([a, b], 'a').length, 0);
  a.text = '订单12345678'; b.text = '售后12345678';
  assert.equal(findRelatedDocuments([a, b], 'a').length, 1);
});

test('关联：系统生成的默认标题不作为共同主题', () => {
  for (const title of ['未命名资料', '图片导入 2026/12/23']) {
    const a: DocItem = { id: 'a', title: title, source: 'note', uri: 'a', addedAt: 1, text: '高数复习' };
    const b: DocItem = { id: 'b', title: title, source: 'note', uri: 'b', addedAt: 2, text: '洗衣机发票' };
    assert.equal(findRelatedDocuments([a, b], 'a').length, 0);
  }
});

test('检索：纯标题中的精确编号也能加权', async () => {
  const svc = await buildService([{ id: 'ticket', title: '订单 AB923', source: 'note',
    uri: 'ticket', addedAt: 1, text: '凭证已保存' }]);
  const plain = svc.query('AB923', BUDGET, { topK: 1, minK: 1, maxK: 1, titleWeight: 2 });
  const smart = svc.query('AB923', BUDGET, OPTS_SMART);
  assert.ok(smart.hits[0].score > plain.hits[0].score);
});

test('编号容错：默认关闭、零命中时仅允许一处，精确结果优先', async () => {
  const svc = await buildService(MATERIALS);
  const opts: SearchOptions = { topK: 5, minK: 1, maxK: 5, titleWeight: 2, ocrFallback: true };
  await svc.importDocument({ title: '凭证', source: 'note', uri: 'x', text: 'AX1O02' });
  assert.equal(svc.query('AX1002', BUDGET, OPTS_SMART).hits.length, 0);
  const similar = svc.query('AX1002', BUDGET, opts);
  assert.equal(similar.approximate, true);
  assert.equal(similar.hits[0].chunk.text, 'AX1O02');
  assert.equal(svc.query('AX10O2', BUDGET, opts).hits.length, 0);
  await svc.importDocument({ title: 'AX1002', source: 'note', uri: 'y', text: '准确编号' });
  const exact = svc.query('AX1002', BUDGET, opts);
  assert.equal(exact.approximate, false);
  assert.equal(exact.hits.length, 1);
  assert.equal(exact.hits[0].chunk.text, 'AX1002');
});

test('关联：八位日期不单独建立关联', () => {
  const a: DocItem = { id: 'a', title: '', source: 'note', uri: 'a', addedAt: 1, text: '20261223报销' };
  const b: DocItem = { id: 'b', title: '', source: 'note', uri: 'b', addedAt: 2, text: '20261223竞赛' };
  assert.equal(findRelatedDocuments([a, b], 'a').length, 0);
});

test('关联：索引预筛与原算法一致，增删改和读档使缓存失效', async () => {
  const svc = await buildService(MATERIALS);
  for (const d of svc.documents()) {
    assert.deepEqual(svc.related(d.id).map(x => x.docId).sort(),
      findRelatedDocuments(svc.documents(), d.id).map(x => x.docId).sort());
  }
  const snapshot = svc.save();
  const anchor = 'd6';
  assert.equal(svc.related(anchor).length, 0);
  const item = await svc.importDocument({ title: '售后', text: 'AB923', source: 'note', uri: 'e' });
  assert.equal(svc.related(anchor).length, 1);
  await svc.replaceDocument(item.docId, { title: '其他', text: 'XYZ123', source: 'note', uri: 'e' });
  assert.equal(svc.related(anchor).length, 0);
  await svc.replaceDocument(item.docId, { title: '售后', text: 'AB923', source: 'note', uri: 'e' });
  assert.equal(svc.related(anchor).length, 1);
  svc.removeDocument(item.docId);
  assert.equal(svc.related(anchor).length, 0);
  await svc.importDocument({ title: '保单', text: 'AB923', source: 'note', uri: 'e' });
  assert.equal(svc.related(anchor).length, 1);
  svc.load(snapshot);
  assert.equal(svc.related(anchor).length, 0);
});

test('对照：等价格式、货币符号与数字字段去重', () => {
  assert.equal(compareTexts('2026-12-01 13:00 50元', '2026年12月1日 13：00 50.00元').hasConflict, false);
  assert.deepEqual(compareTexts('-50元', '50元').diffs.map(d => d.kind), ['amount']);
  assert.deepEqual(compareTexts('14:00', '15:00').diffs.map(d => d.kind), ['time']);
});

test('对照：同一组日期和地点互换时提示对应关系', () => {
  const a = '周一东楼301。周二西楼205。';
  const b = '周二东楼301。周一西楼205。';
  assert.deepEqual(compareTexts(a, b).diffs.map(d => d.kind), ['schedule']);
  assert.equal(compareTexts(a, '周二西楼205。周一东楼301。').hasConflict, false);
});
