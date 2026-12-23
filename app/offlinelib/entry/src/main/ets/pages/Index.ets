/**
 * 离线资料库 —— 主界面。
 *
 * 设计原则（都来自开题答辩时老师提的批评）：
 *   1. **打开就能用**：默认进搜索页，不需要先"建库"才能看到东西
 *   2. **可解释**：每次检索都告诉用户"为什么给你这几条"（k 是怎么定的）
 *   3. **诚实降级**：OCR 不可用时明确提示改用粘贴文本，而不是静默失败
 *
 * ⚠️ ArkTS 约束（L2 验证时实测踩到的，务必遵守）：
 *    · 对象字面量必须有上下文类型
 *    · 数组字面量元素类型必须可推断
 *    · 禁止 any / unknown / as unknown as
 */

import { parseTags, filterDocs, parseArchive } from '../lib/store';
import { verifyAttachments, copyPhoto, photoUrl, removePhoto, pdfText, exportArchive, selectArchive, restorePhoto } from '../lib/attachments';
import { DocStoreSnapshot } from '../lib/types';
import { LibraryService } from '../lib/pipeline';
import { FakeOcrEngine } from '../lib/ocr';
import { DocItem, Hit, Span, BudgetInput, SearchOptions, DocSource } from '../lib/types';
import { QueryOutcome, ImportOutcome, ImportInput } from '../lib/pipeline';
import { groupHitsByDocument, DocumentHits } from '../lib/search';
import { RelatedDoc } from '../lib/relation';
import { compareDocuments, ComparisonResult, FactDiff } from '../lib/compare';
import { runSelfChecks, CheckSummary, CheckResult } from '../selfcheck/SelfCheck';
import { probeCapabilities, CapabilityProbe } from '../selfcheck/Capability';
import { common } from '@kit.AbilityKit';
import { readText, writeText, hasArchive, readTextByUri } from '../lib/librarystorage';
import { photoAccessHelper } from '@kit.MediaLibraryKit';
import { picker } from '@kit.CoreFileKit';
import { RealOcrEngine } from '../lib/realocr';
import { OcrResult } from '../lib/ocr';
import { runQualityTest, QualityRow, QUALITY_CASES } from '../selfcheck/OcrQuality';

const BUDGET: BudgetInput = { latencyBudgetMs: 500, memoryBudgetKb: 4096, batteryPercent: 80 };
// mergeAdjacent：把同一文档里相接的命中块合并成一条，避免同一段话返回多次。
// titleWeight / expandAliases / exactIdBoost：智能检索的三个开关（标题、别名、编号）。
const OPTS_FIXED: SearchOptions = {
  topK: 3, minK: 1, maxK: 20, mergeAdjacent: true,
  titleWeight: 2, expandAliases: true, exactIdBoost: true, ocrFallback: true
};
const OPTS_AUTO: SearchOptions = {
  topK: 0, minK: 1, maxK: 20, mergeAdjacent: true,
  titleWeight: 2, expandAliases: true, exactIdBoost: true, ocrFallback: true
};
// 展开其余匹配：固定取满 20 条候选，让被 k 截掉的相关资料也能显示出来。
const OPTS_EXPAND: SearchOptions = {
  topK: 20, minK: 1, maxK: 20, mergeAdjacent: true,
  titleWeight: 2, expandAliases: true, exactIdBoost: true, ocrFallback: true
};

@Entry
@Component
struct Index {
  // 服务实例（用假 OCR：本页要在没有 HMS 的环境里也能跑）
  private svc: LibraryService = new LibraryService(new FakeOcrEngine());

  @State currentTab: number = 0;
  @State query: string = '';
  @State hits: Hit[] = [];
  @State kUsed: number = 0;
  @State kSource: string = '-';
  @State limitedBy: string = '-';
  @State budgetReason: string = '-';
  @State candidateCount: number = 0;
  @State searchStatus: string = '输入关键词，或先在「资料」页添加一份内容';
  @State useAutoK: boolean = true;

  // ---- 三方向增强：结果按资料聚合 / 展开其余匹配 / 相关资料 / 内容对照 ----
  @State docGroups: DocumentHits[] = [];
  @State expanded: boolean = false;
  @State relatedDocs: RelatedDoc[] = [];
  @State pickA: string = '';
  @State pickATitle: string = '';
  @State pickB: string = '';
  @State pickBTitle: string = '';
  @State cmpStatus: string = '';
  @State compareOpen: boolean = false;
  @State cmpTitleA: string = '';
  @State cmpTitleB: string = '';
  @State cmpSentA: string[] = [];
  @State cmpSentB: string[] = [];
  @State cmpDiffs: FactDiff[] = [];
  @State cmpIdentical: boolean = false;
  @State cmpDuplicate: boolean = false;

  @State docs: DocItem[] = [];
  @State docCount: number = 0;
  @State chunkCount: number = 0;
  @State tombstone: number = 0;

  // 导入表单
  @State inputTitle: string = '';
  @State inputText: string = '';
  @State importStatus: string = '';

  // 自测
  @State checks: CheckResult[] = [];
  @State checkSummary: string = '尚未运行';
  @State checksDone: boolean = false;
  @State caps: CapabilityProbe[] = [];
  @State ocrStatus: string = '未运行';
  @State ocrText: string = '';
  @State storageCheck: string = '';
  @State qualityRows: QualityRow[] = [];
  @State qualityStatus: string = '未运行';
  /** 持久化状态，显示在「资料」页顶部，让用户知道这次是不是真的存下来了。 */
  @State persistStatus: string = '';

  // ---- 详情与编辑 ----
  /** 是否打开详情页。打开时主界面被替换掉，返回即关闭。 */
  @State detailOpen: boolean = false;
  @State detailId: string = '';
  @State detailTitle: string = '';
  @State detailText: string = '';
  @State detailEditing: boolean = false;
  @State detailStatus: string = '';

  // ---- 删除确认 ----
  /**
   * 待确认删除的文档 id。空串表示没有待确认的删除。
   *
   * 为什么用两步确认而不是弹窗：
   *   AlertDialog 在 2in1 的浮动窗口里位置不好控制，
   *   而"点一次变成『确认删除』、再点一次才删"是纯状态切换，
   *   不需要额外 API，行为也更容易验证。
   */
  @State pendingDeleteId: string = '';

  // ---- 搜索历史 ----
  @State history: string[] = [];

  // ---- 文件导入 ----
  @State diagnosticsOpen: boolean = false;
  @State busy: boolean = false;
  @State blocked: boolean = false;
  @State favorites: boolean = false;
  @State filter: string = '';
  @State composing: boolean = false;
  @State detailFavorite: boolean = false;
  @State category: string = '';
  @State tags: string = '';
  @State picture: string = '';
  @State backupStatus: string = '';
  @State pendingCount: number = 0;
  private pendingArchive: DocStoreSnapshot | undefined = undefined;

  aboutToAppear(): void {
    this.caps = probeCapabilities();
    this.refreshStats();
    this.restoreOrSeed();
  }

  // -------------------------------------------------------------------------
  // 持久化
  // -------------------------------------------------------------------------

