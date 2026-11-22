#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""初始化 Git 仓库并推送到 GitHub。

这个脚本只在你手动运行时执行 git/gh 命令；md2hugo.py 本身不会操作 git。
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import NoReturn, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
GITHUB_RE = re.compile(r"github\.com[:/](?P<owner>[^/]+)/(?P<repo>[^/]+)$", re.I)


def info(message: str) -> None:
    print(f"\n==> {message}")


def ok(message: str) -> None:
    print(f"  OK  {message}")


def warn(message: str) -> None:
    print(f"  警告  {message}")


def fail(message: str) -> NoReturn:
    print(f"\n错误：{message}", file=sys.stderr)
    raise SystemExit(1)


def run(
    cmd: list[str],
    *,
    check: bool = True,
    capture: bool = False,
    echo: bool = True,
) -> subprocess.CompletedProcess[str]:
    if echo:
        print("  $ " + subprocess.list2cmdline(cmd))
    result = subprocess.run(
        cmd,
        cwd=PROJECT_ROOT,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=capture,
    )
    if check and result.returncode != 0:
        if capture:
            output = (result.stdout or "") + (result.stderr or "")
            if output.strip():
                print(output.strip(), file=sys.stderr)
        fail(f"命令执行失败：{subprocess.list2cmdline(cmd)}")
    return result


def command_exists(name: str) -> bool:
    return shutil.which(name) is not None


def git_config(key: str) -> str:
    result = run(["git", "config", key], check=False, capture=True, echo=False)
    return result.stdout.strip() if result.returncode == 0 else ""


def gh_authenticated() -> bool:
    if not command_exists("gh"):
        return False
    result = run(["gh", "auth", "status"], check=False, capture=True, echo=False)
    return result.returncode == 0


def github_info(url: str) -> Optional[tuple[str, str]]:
    """从 HTTPS/SSH 地址中提取 GitHub 的 owner/repo。"""
    cleaned = url.strip().rstrip("/")
    if cleaned.lower().endswith(".git"):
        cleaned = cleaned[:-4]
    match = GITHUB_RE.search(cleaned)
    if not match:
        return None
    return match.group("owner"), match.group("repo")


def pages_url(owner: str, repo: str) -> str:
    if repo.casefold() == f"{owner.casefold()}.github.io":
        return f"https://{owner}.github.io/"
    return f"https://{owner}.github.io/{repo}/"


def configure_pages(full: str) -> bool:
    """用 GitHub CLI 把 Pages 的构建来源设为 GitHub Actions。"""
    if not gh_authenticated():
        return False
    post = run(
        ["gh", "api", "-X", "POST", f"repos/{full}/pages", "-f", "build_type=workflow"],
        check=False,
        capture=True,
        echo=False,
    )
    if post.returncode == 0:
        return True
    put = run(
        ["gh", "api", "-X", "PUT", f"repos/{full}/pages", "-f", "build_type=workflow"],
        check=False,
        capture=True,
        echo=False,
    )
    return put.returncode == 0


def trigger_workflow(full: str) -> bool:
    if not gh_authenticated():
        return False
    result = run(
        ["gh", "workflow", "run", "hugo.yml", "--repo", full],
        check=False,
        capture=True,
        echo=False,
    )
    return result.returncode == 0


def ensure_identity(name: str, email: str) -> None:
    current_name = git_config("user.name")
    if name:
        run(["git", "config", "user.name", name], echo=False)
        current_name = name
    elif not current_name:
        current_name = input("请输入 Git 提交者姓名：").strip()
        if not current_name:
            fail("Git 提交者姓名不能为空。")
        run(["git", "config", "user.name", current_name], echo=False)

    current_email = git_config("user.email")
    if email:
        run(["git", "config", "user.email", email], echo=False)
        current_email = email
    elif not current_email:
        current_email = input("请输入 Git 提交邮箱：").strip()
        if not current_email:
            fail("Git 提交邮箱不能为空。")
        run(["git", "config", "user.email", current_email], echo=False)

    ok(f"提交者：{current_name} <{current_email}>")


def ensure_commit(message: str) -> None:
    run(["git", "add", "-A"], echo=False)
    has_head = (
        run(
            ["git", "rev-parse", "--verify", "HEAD"],
            check=False,
            capture=True,
            echo=False,
        ).returncode
        == 0
    )
    staged = (
        run(
            ["git", "diff", "--cached", "--quiet"],
            check=False,
            echo=False,
        ).returncode
        != 0
    )
    if staged:
        run(["git", "commit", "-m", message])
        ok("已创建提交")
    elif has_head:
        ok("没有新的更改需要提交")
    else:
        fail("没有可提交的文件，请确认项目目录不为空。")


