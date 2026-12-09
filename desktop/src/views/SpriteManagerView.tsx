import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import Icon from "../Icon";
import { isTauri } from "../tauri";
import {
  clampToMonitors,
  defaultPosition,
  presetPosition,
  type MonitorInfo,
  type Point,
} from "../spritePrefs";
import {
  DEFAULT_AVATAR,
  SPRITE_AVATARS,
  SpriteAvatar,
  isSpriteAvatar,
  type SpriteAvatarId,
} from "../spriteAvatars";
import Toast from "./Toast";

type Preset = "right-bottom" | "left-bottom" | "right-top" | "left-top" | "center";

const PRESETS: { key: Preset; label: string }[] = [
  { key: "right-bottom", label: "右下角" },
  { key: "left-bottom", label: "左下角" },
  { key: "right-top", label: "右上角" },
  { key: "left-top", label: "左上角" },
  { key: "center", label: "屏幕中央" },
];

async function spriteWindow() {
  const { WebviewWindow } = await import("@tauri-apps/api/webviewWindow");
  return WebviewWindow.getByLabel("sprite");
}

/** 通知小精灵窗口“用户是主动显示还是隐藏”，切屏校正据此决定是否恢复显示。 */
async function emitSpriteVisible(visible: boolean) {
  if (!isTauri()) return;
  try {
    const { emit } = await import("@tauri-apps/api/event");
    await emit("shiyuan:sprite-visible", visible);
  } catch {
    /* 事件失败不影响显示/隐藏本身 */
  }
}

/** 通知小精灵窗口立即换形象（不必重启窗口）。 */
async function emitSpriteAvatar(id: SpriteAvatarId) {
  if (!isTauri()) return;
  try {
    const { emit } = await import("@tauri-apps/api/event");
    await emit("shiyuan:sprite-avatar", id);
  } catch {
    /* 事件失败时小精灵会在下次启动时读到新配置 */
  }
}