  /**
   * 从沙箱读回资料；没有存档时才放示例。
   *
   * ⚠️ 这里区分两种"空"：
   *   ① 从来没有存档（首次启动）→ 放示例，让用户知道能干什么
   *   ② 有存档但里面没文档（用户删光了）→ **不放示例**，尊重用户的删除
   *   把两者混为一谈，用户体验就是"删了又回来"。
   */
  private restoreOrSeed(): void {
    try {
      const ctx = getContext(this) as common.UIAbilityContext;
      if (!hasArchive(ctx)) {
        this.persistStatus = '首次启动，已放入示例资料';
        this.seedDemo();
        return;
      }
      const json: string = readText(ctx, 'library.json');
      if (json.length === 0) {
        this.blocked = true;
        this.persistStatus = '读取失败，已停止写入';
        return;
      }
      parseArchive(json);
      const skipped: number = this.svc.load(json);
      this.refreshStats();
      this.persistStatus = skipped > 0
        ? `已恢复 ${this.svc.docCount()} 份（跳过 ${skipped} 条损坏数据）`
        : `已恢复 ${this.svc.docCount()} 份资料`;
    } catch (e) {
      this.blocked = true;
      this.persistStatus = '存档异常，已停止写入';
    }
  }

  /** 立即落盘。任何改动之后都要调用。 */
  private persist(): boolean {
    if (this.blocked) { return false; }
    try {
      const ctx = getContext(this) as common.UIAbilityContext;
      const ok = writeText(ctx, 'library.json', this.svc.save());
      if (ok) {
        this.persistStatus = '已保存到本机';
      } else {
        this.persistStatus = '保存失败（改动仅在本次运行有效）';
      }
      return ok;
    } catch (e) {
      this.persistStatus = '保存异常';
      return false;
    }
  }

  // -------------------------------------------------------------------------
  // 数据操作
  // -------------------------------------------------------------------------

  /** 首次启动放一份示例内容，避免"打开是空的、不知道能干嘛"。 */
  private seedDemo(): void {
    if (this.svc.docCount() > 0) {
      return;
    }
    const demo: string = '示例资料：移动端的多智能体系统存在预算矛盾，' +
      '普通对话消耗一倍 token，而多智能体约为十五倍；手机能提供的上下文窗口只有四千到八千。' +
      '因此取舍是强制的：注入哪些工具、消息用什么形式、这一步在哪里执行，都要在预算内决定。';
    this.svc.importDocument({ title: '示例：预算调度笔记', source: 'note', uri: 'demo://1', text: demo })
      .then((_r: ImportOutcome) => {
        this.refreshStats();
        // 示例也要落盘：否则下次启动又会判定"没有存档"，再塞一遍
        this.persist();
      });
  }

  private clearResults(): void {
    this.hits = [];
    this.docGroups = [];
    this.relatedDocs = [];
    this.expanded = false;
    this.kUsed = 0;
    this.candidateCount = 0;
    this.searchStatus = '请输入关键词搜索';
  }

  private refreshStats(): void {
    this.clearResults();
    this.closeCompare();
    this.docs = this.svc.documents();
    this.docCount = this.svc.docCount();
    this.chunkCount = this.svc.chunkCount();
    this.tombstone = this.svc.tombstoneCount();
  }

  private doSearch(): void {
    this.runSearch(false);
  }

  private doExpand(): void {
    this.runSearch(true);
  }

  private runSearch(expand: boolean): void {
    this.clearResults();
    const q: string = this.query.trim();
    if (q.length === 0) {
      this.searchStatus = '请先输入关键词';
      return;
    }
    if (this.svc.chunkCount() === 0) {
      this.searchStatus = '资料库还是空的，请先在「资料」页添加内容';
      return;
    }
    let opts: SearchOptions = OPTS_AUTO;
    if (expand) {
      opts = OPTS_EXPAND;
    } else if (!this.useAutoK) {
      opts = OPTS_FIXED;
    }
    const out: QueryOutcome = this.svc.query(q, BUDGET, opts);
    this.expanded = expand;
    this.hits = out.hits;
    this.docGroups = groupHitsByDocument(out.hits);
    if (out.hits.length > 0) {
      const anchor = out.hits[0].chunk.docId;
      const visible = new Set<string>();
      this.docGroups.forEach((g: DocumentHits) => { visible.add(g.docId); });
      this.relatedDocs = this.svc.related(anchor)
        .filter((r: RelatedDoc) => !visible.has(r.docId)).slice(0, 3);
    } else {
      this.relatedDocs = [];
    }
    this.kUsed = out.k;
    this.kSource = out.kSource;
    this.limitedBy = out.limitedBy;
    this.budgetReason = out.budgetReason;
    this.candidateCount = out.diagnostics.candidateCount;
    this.searchStatus = out.hits.length === 0
      ? '没有找到相关内容'
      : `找到 ${this.docGroups.length} 份资料（命中 ${out.hits.length} 处，候选 ${out.diagnostics.candidateCount} 处）`;
    if (out.approximate) {
      this.searchStatus = '仅找到相似编号，请逐位核对原文';
    }
    this.pushHistory(q);
  }

  // -------------------------------------------------------------------------
  // 内容对照（资料关联 + 对照）
  // -------------------------------------------------------------------------

  private pickForCompare(docId: string): void {
    if (this.pickA.length === 0) {
      this.pickA = docId;
      this.pickATitle = this.titleOf(docId);
      this.cmpStatus = `已选 A：${this.pickATitle}；再选一份资料对照`;
      return;
    }
    if (this.pickA === docId) {
      this.pickA = '';
      this.pickATitle = '';
      this.cmpStatus = '';
      return;
    }
    this.pickB = docId;
    this.pickBTitle = this.titleOf(docId);
    this.openCompare();
  }

  private openCompare(): void {
    let a: DocItem | undefined = undefined;
    let b: DocItem | undefined = undefined;
    for (let i = 0; i < this.docs.length; i++) {
      if (this.docs[i].id === this.pickA) {
        a = this.docs[i];
      }
      if (this.docs[i].id === this.pickB) {
        b = this.docs[i];
      }
    }
    if (a === undefined || b === undefined) {
      this.cmpStatus = '选中的资料已不存在';
      this.pickA = '';
      this.pickB = '';
      this.pickATitle = '';
      this.pickBTitle = '';
      return;
    }
    const r: ComparisonResult = compareDocuments(a, b);
    this.cmpTitleA = a.title;
    this.cmpTitleB = b.title;
    this.cmpSentA = r.sentencesA;
    this.cmpSentB = r.sentencesB;
    this.cmpDiffs = r.diffs;
    this.cmpIdentical = r.identical;
    this.cmpDuplicate = r.duplicate;
    this.compareOpen = true;
  }

  private closeCompare(): void {
    this.compareOpen = false;
    this.pickA = '';
    this.pickATitle = '';
    this.pickB = '';
    this.pickBTitle = '';
    this.cmpStatus = '';
  }

  private factKindLabel(kind: string): string {
    if (kind === 'date') {
      return '日期';
    }
    if (kind === 'time') {
      return '时间';
    }
    if (kind === 'place') {
      return '地点';
    }
    if (kind === 'amount') {
      return '金额';
    }
    if (kind === 'change') {
      return '变更词';
    }
    if (kind === 'schedule') {
      return '日期与地点对应关系';
    }
    if (kind === 'identifier') {
      return '编号';
    }
    return kind;
  }

