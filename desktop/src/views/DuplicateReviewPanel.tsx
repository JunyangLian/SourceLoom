import { useCallback, useEffect, useState } from "react";
import { api, formatSize, formatTime } from "../api";
import type { DuplicateGroup } from "../api";
import ConfirmDialog from "./ConfirmDialog";

// 一次最多看 50 组，避免大库一次性渲染过多分组；其余按需加载。
const PAGE_SIZE = 50;

interface Props {
  sourceId?: string;
  ready?: boolean;
  onNotify?: (text: string, tone?: "info" | "error") => void;
  onCount?: (count: number) => void;
  onChanged?: () => void;
}

export default function DuplicateReviewPanel({
  sourceId,
  ready = true,
  onNotify,
  onCount,
  onChanged,
}: Props) {
  const [groups, setGroups] = useState<DuplicateGroup[]>([]);
  const [choices, setChoices] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [total, setTotal] = useState(0);
  const [busy, setBusy] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<{
    group: DuplicateGroup;
    keepItem: DuplicateGroup["items"][number] | undefined;
  } | null>(null);

  const notify = (text: string, tone: "info" | "error" = "info") => {
    onNotify?.(text, tone);
  };

  const adopt = (items: DuplicateGroup[]) => {
    setGroups(items);
    setChoices((current) => {
      const next = { ...current };
      for (const group of items) {
        if (!next[group.signature]) {
          next[group.signature] = group.items[0]?.asset_id ?? "";
        }
      }
      return next;
    });
  };

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const data = await api.duplicates(PAGE_SIZE, 0, sourceId);
      adopt(data.items);
      setTotal(data.count);
      onCount?.(data.count);
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), "error");
    } finally {
      setLoading(false);
    }
  }, [sourceId]);

  const loadMore = async () => {
    setLoadingMore(true);
    try {
      const data = await api.duplicates(PAGE_SIZE, groups.length, sourceId);
      const seen = new Set(groups.map((group) => group.signature));
      adopt([...groups, ...data.items.filter((group) => !seen.has(group.signature))]);
      setTotal(data.count);
      onCount?.(data.count);
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), "error");
    } finally {
      setLoadingMore(false);
    }
  };

  useEffect(() => {
    if (!ready) return;
    void load();
  }, [load, ready]);

  const decide = async (group: DuplicateGroup, decision: "keep_all" | "keep_one") => {
    const keepAssetId = choices[group.signature] || group.items[0]?.asset_id;
    const keepItem = group.items.find((item) => item.asset_id === keepAssetId);
    setBusy(group.signature);
    try {
      const result = await api.decideDuplicates(
        group.signature, decision, keepAssetId, sourceId);
      notify(
        decision === "keep_all"
          ? `已全部保留这 ${group.items.length} 个文件，之后不再询问这一组。`
          : `已保留「${keepItem?.name ?? "选中文件"}」，移除 ${result.removed} 个重复文件` +
            (result.deleted_files ? `，删除 ${result.deleted_files} 个拾源副本。` : "。"),
      );
      await load();
      onChanged?.();
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), "error");
    } finally {
      setBusy(null);
      setConfirming(null);
    }
  };

  return (
    <section className="panel duplicate-panel" aria-label="疑似重复文件">
      <div className="panel-head">
        <div>
          <h2>疑似重复文件</h2>
          <p className="muted small-text">
            本知识库里内容几乎相同的文件会归到一组。
            可以全部保留，也可以只保留一份——多余的拾源副本会被删除，你的原文件不受影响。
          </p>
        </div>
        <button className="ghost small" disabled={loading} onClick={() => void load()}>
          {loading ? "检查中…" : "重新检查"}
        </button>
      </div>

      {!loading && groups.length === 0 ? (
        <p className="muted small-text">
          没有发现高度相似的文件。新放入的文件解析完成后会自动再检查。
        </p>
      ) : null}

      {groups.map((group) => (
        <div className="dup-group" key={group.signature}>
          <div className="dup-group-head">
            <strong>
              {group.reason === "identical" ? "内容完全相同" : "内容高度相似"}
            </strong>
            <span className="muted small-text">
              相似度 {Math.round(group.similarity * 100)}% · {group.items.length} 个文件
            </span>
          </div>
          <div className="dup-items">
            {group.items.map((item) => (
              <label
                key={item.asset_id}
                className={
                  `dup-item${choices[group.signature] === item.asset_id ? " active" : ""}`
                }
              >
                <input
                  type="radio"
                  name={`keep-${group.signature}`}
                  checked={choices[group.signature] === item.asset_id}
                  onChange={() =>
                    setChoices((current) => ({
                      ...current,
                      [group.signature]: item.asset_id,
                    }))
                  }
                />
                <span className="inventory-file-main">
                  <span className="inventory-file-name" title={item.path}>{item.name}</span>
                  <span className="inventory-file-path" title={item.path}>
                    {item.source_label} · {item.path}
                  </span>
                </span>
                <span className="inventory-file-meta">
                  {formatSize(item.size)} · {formatTime(item.date)}
                  {item.chars ? ` · ${item.chars} 字` : ""}
                </span>
                <span className="chip subtle">
                  {item.managed ? "拾源副本" : "引用原文件"}
                </span>
              </label>
            ))}
          </div>
          <div className="panel-actions">
            <button
              className="ghost small"
              disabled={busy === group.signature}
              onClick={() => void decide(group, "keep_all")}
            >
              全部保留
            </button>
            <button
              className="ghost small danger"
              disabled={busy === group.signature}
              onClick={() => {
                const keepAssetId = choices[group.signature] || group.items[0]?.asset_id;
                setConfirming({
                  group,
                  keepItem: group.items.find((item) => item.asset_id === keepAssetId),
                });
              }}
            >
              只保留一份
            </button>
            <span className="muted small-text">
              选中的文件会保留，其余从本知识库移出
            </span>
          </div>
        </div>
      ))}

      {groups.length < total && (
        <button
          className="ghost small"
          disabled={loadingMore}
          onClick={() => void loadMore()}
        >
          {loadingMore ? "加载中…" : `加载更多（还有 ${total - groups.length} 组）`}
        </button>
      )}

      {confirming && (
        <ConfirmDialog
          title="只保留一份重复文件"
          name={confirming.keepItem?.name ?? "选中的文件"}
          path={confirming.keepItem?.path}
          description="同一组里其余文件会从本知识库移出；拾源自己保存的副本会被删除，你的原始文件不受影响。"
          confirmLabel="保留这一份"
          busyLabel="处理中…"
          busy={busy === confirming.group.signature}
          onCancel={() => {
            if (!busy) setConfirming(null);
          }}
          onConfirm={() => void decide(confirming.group, "keep_one")}
        />
      )}
    </section>
  );
}
