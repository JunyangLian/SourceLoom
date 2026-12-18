import { useEffect, useRef, useState, type FormEvent } from "react";
import { ApiError, newRequestId, paApi } from "./api";
import type { FollowupDetail } from "./types";

interface FollowupEditorProps {
  initialText?: string;
  conversationId?: string | null;
  messageId?: string | null;
  questionText?: string;
  compact?: boolean;
  onCancel: () => void;
  onSaved: (detail: FollowupDetail) => void;
}

function parseQualifiers(raw: string): string[] {
  return raw
    .split(/[,，、;；\s]+/)
    .map((s) => s.trim())
    .filter(Boolean);
}

export function summarizeFollowupSave(detail: FollowupDetail): string {
  const findings = Array.isArray(detail.findings) ? detail.findings : [];
  const ready = findings.filter((f) => f.state === "ready" || f.state === "resolved");
  const complete = ready.find((f) => !(f.blockers || []).length);
  if (complete) return `已找到：${complete.summary}`;
  if (ready.length > 0) return `仍在跟进：${ready[0].summary}`;
  const pending = findings.find((f) => f.review_state === "pending" || f.review_state === "reviewing");
  if (pending) return "跟进已建立：有近似材料待核实，后台会继续复核，结果会显示在「跟进」里。";
  if (detail.status === "resolved") return "跟进已结束：已解决。";
  if (detail.status === "expired") return "跟进已到期结束。";
  if (detail.status === "cancelled") return "跟进已停止。";
  return "已开始留意：资料入库并符合条件时会在「跟进」里提醒你。";
}