def resolve_remote(repo_url: str, visibility: str) -> str:
    existing = run(
        ["git", "remote", "get-url", "origin"],
        check=False,
        capture=True,
        echo=False,
    )
    if existing.returncode == 0 and existing.stdout.strip():
        url = existing.stdout.strip()
        ok(f"使用已有的 origin：{url}")
        return url

    if repo_url:
        url = repo_url.strip()
    else:
        url = ""
        if gh_authenticated():
            default_name = PROJECT_ROOT.name
            answer = input(
                f"检测到 GitHub CLI 已登录。是否自动创建仓库 {default_name}？[Y/n] "
            ).strip().lower()
            if answer in ("", "y", "yes"):
                repo_name = (
                    input(f"仓库名（默认 {default_name}，可写 owner/name）：").strip()
                    or default_name
                )
                created = run(
                    [
                        "gh",
                        "repo",
                        "create",
                        repo_name,
                        f"--{visibility}",
                        "--source",
                        ".",
                        "--remote",
                        "origin",
                    ],
                    check=False,
                )
                if created.returncode == 0:
                    ok("已创建 GitHub 仓库并添加 origin")
                    url = run(
                        ["git", "remote", "get-url", "origin"],
                        check=False,
                        capture=True,
                        echo=False,
                    ).stdout.strip()
                else:
                    warn("自动创建仓库失败，请改为手动输入仓库地址。")
        if not url:
            print("")
            print("请先在 GitHub 创建一个空仓库（不要勾选 README、.gitignore 或 License）。")
            print("仓库创建后，把地址粘贴到下面。")
            url = input(
                "仓库地址（例如 https://github.com/你的用户名/siyuan-export.git）："
            ).strip()

    if not url:
        fail("仓库地址不能为空。")
    run(["git", "remote", "add", "origin", url])
    ok("已添加 origin")
    return url


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="初始化 Git 仓库并推送到 GitHub")
    parser.add_argument("--repo-url", help="GitHub 仓库地址；不填则交互式询问")
    parser.add_argument("--branch", help="分支名；默认使用当前分支或 main")
    parser.add_argument(
        "--visibility",
        choices=["public", "private"],
        default="public",
        help="自动创建仓库时的可见性（默认 public）",
    )
    parser.add_argument("--message", default="Initial commit", help="初始提交说明")
    parser.add_argument("--name", help="Git 提交者姓名；不填则读取已有配置或询问")
    parser.add_argument("--email", help="Git 提交者邮箱；不填则读取已有配置或询问")
    parser.add_argument("--no-pages", action="store_true", help="不自动配置 GitHub Pages")
    parser.add_argument("--no-push", action="store_true", help="只初始化并提交，不推送")
    args = parser.parse_args(argv)

    if not command_exists("git"):
        fail("未找到 git，请先安装 Git for Windows：https://git-scm.com/download/win")

    print(f"项目目录：{PROJECT_ROOT}")

    if not (PROJECT_ROOT / ".git").exists():
        info("初始化 Git 仓库")
        run(["git", "init", "-b", args.branch or "main"])
    else:
        ok("已存在 Git 仓库")

    branch = (
        args.branch
        or run(
            ["git", "branch", "--show-current"],
            check=False,
            capture=True,
            echo=False,
        ).stdout.strip()
        or "main"
    )
    ok(f"当前分支：{branch}")

    ensure_identity(args.name or "", args.email or "")
    ensure_commit(args.message)
    repo_url = resolve_remote(args.repo_url or "", args.visibility)

    info(f"远程仓库：{repo_url}")
    if args.no_push:
        warn("已指定 --no-push，未执行推送。")
        return 0

    gh_info = github_info(repo_url)
    pages_ready = False
    if gh_info and not args.no_pages:
        owner, repo = gh_info
        pages_ready = configure_pages(f"{owner}/{repo}")
        if pages_ready:
            ok("已把 GitHub Pages 的 Source 设置为 GitHub Actions")
        else:
            warn("未能自动配置 GitHub Pages，稍后可在网页上手动设置。")

    info("推送到 GitHub")
    push = run(["git", "push", "-u", "origin", branch], check=False)
    if push.returncode != 0:
        fail(
            "推送失败。请检查：\n"
            "  1. 仓库地址是否正确；\n"
            "  2. 是否已在 GitHub 创建空仓库（不要勾选 README/.gitignore/License）；\n"
            "  3. Git 凭据是否已登录；\n"
            f"  4. 如果仓库已有内容，先执行 git pull --rebase origin {branch}"
        )
    ok("推送完成")

    if gh_info:
        owner, repo = gh_info
        full = f"{owner}/{repo}"
        print("")
        print(f"仓库：   https://github.com/{full}")
        print(f"Actions：https://github.com/{full}/actions")
        print(f"站点：   {pages_url(owner, repo)}")
        if not args.no_pages and not pages_ready:
            pages_ready = configure_pages(full)
            if pages_ready:
                ok("已把 GitHub Pages 的 Source 设置为 GitHub Actions")
                if trigger_workflow(full):
                    ok("已重新触发 Hugo 工作流")
                else:
                    warn("请在 GitHub Actions 页面手动重新运行 Hugo 工作流。")
        if not args.no_pages and not pages_ready:
            print("")
            print("请打开下面的地址，把 Build and deployment → Source 设为 GitHub Actions：")
            print(f"  https://github.com/{full}/settings/pages")
    else:
        print("")
        print(f"远程仓库：{repo_url}")
        print("请到仓库 Settings → Pages 把 Source 设为 GitHub Actions。")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
