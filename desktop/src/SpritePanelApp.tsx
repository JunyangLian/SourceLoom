import { useCallback, useEffect, useRef, useState } from "react";
import type { PointerEvent as ReactPointerEvent } from "react";
import { getCurrentWindow } from "@tauri-apps/api/window";
import { api, formatSize, formatTime } from "./api";
import type { SpriteRecentItem } from "./api";
import { isTauri } from "./tauri";
import { PIN_BASE_H, PIN_BASE_W } from "./spritePrefs";

/**
 * 「最近收集」独立窗口。
 *
 * 小精灵本体窗口固定 196×210，从不 resize —— 透明置顶窗口每次改尺寸都要整块重绘，
 * 展开面板时那一下卡顿就来自这里。面板改成独立窗口后，小精灵完全不动。
 */

const STATUS_LABEL: Record<string, string> = {
  pending: "待入库",
  processing: "处理中",
  searchable: "已入库 · 可搜索",
  failed: "识别失败",
};

const statusText = (item: SpriteRecentItem) =>
  (item.status === "failed" || item.status === "pending") && item.message
    ? item.message
    : STATUS_LABEL[item.status];

/** 面板关闭时通知小精灵，让它清掉「面板已开」的状态。 */
const PANEL_CLOSED_EVENT = "shiyuan:sprite-panel-closed";
/** 贴屏预览窗口固定 label：复用同一个窗口，避免每次点击都新建 WebView。 */
const PIN_LABEL = "pin-main";
/** 面板把新目标推给已存在的贴屏窗口。 */
const PIN_TARGET_EVENT = "shiyuan:pin-target";
/** 小精灵收到新文件后广播，面板据此重拉列表。 */
const SPRITE_REFRESH_EVENT = "shiyuan:sprite-refresh";

