import { useState } from "react";
import type { PreviewTarget } from "../views/DocumentPreviewModal";
import Icon from "../Icon";
import { missingReasonLabel, refKey } from "./api";
import { refCitation } from "./brief";
import type { CandidateEvidence, CandidateResponse, SelectedReference } from "./types";

interface EvidenceReviewProps {
  selectedRefs: SelectedReference[];
  candidates: CandidateResponse | null;
  scopeUnavailable: boolean;
  ready: boolean;
  busy: boolean;
  relevanceWarning: boolean;
  replacingAssetId: string | null;
  checkedAt: string | null;
  compareAction?: React.ReactNode;
  comparePanel?: React.ReactNode;
  decisionAction?: React.ReactNode;
  decisionPanel?: React.ReactNode;
  onToggleCandidate: (cand: CandidateEvidence) => void;
  onReplaceWithCandidate: (cand: CandidateEvidence) => void;
  onStartReplace: (item: SelectedReference) => void;
  onCancelReplace: () => void;
  onRemoveRef: (item: SelectedReference) => void;
  onTogglePendingBrief: (item: SelectedReference, checked: boolean) => void;
  onRetryReview: () => void;
  onOpenPreview: (target: PreviewTarget) => void;
}

function stateBadge(state: SelectedReference["state"], ready: boolean): { label: string; cls: string } {
  if (!ready && (state === "current" || state === "pending")) {
    return { label: "核心离线 · 待重新核验", cls: "pa-badge pa-badge-warn" };
  }
  switch (state) {
    case "current":
      return { label: "版本未变", cls: "pa-badge pa-badge-ok" };
    case "pending":
      return { label: "有更新待确认", cls: "pa-badge pa-badge-warn" };
    case "changed":
      return { label: "版本已变", cls: "pa-badge pa-badge-warn" };
    case "unavailable":
      return { label: "已移除或不在范围", cls: "pa-badge pa-badge-bad" };
    case "check_failed":
      return { label: "本次未能核验", cls: "pa-badge pa-badge-bad" };
  }
}

function reasonText(reason: string | null): string {
  switch (reason) {
    case "version_changed":
      return "原知识库已确认采用新版，当前依据不能继续沿用旧摘录。";
    case "file_modified_unindexed":
      return "源文件已在磁盘修改且尚未完成重新索引。";
    case "chunk_missing":
      return "文档已重新分块，原片段标识无法对应当前位置。";
    case "excerpt_changed":
      return "当前版本同位置的摘录内容已变化。";
    case "asset_replaced":
      return "原路径已指向另一份文档资产，停止沿用原引用。";
    case "unselected":
      return "该文件已从知识库取消入库。";
    case "source_removed":
      return "任务绑定的原知识库已移除。";
    case "source_inactive":
      return "任务绑定的原知识库当前已停用。";
    case "asset_superseded":
      return "原文档已被其他版本取代。";
    case "pending_update":
      return "磁盘存在待确认更新；在知识库确认前，原版本仍可核对。";
    case "scope_mismatch":
      return "引用不属于当前任务范围。";
    default:
      return reason ? `核验状态：${reason}` : "";
  }
}

