const key = "shiyuan.recent.locations";

export function recentLocations(): string[] {
  try {
    const ids: unknown = JSON.parse(localStorage.getItem(key) || "[]");
    return Array.isArray(ids) ? ids.filter((id) => typeof id === "string").slice(0, 20) : [];
  } catch {
    return [];
  }
}

export function rememberLocation(id: string) {
  const ids = [id, ...recentLocations().filter((value) => value !== id)];
  try {
    localStorage.setItem(key, JSON.stringify(ids.slice(0, 20)));
    window.dispatchEvent(new Event("shiyuan:activity"));
  } catch {
    // 本地存储不可用时仍允许打开文件。
  }
}
