import DuplicateReviewPanel from "./DuplicateReviewPanel";
import HealthView from "./HealthView";

export default function UpdatesView({ ready }: { ready: boolean }) {
  return (
    <div className="view">
      <header className="view-head view-head-stack">
        <div>
          <p className="eyebrow">重复 · 同步 · 索引</p>
          <h1>更新</h1>
        </div>
      </header>

      <DuplicateReviewPanel ready={ready} />

      <HealthView embedded ready={ready} />
    </div>
  );
}
