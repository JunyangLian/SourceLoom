"use strict";
const $ = (selector) => document.querySelector(selector);
const icon = (id) => '<svg class="ic" aria-hidden="true"><use href="#i-' + id + '"/></svg>';
const panel = $("#panel"),
  viewer = $("#viewer"),
  body = $("#viewer-body");
const menu = $(".hamburger");
function toggleMenu(visible) {
  menu.setAttribute("aria-expanded", String(visible));
  menu.innerHTML = icon(visible ? "close" : "menu");
  $("#menu").classList.toggle("open", visible);
}
menu.onclick = () => toggleMenu(!$("#menu").classList.contains("open"));
document.addEventListener("click", (e) => {
  if ($("#menu").classList.contains("open") && !e.composedPath().includes(menu)) toggleMenu(false);
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") toggleMenu(false);
});
function show(content, kind) {
  viewer.className = kind;
  body.innerHTML = content;
  viewer.showModal();
  document.body.classList.add("locked");
}
$("#dismiss").onclick = () => viewer.close();
viewer.onclick = (e) => {
  if (e.target === viewer) viewer.close();
};
viewer.onclose = () => {
  body.replaceChildren();
  document.body.classList.remove("locked");
};
document.querySelectorAll("[data-movie]").forEach(
  (b) =>
    (b.onclick = () => {
      show(
        '<video controls playsinline autoplay preload="auto" src="./assets/demo.mp4">请使用支持 MP4 的浏览器。</video>',
        "film",
      );
    }),
);
function openPrivacy() {
  if (location.hash === "#privacy") $("#privacy").open = true;
}
openPrivacy();
window.addEventListener("hashchange", openPrivacy);
document.querySelector('a[href="#privacy"]').onclick = () => ($("#privacy").open = true);

// Small, local demonstration corpus. No file upload, remote search or model calls.
const docs = [
  {
    type: "PDF",
    title: "点篮子鱼生长观察报告",
    date: "06-25",
    path: "项目资料 / 研究报告",
    text: "六月，B 组成鱼的平均体长为 18.6 厘米。",
    keywords: "成鱼 中期实验 研究 鱼类 六月 组别 17.3",
  },
  {
    type: "XLS",
    title: "六月体长_v2",
    date: "06-22",
    path: "项目资料 / 实验数据",
    text: "组别　平均体长（厘米）　统计范围\nB 组　18.6　仅成鱼",
    keywords: "第二版 新版 点篮子鱼 17.3",
  },
  {
    type: "DOC",
    title: "中期实验记录",
    date: "06-19",
    path: "项目资料 / 实验笔记",
    text: "核对两组平均体长时，注意区分幼鱼和成鱼。观察照片已按组别归档。",
    keywords: "点篮子鱼 照片 备注 六月",
  },
  {
    type: "XLS",
    title: "六月体长_v1",
    date: "06-17",
    path: "项目资料 / 实验数据",
    text: "组别　平均体长（厘米）　统计范围\nB 组　16.4　含幼鱼",
    keywords: "第一版 旧版 点篮子鱼 15.2",
  },
  {
    type: "MD",
    title: "论文返修备忘",
    date: "12-09",
    path: "论文 / 返修",
    text: "图三只统计成鱼。图注中注明平均体长的统计范围，引用六月数据第二版。",
    keywords: "老师 导师 点篮子鱼 论文 修改 图3",
  },
];
const ext = { PDF: "pdf", DOC: "docx", XLS: "xlsx", MD: "md" };
const filename = (d) => d.title + "." + ext[d.type];
const fileicon = (d) => '<span class="fileicon ' + d.type + '">' + d.type + "</span>";
const table = (first = false) =>
  "<table><thead><tr><th>组别</th><th>平均体长 (cm)</th><th>统计范围</th></tr></thead><tbody><tr><td>A 组</td><td>" +
  (first ? "15.2" : "17.3") +
  "</td><td>" +
  (first ? "含幼鱼" : "仅成鱼") +
  "</td></tr><tr><td>B 组</td><td><mark>" +
  (first ? "16.4" : "18.6") +
  "</mark></td><td>" +
  (first ? "含幼鱼" : "仅成鱼") +
  "</td></tr></tbody></table>";
let query = "平均体长",
  page = 0,
  selected = 0,
  pet = "hamster",
  answer = false;
