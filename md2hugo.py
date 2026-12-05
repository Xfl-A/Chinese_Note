#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
md2hugo.py — 将 Markdown 文件夹压缩包转换为 Hugo 站点。

特点：
  * 只使用 Python 标准库，不需要 pip 安装依赖。
  * 默认把 Hugo 站点源码输出到脚本所在目录。
  * 同名的 xxx.md 与 xxx/ 会合并成一个章节页。
  * 只有文件夹、没有索引 Markdown 时，自动生成章节页。
  * 侧边栏是递归树，可逐级展开/收起，也可整体收起。
  * 正文标题可逐个折叠，默认启用，可用 --no-collapse-headings 关闭。
  * 站内链接支持悬停/长按预览，默认启用，可用 --no-link-preview 关闭。
  * 自动改写 .md 内部链接、思源块 ID 锚点和图片等资源路径。

用法：
  python md2hugo.py markdown.zip
  python md2hugo.py markdown.zip --output site
  python md2hugo.py markdown.zip --no-collapse-headings
  python md2hugo.py --help
"""

from __future__ import annotations

import argparse
import html
import json
import posixpath
import re
import shutil
import sys
import tempfile
import unicodedata
import urllib.parse
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator, Optional

MD_EXTS = (".md", ".markdown", ".mdown", ".mkd")
INDEX_NAMES = ("_index.md", "index.md", "readme.md")
IGNORED_NAMES = {"thumbs.db", ".ds_store"}
GENERATED_DIRS = ("content", "layouts", "static")


# ---------------------------------------------------------------------------
# 数据模型
# ---------------------------------------------------------------------------


@dataclass
class Node:
    title: str
    kind: str  # "section" 或 "page"
    rel_dir: str = ""  # 源目录相对路径，POSIX 风格，无首尾斜杠
    source_rel: Optional[str] = None  # 内容来源 md 文件
    body: str = ""
    output_rel: str = ""  # content 下不含扩展名的路径
    url: str = "/"  # 已 URL 编码的站点绝对路径
    url_raw: str = "/"  # 未编码的站点绝对路径，用于 front matter 的 url
    children: list["Node"] = field(default_factory=list)
    weight: int = 0


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------


def natural_key(value: str) -> list[tuple[int, object]]:
    """自然排序键，兼容中文和数字编号。"""
    value = unicodedata.normalize("NFKC", value).casefold()
    parts = re.split(r"(\d+)", value)
    return [(0, int(part)) if part.isdigit() else (1, part) for part in parts if part]


def to_rel(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def join_rel(left: str, right: str) -> str:
    left = left.strip("/")
    right = right.strip("/")
    if left and right:
        return f"{left}/{right}"
    return left or right


def strip_md(value: str) -> str:
    low = value.lower()
    for ext in MD_EXTS:
        if low.endswith(ext):
            return value[: -len(ext)]
    return value


def is_md(path: Path) -> bool:
    return path.suffix.lower() in MD_EXTS


def is_hidden_rel(path: Path, root: Path) -> bool:
    rel = path.relative_to(root)
    return any(
        part.startswith(".") or part == "__MACOSX" or part.lower() in IGNORED_NAMES
        for part in rel.parts
    )


def norm_key(value: str) -> str:
    text = str(value).replace("\\", "/")
    text = posixpath.normpath(text)
    if text == ".":
        text = ""
    return text.strip("/").casefold()


def url_paths(rel: str) -> tuple[str, str]:
    """返回 (未编码路径, 已编码路径)，两者都以 / 开头和结尾。"""
    rel = rel.strip("/")
    if not rel:
        return "/", "/"
    raw = f"/{rel}/"
    return raw, urllib.parse.quote(raw, safe="/")


def ensure_slash(value: str) -> str:
    return value if value.endswith("/") else value + "/"


def md_escape(text: str) -> str:
    return re.sub(r"([\\`*_\[\]<>])", r"\\\1", text)


def read_text(path: Path) -> str:
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def strip_front_matter(text: str) -> str:
    text = text.lstrip("\ufeff")
    if text.startswith("---"):
        match = re.match(r"^---\r?\n.*?\r?\n---\r?\n?", text, re.S)
        if match:
            return text[match.end() :]
    if text.startswith("+++"):
        match = re.match(r"^\+\+\+\r?\n.*?\r?\n\+\+\+\r?\n?", text, re.S)
        if match:
            return text[match.end() :]
    return text


def derive_title(zip_path: Path) -> str:
    name = zip_path.name
    if name.lower().endswith(".zip"):
        name = name[:-4]
    if name.lower().endswith(".md"):
        name = name[:-3]
    return name or "文档"


# ---------------------------------------------------------------------------
# zip 读取
# ---------------------------------------------------------------------------


def decode_zip_name(info: zipfile.ZipInfo) -> str:
    name = info.filename
    if info.flag_bits & 0x800:
        return name
    try:
        raw = name.encode("cp437")
    except UnicodeEncodeError:
        return name
    for encoding in ("utf-8", "gb18030", "gbk"):
        try:
            decoded = raw.decode(encoding)
        except UnicodeDecodeError:
            continue
        if decoded:
            return decoded
    return name


def extract_zip(zip_path: Path, dest: Path, strip_root: str) -> Path:
    entries: list[tuple[zipfile.ZipInfo, list[str], bool]] = []
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            name = decode_zip_name(info).replace("\\", "/")
            if not name or name.startswith("/") or re.match(r"^[A-Za-z]:", name):
                continue
            parts = [part for part in name.split("/") if part not in ("", ".", "..")]
            if not parts:
                continue
            if parts[0] == "__MACOSX":
                continue
            if any(part.lower() in IGNORED_NAMES for part in parts):
                continue
            entries.append((info, parts, info.is_dir() or name.endswith("/")))

    if strip_root != "no" and entries:
        first_parts = {parts[0] for _, parts, is_dir in entries if not is_dir}
        all_nested = all(len(parts) >= 2 for _, parts, _ in entries)
        if strip_root == "yes" or (strip_root == "auto" and len(first_parts) == 1 and all_nested):
            root_name = next(iter(first_parts)) if len(first_parts) == 1 else None
            if root_name and all(parts[0] == root_name for _, parts, _ in entries):
                stripped = []
                for info, parts, is_dir in entries:
                    if len(parts) > 1:
                        stripped.append((info, parts[1:], is_dir))
                entries = stripped

    with zipfile.ZipFile(zip_path) as zf:
        for info, parts, is_dir in entries:
            target = dest.joinpath(*parts)
            if is_dir:
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, target.open("wb") as out:
                shutil.copyfileobj(src, out)
    return dest


# ---------------------------------------------------------------------------
# 构建文档树
# ---------------------------------------------------------------------------


def build_tree(root: Path, site_title: str) -> tuple[Node, list[str]]:
    warnings: list[str] = []
    consumed: set[Path] = set()

    def visible_files(directory: Path) -> list[Path]:
        return sorted(
            [
                path
                for path in directory.iterdir()
                if path.is_file()
                and not path.name.startswith(".")
                and path.name.lower() not in IGNORED_NAMES
            ],
            key=lambda path: natural_key(path.name),
        )

    def visible_dirs(directory: Path) -> list[Path]:
        return sorted(
            [
                path
                for path in directory.iterdir()
                if path.is_dir()
                and not path.name.startswith(".")
                and path.name != "__MACOSX"
            ],
            key=lambda path: natural_key(path.name),
        )

    def find_index_candidates(directory: Path, is_root: bool) -> list[Path]:
        candidates: list[Path] = []
        if not is_root:
            for ext in MD_EXTS:
                sibling = directory.parent / (directory.name + ext)
                if sibling.is_file():
                    candidates.append(sibling)
                    break
        files = visible_files(directory)
        by_lower = {path.name.lower(): path for path in files}
        for name in INDEX_NAMES:
            candidate = by_lower.get(name)
            if candidate is not None and candidate not in candidates:
                candidates.append(candidate)
        return candidates

    def build(directory: Path, rel_dir: str, is_root: bool) -> Optional[Node]:
        if not is_root and directory.name.lower() == "assets":
            # assets 文件夹只作为附件保留（复制到 static/media），
            # 不生成章节页、不生成 _index.md，里面的东西保持原样。
            return None
        files = visible_files(directory)
        index_candidates = find_index_candidates(directory, is_root)
        index_path = index_candidates[0] if index_candidates else None
        for candidate in index_candidates:
            consumed.add(candidate)

        title = site_title if is_root else directory.name
        raw_url, encoded_url = url_paths(rel_dir)
        node = Node(
            title=title,
            kind="section",
            rel_dir=rel_dir,
            url=encoded_url,
            url_raw=raw_url,
        )
        if index_path is not None:
            node.source_rel = to_rel(index_path, root)
            node.body = strip_front_matter(read_text(index_path))

        # 先处理子目录：子目录会把同名的 xxx.md 标记为已消费。
        for subdir in visible_dirs(directory):
            child = build(subdir, join_rel(rel_dir, subdir.name), False)
            if child is not None:
                node.children.append(child)

        # 再处理普通 Markdown 文件。
        for file_path in files:
            if not is_md(file_path) or file_path in consumed:
                continue
            if file_path.name.lower() in INDEX_NAMES:
                continue
            rel = to_rel(file_path, root)
            output_rel = strip_md(rel)
            raw_url, encoded_url = url_paths(output_rel)
            node.children.append(
                Node(
                    title=file_path.stem,
                    kind="page",
                    rel_dir=rel_dir,
                    source_rel=rel,
                    body=strip_front_matter(read_text(file_path)),
                    output_rel=output_rel,
                    url=encoded_url,
                    url_raw=raw_url,
                )
            )

        node.children.sort(
            key=lambda child: (
                natural_key(child.title),
                0 if child.kind == "section" else 1,
            )
        )
        for index, child in enumerate(node.children, 1):
            child.weight = index * 10
        return node

    tree = build(root, "", True)
    return tree, warnings


def iter_nodes(node: Node) -> Iterator[Node]:
    yield node
    for child in node.children:
        yield from iter_nodes(child)


# ---------------------------------------------------------------------------
# 页面/资源映射
# ---------------------------------------------------------------------------


def build_maps(
    tree: Node, root: Path, warnings: list[str]
) -> tuple[dict[str, str], dict[str, str]]:
    pages: dict[str, str] = {}
    assets: dict[str, str] = {}

    def add(mapping: dict[str, str], key: str, value: str) -> None:
        normalized = norm_key(key)
        if not normalized and key != "":
            return
        if normalized in mapping and mapping[normalized] != value:
            warnings.append(f"页面路径重复，保留先出现的：{key}")
            return
        mapping[normalized] = value

    for node in iter_nodes(tree):
        if node.kind == "section":
            add(pages, node.rel_dir, node.url)
            if node.source_rel:
                add(pages, node.source_rel, node.url)
                add(pages, strip_md(node.source_rel), node.url)
            for name in ("index.md", "_index.md", "README.md"):
                add(pages, join_rel(node.rel_dir, name), node.url)
        else:
            add(pages, node.output_rel, node.url)
            if node.source_rel:
                add(pages, node.source_rel, node.url)
                add(pages, strip_md(node.source_rel), node.url)

    for path in root.rglob("*"):
        if not path.is_file() or is_md(path) or is_hidden_rel(path, root):
            continue
        rel = to_rel(path, root)
        add(assets, rel, "/media/" + urllib.parse.quote(rel, safe="/"))

    return pages, assets


# ---------------------------------------------------------------------------
# 链接改写
# ---------------------------------------------------------------------------


INLINE_LINK_RE = re.compile(
    r"(?P<bang>!?)\[(?P<label>(?:\\.|[^\]\\])*)\]"
    r"\(\s*(?P<url><[^>\n]*>|[^\s)]+(?:\([^)]*\)[^\s)]*)*)"
    r"(?P<title>\s+(?:\"[^\"]*\"|'[^']*'))?\s*\)"
)
HTML_ATTR_RE = re.compile(
    r"(?P<attr>\b(?:href|src))\s*=\s*(?P<quote>[\"'])(?P<url>.*?)(?P=quote)",
    re.I | re.S,
)
FENCE_RE = re.compile(r"(?ms)^(`{3,}|~{3,})[^\n]*\n.*?^\1\s*$")
INLINE_CODE_RE = re.compile(r"`[^`\n]*`")
HEADING_SPAN_RE = re.compile(
    r'^(#{1,6})[ \t]+<span\b[^>]*\bid="([^"]+)"[^>]*>\s*</span>[ \t]*(.*)$',
    re.M,
)
HIDDEN_SPAN_RE = re.compile(
    r"<span\b(?=[^>]*\bid=\"([^\"]+)\")"
    r"(?=[^>]*\bstyle=([\"'])[^\"']*display\s*:\s*none[^\"']*\2)[^>]*>\s*</span>",
    re.I,
)


def move_heading_ids(text: str) -> str:
    def repl(match: re.Match[str]) -> str:
        heading, block_id, title = match.group(1), match.group(2), match.group(3).strip()
        if not title:
            title = block_id
        return f"{heading} {title} {{#{block_id}}}"

    return HEADING_SPAN_RE.sub(repl, text)


def replace_hidden_spans(text: str) -> str:
    def repl(match: re.Match[str]) -> str:
        return f'<span id="{match.group(1)}" class="block-anchor"></span>'

    return HIDDEN_SPAN_RE.sub(repl, text)


def resolve_url(
    raw: str,
    current_url: str,
    base_dir: str,
    pages: dict[str, str],
    assets: dict[str, str],
    is_image: bool,
    warnings: list[str],
) -> Optional[str]:
    raw = raw.strip()
    if not raw or raw.startswith("#"):
        return None

    split = urllib.parse.urlsplit(raw)
    if split.scheme or split.netloc:
        return None
    if not split.path:
        return None

    path = urllib.parse.unquote(split.path).replace("\\", "/")
    if path.startswith("/"):
        combined = path.lstrip("/")
    else:
        combined = posixpath.join(base_dir, path) if base_dir else path
    normalized = posixpath.normpath(combined)
    if normalized == ".":
        normalized = ""
    if normalized == ".." or normalized.startswith("../"):
        warnings.append(f"链接超出根目录，已保留原样：{raw}")
        return None

    keys: list[str] = []

    def add_key(value: str) -> None:
        key = norm_key(value)
        if key not in keys:
            keys.append(key)

    add_key(normalized)
    if normalized.lower().endswith(MD_EXTS):
        add_key(strip_md(normalized))
    else:
        add_key(normalized + ".md")
        add_key(normalized + "/index.md")
        add_key(normalized + "/_index.md")
        add_key(normalized + "/README.md")
    if normalized.lower().endswith(("/index.md", "/_index.md", "/readme.md")):
        add_key(posixpath.dirname(normalized))

    target: Optional[str] = None
    if is_image:
        for key in keys:
            if key in assets:
                target = assets[key]
                break
        if target is None:
            for key in keys:
                if key in pages:
                    target = pages[key]
                    break
    else:
        for key in keys:
            if key in pages:
                target = pages[key]
                break
        if target is None:
            for key in keys:
                if key in assets:
                    target = assets[key]
                    break

    if target is None:
        warnings.append(f"无法解析链接，已保留原样：{raw}")
        return None

    rel = posixpath.relpath(target.rstrip("/") or "/", current_url.rstrip("/") or "/")
    if target.endswith("/"):
        rel = rel.rstrip("/") + "/"
    if rel == ".":
        rel = "./"
    if split.query:
        rel += "?" + split.query
    if split.fragment:
        rel += "#" + urllib.parse.quote(urllib.parse.unquote(split.fragment), safe="")
    return rel


def rewrite_links(
    text: str,
    current_url: str,
    base_dir: str,
    pages: dict[str, str],
    assets: dict[str, str],
    warnings: list[str],
) -> str:
    placeholders: dict[str, str] = {}

    def stash(match: re.Match[str]) -> str:
        key = f"\x00MD2HUGO{len(placeholders)}\x00"
        placeholders[key] = match.group(0)
        return key

    text = FENCE_RE.sub(stash, text)
    text = INLINE_CODE_RE.sub(stash, text)

    def link_repl(match: re.Match[str]) -> str:
        bang = match.group("bang") or ""
        label = match.group("label")
        raw = match.group("url")
        title = match.group("title") or ""
        wrapped = raw.startswith("<") and raw.endswith(">")
        core = raw[1:-1] if wrapped else raw
        new = resolve_url(
            core,
            current_url,
            base_dir,
            pages,
            assets,
            is_image=bool(bang),
            warnings=warnings,
        )
        if new is None:
            return match.group(0)
        if wrapped:
            new = f"<{new}>"
        return f"{bang}[{label}]({new}{title})"

    text = INLINE_LINK_RE.sub(link_repl, text)

    def attr_repl(match: re.Match[str]) -> str:
        attr = match.group("attr")
        quote = match.group("quote")
        raw = match.group("url")
        new = resolve_url(
            raw,
            current_url,
            base_dir,
            pages,
            assets,
            is_image=attr.lower() == "src",
            warnings=warnings,
        )
        if new is None:
            return match.group(0)
        return f"{attr}={quote}{new}{quote}"

    text = HTML_ATTR_RE.sub(attr_repl, text)
    for key, value in placeholders.items():
        text = text.replace(key, value)
    return text


def ensure_h1(body: str, title: str) -> str:
    body = body.strip("\n")
    if not body.strip():
        return f"# {md_escape(title)}\n"
    for line in body.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if re.match(r"^#\s+\S", stripped) or re.match(r"^<h1\b", stripped, re.I):
            return body + "\n"
        break
    return f"# {md_escape(title)}\n\n{body}\n"


def front_matter(title: str, weight: int, url_raw: Optional[str] = None) -> str:
    lines = [
        "---",
        f"title: {json.dumps(title, ensure_ascii=False)}",
        f"weight: {weight}",
    ]
    if url_raw and url_raw != "/":
        lines.append(f"url: {json.dumps(url_raw, ensure_ascii=False)}")
    lines.append("---")
    return "\n".join(lines) + "\n\n"


# ---------------------------------------------------------------------------
# 输出
# ---------------------------------------------------------------------------


def write_content(
    tree: Node,
    output: Path,
    pages: dict[str, str],
    assets: dict[str, str],
    warnings: list[str],
) -> None:
    content_dir = output / "content"
    for node in iter_nodes(tree):
        body = move_heading_ids(node.body)
        body = replace_hidden_spans(body)
        base_dir = posixpath.dirname(node.source_rel) if node.source_rel else node.rel_dir
        body = rewrite_links(body, node.url, base_dir, pages, assets, warnings)
        body = convert_callouts(body)
        body = ensure_h1(body, node.title)
        text = front_matter(node.title, node.weight, node.url_raw) + body

        if node.kind == "section":
            target = content_dir / node.rel_dir / "_index.md" if node.rel_dir else content_dir / "_index.md"
        else:
            target = content_dir / (node.output_rel + ".md")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")


def copy_assets(root: Path, output: Path, warnings: list[str]) -> int:
    count = 0
    for path in root.rglob("*"):
        if not path.is_file() or is_md(path) or is_hidden_rel(path, root):
            continue
        rel = to_rel(path, root)
        target = output / "static" / "media" / Path(*rel.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
        count += 1
    return count


def clean_output(output: Path) -> None:
    for name in GENERATED_DIRS:
        path = output / name
        if path.exists():
            shutil.rmtree(path)
    config = output / "hugo.toml"
    if config.exists():
        config.unlink()
    workflow = output / ".github" / "workflows" / "hugo.yml"
    if workflow.exists():
        workflow.unlink()
    resources = output / "resources"
    if resources.exists():
        shutil.rmtree(resources)


def ensure_gitignore(path: Path, source: Optional[Path] = None) -> None:
    entries = [
        "# Hugo build output",
        "/public/",
        "/resources/",
        ".hugo_build.lock",
        "# Python",
        "__pycache__/",
        "*.pyc",
        "# Test output",
        "/test/output*/",
        "/test/assets_case.zip",
        "# OS",
        ".DS_Store",
        "Thumbs.db",
    ]
    if source is not None:
        # 调用时传入的导出包（思源笔记 zip）也加入忽略范围。
        try:
            entry = source.relative_to(path.parent).as_posix()
        except ValueError:
            entry = source.name
        entries.append(entry)
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    existing_lines = {line.strip() for line in existing.splitlines()}
    missing = [entry for entry in entries if entry not in existing_lines]
    if not missing:
        return
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        if existing and not existing.endswith("\n"):
            handle.write("\n")
        handle.write("\n".join(missing) + "\n")


def write_readme(output: Path, title: str) -> None:
    path = output / "README.md"
    if path.exists():
        return
    path.write_text(
        f"""# {title}

