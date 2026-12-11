import {
  useEffect, useLayoutEffect, useRef, useState, type CSSProperties,
} from "react";
import { api, type FacsimilePage, type FacsimileStatus } from "../api";

const PAGE_GAP = 14;
/** 并排对照所需的最小宽度；更窄时（贴屏窗口）上下排列。 */
const SIDE_BY_SIDE_WIDTH = 720;
const MAX_SCALE = 1.25;
/** 版式分析与翻译结束时核心上报的进度；其后由界面按已取回的页面图补到 100%。 */
const PAGE_PERCENT_START = 95;
const NO_PAGES: FacsimilePage[] = [];

/** 译文块字号二分缩小，直到放得进原文字框。 */
function fitBlocks(root: HTMLElement) {
  root.querySelectorAll<HTMLElement>(".fx-block").forEach((block) => {
    const maxSize = Number(block.dataset.size || 12);
    const overflows = () => block.scrollHeight > block.clientHeight + 0.6
      || block.scrollWidth > block.clientWidth + 0.6;
    let low = 4;
    let high = maxSize;
    block.style.fontSize = `${maxSize}px`;
    if (!overflows()) return;
    let best = low;
    for (let step = 0; step < 12; step += 1) {
      const middle = (low + high) / 2;
      block.style.fontSize = `${middle}px`;
      if (overflows()) {
        high = middle;
      } else {
        best = middle;
        low = middle;
      }
    }
    block.style.fontSize = `${best}px`;
  });
}