export default function FollowupEditor({
  initialText = "",
  conversationId = null,
  messageId = null,
  questionText = "",
  compact = false,
  onCancel,
  onSaved,
}: FollowupEditorProps) {
  const [gapText, setGapText] = useState(initialText);
  const [subject, setSubject] = useState("");
  const [qualifiersText, setQualifiersText] = useState("");
  const [once, setOnce] = useState(true);
  const [dueDate, setDueDate] = useState("");
  const [idemKey, setIdemKey] = useState(() => newRequestId());
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [suggestionHint, setSuggestionHint] = useState("");

  const subjectTouchedRef = useRef(false);
  const qualifiersTouchedRef = useRef(false);
  const suggestSeqRef = useRef(0);
  const savingRef = useRef(false);
  const gapInputRef = useRef<HTMLTextAreaElement>(null);
  const formRef = useRef<HTMLFormElement>(null);

  function resetKey() {
    setIdemKey(newRequestId());
  }

  // 条件改动后重新生成幂等键：改了条件不会悄悄返回旧跟进；失败重试仍复用同一键
  useEffect(() => {
    if (!compact) return;
    const form = formRef.current;
    const raf = requestAnimationFrame(() => {
      // 打开编辑区后滚动到可保存位置：保存/取消完整可见，底部固定输入框在滚动区外保持稳定
      if (form && typeof form.scrollIntoView === "function") {
        form.scrollIntoView({ block: "end", behavior: "auto" });
      }
      gapInputRef.current?.focus({ preventScroll: true });
    });
    return () => cancelAnimationFrame(raf);
  }, [compact, suggestionHint, error]);

  useEffect(() => {
    const text = gapText.trim();
    if (text.length < 2) return;
    const seq = ++suggestSeqRef.current;
    const timer = window.setTimeout(async () => {
      try {
        const res = await paApi.suggestFollowup({ text });
        if (seq !== suggestSeqRef.current) return;
        const suggested: string[] = [];
        if (!subjectTouchedRef.current && res.subject) {
          setSubject(res.subject);
          suggested.push(`对象：${res.subject}`);
        }
        if (!qualifiersTouchedRef.current && Array.isArray(res.qualifiers) && res.qualifiers.length > 0) {
          setQualifiersText(res.qualifiers.join("、"));
          suggested.push(`条件：${res.qualifiers.join("、")}`);
        }
        setSuggestionHint(suggested.length ? `已自动建议${suggested.join("；")}，可直接修改` : "");
      } catch {
        // 建议接口失败不阻塞手动填写
      }
    }, 300);
    return () => window.clearTimeout(timer);
  }, [gapText]);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (savingRef.current) return;
    const gap = gapText.trim();
    const subj = subject.trim();
    if (gap.length < 2) {
      setError("请写明你在等什么（至少 2 个字）。");
      return;
    }
    if (!subj) {
      setError("请填写等待对象，例如“星桥”。");
      return;
    }
    savingRef.current = true;
    setSaving(true);
    setError("");
    try {
      const detail = await paApi.createFollowup({
        conversation_id: conversationId || null,
        message_id: messageId || null,
        gap_text: gap,
        question_text: questionText || gap,
        subject: subj,
        qualifiers: parseQualifiers(qualifiersText),
        scope_type: "all",
        due_at: dueDate ? dueDate : null,
        completion: { once },
        idempotency_key: idemKey,
      });
      onSaved(detail);
    } catch (err) {
      setError(
        err instanceof ApiError
          ? `保存失败：${err.message}（已保留编辑内容）`
          : "保存跟进失败，请重试（已保留编辑内容）。",
      );
    } finally {
      savingRef.current = false;
      setSaving(false);
    }
  }

  return (
    <form
      ref={formRef}
      className={`pa-followup-editor ${compact ? "is-compact" : ""}`}
      aria-label="建立跟进"
      onSubmit={(e) => void handleSubmit(e)}
    >
      <label className="pa-followup-editor-field">
        <span>等什么</span>
        <textarea
          ref={gapInputRef}
          aria-label="等什么"
          rows={2}
          maxLength={300}
          value={gapText}
          placeholder="例如：星桥研究第一轮的样本排除标准"
          onChange={(e) => {
            setGapText(e.target.value);
            resetKey();
          }}
        />
      </label>
      <div className="pa-followup-editor-row">
        <label className="pa-followup-editor-field">
          <span>等待对象</span>
          <input
            type="text"
            aria-label="等待对象"
            maxLength={60}
            value={subject}
            placeholder="如：星桥"
            onChange={(e) => {
              subjectTouchedRef.current = true;
              setSubject(e.target.value);
              resetKey();
            }}
          />
        </label>
        <label className="pa-followup-editor-field">
          <span>限定条件</span>
          <input
            type="text"
            aria-label="限定条件"
            maxLength={160}
            value={qualifiersText}
            placeholder="如：第一轮、样本、排除"
            onChange={(e) => {
              qualifiersTouchedRef.current = true;
              setQualifiersText(e.target.value);
              resetKey();
            }}
          />
        </label>
      </div>
      <div className="pa-followup-editor-options">
        <label className="pa-inline-check">
          <input
            type="checkbox"
            aria-label="持续关注"
            checked={!once}
            onChange={(e) => {
              setOnce(!e.target.checked);
              resetKey();
            }}
          />
          持续关注（找到后继续留意）
        </label>
        <label className="pa-inline-check">
          <span>期限</span>
          <input
            type="date"
            aria-label="期限"
            value={dueDate}
            onChange={(e) => {
              setDueDate(e.target.value);
              resetKey();
            }}
          />
        </label>
      </div>
      {suggestionHint && <small className="pa-muted">{suggestionHint}</small>}
      <small className="pa-muted">
        一次性跟进在找到满足条件的依据后结束；默认核对全部已入库资料，只读核对，不会改动记忆。
      </small>
      {error && (
        <p className="pa-error" role="alert">
          {error}
        </p>
      )}
      <div className="pa-followup-editor-actions">
        <button
          type="submit"
          className="primary small"
          disabled={saving || !gapText.trim() || !subject.trim()}
        >
          {saving ? "正在建立…" : "保存并开始留意"}
        </button>
        <button type="button" className="ghost small" disabled={saving} onClick={onCancel}>
          取消
        </button>
      </div>
    </form>
  );
}