本目录是由 `md2hugo.py` 从 Markdown 压缩包转换生成的 Hugo 站点源码。

## 本地预览

1. 安装 [Hugo Extended](https://gohugo.io/installation/)。
2. 在本目录运行：

   ```bash
   hugo server
   ```

## 重新生成

```bash
python md2hugo.py path/to/markdown.zip
```

## 标题折叠

生成的站点默认启用标题折叠：正文中每个 Markdown 标题左侧会出现箭头按钮，点击可折叠该标题下的内容。

如果不需要折叠，生成时加上：

```bash
python md2hugo.py path/to/markdown.zip --no-collapse-headings
```

## 链接预览

正文中的站内链接支持预览：

- 电脑端：鼠标悬停约 0.3 秒，显示目标页标题和对应内容。
- 手机/平板：长按链接约 0.4 秒，显示底部预览面板（会替代浏览器原生长按菜单）。

如果引用的是标题块，预览会显示该标题及其下的内容；如果引用的是内容块，只显示该块。

链接预览默认开启，不需要时生成时加上：

```bash
python md2hugo.py path/to/markdown.zip --no-link-preview
```

## 进入站点时的第一页面

脚本默认会询问第一层页面名称（例如 `测试二.md`）。也可以直接指定：

```bash
python md2hugo.py path/to/markdown.zip --home 测试二.md
```

只支持第一层页面；名称不存在时，会自动使用第一层第一个页面。
非交互环境会自动使用第一层第一个页面，也可以用 `--no-prompt` 跳过询问。

## 发布到 GitHub Pages

1. 将本目录推送到 GitHub 仓库。
2. 打开仓库 **Settings → Pages**，把 **Build and deployment → Source** 设为 **GitHub Actions**。
3. 推送到 `main` 或 `master` 后，`.github/workflows/hugo.yml` 会自动构建并部署。

> 脚本不会执行任何 `git` 命令，push 由你手动完成。
""",
        encoding="utf-8",
        newline="\n",
    )


# ---------------------------------------------------------------------------
# GFM callout 转换
# ---------------------------------------------------------------------------


BLOCKQUOTE_RE = re.compile(r"(?ms)^(?:>[^\n]*(?:\n|$))+")
CALLOUT_MARKER_RE = re.compile(
    r"^>\s*\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]\s*(.*)$", re.I
)


def convert_callouts(text: str) -> str:
    """把 > [!NOTE] 这类 GFM callout 转成 Hugo shortcode。"""
    placeholders: dict[str, str] = {}

    def stash(match: re.Match[str]) -> str:
        key = f"\x00CALLOUT{len(placeholders)}\x00"
        placeholders[key] = match.group(0)
        return key

    text = FENCE_RE.sub(stash, text)
    text = INLINE_CODE_RE.sub(stash, text)

    def repl(match: re.Match[str]) -> str:
        block = match.group(0)
        lines = block.splitlines()
        if not lines:
            return block
        marker = CALLOUT_MARKER_RE.match(lines[0])
        if not marker:
            return block
        kind = marker.group(1).lower()
        first = marker.group(2).strip()
        body_lines = [first] if first else []
        for line in lines[1:]:
            if line.startswith(">"):
                line = line[1:]
                if line.startswith(" "):
                    line = line[1:]
            body_lines.append(line)
        body = "\n".join(body_lines).strip("\n")
        return (
            f'\n{{{{% callout type="{kind}" %}}}}\n'
            f"{body}\n"
            "{{% /callout %}}\n"
        )

    text = BLOCKQUOTE_RE.sub(repl, text)
    for key, value in placeholders.items():
        text = text.replace(key, value)
    return text


# ---------------------------------------------------------------------------
# 首页选择
# ---------------------------------------------------------------------------


def top_level_label(node: Node) -> str:
    if node.source_rel and "/" not in node.source_rel:
        return node.source_rel
    return node.title


def resolve_home(tree: Node, spec: str, warnings: list[str]) -> Optional[Node]:
    """只允许选择第一层页面；找不到时回退到第一层第一个页面。"""
    top = tree.children
    if not top:
        return None
    if spec:
        wanted = norm_key(spec)
        for node in top:
            candidates = [node.title, node.rel_dir, node.source_rel or "", node.output_rel]
            if node.kind == "section":
                # 文件夹形式的页面没有同名 .md，也允许用户按 “名称.md” 输入。
                candidates.extend([f"{node.title}.md", f"{node.rel_dir}.md"])
            if any(norm_key(candidate) == wanted for candidate in candidates if candidate):
                return node
        warnings.append(
            f"首页名称“{spec}”不是第一层页面，已改为第一层第一个页面：{top_level_label(top[0])}"
        )
    return top[0]


def prompt_home(tree: Node, warnings: list[str]) -> Optional[Node]:
    top = tree.children
    if not top:
        return None
    if not sys.stdin.isatty():
        return top[0]
    print("")
    print("请选择进入站点时的第一页面（只支持第一层，例如：测试二.md）")
    for index, node in enumerate(top, 1):
        print(f"  {index}. {top_level_label(node)}")
    print(f"直接回车使用第 1 个：{top_level_label(top[0])}")
    try:
        answer = input("> ").strip()
    except (EOFError, KeyboardInterrupt):
        print("")
        answer = ""
    if not answer:
        return top[0]
    if answer.isdigit():
        index = int(answer)
        if 1 <= index <= len(top):
            return top[index - 1]
        warnings.append(f"序号“{answer}”超出范围，已改为第一层第一个页面。")
        return top[0]
    return resolve_home(tree, answer, warnings)


def home_redirect_html(target_url: str, site_title: str) -> str:
    rel = posixpath.relpath(target_url.rstrip("/") or "/", "/")
    if target_url.endswith("/"):
        rel = rel.rstrip("/") + "/"
    if rel == ".":
        rel = "./"
    rel_html = html.escape(rel)
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(site_title)}</title>
  <meta http-equiv="refresh" content="0; url={rel_html}">
  <link rel="canonical" href="{rel_html}">
  <script>location.replace({json.dumps(rel)});</script>
</head>
<body>
  <p>正在跳转到 <a href="{rel_html}">首页</a>…</p>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# 模板与静态资源
# ---------------------------------------------------------------------------


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


BASE_TEMPLATE = """<!doctype html>
<html lang="zh-CN">
<head>
  {{ partial "head.html" . }}
</head>
<body{{ if .Site.Params.collapse_headings }} class="collapse-headings"{{ end }}>
  <a class="skip-link" href="#main-content">跳到正文</a>
  <div class="layout">
    {{ partial "sidebar.html" . }}
    <div class="sidebar-backdrop" id="sidebar-backdrop" aria-hidden="true"></div>
    <main class="main" id="main-content">
      {{ partial "topbar.html" . }}
      <div class="content-wrap">
        {{ block "main" . }}{{ end }}
        {{ partial "footer.html" . }}
      </div>
    </main>
  </div>
  <script src="{{ "md2hugo/site.js" | relURL }}"></script>
</body>
</html>
"""

HEAD_PARTIAL = r"""<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{ if .IsHome }}{{ .Site.Title }}{{ else }}{{ .Title }} · {{ .Site.Title }}{{ end }}</title>
<meta name="description" content="{{ with .Description }}{{ . }}{{ else }}{{ .Site.Params.description }}{{ end }}">
<link rel="stylesheet" href="{{ "md2hugo/style.css" | relURL }}">
{{ if and .Content (strings.Contains .Content "$") }}
<script>
window.MathJax = {
  tex: { inlineMath: [['$', '$'], ['\\(', '\\)']], displayMath: [['$$', '$$'], ['\\[', '\\]']] },
  options: { skipHtmlTags: ['script', 'noscript', 'style', 'textarea', 'pre', 'code'] }
};
</script>
<script defer src="https://cdn.jsdelivr.net/npm/mathjax@3/es5/tex-mml-chtml.js"></script>
{{ end }}
"""

SIDEBAR_PARTIAL = """<aside class="sidebar" id="sidebar" aria-label="文档导航">
  <div class="sidebar-inner">
    <div class="sidebar-head">
      <a class="site-title" href="{{ .Site.Home.Permalink }}">{{ .Site.Title }}</a>
      <button class="icon-button sidebar-close" id="sidebar-close" type="button" aria-label="收起侧边栏">×</button>
    </div>
    <div class="sidebar-scroll">
      <nav class="nav">
        <a class="nav-link nav-home{{ if .IsHome }} active{{ end }}" href="{{ .Site.BaseURL }}"{{ if .IsHome }} aria-current="page"{{ end }}>首页</a>
        {{ partial "nav-tree.html" (dict "pages" .Site.Home.Pages "current" .) }}
      </nav>
    </div>
  </div>
