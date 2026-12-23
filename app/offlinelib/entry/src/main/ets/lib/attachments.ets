import { fileIo as fs, fileUri, picker } from '@kit.CoreFileKit';
import { common } from '@kit.AbilityKit';
import { util } from '@kit.ArkTS';
import { DocItem, DocStoreSnapshot } from './types';
import { parseArchive } from './store';

const MAX_FILE = 16 * 1024 * 1024;
const MAX_ARCHIVE = 48 * 1024 * 1024;
let serial = 0;

function bytes(uri: string, limit: number): ArrayBuffer {
  const f = fs.openSync(uri, fs.OpenMode.READ_ONLY);
  try {
    const size = fs.statSync(f.fd).size;
    if (size <= 0 || size > limit) {
      throw new Error('文件为空或超出大小上限');
    }
    const buf = new ArrayBuffer(size);
    if (fs.readSync(f.fd, buf) !== size) {
      throw new Error('未完整读取');
    }
    return buf;
  } finally {
    fs.closeSync(f);
  }
}

function writeBytes(path: string, data: ArrayBuffer): void {
  const f = fs.openSync(path, fs.OpenMode.CREATE | fs.OpenMode.READ_WRITE | fs.OpenMode.TRUNC);
  try {
    if (fs.writeSync(f.fd, data) !== data.byteLength) {
      throw new Error('写入不完整');
    }
    fs.fsyncSync(f.fd);
  } finally {
    fs.closeSync(f);
  }
}

export function isPhoto(uri: string): boolean {
  return /^photo_[0-9]+_[0-9]+\.jpg$/.test(uri);
}

export function photoUrl(ctx: common.UIAbilityContext, key: string): string {
  return isPhoto(key) ? fileUri.getUriFromPath(ctx.filesDir + '/' + key) : '';
}

export function removePhoto(ctx: common.UIAbilityContext, key: string): void {
  if (isPhoto(key)) {
    try { fs.unlinkSync(ctx.filesDir + '/' + key); } catch (e) {}
  }
}

function savePhoto(ctx: common.UIAbilityContext, data: ArrayBuffer): string {
  if (data.byteLength === 0 || data.byteLength > MAX_FILE) {
    throw new Error('图片大小异常');
  }
  const name = 'photo_' + Date.now().toString() + '_' + (++serial).toString() + '.jpg';
  try {
    writeBytes(ctx.filesDir + '/' + name, data);
    return name;
  } catch (e) {
    removePhoto(ctx, name);
    throw new Error('原图保存失败');
  }
}

export function copyPhoto(ctx: common.UIAbilityContext, uri: string): string {
  return savePhoto(ctx, bytes(uri, MAX_FILE));
}

export async function pdfText(ctx: common.UIAbilityContext, uri: string): Promise<string> {
  const local = ctx.cacheDir + '/read_' + (++serial).toString() + '.pdf';
  try {
    writeBytes(local, bytes(uri, MAX_FILE));
    const kit = await import('@kit.PDFKit');
    const pdf = new kit.pdfService.PdfDocument();
    if (pdf.loadDocument(local) !== kit.pdfService.ParseResult.PARSE_SUCCESS) {
      throw new Error('PDF 无法打开');
    }
    try {
      const count = pdf.getPageCount();
      if (count > 200) {
        throw new Error('超过 200 页');
      }
      let text = '';
      for (let i = 0; i < count; i++) {
        const page = pdf.getPage(i);
        try {
          const content = page.getTextContent().trim();
          if (content.length > 0) {
            text += '第 ' + (i + 1).toString() + ' 页\n' + content + '\n\n';
          }
        } finally {
          page.release();
        }
        if (text.length > 1000000) {
          throw new Error('PDF 文字过多');
        }
        if (i % 5 === 0) {
          await new Promise<void>((resolve) => { setTimeout(resolve, 1); });
        }
      }
      return text.trim();
    } finally {
      pdf.releaseDocument();
    }
  } finally {
    try { fs.unlinkSync(local); } catch (e) {}
  }
}