  private doImport(): void {
    const t: string = this.inputText.trim();
    if (t.length === 0) {
      this.importStatus = '内容不能为空';
      return;
    }
    const title: string = this.inputTitle.trim().length > 0 ? this.inputTitle.trim() : '未命名资料';
    const src: DocSource = 'note';
    this.svc.importDocument({ title: title, source: src, uri: 'note://' + Date.now().toString(), text: t })
      .then((r: ImportOutcome) => {
        this.importStatus = r.message;
        if (r.ok) {
          this.inputTitle = '';
          this.inputText = '';
          this.composing = false;
          this.filter = '';
          this.favorites = false;
          this.refreshStats();
          // 每次改动立即落盘：HarmonyOS 里 UIAbility 可能被系统直接回收，
          // "退出时保存"不可靠。
          this.persist();
        }
      })
      .catch((_e: Error) => { this.importStatus = '导入失败'; });
  }

  private doRemove(id: string): void {
    const old = this.docs.find((d: DocItem) => d.id === id);
    this.svc.removeDocument(id);
    this.refreshStats();
    this.importStatus = '';
    this.searchStatus = '已删除，请重新搜索';
    if (this.persist() && old !== undefined) {
      removePhoto(getContext(this) as common.UIAbilityContext, old.uri);
    }
  }

  // -------------------------------------------------------------------------
  // 详情与编辑
  // -------------------------------------------------------------------------

  private openDetail(id: string): void {
    for (let i = 0; i < this.docs.length; i++) {
      if (this.docs[i].id === id) {
        this.detailId = id;
        this.detailFavorite = this.docs[i].favorite === true;
        this.category = this.docs[i].category ?? '';
        this.tags = (this.docs[i].tags ?? []).join(' ');
        this.picture = photoUrl(getContext(this) as common.UIAbilityContext, this.docs[i].uri);
        this.detailTitle = this.docs[i].title;
        this.detailText = this.docs[i].text;
        this.detailEditing = false;
        this.detailStatus = '';
        this.detailOpen = true;
        return;
      }
    }
  }

  /** 保存编辑。走 replaceDocument，保持文档在列表中的位置。 */
  private saveDetail(): void {
    const t = this.detailText;
    if (t.trim().length === 0) {
      this.detailStatus = '内容不能为空';
      return;
    }
    const original = this.docs.find((d: DocItem) => d.id === this.detailId);
    if (original === undefined) {
      this.detailStatus = '资料已不存在';
      return;
    }
    const input: ImportInput = {
      title: this.detailTitle.trim().length > 0 ? this.detailTitle.trim() : '未命名资料',
      favorite: this.detailFavorite,
      category: this.category.trim(),
      tags: parseTags(this.tags),
      source: original.source,
      uri: original.uri,
      text: t
    };
    this.svc.replaceDocument(this.detailId, input)
      .then((r: ImportOutcome) => {
        this.detailStatus = r.message;
        if (r.ok) {
          this.detailEditing = false;
          this.refreshStats();
          this.persist();
          // 内容变了，旧结果已失效
          this.searchStatus = '资料已更新，请重新搜索';
        }
      })
      .catch((_e: Error) => { this.detailStatus = '保存失败'; });
  }

  // -------------------------------------------------------------------------
  // 删除确认（两步）
  // -------------------------------------------------------------------------

  private askDelete(id: string): void {
    this.pendingDeleteId = id;
  }

  private confirmDelete(): void {
    const id = this.pendingDeleteId;
    this.pendingDeleteId = '';
    if (id.length === 0) {
      return;
    }
    this.doRemove(id);
  }

  private cancelDelete(): void {
    this.pendingDeleteId = '';
  }

  // -------------------------------------------------------------------------
  // 搜索历史
  // -------------------------------------------------------------------------

  /** 记一条历史。同一条移到最前，最多保留 8 条。 */
  private pushHistory(q: string): void {
    const out: string[] = [];
    out.push(q);
    for (let i = 0; i < this.history.length && out.length < 8; i++) {
      if (this.history[i] !== q) {
        out.push(this.history[i]);
      }
    }
    this.history = out;
  }

  private clearHistory(): void {
    this.history = [];
  }

  // -------------------------------------------------------------------------
  // 文件导入
  // -------------------------------------------------------------------------

  /**
   * 从文件选择器返回的 URI 中取出可读的文件名。
   *
   * 系统选择器给的 URI 里中文文件名是百分号编码的，必须 decodeURIComponent；
   * 但非法 % 序列会让它抛异常，所以用 try 兜底，解不出来就退回原串。
   */
  private fileNameFromUri(uri: string): string {
    let raw: string = uri;
    const slash = uri.lastIndexOf('/');
    if (slash >= 0 && slash + 1 < uri.length) {
      raw = uri.substring(slash + 1);
    }
    const q = raw.indexOf('?');
    if (q > 0) {
      raw = raw.substring(0, q);
    }
    try {
      return decodeURIComponent(raw);
    } catch (e) {
      return raw;
    }
  }

  private async pickBatch(images: boolean): Promise<void> {
    if (this.busy || this.blocked) { return; }
    this.busy = true;
    this.importStatus = '';
    const ctx = getContext(this) as common.UIAbilityContext;
    try {
      let uris: string[] = [];
      if (images) {
        const opts = new photoAccessHelper.PhotoSelectOptions();
        opts.MIMEType = photoAccessHelper.PhotoViewMIMETypes.IMAGE_TYPE;
        opts.maxSelectNumber = 10;
        uris = (await new photoAccessHelper.PhotoViewPicker().select(opts)).photoUris;
      } else {
        const opts = new picker.DocumentSelectOptions();
        opts.maxSelectNumber = 10;
        opts.fileSuffixFilters = ['.txt', '.md', '.markdown', '.pdf'];
        uris = await new picker.DocumentViewPicker(ctx).select(opts);
      }
      let added = 0;
      let manual = 0;
      const failures: string[] = [];
      for (let i = 0; i < uris.length; i++) {
        const uri = uris[i];
        let key = '';
        let name = '图片 ' + (i + 1).toString();
        this.importStatus = '正在导入 ' + (i + 1).toString() + ' / ' + uris.length.toString();
        try {
          name = this.fileNameFromUri(uri) || name;
          let text = '';
          if (images) {
            key = copyPhoto(ctx, uri);
            try {
              const result = await new RealOcrEngine(ctx).recognize(uri);
              if (result.error === undefined) { text = result.text.trim(); }
            } catch (e) {}
            if (text.length === 0) {
              text = '原图已保存，请编辑补充文字';
              manual++;
            }
          } else {
            text = name.toLowerCase().endsWith('.pdf') ? await pdfText(ctx, uri) : readTextByUri(uri);
          }
          if (text.trim().length === 0) { throw new Error('没有文字层'); }
          const result = await this.svc.importDocument({
            title: name, source: images ? 'album' : 'file', uri: images ? key : uri, text: text
          });
          if (!result.ok) { throw new Error('未能入库'); }
          added++;
        } catch (e) {
          removePhoto(ctx, key);
          failures.push(name);
        }
      }
      if (added > 0) {
        this.favorites = false;
        this.filter = '';
        this.refreshStats();
        this.persist();
      }
      this.importStatus = '已导入 ' + added.toString() + ' 份' +
        (manual > 0 ? '，待补文字 ' + manual.toString() + ' 份' : '') +
        (failures.length > 0 ? '。未导入 ' + failures.join('、') + '，请检查大小或文字层' : '');
    } catch (e) {
      this.importStatus = '未选取资料或选择器不可用';
    } finally {
      this.busy = false;
    }
  }