</aside>
"""

NAV_TREE_PARTIAL = """{{- $pages := .pages -}}
{{- $current := .current -}}
{{- if $pages -}}
<ul class="nav-list">
  {{- range $pages -}}
    {{- $hasChildren := gt (len .Pages) 0 -}}
    {{- $isCurrent := eq .RelPermalink $current.RelPermalink -}}
    {{- $isAncestor := and (ne .RelPermalink $current.RelPermalink) (hasPrefix $current.RelPermalink .RelPermalink) -}}
    {{- $isOpen := or $isCurrent $isAncestor -}}
    {{- $id := substr (md5 .RelPermalink) 0 10 -}}
    <li class="nav-item{{ if $hasChildren }} has-children{{ end }}">
      <div class="nav-row">
        {{- if $hasChildren -}}
        <button class="nav-toggle" type="button" aria-expanded="{{ if $isOpen }}true{{ else }}false{{ end }}" aria-controls="nav-children-{{ $id }}" aria-label="展开或收起 {{ .Title }}">
          <span class="chevron" aria-hidden="true"></span>
        </button>
        {{- else -}}
        <span class="nav-toggle-spacer" aria-hidden="true"></span>
        {{- end -}}
        <a class="nav-link{{ if $isCurrent }} active{{ end }}" href="{{ .RelPermalink }}"{{ if $isCurrent }} aria-current="page"{{ end }}>{{ .Title }}</a>
      </div>
      {{- if $hasChildren -}}
      <div class="nav-children" id="nav-children-{{ $id }}"{{ if not $isOpen }} hidden{{ end }}>
        {{ partial "nav-tree.html" (dict "pages" .Pages "current" $current) }}
      </div>
      {{- end -}}
    </li>
  {{- end -}}
