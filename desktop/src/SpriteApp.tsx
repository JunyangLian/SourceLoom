import { useCallback, useEffect, useRef, useState } from "react";
import type { PointerEvent as ReactPointerEvent } from "react";
import type { Window } from "@tauri-apps/api/window";
import { api } from "./api";
import { isTauri } from "./tauri";
import {
  SPRITE_H,
  SPRITE_W,
  clampToBounds,
  defaultPosition,
  type MonitorInfo,
} from "./spritePrefs";

type Phase = "idle" | "dragging" | "collecting" | "ready" | "error";

const PANEL_W = 332;
const PANEL_H = 486;
// 「最近收集」独立窗口的固定 label：已存在就关掉，不存在就开一个。
const PANEL_LABEL = "sprite-panel";
const PANEL_CLOSED_EVENT = "shiyuan:sprite-panel-closed";
const SPRITE_REFRESH_EVENT = "shiyuan:sprite-refresh";

/** 通知常驻的面板窗口重拉列表（收件箱有新增或状态变化时调用）。 */
async function notifyPanelRefresh(): Promise<void> {
  if (!isTauri()) return;
  try {
    const { emit } = await import("@tauri-apps/api/event");
    await emit(SPRITE_REFRESH_EVENT);
  } catch {
    /* 通知失败不影响主流程；面板下次显示时还会再拉一次 */
  }
}
// 贴屏窗口每个都是独立 WebView，限制同时保留的数量，避免无限堆叠。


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
  const [open, setOpen] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const [walking, setWalking] = useState(false);
  const [message, setMessage] = useState("");
  const [flash, setFlash] = useState("");
  const flashTimerRef = useRef<number | undefined>(undefined);
  const pinGuardRef = useRef<number | undefined>(undefined);
  const panelRef = useRef(false);
  const phaseRef = useRef<Phase>("idle");
  const winRef = useRef<Window | null>(null);
  const lastDragMovedRef = useRef(false);
  const suppressMoveRef = useRef(false);
  const suppressTimerRef = useRef<number | undefined>(undefined);
  // 小精灵是否被用户主动隐藏；切屏时只恢复“本来该显示”的窗口。
  const spriteVisibleRef = useRef(true);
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

  // 按钮类操作给一个短暂的状态提示，避免“点了没反应”的错觉。
  const showFlash = useCallback((text: string) => {
    setFlash(text);
    if (flashTimerRef.current) window.clearTimeout(flashTimerRef.current);
    flashTimerRef.current = window.setTimeout(() => setFlash(""), 2600);
  }, []);

  useEffect(() => () => {
    if (flashTimerRef.current) window.clearTimeout(flashTimerRef.current);
    if (pinGuardRef.current) window.clearTimeout(pinGuardRef.current);
    if (suppressTimerRef.current) window.clearTimeout(suppressTimerRef.current);
  }, []);


  const handleDrop = useCallback(async (paths: string[]) => {
    if (!paths.length) return;
    setPhase("collecting");
    setMessage("已收下，正在保存到收件箱…");
    try {
      const result = await api.spriteCollect(paths);
      const failed = result.items.filter((item) => item.status === "failed");
      if (failed.length === result.items.length) {
        setPhase("error");
        setMessage(failed[0]?.message || "收集失败");
        return;
      }
      setPhase("ready");
      setMessage("已收下，可在收件箱查看");
      // 面板是常驻的预创建窗口，不通知它就一直显示旧快照。
      void notifyPanelRefresh();
    } catch (err) {
      setPhase("error");
      setMessage(err instanceof Error ? err.message : String(err));
    }
  }, []);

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
      spriteVisibleRef.current = shared.visible;

      // 小精灵本体窗口固定 196×210：无论上次面板是否开着，这里都只校正尺寸，
      // 不再把窗口放大成面板（面板是独立窗口，见 togglePanel）。
      const uiState = readUiState();
      const lastAnchor = uiState.anchor
        ?? (typeof shared.x === "number" && typeof shared.y === "number"
          ? { x: shared.x, y: shared.y }
          : null);
      try {
        const scale = await win.scaleFactor();
        const size = await win.outerSize();
        if (Math.abs(size.width - Math.round(SPRITE_W * scale)) > 2
            || Math.abs(size.height - Math.round(SPRITE_H * scale)) > 2) {
          suppressMoveRef.current = true;
          await win.setSize(new LogicalSize(SPRITE_W, SPRITE_H));
          // 记下 timer，StrictMode 重挂载或组件卸载时才能清掉，否则会把
          // 后续的抑制标记提前解除，导致位置被写回。
          suppressTimerRef.current = window.setTimeout(() => {
            suppressMoveRef.current = false;
            suppressTimerRef.current = undefined;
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
      // 面板窗口被用户关掉时同步本地状态，避免小精灵以为面板还开着。
      const { listen } = await import("@tauri-apps/api/event");
      addCleanup(await listen(PANEL_CLOSED_EVENT, () => setOpen(false)));
      // 管理页显示/隐藏小精灵时同步，切屏校正才不会把用户主动隐藏的窗口叫回来。
      addCleanup(await listen<boolean>("shiyuan:sprite-visible", ({ payload }) => {
        spriteVisibleRef.current = !!payload;
      }));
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

      // 显示器切换（Win+P、外接屏插拔、远程桌面）后，窗口坐标可能落在已经不存在的
      // 屏幕上，表现为“小精灵消失”。这里统一做“收回可见区域 + 必要时恢复显示”。
      const relocate = async () => {
        if (suppressMoveRef.current) return;
        try {
          const [pos, outer, monitors, scale] = await Promise.all([
            win.outerPosition(),
            win.outerSize(),
            availableMonitors(),
            win.scaleFactor(),
          ]);
          // 切屏 / DPI 变化时系统可能把窗口尺寸改坏（例如从双屏切回单屏后被压成
          // 一条细边），窗口虽然“可见”却小到看不见，表现就是小精灵消失。
          // 这里把尺寸校正回固定的 196×210（逻辑像素）。
          const expectedW = Math.round(SPRITE_W * scale);
          const expectedH = Math.round(SPRITE_H * scale);
          let width = outer.width;
          let height = outer.height;
          if (Math.abs(width - expectedW) > 2 || Math.abs(height - expectedH) > 2) {
            await win.setSize(new LogicalSize(SPRITE_W, SPRITE_H)).catch(() => undefined);
            width = expectedW;
            height = expectedH;
          }
          let list = monitors as MonitorInfo[];
          if (!list.length) {
            // 切屏瞬间 Tauri 可能暂时枚举不到显示器，用窗口当前所属屏幕兜底。
            const monitor = await currentMonitor();
            if (monitor) list = [monitor as MonitorInfo];
          }
          if (!list.length) return;
          const point = clampToBounds(
            { x: pos.x, y: pos.y }, width, height, list,
          );
          if (point.x !== pos.x || point.y !== pos.y) {
            await win.setPosition(new PhysicalPosition(point.x, point.y));
            await api.saveSpriteWindow(point).catch(() => undefined);
            // 面板如果开着，跟着小精灵一起换屏，避免小精灵回来了、面板留在旧屏幕。
            if (panelRef.current) {
              const panelPoint = await panelPosition().catch(() => null);
              if (panelPoint) {
                const { WebviewWindow } = await import(
                  "@tauri-apps/api/webviewWindow"
                );
                const panel = await WebviewWindow.getByLabel(PANEL_LABEL);
                if (panel) {
                  await panel
                    .setPosition(
                      new PhysicalPosition(panelPoint.x, panelPoint.y))
                    .catch(() => undefined);
                }
              }
            }
          }
          // 个别显卡/远程桌面会在切屏时把透明置顶窗口藏起来；只在用户没有主动隐藏时恢复。
          if (spriteVisibleRef.current
              && !(await win.isVisible().catch(() => true))) {
            await win.show().catch(() => undefined);
          }
        } catch {
          /* 屏幕检查失败时保持原位 */
        }
      };

      // 3 秒一次兜底（原来的 10 秒太慢，切屏后要等很久才回来）；
      // 面板开着时也要校正，否则抱着面板切屏就再也不会被移回可见区域。
      const monitorTimer = window.setInterval(() => void relocate(), 3000);
      addCleanup(() => window.clearInterval(monitorTimer));

      // 分辨率 / 缩放变化通常和切屏同时发生，立即校正，不必等轮询。
      const scaleChanged = await win.onScaleChanged(() => void relocate());
      addCleanup(scaleChanged);
      void relocate();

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
    };
    void setup();
    return () => {
      disposed = true;
      document.body.classList.remove("sprite-window");
      cleanups.forEach((fn) => fn());
      winRef.current = null;
    };
  }, [handleDrop]);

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




  /**
   * 打开/关闭「最近收集」面板。
   *
   * 面板是独立窗口（label = sprite-panel），小精灵本体永远保持 196×210：
   * 透明置顶窗口每次 setSize 都要整块重绘，改尺寸那一下会明显卡顿，
   * 而面板窗口本身就能盖住小精灵，没必要动它。
   */
  /**
   * 计算面板落点：面板包裹小精灵（中心对齐、完全盖住），并在 z 序上位于其上方。
   * 全部用物理像素计算，最后一次性写入，不再依赖 clampToBounds
   * （它的 EDGE_OVERHANG 是给小精灵设计的，大窗口会被切边）。
   */
  const panelPosition = async () => {
    const win = winRef.current;
    if (!win) return null;
    const { availableMonitors } = await import("@tauri-apps/api/window");
    const [scale, spritePos, spriteSize, monitors] = await Promise.all([
      win.scaleFactor(),
      win.outerPosition(),
      win.outerSize(),
      availableMonitors(),
    ]);
    const width = Math.round(PANEL_W * scale);
    const height = Math.round(PANEL_H * scale);
    const monitor = (monitors as MonitorInfo[]).find((item) => {
      const b = item.workArea ?? { position: item.position, size: item.size };
      return spritePos.x + spriteSize.width / 2 >= b.position.x
        && spritePos.x + spriteSize.width / 2 < b.position.x + b.size.width
        && spritePos.y + spriteSize.height / 2 >= b.position.y
        && spritePos.y + spriteSize.height / 2 < b.position.y + b.size.height;
    }) ?? (monitors as MonitorInfo[])[0];
    if (!monitor) return null;
    const b = monitor.workArea ?? { position: monitor.position, size: monitor.size };
    const minX = b.position.x + Math.round(6 * scale);
    const maxX = b.position.x + b.size.width - width - Math.round(6 * scale);
    const minY = b.position.y + Math.round(6 * scale);
    const maxY = b.position.y + b.size.height - height - Math.round(6 * scale);
    // 面板包裹小精灵：中心对齐，完全盖住它（面板 332×486 比小精灵 196×210 大一圈）。
    // 夹进工作区后仍能覆盖小精灵——小精灵本身一定在屏内。
    const x = spritePos.x + spriteSize.width / 2 - width / 2;
    const y = spritePos.y + spriteSize.height / 2 - height / 2;
    return {
      x: Math.min(Math.max(Math.round(x), minX), Math.max(minX, maxX)),
      y: Math.min(Math.max(Math.round(y), minY), Math.max(minY, maxY)),
    };
  };

  /**
   * 取得「最近收集」面板窗口（不存在就新建）。
   *
   * 关键：窗口必须在「可见」状态下创建。Windows 的 OLE 拖放只会命中光标下那个
   * 子窗口，wry 在 WebView2 创建时枚举子 HWND 注册 IDropTarget；隐藏创建时
   * WebView2 的子窗口还没生成，注册落空，于是拖文件到面板上毫无反应。
   * 小精灵本体是在 tauri.conf.json 里以 visible 状态创建、能收拖放，正是这个原因。
   * 所以这里不再「隐藏预创建」，改为首次打开时以可见方式创建，之后的 show/hide
   * 会复用同一个已正确注册过的窗口。
   *
   * 返回 { window, created }：created 为 true 说明是本次刚建的、已处于可见状态。
   */
  const ensurePanelWindow = useCallback(async () => {
    if (!isTauri()) return null;
    const { WebviewWindow } = await import("@tauri-apps/api/webviewWindow");
    const existing = await WebviewWindow.getByLabel(PANEL_LABEL);
    if (existing) {
      // 窗口可能已被系统销毁（Alt+F4）；探测失败就重建一个。
      const alive = await existing.isVisible().then(() => true).catch(() => false)
        || await existing.outerPosition().then(() => true).catch(() => false);
      if (alive) return { window: existing, created: false };
    }
    const point = await panelPosition().catch(() => null);
    const created = new WebviewWindow(PANEL_LABEL, {
      url: "index.html?spritepanel=1",
      title: "最近收集",
      width: PANEL_W,
      height: PANEL_H,
      minWidth: 300,
      minHeight: 240,
      decorations: false,
      transparent: true,
      alwaysOnTop: true,
      skipTaskbar: true,
      // 必须 false：Windows 上 shadow 会给窗口加合成层，OS 的 IDropTarget 注册随之失效，
      // 表现就是拖文件过来只显示「禁止」光标、收不到 drop 事件。
      shadow: false,
      resizable: false,
      focus: false,
      // 必须以可见状态创建，才能像小精灵那样正确注册原生拖放目标（见上方注释）。
      visible: true,
      dragDropEnabled: true,
      ...(point ? { x: Math.round(point.x), y: Math.round(point.y) } : {}),
    });
    // new WebviewWindow 只是派发创建命令，等窗口真正建好再返回，
    // 否则紧接着的 setPosition/show 会与创建时序竞争。
    // 事件没按时到达时按“已创建”处理，避免因个别环境的事件丢失而打不开面板。
    const ok = await new Promise<boolean>((resolve) => {
      const timer = window.setTimeout(() => resolve(true), 2500);
      void created.once("tauri://created", () => {
        window.clearTimeout(timer);
        resolve(true);
      });
      void created.once("tauri://error", () => {
        window.clearTimeout(timer);
        resolve(false);
      });
    });
    return ok ? { window: created, created: true } : null;
  }, []);

  /**
   * 打开/关闭「最近收集」面板。
   *
   * 面板窗口首次打开时创建（必须可见创建以注册原生拖放），之后复用同一个窗口，
   * 点击只做 show/hide + 定位。小精灵本体永远保持 196×210，从不 resize。
   */
  const togglePanel = async () => {
    setMenuOpen(false);
    if (!isTauri()) return;
    try {
      const { PhysicalPosition } = await import("@tauri-apps/api/window");
      const ensured = await ensurePanelWindow();
      if (!ensured) return;
      const { window: panel, created } = ensured;
      // 刚创建的窗口已经是可见状态（且必须可见才能注册拖放），不再当作“已打开”去关闭。
      if (!created) {
        const visible = await panel.isVisible().catch(() => false);
        if (visible) {
          await panel.hide().catch(() => undefined);
          setOpen(false);
          return;
        }
      }
      // 每次显示前重新包裹小精灵：小精灵可能被拖动过。
      const point = await panelPosition().catch(() => null);
      if (point) {
        await panel.setPosition(new PhysicalPosition(point.x, point.y))
          .catch(() => undefined);
      }
      // 两个窗口都是 alwaysOnTop，z 序由创建/聚焦顺序决定：
      // 先 show 再 setFocus，保证面板压在小精灵之上而不是被它挡住。
      await panel.show().catch(() => undefined);
      await panel.setFocus().catch(() => undefined);
      // 兜底刷新：面板隐藏期间可能漏掉事件（比如核心重启、状态变化）。
      void notifyPanelRefresh();
      setOpen(true);
    } catch (err) {
      setPhase("error");
      setMessage(err instanceof Error ? err.message : "打开面板失败");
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
      setPhase("ready");
      setMessage(
        result.kind === "text"
          ? "已从剪贴板收下一段文字，可在收件箱查看"
          : result.kind === "image"
            ? "已从剪贴板收下一张图片，可在收件箱查看"
            : "已从剪贴板收下文件，可在收件箱查看",
      );
      void notifyPanelRefresh();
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

      {/* 「最近收集」面板是独立窗口（SpritePanelApp），这里不再内嵌渲染。 */}

      {/* 拖放/粘贴/右键操作的即时反馈；面板关闭时也看得到。 */}
      {(flash || (phase !== "idle" && message)) && (
        <p className={`sprite-hint${phase === "error" ? " error" : ""}`}>
          {flash || message}
        </p>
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
