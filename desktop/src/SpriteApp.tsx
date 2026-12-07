import { useCallback, useEffect, useRef, useState } from "react";
import type { PointerEvent as ReactPointerEvent } from "react";
import type { Window } from "@tauri-apps/api/window";
import { api, formatSize, formatTime } from "./api";
import type { SpriteRecentItem } from "./api";
import { isTauri } from "./tauri";
import {
  PIN_BASE_H,
  PIN_BASE_W,
  PIN_PAD,
  SPRITE_H,
  SPRITE_W,
  clampToBounds,
  defaultPosition,
  type MonitorInfo,
} from "./spritePrefs";

type Phase = "idle" | "dragging" | "collecting" | "ready" | "error";

const PANEL_W = 332;
const PANEL_H = 486;
// 贴屏窗口每个都是独立 WebView，限制同时保留的数量，避免无限堆叠。
const PIN_LIMIT = 8;

const STATUS_LABEL: Record<string, string> = {
  pending: "待入库",
  processing: "处理中",
  searchable: "已入库 · 可搜索",
  failed: "识别失败",
};

// 面板开关与收起锚点存到 sessionStorage：开发热更新重挂载后能原样恢复，
// 避免出现“窗口很大但面板没了”或位置突然变化。
const UI_STATE_KEY = "shiyuan.sprite.ui";

function readUiState(): {
  open: boolean;
  anchor: { x: number; y: number } | null;
} {
  try {
    const raw = sessionStorage.getItem(UI_STATE_KEY);
    if (!raw) return { open: false, anchor: null };
    const data = JSON.parse(raw) as { open?: boolean; x?: number; y?: number };
    const anchor = typeof data.x === "number" && typeof data.y === "number"
      ? { x: data.x, y: data.y }
      : null;
    return { open: !!data.open, anchor };
  } catch {
    return { open: false, anchor: null };
  }
}

function saveUiState(open: boolean, anchor: { x: number; y: number } | null) {
  try {
    sessionStorage.setItem(UI_STATE_KEY, JSON.stringify({
      open,
      x: anchor?.x ?? null,
      y: anchor?.y ?? null,
    }));
  } catch {
    /* 存储失败不影响功能 */
  }
}