// 导出时用内嵌数据取代本机路径。导入时只创建新附件，不接受外部指定路径。
function pack(ctx: common.UIAbilityContext, json: string): ArrayBuffer {
  const snapshot = parseArchive(json);
  const codec = new util.Base64Helper();
  let total = 0;
  for (const d of snapshot.docs) {
    if (isPhoto(d.uri)) {
      const data = bytes(ctx.filesDir + '/' + d.uri, MAX_FILE);
      total += data.byteLength;
      if (total > 34 * 1024 * 1024) {
        throw new Error('原图总量超过上限');
      }
      d.uri = 'embedded:' + codec.encodeToStringSync(new Uint8Array(data));
    } else {
      d.uri = 'text:';
    }
  }
  const raw = new util.TextEncoder().encodeInto(JSON.stringify(snapshot));
  if (raw.byteLength > MAX_ARCHIVE) {
    throw new Error('备份超过上限');
  }
  return raw.buffer as ArrayBuffer;
}

export async function exportArchive(ctx: common.UIAbilityContext, json: string): Promise<boolean> {
  const raw = pack(ctx, json);
  const opt = new picker.DocumentSaveOptions();
  opt.newFileNames = ['offlinelib-' + Date.now().toString() + '.json'];
  const dest = await new picker.DocumentViewPicker(ctx).save(opt);
  if (dest.length === 0) {
    return false;
  }
  writeBytes(dest[0], raw);
  return true;
}

export async function selectArchive(ctx: common.UIAbilityContext): Promise<DocStoreSnapshot | undefined> {
  const opt = new picker.DocumentSelectOptions();
  opt.maxSelectNumber = 1;
  opt.fileSuffixFilters = ['.json'];
  const files = await new picker.DocumentViewPicker(ctx).select(opt);
  if (files.length === 0) {
    return undefined;
  }
  return unpack(bytes(files[0], MAX_ARCHIVE));
}

function unpack(raw: ArrayBuffer): DocStoreSnapshot {
  const decoder = util.TextDecoder.create('utf-8', { fatal: true });
  const data = parseArchive(decoder.decodeToString(new Uint8Array(raw)));
  for (const d of data.docs) {
    if (d.uri !== 'text:' && !d.uri.startsWith('embedded:')) {
      throw new Error('备份附件格式无效');
    }
  }
  return data;
}

export function restorePhoto(ctx: common.UIAbilityContext, doc: DocItem): string {
  if (doc.uri === 'text:') {
    return 'note://restored';
  }
  const data = new util.Base64Helper().decodeSync(doc.uri.substring(9));
  return savePhoto(ctx, data.buffer as ArrayBuffer);
}

/** 只用内置图片和独立临时文件，验证备份往返，不读取用户库。 */
export async function verifyAttachments(ctx: common.UIAbilityContext): Promise<string> {
  const keys: string[] = [];
  const tmp = ctx.cacheDir + '/selfcheck_' + Date.now().toString() + '.json';
  try {
    const data = await ctx.resourceManager.getRawFileContent('ocr_sample.png');
    const key = savePhoto(ctx, data.buffer as ArrayBuffer);
    keys.push(key);
    const sample: DocItem = { id: 'qa', title: '归档测试', source: 'album', text: '入库',
      uri: key, addedAt: 1, category: '样例', tags: ['照片'], favorite: true };
    const snapshot: DocStoreSnapshot = { version: 1, docs: [sample] };
    writeBytes(tmp, pack(ctx, JSON.stringify(snapshot)));
    const restored = unpack(bytes(tmp, MAX_ARCHIVE)).docs[0];
    const copy = restorePhoto(ctx, restored);
    keys.push(copy);
    const restoredData = new Uint8Array(bytes(ctx.filesDir + '/' + copy, MAX_FILE));
    if (restoredData.length !== data.length || restored.title !== sample.title || !restored.favorite) {
      return '备份校验失败';
    }
    for (let i = 0; i < data.length; i++) {
      if (data[i] !== restoredData[i]) { return '图片内容不一致'; }
    }
    return '原图与备份校验通过';
  } catch (e) {
    return '备份读写失败';
  } finally {
    keys.forEach((key: string) => removePhoto(ctx, key));
    try { fs.unlinkSync(tmp); } catch (e) {}
  }
}