  private async backup(restore: boolean): Promise<void> {
    if (this.busy || this.blocked) { return; }
    this.busy = true;
    this.pendingArchive = undefined;
    this.pendingCount = 0;
    const ctx = getContext(this) as common.UIAbilityContext;
    try {
      if (restore) {
        this.pendingArchive = await selectArchive(ctx);
        this.pendingCount = this.pendingArchive?.docs.length ?? 0;
        this.backupStatus = this.pendingCount > 0 ? '将合并 ' + this.pendingCount.toString() + ' 份，保留本机原有资料' : '没有可导入的资料';
      } else {
        this.backupStatus = await exportArchive(ctx, this.svc.save()) ? '备份已导出' : '已取消';
      }
    } catch (e) {
      this.backupStatus = '操作失败，请检查备份格式、大小和可用空间';
    } finally {
      this.busy = false;
    }
  }

  private async mergeBackup(): Promise<void> {
    const snapshot = this.pendingArchive;
    if (!snapshot || this.busy || this.blocked) { return; }
    this.busy = true;
    const ctx = getContext(this) as common.UIAbilityContext;
    const created: string[] = [];
    try {
      const next = new LibraryService(new FakeOcrEngine());
      next.load(this.svc.save());
      let added = 0;
      for (const d of snapshot.docs) {
        if (d.uri === 'text:' && this.docs.some((old: DocItem) => old.text === d.text && old.title === d.title
          && old.source === d.source && old.favorite === d.favorite && old.category === d.category
          && JSON.stringify(old.tags) === JSON.stringify(d.tags))) { continue; }
        const uri = restorePhoto(ctx, d);
        created.push(uri);
        const r = await next.importDocument({ title: d.title, source: d.source, uri: uri,
          text: d.text, favorite: d.favorite, category: d.category, tags: d.tags });
        if (!r.ok) { throw new Error('无效资料'); }
        added++;
      }
      if (!writeText(ctx, 'library.json', next.save())) { throw new Error('写入失败'); }
      this.svc = next;
      created.length = 0;
      this.refreshStats();
      this.filter = '';
      this.favorites = false;
      this.persistStatus = '已保存到本机';
      this.backupStatus = '已合并 ' + added.toString() + ' 份';
    } catch (e) {
      created.forEach((key: string) => removePhoto(ctx, key));
      this.backupStatus = '合并失败，原存档已保留';
    } finally {
      this.pendingArchive = undefined;
      this.pendingCount = 0;
      this.busy = false;
    }
  }

  private runChecks(): void {
    this.checkSummary = '运行中…';
    runSelfChecks()
      .then((s: CheckSummary) => {
        this.checks = s.results;
        this.checksDone = true;
        this.checkSummary = s.failed === 0
          ? `全部通过：${s.passed} / ${s.total}`
          : `有失败：${s.failed} / ${s.total}`;
      })
      .catch((_e: Error) => { this.checkSummary = '自测运行失败'; });
  }



  /** OCR 质量测试：用已知答案的合成图集量化退化。 */
  private runQuality(): void {
    this.qualityStatus = '运行中…';
    this.qualityRows = [];
    try {
      const ctx = getContext(this) as common.UIAbilityContext;
      const engine = new RealOcrEngine(ctx);
      if (!engine.available()) {
        this.qualityStatus = '该设备不支持 OCR，无法测试';
        return;
      }
      runQualityTest(engine)
        .then((rows: QualityRow[]) => {
          this.qualityRows = rows;
          let ok = 0;
          for (let i = 0; i < rows.length; i++) {
            if (rows[i].error === '') { ok += 1; }
          }
          this.qualityStatus = `完成：${ok} / ${rows.length} 张有结果`;
        })
        .catch((e: Error) => { this.qualityStatus = '测试失败：' + e.message; });
    } catch (e) {
      this.qualityStatus = '初始化失败';
    }
  }
  /** L4：真实 OCR 实测（内置测试图，不依赖相机）。 */
  private runOcrTest(): void {
    this.ocrStatus = '识别中…';
    this.ocrText = '';
    try {
      // getContext(this) 在页面里拿到的就是 UIAbilityContext
      const ctx = getContext(this) as common.UIAbilityContext;
      const engine = new RealOcrEngine(ctx);
      if (!engine.available()) {
        this.ocrStatus = '该设备不支持 OCR';
        return;
      }
      engine.recognize('rawfile:ocr_sample.png')
        .then((r: OcrResult) => {
          if (r.error !== undefined) {
            this.ocrStatus = r.error;
            return;
          }
          this.ocrStatus = `识别成功：${r.text.length} 字 · 用时 ${r.elapsedMs} ms`;
          this.ocrText = r.text;
        })
        .catch((e: Error) => { this.ocrStatus = 'OCR 调用失败：' + e.message; });
    } catch (e) {
      this.ocrStatus = 'OCR 初始化失败';
    }
  }
  // -------------------------------------------------------------------------
  // 视图片段
  // -------------------------------------------------------------------------

  /**
   * 把带高亮的文本渲染成多个 Span。
   *
   * ⚠️ 这里曾经有一个**数据丢失 bug**，修的时候务必保留这段注释：
   *
   *   旧写法只输出「匹配词本身」：
   *     Span(开头文字) + ForEach(每个匹配词) + Span(结尾文字)
   *
   *   结果——**两个匹配之间的文字永远不会被输出**。单处命中时看不出来，
   *   多处命中就变成错句：原文「存在预算矛盾，……都要在预算内决定」
   *   被渲染成「存在预算预算内决定」，中间整段消失，读起来是病句。
   *
   *   正确做法：每次输出匹配词之前，先把「上一个匹配结尾 → 本次匹配开头」
   *   之间的文字补上。开头那段和结尾那段仍然在循环外输出。
   */
  @Builder
  highlightText(text: string, spans: Span[]) {
    Text() {
      Span(text.substring(0, spans.length > 0 ? spans[0].start : text.length))
      ForEach(spans, (s: Span, i: number) => {
        // 补上两个匹配之间的文字（第一个匹配之前那段已由上面输出）
        if (i > 0) {
          Span(text.substring(spans[i - 1].end, s.start))
        }
        Span(text.substring(s.start, s.end))
          .fontColor($r('app.color.danger'))
          .fontWeight(FontWeight.Bold)
      }, (_s: Span, i: number) => i.toString())
      if (spans.length > 0) {
        Span(text.substring(spans[spans.length - 1].end))
      }
    }
    .fontSize(13)
    .width('100%')
  }

