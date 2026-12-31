import {Easing, interpolate} from 'remotion';

export type LifePlateBounds = {
  width: number;
  height: number;
  left: number;
  top: number;
  right: number;
  bottom: number;
};

export type LifeFrameFocus = {x: number; y: number};

export type LifeMotionKind = 'push' | 'hold' | 'cut' | 'state' | 'punch' | 'whip' | 'impact' | 'establishing';

export type LifeVirtualPhase = 'establishing' | 'push' | 'punch' | 'wide' | 'medium' | 'detail' | 'close';

export type LifeCamera = {
  scale: number;
  panX: number;
  panY: number;
  blurPx: number;
  flash: number;
};

const between = (value: number, low: number, high: number) => Math.min(high, Math.max(low, value));
const clamp01 = (value: number) => between(value, 0, 1);
const easeInOutSin = (t: number) => -(Math.cos(Math.PI * clamp01(t)) - 1) / 2;
const easeOutCubic = (t: number) => 1 - (1 - clamp01(t)) ** 3;
const zoomEase = Easing.inOut(Easing.sin);
const zoomClamp = {extrapolateLeft: 'clamp' as const, extrapolateRight: 'clamp' as const};

export const LIFE_PUNCH_MIN_SEC = 0.25;
export const LIFE_PUNCH_MAX_SEC = 0.45;
export const LIFE_PUNCH_SCALE_MIN = 1.15;
export const LIFE_PUNCH_SCALE_MAX = 1.22;
export const LIFE_HOOK_SECONDS = 1.5;
export const LIFE_IMAGE_FILTER = 'saturate(1.07) contrast(1.05)';
const LIFE_ZOOM_MIN = 1;
const LIFE_ZOOM_MAX = 1.36;

export const lifeFocusCoordinate = (value: number | undefined, fallback: number) =>
  typeof value === 'number' && Number.isFinite(value) ? between(value, 0, 1) : fallback;

export const plateAspect = (plate: LifePlateBounds) =>
  (plate.right - plate.left) / (plate.bottom - plate.top);

export function lifePlatePlacement(plate: LifePlateBounds, viewport: {width: number; height: number}, focus: LifeFrameFocus, fit: 'cover' | 'contain') {
  const contentWidth = plate.right - plate.left;
  const contentHeight = plate.bottom - plate.top;
  const ratioX = viewport.width / contentWidth;
  const ratioY = viewport.height / contentHeight;
  const scale = fit === 'cover' ? Math.max(ratioX, ratioY) : Math.min(ratioX, ratioY);
  const contentDisplayWidth = contentWidth * scale;
  const contentDisplayHeight = contentHeight * scale;
  const width = Math.min(viewport.width, contentDisplayWidth);
  const height = Math.min(viewport.height, contentDisplayHeight);
  const cropX = between((focus.x * plate.width - plate.left) * scale - width / 2, 0, contentDisplayWidth - width);
  const cropY = between((focus.y * plate.height - plate.top) * scale - height / 2, 0, contentDisplayHeight - height);
  return {
    clip: {left: (viewport.width - width) / 2, top: (viewport.height - height) / 2, width, height},
    image: {left: -plate.left * scale - cropX, top: -plate.top * scale - cropY,
      width: plate.width * scale, height: plate.height * scale},
  };
}

export function lifeMotion(life?: {motion?: string; shot_kind?: string}): LifeMotionKind {
  const motion = life?.motion;
  if (motion === 'push' || motion === 'hold' || motion === 'cut' || motion === 'state'
    || motion === 'punch' || motion === 'whip' || motion === 'impact' || motion === 'establishing') return motion;
  if (life?.shot_kind === 'diagram') return 'cut';
  if (life?.shot_kind === 'archive') return 'hold';
  return 'push';
}

type LifePhaseFamily = 'establishing' | 'push' | 'punch';

function phaseFamily(raw?: string | number): LifePhaseFamily | undefined {
  if (raw === 0 || raw === '0' || raw === 'establishing' || raw === 'wide') return 'establishing';
  if (raw === 1 || raw === '1' || raw === 'push' || raw === 'medium') return 'push';
  if (raw === 2 || raw === '2' || raw === 'punch' || raw === 'detail' || raw === 'close') return 'punch';
  return undefined;
}

export function lifeVirtualPhase(raw?: string | number): LifeVirtualPhase | undefined {
  return phaseFamily(raw);
}

export function lifeLetterboxKind(shotKind?: string) {
  return shotKind === 'archive' || shotKind === 'diagram' || shotKind === 'simulation';
}

