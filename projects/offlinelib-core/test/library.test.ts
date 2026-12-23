import { test } from 'node:test';
import assert from 'node:assert/strict';
import { LibraryService } from '../src/pipeline';
import { FakeOcrEngine } from '../src/ocr';
import { parseArchive, parseTags, filterDocs } from '../src/store';

const create = () => new LibraryService(new FakeOcrEngine());
const note = (title: string) => ({ title, text: title, source: 'note' as const, uri: 'note://' + title });

test('删除后重启再导入不会覆盖编号有空洞的旧记录', async () => {
  const s = create();
  for (const name of ['A', 'B', 'C']) await s.importDocument(note(name));
  s.removeDocument('d2');
  const restored = create();
  restored.load(s.save());
  await restored.importDocument(note('D'));
  assert.deepEqual(restored.documents().map(d => d.title), ['A', 'C', 'D']);
});

test('分类、标签与收藏在编辑和读档后保留，支持交叉筛选', async () => {
  const s = create();
  const tags = parseTags(' 维护, PDF，维护、  说明 ');
  assert.deepEqual(tags, ['维护', 'PDF', '说明']);
  const result = await s.importDocument({ ...note('家电'), favorite: true, category: '生活', tags });
  await s.importDocument(note('校历'));
  await s.replaceDocument(result.docId, note('空调'));
  const docs = parseArchive(s.save()).docs;
  assert.equal(filterDocs(docs, true, 'pdf')[0].title, '空调');
  assert.equal(filterDocs(docs, false, '生活').length, 1);
  assert.equal(filterDocs(docs, true, '无关').length, 0);
  assert.equal(filterDocs(docs, false, '').length, 2);
});

test('旧存档可读取，未知版本、重复 ID 和非法标签在恢复前拒绝', () => {
  const d = { ...note('旧资料'), id: 'old', addedAt: 0 };
  const encode = (docs: object[]) => JSON.stringify({ version: 1, docs });
  assert.equal(parseArchive(encode([d])).docs.length, 1);
  for (const bad of ['{', '{"version":2,"docs":[]}', encode([d, d]), encode([{ ...d, tags: [3] }])]) {
    let rejected = false;
    try { parseArchive(bad); } catch { rejected = true; }
    assert.ok(rejected);
  }
});

test('快捷收藏保留原件、标签与排序，恢复后可取消', async () => {
  const s = create();
  const first = await s.importDocument({ ...note('A'), tags: ['说明'], category: '设备' });
  await s.importDocument(note('B'));
  const before = s.documents()[0];
  assert.equal(s.setFavorite('missing', true), false);
  assert.equal(s.setFavorite(first.docId, true), true);
  const restored = create();
  restored.load(s.save());
  assert.deepEqual(restored.documents()[0], { ...before, favorite: true });
  assert.equal(restored.setFavorite(first.docId, false), true);
  assert.equal(filterDocs(restored.documents(), true, '').length, 0);
});