  @Builder
  searchTab() {
    Column({ space: 10 }) {
      Row({ space: 8 }) {
        TextInput({ placeholder: '搜索标题、正文或编号', text: this.query })
          .layoutWeight(1)
          .height(42)
          .fontSize(14)
          .onChange((v: string) => {
            if (v !== this.query) {
              this.query = v;
              this.clearResults();
            }
          })
          .onSubmit(() => { this.doSearch(); })
        Button('搜索')
          .height(42)
          .fontSize(14)
          .onClick(() => { this.doSearch(); })
      }
      .width('100%')

      if (this.query.length === 0) {
        Text('本机资料 ' + this.docCount.toString() + ' 份 · 可选择两份资料对照')
          .fontSize(12).fontColor($r('app.color.text_secondary')).width('100%')
      }

      // 搜索历史：点一下就用那个词重搜
      if (this.history.length > 0) {
        Row({ space: 6 }) {
          Text('最近').fontSize(10).fontColor($r('app.color.text_hint'))
          ForEach(this.history, (h: string) => {
            Text(h)
              .fontSize(10.5)
              .fontColor($r('app.color.accent'))
              .padding({ left: 8, right: 8, top: 3, bottom: 3 })
              .backgroundColor($r('app.color.accent_bg'))
              .borderRadius(10)
              .onClick(() => {
                this.query = h;
                this.doSearch();
              })
          }, (h: string, i: number) => h + i.toString())
          Text('清空')
            .fontSize(10).fontColor($r('app.color.text_hint'))
            .onClick(() => { this.clearHistory(); })
        }
        .width('100%')
      }

      // 对照选择状态：选了 A 之后提示再选一份
      if (this.pickA.length > 0) {
        Row({ space: 8 }) {
          Text(this.cmpStatus.length > 0 ? this.cmpStatus : `已选 A：${this.pickATitle}`)
            .fontSize(10.5).fontColor($r('app.color.accent')).layoutWeight(1)
          Text('取消')
            .fontSize(10).fontColor($r('app.color.text_hint'))
            .onClick(() => {
              this.pickA = '';
              this.pickATitle = '';
              this.cmpStatus = '';
            })
        }
        .padding(6)
        .width('100%')
        .backgroundColor($r('app.color.accent_bg'))
        .borderRadius(6)
      }

      // 可能相关的其他资料（来自资料关联）
      if (this.relatedDocs.length > 0) {
        Column({ space: 4 }) {
          Text(`可能相关的其他资料（${this.relatedDocs.length}）`)
            .fontSize(11).fontColor($r('app.color.accent')).width('100%')
          ForEach(this.relatedDocs, (r: RelatedDoc) => {
            Row({ space: 6 }) {
              Text(this.titleOf(r.docId)).fontSize(11.5).layoutWeight(1)
              if (r.relation === 'duplicate') {
                Text('疑似副本').fontSize(9).fontColor($r('app.color.danger'))
              }
              Button(this.pickA === r.docId ? '已选 A' : '选作对照')
                .fontSize(10).height(26)
                .backgroundColor($r('app.color.subtle_bg')).fontColor($r('app.color.accent'))
                .onClick(() => { this.pickForCompare(r.docId); })
            }
            .width('100%')
          }, (r: RelatedDoc) => r.docId)
        }
        .padding(8)
        .width('100%')
        .backgroundColor($r('app.color.card_bg'))
        .borderRadius(6)
      }

      Row({ space: 8 }) {
        Text(this.searchStatus).fontSize(11).fontColor($r('app.color.text_tertiary')).layoutWeight(1)
        if (!this.expanded && (this.hits.length > this.docGroups.length || (this.candidateCount > this.kUsed && this.kUsed < OPTS_EXPAND.topK))) {
          Button('展开其余匹配')
            .fontSize(10).height(26)
            .backgroundColor($r('app.color.subtle_bg')).fontColor($r('app.color.accent'))
            .onClick(() => { this.doExpand(); })
        }
        if (this.expanded) {
          Text(this.candidateCount > this.kUsed ? '已取前 ' + this.kUsed.toString() + ' 条' : '已展开').fontSize(10).fontColor($r('app.color.text_hint'))
        }
      }
      .width('100%')

      // 结果按资料聚合展示；展开后同资料的其余命中块也一并列出
      List({ space: 8 }) {
        ForEach(this.docGroups, (g: DocumentHits) => {
          ListItem() {
            Column({ space: 4 }) {
              Row({ space: 6 }) {
                Text(this.titleOf(g.docId)).fontSize(13).fontWeight(FontWeight.Medium).layoutWeight(1)
                Button('查看全文').fontSize(11).height(30)
                  .onClick(() => { this.openDetail(g.docId); })
              }
              .width('100%')
              this.highlightText(g.best.chunk.text, g.best.spans)
              if (this.expanded && g.hits.length > 1) {
                ForEach(g.hits, (h: Hit) => {
                  if (h.chunk.id !== g.best.chunk.id) {
                    Column({ space: 2 }) {
                      Text('其余匹配').fontSize(9).fontColor($r('app.color.text_hint')).width('100%')
                      this.highlightText(h.chunk.text, h.spans)
                    }
                    .padding({ left: 8, top: 4, bottom: 4 })
                    .width('100%')
                    .backgroundColor($r('app.color.info_bg'))
                    .borderRadius(4)
                  }
                }, (h: Hit) => h.chunk.id)
              } else if (g.hits.length > 1) {
                Text(`同一资料另有 ${g.hits.length - 1} 处命中，可点「展开其余匹配」查看`)
                  .fontSize(9.5).fontColor($r('app.color.text_hint')).width('100%')
              }
              Row({ space: 6 }) {
                Button(this.pickA === g.docId ? '已选 A（点此取消）' : '选作对照')
                  .fontSize(10).height(26)
                  .backgroundColor($r('app.color.subtle_bg')).fontColor($r('app.color.accent'))
                  .onClick(() => { this.pickForCompare(g.docId); })
              }
              .width('100%')
            }
            .padding(10)
            .width('100%')
            .backgroundColor($r('app.color.card_bg'))
            .borderRadius(8)
          }
        }, (g: DocumentHits) => g.docId + '#' + this.query + '#' + g.best.chunk.id + '#' + g.hits.length.toString())
      }
      .layoutWeight(1)
      .width('100%')
    }
    .padding(14)
    .width('100%')
    .height('100%')
    .backgroundColor($r('app.color.page_bg'))
  }

  private titleOf(docId: string): string {
    for (let i = 0; i < this.docs.length; i++) {
      if (this.docs[i].id === docId) {
        return this.docs[i].title;
      }
    }
    return docId;
  }

  private docLabel(d: DocItem): string {
    const type = d.source === 'album' ? '图片' : (d.source === 'file' ? '文件' : '笔记');
    const tags = (d.tags ?? []).join('  #');
    return type + ' · ' + d.text.length.toString() + ' 字' +
      (d.category ? ' · ' + d.category : '') + (tags.length > 0 ? '  #' + tags : '');
  }

