// Build first, then node bench/retrieval.cjs [compiled directory].
const path = require('node:path');
const assert = require('node:assert/strict');
const root = path.resolve(process.argv[2] || path.join(__dirname, '../dist'));
const { LibraryService } = require(path.join(root, 'src/pipeline'));
const { findRelatedDocuments } = require(path.join(root, 'src/relation'));
const budget = { latencyBudgetMs: 500, memoryBudgetKb: 4096, batteryPercent: 80 };
const options = { topK: 0, minK: 1, maxK: 20, titleWeight: 2, exactIdBoost: true,
  expandAliases: true, mergeAdjacent: true, ocrFallback: true };

function median(label, fn) {
  const times = [];
  for (let i = 0; i < 35; i++) {
    const start = performance.now();
    const count = fn(i);
    const elapsed = performance.now() - start;
    assert.ok(count > 0);
    if (i >= 5) times.push(elapsed);
  }
  times.sort((a, b) => a - b);
  console.log(label, ((times[14] + times[15]) / 2).toFixed(5), 'ms');
}

for (const commonTitle of [true, false]) {
  const docs = Array.from({ length: 1000 }, (_, i) => ({
    id: 't' + i, title: '收据' + i, source: 'note', uri: 'n' + i, addedAt: i,
    text: '商品编号 ZX' + (10000 + i) + ' 购买记录 2026年' + i + '元'
  }));
  docs[0].text = '课题 AX923 申请材料';
  docs[1].text = '附件 AX923 结题报告';
  if (!commonTitle) {
    docs[0].title = '申请';
    docs[1].title = '报告';
  }
  const svc = new LibraryService();
  svc.load(JSON.stringify({ version: 1, docs }));
  console.log(commonTitle ? 'Common title' : 'Distinct titles');
  for (const id of ['t0', 't1']) {
    assert.deepEqual(svc.related(id), findRelatedDocuments(docs, id));
  }
  median('Search', () => svc.query('收据购买', budget, options).hits.length);
  const anchor = i => 't' + (i % 2);
  median('Full scan', i => findRelatedDocuments(docs, anchor(i)).length);
  median('Index, alternating anchors', i => svc.related(anchor(i)).length);
  median('Index, repeated anchor', () => svc.related('t0').length);
}