/** 版式还原译文：左原页、右译文页，译文按原坐标覆盖在去字底图上。 */
export default function DocumentFacsimile({ locationId }: { locationId: string }) {
  const [status, setStatus] = useState<FacsimileStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const [loaded, setLoaded] = useState<{
    pages: FacsimilePage[];
    urls: Record<string, string>;
  } | null>(null);
  const [width, setWidth] = useState(0);
  const [generated, setGenerated] = useState(0);
  const [poll, setPoll] = useState(0);
  const rootRef = useRef<HTMLDivElement>(null);

  const pages = status?.state === "done" ? status.pages : NO_PAGES;
  const images = loaded && loaded.pages === pages ? loaded.urls : {};
  const ready = pages.length > 0 && Object.keys(images).length === pages.length * 2;

  // 切换文档时清掉上一份的状态
  useEffect(() => {
    setStatus(null);
    setError(null);
  }, [locationId]);

  // 进度轮询：打开视图、点击翻译或每次轮询后重新读取
  useEffect(() => {
    let alive = true;
    let timer = 0;
    api.documentFacsimile(locationId)
      .then((data) => {
        if (!alive) return;
        setStatus(data);
        if (data.state === "running") {
          timer = window.setTimeout(() => setPoll((count) => count + 1), 1500);
        }
      })
      .catch((err) => {
        if (alive) setError(err instanceof Error ? err.message : String(err));
      });
    return () => {
      alive = false;
      window.clearTimeout(timer);
    };
  }, [locationId, poll]);

  // 译文完成后取每页的原页图与去字底图
  useEffect(() => {
    if (pages.length === 0) return undefined;
    let alive = true;
    const urls: Record<string, string> = {};
    setGenerated(0);
    Promise.all(pages.flatMap((page) => (["orig", "bg"] as const).map(async (kind) => {
      const blob = await api.documentFacsimilePage(locationId, page.number, kind);
      if (alive) {
        urls[`${kind}-${page.number}`] = URL.createObjectURL(blob);
        setGenerated((count) => count + 1);
      }
    })))
      .then(() => {
        if (alive) setLoaded({ pages, urls });
      })
      .catch((err) => {
        if (alive) setError(err instanceof Error ? err.message : String(err));
      });
    return () => {
      alive = false;
      Object.values(urls).forEach((url) => URL.revokeObjectURL(url));
    };
  }, [locationId, pages]);

  // 按容器宽度缩放页面
  useEffect(() => {
    const element = rootRef.current;
    if (!element) return undefined;
    const update = () => setWidth(element.clientWidth);
    update();
    if (typeof ResizeObserver === "undefined") return undefined;
    const observer = new ResizeObserver(update);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  useLayoutEffect(() => {
    if (rootRef.current) fitBlocks(rootRef.current);
  }, [pages]);

  const start = async () => {
    setStarting(true);
    try {
      setStatus(await api.startDocumentFacsimile(locationId));
      setError(null);
      setPoll((count) => count + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setStarting(false);
    }
  };

  const sideBySide = width >= SIDE_BY_SIDE_WIDTH;
  // 进度：版式分析、翻译由核心上报；译文生成后按已取回的页面图补足最后一段
  const generating = status?.state === "done" && pages.length > 0 && !ready && !error;
  const percent = status?.state === "running"
    ? (status.percent
      ?? (status.total > 0 ? Math.round((status.done / status.total) * 100) : 0))
    : generating
      ? PAGE_PERCENT_START + Math.round(
        (generated / (pages.length * 2)) * (100 - PAGE_PERCENT_START),
      )
      : 0;
  const progressText = starting
    ? "正在启动…"
    : status?.state === "running"
      ? (status.stage === "translate"
        ? `正在翻译 ${status.done}/${status.total}`
        : (status.total > 0
          ? `正在分析版式 ${status.done}/${status.total} 页`
          : "正在分析版式…"))
      : generating
        ? `正在生成页面 ${generated}/${pages.length * 2}`
        : "";

  return (
    <div className="fx-root" ref={rootRef}>
      {error && <div className="alert error">{error}</div>}
      {status?.state === "error" && (
        <div className="alert error">{status.message}</div>
      )}
      {(starting || status?.state === "running" || generating) && (
        <div className="fx-progress">
          <div className="fx-progress-head">
            <strong>{progressText}</strong>
            <span className="fx-percent">{percent}%</span>
          </div>
          <div className="progress-bar" role="progressbar" aria-valuenow={percent}
            aria-valuemin={0} aria-valuemax={100}>
            <span style={{ width: `${percent}%` }} />
          </div>
        </div>
      )}
      {status && status.state !== "running" && !starting && !generating && (
        status.state === "done" ? (
          <div className="fx-toolbar">
            <span className="muted small-text">
              已生成 {status.translated_pages} / {status.page_count} 页译文，参考文献列表、作者行等保留原文；悬停译文可查看原文。
            </span>
          </div>
        ) : (
          <div className="empty fx-empty">
            {status.state === "idle" && (
              <>
                <div className="empty-title">还没有版式译文</div>
                <p>翻译整篇后，会按原版式逐页生成中文对照；参考文献、作者行等保留原文。</p>
              </>
            )}
            <button className="primary" onClick={() => void start()}>
              翻译整篇（共 {status.page_count} 页）
            </button>
          </div>
        )
      )}
      {!status && !error && <p className="muted small-text">正在读取…</p>}
      {pages.map((page) => {
        const available = sideBySide ? (width - PAGE_GAP) / 2 : width;
        const scale = Math.min(MAX_SCALE, available / page.width);
        const slotStyle = {
          width: page.width * scale,
          height: page.height * scale,
        };
        // 页面保持原始尺寸（pt 即 px），整体缩放到插槽大小
        const pageStyle: CSSProperties = {
          width: page.width,
          height: page.height,
          transform: `scale(${scale})`,
        };
        return (
          <section
            key={page.number}
            className={`fx-row${sideBySide ? "" : " fx-stacked"}`}
            data-page={page.number}
          >
            <figure className="fx-pane">
              <figcaption>第 {page.number} 页 · 原文</figcaption>
              <div className="fx-slot" style={slotStyle}>
                <div className="fx-page" style={pageStyle}>
                  <img src={images[`orig-${page.number}`]} alt={`第 ${page.number} 页原文`} />
                </div>
              </div>
            </figure>
            <figure className="fx-pane">
              <figcaption>第 {page.number} 页 · 中文译文</figcaption>
              <div className="fx-slot" style={slotStyle}>
                <div className="fx-page" style={pageStyle}>
                  <img src={images[`bg-${page.number}`]} alt="" />
                  {page.units.map((unit, unitIndex) => unit.items.map((item, itemIndex) => {
                    const [x0, y0, x1, y1] = item.rect;
                    const superscript = Boolean(item.mark)
                      && item.text.startsWith(item.mark);
                    return (
                      <div
                        key={`${unitIndex}-${itemIndex}`}
                        className="fx-block"
                        data-size={unit.size}
                        title={item.orig}
                        style={{
                          left: x0,
                          top: y0,
                          width: x1 - x0,
                          height: y1 - y0,
                          color: unit.color,
                          fontWeight: unit.bold ? 700 : undefined,
                          textAlign: unit.align as CSSProperties["textAlign"],
                          textIndent: item.indent || undefined,
                        }}
                      >
                        {superscript && <sup>{item.mark}</sup>}
                        {item.text.slice(superscript ? item.mark.length : 0)}
                      </div>
                    );
                  }))}
                </div>
              </div>
            </figure>
          </section>
        );
      })}
    </div>
  );
}
