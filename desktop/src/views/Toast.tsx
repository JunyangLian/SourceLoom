import { useEffect, useState } from "react";

interface ToastProps {
  text: string | null | undefined;
  tone?: "info" | "error";
}

/**
 * 操作反馈浮层：固定悬浮，不占据文档流，出现/消失不会挪动页面内容。
 * 文本变化时重新计时，到时自动收起。
 */
export default function Toast({ text, tone = "info" }: ToastProps) {
  const [visible, setVisible] = useState(false);

  useEffect(() => {
    if (!text) {
      setVisible(false);
      return undefined;
    }
    setVisible(true);
    const timer = window.setTimeout(
      () => setVisible(false),
      tone === "error" ? 5200 : 3200,
    );
    return () => window.clearTimeout(timer);
  }, [text, tone]);

  if (!text || !visible) return null;
  return (
    <div className={`toast toast-${tone}`} role="status">
      {text}
    </div>
  );
}