export function virtualPhaseZoom(phase?: string | number, virtualZoom?: number) {
  if (typeof virtualZoom === 'number' && Number.isFinite(virtualZoom)) return between(virtualZoom, LIFE_ZOOM_MIN, LIFE_ZOOM_MAX);
  const family = phaseFamily(phase);
  if (family === 'establishing') return 1.02;
  if (family === 'push') return 1.11;
  if (family === 'punch') return 1.2;
  return 1;
}

export function virtualCameraFocus(focus: LifeFrameFocus, phase?: string | number): LifeFrameFocus {
  const family = phaseFamily(phase);
  const cx = 0.5;
  const cy = 0.46;
  if (family === 'establishing') {
    return {x: focus.x * 0.52 + cx * 0.48, y: focus.y * 0.52 + cy * 0.48};
  }
  if (family === 'punch') {
    return {
      x: between(focus.x * 1.16 - cx * 0.16, 0.08, 0.92),
      y: between(focus.y * 1.12 - cy * 0.12, 0.08, 0.92),
    };
  }
  return {x: between(focus.x, 0.08, 0.92), y: between(focus.y, 0.08, 0.92)};
}

export function lifeUsesAuthoredFocus(life?: {virtual_camera?: boolean; zoom_from?: number; zoom_to?: number}) {
  return Boolean(life?.virtual_camera)
    || typeof life?.zoom_from === 'number'
    || typeof life?.zoom_to === 'number';
}

export function lifeShotFocus(focus: LifeFrameFocus, phase?: string | number, authored = false): LifeFrameFocus {
  if (authored) return {x: between(focus.x, 0, 1), y: between(focus.y, 0, 1)};
  return virtualCameraFocus(focus, phase);
}

export function lifeZoomValue(value: number | undefined) {
  if (typeof value !== 'number' || !Number.isFinite(value)) return undefined;
  return between(value, LIFE_ZOOM_MIN, LIFE_ZOOM_MAX);
}

const phaseZoom = {
  establishing: {from: 1, to: 1.06},
  push: {from: 1.06, to: 1.16},
  punch: {from: 1.14, to: 1.24},
} as const;

export function lifeZoomRange(input: {
  motion: LifeMotionKind;
  phase?: string | number;
  zoomFrom?: number;
  zoomTo?: number;
  virtualCamera?: boolean;
}): {from: number; to: number} | undefined {
  const from = lifeZoomValue(input.zoomFrom);
  const to = lifeZoomValue(input.zoomTo);
  if (from !== undefined || to !== undefined) return {from: from ?? to!, to: to ?? from!};
  const family = phaseFamily(input.phase);
  if (input.virtualCamera && family) return phaseZoom[family];
  if (input.motion === 'establishing') return phaseZoom.establishing;
  if (family === 'establishing' && input.motion !== 'punch' && input.motion !== 'whip' && input.motion !== 'impact') {
    return phaseZoom.establishing;
  }
  return undefined;
}

export function lifeZoomEndFrame(frameSpan: number, fps: number, motion: LifeMotionKind, phase?: string | number) {
  const span = Math.max(1, frameSpan);
  if (motion === 'establishing' || phaseFamily(phase) === 'establishing') {
    return Math.min(span, Math.max(1, Math.round(fps) - 1));
  }
  return span;
}

export function lifeEasedZoom(from: number, to: number, frame: number, endFrame: number) {
  return interpolate(frame, [0, Math.max(1, endFrame)], [from, to], {easing: zoomEase, ...zoomClamp});
}

export function punchWindowFrames(duration: number, fps: number) {
  const minFrames = Math.max(2, Math.ceil(LIFE_PUNCH_MIN_SEC * fps - 1e-9));
  const maxFrames = Math.max(minFrames, Math.floor(LIFE_PUNCH_MAX_SEC * fps + 1e-9));
  const wanted = Math.round(between(duration / Math.max(1, fps) * 0.22, LIFE_PUNCH_MIN_SEC, LIFE_PUNCH_MAX_SEC) * fps);
  return between(wanted, minFrames, maxFrames);
}

function punchTarget(phase?: string | number) {
  const family = phaseFamily(phase);
  if (family === 'establishing') return LIFE_PUNCH_SCALE_MIN;
  if (family === 'punch') return LIFE_PUNCH_SCALE_MAX;
  return 1.18;
}

