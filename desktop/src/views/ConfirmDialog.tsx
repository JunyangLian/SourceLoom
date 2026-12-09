import { useEffect, useState } from "react";

interface ConfirmDialogProps {
  title: string;
  name: string;
  path?: string | null;
  description: string;
  confirmLabel: string;
  busyLabel: string;
  busy: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}

/** 应用内确认弹窗：替代 window.confirm，保持与知识库弹窗一致的视觉。 */
export default function ConfirmDialog({
  title,
  name,
  path,
  description,
  confirmLabel,
  busyLabel,
  busy,
  onCancel,
  onConfirm,
}: ConfirmDialogProps) {
  // 弹窗在点击位置附近出现时，同一次点击/双击可能立刻落到确认按钮上；
  // 延迟一小段时间再启用确认，避免“点移出就直接删”。
  const [armed, setArmed] = useState(false);
  useEffect(() => {
    const timer = window.setTimeout(() => setArmed(true), 400);
    return () => window.clearTimeout(timer);
  }, []);

  // 弹窗不一定持有焦点，Esc 需要挂到 window 上才生效。
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !busy) onCancel();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [busy, onCancel]);

  return (
    <div
      className="family-modal-backdrop"
      role="presentation"
      onClick={() => {
        if (!busy) onCancel();
      }}
    >
      <div
        className="family-modal confirm-modal"
        role="dialog"
        aria-modal="true"
        aria-label={title}
        onClick={(event) => event.stopPropagation()}
        onKeyDown={(event) => {
          if (event.key === "Escape" && !busy) onCancel();
        }}
      >
        <div className="family-modal-head">
          <h3>{title}</h3>
        </div>
        <div className="confirm-body">
          <div className="confirm-detail">
            <strong title={name}>{name}</strong>
            {path && <span title={path}>{path}</span>}
          </div>
          <p>{description}</p>
        </div>
        <div className="confirm-actions">
          <button className="ghost small" type="button" disabled={busy} autoFocus
                  onClick={onCancel}>
            取消
          </button>
          <button
            className="primary small danger-solid"
            type="button"
            disabled={busy || !armed}
            onClick={onConfirm}
          >
            {busy ? busyLabel : confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
