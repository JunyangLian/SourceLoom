import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { api, type Activity } from "./api";
import { recentLocations } from "./activity";
import { isTauri } from "./tauri";
import logoMark from "./assets/sourceloom-mark.svg";
import LibraryView from "./views/LibraryView";
import InboxView from "./views/InboxView";
import SpriteManagerView from "./views/SpriteManagerView";
import SettingsView from "./views/SettingsView";
import SmartSearchView from "./views/SmartSearchView";
import SearchView from "./views/SearchView";
import TranslationView from "./views/TranslationView";
import Icon, { type IconName } from "./Icon";
import PersonalAgentEntry from "./personal-agent/Entry";

export type View = "search" | "smart" | "library" | "inbox" | "translation" | "sprite" | "personal-agent" | "settings";

const SIDEBAR_COLLAPSED_KEY = "shiyuan.sidebar.collapsed";

const NAV: { key: View; label: string; hint: string; icon: IconName }[] = [
  { key: "search", label: "检索", hint: "全文 · 证据定位", icon: "search" },
  { key: "smart", label: "智能检索", hint: "多条件 · 找原文", icon: "chat" },
  { key: "library", label: "知识库", hint: "放入 · 解析 · 打开", icon: "library" },
  { key: "inbox", label: "收件箱", hint: "待处理 · 入库", icon: "inbox" },
  { key: "sprite", label: "小精灵", hint: "显示 · 位置", icon: "spark" },
  { key: "personal-agent", label: "Personal Agent", hint: "接续任务 · 交接", icon: "personal-agent" },
  { key: "settings", label: "设置", hint: "更新 · 存储 · 模型", icon: "settings" },
];

const VIEW_KEYS = new Set<string>([...NAV.map((item) => item.key), "translation"]);

export default function App() {
  const [view, setView] = useState<View>(() => {
    // 小精灵重建主窗口时会带上 ?view=inbox / ?view=sprite，直接落到对应页面。
    const requested = new URLSearchParams(window.location.search).get("view");
    return requested && VIEW_KEYS.has(requested) ? (requested as View) : "search";
  });
  const [seed, setSeed] = useState<{ text: string; sourceId: string }>();
  const [visited, setVisited] = useState<Set<View>>(() => new Set([view]));
  const [online, setOnline] = useState<boolean | null>(null);
  const [version, setVersion] = useState("");
  const [sidebarCollapsed, setSidebarCollapsed] = useState(
    () => window.localStorage.getItem(SIDEBAR_COLLAPSED_KEY) === "1",
  );
  const [activity, setActivity] = useState<Activity>({ pending: 0, updates: 0, recent: [] });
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

  useEffect(() => {
    if (!online) return;
    let alive = true;
    const refresh = () => {
      void api.activity(recentLocations()).then((data) => {
        if (alive) setActivity(data);
      }).catch(() => undefined);
    };
    refresh();
    const timer = window.setInterval(refresh, 15000);
    window.addEventListener("shiyuan:activity", refresh);
    window.addEventListener("focus", refresh);
    return () => {
      alive = false;
      window.clearInterval(timer);
      window.removeEventListener("shiyuan:activity", refresh);
      window.removeEventListener("focus", refresh);
    };
  }, [online, view]);

  const counts: Partial<Record<View, number>> = { library: activity.updates, inbox: activity.pending };
  const coreStatusText =
    online === null ? "连接本地核心…" : online ? "本地核心已就绪" : "本地核心未启动";
  const statusTone = online ? "ok" : online === false ? "bad" : "";
  const versionTag = `v${version || "0.13.0"}`;

  const pages: { key: View; node: ReactNode }[] = [
    { key: "search", node: <SearchView ready={online === true} active={view === "search"}
        activity={activity} navigate={changeView} onSmart={(text, sourceId) => {
          setSeed({ text, sourceId }); changeView("smart");
        }} /> },
    { key: "smart", node: <SmartSearchView active={view === "smart"} ready={online === true} seed={seed} onSettings={() => changeView("settings")} /> },
    { key: "library", node: <LibraryView ready={online === true} visible={view === "library"} /> },
    { key: "inbox", node: <InboxView ready={online === true} visible={view === "inbox"} /> },
    {
      key: "translation",
      node: (
        <TranslationView
          ready={online === true}
          visible={view === "translation"}
          onBack={() => changeView("search")}
        />
      ),
    },
    { key: "sprite", node: <SpriteManagerView /> },
    { key: "personal-agent", node: <PersonalAgentEntry active={view === "personal-agent"} ready={online === true} /> },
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
          {NAV.map((item) => {
            const isSettings = item.key === "settings";
            const itemTitle = isSettings
              ? `${item.label} · ${coreStatusText} · ${versionTag} · 默认离线`
              : counts[item.key]
                ? `${item.label} · ${counts[item.key]} 项待处理`
                : item.key === "personal-agent" ? "Personal Agent（Beta）" : item.label;
            return (
              <button
                key={item.key}
                className={`nav-item${isSettings ? " nav-item-settings" : ""}${view === item.key ? " active" : ""}`}
                aria-current={view === item.key ? "page" : undefined}
                onClick={() => changeView(item.key)}
                title={itemTitle}
                aria-label={item.key === "personal-agent" ? itemTitle : undefined}
              >
                <span className="nav-icon" aria-hidden="true">
                  <Icon name={item.icon} size={18} />
                  {isSettings && <span className={`nav-icon-dot ${statusTone}`} />}
                </span>
                {isSettings ? (
                  <span className="nav-text">
                    <span className="nav-label-row">
                      <span className="nav-label">{item.label}</span>
                      <span className="nav-version">{versionTag}</span>
                    </span>
                    <span className="nav-hint nav-status-hint">
                      <span className={`status-dot ${statusTone}`} />
                      <span>{coreStatusText} · 默认离线</span>
                    </span>
                  </span>
                ) : (
                  <span className="nav-text">
                    {item.key === "personal-agent" ? (
                      <span className="nav-label-row">
                        <span className="nav-label">{item.label}</span>
                        <span className="nav-version">Beta</span>
                      </span>
                    ) : <span className="nav-label">{item.label}</span>}
                    <span className="nav-hint">{item.hint}</span>
                  </span>
                )}
                {!!counts[item.key] && <span className="nav-count">{counts[item.key]}</span>}
              </button>
            );
          })}
        </nav>
      </aside>

      <main className="main" ref={mainRef} onScroll={rememberScroll}>
        {pages
          .filter((page) => visited.has(page.key))
          .map((page) => (
            <div key={page.key} className={page.key === "smart" ? "page smart-page" : "page"} hidden={view !== page.key}>
              {page.node}
            </div>
          ))}
      </main>
    </div>
  );
}
