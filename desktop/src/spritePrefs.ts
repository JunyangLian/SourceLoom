export const SPRITE_W = 196;
export const SPRITE_H = 210;
// 贴屏预览卡片：基准内容尺寸 + 四周留白（阴影用）。
export const PIN_BASE_W = 920;
export const PIN_BASE_H = 600;
export const PIN_PAD = 12;
export const SPRITE_POS_KEY = "shiyuan.sprite.pos";
export const SPRITE_VISIBLE_KEY = "shiyuan.sprite.visible";

export interface MonitorInfo {
  position: { x: number; y: number };
  size: { width: number; height: number };
  /** Windows 工作区（不含任务栏）；Tauri 较新版本提供。 */
  workArea?: {
    position: { x: number; y: number };
    size: { width: number; height: number };
  };
}

export interface Point {
  x: number;
  y: number;
}

function boundsOf(monitor: MonitorInfo) {
  return monitor.workArea ?? { position: monitor.position, size: monitor.size };
}

export function defaultPosition(monitor: MonitorInfo): Point {
  const bounds = boundsOf(monitor);
  return {
    x: bounds.position.x + bounds.size.width - SPRITE_W - 28,
    y: bounds.position.y + bounds.size.height - SPRITE_H - 72,
  };
}

export function presetPosition(
  monitor: MonitorInfo,
  preset: "right-bottom" | "left-bottom" | "right-top" | "left-top" | "center",
): Point {
  const bounds = boundsOf(monitor);
  const marginX = 28;
  const marginY = 72;
  const left = bounds.position.x + marginX;
  const top = bounds.position.y + marginY;
  const right = bounds.position.x + bounds.size.width - SPRITE_W - marginX;
  const bottom = bounds.position.y + bounds.size.height - SPRITE_H - marginY;
  if (preset === "left-bottom") return { x: left, y: bottom };
  if (preset === "right-top") return { x: right, y: top };
  if (preset === "left-top") return { x: left, y: top };
  if (preset === "center") {
    return {
      x: bounds.position.x + Math.round((bounds.size.width - SPRITE_W) / 2),
      y: bounds.position.y + Math.round((bounds.size.height - SPRITE_H) / 2),
    };
  }
  return { x: right, y: bottom };
}

export function isPointVisible(point: Point, monitors: MonitorInfo[]): boolean {
  return monitors.some((monitor) => {
    const bounds = boundsOf(monitor);
    return point.x + SPRITE_W > bounds.position.x + 8
      && point.x < bounds.position.x + bounds.size.width - 8
      && point.y + SPRITE_H > bounds.position.y + 8
      && point.y < bounds.position.y + bounds.size.height - 8;
  });
}

export function clampToMonitors(
  point: Point,
  monitors: MonitorInfo[],
): { point: Point; moved: boolean } {
  if (monitors.length === 0 || isPointVisible(point, monitors)) {
    return { point, moved: false };
  }
  return { point: defaultPosition(monitors[0]), moved: true };
}

/** 允许窗口向屏幕外伸出的像素：刚好让中间的仓鼠贴到屏幕边缘。 */
const EDGE_OVERHANG = 44;

/** 把窗口收进某块屏幕的工作区，拖动与恢复位置共用。 */
export function clampToBounds(
  point: Point,
  width: number,
  height: number,
  monitors: MonitorInfo[],
): Point {
  if (monitors.length === 0) return point;
  const centerX = point.x + width / 2;
  const centerY = point.y + height / 2;
  const monitor = monitors.find((item) => {
    const bounds = boundsOf(item);
    return centerX >= bounds.position.x
      && centerX < bounds.position.x + bounds.size.width
      && centerY >= bounds.position.y
      && centerY < bounds.position.y + bounds.size.height;
  }) ?? monitors[0];
  const bounds = boundsOf(monitor);
  const maxX = Math.max(
    bounds.position.x,
    bounds.position.x + bounds.size.width - width + EDGE_OVERHANG,
  );
  const maxY = Math.max(
    bounds.position.y,
    bounds.position.y + bounds.size.height - height + EDGE_OVERHANG,
  );
  return {
    x: Math.min(Math.max(point.x, bounds.position.x - EDGE_OVERHANG), maxX),
    y: Math.min(Math.max(point.y, bounds.position.y - EDGE_OVERHANG), maxY),
  };
}