function highlight(text) {
  const box = document.createElement("span");
  const i = text.toLowerCase().indexOf(query.toLowerCase());
  if (!query || i < 0) box.textContent = text;
  else {
    const mark = document.createElement("mark");
    mark.textContent = text.substring(i, i + query.length);
    box.append(text.slice(0, i), mark, text.slice(i + query.length));
  }
  return box.innerHTML;
}
function paper(i) {
  const d = docs[i];
  const illustration =
    i === 0
      ? '<img src="./assets/fish.svg" class="fish" alt="点篮子鱼示意图"><small>图 1　点篮子鱼（Siganus guttatus）</small>'
      : "";
  return (
    '<div class="paper"><h4>' +
    d.title +
    "</h4>" +
    illustration +
    (d.type === "XLS" ? table(i === 3) : "<p>" + highlight(d.text) + "</p>") +
    (i === 0 ? table() : i === 2 ? "<p>资料位置　六月 / B 组</p>" : "") +
    "</div>"
  );
}
function preview() {
  if (!$("#preview")) return;
  $("#preview").innerHTML =
    '<div class="preview-head">' +
    icon("file") +
    '原文预览 <button data-zoom aria-label="放大原文">' +
    icon("expand") +
    "</button></div>" +
    paper(selected);
}
function results() {
  const terms = query.toLowerCase().split(/\s+/);
  const hits = docs
    .map((d, i) => ({ i, d }))
    .filter(({ d }) =>
      terms.every((t) => [filename(d), d.text, d.path, d.keywords].join(" ").toLowerCase().includes(t)),
    );
  if (!hits.some((h) => h.i === selected)) selected = hits[0]?.i ?? 0;
  const list = $("#results");
  const right = $("#preview");
  right.hidden = !hits.length;
  if (!hits.length) {
    list.innerHTML =
      '<div class="empty">' +
      icon("search") +
      "<b>示例资料里没有找到匹配内容</b>试试「体长」「幼鱼」或「论文」<button data-reset>恢复示例</button></div>";
    return;
  }
  const compare = hits.some((h) => h.i === 1) && hits.some((h) => h.i === 3);
  const evidence = compare ? [1, 3] : [hits[0].i];
  const summary = compare
    ? "第二版只统计成鱼，B 组平均体长为 18.6 厘米。第一版包含幼鱼，这个数字是 16.4 厘米。"
    : docs[evidence[0]].text;
  list.innerHTML =
    '<div class="result-head">检索结果 <span>' +
    hits.length +
    "</span><small>示例知识库</small></div>" +
    (answer
      ? '<div class="answer">' +
        icon("spark") +
        "<b>智能回答示例</b><p>" +
        summary +
        "</p>查看依据 " +
        evidence.map((id, n) => '<button data-doc="' + id + '">[' + (n + 1) + "]</button>").join("　") +
        "</div>"
      : "") +
    hits
      .map(
        ({ i, d }) =>
          '<button class="result" data-doc="' +
          i +
          '" aria-pressed="' +
          (i === selected) +
          '"><b>' +
          fileicon(d) +
          highlight(filename(d)) +
          "</b><span>" +
          highlight(d.text) +
          "</span><small>" +
          icon("folder") +
          d.path +
          "</small></button>",
      )
      .join("");
  preview();
}
function search() {
  panel.innerHTML =
    '<div class="search-pane"><form id="searchbar">' +
    icon("search") +
    '<input type="search" placeholder="检索示例资料" aria-label="检索示例资料" maxlength="60"><button type="submit" class="primary">检索</button></form><button class="ai" data-ai aria-pressed="' +
    answer +
    '" title="查看平均体长智能回答示例">' +
    icon("spark") +
    '智能回答</button><div id="results"></div></div><div id="preview"></div>';
  $("#searchbar input").value = query;
  $("#searchbar").onsubmit = (e) => {
    e.preventDefault();
    query = $("#searchbar input").value.trim();
    answer = false;
    $(".ai").setAttribute("aria-pressed", "false");
    selected = 0;
    results();
    $("#results").scrollTop = 0;
  };
  results();
}
const pages = [
  search,
  () =>
    (panel.innerHTML =
      '<div class="subpage"><h3>知识库 · 版本对比</h3><p>点篮子鱼项目　/　六月体长　/　两份表格</p><div class="compare">' +
      [3, 1]
        .map((i) => "<div><b>" + fileicon(docs[i]) + filename(docs[i]) + "</b>" + table(i === 3) + "</div>")
        .join("") +
      '</div><p class="tip">第一版含幼鱼，第二版仅统计成鱼。B 组的平均体长从 16.4 厘米变为 18.6 厘米。</p></div>'),
  () =>
    (panel.innerHTML =
      '<div class="subpage"><h3>收件箱 · 解析结果</h3><p>' +
      fileicon(docs[1]) +
      "六月体长_v2.xlsx</p>" +
      table() +
      '<div class="code-head">Markdown 正文<button data-copy>复制正文</button></div><pre>| 组别 | 平均体长（厘米） | 统计范围 |\n| --- | --- | --- |\n| A 组 | 17.3 | 仅成鱼 |\n| B 组 | 18.6 | 仅成鱼 |</pre></div>'),
  () =>
    (panel.innerHTML =
      '<div class="subpage"><h3>翻译 · 保留原版式</h3><p>版式译文需要配置生成模型。点击图片，放大查看真实界面。</p><button class="translate" data-zoom aria-label="查看对照译文大图"><img src="./assets/translation.png" alt="拾源中同一篇论文的原文和中文译文对照"></button></div>'),
  () =>
    (panel.innerHTML =
      '<div class="subpage pets"><h3>小精灵 · 桌面收集助手</h3><p>在拾源桌面端，把文件拖给它，或者右键选择「粘贴到收件箱」。</p><div>' +
      ["hamster", "cat", "dog"]
        .map(
          (id, i) =>
            '<button data-pet="' +
            id +
            '" aria-pressed="' +
            (pet === id) +
            '"><img src="./assets/' +
            id +
            '.svg" alt="">' +
            ["小仓鼠", "小猫", "小狗"][i] +
            "</button>",
        )
        .join("") +
      "</div><p>选一个小精灵，看看窗口上方的变化。</p></div>"),
];
function navigate(n) {
  page = n;
  document
    .querySelectorAll("[data-page]")
    .forEach((b) => b.setAttribute("aria-pressed", Number(b.dataset.page) === n));
  panel.classList.toggle("reading", !n);
  pages[n]();
  panel.scrollTop = 0;
}
function zoom() {
  if (page === 3) show('<img src="./assets/translation.png" alt="论文原文译文对照">', "translation");
  else show(paper(selected), "document");
}
$("#pet").onclick = () => navigate(page === 4 ? 0 : 4);
document.querySelectorAll("[data-page]").forEach((b) => (b.onclick = () => navigate(+b.dataset.page)));
document.querySelectorAll("[data-jump]").forEach(
  (b) =>
    (b.onclick = () => {
      navigate(+b.dataset.jump);
      $("#demo").scrollIntoView({ block: "center" });
    }),
);
panel.onclick = async (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  if (b.hasAttribute("data-zoom")) zoom();
  if (b.hasAttribute("data-reset")) {
    query = "平均体长";
    selected = 0;
    answer = false;
    search();
  }
  if (b.hasAttribute("data-ai")) {
    const input = $("#searchbar input").value.trim();
    answer = input !== query || !answer;
    query = input;
    selected = answer ? 1 : 0;
    search();
  }
  if (b.hasAttribute("data-doc")) {
    selected = +b.dataset.doc;
    document
      .querySelectorAll(".result")
      .forEach((r) => r.setAttribute("aria-pressed", +r.dataset.doc === selected));
    preview();
    if (matchMedia("(max-width: 800px)").matches) zoom();
  }
  if (b.hasAttribute("data-pet")) {
    pet = b.dataset.pet;
    $("#pet img").src = "./assets/" + pet + ".svg";
    pages[4]();
  }
  if (b.hasAttribute("data-copy")) {
    const range = document.createRange();
    range.selectNodeContents(panel.querySelector("pre"));
    const selection = getSelection();
    try {
      if (navigator.clipboard) await navigator.clipboard.writeText(range.toString());
      else {
        selection.removeAllRanges();
        selection.addRange(range);
        if (!document.execCommand("copy")) throw Error();
        selection.removeAllRanges();
      }
      b.textContent = "已复制";
    } catch {
      selection.removeAllRanges();
      selection.addRange(range);
      b.textContent = "已选中，请手动复制";
    }
    setTimeout(() => (b.textContent = "复制正文"), 2200);
  }
};
navigate(0);
