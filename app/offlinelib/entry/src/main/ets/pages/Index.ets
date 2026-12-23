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
  @State busy: boolean = false;
  @State blocked: boolean = false;
  @State homeSaved: boolean = false;
  @State starError: string = '';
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
        // 不再预置示例资料 —— 应用市场审核要求"移除应用内的测试数据
        // （如预置的示例笔记）"。首次启动保持空库，由用户自己导入。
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
          .fontColor($r('app.color.clay'))
          .fontWeight(FontWeight.Bold)
      }, (_s: Span, i: number) => i.toString())
      if (spans.length > 0) {
        Span(text.substring(spans[spans.length - 1].end))
      }
    }
    .fontSize(15).lineHeight(24).fontColor($r('app.color.text_primary'))
    .width('100%')
  }

  @Builder
  navItem(index: number, label: string, icon: Resource) {
    Column({ space: 3 }) {
      Image(icon).width(23).height(23)
        .opacity(this.currentTab === index ? 1 : 0.67)
      Text(label).fontSize(12)
        .fontWeight(this.currentTab === index ? FontWeight.Bold : FontWeight.Regular)
        .fontColor(this.currentTab === index ? $r('app.color.accent') : $r('app.color.text_hint'))
    }.width('100%').height('100%').justifyContent(FlexAlign.Center)
  }

  private toggleFavorite(d: DocItem): void {
    if (this.busy || this.blocked || !this.svc.setFavorite(d.id, !d.favorite)) {
      return;
    }
    this.starError = '';
    if (!this.persist()) {
      this.svc.setFavorite(d.id, d.favorite === true);
      this.starError = '未能保存收藏，请检查存储空间。';
      this.persistStatus = this.starError;
    }
    this.docs = this.svc.documents();
  }

  @Builder
  starButton(d: DocItem) {
    Button({ type: ButtonType.Normal }) {
      Image(d.favorite ? $r('app.media.ol_saved') : $r('app.media.ol_star')).width(21).height(21)
    }
    .padding(0).width(42).height(44).borderRadius(8).backgroundColor(Color.Transparent)
    .accessibilityText((d.favorite ? '取消收藏 ' : '收藏 ') + d.title)
    .enabled(!this.busy && !this.blocked)
    .onClick(() => { this.toggleFavorite(d); })
  }

  @Builder
  docSummary(d: DocItem, preview: boolean) {
    Row({ space: 12 }) {
      if (d.source === 'album' && d.uri.startsWith('photo_')) {
        Image(photoUrl(getContext(this) as common.UIAbilityContext, d.uri))
          .alt($r('app.media.ol_photo')).width(48).height(56).borderRadius(5)
          .sourceSize({ width: 144, height: 168 }).objectFit(ImageFit.Cover)
      } else {
        Image(d.source === 'album' ? $r('app.media.ol_photo') :
          (d.source === 'file' ? $r('app.media.ol_file') : $r('app.media.ol_note')))
          .width(25).height(25)
      }
      Column({ space: 5 }) {
        Text(d.title)
          .fontSize(16).fontWeight(FontWeight.Medium).fontColor($r('app.color.text_primary'))
          .maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis }).width('100%')
        if (preview && d.text.length > 0 && d.text !== d.title) {
          Text(d.text.substring(0, 100).replace(/\s+/g, ' ')).fontSize(14).lineHeight(21)
            .fontColor($r('app.color.text_secondary')).maxLines(2)
            .textOverflow({ overflow: TextOverflow.Ellipsis }).width('100%')
        }
        Text(this.docLabel(d)).fontSize(12).fontColor($r('app.color.text_secondary'))
          .maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis }).width('100%')
      }.layoutWeight(1)
    }.layoutWeight(1).padding({ top: 15, bottom: 15 })
      .onClick(() => { this.openDetail(d.id); })
  }

  @Builder
  searchTab() {
    Column({ space: 14 }) {
      Row() {
        Image($r('app.media.ol_mark')).width(29).height(29).margin({ right: 9 })
        Text('离线资料库').fontSize(25).fontWeight(FontWeight.Bold).fontColor($r('app.color.text_primary'))
        Blank()
        Text('本机 · ' + this.docCount.toString() + ' 份').fontSize(13).fontColor($r('app.color.accent'))
      }.width('100%').padding({ top: 6, bottom: 4 })
      Row({ space: 10 }) {
        TextInput({ placeholder: '搜索标题、正文或编号', text: this.query }).backgroundColor($r('app.color.card_bg')).fontColor($r('app.color.text_primary')).placeholderColor($r('app.color.text_hint'))
          .borderRadius(9).border({ width: 1, color: $r('app.color.line') })
          .layoutWeight(1).height(46).fontSize(15)
          .showUnderline(false).cancelButton({ style: CancelButtonStyle.INPUT })
          .onChange((v: string) => {
            if (v !== this.query) {
              this.query = v;
              this.clearResults();
            }
          })
          .onSubmit(() => { this.doSearch(); })
        Button('搜索', { type: ButtonType.Normal })
          .borderRadius(9)
          .backgroundColor($r('app.color.action')).fontColor($r('app.color.on_action')).height(46).width(74).fontSize(15)
          .onClick(() => { this.doSearch(); })
      }.width('100%')

      if (this.history.length > 0 && this.query.length === 0) {
        Row({ space: 10 }) {
          Text('最近搜索').fontSize(12).fontColor($r('app.color.text_secondary'))
          List({ space: 8 }) {
            ForEach(this.history, (h: string) => {
              ListItem() {
                Text(h).fontSize(13).fontColor($r('app.color.accent'))
                  .maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
                  .constraintSize({ maxWidth: 150 }).padding({ left: 10, right: 10, top: 6, bottom: 6 })
                  .backgroundColor($r('app.color.accent_bg')).borderRadius(6)
                  .onClick(() => { this.query = h; this.doSearch(); })
              }
            }, (h: string) => h)
          }.listDirection(Axis.Horizontal).height(34).layoutWeight(1).scrollBar(BarState.Off)
          Text('清空').fontSize(13).fontColor($r('app.color.text_secondary')).height(38)
            .onClick(() => { this.clearHistory(); })
        }.width('100%')
      }

      if (this.query.length === 0 && this.pickA.length === 0) {
        if (this.docCount === 0) {
          Column({ space: 12 }) {
            Image($r('app.media.ol_library')).width(52).height(52)
            Text('添加第一份资料').fontSize(19).fontWeight(FontWeight.Medium)
            Text('保存图片、文件或笔记，随时离线查找。')
              .fontSize(14).lineHeight(22).textAlign(TextAlign.Center).fontColor($r('app.color.text_secondary'))
            Button('去添加', { type: ButtonType.Normal })
              .borderRadius(9)
              .backgroundColor($r('app.color.action')).fontColor($r('app.color.on_action')).margin({ top: 8 }).height(42).fontSize(15)
              .onClick(() => { this.currentTab = 1; })
          }.layoutWeight(1).justifyContent(FlexAlign.Center).padding({ bottom: 48 })
        } else {
          Row({ space: 16 }) {
            Text('最近添加').fontSize(16).height(42)
              .fontWeight(this.homeSaved ? FontWeight.Regular : FontWeight.Bold)
              .fontColor(this.homeSaved ? $r('app.color.text_hint') : $r('app.color.accent'))
              .onClick(() => { this.homeSaved = false; })
            Text('收藏').fontSize(16).height(42)
              .fontWeight(this.homeSaved ? FontWeight.Bold : FontWeight.Regular)
              .fontColor(this.homeSaved ? $r('app.color.accent') : $r('app.color.text_hint'))
              .onClick(() => { this.homeSaved = true; })
            Blank()
            Text('全部资料  ›').fontSize(14).fontColor($r('app.color.accent')).height(42)
              .onClick(() => {
                this.filter = '';
                this.favorites = false;
                this.currentTab = 1;
              })
          }.width('100%').margin({ top: 6 })
          if (this.starError.length > 0) {
            Text(this.starError).fontSize(13).fontColor($r('app.color.danger')).width('100%')
          }
          if (this.homeSaved && !this.docs.some((item: DocItem) => item.favorite === true)) {
            Text('点资料右侧的星标，把常用资料放在这里。')
              .fontSize(14).fontColor($r('app.color.text_secondary')).margin({ top: 30 })
          }
          List() {
            ForEach(this.homeSaved ? filterDocs(this.docs, true, '').reverse() : this.docs.slice(-8).reverse(), (d: DocItem) => {
              ListItem() {
                Row({ space: 8 }) {
                  this.docSummary(d, true)
                  this.starButton(d)
                }.width('100%')
              }
            }, (d: DocItem) => d.id + d.title + this.docLabel(d) + (d.favorite ? '*' : ''))
          }.divider({ strokeWidth: 1, color: $r('app.color.line') }).layoutWeight(1).width('100%')
        }
      } else {
        // 对照选择状态：选了 A 之后提示再选一份
        if (this.pickA.length > 0) {
          Row({ space: 8 }) {
            Text(this.cmpStatus.length > 0 ? this.cmpStatus : `已选 A：${this.pickATitle}`)
              .fontSize(12).fontColor($r('app.color.accent')).layoutWeight(1)
            Text('取消')
              .fontSize(12).fontColor($r('app.color.text_hint'))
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
              .fontSize(12).fontColor($r('app.color.accent')).width('100%')
            ForEach(this.relatedDocs, (r: RelatedDoc) => {
              Row({ space: 6 }) {
                Text(this.titleOf(r.docId)).fontSize(13).layoutWeight(1).maxLines(1).textOverflow({ overflow: TextOverflow.Ellipsis })
                if (r.relation === 'duplicate') {
                  Text('疑似副本').fontSize(12).fontColor($r('app.color.danger'))
                }
                Button(this.pickA === r.docId ? '已选 A' : '选作对照', { type: ButtonType.Normal }).borderRadius(9)
                  .fontSize(12).height(34)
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
          Text(this.searchStatus).fontSize(12).fontColor($r('app.color.text_tertiary')).layoutWeight(1)
          if (!this.expanded && (this.hits.length > this.docGroups.length || (this.candidateCount > this.kUsed && this.kUsed < OPTS_EXPAND.topK))) {
            Button('展开其余匹配', { type: ButtonType.Normal }).borderRadius(9)
              .fontSize(12).height(34)
              .backgroundColor($r('app.color.subtle_bg')).fontColor($r('app.color.accent'))
              .onClick(() => { this.doExpand(); })
          }
          if (this.expanded) {
            Text(this.candidateCount > this.kUsed ? '已取前 ' + this.kUsed.toString() + ' 条' : '已展开').fontSize(12).fontColor($r('app.color.text_hint'))
          }
        }
        .width('100%')

        // 结果按资料聚合展示；展开后同资料的其余命中块也一并列出
        List({ space: 8 }) {
          ForEach(this.docGroups, (g: DocumentHits) => {
            ListItem() {
              Column({ space: 4 }) {
                Row({ space: 6 }) {
                  Text(this.titleOf(g.docId)).fontSize(16).maxLines(2).textOverflow({ overflow: TextOverflow.Ellipsis }).fontWeight(FontWeight.Medium).layoutWeight(1)
                  Button('查看全文', { type: ButtonType.Normal })
                    .borderRadius(9)
                    .backgroundColor($r('app.color.accent_bg')).fontColor($r('app.color.accent')).fontSize(12).height(34)
                    .onClick(() => { this.openDetail(g.docId); })
                }
                .width('100%')
                this.highlightText(g.best.chunk.text, g.best.spans)
                if (this.expanded && g.hits.length > 1) {
                  ForEach(g.hits, (h: Hit) => {
                    if (h.chunk.id !== g.best.chunk.id) {
                      Column({ space: 2 }) {
                        Text('其余匹配').fontSize(12).fontColor($r('app.color.text_hint')).width('100%')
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
                    .fontSize(12).fontColor($r('app.color.text_hint')).width('100%')
                }
                Row({ space: 6 }) {
                  Button(this.pickA === g.docId ? '已选 A（点此取消）' : '选作对照', { type: ButtonType.Normal }).borderRadius(9)
                    .fontSize(12).height(34)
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
    }
    .padding({ left: 20, right: 20, top: 18, bottom: 12 })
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
      Row() {
        Text('我的资料').fontSize(25).fontWeight(FontWeight.Bold).fontColor($r('app.color.text_primary'))
        Blank()
        Text(this.docCount.toString() + ' 份').fontSize(13).fontColor($r('app.color.accent'))
      }.padding({ top: 6, bottom: 8 }).width('100%')
      Row({ space: 8 }) {
        Button('导入图片', { type: ButtonType.Normal })
          .borderRadius(9)
          .backgroundColor($r('app.color.action')).fontColor($r('app.color.on_action'))
          .layoutWeight(1).height(42).fontSize(14)
          .onClick(() => { this.pickBatch(true); })
        Button('导入文件', { type: ButtonType.Normal })
          .borderRadius(9)
          .backgroundColor($r('app.color.accent_bg')).fontColor($r('app.color.accent'))
          .layoutWeight(1).height(42).fontSize(14)
          .onClick(() => { this.pickBatch(false); })
        Button(this.composing ? '收起' : '写笔记', { type: ButtonType.Normal })
          .borderRadius(9)
          .backgroundColor($r('app.color.clay_bg')).fontColor($r('app.color.clay'))
          .layoutWeight(1).height(42).fontSize(14)
          .onClick(() => { this.composing = !this.composing; })
      }
      .enabled(!this.busy && !this.blocked)
      .width('100%')
      if (this.composing) {
        TextInput({ placeholder: '标题（可留空）', text: this.inputTitle }).backgroundColor($r('app.color.card_bg')).fontColor($r('app.color.text_primary')).placeholderColor($r('app.color.text_hint'))
          .borderRadius(9).border({ width: 1, color: $r('app.color.line') })
          .height(40).fontSize(14).onChange((v: string) => { this.inputTitle = v; })
        TextArea({ placeholder: '粘贴或输入内容', text: this.inputText }).backgroundColor($r('app.color.card_bg')).fontColor($r('app.color.text_primary')).placeholderColor($r('app.color.text_hint'))
          .borderRadius(9).border({ width: 1, color: $r('app.color.line') })
          .height(96).fontSize(14).onChange((v: string) => { this.inputText = v; })
        Button('加入资料库', { type: ButtonType.Normal })
          .borderRadius(9)
          .backgroundColor($r('app.color.action')).fontColor($r('app.color.on_action')).height(38).fontSize(14).enabled(!this.busy && !this.blocked)
          .onClick(() => { this.doImport(); })
      } else {
        Text('每次最多 10 份 · 图片或文字 PDF 16 MB，TXT / MD 4 MB')
          .fontSize(12).fontColor($r('app.color.text_secondary')).width('100%')
      }
      if (this.importStatus.length > 0) {
        Text(this.importStatus).fontSize(12).maxLines(3).width('100%')
      }
      Row({ space: 8 }) {
        TextInput({ placeholder: '筛选分类或标签', text: this.filter }).backgroundColor($r('app.color.card_bg')).fontColor($r('app.color.text_primary')).placeholderColor($r('app.color.text_hint'))
          .borderRadius(9).border({ width: 1, color: $r('app.color.line') }).height(42).fontSize(13)
          .layoutWeight(1).onChange((v: string) => { this.filter = v; })
        Button(this.favorites ? '显示全部' : '只看收藏', { type: ButtonType.Normal }).borderRadius(9).height(38).fontSize(12)
          .backgroundColor($r('app.color.subtle_bg')).fontColor($r('app.color.accent'))
          .onClick(() => { this.favorites = !this.favorites; })
      }
      .width('100%')
      if (filterDocs(this.docs, this.favorites, this.filter).length === 0) {
        Text(this.docCount === 0 ? '添加第一份资料，之后可离线检索。' : '当前筛选条件下没有资料')
          .fontSize(14).fontColor($r('app.color.text_secondary')).margin({ top: 32 })
      }
      List() {
        ForEach(filterDocs(this.docs, this.favorites, this.filter).reverse(), (d: DocItem) => {
          ListItem() {
            Row({ space: 8 }) {
              this.docSummary(d, false)
              if (this.pendingDeleteId !== d.id) {
                this.starButton(d)
              }
              // 删除两步确认：一点就删在手机上太容易误触，
              // 而资料删掉是找不回来的。
              if (this.pendingDeleteId === d.id) {
                Row({ space: 6 }) {
                  Button('确认删除', { type: ButtonType.Normal }).borderRadius(9)
                    .fontSize(12).height(34)
                    .backgroundColor($r('app.color.danger')).fontColor($r('app.color.on_action'))
                    .onClick(() => { this.confirmDelete(); })
                  Button('取消', { type: ButtonType.Normal }).borderRadius(9)
                    .fontSize(12).height(34)
                    .backgroundColor($r('app.color.subtle_bg')).fontColor($r('app.color.text_primary'))
                    .onClick(() => { this.cancelDelete(); })
                }
              } else {
                Button('删除', { type: ButtonType.Normal }).borderRadius(9)
                  .fontSize(12).height(34)
                  .backgroundColor($r('app.color.subtle_bg')).fontColor($r('app.color.danger'))
                  .onClick(() => { this.askDelete(d.id); })
              }
            }
            .width('100%')
          }
        }, (d: DocItem) => d.id + this.docLabel(d) + d.title + (d.favorite ? '*' : ''))
      }
      .divider({ strokeWidth: 1, color: $r('app.color.line') })
      .enabled(!this.busy)
      .layoutWeight(1)
      .width('100%')
      if (this.persistStatus.length > 0) {
        Text(this.persistStatus).fontSize(12).maxLines(2).width('100%')
          .fontColor(this.blocked || this.persistStatus.includes('失败') ? $r('app.color.danger') : $r('app.color.text_secondary'))
      }
    }
    .padding({ left: 20, right: 20, top: 18, bottom: 12 })
    .width('100%')
    .height('100%')
    .backgroundColor($r('app.color.page_bg'))
  }

  @Builder
  settingsTab() {
    Scroll() {
      Column({ space: 16 }) {
        Text('设置').fontSize(25).fontWeight(FontWeight.Bold).width('100%').margin({ top: 6, bottom: 12 })
        Text('本地备份').fontSize(18).fontWeight(FontWeight.Bold).width('100%')
        Text('备份包含资料文字、分类、标签、收藏和原图。PDF 仅保存提取的文字。')
          .fontSize(14).lineHeight(22).width('100%')
        Text('备份文件未加密，请保存在可信位置。').fontSize(14).fontColor($r('app.color.clay')).width('100%')
        Text('单份备份上限 48 MB，原图合计不超过 34 MB。重复合并会再次导入图片。')
          .fontSize(12).fontColor($r('app.color.text_secondary')).width('100%')
        Row({ space: 10 }) {
          Button('导出备份', { type: ButtonType.Normal })
            .borderRadius(9)
            .backgroundColor($r('app.color.action')).fontColor($r('app.color.on_action'))
            .layoutWeight(1).fontSize(14).onClick(() => { this.backup(false); })
          Button('恢复备份', { type: ButtonType.Normal })
            .borderRadius(9)
            .backgroundColor($r('app.color.accent_bg')).fontColor($r('app.color.accent'))
            .layoutWeight(1).fontSize(14).onClick(() => { this.backup(true); })
        }.enabled(!this.busy && !this.blocked).width('100%')
        Text(this.backupStatus).fontSize(13).width('100%')
        if (this.pendingCount > 0) {
          Row({ space: 12 }) {
            Button('确认合并', { type: ButtonType.Normal })
              .borderRadius(9)
              .backgroundColor($r('app.color.action')).fontColor($r('app.color.on_action'))
              .onClick(() => { this.mergeBackup(); })
            Button('取消', { type: ButtonType.Normal })
              .borderRadius(9)
              .backgroundColor($r('app.color.subtle_bg')).fontColor($r('app.color.text_primary'))
              .onClick(() => {
              this.pendingArchive = undefined;
              this.pendingCount = 0;
              this.backupStatus = '';
            })
          }.enabled(!this.busy)
        }
      }.padding(20).width('100%')
    }.align(Alignment.TopStart).width('100%').height('100%').backgroundColor($r('app.color.page_bg'))
  }

  /**
   * 「关于」页。
   *
   * WHY 原来的「高级」页被整体替换掉
   *   应用市场审核退回意见第 2 条明确说：
   *     「应用显示为测试版本，应用内含有测试数据及测试模块。
   *       具体表现为 …… 第 6、7 张截图展示了『高级』页面，
   *       包含『OCR 质量测试』『OCR 实测』『运行设备内自测』等
   *       明显的测试功能模块。」
   *
   *   所以把「设备能力探测 / OCR 质量测试 / OCR 实测 / 设备内自测」
   *   全部移出发布版，换成面向普通用户的「关于」页——
   *   它只说明"这是什么、能做什么、怎么用、数据存在哪"。
   *
   *   另外，原页面用 Column 堆叠且没有 Scroll，
   *   内容超出屏幕后无法上下滑动（审核意见第 1 条「无法上下滑动」）。
   *   这里改成 Scroll 包裹，内容多少都能滚。
   */
  @Builder
  aboutTab() {
    Scroll() {
      Column({ space: 14 }) {
        Text('关于离线资料库').fontSize(25).fontWeight(FontWeight.Bold).width('100%').margin({ top: 6 })
        Text('版本 1.0.0').fontSize(13).fontColor($r('app.color.text_secondary')).width('100%')
        Text('把散落的图片、文件和笔记保存在本机，断网也能查找和对照。')
          .fontSize(16).lineHeight(26).width('100%')
        this.guideSection('收集资料', '在「资料」中选择图片、导入文件或写笔记。支持 TXT、Markdown 和带文字层的 PDF。图片识别不可用时，也能保留原图并补充文字。')
        this.guideSection('查找与对照', '输入标题、正文或编号。点「查看全文」核对原文，或依次选择两份资料，对照日期、地点和金额等信息。')
        this.guideSection('整理资料', '在详情页点「编辑」，设置分类、标签和收藏。回到「资料」就能按这些条件筛选。')
        this.guideSection('隐私与备份', '应用不联网。图片和文件由你通过系统选择器挑选。卸载会清除本机资料，请提前在「设置」中导出备份。')
      }.padding(20).width('100%')
    }.align(Alignment.TopStart).width('100%').height('100%').backgroundColor($r('app.color.page_bg'))
  }

  @Builder
  guideSection(title: string, body: string) {
    Divider().color($r('app.color.line')).margin({ top: 6 })
    Text(title).fontSize(17).fontWeight(FontWeight.Medium).fontColor($r('app.color.accent')).width('100%')
    Text(body).fontSize(15).lineHeight(24).fontColor($r('app.color.text_secondary')).width('100%')
  }

  @Builder
  compareView() {
    Column({ space: 0 }) {
      Row({ space: 10 }) {
        Button('← 返回', { type: ButtonType.Normal }).borderRadius(9)
          .fontSize(13).height(34)
          .backgroundColor($r('app.color.subtle_bg')).fontColor($r('app.color.text_primary'))
          .onClick(() => { this.closeCompare(); })
        Text('内容对照')
          .fontSize(18).fontWeight(FontWeight.Bold).layoutWeight(1)
      }
      .width('100%')
      .padding({ left: 14, right: 14, top: 12, bottom: 10 })
      .backgroundColor($r('app.color.page_bg'))

      Scroll() {
        Column({ space: 10 }) {
          Text('请对照下方原文确认差异，导入顺序不代表生效顺序。')
            .fontSize(12).fontColor($r('app.color.text_tertiary')).width('100%')
          if (this.cmpIdentical) {
            Text('两份内容完全相同。')
              .fontSize(12).fontColor($r('app.color.ok')).width('100%')
          } else if (this.cmpDuplicate) {
            Text('两份正文仅相差转发前缀。')
              .fontSize(12).fontColor($r('app.color.warn')).width('100%')
          }

          Text('差异项')
            .fontSize(16).fontWeight(FontWeight.Medium).width('100%')
          if (this.cmpDiffs.length === 0) {
            Text('未发现可提取的字段差异，请核对下方原文。')
              .fontSize(12).fontColor($r('app.color.text_secondary')).width('100%')
          }
          ForEach(this.cmpDiffs, (d: FactDiff) => {
            Column({ space: 3 }) {
              Text(this.factKindLabel(d.kind))
                .fontSize(14).fontWeight(FontWeight.Medium).width('100%')
              if (d.onlyA.length > 0) {
                Text('A  ·  ' + d.onlyA.join('、'))
                  .fontSize(14).fontColor($r('app.color.accent')).width('100%')
              }
              if (d.onlyB.length > 0) {
                Text('B  ·  ' + d.onlyB.join('、'))
                  .fontSize(14).fontColor($r('app.color.clay')).width('100%')
              }
            }
            .padding(8)
            .width('100%')
            .backgroundColor($r('app.color.card_bg'))
            .borderRadius(6)
          }, (d: FactDiff) => d.kind)

          Column({ space: 4 }) {
            Text(`A · ${this.cmpTitleA}`)
              .fontSize(15).fontWeight(FontWeight.Medium).width('100%')
            ForEach(this.cmpSentA, (s: string, i: number) => {
              Text(s).fontSize(15).fontColor($r('app.color.text_primary')).width('100%').lineHeight(24)
            }, (s: string, i: number) => 'a' + i.toString())
          }
          .padding(10)
          .width('100%')
          .backgroundColor($r('app.color.card_bg'))
          .borderRadius(8)

          Column({ space: 4 }) {
            Text(`B · ${this.cmpTitleB}`)
              .fontSize(15).fontWeight(FontWeight.Medium).width('100%')
            ForEach(this.cmpSentB, (s: string, i: number) => {
              Text(s).fontSize(15).fontColor($r('app.color.text_primary')).width('100%').lineHeight(24)
            }, (s: string, i: number) => 'b' + i.toString())
          }
          .padding(10)
          .width('100%')
          .backgroundColor($r('app.color.card_bg'))
          .borderRadius(8)
        }
        .padding({ left: 20, right: 20, top: 18, bottom: 12 })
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
        Button('← 返回', { type: ButtonType.Normal }).borderRadius(9)
          .fontSize(13).height(34)
          .backgroundColor($r('app.color.subtle_bg')).fontColor($r('app.color.text_primary'))
          .onClick(() => {
            this.detailOpen = false;
            this.detailEditing = false;
            this.detailStatus = '';
          })
        Text(this.detailEditing ? '编辑资料' : '资料详情')
          .fontSize(18).fontWeight(FontWeight.Bold).layoutWeight(1)
        if (!this.detailEditing) {
          Button('编辑', { type: ButtonType.Normal }).borderRadius(9).backgroundColor($r('app.color.action')).fontColor($r('app.color.on_action'))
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
          TextInput({ placeholder: '标题', text: this.detailTitle }).backgroundColor($r('app.color.card_bg')).fontColor($r('app.color.text_primary')).placeholderColor($r('app.color.text_hint'))
            .borderRadius(9).border({ width: 1, color: $r('app.color.line') })
            .height(40).fontSize(13)
            .onChange((v: string) => { this.detailTitle = v; })
          TextInput({ placeholder: '分类，例如课程、生活', text: this.category }).backgroundColor($r('app.color.card_bg')).fontColor($r('app.color.text_primary')).placeholderColor($r('app.color.text_hint'))
            .borderRadius(9).border({ width: 1, color: $r('app.color.line') })
            .height(42).fontSize(14).maxLength(40).onChange((v: string) => { this.category = v; })
          TextInput({ placeholder: '标签，用空格或逗号分隔', text: this.tags }).backgroundColor($r('app.color.card_bg')).fontColor($r('app.color.text_primary')).placeholderColor($r('app.color.text_hint'))
            .borderRadius(9).border({ width: 1, color: $r('app.color.line') })
            .height(42).fontSize(14).maxLength(128).onChange((v: string) => { this.tags = v; })
          Button(this.detailFavorite ? '取消收藏' : '加入收藏', { type: ButtonType.Normal })
            .borderRadius(9)
            .backgroundColor($r('app.color.accent_bg')).fontColor($r('app.color.accent')).height(34).fontSize(13)
            .onClick(() => { this.detailFavorite = !this.detailFavorite; })
          TextArea({ placeholder: '正文', text: this.detailText }).backgroundColor($r('app.color.card_bg')).fontColor($r('app.color.text_primary')).placeholderColor($r('app.color.text_hint'))
            .borderRadius(9).border({ width: 1, color: $r('app.color.line') })
            .layoutWeight(1).fontSize(12.5)
            .onChange((v: string) => { this.detailText = v; })
        } else {
          Text((this.detailFavorite ? '★ ' : '') + this.detailTitle)
            .fontSize(18).fontWeight(FontWeight.Bold).width('100%').maxLines(2)
          if (this.category || this.tags) {
            Text(this.category + (this.tags ? '  #' + this.tags.split(' ').join('  #') : ''))
              .fontSize(13).fontColor($r('app.color.accent')).width('100%').maxLines(2)
          }
          Scroll() {
            Column({ space: 14 }) {
              if (this.picture.length > 0) {
                Image(this.picture).width('100%').objectFit(ImageFit.Contain)
                  .onError(() => { this.detailStatus = '原图读取失败'; })
              }
              Text(this.detailText).fontSize(16).fontColor($r('app.color.text_primary')).width('100%').lineHeight(27).copyOption(CopyOptions.InApp)
            }.width('100%')
          }
          .layoutWeight(1)
          .width('100%')
          .align(Alignment.TopStart)
        }
      }
      .layoutWeight(1)
      .padding({ left: 20, right: 20, top: 18, bottom: 12 })
      .width('100%')

      // 底栏
      Row({ space: 10 }) {
        if (this.detailEditing) {
          Button('保存', { type: ButtonType.Normal }).borderRadius(9).backgroundColor($r('app.color.action')).fontColor($r('app.color.on_action'))
            .height(42).fontSize(13).layoutWeight(1)
            .onClick(() => { this.saveDetail(); })
          Button('取消', { type: ButtonType.Normal }).borderRadius(9)
            .height(42).fontSize(13).layoutWeight(1)
            .backgroundColor($r('app.color.subtle_bg')).fontColor($r('app.color.text_primary'))
            .onClick(() => {
              this.detailEditing = false;
              // 放弃修改：重新从列表里读回原值
              this.openDetail(this.detailId);
              this.detailStatus = '';
            })
        } else {
          Text(this.detailStatus.length > 0 ? this.detailStatus : '只读。点「编辑」可修改内容。')
            .fontSize(12).fontColor($r('app.color.text_tertiary')).layoutWeight(1)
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
        if (this.compareOpen) {
          this.compareView()
        } else if (this.detailOpen) {
          this.detailView()
        } else {
          Tabs({ barPosition: BarPosition.End, index: this.currentTab }) {
            TabContent() { this.searchTab() }.tabBar(this.navItem(0, '搜索', $r('app.media.ol_search')))
            TabContent() { this.libraryTab() }.tabBar(this.navItem(1, '资料', $r('app.media.ol_library')))
            TabContent() { this.aboutTab() }.tabBar(this.navItem(2, '关于', $r('app.media.ol_about')))
            TabContent() { this.settingsTab() }.tabBar(this.navItem(3, '设置', $r('app.media.ol_settings')))
          }
          .onChange((i: number) => { this.currentTab = i; })
          .barHeight(62)
          .barBackgroundColor($r('app.color.card_bg'))
          .divider({ strokeWidth: 1, color: $r('app.color.line') })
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