</ul>
{{- end -}}
"""

TOPBAR_PARTIAL = """<header class="topbar">
  <button class="icon-button" id="sidebar-toggle" type="button" aria-label="展开或收起侧边栏" aria-controls="sidebar" aria-expanded="true">
    <span class="menu-icon" aria-hidden="true"></span>
  </button>
  <nav class="breadcrumbs" aria-label="面包屑">
    {{- range .Ancestors.Reverse -}}
      <a href="{{ .RelPermalink }}">{{ .Title }}</a>
      <span class="sep" aria-hidden="true">/</span>
    {{- end -}}
    <span class="current">{{ .Title }}</span>
  </nav>
</header>
"""

PAGE_CONTENT_PARTIAL = """<article class="content">
  {{ .Content }}
  {{ partial "subdocs.html" . }}
</article>
"""

SUBDOCS_PARTIAL = """{{- $children := .Pages -}}
{{- if gt (len $children) 0 -}}
<section class="subdocs">
  <h1 class="subdocs-title">子文档</h1>
  <ul class="subdocs-list">
    {{- range $children -}}
    <li><a href="{{ .RelPermalink }}">{{ .Title }}</a></li>
    {{- end -}}
  </ul>
</section>
{{- end -}}
"""

FOOTER_PARTIAL = """<footer class="site-footer">
  <p>由 Markdown 转换生成 · <a href="{{ .Site.Home.Permalink }}">{{ .Site.Title }}</a></p>
</footer>
"""

PAGE_TEMPLATE = """{{ define "main" }}{{ partial "page-content.html" . }}{{ end }}
"""

HOME_TEMPLATE = """{{ define "main" }}
<article class="content home">
  {{ .Content }}
  {{- if .Pages }}
  <h1 class="subdocs-title">文档</h1>
  <ul class="subdocs-list">
    {{- range .Pages }}
    <li><a href="{{ .RelPermalink }}">{{ .Title }}</a></li>
    {{- end }}
  </ul>
  {{- end }}
</article>
{{ end }}
"""

CALLOUT_SHORTCODE = """{{- $type := .Get "type" | default "note" -}}
{{- $labels := dict "note" "注意" "tip" "提示" "important" "重要" "warning" "警告" "caution" "危险" -}}
<div class="callout callout-{{ $type }}">
  <p class="callout-title">{{ index $labels $type | default "注意" }}</p>
  <div class="callout-body">{{ .Inner | safeHTML }}</div>
</div>
"""


def write_site_files(
    output: Path,
    title: str,
    base_url: str,
    hugo_version: str,
    no_workflow: bool,
    no_readme: bool,
    home_node: Optional[Node],
    collapse_headings: bool,
    link_preview: bool,
) -> None:
    output.mkdir(parents=True, exist_ok=True)
    write_text(
        output / "hugo.toml",
        hugo_config(title, base_url, collapse_headings),
    )
    write_text(output / "layouts" / "_default" / "baseof.html", BASE_TEMPLATE)
    write_text(output / "layouts" / "_default" / "single.html", PAGE_TEMPLATE)
    write_text(output / "layouts" / "_default" / "list.html", PAGE_TEMPLATE)
    write_text(output / "layouts" / "partials" / "head.html", HEAD_PARTIAL)
    write_text(output / "layouts" / "partials" / "sidebar.html", SIDEBAR_PARTIAL)
    write_text(output / "layouts" / "partials" / "nav-tree.html", NAV_TREE_PARTIAL)
    write_text(output / "layouts" / "partials" / "topbar.html", TOPBAR_PARTIAL)
    write_text(output / "layouts" / "partials" / "page-content.html", PAGE_CONTENT_PARTIAL)
    write_text(output / "layouts" / "partials" / "subdocs.html", SUBDOCS_PARTIAL)
    write_text(output / "layouts" / "partials" / "footer.html", FOOTER_PARTIAL)
    write_text(output / "layouts" / "shortcodes" / "callout.html", CALLOUT_SHORTCODE)
    if home_node is not None:
        write_text(
            output / "layouts" / "index.html",
            home_redirect_html(home_node.url, title),
        )
    else:
        write_text(output / "layouts" / "index.html", HOME_TEMPLATE)
    write_text(
        output / "static" / "md2hugo" / "style.css",
        STYLE_CSS + (LINK_PREVIEW_CSS if link_preview else ""),
    )
    write_text(
        output / "static" / "md2hugo" / "site.js",
        SITE_JS + (LINK_PREVIEW_JS if link_preview else ""),
    )
    write_text(output / "static" / ".nojekyll", "")
    if not no_workflow:
        workflow = WORKFLOW_YAML.replace("@@HUGO_VERSION@@", hugo_version)
        write_text(output / ".github" / "workflows" / "hugo.yml", workflow)
    if not no_readme:
        write_readme(output, title)


STYLE_CSS = """/* md2hugo 生成的主题样式 */
:root {
  --sidebar-width: 280px;
  --topbar-height: 56px;
  --bg: #ffffff;
  --fg: #1f2328;
  --muted: #656d76;
  --border: #d0d7de;
  --sidebar-bg: #f6f8fa;
  --hover: #eaeef2;
  --active-bg: #ddf4ff;
  --active-fg: #0969da;
  --accent: #0969da;
  --code-bg: #f6f8fa;
  --shadow: 0 8px 24px rgba(140, 149, 159, 0.2);
  --callout-note: #0969da;
  --callout-tip: #1a7f37;
  --callout-important: #8250df;
  --callout-warning: #9a6700;
  --callout-caution: #cf222e;
}

@media (prefers-color-scheme: dark) {
  :root {
    --bg: #0d1117;
    --fg: #e6edf3;
    --muted: #8b949e;
    --border: #30363d;
    --sidebar-bg: #010409;
    --hover: #161b22;
    --active-bg: #0c2d6b;
    --active-fg: #58a6ff;
    --accent: #58a6ff;
    --code-bg: #161b22;
    --shadow: 0 8px 24px rgba(1, 4, 9, 0.6);
    --callout-note: #58a6ff;
    --callout-tip: #3fb950;
    --callout-important: #bc8cff;
    --callout-warning: #d29922;
    --callout-caution: #f85149;
  }
}

*, *::before, *::after { box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; }
body {
  margin: 0;
  overflow: hidden;
  background: var(--bg);
  color: var(--fg);
  font-family: system-ui, -apple-system, "Segoe UI", "Microsoft YaHei",
    "PingFang SC", "Noto Sans CJK SC", "Source Han Sans SC", sans-serif;
  font-size: 16px;
  line-height: 1.75;
}
a { color: var(--accent); text-decoration: none; }
a:hover { text-decoration: underline; }
button { font: inherit; }
img { max-width: 100%; height: auto; }

.layout {
  display: flex;
  height: 100vh;
  height: 100dvh;
  overflow: hidden;
}

/* ---------- 侧边栏 ---------- */
.sidebar {
  flex: 0 0 var(--sidebar-width);
  width: var(--sidebar-width);
  min-width: 0;
  height: 100%;
  overflow: hidden;
  background: var(--sidebar-bg);
  border-right: 1px solid var(--border);
  transition: flex-basis 0.2s ease, width 0.2s ease;
}
.sidebar-inner {
  width: var(--sidebar-width);
  height: 100%;
  display: flex;
  flex-direction: column;
}
.sidebar-head {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 14px 16px;
  border-bottom: 1px solid var(--border);
}
.site-title {
  min-width: 0;
  overflow: hidden;
  color: var(--fg);
  font-size: 16px;
  font-weight: 700;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sidebar-scroll {
  flex: 1 1 auto;
  min-height: 0;
  overflow-x: hidden;
  overflow-y: auto;
  padding: 12px 8px 28px;
  scrollbar-gutter: stable;
}
body.sidebar-collapsed .sidebar {
  flex-basis: 0;
  width: 0;
  border-right: 0;
}

.icon-button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 36px;
  height: 36px;
  padding: 0;
  border: 1px solid transparent;
  border-radius: 6px;
  background: transparent;
  color: var(--fg);
  cursor: pointer;
}
.icon-button:hover { background: var(--hover); }
.icon-button:focus-visible,
.nav-toggle:focus-visible,
.heading-toggle:focus-visible,
.nav-link:focus-visible,
a:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}
.sidebar-close { font-size: 22px; line-height: 1; }

.menu-icon,
.menu-icon::before,
.menu-icon::after {
  display: block;
  width: 18px;
  height: 2px;
  border-radius: 1px;
  background: currentColor;
}
.menu-icon { position: relative; }
.menu-icon::before,
.menu-icon::after {
  position: absolute;
  left: 0;
  content: "";
}
.menu-icon::before { top: -6px; }
.menu-icon::after { top: 6px; }