  @Builder
  libraryTab() {
    Column({ space: 10 }) {
      Row({ space: 10 }) {
        Text('我的资料').fontSize(21).fontWeight(FontWeight.Bold)
        Text(this.docCount.toString() + ' 份').fontSize(12).fontColor($r('app.color.text_secondary'))
        Blank()
        Text(this.persistStatus).fontSize(11).fontColor($r('app.color.text_secondary')).maxLines(2)
      }
      .width('100%')
      Row({ space: 8 }) {
        Button('选图片').layoutWeight(1).height(38).fontSize(14)
          .onClick(() => { this.pickBatch(true); })
        Button('导入文件').layoutWeight(1).height(38).fontSize(14)
          .onClick(() => { this.pickBatch(false); })
        Button(this.composing ? '收起' : '写笔记').layoutWeight(1).height(38).fontSize(14)
          .backgroundColor($r('app.color.subtle_bg')).fontColor($r('app.color.text_primary'))
          .onClick(() => { this.composing = !this.composing; })
      }
      .enabled(!this.busy && !this.blocked)
      .width('100%')
      if (this.composing) {
        TextInput({ placeholder: '标题（可留空）', text: this.inputTitle })
          .height(40).fontSize(14).onChange((v: string) => { this.inputTitle = v; })
        TextArea({ placeholder: '粘贴或输入内容', text: this.inputText })
          .height(96).fontSize(14).onChange((v: string) => { this.inputText = v; })
        Button('加入资料库').height(36).fontSize(14).enabled(!this.busy && !this.blocked)
          .onClick(() => { this.doImport(); })
      } else {
        Text('每次最多 10 份 · 图片或文字 PDF 16 MB，TXT / MD 4 MB')
          .fontSize(11).fontColor($r('app.color.text_secondary')).width('100%')
      }
      if (this.importStatus.length > 0) {
        Text(this.importStatus).fontSize(12).maxLines(3).width('100%')
      }
      Row({ space: 8 }) {
        TextInput({ placeholder: '筛选分类或标签', text: this.filter }).height(38).fontSize(13)
          .layoutWeight(1).onChange((v: string) => { this.filter = v; })
        Button(this.favorites ? '显示全部' : '只看收藏').height(36).fontSize(12)
          .backgroundColor($r('app.color.subtle_bg')).fontColor($r('app.color.accent'))
          .onClick(() => { this.favorites = !this.favorites; })
      }
      .width('100%')
      if (filterDocs(this.docs, this.favorites, this.filter).length === 0) {
        Text(this.docCount === 0 ? '添加第一份资料，之后可离线检索。' : '当前筛选条件下没有资料')
          .fontSize(14).fontColor($r('app.color.text_secondary')).margin({ top: 32 })
      }
      List({ space: 6 }) {
        ForEach(filterDocs(this.docs, this.favorites, this.filter).reverse(), (d: DocItem) => {
          ListItem() {
            Row({ space: 8 }) {
              Column({ space: 2 }) {
                Text((d.favorite ? '★ ' : '') + d.title).fontSize(15).maxLines(2).width('100%')
                Text(this.docLabel(d)).maxLines(2)
                  .fontSize(10).fontColor($r('app.color.text_tertiary')).width('100%')
              }
              .layoutWeight(1)
              .alignItems(HorizontalAlign.Start)

              // 删除两步确认：一点就删在手机上太容易误触，
              // 而资料删掉是找不回来的。
              if (this.pendingDeleteId === d.id) {
                Row({ space: 6 }) {
                  Button('确认删除')
                    .fontSize(11).height(28)
                    .backgroundColor($r('app.color.danger')).fontColor(Color.White)
                    .onClick(() => { this.confirmDelete(); })
                  Button('取消')
                    .fontSize(11).height(28)
                    .backgroundColor($r('app.color.subtle_bg')).fontColor($r('app.color.text_primary'))
                    .onClick(() => { this.cancelDelete(); })
                }
              } else {
                Button('删除')
                  .fontSize(11).height(28)
                  .backgroundColor($r('app.color.subtle_bg')).fontColor($r('app.color.danger'))
                  .onClick(() => { this.askDelete(d.id); })
              }
            }
            .padding(10)
            .width('100%')
            .backgroundColor($r('app.color.card_bg'))
            .borderRadius(8)
            .onClick(() => { this.openDetail(d.id); })
          }
        }, (d: DocItem) => d.id + this.docLabel(d) + d.title + (d.favorite ? '*' : ''))
      }
      .enabled(!this.busy)
      .layoutWeight(1)
      .width('100%')
    }
    .padding(14)
    .width('100%')
    .height('100%')
    .backgroundColor($r('app.color.page_bg'))
  }

  @Builder
  settingsTab() {
    Column({ space: 16 }) {
      Text('本地备份').fontSize(21).fontWeight(FontWeight.Bold).width('100%')
      Text('备份包含资料文字、分类、标签、收藏及已保存的原图。PDF 仅保存提取的文字。请保管好未加密的备份文件。')
        .fontSize(14).lineHeight(22).width('100%')
      Text('单份备份上限 48 MB，原图合计不超过 34 MB。重复合并会再次导入图片。')
        .fontSize(12).fontColor($r('app.color.text_secondary')).width('100%')
      Row({ space: 10 }) {
        Button('导出备份').layoutWeight(1).fontSize(14).onClick(() => { this.backup(false); })
        Button('恢复备份').layoutWeight(1).fontSize(14).onClick(() => { this.backup(true); })
      }.enabled(!this.busy && !this.blocked).width('100%')
      Text(this.backupStatus).fontSize(13).width('100%')
      if (this.pendingCount > 0) {
        Row({ space: 12 }) {
          Button('确认合并').onClick(() => { this.mergeBackup(); })
          Button('取消').onClick(() => {
            this.pendingArchive = undefined;
            this.pendingCount = 0;
            this.backupStatus = '';
          })
        }.enabled(!this.busy)
      }
      Divider()
      Button('搜索设置与设备诊断').width('100%').height(44).fontSize(14)
        .backgroundColor($r('app.color.subtle_bg')).fontColor($r('app.color.text_primary'))
        .onClick(() => { this.diagnosticsOpen = true; })
    }.padding(18).width('100%').height('100%').backgroundColor($r('app.color.page_bg'))
  }