export default function SpritePanelApp() {
  const [query, setQuery] = useState("");
  const [matches, setMatches] = useState<SpriteRecentItem[]>([]);
  const [searching, setSearching] = useState(false);
  const [searchError, setSearchError] = useState("");
  const [recent, setRecent] = useState<SpriteRecentItem[]>([]);
  const [inbox, setInbox] = useState("");
  const [flash, setFlash] = useState("");
  const [loading, setLoading] = useState(true);
  const [dragging, setDragging] = useState(false);
  const flashTimerRef = useRef<number | undefined>(undefined);

  const term = query.trim();
  const shown = term ? matches : recent;
  useEffect(() => {
    setSearchError("");
    setMatches([]);
    setSearching(Boolean(term));
    if (!term) return;
    let alive = true;
    const timer = window.setTimeout(async () => {
      try {
        const data = await api.search(term, { limit: 8 });
        if (alive) setMatches(data.items.map((item) => ({
          location_id: item.location_id, asset_id: item.asset_id, name: item.name,
          path: item.path, ext: item.ext || "", size: item.size, status: "searchable",
          message: null, chars: 0, snippet: item.snippet ?? "", collected_at: item.mtime ?? "",
          version_id: null,
        })));
      } catch (err) {
        if (alive) setSearchError(err instanceof Error ? err.message : String(err));
      } finally {
        if (alive) setSearching(false);
      }
    }, 250);
    return () => { alive = false; window.clearTimeout(timer); };
  }, [term]);

  const showFlash = useCallback((text: string) => {
    setFlash(text);
    if (flashTimerRef.current) window.clearTimeout(flashTimerRef.current);
    flashTimerRef.current = window.setTimeout(() => setFlash(""), 2600);
  }, []);

  const load = useCallback(async () => {
    try {
      const data = await api.spriteRecent(12);
      setRecent(data.items);
      setInbox(data.inbox);
      return data.items;
    } catch {
      return [] as SpriteRecentItem[];
    } finally {
      setLoading(false);
    }
  }, []);

  // 文件拖进「最近收集」面板也直接收集，不必先拖到小精灵身上。
  const handleDrop = useCallback(async (paths: string[]) => {
    setDragging(false);
    if (!paths.length) return;
    try {
      const result = await api.spriteCollect(paths);
      const failed = result.items.filter((item) => item.status === "failed");
      await load();
      if (failed.length === result.items.length) {
        showFlash(failed[0]?.message || "收集失败");
      } else {
        showFlash(`已收下 ${result.items.length - failed.length} 个文件`);
      }
    } catch (err) {
      showFlash(err instanceof Error ? err.message : "收集失败，请稍后再试");
    }
  }, [load, showFlash]);

  useEffect(() => {
    if (!isTauri()) return undefined;
    let disposed = false;
    let unlisten: (() => void) | undefined;
    const register = () => {
      if (disposed) return;
      void import("@tauri-apps/api/webview").then(({ getCurrentWebview }) =>
        getCurrentWebview().onDragDropEvent((event) => {
          const payload = event.payload as { type: string; paths?: string[] };
          if (payload.type === "enter" || payload.type === "over") {
            setDragging(true);
          } else if (payload.type === "leave") {
            setDragging(false);
          } else if (payload.type === "drop") {
            void handleDrop(payload.paths || []);
          }
        }).then((dispose) => {
          if (disposed) dispose();
          else unlisten = dispose;
        }),
      ).then(
        () => { document.body.dataset.dragDrop = "ready"; },
        (err) => {
          document.body.dataset.dragDrop = "error";
          showFlash(err instanceof Error ? err.message : "面板拖放未启用");
        },
      );
    };
    register();
    // 窗口是隐藏预创建的：WebView 被节流时挂载期的注册可能丢失，
    // 所以每次窗口变成可见都重新注册一次（先卸旧的，避免重复触发）。
    void import("@tauri-apps/api/window").then(async ({ getCurrentWindow }) => {
      if (disposed) return;
      await getCurrentWindow().onFocusChanged(({ payload }) => {
        if (!payload) return;
        unlisten?.();
        unlisten = undefined;
        register();
      });
    });
    return () => {
      disposed = true;
      unlisten?.();
    };
  }, [handleDrop, showFlash]);

  useEffect(() => {
    document.body.classList.add("sprite-panel-window");
    void load();
    let disposed = false;
    let unlisten: (() => void) | undefined;
    // 面板窗口是预创建的、一直存活；小精灵收到新文件后发事件，面板据此重拉列表。
    // 不加这条的话，面板会一直显示挂载那一刻的旧快照。
    if (isTauri()) {
      void import("@tauri-apps/api/event").then(({ listen }) =>
        listen(SPRITE_REFRESH_EVENT, () => {
          if (!disposed) void load();
        }).then((dispose) => {
          if (disposed) dispose();
          else unlisten = dispose;
        }),
      );
    }
    return () => {
      disposed = true;
      document.body.classList.remove("sprite-panel-window");
      if (flashTimerRef.current) window.clearTimeout(flashTimerRef.current);
      unlisten?.();
    };
  }, [load]);

  const closePanel = useCallback(async () => {
    setQuery("");
    if (!isTauri()) return;
    // 只隐藏、不销毁：窗口是预创建的，销毁后下次打开又要重新拉起 WebView。
    try {
      const { emit } = await import("@tauri-apps/api/event");
      await emit(PANEL_CLOSED_EVENT);
    } catch {
      /* 通知失败不阻塞关闭 */
    }
    await getCurrentWindow().hide().catch(() => undefined);
  }, []);

  // 标题栏按住拖动；列表与按钮区域保持正常点击与滚动。
  const startDrag = (event: ReactPointerEvent<HTMLElement>) => {
    if (event.button !== 0 || !isTauri()) return;
    const target = event.target as HTMLElement;
    if (target.closest("button, a, input, textarea, .sprite-list")) return;
    void getCurrentWindow().startDragging().catch(() => undefined);
  };

  const manualRefresh = async () => {
    setQuery("");
    const items = await load();
    showFlash(
      items.length
        ? `已刷新，最近 3 天 ${items.length} 个文件`
        : "已刷新，最近 3 天还没有收集文件",
    );
  };

  const openInbox = async () => {
    if (!isTauri()) return;
    try {
      const { WebviewWindow } = await import("@tauri-apps/api/webviewWindow");
      const main = await WebviewWindow.getByLabel("main");
      if (main) {
        await main.unminimize().catch(() => undefined);
        await main.show();
        await main.setFocus();
        // 已存在的主窗口已经注册好事件监听，直接切换页面。
        const { emit } = await import("@tauri-apps/api/event");
        await emit("shiyuan:navigate", "inbox");
      } else {
        // 新建窗口直接带 view 参数，避免事件在监听注册前丢失。
        void new WebviewWindow("main", {
          url: "index.html?view=inbox",
          title: "拾源 SourceLoom",
          width: 1180,
          height: 780,
          minWidth: 960,
          minHeight: 640,
          center: true,
        });
      }
      await closePanel();
    } catch (err) {
      showFlash(err instanceof Error ? err.message : "打开收件箱失败");
    }
  };

  /**
   * 打开贴屏预览。
   *
   * 复用同一个窗口（label 固定为 pin-main）：已存在就只切 URL 再 show，
   * 不再每次新建 WebviewWindow —— 新建要拉起 WebView2 进程并加载 248KB JS，
   * 是几百毫秒到 1 秒的开销，这正是「打开很慢」的来源。
   */
  const openPinnedPreview = async (item: SpriteRecentItem) => {
    if (!isTauri()) return;
    const hint =
      item.status === "searchable"
        ? ""
        : item.status === "failed"
          ? item.message || "该文件解析失败，可在所属知识库的文件列表里重试。"
          : item.status === "pending"
            ? item.chars > 0
              ? ""
              : "该文件还在收件箱待入库，尚未生成提取正文。"
            : "该文件还在处理中，稍后再预览就会显示提取正文。";
    const params = new URLSearchParams({
      pin: "1",
      location_id: item.location_id,
      name: item.name,
      path: item.path,
      ext: (item.ext || "").toLowerCase(),
    });
    if (hint) params.set("hint", hint);
    try {
      const { WebviewWindow } = await import("@tauri-apps/api/webviewWindow");
      const existing = await WebviewWindow.getByLabel(PIN_LABEL);
      if (existing) {
        // 窗口已在：让它换目标并重新加载，比新建一个快得多。
        const { emit } = await import("@tauri-apps/api/event");
        await emit(PIN_TARGET_EVENT, {
          name: item.name,
          location_id: item.location_id,
          path: item.path,
          ext: (item.ext || "").toLowerCase(),
          hint,
        });
        await existing.show().catch(() => undefined);
        await existing.setFocus().catch(() => undefined);
        return;
      }
      void new WebviewWindow(PIN_LABEL, {
        url: `index.html?${params.toString()}`,
        width: PIN_BASE_W,
        height: PIN_BASE_H,
        minWidth: 300,
        minHeight: 220,
        decorations: false,
        transparent: true,
        alwaysOnTop: true,
        skipTaskbar: true,
        shadow: false,
        resizable: true,
        focus: false,
      });
    } catch (err) {
      showFlash(err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <div className="sprite-panel-window" onContextMenu={(e) => e.preventDefault()}>
      <section
        className={`sprite-panel standalone${dragging ? " dragging" : ""}`}
        aria-label="最近收集"
        // HTML5 拖放兜底：原生 onDragDropEvent 因窗口合成层/隐藏预创建而失效时，
        // 这条仍能收到文件（Electron/Tauri 会把 OS 拖放转成 drop 事件）。
        onDragOver={(event) => {
          event.preventDefault();
          event.dataTransfer.dropEffect = "copy";
          if (!dragging) setDragging(true);
        }}
        onDragLeave={(event) => {
          if (event.currentTarget.contains(event.relatedTarget as Node)) return;
          setDragging(false);
        }}
        onDrop={(event) => {
          event.preventDefault();
          setDragging(false);
          const paths = Array.from(event.dataTransfer.files)
            .map((file) => (file as File & { path?: string }).path)
            .filter((path): path is string => Boolean(path));
          if (paths.length) void handleDrop(paths);
        }}
      >
        <header onPointerDown={startDrag}>
          <div>
            <strong>{term ? "知识库检索" : "最近收集"}</strong>
            <span>
              {flash || (dragging
                ? "松开即可收进收件箱"
                : term ? (searching ? "正在检索…" : "最多显示 8 条，点击贴屏预览")
                : loading
                  ? "读取中…"
                  : recent.length ? `${recent.length} 个文件` : "还没有收集")}
            </span>
          </div>
          <button className="sprite-close" onClick={() => void closePanel()} aria-label="关闭">
            ×
          </button>
        </header>
        <input className="sprite-quick-search" type="search" aria-label="快捷检索知识库"
          placeholder="搜索知识库里的文件和正文" value={query}
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={(event) => {
            if (event.nativeEvent.isComposing) return;
            if (event.key === "Escape") setQuery("");
            if (event.key === "Enter" && term && matches[0]) void openPinnedPreview(matches[0]);
          }} />
        <div className="sprite-list">
          {term && !searching && !matches.length && (
            <p className="sprite-empty">{searchError || "知识库中没有匹配的文件。"}</p>
          )}
          {!term && !loading && recent.length === 0 && (
            <p className="sprite-empty">把图片或资料拖到小精灵或这个面板里。</p>
          )}
          {shown.map((item) => (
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
              <span className="sprite-item-time">{term ? "" : formatTime(item.collected_at)}</span>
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
    </div>
  );
}