/* ---------- 导航树 ---------- */
.nav { font-size: 14px; }
.nav-list { margin: 0; padding: 0; list-style: none; }
.nav-item { margin: 1px 0; }
.nav-row {
  display: flex;
  align-items: center;
  gap: 2px;
  border-radius: 6px;
}
.nav-row:hover { background: var(--hover); }
.nav-toggle {
  flex: 0 0 24px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 28px;
  padding: 0;
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: var(--muted);
  cursor: pointer;
}
.nav-toggle:hover { background: var(--border); }
.chevron {
  width: 0;
  height: 0;
  border-top: 4px solid transparent;
  border-bottom: 4px solid transparent;
  border-left: 5px solid currentColor;
  transition: transform 0.15s ease;
}
.nav-toggle[aria-expanded="true"] .chevron { transform: rotate(90deg); }
.nav-toggle-spacer {
  flex: 0 0 24px;
  width: 24px;
}
.nav-link {
  flex: 1 1 auto;
  min-width: 0;
  display: block;
  padding: 5px 8px 5px 0;
  overflow: hidden;
  border-radius: 4px;
  color: var(--fg);
  text-decoration: none;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.nav-link:hover { text-decoration: none; }
.nav-link.active { color: var(--active-fg); font-weight: 600; }
.nav-home {
  margin-bottom: 6px;
  padding: 6px 8px;
  font-weight: 600;
}
.nav-home.active { background: var(--active-bg); }
.nav-children {
  margin-left: 14px;
  padding-left: 8px;
  border-left: 1px solid var(--border);
}
.nav-children[hidden] { display: none; }

/* ---------- 正文区域 ---------- */
.main {
  flex: 1 1 auto;
  min-width: 0;
  height: 100%;
  overflow-x: hidden;
  overflow-y: auto;
  scroll-behavior: smooth;
}
.topbar {
  position: sticky;
  top: 0;
  z-index: 20;
  display: flex;
  align-items: center;
  gap: 12px;
  height: var(--topbar-height);
  padding: 0 24px;
  background: var(--bg);
  border-bottom: 1px solid var(--border);
}
.breadcrumbs {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  overflow: hidden;
  color: var(--muted);
  font-size: 13px;
  white-space: nowrap;
}
.breadcrumbs a { color: var(--muted); }
.breadcrumbs .current {
  overflow: hidden;
  color: var(--fg);
  font-weight: 600;
  text-overflow: ellipsis;
}
.breadcrumbs .sep { opacity: 0.6; }

.content-wrap {
  width: 100%;
  max-width: 920px;
  margin: 0 auto;
  padding: 32px 40px 72px;
}
.content {
  overflow-wrap: anywhere;
  line-height: 1.8;
}
.content > :first-child { margin-top: 0; }
.content h1,
.content h2,
.content h3,
.content h4,
.content h5,
.content h6 {
  margin: 1.6em 0 0.6em;
  line-height: 1.3;
  scroll-margin-top: calc(var(--topbar-height) + 16px);
}
.heading-toggle {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  margin-left: -20px;
  padding: 0;
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: var(--muted);
  cursor: pointer;
  vertical-align: middle;
  opacity: 0.55;
}
.heading-toggle:hover {
  background: var(--hover);
  color: var(--fg);
}
.heading-toggle[aria-expanded="false"] { opacity: 1; }
.heading-toggle[aria-expanded="true"] .chevron { transform: rotate(90deg); }
.content .heading-collapsed { display: none !important; }
.content h1 { font-size: 2em; }
.content h2 { font-size: 1.5em; }
.content h3 { font-size: 1.25em; }
.content h4 { font-size: 1.1em; }
.content h5,
.content h6 { font-size: 1em; color: var(--muted); }
.content p { margin: 0.8em 0; }
.content ul,
.content ol { padding-left: 1.6em; }
.content li { margin: 0.3em 0; }
.content hr { border: 0; border-top: 1px solid var(--border); margin: 2em 0; }
.content code {
  padding: 0.15em 0.35em;
  border-radius: 4px;
  background: var(--code-bg);
  font-family: ui-monospace, SFMono-Regular, "SF Mono", Consolas,
    "Liberation Mono", monospace;
  font-size: 0.9em;
}
.content pre {
  margin: 1em 0;
  padding: 16px;
  overflow-x: auto;
  border-radius: 8px;
  background: var(--code-bg);
}
.content pre code { padding: 0; background: none; font-size: 0.875em; }
.content blockquote {
  margin: 1em 0;
  padding: 0.6em 1em;
  border-left: 4px solid var(--border);
  border-radius: 0 6px 6px 0;
  background: var(--sidebar-bg);
  color: var(--muted);
}
.content blockquote > :first-child { margin-top: 0; }
.content blockquote > :last-child { margin-bottom: 0; }
.table-wrap {
  margin: 1em 0;
  overflow-x: auto;
}
.table-wrap table { margin: 0; }
.content table {
  width: 100%;
  border-collapse: collapse;
  font-size: 0.95em;
}
.content th,
.content td {
  padding: 8px 12px;
  border: 1px solid var(--border);
  vertical-align: top;
}
.content th { background: var(--sidebar-bg); font-weight: 600; }
.content details {
  margin: 1em 0;
  padding: 0.6em 0.9em;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--sidebar-bg);
}
.content summary { cursor: pointer; font-weight: 600; }
.content details[open] summary { margin-bottom: 0.5em; }
.content .block-anchor {
  display: inline-block;
  width: 0;
  height: 0;
  overflow: hidden;
  scroll-margin-top: calc(var(--topbar-height) + 16px);
}

/* ---------- callout ---------- */
.callout {
  --callout-color: var(--callout-note);
  margin: 1em 0;
  overflow: hidden;
  border: 1px solid var(--border);
  border-left: 4px solid var(--callout-color);
  border-radius: 8px;
  background: var(--sidebar-bg);
}
.callout-note { --callout-color: var(--callout-note); }
.callout-tip { --callout-color: var(--callout-tip); }
.callout-important { --callout-color: var(--callout-important); }
.callout-warning { --callout-color: var(--callout-warning); }
.callout-caution { --callout-color: var(--callout-caution); }
.callout-title {
  margin: 0;
  padding: 10px 14px;
  border-bottom: 1px solid var(--border);
  color: var(--callout-color);
  font-weight: 700;
}
.callout-body { padding: 1px 14px 10px; }
.callout-body > :first-child { margin-top: 10px; }
.callout-body > :last-child { margin-bottom: 10px; }

/* ---------- 子文档 ---------- */
.subdocs {
  margin-top: 3rem;
  padding-top: 1.5rem;
  border-top: 1px solid var(--border);
}
.subdocs-title { font-size: 1.6rem; }
.subdocs-list { padding-left: 1.4em; }
.subdocs-list li { margin: 0.35em 0; }

.site-footer {
  margin-top: 48px;
  padding-top: 16px;
  border-top: 1px solid var(--border);
  color: var(--muted);
  font-size: 13px;
}
.site-footer p { margin: 0; }

.skip-link {
  position: absolute;
  top: 0;
  left: -9999px;
  z-index: 100;
  padding: 8px 12px;
  border: 1px solid var(--border);
  background: var(--bg);
}
.skip-link:focus { top: 8px; left: 8px; }

.sidebar-backdrop { display: none; }

/* ---------- 移动端 ---------- */
@media (max-width: 900px) {
  .layout { display: block; }
  .sidebar {
    position: fixed;
    top: 0;
    bottom: 0;
    left: 0;
    z-index: 60;
    width: var(--sidebar-width);
    flex-basis: auto;
    border-right: 1px solid var(--border);
    box-shadow: var(--shadow);
    transform: translateX(-100%);
    transition: transform 0.2s ease;
  }
  body.sidebar-open .sidebar { transform: translateX(0); }
  body.sidebar-collapsed .sidebar {
    width: var(--sidebar-width);
    flex-basis: auto;
    border-right: 1px solid var(--border);
  }
  .sidebar-backdrop {
    position: fixed;
    inset: 0;
    z-index: 50;
    background: rgba(0, 0, 0, 0.45);
  }
  body.sidebar-open .sidebar-backdrop { display: block; }
  .main { height: 100dvh; }
  .topbar { padding: 0 12px; }
  .content-wrap { padding: 24px 20px 64px; }
}

@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after {
    scroll-behavior: auto !important;
    transition-duration: 0.01ms !important;
  }
}

@media print {
  body { overflow: visible; }
  .layout { display: block; height: auto; }
  .sidebar, .topbar, .site-footer, .heading-toggle { display: none; }
  .main { height: auto; overflow: visible; }
  .content-wrap { max-width: none; padding: 0; }
  .content .heading-collapsed { display: revert !important; }
}
"""

LINK_PREVIEW_CSS = """

