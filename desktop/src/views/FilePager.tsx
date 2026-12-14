import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api";
import type { InventoryFile } from "../api";

const PAGE_SIZE = 50;

export function useFilePage(sourceId: string, selected: boolean, visible: boolean) {
  const [offset, setOffset] = useState(0);
  const [query, setQuery] = useState("");
  const [items, setItems] = useState<InventoryFile[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const generation = useRef(0);

  const load = useCallback(async (silent = false) => {
    if (!sourceId || !visible) return;
    const id = ++generation.current;
    if (!silent) setLoading(true);
    try {
      const data = await api.inventoryFiles(sourceId, {
        selected: selected ? "1" : "0", limit: PAGE_SIZE, offset, q: query.trim(),
      });
      if (id !== generation.current) return;
      setTotal(data.total);
      setError(null);
      if (offset && offset >= data.total) {
        setOffset(Math.max(0, Math.ceil(data.total / PAGE_SIZE) - 1) * PAGE_SIZE);
        return;
      }
      setItems(data.items);
    } catch (err) {
      if (id === generation.current) setError(err instanceof Error ? err.message : String(err));
    } finally {
      if (id === generation.current) setLoading(false);
    }
  }, [sourceId, selected, offset, query, visible]);

  useEffect(() => {
    if (!sourceId || !visible) return;
    void load();
    const timer = window.setInterval(() => void load(true), 5000);
    return () => {
      generation.current++;
      window.clearInterval(timer);
    };
  }, [sourceId, visible, load]);

  const moveTo = (next: number) => {
    setItems([]);
    setOffset(next);
  };
  const filter = (value: string) => {
    setOffset(0);
    setQuery(value);
    setItems([]);
  };
  return { items, total, query, filter, offset, moveTo, loading, error, load };
}

export function FilePager({ page }: { page: ReturnType<typeof useFilePage> }) {
  if (page.total <= PAGE_SIZE) return null;
  return (
    <div className="file-pager">
      <span>{page.offset + 1}–{Math.min(page.offset + PAGE_SIZE, page.total)} / {page.total}</span>
      <button className="ghost small" disabled={page.loading || !page.offset}
        onClick={() => page.moveTo(page.offset - PAGE_SIZE)}>上一页</button>
      <button className="ghost small" disabled={page.loading || page.offset + PAGE_SIZE >= page.total}
        onClick={() => page.moveTo(page.offset + PAGE_SIZE)}>下一页</button>
    </div>
  );
}