function directedFlavor(input: {
  motion: LifeMotionKind;
  frame: number;
  fps: number;
  span: number;
  scale: number;
  lead: number;
  width: number;
  height: number;
  index: number;
  actionFrame: number;
  focusX?: number;
  focusY?: number;
}): Pick<LifeCamera, 'panX' | 'panY' | 'blurPx' | 'flash'> {
  if (input.motion === 'whip') {
    const whipFrames = Math.max(3, Math.round(input.fps * 0.28));
    const t = easeOutCubic(input.frame / whipFrames);
    const dir = input.index % 2 === 0 ? 1 : -1;
    return {
      panX: dir * input.width * 0.12 * (1 - t),
      panY: 0,
      blurPx: 7 * (1 - t),
      flash: 0,
    };
  }
  if (input.motion === 'impact') {
    const local = input.frame - input.lead - input.actionFrame;
    if (local >= 0 && local <= 2) {
      const fall = 1 - local / 3;
      return {
        panX: (local % 2 === 0 ? 1 : -1) * input.width * 0.007 * fall,
        panY: (local === 1 ? -1 : 1) * input.height * 0.004 * fall,
        blurPx: 0,
        flash: 0.24 * fall,
      };
    }
    return {panX: 0, panY: 0, blurPx: 0, flash: 0};
  }
  if (input.motion === 'establishing' || input.motion === 'push' || input.motion === 'punch') {
    const fx = clamp01(input.focusX ?? 0.5);
    const fy = clamp01(input.focusY ?? 0.46);
    const maxPanX = Math.max(0, (input.scale - 1) * Math.min(fx, 1 - fx) * input.width * 0.8);
    const maxPanY = Math.max(0, (input.scale - 1) * Math.min(fy, 1 - fy) * input.height * 0.8);
    const progress = clamp01(input.frame / Math.max(1, input.span));
    const eased = easeInOutSin(progress);
    const dir = input.index % 2 === 0 ? 1 : -1;
    const vdir = input.index % 3 === 0 ? -1 : 1;
    const rawX =
      dir * (-0.45 + 0.9 * eased) * maxPanX +
      Math.sin(input.frame / (input.fps * 1.8) + input.index * 1.7) * maxPanX * 0.16;
    const rawY =
      vdir * (0.38 - 0.76 * eased) * maxPanY +
      Math.cos(input.frame / (input.fps * 2.2) + input.index * 1.3) * maxPanY * 0.16;
    return {
      panX: between(rawX, -maxPanX, maxPanX),
      panY: between(rawY, -maxPanY, maxPanY),
      blurPx: 0,
      flash: 0,
    };
  }
  return {panX: 0, panY: 0, blurPx: 0, flash: 0};
}

export function lifeCamera(input: {
  motion: LifeMotionKind;
  frame: number;
  fps: number;
  duration: number;
  lead: number;
  width: number;
  height: number;
  index: number;
  phase?: string | number;
  framing?: 'wide' | 'medium' | 'close';
  actionFrame: number;
  portrait: boolean;
  virtualZoom?: number;
  zoomFrom?: number;
  zoomTo?: number;
  virtualCamera?: boolean;
  focusX?: number;
  focusY?: number;
}): LifeCamera {
  const {
    motion, frame, fps, duration, lead, width, height, index, phase, framing, actionFrame, portrait,
    virtualZoom, zoomFrom, zoomTo, virtualCamera, focusX, focusY,
  } = input;
  const span = Math.max(1, duration + Math.max(0, lead) - 1);
  const directed = lifeZoomRange({motion, phase, zoomFrom, zoomTo, virtualCamera});
  if (directed) {
    const scale = lifeEasedZoom(directed.from, directed.to, frame, lifeZoomEndFrame(span, fps, motion, phase));
    return {scale, ...directedFlavor({motion, frame, fps, span, scale, lead, width, height, index, actionFrame, focusX, focusY})};
  }
  const p = easeInOutSin(frame / span);
  const base = virtualPhaseZoom(phase, virtualZoom);
  let scale = base;
  let panX = 0;
  let panY = 0;
  let blurPx = 0;
  let flash = 0;
  let shakeX = 0;
  let shakeY = 0;

  if (motion === 'push') {
    const zoomIn = index % 2 === 0;
    let from = portrait ? 1.02 : 1.03;
    let to = portrait
      ? (framing === 'close' ? 1.055 : framing === 'wide' ? 1.10 : 1.08)
      : 1.10;
    from *= base;
    to *= base;
    if (!zoomIn) {
      const swap = from;
      from = to;
      to = swap;
    }
    scale = from + (to - from) * p;
    const drift = zoomIn ? 1 : -1;
    panX = drift * (-width * 0.004 + width * 0.008 * p) + Math.sin(frame / (fps * 4.5) + index) * width * 0.0012;
    panY = (zoomIn ? 1 : -1) * (height * 0.003 - height * 0.006 * p) + Math.cos(frame / (fps * 5.2) + index) * height * 0.001;
  } else if (motion === 'hold') {
    scale = base * 1.01;
    panX = Math.sin(frame / (fps * 8) + index) * width * 0.0008;
    panY = Math.cos(frame / (fps * 9.5) + index) * height * 0.0005;
  } else if (motion === 'cut' || motion === 'state') {
    scale = base;
  } else if (motion === 'punch') {
    const punchFrames = punchWindowFrames(duration, fps);
    const t = easeOutCubic(frame / punchFrames);
    const target = punchTarget(phase);
    const start = Math.min(base, target - 0.12);
    scale = start + (target - start) * t;
  } else if (motion === 'whip') {
    const whipFrames = Math.max(3, Math.round(fps * 0.28));
    const t = easeOutCubic(frame / whipFrames);
    const dir = index % 2 === 0 ? 1 : -1;
    panX = dir * width * 0.12 * (1 - t);
    scale = base * (1.04 - 0.02 * t);
    blurPx = 7 * (1 - t);
  } else if (motion === 'impact') {
    scale = base * 1.02;
    const local = frame - lead - actionFrame;
    if (local >= 0 && local <= 2) {
      const fall = 1 - local / 3;
      shakeX = (local % 2 === 0 ? 1 : -1) * width * 0.007 * fall;
      shakeY = (local === 1 ? -1 : 1) * height * 0.004 * fall;
      flash = 0.24 * fall;
    }
  }

  return {scale, panX: panX + shakeX, panY: panY + shakeY, blurPx, flash};
}

