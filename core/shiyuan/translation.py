"""本地翻译：CTranslate2 + OPUS-MT 中英互译，可选复用已配置的生成模型。

设计要点：
- 运行时只依赖 ctranslate2 与 sentencepiece，不需要 torch / transformers；
- 模型按需下载到 `<app_home>\\models\\translation\\<方向>`，不进入安装包；
- 翻译按 Markdown 结构切分，代码块、行内代码、URL、表格竖线与【占位符】原样保留；
- 未配置生成模型时完全离线，配置后可切到本地 / 云端大模型作为高质量后端。
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import sqlite3
import threading
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from . import config, knowledge, model_settings

SETTINGS_KEY = "translation"
DEFAULT_SETTINGS = {
    "backend": "mt",          # mt：内置小模型；llm：已配置的生成模型
    "direction": "auto",      # auto | zh-en | en-zh
}
BACKENDS = {"mt", "llm"}
DIRECTIONS = {"auto", "zh-en", "en-zh"}
PAIRS = ("zh-en", "en-zh")
MAX_CHARS = 6000
ENGINE_MISSING_MESSAGE = (
    "当前安装包未内置本地离线翻译引擎（ctranslate2 / sentencepiece）。"
    "请在「翻译」页切换为「已配置的生成模型」，或使用完整版安装包。"
)

# Argos 的模型包内部就是 CTranslate2 格式（model.bin + source.spm + target.spm）。
ARGOS_INDEX_URL = os.environ.get(
    "SHIYUAN_TRANSLATION_INDEX_URL",
    "https://raw.githubusercontent.com/argosopentech/argospm-index/main/index.json",
)

_PREPARE_RE = re.compile(
    r"(`[^`\n]+`)"
    r"|(https?://[^\s)>\]]+)"
    r"|([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})"
    r"|(【[^【】\n]{1,20}】)"
    r"|(</?[A-Za-z][^>\n]{0,80}>)"
    r"|(\*\*|__|~~)"
    r"|(\|)"
    r"|(\d{4,})"
)
_LIST_PREFIX_RE = re.compile(
    r"^(\s*(?:#{1,6}\s+|>\s?|[-*+]\s+|\d+\.\s+|\[[ xX]\]\s+))")
_TABLE_RULE_RE = re.compile(r"^\s*\|?[\s:|-]+\|[\s:|-]*$")
_FENCE_RE = re.compile(r"^\s*(```|~~~)")
_SENTENCE_RE = re.compile(r"(?<=[。！？!?；;])|(?<=\.\s)")


class ModelMissing(RuntimeError):
    pass


def engine_available() -> bool:
    """本地小模型翻译所需的 CTranslate2 / SentencePiece 是否可用。"""
    for name in ("ctranslate2", "sentencepiece"):
        try:
            if importlib.util.find_spec(name) is None:
                return False
        except (ImportError, ValueError):
            return False
    return True


def engine_status() -> dict:
    available = engine_available()
    return {
        "available": available,
        "message": None if available else ENGINE_MISSING_MESSAGE,
    }


# ---------------------------------------------------------------- 设置

def load_settings(conn: sqlite3.Connection) -> dict:
    row = conn.execute(
        "SELECT value FROM app_settings WHERE key = ?", (SETTINGS_KEY,)).fetchone()
    settings = dict(DEFAULT_SETTINGS)
    if row is not None:
        try:
            stored = json.loads(row["value"])
        except (TypeError, ValueError):
            stored = {}
        if isinstance(stored, dict):
            if stored.get("backend") in BACKENDS:
                settings["backend"] = stored["backend"]
            if stored.get("direction") in DIRECTIONS:
                settings["direction"] = stored["direction"]
    return settings


def public_settings(conn: sqlite3.Connection) -> dict:
    return load_settings(conn)


def update_settings(conn: sqlite3.Connection, payload: dict) -> dict:
    settings = load_settings(conn)
    backend = payload.get("backend")
    if backend is not None:
        if backend not in BACKENDS:
            raise ValueError("翻译后端必须是 mt 或 llm")
        settings["backend"] = backend
    direction = payload.get("direction")
    if direction is not None:
        if direction not in DIRECTIONS:
            raise ValueError("翻译方向必须是 auto、zh-en 或 en-zh")
        settings["direction"] = direction
    conn.execute(
        "INSERT INTO app_settings (key, value) VALUES (?, ?)"
        " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (SETTINGS_KEY, json.dumps(settings, ensure_ascii=False)),
    )
    conn.commit()
    return settings


# ---------------------------------------------------------------- 模型目录

def models_root() -> Path:
    return config.app_home() / "models" / "translation"


def model_dir(pair: str) -> Path:
    return models_root() / pair


def _valid_pair(pair: str) -> str:
    if pair not in PAIRS:
        raise ValueError("翻译方向必须是 zh-en 或 en-zh")
    return pair


def _model_file(directory: Path) -> Path | None:
    """模型目录既支持平铺的 model.bin，也支持 Argos 包的 model/model.bin。"""
    for candidate in (directory / "model.bin", directory / "model" / "model.bin"):
        if candidate.is_file():
            return candidate
    return None


def _tokenizer_files(directory: Path) -> tuple[Path, Path | None] | None:
    """返回（源语言分词器, 目标语言分词器）。

    Argos 1.9 只带一个共享的 sentencepiece.model（源语言分词器），目标侧词表在
    `model/shared_vocabulary.json` 里，需要手动 detokenize。
    """
    for base in (directory, directory / "model"):
        source = base / "source.spm"
        target = base / "target.spm"
        if source.is_file() and target.is_file():
            return source, target
        shared = base / "sentencepiece.model"
        if shared.is_file():
            return shared, None
    return None


def _model_ready(pair: str) -> bool:
    directory = model_dir(pair)
    return _model_file(directory) is not None and _tokenizer_files(directory) is not None


def _dir_bytes(directory: Path) -> int:
    if not directory.is_dir():
        return 0
    return sum(item.stat().st_size for item in directory.rglob("*") if item.is_file())


_state: dict[str, dict] = {}
_state_lock = threading.Lock()
_download_locks = {pair: threading.Lock() for pair in PAIRS}


def _set_state(pair: str, **values) -> None:
    with _state_lock:
        current = _state.setdefault(pair, {"state": "missing", "progress": 0, "error": None})
        current.update(values)


def _pair_status(pair: str) -> dict:
    ready = _model_ready(pair)
    with _state_lock:
        current = dict(_state.get(pair, {}))
    state = current.get("state") or ("ready" if ready else "missing")
    if ready:
        state = "ready"
    return {
        "pair": pair,
        "state": state,
        "progress": 1.0 if state == "ready" else float(current.get("progress") or 0),
        "bytes": _dir_bytes(model_dir(pair)),
        "error": current.get("error"),
    }


def models_status() -> dict:
    return {pair: _pair_status(pair) for pair in PAIRS}


def _argos_link(pair: str) -> str:
    override = os.environ.get(
        f"SHIYUAN_TRANSLATION_PACKAGE_{pair.upper().replace('-', '_')}")
    if override:
        return override
    source, target = pair.split("-")
    request = urllib.request.Request(ARGOS_INDEX_URL, headers={"User-Agent": "SourceLoom"})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            index = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        raise ModelMissing(f"无法获取翻译模型目录：{exc}") from exc
    for entry in index if isinstance(index, list) else []:
        if entry.get("from_code") != source or entry.get("to_code") != target:
            continue
        for link in entry.get("links") or []:
            if isinstance(link, str) and link.startswith("http"):
                return link
    raise ModelMissing(f"没有找到 {pair} 的可用翻译模型")


def _download_worker(pair: str) -> None:
    directory = model_dir(pair)
    temporary = models_root() / f"{pair}.download"
    archive = models_root() / f"{pair}.argosmodel"
    try:
        link = _argos_link(pair)
        models_root().mkdir(parents=True, exist_ok=True)
        request = urllib.request.Request(link, headers={"User-Agent": "SourceLoom"})
        with urllib.request.urlopen(request, timeout=60) as response:
            total = int(response.headers.get("Content-Length") or 0)
            done = 0
            with open(archive, "wb") as handle:
                while True:
                    block = response.read(1024 * 256)
                    if not block:
                        break
                    handle.write(block)
                    done += len(block)
                    if total:
                        _set_state(pair, progress=round(done / total * 0.8, 3))
        if temporary.exists():
            shutil.rmtree(temporary)
        temporary.mkdir(parents=True)
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(temporary)
        source_dir = None
        for candidate in [temporary, *[item for item in temporary.rglob("*") if item.is_dir()]]:
            if _model_file(candidate) is not None and _tokenizer_files(candidate) is not None:
                source_dir = candidate
                break
        if source_dir is None:
            raise ModelMissing("翻译模型包缺少 model.bin 或分词器（source.spm / sentencepiece.model）")
        if directory.exists():
            shutil.rmtree(directory)
        shutil.move(str(source_dir), str(directory))
        _clear_translator(pair)
        _set_state(pair, state="ready", progress=1.0, error=None)
    except Exception as exc:  # noqa: BLE001 - 下载失败要把原因留给界面
        _set_state(pair, state="error", progress=0, error=str(exc))
    finally:
        for leftover in (archive, temporary):
            if leftover.exists():
                shutil.rmtree(leftover, ignore_errors=True) if leftover.is_dir() else leftover.unlink(
                    missing_ok=True)
        _download_locks[pair].release()


def start_download(pair: str) -> dict:
    _valid_pair(pair)
    if not engine_available():
        raise ModelMissing(ENGINE_MISSING_MESSAGE)
    if _model_ready(pair):
        return _pair_status(pair)
    if not _download_locks[pair].acquire(blocking=False):
        return _pair_status(pair)
    _set_state(pair, state="downloading", progress=0, error=None)
    threading.Thread(target=_download_worker, args=(pair,), daemon=True).start()
    return _pair_status(pair)


def delete_model(pair: str) -> dict:
    _valid_pair(pair)
    directory = model_dir(pair)
    if directory.exists():
        shutil.rmtree(directory, ignore_errors=True)
    _clear_translator(pair)
    _set_state(pair, state="missing", progress=0, error=None)
    return _pair_status(pair)


# ---------------------------------------------------------------- 翻译器

_translator_cache: dict[str, tuple] = {}
_translator_lock = threading.Lock()


def _clear_translator(pair: str) -> None:
    with _translator_lock:
        _translator_cache.pop(pair, None)


def _load_translator(pair: str) -> tuple:
    if not _model_ready(pair):
        raise ModelMissing("翻译模型尚未下载，请先下载模型")
    try:
        import ctranslate2
        import sentencepiece
    except ImportError as exc:  # pragma: no cover - 缺依赖时给出可操作提示
        raise ModelMissing(ENGINE_MISSING_MESSAGE) from exc
    with _translator_lock:
        cached = _translator_cache.get(pair)
        if cached is not None:
            return cached
        _translator_cache.clear()  # 同时只驻留一个方向，避免内存翻倍
        directory = model_dir(pair)
        model_file = _model_file(directory)
        tokenizers = _tokenizer_files(directory)
        if model_file is None or tokenizers is None:
            raise ModelMissing("翻译模型文件不完整，请重新下载")
        translator = ctranslate2.Translator(
            str(model_file.parent), device="cpu", compute_type="int8",
            inter_threads=1, intra_threads=0,
        )
        source_path, target_path = tokenizers
        # 用 model_proto 读字节而不是路径：Windows 下数据目录可能含中文，
        # sentencepiece 的 C++ 层按路径加载会报 NOT_FOUND。
        source = sentencepiece.SentencePieceProcessor(
            model_proto=source_path.read_bytes())
        target = (
            sentencepiece.SentencePieceProcessor(model_proto=target_path.read_bytes())
            if target_path is not None else None
        )
        cached = (translator, source, target)
        _translator_cache[pair] = cached
        return cached


def _split_long(text: str, limit: int = 800) -> list[str]:
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    current = ""
    for piece in _SENTENCE_RE.split(text):
        if not piece:
            continue
        if current and len(current) + len(piece) > limit:
            chunks.append(current)
            current = piece
        else:
            current += piece
    if current:
        chunks.append(current)
    return chunks


def _needs_translation(text: str) -> bool:
    return bool(re.search(r"[A-Za-z\u4e00-\u9fff]", text))


def _detokenize(tokens: list[str]) -> str:
    """把目标词表里的 SentencePiece 片段还原成文本（Argos 1.9 只有一个共享分词器）。"""
    text = "".join(tokens).replace("\u2581", " ").replace("<unk>", "")
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\s+([,.;:!?%)\]}])", r"\1", text)
    text = re.sub(r"([(\[{])\s+", r"\1", text)
    return text


def _translate_mt(pair: str, segments: list[str]) -> list[str]:
    translator, source, target = _load_translator(pair)
    items: list[tuple[str, str, str]] = []
    for segment in segments:
        core = segment.strip()
        if not core:
            items.append(("", "", segment))
            continue
        lead = segment[:len(segment) - len(segment.lstrip())]
        trail = segment[len(segment.rstrip()):]
        items.append((lead, core, trail))

    cores: list[str] = []
    pending: list[bool] = []
    for _, core, _ in items:
        if core and _needs_translation(core):
            pending.append(True)
            cores.extend(_split_long(core))
        else:
            pending.append(False)

    outputs: list[str] = []
    for start in range(0, len(cores), 24):
        batch = cores[start:start + 24]
        tokens = [source.encode(item, out_type=str) + ["</s>"] for item in batch]
        results = translator.translate_batch(tokens, beam_size=4, max_batch_size=24)
        for result in results:
            pieces = result.hypotheses[0]
            if pieces and pieces[-1] == "</s>":
                pieces = pieces[:-1]
            text = target.decode(pieces) if target is not None else _detokenize(pieces)
            outputs.append(text.strip())
    iterator = iter(outputs)
    translated: list[str] = []
    for (lead, core, trail), should in zip(items, pending):
        if not should:
            translated.append(lead + core + trail)
            continue
        count = len(_split_long(core))
        translated.append(lead + "".join(next(iterator) for _ in range(count)) + trail)
    return translated


def prepare_markdown(text: str) -> list[tuple[str, str]]:
    """把 Markdown 拆成「原样保留」与「需要翻译」两类片段，保持顺序。"""
    parts: list[tuple[str, str]] = []
    body = text
    # YAML frontmatter 原样保留。
    if body.startswith("---"):
        end = body.find("\n---", 3)
        if end != -1:
            end = body.find("\n", end + 1)
            if end == -1:
                end = len(body) - 1
            parts.append(("keep", body[:end + 1]))
            body = body[end + 1:]

    in_fence = False
    for line in body.splitlines(keepends=True):
        content = line.rstrip("\r\n")
        ending = line[len(content):]
        if _FENCE_RE.match(content):
            in_fence = not in_fence
            parts.append(("keep", line))
            continue
        if in_fence:
            parts.append(("keep", line))
            continue
        if not content.strip():
            parts.append(("keep", line))
            continue
        if _TABLE_RULE_RE.match(content) and "|" in content and "-" in content:
            parts.append(("keep", line))
            continue
        prefix = ""
        rest = content
        matched = _LIST_PREFIX_RE.match(content)
        if matched:
            prefix = matched.group(1)
            rest = content[len(prefix):]
            parts.append(("keep", prefix))
        cursor = 0
        for found in _PREPARE_RE.finditer(rest):
            if found.start() > cursor:
                parts.append(("text", rest[cursor:found.start()]))
            parts.append(("keep", found.group(0)))
            cursor = found.end()
        if cursor < len(rest):
            parts.append(("text", rest[cursor:]))
        parts.append(("keep", ending))
    return parts


def detect_direction(text: str) -> str:
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    letters = len(re.findall(r"[A-Za-z]", text))
    if cjk + letters == 0:
        return "zh-en"
    return "zh-en" if cjk / (cjk + letters) >= 0.3 else "en-zh"


def _translate_llm(conn: sqlite3.Connection, text: str, pair: str) -> str:
    settings = model_settings.load_settings(conn)
    if not knowledge.generated_enabled(settings):
        raise ValueError("尚未配置可用的本地或云端生成模型")
    target = "英文" if pair == "zh-en" else "中文"
    system = (
        f"你是专业翻译。把用户提供的 Markdown 内容完整翻译成{target}，保留标题、列表、"
        "表格、代码块与行内代码等 Markdown 结构。形如【姓名1】【公司2】的占位符必须"
        "原样保留，不得翻译、改写或替换。只输出译文，不要解释。"
    )
    # 推理模型会先消耗输出额度做思考，额度不够时正文为空；按原文长度给足输出空间
    budget = min(16000, 3000 + len(text) * 2)
    content = knowledge._request(
        settings,
        [{"role": "system", "content": system}, {"role": "user", "content": text}],
        knowledge.timeout(),
        json_mode=False,  # 译文是纯文本，不能要求 JSON 输出
        max_tokens=budget,
    )
    return (content or "").strip()


def translate(conn: sqlite3.Connection, text: str, *, direction: str | None = None,
              backend: str | None = None) -> dict:
    text = text or ""
    if not text.strip():
        raise ValueError("没有可翻译的正文")
    if len(text) > MAX_CHARS:
        raise ValueError(f"单次翻译最多 {MAX_CHARS} 字，请分段后再试")
    settings = load_settings(conn)
    pair = direction or settings["direction"]
    if pair == "auto":
        pair = detect_direction(text)
    _valid_pair(pair)
    mode = backend or settings["backend"]
    if mode not in BACKENDS:
        raise ValueError("翻译后端必须是 mt 或 llm")

    if mode == "llm":
        return {"text": _translate_llm(conn, text, pair), "direction": pair, "backend": mode}

    if not engine_available():
        raise ModelMissing(ENGINE_MISSING_MESSAGE)
    if not _model_ready(pair):
        raise ModelMissing("翻译模型尚未下载，请先在翻译页下载模型")
    parts = prepare_markdown(text)
    segments = [value for kind, value in parts if kind == "text"]
    translated = _translate_mt(pair, segments)
    iterator = iter(translated)
    pieces: list[str] = []
    for kind, value in parts:
        pieces.append(value if kind == "keep" else next(iterator, value))
    return {"text": "".join(pieces), "direction": pair, "backend": mode}
