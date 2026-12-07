import { useCallback, useEffect, useRef, useState } from "react";
import type {
  PointerEvent as ReactPointerEvent,
  WheelEvent as ReactWheelEvent,
} from "react";
import { getCurrentWindow, LogicalSize } from "@tauri-apps/api/window";
import { isTauri } from "./tauri";
import { PIN_BASE_H, PIN_BASE_W } from "./spritePrefs";
import {
  DocumentPreviewContent,
  type PreviewTarget,
} from "./views/DocumentPreviewModal";

// 贴屏预览窗口：缩放时同步放大窗口，让内容像 Snipaste 一样贴住屏幕。
const MIN_ZOOM = 0.5;
const MAX_ZOOM = 2.4;
const ZOOM_STEP = 0.15;
/** 面板把新预览目标推给已存在的窗口（窗口复用，不重建 WebView）。 */
const PIN_TARGET_EVENT = "shiyuan:pin-target";

export default function PinApp() {
  const params = new URLSearchParams(window.location.search);
  const [target, setTarget] = useState<PreviewTarget>({
    name: params.get("name") || "预览",
    locationId: params.get("location_id") || "",
    path: params.get("path") || "",
    ext: (params.get("ext") || "").toLowerCase(),
  });
  const [hint, setHint] = useState<string | null>(params.get("hint"));
  const [zoom, setZoom] = useState(1);
  const zoomRef = useRef(1);
  const [menu, setMenu] = useState<{ x: number; y: number } | null>(null);

  useEffect(() => {
    document.body.classList.add("pin-window");
    return () => document.body.classList.remove("pin-window");
  }, []);

  // 窗口是复用的：面板点另一个文件时推新目标过来，这里换掉即可，
  // 不必销毁重建 WebView（那要重新拉进程并加载 248KB JS）。
  useEffect(() => {
    if (!isTauri()) return undefined;
    let alive = true;
    let unlisten: (() => void) | undefined;
    void import("@tauri-apps/api/event").then(({ listen }) =>
      listen<{
        name?: string;
        location_id?: string;
        path?: string;
        ext?: string;
        hint?: string;
      }>(PIN_TARGET_EVENT, (event) => {
        if (!alive) return;
        const next = event.payload;
        setTarget({
          name: next.name || "预览",
          locationId: next.location_id || "",
          path: next.path || "",
          ext: (next.ext || "").toLowerCase(),
        });
        setHint(next.hint ?? null);
        // 换文件时回到原始大小，避免上一个文件的缩放带过来。
        zoomRef.current = 1;
        setZoom(1);
        if (isTauri()) {
          void getCurrentWindow()
            .setSize(new LogicalSize(PIN_BASE_W, PIN_BASE_H))
            .catch(() => undefined);
        }
      }).then((dispose) => {
        if (alive) unlisten = dispose;
        else dispose();
      }),
    );
    return () => {
      alive = false;
      unlisten?.();
    };
  }, []);

  const applyZoom = useCallback(async (next: number) => {
    const value = Math.min(
      MAX_ZOOM,
      Math.max(MIN_ZOOM, Math.round(next * 100) / 100),
    );
    if (value === zoomRef.current) return;
    zoomRef.current = value;
    setZoom(value);
    if (!isTauri()) return;
    // 窗口尺寸 = 卡片尺寸 × zoom。卡片已贴满窗口四边（.pin-shell 无 padding、
    // .pin-card 无 border/box-shadow），不能再加 PIN_PAD，否则右侧和底部会多出
    // 一道透明带。
    await getCurrentWindow()
      .setSize(new LogicalSize(
        Math.round(PIN_BASE_W * value),
        Math.round(PIN_BASE_H * value),
      ))
      .catch(() => undefined);
  }, []);

  const zoomBy = (delta: number) => {
    void applyZoom(zoomRef.current + delta);
  };

  // 在可拖动区域滚动滚轮即可缩放；正文区仍保留滚动/选择。
  const handleWheel = (event: ReactWheelEvent<HTMLDivElement>) => {
    const target = event.target as HTMLElement;
    if (target.closest(".preview-pane-body")) return;
    if (event.deltaY === 0) return;
    zoomBy(event.deltaY < 0 ? ZOOM_STEP : -ZOOM_STEP);
  };

  const closePin = useCallback(async () => {
    if (!isTauri()) return;
    await getCurrentWindow().close().catch(() => undefined);
  }, []);

  // 卡片上除滚动区域和按钮外都能按住拖动，和 Snipaste 的贴图手感一致。
  const startDrag = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.button !== 0 || !isTauri()) return;
    const target = event.target as HTMLElement;
    if (target.closest("button, a, input, textarea, iframe, .preview-pane-body")) {
      return;
    }
    void getCurrentWindow().startDragging().catch(() => undefined);
  };

  const menuLeft = menu ? Math.max(6, Math.min(menu.x, window.innerWidth - 158)) : 0;
  const menuTop = menu ? Math.max(6, Math.min(menu.y, window.innerHeight - 178)) : 0;

  return (
    <div
      className="pin-shell"
      onContextMenu={(event) => {
        event.preventDefault();
        setMenu({ x: event.clientX, y: event.clientY });
      }}
    >
      <div
        className="pin-card"
        style={{ width: PIN_BASE_W, height: PIN_BASE_H, zoom }}
        onPointerDown={startDrag}
        onWheel={handleWheel}
      >
        <header className="pin-head">
          <div className="pin-title">
            <strong title={target.path}>{target.name}</strong>
            <span>拖动可移动 · 滚轮缩放 · 右键更多</span>
          </div>
          <button
            className="pin-close"
            onClick={() => void closePin()}
            aria-label="关闭预览"
            title="关闭预览"
          >
            ×
          </button>
        </header>
        <DocumentPreviewContent target={target} extractedHint={hint} />
      </div>

      {menu && (
        <>
          <div className="pin-menu-backdrop" onPointerDown={() => setMenu(null)} />
          <div className="pin-menu" style={{ left: menuLeft, top: menuTop }}>
            <button
              onClick={() => {
                setMenu(null);
                zoomBy(ZOOM_STEP);
              }}
            >
              放大
            </button>
            <button
              onClick={() => {
                setMenu(null);
                zoomBy(-ZOOM_STEP);
              }}
            >
              缩小
            </button>
            <button
              onClick={() => {
                setMenu(null);
                void applyZoom(1);
              }}
            >
              恢复原始大小
            </button>
            <button
              className="danger"
              onClick={() => {
                setMenu(null);
                void closePin();
              }}
            >
              关闭预览
            </button>
          </div>
        </>
      )}
    </div>
  );
}