export default function SpriteApp() {
  const [phase, setPhase] = useState<Phase>("idle");
  const [message, setMessage] = useState("");
  const [recent, setRecent] = useState<SpriteRecentItem[]>([]);
  const [open, setOpen] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const [walking, setWalking] = useState(false);
  const [flash, setFlash] = useState("");
  const flashTimerRef = useRef<number | undefined>(undefined);
  const pinGuardRef = useRef<number | undefined>(undefined);
  const [inbox, setInbox] = useState("");
  const panelRef = useRef(false);
  const phaseRef = useRef<Phase>("idle");
  const winRef = useRef<Window | null>(null);
  const anchorRef = useRef<{ x: number; y: number } | null>(null);
  const lastDragMovedRef = useRef(false);
  const suppressMoveRef = useRef(false);
  const dragRef = useRef<{
    startX: number;
    startY: number;
    winX: number;
    winY: number;
    winW: number;
    winH: number;
    scale: number;
    monitors: MonitorInfo[];
    moved: boolean;
    ready: boolean;
  } | null>(null);

  panelRef.current = open;
  phaseRef.current = phase;

  const refreshRecent = useCallback(async () => {
    try {
      const data = await api.spriteRecent(12);
      setRecent(data.items);
      setInbox(data.inbox);
      return data.items;
    } catch {
      return [] as SpriteRecentItem[];
    }
  }, []);

  // 按钮类操作给一个短暂的状态提示，避免“点了没反应”的错觉。
  const showFlash = useCallback((text: string) => {
    setFlash(text);
    if (flashTimerRef.current) window.clearTimeout(flashTimerRef.current);
    flashTimerRef.current = window.setTimeout(() => setFlash(""), 2600);
  }, []);

  useEffect(() => () => {
    if (flashTimerRef.current) window.clearTimeout(flashTimerRef.current);
    if (pinGuardRef.current) window.clearTimeout(pinGuardRef.current);
  }, []);

  const manualRefresh = async () => {
    try {
      const data = await api.spriteRecent(12);
      setRecent(data.items);
      setInbox(data.inbox);
      showFlash(
        data.items.length
          ? `已刷新，最近 3 天 ${data.items.length} 个文件`
          : "已刷新，最近 3 天还没有收集文件",
      );
    } catch (err) {
      showFlash(err instanceof Error ? err.message : "刷新失败，请稍后再试");
    }
  };

  const handleDrop = useCallback(async (paths: string[]) => {
    if (!paths.length) return;
    setPhase("collecting");
    setMessage("已收下，正在保存到收件箱…");
    try {
      const result = await api.spriteCollect(paths);
      const failed = result.items.filter((item) => item.status === "failed");
      await refreshRecent();
      if (failed.length === result.items.length) {
        setPhase("error");
        setMessage(failed[0]?.message || "收集失败");
        return;
      }
      setPhase("ready");
      setMessage("已收下，可在收件箱查看");
    } catch (err) {
      setPhase("error");
      setMessage(err instanceof Error ? err.message : String(err));
    }
  }, [refreshRecent]);

  useEffect(() => {
    document.body.classList.add("sprite-window");
    const cleanups: (() => void)[] = [];
    let disposed = false;
    // React StrictMode 会重复挂载 effect；异步注册的监听必须在已卸载时立即释放，
    // 否则一次拖放会被两个监听器各收集一次。
    const addCleanup = (fn: () => void) => {
      if (disposed) fn();
      else cleanups.push(fn);
    };
    if (!isTauri()) {
      void refreshRecent();
      return () => {
        disposed = true;
        document.body.classList.remove("sprite-window");
      };
    }
    const setup = async () => {
      const { getCurrentWindow, PhysicalPosition, LogicalSize, currentMonitor,
        availableMonitors } = await import("@tauri-apps/api/window");
      const { getCurrentWebview } = await import("@tauri-apps/api/webview");
      if (disposed) return;
      const win = getCurrentWindow();
      const webview = getCurrentWebview();
      winRef.current = win;

      // 管理页可能把小精灵设为隐藏；重启后保持隐藏，直到用户在页面里重新显示。
      let shared = { x: null as number | null, y: null as number | null, visible: true };
      try {
        shared = await api.spriteWindow();
      } catch {
        /* 核心未就绪时按默认显示 */
      }
      if (!shared.visible) {
        await win.hide();
      }

      // 先按上次的界面状态恢复：面板开着就按收缩位置重新展开，关着就恢复仓鼠大小。
      const uiState = readUiState();
      const lastAnchor = uiState.anchor
        ?? (typeof shared.x === "number" && typeof shared.y === "number"
          ? { x: shared.x, y: shared.y }
          : null);
      if (!uiState.open) {
        // 默认停在右下角；用户拖动或管理页设置后记住位置。
        try {
          const scale = await win.scaleFactor();
          const size = await win.outerSize();
          if (Math.abs(size.width - Math.round(SPRITE_W * scale)) > 2
              || Math.abs(size.height - Math.round(SPRITE_H * scale)) > 2) {
            suppressMoveRef.current = true;
            await win.setSize(new LogicalSize(SPRITE_W, SPRITE_H));
            window.setTimeout(() => {
              suppressMoveRef.current = false;
            }, 350);
          }
          const monitors = (await availableMonitors()) as MonitorInfo[];
          let target: { x: number; y: number } | null = lastAnchor;
          if (!target) {
            const monitor = await currentMonitor();
            if (monitor) target = defaultPosition(monitor as MonitorInfo);
          }
          if (target) {
            const currentSize = await win.outerSize();
            const point = clampToBounds(
              target, currentSize.width, currentSize.height, monitors,
            );
            await win.setPosition(new PhysicalPosition(point.x, point.y));
            await api.saveSpriteWindow(point).catch(() => undefined);
          }
        } catch {
          /* 位置失败不影响功能 */
        }
      }
      if (uiState.open) {
        const anchor = lastAnchor ?? await win.outerPosition();
        anchorRef.current = anchor;
        setOpen(true);
        await resize(true, anchor);
        void refreshRecent();
      }
      const moved = await win.onMoved(({ payload }) => {
        // 展开/收起面板会主动改位置；这类移动不写回“小精灵位置”。
        if (suppressMoveRef.current) return;
        void api.saveSpriteWindow({ x: payload.x, y: payload.y }).catch(() => undefined);
      });
      addCleanup(moved);

      // 点小精灵以外的任何位置都会让悬浮窗失焦，右键菜单随之关闭。
      const focusChanged = await win.onFocusChanged(({ payload }) => {
        if (!payload) setMenuOpen(false);
      });
      addCleanup(focusChanged);

      // 屏幕断开或分辨率变化后，把悬浮窗移回可见区域。
      const monitorTimer = window.setInterval(() => {
        void (async () => {
          try {
            const [pos, size, monitors] = await Promise.all([
              win.outerPosition(),
              win.outerSize(),
              availableMonitors(),
            ]);
            const point = clampToBounds(
              { x: pos.x, y: pos.y }, size.width, size.height,
              monitors as MonitorInfo[]);
            if (point.x !== pos.x || point.y !== pos.y) {
              await win.setPosition(new PhysicalPosition(point.x, point.y));
              await api.saveSpriteWindow(point).catch(() => undefined);
            }
          } catch {
            /* 屏幕检查失败时保持原位 */
          }
        })();
      }, 10000);
      addCleanup(() => window.clearInterval(monitorTimer));

      const unlisten = await webview.onDragDropEvent((event) => {
        const payload = event.payload as { type: string; paths?: string[] };
        if (payload.type === "enter" || payload.type === "over") {
          setPhase("dragging");
        } else if (payload.type === "leave") {
          if (phaseRef.current === "dragging") {
            setPhase("idle");
            setMessage("");
          }
        } else if (payload.type === "drop") {
          void handleDrop(payload.paths || []);
        }
      });
      addCleanup(unlisten);
      void refreshRecent();
    };
    void setup();
    return () => {
      disposed = true;
      document.body.classList.remove("sprite-window");
      cleanups.forEach((fn) => fn());
      winRef.current = null;
    };
  }, [handleDrop, refreshRecent]);

  useEffect(() => {
    if (phase === "ready" || phase === "error") {
      const timer = window.setTimeout(() => {
        if (!panelRef.current) {
          setPhase("idle");
          setMessage("");
        }
      }, phase === "error" ? 5200 : 3600);
      return () => window.clearTimeout(timer);
    }
    return undefined;
  }, [phase]);

  const resizeTo = async (
    logicalWidth: number,
    logicalHeight: number,
    anchor: { x: number; y: number } | null | undefined,
    keepInside: boolean,
  ) => {
    if (!isTauri()) return;
    suppressMoveRef.current = true;
    try {
      const { LogicalSize, PhysicalPosition, currentMonitor } =
        await import("@tauri-apps/api/window");
      const win = winRef.current;
      if (!win) return;
      const scale = await win.scaleFactor();
      const monitor = await currentMonitor();
      let width = logicalWidth;
      let height = logicalHeight;
      let bounds: { position: { x: number; y: number }; size: { width: number; height: number } } | null =
        null;
      if (monitor) {
        const info = monitor as unknown as MonitorInfo;
        bounds = info.workArea ?? { position: info.position, size: info.size };
      }
      if (bounds && keepInside) {
        width = Math.min(width, Math.max(320, Math.floor(bounds.size.width / scale) - 24));
        height = Math.min(height, Math.max(320, Math.floor(bounds.size.height / scale) - 24));
      }
      await win.setSize(new LogicalSize(width, height));
      const current = anchor ?? await win.outerPosition();
      let x = current.x;
      let y = current.y;
      if (bounds && keepInside) {
        const maxX = bounds.position.x + bounds.size.width - Math.round(width * scale) - 8;
        const maxY = bounds.position.y + bounds.size.height - Math.round(height * scale) - 16;
        x = Math.max(bounds.position.x + 4, Math.min(x, maxX));
        y = Math.max(bounds.position.y + 4, Math.min(y, maxY));
      }
      await win.setPosition(new PhysicalPosition(x, y));
    } catch {
      /* 尺寸失败不影响功能 */
    } finally {
      window.setTimeout(() => {
        suppressMoveRef.current = false;
      }, 350);
    }
  };

  const resize = (expand: boolean, anchor?: { x: number; y: number } | null) =>
    resizeTo(expand ? PANEL_W : SPRITE_W, expand ? PANEL_H : SPRITE_H, anchor, expand);

  // Snipaste 式贴屏预览：点击文件开一个独立置顶窗口，右键可缩放或关闭。
  const pinCounterRef = useRef(0);
  // 打开贴屏窗口时短暂看住小精灵位置：万一被系统挪动，立即移回原位。
  const guardSpritePosition = (position: { x: number; y: number }) => {
    if (pinGuardRef.current) window.clearTimeout(pinGuardRef.current);
    const started = Date.now();
    const check = async () => {
      const win = winRef.current;
      // 用户正在拖动时不要抢回来。
      if (!win || dragRef.current) return;
      try {
        const now = await win.outerPosition();
        if (Math.abs(now.x - position.x) > 1 || Math.abs(now.y - position.y) > 1) {
          const { PhysicalPosition } = await import("@tauri-apps/api/window");
          suppressMoveRef.current = true;
          await win.setPosition(new PhysicalPosition(position.x, position.y));
          window.setTimeout(() => {
            suppressMoveRef.current = false;
          }, 350);
        }
      } catch {
        /* 位置读取失败时忽略 */
      }
      if (Date.now() - started < 1500) {
        pinGuardRef.current = window.setTimeout(check, 100);
      }
    };
    pinGuardRef.current = window.setTimeout(check, 100);
  };

  const openPinnedPreview = async (item: SpriteRecentItem) => {
    if (!isTauri()) return;
    const hint =
      item.status === "searchable"
        ? ""
        : item.status === "failed"
          ? item.message || "该文件解析失败，可在「更新」页重试。"
          : item.status === "pending"
            ? "该文件还在收件箱待入库，尚未生成提取正文。"
            : "该文件还在处理中，稍后再预览就会显示提取正文。";
    const params = new URLSearchParams({
      pin: "1",
      location_id: item.location_id,
      name: item.name,
      path: item.path,
      ext: (item.ext || "").toLowerCase(),
    });
    if (hint) params.set("hint", hint);
    pinCounterRef.current += 1;
    const label = `pin-${Date.now()}-${pinCounterRef.current}`;
    try {
      const { WebviewWindow } = await import("@tauri-apps/api/webviewWindow");
      const existing = (await WebviewWindow.getAll()).filter(
        (win) => win.label.startsWith("pin-"),
      );
      if (existing.length >= PIN_LIMIT) {
        showFlash(`最多同时保留 ${PIN_LIMIT} 个贴屏窗口，请先右键关闭一些`);
        return;
      }
      // 窗口创建参数用逻辑像素；先算好固定坐标再创建，避免显示后再移动。
      let position: { x: number; y: number } | Record<string, never> = {};
      let spritePosSnapshot: { x: number; y: number } | null = null;
      try {
        const { availableMonitors } = await import("@tauri-apps/api/window");
        const win = winRef.current;
        if (win) {
          const scale = await win.scaleFactor();
          const spritePos = await win.outerPosition();
          spritePosSnapshot = { x: spritePos.x, y: spritePos.y };
          const spriteSize = await win.outerSize();
          const monitors = (await availableMonitors()) as MonitorInfo[];
          const width = Math.round((PIN_BASE_W + PIN_PAD * 2) * scale);
          const height = Math.round((PIN_BASE_H + PIN_PAD * 2) * scale);
          // 固定贴在小精灵左侧，每次都从同一个位置打开，不再逐次错开。
          const point = clampToBounds(
            {
              x: spritePos.x - width - 16,
              y: spritePos.y + spriteSize.height - height,
            },
            width,
            height,
            monitors,
          );
          position = {
            x: Math.round(point.x / scale),
            y: Math.round(point.y / scale),
          };
        }
      } catch {
        /* 定位失败时用系统默认位置 */
      }
      void new WebviewWindow(label, {
        url: `index.html?${params.toString()}`,
        width: PIN_BASE_W + PIN_PAD * 2,
        height: PIN_BASE_H + PIN_PAD * 2,
        minWidth: 300,
        minHeight: 220,
        decorations: false,
        transparent: true,
        alwaysOnTop: true,
        skipTaskbar: true,
        shadow: true,
        resizable: true,
        focus: false,
        ...position,
      });
      if (spritePosSnapshot) guardSpritePosition(spritePosSnapshot);
    } catch (err) {
      setPhase("error");
      setMessage(err instanceof Error ? err.message : String(err));
    }
  };

  const togglePanel = async () => {
    const next = !open;
    setMenuOpen(false);
    if (next) {
      const win = winRef.current;
      if (win) {
        try {
          anchorRef.current = await win.outerPosition();
        } catch {
          anchorRef.current = null;
        }
      }
      setOpen(true);
      saveUiState(true, anchorRef.current);
      await refreshRecent();
      await resize(true, anchorRef.current);
    } else {
      setOpen(false);
      await resize(false, anchorRef.current);
      saveUiState(false, anchorRef.current);
      anchorRef.current = null;
    }
  };

  const onPointerDown = (event: ReactPointerEvent<HTMLButtonElement>) => {
    if (event.button !== 0) return;
    event.preventDefault();
    setMenuOpen(false);
    lastDragMovedRef.current = false;
    setWalking(false);
    try {
      event.currentTarget.setPointerCapture(event.pointerId);
    } catch {
      /* ignore */
    }
    const drag = {
      startX: event.screenX,
      startY: event.screenY,
      winX: 0,
      winY: 0,
      winW: SPRITE_W,
      winH: SPRITE_H,
      scale: 1,
      monitors: [] as MonitorInfo[],
      moved: false,
      ready: false,
    };
    dragRef.current = drag;
    const win = winRef.current;
    if (!win || !isTauri()) {
      // 浏览器预览：窗口不移动，只播放走动动画。
      drag.ready = true;
      return;
    }
    void (async () => {
      try {
        const { availableMonitors } = await import("@tauri-apps/api/window");
        const [scale, position, size, monitors] = await Promise.all([
          win.scaleFactor(),
          win.outerPosition(),
          win.outerSize(),
          availableMonitors(),
        ]);
        // 指针可能在 IPC 返回前就抬起；只在仍是本次拖动时补齐数据。
        if (dragRef.current !== drag) return;
        drag.winX = position.x;
        drag.winY = position.y;
        drag.winW = size.width;
        drag.winH = size.height;
        drag.scale = scale;
        drag.monitors = monitors as MonitorInfo[];
        drag.ready = true;
      } catch {
        /* 拖动失败时仍可按点击处理 */
      }
    })();
  };

  const onPointerMove = (event: ReactPointerEvent<HTMLButtonElement>) => {
    const drag = dragRef.current;
    if (!drag || !drag.ready) return;
    const dx = (event.screenX - drag.startX) * drag.scale;
    const dy = (event.screenY - drag.startY) * drag.scale;
    if (!drag.moved && Math.hypot(dx, dy) < 5) return;
    if (!drag.moved) {
      drag.moved = true;
      lastDragMovedRef.current = true;
      setWalking(true);
    }
    const win = winRef.current;
    if (!win) return;
    // 限制在显示器工作区内：窗口中心决定属于哪块屏幕，再按边界收紧。
    const point = clampToBounds(
      { x: Math.round(drag.winX + dx), y: Math.round(drag.winY + dy) },
      drag.winW, drag.winH, drag.monitors);
    const x = point.x;
    const y = point.y;
    void import("@tauri-apps/api/window")
      .then(({ PhysicalPosition }) =>
        win.setPosition(new PhysicalPosition(x, y)))
      .catch(() => undefined);
  };

  const onPointerUp = (event: ReactPointerEvent<HTMLButtonElement>) => {
    const drag = dragRef.current;
    dragRef.current = null;
    setWalking(false);
    if (!drag) return;
    try {
      event.currentTarget.releasePointerCapture(event.pointerId);
    } catch {
      /* ignore */
    }
    if (drag.moved) {
      const win = winRef.current;
      if (win) {
        void win.outerPosition()
          .then((position) => {
            if (!panelRef.current) saveUiState(false, { x: position.x, y: position.y });
            return api.saveSpriteWindow({ x: position.x, y: position.y });
          })
          .catch(() => undefined);
      }
    }
  };

  const pasteClipboard = async () => {
    setMenuOpen(false);
    setPhase("collecting");
    setMessage("正在读取剪贴板…");
    try {
      const result = await api.spritePaste();
      await refreshRecent();
      setPhase("ready");
      setMessage(
        result.kind === "text"
          ? "已从剪贴板收下一段文字，可在收件箱查看"
          : result.kind === "image"
            ? "已从剪贴板收下一张图片，可在收件箱查看"
            : "已从剪贴板收下文件，可在收件箱查看",
      );
    } catch (err) {
      setPhase("error");
      setMessage(err instanceof Error ? err.message : String(err));
    }
  };

  const openSettings = async () => {
    setMenuOpen(false);
    if (!isTauri()) return;
    try {
      await openMain("sprite");
      const { emit } = await import("@tauri-apps/api/event");
      await emit("shiyuan:navigate", "sprite");
    } catch (err) {
      showFlash(err instanceof Error ? err.message : "打开设置失败");
    }
  };

  const hideSprite = async () => {
    setMenuOpen(false);
    if (!isTauri()) return;
    try {
      await api.saveSpriteWindow({ visible: false });
      await winRef.current?.hide();
    } catch {
      /* 核心未就绪时忽略 */
    }
  };

  const openMain = async (view?: "inbox" | "sprite") => {
    if (!isTauri()) return;
    const { WebviewWindow } = await import("@tauri-apps/api/webviewWindow");
    const main = await WebviewWindow.getByLabel("main");
    if (!main) {
      // 主窗口被关闭后小精灵仍在运行，这里按原配置重建并直接落到目标页面。
      void new WebviewWindow("main", {
        url: view ? `index.html?view=${view}` : "index.html",
        title: "拾源 SourceLoom",
        width: 1180,
        height: 780,
        minWidth: 960,
        minHeight: 640,
        center: true,
      });
      return;
    }
    // 最小化时只 show 不会还原，需要先 unminimize。
    await main.unminimize().catch(() => undefined);
    await main.show();
    await main.setFocus();
  };

  const openInbox = async () => {
    if (!isTauri()) return;
    try {
      await openMain("inbox");
      const { emit } = await import("@tauri-apps/api/event");
      await emit("shiyuan:navigate", "inbox");
      showFlash("已在主窗口打开收件箱");
    } catch (err) {
      showFlash(err instanceof Error ? err.message : "打开收件箱失败");
    }
  };

  const statusText = (item: SpriteRecentItem) =>
    item.status === "failed" && item.message ? item.message : STATUS_LABEL[item.status];

  const closeAllPins = async () => {
    setMenuOpen(false);
    if (!isTauri()) return;
    try {
      const { WebviewWindow } = await import("@tauri-apps/api/webviewWindow");
      const pins = (await WebviewWindow.getAll()).filter(
        (win) => win.label.startsWith("pin-"),
      );
      await Promise.all(pins.map((win) => win.close().catch(() => undefined)));
      showFlash(pins.length ? "已关闭全部贴屏窗口" : "当前没有贴屏窗口");
    } catch (err) {
      showFlash(err instanceof Error ? err.message : "关闭贴屏窗口失败");
    }
  };

  return (
    <div
      className={`sprite-shell phase-${phase}${open ? " open" : ""}${walking ? " walking" : ""}`}
      onContextMenu={(event) => {
        event.preventDefault();
        setMenuOpen(true);
        // 让悬浮窗先获得焦点，点击外部时才能收到失焦事件并关闭菜单。
        void winRef.current?.setFocus().catch(() => undefined);
      }}
    >
      <button
        className="sprite-creature"
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={onPointerUp}
        onClick={() => {
          if (lastDragMovedRef.current) {
            lastDragMovedRef.current = false;
            return;
          }
          void togglePanel();
        }}
        onKeyDown={(event) => {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            void togglePanel();
          }
        }}
        aria-label="拾源小精灵，点击查看最近收集，拖动可移动"
        title="点击查看最近收集，拖动可移动"
      >
        <span className="sprite-ring" aria-hidden="true" />
        <svg viewBox="0 0 120 128" role="img" aria-hidden="true">
          <defs>
            <linearGradient id="spriteFur" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#ffe9c4" />
              <stop offset="55%" stopColor="#ffd08e" />
              <stop offset="100%" stopColor="#f3ae63" />
            </linearGradient>
            <radialGradient id="spriteCheek" cx="50%" cy="50%" r="50%">
              <stop offset="0%" stopColor="#ff9fb4" stopOpacity="0.85" />
              <stop offset="100%" stopColor="#ff9fb4" stopOpacity="0" />
            </radialGradient>
          </defs>

          {/* 地面阴影 */}
          <ellipse cx="60" cy="120" rx="30" ry="5.5" fill="#7a4a24" opacity="0.16" />

          {/* 小尾巴 */}
          <g className="sprite-tail">
            <circle cx="97" cy="94" r="7.5" fill="#f7b87e" />
            <circle cx="97" cy="94" r="4" fill="#ffdcae" />
          </g>

          {/* 小短腿：被拖动时交替迈步 */}
          <g className="sprite-legs">
            <ellipse className="sprite-leg sprite-leg-left" cx="45" cy="110"
                     rx="9.5" ry="7.5" fill="#eda866" />
            <ellipse className="sprite-leg sprite-leg-right" cx="75" cy="110"
                     rx="9.5" ry="7.5" fill="#eda866" />
          </g>

          <g className="sprite-body-group">
            {/* 耳朵 */}
            <circle cx="37" cy="43" r="11.5" fill="#ffcf8d" />
            <circle cx="37" cy="43" r="5.5" fill="#ffb9c6" />
            <circle cx="83" cy="43" r="11.5" fill="#ffcf8d" />
            <circle cx="83" cy="43" r="5.5" fill="#ffb9c6" />

            {/* 圆滚滚的身体和肚皮 */}
            <path d="M60 30C38 30 24 47 24 70c0 26 16 42 36 42s36-16 36-42c0-23-14-40-36-40z"
                  fill="url(#spriteFur)" />
            <ellipse cx="60" cy="92" rx="21" ry="16" fill="#fff3da" />

            {/* 平时搭在肚皮上的小手 */}
            <ellipse className="sprite-arm-left" cx="36" cy="94" rx="6.5" ry="9"
                     fill="#f2ad6b" transform="rotate(24 36 94)" />
            <ellipse className="sprite-arm-right" cx="84" cy="94" rx="6.5" ry="9"
                     fill="#f2ad6b" transform="rotate(-24 84 94)" />

            {/* 脸 */}
            <g className="sprite-face">
              <g className="sprite-eye sprite-eye-left">
                <ellipse cx="46" cy="70" rx="4.8" ry="5.8" fill="#40291d" />
                <circle cx="47.8" cy="67.6" r="1.8" fill="#ffffff" />
              </g>
              <g className="sprite-eye sprite-eye-right">
                <ellipse cx="74" cy="70" rx="4.8" ry="5.8" fill="#40291d" />
                <circle cx="75.8" cy="67.6" r="1.8" fill="#ffffff" />
              </g>
              <ellipse cx="36" cy="82" rx="7.5" ry="4.5" fill="url(#spriteCheek)" />
              <ellipse cx="84" cy="82" rx="7.5" ry="4.5" fill="url(#spriteCheek)" />
              <ellipse cx="60" cy="77.5" rx="3" ry="2.2" fill="#e98a95" />

              {/* 平时抿着的小嘴 */}
              <path className="sprite-mouth-closed" d="M53 84Q60 88.5 67 84"
                    stroke="#7a4a24" strokeWidth="2.6" strokeLinecap="round" fill="none" />

              {/* 拖着文件靠近时张大嘴巴 */}
              <g className="sprite-mouth-open">
                <ellipse cx="60" cy="92" rx="12.5" ry="11" fill="#692b2b" />
                <ellipse cx="60" cy="98" rx="6.5" ry="5" fill="#ff8fa3" />
              </g>

              {/* 举起小手指向嘴巴 */}
              <g className="sprite-point">
                <path d="M93 90Q93 76 84 78" stroke="#f2ad6b" strokeWidth="9"
                      strokeLinecap="round" fill="none" />
                <circle cx="84" cy="79" r="6" fill="#f2ad6b" />
                <path d="M81 80.5L71 86" stroke="#f2ad6b" strokeWidth="5"
                      strokeLinecap="round" />
              </g>
            </g>
          </g>
        </svg>
      </button>

      {open && (
        <section className="sprite-panel" aria-label="最近收集">
          <header>
            <div>
              <strong>最近收集</strong>
              <span>
                {phase !== "idle" && message
                  ? message
                  : flash || (recent.length ? `${recent.length} 个文件` : "还没有收集")}
              </span>
            </div>
            <button className="sprite-close" onClick={() => void togglePanel()}
                    aria-label="收起">
              ×
            </button>
          </header>
          <div className="sprite-list">
            {recent.length === 0 && (
              <p className="sprite-empty">从资源管理器把图片或资料拖到小精灵身上。</p>
            )}
            {recent.map((item) => (
              <button
                key={item.location_id}
                className="sprite-item"
                onClick={() => void openPinnedPreview(item)}
              >
                <span className={`sprite-dot ${item.status}`} />
                <span className="sprite-item-main">
                  <span className="sprite-item-name" title={item.path}>{item.name}</span>
                  <span className="sprite-item-meta">
                    {statusText(item)}
                    {item.chars > 0 ? ` · ${item.chars} 字` : ""}
                    {` · ${formatSize(item.size)}`}
                  </span>
                  {item.snippet && <span className="sprite-item-snippet">{item.snippet}</span>}
                </span>
                <span className="sprite-item-time">{formatTime(item.collected_at)}</span>
              </button>
            ))}
          </div>
          <footer>
            <span title={inbox}>{inbox ? "收件箱：" + inbox : "本地收件箱"}</span>
            <div className="sprite-footer-actions">
              <button className="sprite-refresh" onClick={() => void openInbox()}>
                打开收件箱
              </button>
              <button className="sprite-refresh" onClick={() => void manualRefresh()}>
                刷新
              </button>
            </div>
          </footer>
        </section>
      )}

      {menuOpen && (
        <>
          <div className="sprite-menu-backdrop" onPointerDown={() => setMenuOpen(false)} />
          <div className="sprite-menu" role="menu" aria-label="小精灵菜单">
            <button role="menuitem" onClick={() => void pasteClipboard()}>粘贴到收件箱</button>
            <button role="menuitem" onClick={() => void openSettings()}>设置</button>
            <button role="menuitem" onClick={() => void closeAllPins()}>关闭全部贴屏</button>
            <button role="menuitem" onClick={() => void hideSprite()}>隐藏</button>
          </div>
        </>
      )}
    </div>
  );
}