export function lifePlateStyle(
  camera: Pick<LifeCamera, 'scale' | 'panX' | 'panY' | 'blurPx'>,
  focus: LifeFrameFocus,
) {
  const filter = camera.blurPx > 0.2 ? `${LIFE_IMAGE_FILTER} blur(${camera.blurPx}px)` : LIFE_IMAGE_FILTER;
  return {
    transform: `translate(${camera.panX}px, ${camera.panY}px) scale(${camera.scale})`,
    transformOrigin: `${focus.x * 100}% ${focus.y * 100}%`,
    filter,
  };
}

export function lifePreserveStyle(
  camera: Pick<LifeCamera, 'scale' | 'panX' | 'panY' | 'blurPx'>,
  focus: LifeFrameFocus,
) {
  return lifePlateStyle(camera, focus);
}

export function lifeStatePulse(localFrame: number, fps: number): {scale: number; glow: number} {
  const windowFrames = Math.max(4, Math.round(fps * 0.28));
  if (localFrame < 0 || localFrame >= windowFrames) {
    return {scale: 1, glow: 0};
  }
  const t = localFrame / windowFrames;
  return {
    scale: 1 + 0.028 * Math.sin(Math.PI * t) * (1 - t * 0.4),
    glow: 0.18 * (1 - easeOutCubic(t)),
  };
}

export function lifeHookProgress(frame: number, fps: number) {
  const end = Math.max(1, Math.round(fps * LIFE_HOOK_SECONDS));
  if (frame < 0 || frame > end) return {visible: false, scale: 1, opacity: 0};
  const punchFrames = Math.max(4, Math.round(fps * 0.16));
  const enter = easeOutCubic(frame / punchFrames);
  const fadeStart = end - Math.max(3, Math.round(fps * 0.22));
  const opacity = frame >= fadeStart ? 1 - (frame - fadeStart) / Math.max(1, end - fadeStart) : 1;
  return {visible: true, scale: 1.16 - 0.16 * enter, opacity};
}

export type LifeHookLayout = {
  top: number;
  side: number;
  maxHeight: number;
  fontSize: number;
  maxLines: number;
};

/** Visual width units: CJK characters take ~1.7x an average Latin character. */
export function lifeTextUnits(text: string): number {
  let units = 0;
  for (const ch of text.trim()) {
    units += /[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af\uff00-\uffef]/.test(ch) ? 1.7 : 1;
  }
  return units;
}

/**
 * Keep portrait hooks in the upper safe band (below platform search bar ~8.5%
 * and above the protagonist's head/face zone) and scale font size so 12-word
 * English or 14-char CJK hooks never truncate with an ellipsis.
 */
export function lifeHookLayout(text: string, width: number, height: number): LifeHookLayout {
  const vertical = height > width;
  const units = lifeTextUnits(text);
  if (vertical) {
    const ratio = units > 44 ? 0.043 : units > 30 ? 0.049 : units > 18 ? 0.056 : 0.064;
    const fontSize = Math.max(26, Math.round(Math.min(width * ratio, height * 0.042)));
    return {
      top: Math.round(height * 0.098),
      side: Math.round(width * 0.07),
      maxHeight: Math.round(height * 0.15),
      fontSize,
      maxLines: 3,
    };
  }
  const ratio = units > 44 ? 0.042 : units > 28 ? 0.048 : 0.054;
  const fontSize = Math.max(28, Math.round(Math.min(height * ratio, width * 0.055)));
  return {
    top: Math.round(height * 0.08),
    side: Math.round(width * 0.1),
    maxHeight: Math.round(height * 0.2),
    fontSize,
    maxLines: 2,
  };
}