/* ---------- 链接预览 ---------- */
.link-preview {
  position: fixed;
  z-index: 70;
  display: flex;
  flex-direction: column;
  width: 420px;
  max-width: calc(100vw - 24px);
  max-height: min(60vh, 480px);
  overflow: hidden;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--bg);
  box-shadow: var(--shadow);
  font-size: 14px;
  line-height: 1.7;
}
.link-preview[hidden] { display: none; }
.link-preview-head {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 8px 6px 14px;
  border-bottom: 1px solid var(--border);
  background: var(--sidebar-bg);
}
.link-preview-title {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  color: var(--fg);
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.link-preview-title:hover { text-decoration: underline; }
.link-preview-close {
  flex: 0 0 auto;
  width: 28px;
  height: 28px;
  padding: 0;
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: var(--muted);
  font-size: 18px;
  line-height: 1;
  cursor: pointer;
}
.link-preview-close:hover { background: var(--hover); color: var(--fg); }
.link-preview-close:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}
.link-preview-body {
  flex: 1 1 auto;
  min-height: 0;
  padding: 10px 16px 14px;
  overflow-y: auto;
  overscroll-behavior: contain;
  -webkit-overflow-scrolling: touch;
}
.link-preview-body > :first-child { margin-top: 0; }
.link-preview-body > :last-child { margin-bottom: 0; }
.link-preview-body h1 { font-size: 1.4em; }
.link-preview-body h2 { font-size: 1.25em; }
.link-preview-body h3 { font-size: 1.1em; }
.link-preview-body h4,
.link-preview-body h5,
.link-preview-body h6 { font-size: 1em; }
.link-preview-body pre { max-width: 100%; }
.link-preview-note { margin: 0; color: var(--muted); }
.link-preview-pressing {
  -webkit-user-select: none;
  user-select: none;
  -webkit-touch-callout: none;
}
.link-preview.is-touch {
  top: auto;
  right: 12px;
  bottom: 12px;
  left: 12px;
  width: auto;
  max-height: 60vh;
}
@media (hover: none) {
  .content a,
  .content a * { -webkit-touch-callout: none; }
  .content a { -webkit-tap-highlight-color: transparent; }
}
@media print {
  .link-preview { display: none !important; }
}
"""

SITE_JS = r"""(function () {
  'use strict';

  var body = document.body;
  var mq = window.matchMedia('(max-width: 900px)');
  var sidebarToggle = document.getElementById('sidebar-toggle');
  var sidebarClose = document.getElementById('sidebar-close');
  var backdrop = document.getElementById('sidebar-backdrop');
  var STORAGE_KEY = 'md2hugo-sidebar-collapsed';

  function isMobile() {
    return mq.matches;
  }

  function syncToggle() {
    if (!sidebarToggle) return;
    var expanded = isMobile()
      ? body.classList.contains('sidebar-open')
      : !body.classList.contains('sidebar-collapsed');
    sidebarToggle.setAttribute('aria-expanded', String(expanded));
  }

  function saveCollapsed(value) {
    try {
      localStorage.setItem(STORAGE_KEY, value ? '1' : '0');
    } catch (error) {
      /* ignore */
    }
  }

  function toggleSidebar() {
    if (isMobile()) {
      body.classList.toggle('sidebar-open');
    } else {
      saveCollapsed(body.classList.toggle('sidebar-collapsed'));
    }
    syncToggle();
  }

  function closeMobileSidebar() {
    body.classList.remove('sidebar-open');
    syncToggle();
  }

  if (sidebarToggle) {
    sidebarToggle.addEventListener('click', toggleSidebar);
  }
  if (sidebarClose) {
    sidebarClose.addEventListener('click', function () {
      if (isMobile()) {
        closeMobileSidebar();
      } else {
        body.classList.add('sidebar-collapsed');
        saveCollapsed(true);
        syncToggle();
      }
    });
  }
  if (backdrop) {
    backdrop.addEventListener('click', closeMobileSidebar);
  }
  document.addEventListener('keydown', function (event) {
    if (event.key === 'Escape') closeMobileSidebar();
  });

  if (!isMobile()) {
    try {
      if (localStorage.getItem(STORAGE_KEY) === '1') {
        body.classList.add('sidebar-collapsed');
      }
    } catch (error) {
      /* ignore */
    }
  }
  syncToggle();

  document.querySelectorAll('.nav-toggle').forEach(function (button) {
    button.addEventListener('click', function () {
      var expanded = button.getAttribute('aria-expanded') === 'true';
      var target = document.getElementById(button.getAttribute('aria-controls'));
      button.setAttribute('aria-expanded', String(!expanded));
      if (target) target.hidden = expanded;
    });
  });

  document.querySelectorAll('.content table').forEach(function (table) {
    var wrapper = document.createElement('div');
    wrapper.className = 'table-wrap';
    table.parentNode.insertBefore(wrapper, table);
    wrapper.appendChild(table);
  });

  function decodeHash(value) {
    try {
      return decodeURIComponent(value);
    } catch (error) {
      return value;
    }
  }

  // 每个标题的折叠范围：从该标题之后，到下一个同级或更高级标题之前。
  function initHeadingCollapse(content) {
    var headings = Array.prototype.filter.call(
      content.querySelectorAll('h1, h2, h3, h4, h5, h6'),
      function (heading) {
        return (
          !heading.classList.contains('subdocs-title') &&
          !heading.closest('.subdocs') &&
          !heading.closest('summary')
        );
      }
    );
    if (!headings.length) return;

    var states = new Map();
    var sections = new Map();
    var labels = new Map();

    function headingLevel(heading) {
      return Number(heading.tagName.charAt(1));
    }

    function sectionNodes(heading) {
      var cached = sections.get(heading);
      if (cached) return cached;
      var level = headingLevel(heading);
      var nodes = [];
      var node = heading.nextElementSibling;
      while (node) {
        if (/^H[1-6]$/.test(node.tagName) && headingLevel(node) <= level) {
          break;
        }
        nodes.push(node);
        node = node.nextElementSibling;
      }
      sections.set(heading, nodes);
      return nodes;
    }

    var managed = [];
    headings.forEach(function (heading) {
      sectionNodes(heading).forEach(function (node) {
        managed.push(node);
      });
    });

    function headingLabel(heading) {
      var clone = heading.cloneNode(true);
      var button = clone.querySelector('.heading-toggle');
      if (button) button.parentNode.removeChild(button);
      return (clone.textContent || '').replace(/\s+/g, ' ').trim() || '标题';
    }

    function applyStates() {
      managed.forEach(function (node) {
        node.classList.remove('heading-collapsed');
      });
      headings.forEach(function (heading) {
        var collapsed = states.get(heading) === true;
        var button = heading.querySelector('.heading-toggle');
        if (button) {
          button.setAttribute('aria-expanded', String(!collapsed));
          button.setAttribute(
            'aria-label',
            (collapsed ? '展开' : '折叠') +
              '“' +
              labels.get(heading) +
              '”下的内容'
          );
        }
        if (collapsed) {
          sectionNodes(heading).forEach(function (node) {
            node.classList.add('heading-collapsed');
          });
        }
      });
    }

    function reveal(id) {
      if (!id) return;
      var target = document.getElementById(id);
      if (!target || !content.contains(target)) return;
      var changed = false;
      headings.forEach(function (heading) {
        if (states.get(heading) !== true) return;
        var containsTarget = sectionNodes(heading).some(function (node) {
          return node === target || node.contains(target);
        });
        if (heading === target || containsTarget) {
          states.set(heading, false);
          changed = true;
        }
      });
      if (changed) {
        applyStates();
        if (typeof target.scrollIntoView === 'function') {
          target.scrollIntoView();
        }
      }
    }

    function revealHash() {
      if (location.hash.length > 1) {
        reveal(decodeHash(location.hash.slice(1)));
      }
    }

    headings.forEach(function (heading) {
      if (!sectionNodes(heading).length) return;
      var button = document.createElement('button');
      button.className = 'heading-toggle';
      button.type = 'button';
      button.setAttribute('aria-expanded', 'true');
      button.innerHTML = '<span class="chevron" aria-hidden="true"></span>';
      button.addEventListener('click', function (event) {
        event.preventDefault();
        event.stopPropagation();
        states.set(heading, states.get(heading) !== true);
        applyStates();
      });
      heading.insertBefore(button, heading.firstChild);
      labels.set(heading, headingLabel(heading));
    });

    applyStates();

    document.addEventListener('click', function (event) {
      var link = event.target.closest
        ? event.target.closest('a[href^="#"]')
        : null;
      if (!link) return;
      var href = link.getAttribute('href');
      if (!href || href.length < 2) return;
      reveal(decodeHash(href.slice(1)));
    });
    window.addEventListener('hashchange', revealHash);
    revealHash();
  }

  if (body.classList.contains('collapse-headings')) {
    var content = document.querySelector('.content');
    if (content) initHeadingCollapse(content);
  }

  function onViewportChange() {
    if (!isMobile()) {
      body.classList.remove('sidebar-open');
    } else {
      body.classList.remove('sidebar-collapsed');
    }
    syncToggle();
  }

  if (mq.addEventListener) {
    mq.addEventListener('change', onViewportChange);
  } else if (mq.addListener) {
    mq.addListener(onViewportChange);
  }
})();
"""


LINK_PREVIEW_JS = r"""
(function () {
  'use strict';

  var HOVER_DELAY = 300;
  var CLOSE_DELAY = 200;
  var LONG_PRESS_DELAY = 400;
  var DELINK_DELAY = 200;
  var DELINK_RESTORE_DELAY = 1000;
  var MOVE_TOLERANCE = 10;
  var BLOCK_TAGS = {
    P: 1, LI: 1, BLOCKQUOTE: 1, PRE: 1, TABLE: 1,
    DIV: 1, SECTION: 1, DETAILS: 1, FIGURE: 1, DL: 1
  };

  var preview = null;
  var previewTitle = null;
  var previewBody = null;
  var openLink = null;
  var previewIsTouch = false;
  var docCache = new Map();
  var currentRequest = 0;
  var showTimer = null;
  var closeTimer = null;
  var longPressTimer = null;
  var pressLink = null;
  var pressHref = '';
  var pressStartX = 0;
  var pressStartY = 0;
  var delinkTimer = null;
  var delinkRestoreTimer = null;
  var delinkLink = null;
  var delinkHref = '';
  var suppressClickLink = null;
  var lastTouchTime = 0;

  function isTouchPointer(event) {
    if (event.pointerType === 'touch' || event.pointerType === 'pen') return true;
    if (event.sourceCapabilities && event.sourceCapabilities.firesTouchEvents) {
      return true;
    }
    // 部分手机浏览器的“桌面模式”会把触摸上报成 mouse；
    // 没有悬停能力的设备上按触摸处理，避免长按完全失效。
    return (
      navigator.maxTouchPoints > 0 &&
      window.matchMedia('(hover: none)').matches
    );
  }

  function closestLink(node) {
    while (node && node !== document) {
      if (node.nodeType === 1 && node.tagName === 'A') return node;
      node = node.parentNode;
    }
    return null;
  }

  function decodeHash(value) {
    try {
      return decodeURIComponent(value);
    } catch (error) {
      return value;
    }
  }

  function isPreviewableLink(link) {
    if (!link) return false;
    if (!link.closest || !link.closest('.content')) return false;
    if (link.closest('.link-preview')) return false;
    if (link.hasAttribute('download')) return false;
    var raw = link.getAttribute('href');
    if (!raw) raw = link.getAttribute('data-preview-href') || '';
    if (!raw || raw === '#') return false;
    var url;
    try {
      url = new URL(raw, location.href);
    } catch (error) {
      return false;
    }
    if (url.origin !== location.origin) return false;
    if (url.protocol !== 'http:' && url.protocol !== 'https:') return false;
    if (raw.charAt(0) === '#') return raw.length > 1;
    if (url.pathname.charAt(url.pathname.length - 1) !== '/') return false;
    if (url.pathname === location.pathname && !url.hash) return false;
    return true;
  }

  function headingLevel(node) {
    return /^H[1-6]$/.test(node.tagName) ? Number(node.tagName.charAt(1)) : 0;
  }

  function cleanClone(node) {
    var clone = node.cloneNode(true);
    if (!clone || clone.nodeType !== 1) return clone;
    if (clone.id) clone.removeAttribute('id');
    var withIds = clone.querySelectorAll('[id]');
    for (var i = 0; i < withIds.length; i += 1) {
      withIds[i].removeAttribute('id');
    }
    var junk = clone.querySelectorAll('.heading-toggle, .block-anchor');
    for (var j = 0; j < junk.length; j += 1) {
      if (junk[j].parentNode) junk[j].parentNode.removeChild(junk[j]);
    }
    var collapsed = clone.querySelectorAll('.heading-collapsed');
    for (var k = 0; k < collapsed.length; k += 1) {
      collapsed[k].classList.remove('heading-collapsed');
    }
    if (clone.classList) clone.classList.remove('heading-collapsed');
    return clone;
  }

  function cloneSection(heading) {
    var level = headingLevel(heading);
    var fragment = document.createDocumentFragment();
    fragment.appendChild(cleanClone(heading));
    var node = heading.nextElementSibling;
    while (node) {
      var nodeLevel = headingLevel(node);
      if (nodeLevel && nodeLevel <= level) break;
      fragment.appendChild(cleanClone(node));
      node = node.nextElementSibling;
    }
    return fragment;
  }

  function closestBlock(node) {
    var current = node;
    while (current && current.nodeType === 1) {
      if (current.classList && current.classList.contains('content')) break;
      if (BLOCK_TAGS[current.tagName]) return current;
      current = current.parentNode;
    }
    return null;
  }

  function cloneBlock(target) {
    if (target.classList && target.classList.contains('block-anchor')) {
      var parent = target.parentNode;
      if (parent && parent.classList && parent.classList.contains('content')) {
        var next = target.nextElementSibling;
        return next ? cleanClone(next) : null;
      }
    }
    if (BLOCK_TAGS[target.tagName]) return cleanClone(target);
    var block = closestBlock(target);
    return block ? cleanClone(block) : null;
  }

  function pageOverview(doc) {
    var article = doc.querySelector('article.content') || doc.querySelector('.content');
    if (!article) return null;
    var fragment = document.createDocumentFragment();
    var skippedTitle = false;
    var children = article.children;
    for (var i = 0; i < children.length; i += 1) {
      var child = children[i];
      if (child.classList && child.classList.contains('subdocs')) break;
      if (!skippedTitle && headingLevel(child) === 1) {
        skippedTitle = true;
        continue;
      }
      fragment.appendChild(cleanClone(child));
    }
    return fragment.childNodes.length ? fragment : null;
  }

  function pageTitle(doc) {
    var heading =
      doc.querySelector('article.content h1') || doc.querySelector('.content h1');
    if (heading) {
      var text = (heading.textContent || '').replace(/\s+/g, ' ').trim();
      if (text) return text;
    }
    var title = doc.title || '';
    return title.split('·')[0].replace(/\s+/g, ' ').trim();
  }

  function fetchDocument(url) {
    if (docCache.has(url)) return docCache.get(url);
    var pending = fetch(url, { credentials: 'same-origin' })
      .then(function (response) {
        if (!response.ok) throw new Error('HTTP ' + response.status);
        return response.text();
      })
      .then(function (html) {
        return new DOMParser().parseFromString(html, 'text/html');
      });
    docCache.set(url, pending);
    pending.then(null, function () {
      docCache.delete(url);
    });
    return pending;
  }

  function ensurePreview() {
    if (preview) return;
    preview = document.createElement('div');
    preview.className = 'link-preview';
    preview.hidden = true;
    preview.setAttribute('role', 'dialog');
    preview.setAttribute('aria-label', '链接预览');

    var head = document.createElement('div');
    head.className = 'link-preview-head';

    previewTitle = document.createElement('a');
    previewTitle.className = 'link-preview-title';

    var close = document.createElement('button');
    close.className = 'link-preview-close';
    close.type = 'button';
    close.setAttribute('aria-label', '关闭预览');
    close.textContent = '×';
    close.addEventListener('click', closePreview);

    head.appendChild(previewTitle);
    head.appendChild(close);

    previewBody = document.createElement('div');
    previewBody.className = 'link-preview-body content';

    preview.appendChild(head);
    preview.appendChild(previewBody);
    document.body.appendChild(preview);

    preview.addEventListener('mouseenter', cancelCloseTimer);
    preview.addEventListener('mouseleave', scheduleCloseTimer);
  }

  function positionPreview(link, touch) {
    if (!preview || preview.hidden) return;
    if (touch) {
      preview.classList.add('is-touch');
      preview.style.left = '';
      preview.style.top = '';
      return;
    }
    preview.classList.remove('is-touch');
    var rect = link.getBoundingClientRect();
    var vw = document.documentElement.clientWidth || window.innerWidth;
    var vh = document.documentElement.clientHeight || window.innerHeight;
    var card = preview.getBoundingClientRect();
    var width = card.width || 420;
    var height = card.height || 120;
    var gap = 8;
    var margin = 12;
    var left = rect.left + rect.width / 2 - width / 2;
    left = Math.max(margin, Math.min(left, vw - width - margin));
    var top = rect.bottom + gap;
    if (top + height > vh - margin) {
      var above = rect.top - height - gap;
      top = above >= margin ? above : Math.max(margin, vh - height - margin);
    }
    preview.style.left = left + 'px';
    preview.style.top = top + 'px';
  }

  function cancelShowTimer() {
    if (showTimer) {
      clearTimeout(showTimer);
      showTimer = null;
    }
  }

  function cancelCloseTimer() {
    if (closeTimer) {
      clearTimeout(closeTimer);
      closeTimer = null;
    }
  }

  function closePreview() {
    cancelShowTimer();
    cancelCloseTimer();
    currentRequest += 1;
    openLink = null;
    if (preview) {
      preview.hidden = true;
      previewBody.innerHTML = '';
    }
  }

  function scheduleCloseTimer() {
    cancelShowTimer();
    if (closeTimer) clearTimeout(closeTimer);
    closeTimer = setTimeout(function () {
      closeTimer = null;
      closePreview();
    }, CLOSE_DELAY);
  }

  function absoluteUrl(value, baseUrl) {
    try {
      return new URL(value, baseUrl).href;
    } catch (error) {
      return value;
    }
  }

  function absoluteSrcset(value, baseUrl) {
    return value
      .split(',')
      .map(function (candidate) {
        var parts = candidate.trim().split(/\s+/);
        if (!parts[0]) return candidate;
        parts[0] = absoluteUrl(parts[0], baseUrl);
        return parts.join(' ');
      })
      .join(', ');
  }

  function absolutizeUrls(root, baseUrl) {
    var nodes = [];
    if (root.nodeType === 1) nodes.push(root);
    var found = root.querySelectorAll
      ? root.querySelectorAll('[href], [src], [poster], [srcset]')
      : [];
    for (var i = 0; i < found.length; i += 1) nodes.push(found[i]);
    for (var j = 0; j < nodes.length; j += 1) {
      var node = nodes[j];
      ['href', 'src', 'poster'].forEach(function (name) {
        var value = node.getAttribute(name);
        if (value) node.setAttribute(name, absoluteUrl(value, baseUrl));
      });
      var srcset = node.getAttribute('srcset');
      if (srcset) node.setAttribute('srcset', absoluteSrcset(srcset, baseUrl));
    }
  }

  function renderPreview(doc, url, hash) {
    var title = pageTitle(doc);
    if (title) previewTitle.textContent = title;
    previewTitle.href = url.href;

    var target = hash ? doc.getElementById(hash) : null;
    var fragment = null;
    if (target) {
      fragment = headingLevel(target) ? cloneSection(target) : cloneBlock(target);
    }
    if (!fragment) fragment = pageOverview(doc);

    previewBody.innerHTML = '';
    if (!fragment) {
      var note = document.createElement('p');
      note.className = 'link-preview-note';
      note.textContent = '没有可预览的内容';
      previewBody.appendChild(note);
      return;
    }
    absolutizeUrls(fragment, url.href);
    previewBody.appendChild(fragment);
  }

  function openPreview(link, touch, hrefOverride) {
    cancelShowTimer();
    cancelCloseTimer();
    ensurePreview();
    currentRequest += 1;
    var requestId = currentRequest;
    var url = new URL(hrefOverride || link.href, location.href);
    var fetchUrl = url.href.split('#')[0];
    var hash = url.hash ? decodeHash(url.hash.slice(1)) : '';
    var linkText = (link.textContent || '').replace(/\s+/g, ' ').trim();

    openLink = link;
    previewIsTouch = !!touch;
    preview.hidden = false;
    previewTitle.textContent = linkText || '预览';
    previewTitle.href = url.href;
    previewBody.innerHTML = '<p class="link-preview-note">加载中…</p>';
    positionPreview(link, previewIsTouch);

    fetchDocument(fetchUrl).then(
      function (doc) {
        if (requestId !== currentRequest || openLink !== link || preview.hidden) return;
        renderPreview(doc, url, hash);
        positionPreview(link, previewIsTouch);
      },
      function () {
        if (requestId !== currentRequest || openLink !== link || preview.hidden) return;
        previewBody.innerHTML = '';
        var note = document.createElement('p');
        note.className = 'link-preview-note';
        note.textContent = '无法加载预览';
        previewBody.appendChild(note);
        positionPreview(link, previewIsTouch);
      }
    );
  }

  function scheduleOpen(link) {
    cancelShowTimer();
    cancelCloseTimer();
    showTimer = setTimeout(function () {
      showTimer = null;
      openPreview(link, false);
    }, HOVER_DELAY);
  }

  function onLinkEnter() {
    if (Date.now() - lastTouchTime < 800) return;
    if (openLink === this && preview && !preview.hidden) {
      cancelCloseTimer();
      return;
    }
    scheduleOpen(this);
  }

  function onLinkLeave() {
    if (openLink === this || showTimer) scheduleCloseTimer();
  }

  var linkNodes = document.querySelectorAll('.content a[href]');
  for (var i = 0; i < linkNodes.length; i += 1) {
    var candidate = linkNodes[i];
    if (!isPreviewableLink(candidate)) continue;
    candidate.addEventListener('mouseenter', onLinkEnter);
    candidate.addEventListener('mouseleave', onLinkLeave);
  }

  function restoreDelink() {
    if (delinkTimer) {
      clearTimeout(delinkTimer);
      delinkTimer = null;
    }
    if (delinkRestoreTimer) {
      clearTimeout(delinkRestoreTimer);
      delinkRestoreTimer = null;
    }
    if (delinkLink) {
      if (delinkHref) delinkLink.setAttribute('href', delinkHref);
      delinkLink.removeAttribute('data-preview-href');
      delinkLink.classList.remove('link-preview-pressing');
      delinkLink = null;
      delinkHref = '';
    }
  }

  function clearLongPress() {
    if (longPressTimer) {
      clearTimeout(longPressTimer);
      longPressTimer = null;
    }
    pressLink = null;
    restoreDelink();
  }

  function startLongPress(link, x, y) {
    if (!link || !isPreviewableLink(link)) return;
    // pointerdown 与 touchstart 会先后触发，同一次按压不要重置计时器。
    if (longPressTimer && pressLink === link) return;
    clearLongPress();
    pressLink = link;
    pressHref = link.href;
    pressStartX = x;
    pressStartY = y;
    // 按住一小段时间后临时去掉 href，浏览器就不会再把它当链接
    // 弹出原生长按菜单/链接气泡；松手或超时后恢复。
    delinkTimer = setTimeout(function () {
      delinkTimer = null;
      if (!longPressTimer || pressLink !== link) return;
      var href = link.getAttribute('href');
      if (!href) return;
      delinkHref = href;
      delinkLink = link;
      link.setAttribute('data-preview-href', pressHref);
      link.removeAttribute('href');
      link.classList.add('link-preview-pressing');
      delinkRestoreTimer = setTimeout(restoreDelink, DELINK_RESTORE_DELAY);
    }, DELINK_DELAY);
    longPressTimer = setTimeout(function () {
      longPressTimer = null;
      if (document.visibilityState === 'hidden') return;
      // 清掉原生长按产生的文本选择，避免系统选择手柄/气泡挡住预览。
      if (window.getSelection) {
        try {
          window.getSelection().removeAllRanges();
        } catch (error) {
          /* ignore */
        }
      }
      suppressClickLink = link;
      openPreview(link, true, pressHref);
    }, LONG_PRESS_DELAY);
  }

  function moveLongPress(x, y) {
    if (!longPressTimer) return;
    if (
      Math.abs(x - pressStartX) > MOVE_TOLERANCE ||
      Math.abs(y - pressStartY) > MOVE_TOLERANCE
    ) {
      clearLongPress();
    }
  }

  document.addEventListener('pointerdown', function (event) {
    if (!isTouchPointer(event)) return;
    lastTouchTime = Date.now();
    suppressClickLink = null;
    if (event.button !== undefined && event.button !== 0) return;
    cancelShowTimer();
    cancelCloseTimer();
    startLongPress(closestLink(event.target), event.clientX, event.clientY);
  }, { passive: true });

  document.addEventListener('pointermove', function (event) {
    if (!isTouchPointer(event)) return;
    moveLongPress(event.clientX, event.clientY);
  }, { passive: true });

  document.addEventListener('pointerup', function (event) {
    if (!isTouchPointer(event)) return;
    clearLongPress();
  }, { passive: true });

  // 系统长按菜单接管时会发 pointercancel；此时手指仍按在链接上，
  // 不要在这里取消计时器，否则预览永远抢不过浏览器原生长按。

  document.addEventListener('touchstart', function (event) {
    lastTouchTime = Date.now();
    suppressClickLink = null;
    if (!event.touches || event.touches.length !== 1) {
      clearLongPress();
      return;
    }
    var touch = event.touches[0];
    cancelShowTimer();
    cancelCloseTimer();
    startLongPress(closestLink(event.target), touch.clientX, touch.clientY);
  }, { passive: true });

  document.addEventListener('touchmove', function (event) {
    if (!event.touches || !event.touches.length) return;
    var touch = event.touches[0];
    moveLongPress(touch.clientX, touch.clientY);
  }, { passive: true });

  document.addEventListener('touchend', clearLongPress);
  // 原生菜单弹出时也会触发 touchcancel，同样不能在这里取消预览。

  document.addEventListener('contextmenu', function (event) {
    if (Date.now() - lastTouchTime > 1500) return;
    var link = closestLink(event.target);
    if (link && isPreviewableLink(link)) {
      event.preventDefault();
      event.stopPropagation();
      event.stopImmediatePropagation();
    }
  });

  document.addEventListener('click', function (event) {
    if (!suppressClickLink) return;
    var link = closestLink(event.target);
    if (link === suppressClickLink) {
      event.preventDefault();
      event.stopPropagation();
    }
    suppressClickLink = null;
  }, true);

  document.addEventListener('pointerdown', function (event) {
    if (!preview || preview.hidden) return;
    if (preview.contains(event.target)) return;
    if (event.pointerType !== 'touch' && event.pointerType !== 'pen') {
      if (!previewIsTouch) return;
    }
    closePreview();
  }, true);

  function onPageScroll(event) {
    if (longPressTimer) clearLongPress();
    if (!preview || preview.hidden) return;
    if (preview.contains(event.target)) return;
    closePreview();
  }

  var main = document.querySelector('.main');
  if (main) main.addEventListener('scroll', onPageScroll, { passive: true });
  window.addEventListener('scroll', onPageScroll, { passive: true });

  document.addEventListener('keydown', function (event) {
    if (event.key === 'Escape' && preview && !preview.hidden) closePreview();
  });

  window.addEventListener('resize', function () {
    if (preview && !preview.hidden && openLink) {
      positionPreview(openLink, previewIsTouch);
    }
  });
})();
"""


HUGO_CONFIG_TEMPLATE = r"""baseURL = @BASE_URL@
title = @TITLE@
languageCode = "zh-cn"
defaultContentLanguage = "zh-cn"
hasCJKLanguage = true
disablePathToLower = true
enableRobotsTXT = true
disableKinds = ["taxonomy", "term"]

