export type LifePlateBounds = {
  width: number;
  height: number;
  left: number;
  top: number;
  right: number;
  bottom: number;
};

export type LifeFrameFocus = {x: number; y: number};

const between = (value: number, low: number, high: number) => Math.min(high, Math.max(low, value));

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
