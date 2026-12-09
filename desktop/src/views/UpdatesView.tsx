import DuplicateReviewPanel from "./DuplicateReviewPanel";
import HealthView from "./HealthView";

export default function UpdatesView({ ready }: { ready: boolean }) {
  return (
    <div className="view">
      <header className="view-head view-head-stack">
        <div>
          <p className="eyebrow">重复 · 同步 · 索引</p>
          <h1>更新</h1>
          <p className="sub">
            先处理内容高度相似的重复文件：决定全部保留还是只留一份；
            下方是同步状态、索引进度与失败重试。
          </p>
        </div>
      </header>

      <DuplicateReviewPanel ready={ready} />

      <HealthView embedded ready={ready} />
    </div>
  );
}