[params]
  description = @DESCRIPTION@
  collapse_headings = @COLLAPSE_HEADINGS@

[markup]
  [markup.goldmark]
    [markup.goldmark.renderer]
      unsafe = true
    [markup.goldmark.parser.attribute]
      block = true
      title = true
    [markup.goldmark.extensions]
      table = true
      strikethrough = true
      taskList = true
      footnote = true
      definitionList = true
      linkify = true
    [markup.goldmark.extensions.passthrough]
      enable = true
      [markup.goldmark.extensions.passthrough.delimiters]
        block = [['\[', '\]'], ['$$', '$$']]
        inline = [['\(', '\)'], ['$', '$']]
    [markup.highlight]
      noClasses = true
"""


def hugo_config(
    title: str, base_url: str, collapse_headings: bool = True
) -> str:
    return (
        HUGO_CONFIG_TEMPLATE.replace(
            "@BASE_URL@", json.dumps(base_url, ensure_ascii=False)
        )
        .replace("@TITLE@", json.dumps(title, ensure_ascii=False))
        .replace(
            "@DESCRIPTION@",
            json.dumps("由 Markdown 文档转换生成的 Hugo 站点", ensure_ascii=False),
        )
        .replace(
            "@COLLAPSE_HEADINGS@",
            "true" if collapse_headings else "false",
        )
    )


WORKFLOW_YAML = r"""# 首次使用时，请在仓库 Settings -> Pages -> Build and deployment
# 把 Source 设为 GitHub Actions。本工作流只负责构建和部署，不执行 git push。
name: Deploy Hugo site to GitHub Pages