export default function EvidenceReview({
  selectedRefs,
  candidates,
  scopeUnavailable,
  ready,
  busy,
  relevanceWarning,
  replacingAssetId,
  checkedAt,
  compareAction,
  comparePanel,
  decisionAction,
  decisionPanel,
  onToggleCandidate,
  onReplaceWithCandidate,
  onStartReplace,
  onCancelReplace,
  onRemoveRef,
  onTogglePendingBrief,
  onRetryReview,
  onOpenPreview,
}: EvidenceReviewProps) {
  const [expandedOld, setExpandedOld] = useState<Record<string, boolean>>({});

  const needReview = selectedRefs.filter((item) => item.state !== "current");
  const currentRefs = selectedRefs.filter((item) => item.state === "current");
  const selectedKeys = new Set(selectedRefs.map((item) => refKey(item.ref)));

  return (
    <div className="pa-evidence-wrap">
      {!!needReview.length && (
        <section className="pa-sources pa-review-section" aria-label="需要复核的依据">
          <div className="pa-row">
            <h3>需要复核（{needReview.length}）</h3>
            {checkedAt && (
              <small>
                {ready ? "核验时间" : "上次核验时间（离线）"}：{checkedAt.slice(0, 19).replace("T", " ")}
              </small>
            )}
          </div>
          {needReview.map((item) => {
            const key = refKey(item.ref);
            const badge = stateBadge(item.state, ready);
            const msg = reasonText(item.reason);
            const showOld = !!expandedOld[key];
            return (
              <article key={key} className="pa-ref-card pa-ref-alert">
                <div className="pa-row">
                  <div className="pa-ref-title">
                    <strong>{item.current_name || item.name}</strong>
                    <span className={badge.cls}>{badge.label}</span>
                  </div>
                  <div className="pa-actions">
                    {item.state === "changed" && !scopeUnavailable && ready && (
                      <button
                        type="button"
                        className="primary small"
                        disabled={busy}
                        onClick={() => onStartReplace(item)}
                      >
                        <Icon name="search" size={14} />查找新版出处
                      </button>
                    )}
                    {item.state === "changed" && item.current_preview && (
                      <button
                        type="button"
                        className="ghost small"
                        onClick={() =>
                          onOpenPreview({
                            locationId: item.current_preview!.location_id,
                            name: item.current_preview!.name,
                            ext: item.current_preview!.ext,
                            path: item.current_preview!.path,
                            focus: { page: null, sheet: null, snippet: "", match: "" },
                          })
                        }
                      >
                        查看当前文件
                      </button>
                    )}
                    {(item.state === "pending" || item.state === "current") && item.path && item.ext && (
                      <button
                        type="button"
                        className="ghost small"
                        onClick={() =>
                          onOpenPreview({
                            locationId: item.ref.location_id,
                            name: item.current_name || item.name,
                            ext: item.ext!,
                            path: item.path!,
                            focus: {
                              page: item.page,
                              sheet: item.sheet,
                              snippet: item.snippet || "",
                              match: "",
                              asset_id: item.ref.asset_id,
                              version_id: item.ref.version_id,
                              start: item.ref.start,
                              end: item.ref.end,
                              quote: item.snippet || "",
                            },
                          })
                        }
                      >
                        查看原文
                      </button>
                    )}
                    {item.state === "check_failed" && ready && (
                      <button type="button" className="ghost small" disabled={busy} onClick={onRetryReview}>
                        重试核验
                      </button>
                    )}
                    <button
                      type="button"
                      className="ghost small"
                      disabled={busy}
                      onClick={() => onRemoveRef(item)}
                    >
                      移除
                    </button>
                  </div>
                </div>

                <div className="pa-ref-meta">
                  <span>上次保存：{item.name} · 版本 {item.saved_version_id} · 片段 {item.ref.chunk_id}</span>
                  {item.page && <span> · 第 {item.page} 页</span>}
                  {item.sheet && <span> · {item.sheet}</span>}
                  {item.state === "changed" && item.current_version_id && (
                    <span> ｜ 当前版本：{item.current_version_id}</span>
                  )}
                </div>

                {msg && <p className="pa-ref-reason">{msg}</p>}

                {item.state === "changed" && (
                  <div className="pa-old-excerpt-bar">
                    {item.saved_excerpt_available && item.saved_snippet ? (
                      <>
                        <button
                          type="button"
                          className="ghost small"
                          onClick={() => setExpandedOld((prev) => ({ ...prev, [key]: !showOld }))}
                        >
                          {showOld ? "收起旧出处" : "查看可用的旧出处"}
                        </button>
                        {showOld && <blockquote className="pa-old-quote">{item.saved_snippet}</blockquote>}
                      </>
                    ) : (
                      <small className="pa-muted">仅保留旧引用信息（旧版片段正文已不在库内）</small>
                    )}
                  </div>
                )}

                {item.state === "pending" && item.snippet && (
                  <>
                    <p className="pa-snippet">{item.snippet}</p>
                    <label className="pa-inline-check">
                      <input
                        type="checkbox"
                        checked={!!item.includePendingInBrief}
                        onChange={(e) => onTogglePendingBrief(item, e.target.checked)}
                      />
                      <span>本次交接附带此版本（有更新待确认，默认不附带）</span>
                    </label>
                  </>
                )}
              </article>
            );
          })}
        </section>
      )}

      {!!currentRefs.length && (
        <section className="pa-sources" aria-label="已选依据">
          <div className="pa-row">
            <h3>已选依据（{currentRefs.length}）</h3>
            <div className="pa-actions">
              {checkedAt && !needReview.length && (
                <small>
                  {ready ? "核验时间" : "上次核验时间（离线）"}：{checkedAt.slice(0, 19).replace("T", " ")}
                </small>
              )}
              {compareAction}
              {decisionAction}
            </div>
          </div>
          {relevanceWarning && (
            <p className="pa-gaps">目标或关键词已修改，请确认以下原有依据仍与新目标相关。</p>
          )}
          {currentRefs.map((item) => {
            const key = refKey(item.ref);
            const badge = stateBadge(item.state, ready);
            return (
              <article key={key} className="pa-ref-card">
                <div className="pa-row">
                  <label className="pa-ref-check">
                    <input
                      type="checkbox"
                      checked
                      onChange={() => onRemoveRef(item)}
                    />
                    <span>{refCitation(item)}</span>
                    <span className={badge.cls}>{badge.label}</span>
                  </label>
                  <div className="pa-actions">
                    {item.path && item.ext && (
                      <button
                        type="button"
                        className="ghost small"
                        onClick={() =>
                          onOpenPreview({
                            locationId: item.ref.location_id,
                            name: item.current_name || item.name,
                            ext: item.ext!,
                            path: item.path!,
                            focus: {
                              page: item.page,
                              sheet: item.sheet,
                              snippet: item.snippet || "",
                              match: "",
                              asset_id: item.ref.asset_id,
                              version_id: item.ref.version_id,
                              start: item.ref.start,
                              end: item.ref.end,
                              quote: item.snippet || "",
                            },
                          })
                        }
                      >
                        查看原文
                      </button>
                    )}
                  </div>
                </div>
                <div className="pa-ref-meta">
                  版本 {item.saved_version_id} · 片段 {item.ref.chunk_id}
                </div>
                {item.snippet && <p className="pa-snippet">{item.snippet}</p>}
              </article>
            );
          })}
        </section>
      )}

      {!currentRefs.length && (decisionAction || (!!needReview.length && compareAction)) && (
        <div className="pa-row">
          <div className="pa-actions">
            {!!needReview.length && compareAction}
            {decisionAction}
          </div>
        </div>
      )}
      {comparePanel}
      {decisionPanel}

      {candidates && !scopeUnavailable && (
        <section className="pa-sources" aria-label="候选原文">
          <div className="pa-row">
            <h3>候选原文（共 {candidates.evidence.length} 段）</h3>
            <small>
              {replacingAssetId ? "点选新版摘录可直接替换待复核引用" : "勾选加入已选依据，保存进度后持久化"}
            </small>
          </div>

          {replacingAssetId && (
            <div className="pa-confirm">
              <span>正在为已变更文件查找当前版本的新出处。</span>
              <button type="button" className="ghost small" onClick={onCancelReplace}>取消替换</button>
            </div>
          )}

          {!!candidates.missing_evidence.length && (
            <div className="pa-gaps">
              {candidates.missing_evidence.map((m) => (
                <p key={m.topic}>
                  {missingReasonLabel(m)} · {m.topic}
                </p>
              ))}
            </div>
          )}

          {!candidates.evidence.length && (
            <p className="pa-muted">没有可选的原文。可以调整关键词，或先记录待办与进度。</p>
          )}

          {candidates.evidence.map((cand) => {
            const isSelected = !!cand.ref && selectedKeys.has(refKey(cand.ref));
            const isReplacementMatch =
              !!cand.ref && !!replacingAssetId && cand.asset_id === replacingAssetId;
            return (
              <article key={`${cand.n}-${cand.chunk_id}-${cand.ref?.start ?? "na"}`}>
                <div className="pa-row">
                  <label className="pa-ref-check">
                    <input
                      type="checkbox"
                      checked={isSelected}
                      disabled={!cand.ref || busy}
                      onChange={() => onToggleCandidate(cand)}
                    />
                    <span>
                      {[
                        cand.name,
                        cand.page && `第 ${cand.page} 页`,
                        cand.sheet,
                        cand.pending_update && "有更新待确认",
                      ]
                        .filter(Boolean)
                        .join(" · ")}
                    </span>
                    {isSelected && <span className="pa-badge pa-badge-ok">已选</span>}
                    {cand.focus_match && <span className="pa-badge">当前可选出处</span>}
                  </label>
                  <div className="pa-actions">
                    {isReplacementMatch && !isSelected && (
                      <button
                        type="button"
                        className="primary small"
                        disabled={busy}
                        onClick={() => onReplaceWithCandidate(cand)}
                      >
                        用这段替换
                      </button>
                    )}
                    {cand.path && (
                      <button
                        type="button"
                        className="ghost small"
                        onClick={() =>
                          onOpenPreview({
                            locationId: cand.location_id,
                            name: cand.name,
                            ext: cand.ext.toLowerCase(),
                            path: cand.path!,
                            focus: {
                              page: cand.page,
                              sheet: cand.sheet,
                              snippet: cand.snippet,
                              match: cand.topics[0] ?? "",
                            },
                          })
                        }
                      >
                        查看原文
                      </button>
                    )}
                  </div>
                </div>
                {!cand.ref && (
                  <p role="alert" className="pa-ref-reason">
                    {cand.anchor_issue === "ambiguous_match"
                      ? "该摘录在所在片段中出现多次，无法唯一固定；请细化关键词后重试。"
                      : "此摘录暂无法稳定固定到原文位置，仅作线索参考。"}
                  </p>
                )}
                <p className="pa-snippet">{cand.excerpt || cand.snippet}</p>
              </article>
            );
          })}
        </section>
      )}
    </div>
  );
}