  @Builder
  advancedTab() {
    Column({ space: 10 }) {
      Row({ space: 8 }) {
        Button('返回').fontSize(12).height(32).onClick(() => { this.diagnosticsOpen = false; })
        Text('搜索结果数量').fontSize(13)
        Toggle({ type: ToggleType.Switch, isOn: this.useAutoK })
          .onChange((on: boolean) => { this.useAutoK = on; this.clearResults(); })
        Text(this.useAutoK ? '自动' : '固定 3 条').fontSize(12)
      }
      .width('100%')

      Row({ space: 8 }) {
        Button('校验原图备份').height(36).fontSize(13).onClick(() => {
          this.storageCheck = '校验中';
          verifyAttachments(getContext(this) as common.UIAbilityContext)
            .then((status: string) => { this.storageCheck = status; })
        })
        Text(this.storageCheck).fontSize(12).layoutWeight(1)
      }.width('100%')
      // 能力探测（canIUse，零风险：不 import 任何 Kit）
      Column({ space: 5 }) {
        Text('设备能力探测（canIUse）').fontSize(14).fontWeight(FontWeight.Bold).width('100%')
        Text('仅显示系统声明的能力，实际可用性以运行结果为准。')
          .fontSize(10).fontColor($r('app.color.text_tertiary')).width('100%')
        ForEach(this.caps, (c: CapabilityProbe) => {
          Row({ space: 8 }) {
            Text(c.available ? '✓' : '✗')
              .fontSize(13).width(16)
              .fontColor(c.available ? $r('app.color.ok') : $r('app.color.danger'))
            Column({ space: 1 }) {
              Text(c.label).fontSize(11.5).width('100%')
              Text(c.syscap.replace('SystemCapability.', '')).fontSize(9)
                .fontColor($r('app.color.text_hint')).width('100%')
            }
            .layoutWeight(1)
            .alignItems(HorizontalAlign.Start)
          }
          .width('100%')
          .padding({ left: 8, right: 8, top: 4, bottom: 4 })
        }, (c: CapabilityProbe) => c.syscap)
      }
      .padding(12)
      .width('100%')
      .backgroundColor($r('app.color.card_bg'))
      .borderRadius(8)



      // OCR 质量测试（已知答案，量化退化）
      Column({ space: 6 }) {
        Text('OCR 质量测试（' + QUALITY_CASES.length.toString() + ' 张已知答案的图）').fontSize(14).fontWeight(FontWeight.Bold).width('100%')
        Text('同一段文字，不同退化条件 —— 算字符级召回/精确率，而不是靠印象')
          .fontSize(10).fontColor($r('app.color.text_tertiary')).width('100%')
        Row({ space: 10 }) {
          Button('运行质量测试').height(36).fontSize(13)
            .onClick(() => { this.runQuality(); })
          Text(this.qualityStatus).fontSize(11).fontColor($r('app.color.text_secondary')).layoutWeight(1)
        }
        .width('100%')
        if (this.qualityRows.length > 0) {
          Row({ space: 3 }) {
            Text('图').fontSize(9).fontColor($r('app.color.text_hint')).width(86)
            Text('召回').fontSize(9).fontColor($r('app.color.text_hint')).width(36)
            Text('精确').fontSize(9).fontColor($r('app.color.text_hint')).width(36)
            Text('F1').fontSize(9).fontColor($r('app.color.text_hint')).width(32)
            Text('覆盖').fontSize(9).fontColor($r('app.color.text_faint')).width(36)
            Text('锐度').fontSize(9).fontColor($r('app.color.accent')).width(38)
            Text('置信').fontSize(9).fontColor($r('app.color.accent')).width(34)
            Text('ms').fontSize(9).fontColor($r('app.color.text_hint')).width(30)
          }
          .width('100%')
          Row({ space: 3 }) {
            Text('覆盖=旧方案(已验证无效)  锐度=新方案  置信由锐度给出')
              .fontSize(8).fontColor($r('app.color.text_faint')).width('100%')
          }
          .width('100%')
          ForEach(this.qualityRows, (r: QualityRow) => {
            Row({ space: 3 }) {
              Text(r.label).fontSize(9.5).width(86)
              Text(r.error === '' ? r.recall.toFixed(0) + '%' : '—').fontSize(9.5)
                .fontColor(r.recall >= 90 ? $r('app.color.ok') : (r.recall >= 60 ? $r('app.color.warn') : $r('app.color.danger'))).width(36)
              Text(r.error === '' ? r.precision.toFixed(0) + '%' : '—').fontSize(9.5).width(36)
              Text(r.error === '' ? r.f1.toFixed(0) + '%' : '—').fontSize(9.5).width(32)
              Text(r.coverage > 0 ? r.coverage.toFixed(2) : '—').fontSize(9.5)
                .fontColor($r('app.color.text_faint')).width(36)
              Text(r.sharpness > 0 ? r.sharpness.toFixed(1) : '—').fontSize(9.5)
                .fontColor($r('app.color.accent')).width(38)
              Text(r.confidence > 0 ? r.confidence.toFixed(2) : '—').fontSize(9.5)
                .fontColor(r.confidence >= 0.9 ? $r('app.color.ok')
                  : (r.confidence >= 0.7 ? $r('app.color.warn') : $r('app.color.danger'))).width(34)
              Text(r.error === '' ? r.ms.toString() : '—').fontSize(9.5)
                .fontColor($r('app.color.text_tertiary')).width(30)
            }
            .width('100%')
            .padding({ top: 2, bottom: 2 })
          }, (r: QualityRow, i: number) => r.label + i.toString())
        }
      }
      .padding(12)
      .width('100%')
      .backgroundColor($r('app.color.card_bg'))
      .borderRadius(8)
      // L4：真实 OCR 实测
      Column({ space: 6 }) {
        Text('OCR 实测（CoreVisionKit）').fontSize(14).fontWeight(FontWeight.Bold).width('100%')
        Text('用内置测试图跑一次真实 OCR —— 不依赖相机')
          .fontSize(10).fontColor($r('app.color.text_tertiary')).width('100%')
        Row({ space: 10 }) {
          Button('运行 OCR 实测')
            .height(36).fontSize(13)
            .onClick(() => { this.runOcrTest(); })
          Text(this.ocrStatus).fontSize(11).fontColor($r('app.color.text_secondary')).layoutWeight(1)
        }
        .width('100%')
        if (this.ocrText.length > 0) {
          Text(this.ocrText)
            .fontSize(11)
            .width('100%')
            .padding(8)
            .backgroundColor($r('app.color.page_bg'))
            .borderRadius(6)
        }
      }
      .padding(12)
      .width('100%')
      .backgroundColor($r('app.color.card_bg'))
      .borderRadius(8)
      Column({ space: 8 }) {
        Row({ space: 8 }) {
          Button('运行设备内自测')
            .height(38).fontSize(13)
            .onClick(() => { this.runChecks(); })
          Text(this.checkSummary).fontSize(12)
            .fontColor(this.checkSummary.indexOf('全部通过') >= 0 ? $r('app.color.ok') : $r('app.color.text_secondary'))
            .layoutWeight(1)
        }
        .width('100%')

        if (this.checksDone) {
          List({ space: 1 }) {
            ForEach(this.checks, (c: CheckResult) => {
              ListItem() {
                Row({ space: 8 }) {
                  Text(c.passed ? '✓' : '✗')
                    .fontSize(13).width(18)
                    .fontColor(c.passed ? $r('app.color.ok') : $r('app.color.danger'))
                  Text(c.name).fontSize(11).layoutWeight(1)
                  if (!c.passed) {
                    Text(c.detail).fontSize(10).fontColor($r('app.color.danger'))
                  }
                }
                .padding({ left: 8, right: 8, top: 5, bottom: 5 })
                .width('100%')
              }
            }, (c: CheckResult, i: number) => c.name + i.toString())
          }
          .layoutWeight(1)
          .width('100%')
        }
      }
      .padding(12)
      .width('100%')
      .layoutWeight(1)
      .backgroundColor($r('app.color.card_bg'))
      .borderRadius(8)
    }
    .padding(14)
    .width('100%')
    .height('100%')
    .backgroundColor($r('app.color.page_bg'))
  }