on:
  push:
    branches: ["main", "master"]
  workflow_dispatch:

permissions:
  contents: read
  pages: write
  id-token: write

concurrency:
  group: pages
  cancel-in-progress: false

jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - name: Checkout
        uses: actions/checkout@v4
      - name: Setup Pages
        id: pages
        uses: actions/configure-pages@v5
      - name: Setup Hugo
        uses: peaceiris/actions-hugo@v3
        with:
          hugo-version: "@@HUGO_VERSION@@"
          extended: true
      - name: Build
        run: hugo --minify --baseURL "${{ steps.pages.outputs.base_url }}/"
      - name: Upload artifact
        uses: actions/upload-pages-artifact@v3
        with:
          path: ./public

  deploy:
    environment:
      name: github-pages
      url: ${{ steps.deployment.outputs.page_url }}
    runs-on: ubuntu-latest
    needs: build
    steps:
      - name: Deploy to GitHub Pages
        id: deployment
        uses: actions/deploy-pages@v4
"""


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="将 Markdown 文件夹压缩包转换为 Hugo 站点",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例：\n"
            "  python md2hugo.py markdown.zip\n"
            "  python md2hugo.py markdown.zip --home 测试二.md\n"
            "  python md2hugo.py markdown.zip --output site --no-prompt\n"
            "  python md2hugo.py markdown.zip --no-collapse-headings\n"
        ),
    )
    parser.add_argument(
        "source",
        nargs="?",
        help="markdown.zip 路径；默认是脚本目录下的 markdown.zip",
    )
    parser.add_argument("-o", "--output", help="输出目录；默认是脚本所在目录")
    parser.add_argument("--title", help="站点标题；默认从 zip 文件名推导")
    parser.add_argument(
        "--base-url",
        default="http://localhost:1313/",
        help="Hugo baseURL；GitHub Actions 会自动覆盖",
    )
    parser.add_argument(
        "--hugo-version",
        default="0.140.2",
        help="GitHub Actions 使用的 Hugo 版本",
    )
    parser.add_argument(
        "--home",
        help=(
            "进入站点时的第一页面名称，只支持第一层，例如：测试二.md；"
            "不填则交互式询问，非交互环境取第一层第一个页面"
        ),
    )
    parser.add_argument(
        "--no-prompt",
        action="store_true",
        help="不交互式询问首页，直接使用第一层第一个页面",
    )
    parser.add_argument(
        "--no-collapse-headings",
        dest="collapse_headings",
        action="store_false",
        default=True,
        help="不启用正文标题折叠（默认启用）",
    )
    parser.add_argument(
        "--no-link-preview",
        dest="link_preview",
        action="store_false",
        default=True,
        help="不启用站内链接的悬停/长按预览（默认启用）",
    )
    parser.add_argument(
        "--strip-root",
        choices=["auto", "yes", "no"],
        default="auto",
        help="是否去掉 zip 唯一的顶层文件夹",
    )
    parser.add_argument(
        "--no-clean",
        action="store_true",
        help="不清理已有的 content/layouts/static",
    )
    parser.add_argument(
        "--no-workflow",
        action="store_true",
        help="不生成 .github/workflows/hugo.yml",
    )
    parser.add_argument(
        "--no-readme",
        action="store_true",
        help="不生成 README.md",
    )
    parser.add_argument("--quiet", action="store_true", help="只输出警告和错误")
    args = parser.parse_args(argv)

    script_dir = Path(__file__).resolve().parent
    source = (
        Path(args.source).expanduser().resolve()
        if args.source
        else script_dir / "markdown.zip"
    )
    if not source.is_file():
        print(f"错误：找不到源文件：{source}", file=sys.stderr)
        return 2

    output = Path(args.output).expanduser().resolve() if args.output else script_dir
    title = args.title or derive_title(source)
    base_url = ensure_slash(args.base_url)
    warnings: list[str] = []

    with tempfile.TemporaryDirectory(prefix="md2hugo-") as temp_dir:
        root = extract_zip(source, Path(temp_dir), args.strip_root)
        tree, tree_warnings = build_tree(root, title)
        warnings.extend(tree_warnings)
        pages, assets = build_maps(tree, root, warnings)

        if args.home:
            home_node = resolve_home(tree, args.home, warnings)
        elif args.no_prompt or not sys.stdin.isatty():
            home_node = tree.children[0] if tree.children else None
        else:
            home_node = prompt_home(tree, warnings)

        if not args.no_clean:
            clean_output(output)
        output.mkdir(parents=True, exist_ok=True)
        write_site_files(
            output,
            title,
            base_url,
            args.hugo_version,
            args.no_workflow,
            args.no_readme,
            home_node,
            args.collapse_headings,
            args.link_preview,
        )
        write_content(tree, output, pages, assets, warnings)
        asset_count = copy_assets(root, output, warnings)
        ensure_gitignore(output / ".gitignore", source)

    all_nodes = list(iter_nodes(tree))
    section_count = sum(1 for node in all_nodes if node.kind == "section")
    page_count = len(all_nodes) - section_count
    if not args.quiet:
        print("")
        print(f"源文件：{source}")
        print(f"输出目录：{output}")
        print(f"站点标题：{title}")
        if home_node is not None:
            print(f"进入站点第一页面：{top_level_label(home_node)} -> {home_node.url}")
        print(f"完成：{section_count} 个章节，{page_count} 个页面，{asset_count} 个资源。")
    if warnings:
        print(f"警告（{len(warnings)}）：", file=sys.stderr)
        for warning in warnings:
            print(f"  - {warning}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