export default function SpriteManagerView() {
  const [supported, setSupported] = useState(isTauri());
  const [ready, setReady] = useState(!isTauri());
  const [visible, setVisible] = useState(true);
  const [position, setPosition] = useState<Point | null>(null);
  const [monitor, setMonitor] = useState<MonitorInfo | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [avatar, setAvatar] = useState<SpriteAvatarId>(DEFAULT_AVATAR);

  const refresh = useCallback(async () => {
    if (!isTauri()) return;
    try {
      const { availableMonitors, currentMonitor, primaryMonitor } =
        await import("@tauri-apps/api/window");
      const [monitors, current, primary, win] = await Promise.all([
        availableMonitors(),
        currentMonitor(),
        primaryMonitor(),
        spriteWindow(),
      ]);
      if (!win) {
        setSupported(false);
        setError("没有找到小精灵窗口，请重新启动桌面端。");
        return;
      }
      setMonitor((current ?? primary ?? monitors[0] ?? null) as MonitorInfo | null);
      const pos = await win.outerPosition();
      const clamped = clampToMonitors({ x: pos.x, y: pos.y }, monitors as MonitorInfo[]);
      if (clamped.moved) {
        const { PhysicalPosition } = await import("@tauri-apps/api/window");
        await win.setPosition(new PhysicalPosition(clamped.point.x, clamped.point.y));
        await api.saveSpriteWindow(clamped.point).catch(() => undefined);
        setNote("原来的位置已不在任何屏幕上，已移回可见区域。");
      }
      setPosition(clamped.point);
      setVisible(await win.isVisible());
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setReady(true);
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  // 读取已保存的小精灵形象。
  useEffect(() => {
    if (!isTauri()) return;
    void api
      .spriteWindow()
      .then((state) => {
        if (isSpriteAvatar(state.appearance)) setAvatar(state.appearance);
      })
      .catch(() => undefined);
  }, []);

  const pickAvatar = useCallback(async (id: SpriteAvatarId) => {
    setError(null);
    setNote(null);
    const previous = avatar;
    setAvatar(id); // 乐观更新，预览立即切换
    try {
      await api.saveSpriteWindow({ appearance: id });
      await emitSpriteAvatar(id);
      const found = SPRITE_AVATARS.find((item) => item.id === id);
      setNote(`已换成${found?.label ?? "新形象"}。`);
    } catch (err) {
      setAvatar(previous);
      setError(err instanceof Error ? err.message : String(err));
    }
  }, [avatar]);

  useEffect(() => {
    if (!note) return undefined;
    const timer = window.setTimeout(() => setNote(null), 2600);
    return () => window.clearTimeout(timer);
  }, [note]);

  const applyPoint = useCallback(async (point: Point, message: string) => {
    if (!isTauri()) return;
    setBusy(message);
    setError(null);
    setNote(null);
    try {
      const { PhysicalPosition } = await import("@tauri-apps/api/window");
      const win = await spriteWindow();
      if (!win) throw new Error("小精灵窗口未运行");
      await win.setPosition(new PhysicalPosition(point.x, point.y));
      await api.saveSpriteWindow({ x: point.x, y: point.y });
      setPosition(point);
      setNote(message);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  }, []);

  const moveTo = async (preset: Preset) => {
    if (!monitor) return;
    await applyPoint(presetPosition(monitor, preset), "位置已更新，重启后仍会恢复。");
  };

  const restoreDefault = async () => {
    if (!monitor) return;
    await applyPoint(defaultPosition(monitor), "已恢复默认位置（右下角）。");
  };

  const toggleVisible = async () => {
    if (!isTauri()) return;
    const next = !visible;
    setBusy(next ? "显示中…" : "隐藏中…");
    setError(null);
    setNote(null);
    try {
      const win = await spriteWindow();
      if (!win) throw new Error("小精灵窗口未运行");
      if (next) {
        const { availableMonitors, PhysicalPosition } = await import("@tauri-apps/api/window");
        const monitors = await availableMonitors();
        const current = position ?? (monitor ? defaultPosition(monitor) : null);
        if (current) {
          const clamped = clampToMonitors(current, monitors as MonitorInfo[]);
          await win.setPosition(new PhysicalPosition(clamped.point.x, clamped.point.y));
          await api.saveSpriteWindow({ x: clamped.point.x, y: clamped.point.y, visible: true });
          setPosition(clamped.point);
        } else {
          await api.saveSpriteWindow({ visible: true });
        }
        await win.show();
        await emitSpriteVisible(true);
        setVisible(true);
        setNote("小精灵已显示在桌面上。");
      } else {
        await api.saveSpriteWindow({ visible: false });
        await win.hide();
        await emitSpriteVisible(false);
        setVisible(false);
        setNote("小精灵已隐藏；随时可以在这里重新显示。");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="view">
      <header className="view-head view-head-stack">
        <div>
          <p className="eyebrow">桌面悬浮窗</p>
          <h1>小精灵</h1>
          <p className="sub">
            小精灵负责桌面随手收集。这里可以显示或隐藏它、选择停靠位置，或恢复默认位置；
            设置会立即生效，并在重启后恢复。
          </p>
        </div>
      </header>

      <Toast text={error} tone="error" />
      {note && <div className="sprite-toast" role="status">{note}</div>}

      {!supported ? (
        <div className="notice">
          当前是浏览器预览模式，窗口控制只在桌面端可用。
        </div>
      ) : (
        <>
          <section className="panel inventory-panel">
            <div className="inventory-panel-head">
              <h3>小精灵形象</h3>
              <span className="muted small-text">切换后立即生效</span>
            </div>
            <div className="sprite-avatar-grid">
              {SPRITE_AVATARS.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  className={`sprite-avatar-card${avatar === item.id ? " active" : ""}`}
                  aria-pressed={avatar === item.id}
                  onClick={() => void pickAvatar(item.id)}
                >
                  <span className="sprite-avatar-art" aria-hidden="true">
                    <SpriteAvatar id={item.id} />
                  </span>
                  <strong>{item.label}</strong>
                  <span className="muted small-text">{item.hint}</span>
                </button>
              ))}
            </div>
            <p className="muted small-text">
              三只小精灵行为一致：静止时会轻轻浮动和眨眼，被拖动时迈小碎步，
              把文件拖到它身上会张嘴吞下。
            </p>
          </section>

          <section className="panel inventory-panel">
            <div className="inventory-panel-head">
              <h3>显示状态</h3>
              <span className={`chip ${visible ? "ok" : "warn"}`}>
                {visible ? "正在显示" : "已隐藏"}
              </span>
            </div>
            <p className="muted small-text" style={{ marginTop: 0 }}>
              {position
                ? `当前位置：(${position.x}, ${position.y})`
                : "正在读取小精灵位置…"}
            </p>
            <div className="chip-row">
              <button
                className="primary small"
                disabled={!ready || busy !== null}
                onClick={() => void toggleVisible()}
              >
                <Icon name={visible ? "settings" : "spark"} size={15} />
                {visible ? "隐藏小精灵" : "显示小精灵"}
              </button>
              <button
                className="ghost small"
                disabled={!ready || busy !== null}
                onClick={() => void refresh()}
              >
                重新检查屏幕
              </button>
            </div>
          </section>

          <section className="panel inventory-panel">
            <div className="inventory-panel-head">
              <h3>屏幕位置</h3>
              <span className="muted small-text">按主屏幕/当前屏幕计算</span>
            </div>
            <div className="chip-row">
              {PRESETS.map((preset) => (
                <button
                  key={preset.key}
                  className="ghost small"
                  disabled={!ready || busy !== null}
                  onClick={() => void moveTo(preset.key)}
                >
                  {preset.label}
                </button>
              ))}
              <button
                className="primary small"
                disabled={!ready || busy !== null}
                onClick={() => void restoreDefault()}
              >
                恢复默认位置
              </button>
            </div>
            <p className="muted small-text">
              屏幕断开或分辨率变化后，小精灵会自动回到可见区域；也可以点「重新检查屏幕」立即校正。
            </p>
          </section>
        </>
      )}
    </div>
  );
}
