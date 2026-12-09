/** 按行把长文本切成不超过 limit 的片段，尽量不切断行；翻译接口单次上限 6000 字。 */
export function chunkText(text: string, limit = 2800): string[] {
  const chunks: string[] = [];
  let current = "";
  const lines = text.split("\n");
  lines.forEach((line, index) => {
    const piece = index < lines.length - 1 ? `${line}\n` : line;
    if (piece.length > limit) {
      if (current) {
        chunks.push(current);
        current = "";
      }
      for (let start = 0; start < piece.length; start += limit) {
        chunks.push(piece.slice(start, start + limit));
      }
      return;
    }
    if (current && current.length + piece.length > limit) {
      chunks.push(current);
      current = "";
    }
    current += piece;
  });
  if (current) chunks.push(current);
  return chunks;
}
