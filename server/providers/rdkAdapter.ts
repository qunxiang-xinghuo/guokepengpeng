import { config } from '../config.ts';
import { inspectImageBuffer } from '../utils/imageValidation.ts';
import type { ImageGenerateInput, ImageGenerateResult, ImageProvider } from './imageProvider.ts';
import type { OutputJobInput, OutputJobResult, OutputProvider } from './outputProvider.ts';

/**
 * 板端（RDK S100）适配器。
 *
 * 板端跑的是果壳碰碰的「本地仓库 + 分析器」，不是生图机：
 *   - 生图在云端（GPT Image / Nano Banana），板子上没有扩散模型；
 *   - 板子真正的能力是：收下云端全部对话 → 实时做 12 维分析 → 回传云端，
 *     以及本地推理（DeepSeek-R1-Distill-Qwen-1.5B）。
 *
 * 所以这里提供两个真实可用的调用：
 *   1. RdkAnalysisProvider  —— 云端按需向板子要一份分析包（POST /v1/analyze）。
 *   2. RdkImageProvider     —— 按约定的 POST /v1/generate 调用板端；
 *      S100 没有生图模型，板端会明确回 501 BOARD_CAPABILITY_MISSING，
 *      这里原样抛出，不做静默回退，避免「看起来成功其实没生图」。
 *
 * 环境变量：
 *   RDK_ANALYSIS_ENDPOINT  板端地址，如 http://192.168.127.10:8080
 *   RDK_IMAGE_ENDPOINT     同上；板端无生图能力时留空即可
 *   RDK_BOARD_TOKEN        板端令牌（与 BOARD_SYNC_TOKEN 对应，可留空）
 */

function boardEndpoint(path: string): string {
  const base = (config.rdkAnalysisEndpoint || config.boardImageEndpoint || '').replace(/\/+$/, '');
  if (!base) {
    throw Object.assign(
      new Error('未配置板端地址（请设置 RDK_ANALYSIS_ENDPOINT，例如 http://192.168.127.10:8080）'),
      { code: 'PROVIDER_NOT_CONFIGURED' }
    );
  }
  return base + path;
}

async function boardFetch(
  path: string,
  body: unknown,
  signal: AbortSignal,
  timeoutMs: number,
): Promise<{ status: number; payload: any }> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  const onAbort = () => controller.abort();
  signal.addEventListener('abort', onAbort, { once: true });
  try {
    const response = await fetch(boardEndpoint(path), {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...(config.boardSyncToken ? { 'X-Board-Token': config.boardSyncToken } : {}),
      },
      body: JSON.stringify(body),
      signal: controller.signal,
    });
    const text = await response.text();
    let payload: any = {};
    try {
      payload = text ? JSON.parse(text) : {};
    } catch {
      payload = { detail: text.slice(0, 200) };
    }
    return { status: response.status, payload };
  } finally {
    clearTimeout(timer);
    signal.removeEventListener('abort', onAbort);
  }
}

export interface BoardAnalysisRequest {
  dollId: string;
  sessionId?: string;
  deviceId?: string;
}

export interface BoardAnalysisResult {
  dollId: string;
  version: number;
  stage: string;
  analyses: Record<string, unknown>;
  aboutUser?: string;
  aboutLines?: string[];
  nextMoves?: string[];
  sourceEvents?: number;
}

/** 云端按需向板子索取一份分析包。 */
export class RdkAnalysisProvider {
  readonly mode = 'rdk' as const;

