import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { api } from "./api";
import { isTauri } from "./tauri";
import logoMark from "./assets/sourceloom-mark.svg";
import LibraryView from "./views/LibraryView";
import InboxView from "./views/InboxView";
import RedactionView from "./views/RedactionView";
import SpriteManagerView from "./views/SpriteManagerView";
import SettingsView from "./views/SettingsView";
import SearchView from "./views/SearchView";
import TranslationView from "./views/TranslationView";
import Icon, { type IconName } from "./Icon";

export type View = "search" | "library" | "inbox" | "redaction" | "translation" | "sprite" | "settings";

const SIDEBAR_COLLAPSED_KEY = "shiyuan.sidebar.collapsed";

const NAV: { key: View; label: string; hint: string; icon: IconName }[] = [
  { key: "search", label: "检索", hint: "全文 · 证据定位", icon: "search" },
  { key: "library", label: "知识库", hint: "放入 · 解析 · 打开", icon: "library" },
  { key: "inbox", label: "收件箱", hint: "待处理 · 入库", icon: "inbox" },
  { key: "redaction", label: "脱敏", hint: "占位符 · 一键还原", icon: "shield" },
  { key: "translation", label: "翻译", hint: "离线 · 中英互译", icon: "globe" },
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
  const [visited, setVisited] = useState<Set<View>>(() => new Set([view]));
  const [online, setOnline] = useState<boolean | null>(null);
  const [version, setVersion] = useState("");
  const [sidebarCollapsed, setSidebarCollapsed] = useState(
    () => window.localStorage.getItem(SIDEBAR_COLLAPSED_KEY) === "1",
  );
  const [translationSeed, setTranslationSeed] = useState<
    { text: string; title: string; key: number } | null
  >(null);
  const mainRef = useRef<HTMLElement>(null);
  // 每个页面各自记住滚动位置，切回来时恢复。
  const scrollMemory = useRef<Partial<Record<View, number>>>({});

  const changeView = (next: View) => {
    setView(next);
    setVisited((current) => (current.has(next) ? current : new Set(current).add(next)));
  };

  // 页面保活：访问过的页面只隐藏不卸载，切回去不重新加载，输入与选中状态都还在。
  useLayoutEffect(() => {
    if (mainRef.current) mainRef.current.scrollTop = scrollMemory.current[view] ?? 0;
  }, [view]);

  const rememberScroll = () => {
    if (mainRef.current) scrollMemory.current[view] = mainRef.current.scrollTop;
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

  const pages: { key: View; node: ReactNode }[] = [
    { key: "search", node: <SearchView ready={online === true} /> },
    { key: "library", node: <LibraryView ready={online === true} visible={view === "library"} /> },
    { key: "inbox", node: <InboxView ready={online === true} visible={view === "inbox"} /> },
    {
      key: "redaction",
      node: (
        <RedactionView
          ready={online === true}
          onTranslate={(text, title) => {
            setTranslationSeed({ text, title, key: Date.now() });
            changeView("translation");
          }}
        />
      ),
    },
    {
      key: "translation",
      node: (
        <TranslationView
          ready={online === true}
          seed={translationSeed}
          visible={view === "translation"}
        />
      ),
    },
    { key: "sprite", node: <SpriteManagerView /> },
    { key: "settings", node: <SettingsView ready={online === true} /> },
  ];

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
              aria-current={view === item.key ? "page" : undefined}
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
            <div className="foot-sub">v{version || "0.6.0"} · 默认离线</div>
          </div>
        </div>
      </aside>

      <main className="main" ref={mainRef} onScroll={rememberScroll}>
        {pages
          .filter((page) => visited.has(page.key))
          .map((page) => (
            <div key={page.key} className="page" hidden={view !== page.key}>
              {page.node}
            </div>
          ))}
      </main>
    </div>
  );
}
