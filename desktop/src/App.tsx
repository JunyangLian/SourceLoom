import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import { isTauri } from "./tauri";
import logoMark from "./assets/sourceloom-mark.svg";
import LibraryView from "./views/LibraryView";
import InboxView from "./views/InboxView";
import UpdatesView from "./views/UpdatesView";
import SpriteManagerView from "./views/SpriteManagerView";
import SettingsView from "./views/SettingsView";
import SearchView from "./views/SearchView";
import Icon, { type IconName } from "./Icon";

export type View = "search" | "library" | "inbox" | "updates" | "sprite" | "settings";

const SIDEBAR_COLLAPSED_KEY = "shiyuan.sidebar.collapsed";

const NAV: { key: View; label: string; hint: string; icon: IconName }[] = [
  { key: "search", label: "检索", hint: "全文 · 证据定位", icon: "search" },
  { key: "library", label: "知识库", hint: "放入 · 解析 · 打开", icon: "library" },
  { key: "inbox", label: "收件箱", hint: "待处理 · 入库", icon: "inbox" },
  { key: "updates", label: "更新", hint: "版本 · 索引", icon: "updates" },
  { key: "sprite", label: "小精灵", hint: "显示 · 位置", icon: "spark" },
  { key: "settings", label: "设置", hint: "OCR · 模型 · 向量", icon: "settings" },
];

const VIEW_KEYS = new Set<string>(NAV.map((item) => item.key));

export default function App() {
  const [view, setView] = useState<View>(() => {
    // 小精灵重建主窗口时会带上 ?view=inbox / ?view=sprite，直接落到对应页面。
    const requested = new URLSearchParams(window.location.search).get("view");
    return requested && VIEW_KEYS.has(requested) ? (requested as View) : "search";
  });
  const [online, setOnline] = useState<boolean | null>(null);
  const [version, setVersion] = useState("");
  const [sidebarCollapsed, setSidebarCollapsed] = useState(
    () => window.localStorage.getItem(SIDEBAR_COLLAPSED_KEY) === "1",
  );
  const mainRef = useRef<HTMLElement>(null);

  const changeView = (next: View) => {
    setView(next);
    if (mainRef.current) mainRef.current.scrollTop = 0;
  };

  useEffect(() => {
    window.localStorage.setItem(SIDEBAR_COLLAPSED_KEY, sidebarCollapsed ? "1" : "0");
  }, [sidebarCollapsed]);

  // 小精灵通过 Tauri 事件请求主窗口切换页面（例如「打开收件箱」）。
  useEffect(() => {
    if (!isTauri()) return undefined;
    let alive = true;
    let unlisten: (() => void) | undefined;
    void import("@tauri-apps/api/event").then(({ listen }) =>
      listen<string>("shiyuan:navigate", (event) => {
        if (!alive) return;
        if (VIEW_KEYS.has(event.payload)) changeView(event.payload as View);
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

  useEffect(() => {
    let alive = true;
    let timer: number | undefined;
    // 核心冷启动时先快速重试，就绪后再退回 10 秒心跳；
    // 否则首屏的数据源/项目/新鲜度请求会早于核心就绪而静默失败。
    const check = async () => {
      let ok = false;
      try {
        const health = await api.health();
        if (!alive) return;
        setOnline(true);
        setVersion(health.version);
        ok = true;
      } catch {
        if (alive) setOnline(false);
      }
      if (alive) timer = window.setTimeout(check, ok ? 10000 : 2000);
    };
    void check();
    return () => {
      alive = false;
      if (timer) window.clearTimeout(timer);
    };
  }, []);

  return (
    <div className={`app${sidebarCollapsed ? " sidebar-collapsed" : ""}`}>
      <aside className="sidebar">
        <div className="brand">
          <img className="brand-mark" src={logoMark} alt="拾源 SourceLoom" title="拾源 SourceLoom" />
          <div className="brand-text">
            <div className="brand-name">拾源</div>
            <div className="brand-sub" aria-label="SourceLoom">
              <span className="brand-sub-bold">Source</span>
              <span className="brand-sub-light">Loom</span>
            </div>
          </div>
          <button
            className="sidebar-toggle"
            onClick={() => setSidebarCollapsed((value) => !value)}
            aria-label={sidebarCollapsed ? "展开导航" : "收起导航"}
            title={sidebarCollapsed ? "展开导航" : "收起导航"}
          >
            <Icon name={sidebarCollapsed ? "chevron-right" : "chevron-left"} size={16} />
          </button>
        </div>

        <nav className="nav" aria-label="主导航">
          {NAV.map((item) => (
            <button
              key={item.key}
              className={`nav-item${view === item.key ? " active" : ""}`}
              onClick={() => changeView(item.key)}
              title={item.label}
            >
              <span className="nav-icon" aria-hidden="true"><Icon name={item.icon} size={18} /></span>
              <span className="nav-text">
                <span className="nav-label">{item.label}</span>
                <span className="nav-hint">{item.hint}</span>
              </span>
            </button>
          ))}
        </nav>

        <div className="sidebar-foot">
          <span className={`status-dot ${online ? "ok" : online === false ? "bad" : ""}`} />
          <div>
            <div className="foot-line">
              {online === null ? "连接本地核心…" : online ? "本地核心已就绪" : "本地核心未启动"}
            </div>
            <div className="foot-sub">v{version || "0.4.1"} · 默认离线</div>
          </div>
        </div>
      </aside>

      <main className="main" ref={mainRef}>
        {view === "search" ? (
          <div className="page">
            <SearchView ready={online === true} />
          </div>
        ) : view === "library" ? (
          <div className="page">
            <LibraryView />
          </div>
        ) : view === "inbox" ? (
          <div className="page">
            <InboxView />
          </div>
        ) : view === "updates" ? (
          <div className="page">
            <UpdatesView />
          </div>
        ) : view === "sprite" ? (
          <div className="page">
            <SpriteManagerView />
          </div>
        ) : (
          <div className="page">
            <SettingsView />
          </div>
        )}
      </main>
    </div>
  );
}
