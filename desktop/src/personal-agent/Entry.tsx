import { Component, lazy, Suspense } from "react";

const Workspace = lazy(() => import("./Workspace"));

export default class PersonalAgentEntry extends Component<{ active: boolean; ready: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    if (this.state.failed) {
      return <p role="alert">Personal Agent 暂不可用。可以继续使用其他页面，重新打开应用后再试。</p>;
    }
    return <Suspense fallback={<p role="status">正在打开 Personal Agent…</p>}>
      <Workspace {...this.props} />
    </Suspense>;
  }
}
