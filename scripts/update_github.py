#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""提交当前更改并推送到 GitHub。

这个脚本只在你手动运行时执行 git 命令；md2hugo.py 本身不会操作 git。
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from datetime import datetime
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


def github_info(url: str) -> Optional[tuple[str, str]]:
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


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="提交当前更改并推送到 GitHub")
    parser.add_argument("-m", "--message", help="提交说明；不填则询问")
    parser.add_argument("--branch", help="分支名；默认使用当前分支")
    parser.add_argument("--no-push", action="store_true", help="只提交，不推送")
    args = parser.parse_args(argv)

    if not command_exists("git"):
        fail("未找到 git，请先安装 Git for Windows：https://git-scm.com/download/win")
    if not (PROJECT_ROOT / ".git").exists():
        fail("当前目录还不是 Git 仓库，请先运行：python scripts/init_github.py")

    branch = args.branch or run(
        ["git", "branch", "--show-current"],
        check=False,
        capture=True,
        echo=False,
    ).stdout.strip()
    if not branch:
        fail("无法确定当前分支，请先创建并切换到一个分支。")
    ok(f"当前分支：{branch}")

    origin = run(
        ["git", "remote", "get-url", "origin"],
        check=False,
        capture=True,
        echo=False,
    )
    if origin.returncode != 0 or not origin.stdout.strip():
        fail("没有配置 origin 远程仓库，请先运行：python scripts/init_github.py")
    repo_url = origin.stdout.strip()
    ok(f"远程仓库：{repo_url}")

    has_head = (
        run(
            ["git", "rev-parse", "--verify", "HEAD"],
            check=False,
            capture=True,
            echo=False,
        ).returncode
        == 0
    )
    if not has_head:
        fail("仓库还没有任何提交，请先运行：python scripts/init_github.py")

    info("检查更改")
    run(["git", "add", "-A"], echo=False)
    staged = (
        run(
            ["git", "diff", "--cached", "--quiet"],
            check=False,
            echo=False,
        ).returncode
        != 0
    )
    if staged:
        message = args.message
        if not message:
            default_message = f"更新站点 {datetime.now():%Y-%m-%d %H:%M}"
            message = (
                input(f"提交说明（默认：{default_message}）：").strip()
                or default_message
            )
        run(["git", "commit", "-m", message])
        ok("已创建提交")
    else:
        warn("没有新的更改，将尝试推送已有提交。")

    if args.no_push:
        warn("已指定 --no-push，未执行推送。")
        return 0

    info("推送到 GitHub")
    push = run(["git", "push", "-u", "origin", branch], check=False)
    if push.returncode != 0:
        fail("推送失败，请检查网络、Git 凭据和远程仓库权限。")
    ok("推送完成")

    gh_info = github_info(repo_url)
    if gh_info:
        owner, repo = gh_info
        print("")
        print(f"仓库：   https://github.com/{owner}/{repo}")
        print(f"Actions：https://github.com/{owner}/{repo}/actions")
        print(f"站点：   {pages_url(owner, repo)}")
    else:
        print("")
        print(f"远程仓库：{repo_url}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