  /** 对照页：并排呈现两份资料的原句与事实差异，由用户判断采用哪份。 */
  @Builder
  compareView() {
    Column({ space: 0 }) {
      Row({ space: 10 }) {
        Button('← 返回')
          .fontSize(13).height(34)
          .backgroundColor($r('app.color.subtle_bg')).fontColor($r('app.color.text_primary'))
          .onClick(() => { this.closeCompare(); })
        Text('内容对照')
          .fontSize(14).fontWeight(FontWeight.Bold).layoutWeight(1)
      }
      .width('100%')
      .padding({ left: 14, right: 14, top: 12, bottom: 10 })
      .backgroundColor($r('app.color.page_bg'))

      Scroll() {
        Column({ space: 10 }) {
          Text('只呈现原句与差异，由你判断采用哪份；原文没有明确日期时，不按导入顺序推断有效版本。')
            .fontSize(10.5).fontColor($r('app.color.text_tertiary')).width('100%')
          if (this.cmpIdentical) {
            Text('两份内容完全相同。')
              .fontSize(12).fontColor($r('app.color.ok')).width('100%')
          } else if (this.cmpDuplicate) {
            Text('两份正文仅相差转发前缀。')
              .fontSize(11).fontColor($r('app.color.warn')).width('100%')
          }

          Text('差异项')
            .fontSize(12).fontWeight(FontWeight.Medium).width('100%')
          if (this.cmpDiffs.length === 0) {
            Text('未发现可提取的字段差异，请核对下方原文。')
              .fontSize(11).fontColor($r('app.color.text_secondary')).width('100%')
          }
          ForEach(this.cmpDiffs, (d: FactDiff) => {
            Column({ space: 3 }) {
              Text(this.factKindLabel(d.kind))
                .fontSize(12).fontWeight(FontWeight.Medium).width('100%')
              if (d.onlyA.length > 0) {
                Text('A 独有：' + d.onlyA.join('、'))
                  .fontSize(11).fontColor($r('app.color.accent')).width('100%')
              }
              if (d.onlyB.length > 0) {
                Text('B 独有：' + d.onlyB.join('、'))
                  .fontSize(11).fontColor($r('app.color.danger')).width('100%')
              }
            }
            .padding(8)
            .width('100%')
            .backgroundColor($r('app.color.card_bg'))
            .borderRadius(6)
          }, (d: FactDiff) => d.kind)

          Column({ space: 4 }) {
            Text(`A · ${this.cmpTitleA}`)
              .fontSize(12.5).fontWeight(FontWeight.Medium).width('100%')
            ForEach(this.cmpSentA, (s: string, i: number) => {
              Text(s).fontSize(12).width('100%').lineHeight(20)
            }, (s: string, i: number) => 'a' + i.toString())
          }
          .padding(10)
          .width('100%')
          .backgroundColor($r('app.color.card_bg'))
          .borderRadius(8)

          Column({ space: 4 }) {
            Text(`B · ${this.cmpTitleB}`)
              .fontSize(12.5).fontWeight(FontWeight.Medium).width('100%')
            ForEach(this.cmpSentB, (s: string, i: number) => {
              Text(s).fontSize(12).width('100%').lineHeight(20)
            }, (s: string, i: number) => 'b' + i.toString())
          }
          .padding(10)
          .width('100%')
          .backgroundColor($r('app.color.card_bg'))
          .borderRadius(8)
        }
        .padding(14)
        .width('100%')
      }
      .layoutWeight(1)
      .width('100%')
      .align(Alignment.TopStart)
    }
    .width('100%')
    .height('100%')
    .backgroundColor($r('app.color.page_bg'))
  }

  /** 详情页：查看与编辑一份资料。打开时替换主界面，返回即关闭。 */
  @Builder
  detailView() {
    Column({ space: 0 }) {
      // 顶栏
      Row({ space: 10 }) {
        Button('← 返回')
          .fontSize(13).height(34)
          .backgroundColor($r('app.color.subtle_bg')).fontColor($r('app.color.text_primary'))
          .onClick(() => {
            this.detailOpen = false;
            this.detailEditing = false;
            this.detailStatus = '';
          })
        Text(this.detailEditing ? '编辑资料' : '资料详情')
          .fontSize(14).fontWeight(FontWeight.Bold).layoutWeight(1)
        if (!this.detailEditing) {
          Button('编辑')
            .fontSize(12).height(34)
            .onClick(() => {
              this.detailEditing = true;
              this.detailStatus = '';
            })
        }
      }
      .width('100%')
      .padding({ left: 14, right: 14, top: 12, bottom: 10 })
      .backgroundColor($r('app.color.page_bg'))

      Column({ space: 8 }) {
        if (this.detailEditing) {
          TextInput({ placeholder: '标题', text: this.detailTitle })
            .height(40).fontSize(13)
            .onChange((v: string) => { this.detailTitle = v; })
          TextInput({ placeholder: '分类，例如课程、生活', text: this.category })
            .height(38).fontSize(14).maxLength(40).onChange((v: string) => { this.category = v; })
          TextInput({ placeholder: '标签，用空格或逗号分隔', text: this.tags })
            .height(38).fontSize(14).maxLength(128).onChange((v: string) => { this.tags = v; })
          Button(this.detailFavorite ? '取消收藏' : '加入收藏').height(34).fontSize(13)
            .onClick(() => { this.detailFavorite = !this.detailFavorite; })
          TextArea({ placeholder: '正文', text: this.detailText })
            .layoutWeight(1).fontSize(12.5)
            .onChange((v: string) => { this.detailText = v; })
        } else {
          Text((this.detailFavorite ? '★ ' : '') + this.detailTitle)
            .fontSize(18).fontWeight(FontWeight.Bold).width('100%').maxLines(2)
          Text(this.category + (this.tags ? '  ' + this.tags : '')).fontSize(12).width('100%')
          Scroll() {
            Column({ space: 14 }) {
              if (this.picture.length > 0) {
                Image(this.picture).width('100%').objectFit(ImageFit.Contain)
                  .onError(() => { this.detailStatus = '原图读取失败'; })
              }
              Text(this.detailText).fontSize(15).width('100%').lineHeight(24).copyOption(CopyOptions.InApp)
            }.width('100%')
          }
          .layoutWeight(1)
          .width('100%')
          .align(Alignment.TopStart)
        }
      }
      .layoutWeight(1)
      .padding(14)
      .width('100%')

      // 底栏
      Row({ space: 10 }) {
        if (this.detailEditing) {
          Button('保存')
            .height(38).fontSize(13).layoutWeight(1)
            .onClick(() => { this.saveDetail(); })
          Button('取消')
            .height(38).fontSize(13).layoutWeight(1)
            .backgroundColor($r('app.color.subtle_bg')).fontColor($r('app.color.text_primary'))
            .onClick(() => {
              this.detailEditing = false;
              // 放弃修改：重新从列表里读回原值
              this.openDetail(this.detailId);
              this.detailStatus = '';
            })
        } else {
          Text(this.detailStatus.length > 0 ? this.detailStatus : '只读。点「编辑」可修改内容。')
            .fontSize(11).fontColor($r('app.color.text_tertiary')).layoutWeight(1)
        }
      }
      .width('100%')
      .padding({ left: 14, right: 14, top: 10, bottom: 14 })
      .backgroundColor($r('app.color.page_bg'))
    }
    .width('100%')
    .height('100%')
    .backgroundColor($r('app.color.page_bg'))
  }

  build() {
    // 外层只负责铺底与「居中」，内容被限制最大宽度。
    //
    // WHY A MAX WIDTH INSTEAD OF A TWO-PANE LAYOUT
    //   平板横屏（约 1280×800vp）和 2in1 上，如果不限宽，
    //   一行正文会被拉到 1200vp 以上 —— 眼睛要横扫一整屏，非常难读。
    //   限宽 + 居中是最小改动、且对三种形态都成立的做法：
    //     手机竖屏（约 400vp） → 占满，无变化
    //     手机横屏（约 800vp） → 占满，无变化
    //     平板/2in1 横屏      → 居中在 900vp，两侧留白
    //   真正的双栏（列表 + 详情同屏）是更好的形态，但改动面大，留作后续；
    //   限宽已经解决了"拉伸难看"这个主要问题。
    Column() {
      Column() {
        if (this.diagnosticsOpen) {
          this.advancedTab()
        } else if (this.compareOpen) {
          this.compareView()
        } else if (this.detailOpen) {
          this.detailView()
        } else {
          Tabs({ barPosition: BarPosition.End, index: this.currentTab }) {
            TabContent() { this.searchTab() }.tabBar('搜索')
            TabContent() { this.libraryTab() }.tabBar('资料')
            TabContent() { this.settingsTab() }.tabBar('设置')
          }
          .onChange((i: number) => { this.currentTab = i; })
          .barHeight(52)
          .width('100%')
          .height('100%')
        }
      }
      .width('100%')
      .height('100%')
      .constraintSize({ maxWidth: 900 })
    }
    .width('100%')
    .height('100%')
    .alignItems(HorizontalAlign.Center)
    .backgroundColor($r('app.color.page_bg'))
  }
}