  async analyze(request: BoardAnalysisRequest, signal: AbortSignal): Promise<BoardAnalysisResult> {
    const { status, payload } = await boardFetch(
      '/v1/analyze',
      {
        dollId: request.dollId,
        sessionId: request.sessionId,
        deviceId: request.deviceId || config.rdkDeviceId,
      },
      signal,
      60000,
    );
    if (status === 404) {
      throw Object.assign(new Error('板端没有这只娃娃的记录'), { code: 'NOT_FOUND' });
    }
    if (status === 501) {
      throw Object.assign(
        new Error(payload?.detail || '板端未提供分析服务'),
        { code: 'PROVIDER_NOT_CONFIGURED' },
      );
    }
    if (!status || status >= 400) {
      throw Object.assign(
        new Error(payload?.detail || `板端分析返回 HTTP ${status}`),
        { code: 'PROVIDER_ERROR' },
      );
    }
    const data = payload?.data ?? payload;
    return {
      dollId: String(data.dollId ?? request.dollId),
      version: Number(data.version ?? 0),
      stage: String(data.stage ?? 'rules'),
      analyses: data.analyses ?? {},
      aboutUser: data.about_user,
      aboutLines: data.about_lines,
      nextMoves: data.next_moves,
      sourceEvents: Number(data.source_events ?? 0),
    };
  }
}

/**
 * 板端生图执行器。S100 上没有扩散模型，板端会明确返回 501。
 * 保留完整契约是为了以后接入带生图能力的板子时不用改业务代码。
 */
export class RdkImageProvider implements ImageProvider {
  readonly mode = 'rdk' as const;

  async generate(input: ImageGenerateInput, signal: AbortSignal): Promise<ImageGenerateResult> {
    const { status, payload } = await boardFetch(
      '/v1/generate',
      {
        cardId: input.cardId,
        versionId: input.versionId,
        personaId: input.personaId,
        personaName: input.personaName,
        personaMbti: input.personaMbti,
        userNickname: input.userNickname,
        materials: input.selectedMaterials.map((m) => ({
          id: m.id,
          label: m.label,
          material: m.material,
          visualHint: m.visualHint,
        })),
        photoBase64: input.photoBuffer.toString('base64'),
        photoMime: input.photoMime,
      },
      signal,
      config.imageTimeoutMs,
    );
    if (status === 501) {
      throw Object.assign(
        new Error(payload?.detail || '板端（S100）没有生图模型，生图请使用 cloud 或 mock'),
        { code: 'PROVIDER_NOT_CONFIGURED' },
      );
    }
    if (!status || status >= 400) {
      throw Object.assign(
        new Error(payload?.detail || `板端生图返回 HTTP ${status}`),
        { code: 'PROVIDER_ERROR' },
      );
    }
    const data = payload?.data ?? payload;
    const base64 = String(data.imageBase64 || '');
    if (!base64) {
      throw Object.assign(new Error('板端生图没有返回图片'), { code: 'PROVIDER_ERROR' });
    }
    const bytes = Buffer.from(base64, 'base64');
    const image = inspectImageBuffer(bytes);
    if (!image) {
      throw Object.assign(new Error('板端返回的图片无法解析'), { code: 'PROVIDER_ERROR' });
    }
    return {
      resultKind: 'generated',
      image: { bytes, ext: image.ext, mimeType: image.mimeType },
      provider: 'rdk',
      providerRequestId: data.providerRequestId ?? null,
      suggestedName: data.suggestedName ?? `${input.personaName.slice(0, 2)}小果`,
      keywords: Array.isArray(data.keywords) ? data.keywords : [input.personaMbti],
    };
  }
}

/**
 * 机械臂 / 实体打印机出图适配器接口预留（本版不实现运动控制与实体出图）
 *
 * 后续接入方式：
 * 1. 接收已锁定的 cardVersionId 与持久化的 resultUrl。
 * 2. 在此适配器内部完成位图到 SVG/G-Code 路径转换，并下发机械臂或热敏/喷墨打印机。
 * 3. 实体完成后返回 physicalExecuted: true 与 mode: 'arm' | 'printer'。
 */
export class ArmOutputProvider implements OutputProvider {
  readonly mode = 'arm' as const;

  async execute(_input: OutputJobInput): Promise<OutputJobResult> {
    throw Object.assign(
      new Error('机械臂实体出图执行器尚未接入（本版固定为 mock 模拟出图）'),
      { code: 'PROVIDER_NOT_CONFIGURED' }
    );
  }
}
