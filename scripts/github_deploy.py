#!/usr/bin/env python3
"""通过 GitHub REST API 创建仓库并推送整个站点（无需本机安装 git，也不需要能访问 github.com）。

适用场景：本机到 github.com:443 的连接被拦截，但 api.github.com 可用。

准备：
    1. 在 https://github.com/settings/tokens 生成 Personal Access Token
       - 经典 token 勾选 `repo`（公开仓库也可只勾 `public_repo`）
       - 或 Fine-grained token 勾选 Contents: Read and write、Administration: Read and write、Pages: Read and write
    2. 执行：
       python scripts/github_deploy.py --token <TOKEN>
       # 或设置环境变量 GITHUB_TOKEN

选项：
    --repo media-field     仓库名（默认 media-field）
    --owner <用户名>        默认取 token 对应账号
    --private              创建私有仓库（默认公开）
    --message "..."         提交信息
    --dry-run              只列出将上传的文件，不调用写接口
    --skip-pages           不自动开启 GitHub Pages
"""
from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ROOT = Path(__file__).resolve().parent.parent
API = "https://api.github.com"

# 不参与上传的路径
SKIP_DIRS = {".git", ".fonts-src", "_gen", "tools", "node_modules"}
SKIP_FILES = {
    ".gitignore",          # 保留本地忽略规则，但不把 .fonts-src 等路径暴露给仓库
    "SPEC.md",
    "content/content.json",
}
# 说明：content.json 是内容源，建议一起上传；如需上传请从 SKIP_FILES 移除
SKIP_FILES.discard("content/content.json")

TEXT_EXT = {".html", ".css", ".js", ".json", ".md", ".yml", ".yaml", ".txt", ".svg", ".py", ".mjs"}


def request(method: str, path: str, token: str, body: dict | None = None) -> tuple[int, dict]:
    url = path if path.startswith("http") else API + path
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("User-Agent", "media-field-deploy")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            payload = json.loads(raw)
        except Exception:
            payload = {"message": raw.decode(errors="replace")}
        return exc.code, payload


def collect_files() -> list[tuple[str, Path]]:
    out = []
    for path in sorted(ROOT.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT)
        parts = set(rel.parts)
        if parts & SKIP_DIRS:
            continue
        if rel.as_posix() in SKIP_FILES:
            continue
        if path.name.startswith(".") and path.name not in {".nojekyll", ".gitignore"}:
            continue
        out.append((rel.as_posix(), path))
    return out


def ensure_repo(token: str, owner: str | None, repo: str, private: bool) -> tuple[str, str]:
    status, body = request("GET", "/user", token)
    if status != 200:
        sys.exit(f"token 无效（{status}）：{body.get('message')}")
    login = body["login"]
    owner = owner or login

    status, body = request("GET", f"/repos/{owner}/{repo}", token)
    if status == 200:
        print(f"仓库已存在：{body['html_url']}")
        return owner, repo
    if status != 404:
        sys.exit(f"查询仓库失败（{status}）：{body.get('message')}")

    print(f"创建仓库 {owner}/{repo} …")
    status, body = request("POST", "/user/repos", token, {
        "name": repo,
        "description": "媒介场 MEDIA FIELD — 数字媒体艺术专业课程作品展",
        "homepage": f"https://{owner}.github.io/{repo}/",
        "private": private,
        "has_issues": True,
        "has_wiki": False,
        "auto_init": False,
    })
    if status not in (200, 201):
        sys.exit(f"创建仓库失败（{status}）：{body.get('message')}")
    print(f"已创建：{body['html_url']}")
    return owner, repo


def get_head(token: str, owner: str, repo: str) -> tuple[str | None, str]:
    status, body = request("GET", f"/repos/{owner}/{repo}/git/ref/heads/main", token)
    if status == 200:
        return body["object"]["sha"], "main"
    # 空仓库：检查默认分支名
    status, repo_info = request("GET", f"/repos/{owner}/{repo}", token)
    branch = repo_info.get("default_branch") or "main"
    status, body = request("GET", f"/repos/{owner}/{repo}/git/ref/heads/{branch}", token)
    if status == 200:
        return body["object"]["sha"], branch
    return None, branch


def main() -> None:
    ap = argparse.ArgumentParser(description="通过 GitHub API 创建仓库并推送静态站点")
    ap.add_argument("--token", default=os.environ.get("GITHUB_TOKEN"))
    ap.add_argument("--repo", default="QZY-MEDIA-FIELD")
    ap.add_argument("--owner", default="FourthChen")
    ap.add_argument("--private", action="store_true")
    ap.add_argument("--message", default="feat: 媒介场 MEDIA FIELD 课程作品展示站")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--skip-pages", action="store_true")
    ap.add_argument("--wait-pages", action="store_true", help="推送后轮询 Pages/Actions 构建状态")
    args = ap.parse_args()

    files = collect_files()
    total = sum(p.stat().st_size for _, p in files)
    print(f"待上传 {len(files)} 个文件，共 {total / 1024 / 1024:.1f} MB")
    for rel, p in files:
        print(f"  {p.stat().st_size / 1024:8.1f} KB  {rel}")
    if args.dry_run:
        return

    if not args.token:
        sys.exit("缺少 token：--token 或环境变量 GITHUB_TOKEN")

    owner, repo = ensure_repo(args.token, args.owner, args.repo, args.private)
    head, branch = get_head(args.token, owner, repo)

    # 1) blobs
    print("上传文件内容 …")
    tree = []
    for i, (rel, path) in enumerate(files, 1):
        data = path.read_bytes()
        status, body = request("POST", f"/repos/{owner}/{repo}/git/blobs", args.token, {
            "content": base64.b64encode(data).decode(),
            "encoding": "base64",
        })
        if status not in (200, 201):
            sys.exit(f"上传 {rel} 失败（{status}）：{body.get('message')}")
        tree.append({"path": rel, "mode": "100644", "type": "blob", "sha": body["sha"]})
        if i % 20 == 0:
            print(f"  {i}/{len(files)}")
            time.sleep(0.2)

    # 2) tree
    print("创建目录树 …")
    status, body = request("POST", f"/repos/{owner}/{repo}/git/trees", args.token,
                           {"tree": tree, "base_tree": None})
    # 若已有历史，则基于当前 head 的 tree 追加
    if head:
        status, head_commit = request("GET", f"/repos/{owner}/{repo}/git/commits/{head}", args.token)
        base_tree = head_commit.get("tree", {}).get("sha")
        status, body = request("POST", f"/repos/{owner}/{repo}/git/trees", args.token,
                               {"tree": tree, "base_tree": base_tree})
    if status not in (200, 201):
        sys.exit(f"创建 tree 失败（{status}）：{body.get('message')}")
    tree_sha = body["sha"]

    # 3) commit
    print("创建 commit …")
    status, me = request("GET", "/user", args.token)
    login = me.get("login", owner) if status == 200 else owner
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    commit_body = {
        "message": args.message,
        "tree": tree_sha,
        "author": {"name": login, "email": f"{login}@users.noreply.github.com", "date": now},
        "committer": {"name": login, "email": f"{login}@users.noreply.github.com", "date": now},
    }
    if head:
        commit_body["parents"] = [head]
    status, body = request("POST", f"/repos/{owner}/{repo}/git/commits", args.token, commit_body)
    if status not in (200, 201):
        sys.exit(f"创建 commit 失败（{status}）：{body.get('message')}")
    commit_sha = body["sha"]

    # 4) ref
    if head:
        status, body = request("PATCH", f"/repos/{owner}/{repo}/git/refs/heads/{branch}", args.token,
                               {"sha": commit_sha, "force": True})
    else:
        status, body = request("POST", f"/repos/{owner}/{repo}/git/refs", args.token,
                               {"ref": f"refs/heads/{branch}", "sha": commit_sha})
    if status not in (200, 201):
        sys.exit(f"更新分支失败（{status}）：{body.get('message')}")
    print(f"已推送分支 {branch} @ {commit_sha[:8]}")

    # 5) 开启 GitHub Pages（Actions 构建模式）
    if not args.skip_pages:
        status, body = request("POST", f"/repos/{owner}/{repo}/pages", args.token,
                               {"build_type": "workflow"})
        if status in (200, 201, 204):
            print(f"GitHub Pages 已开启（Actions 构建）：{body.get('html_url', '')}")
        elif status == 409:
            print("GitHub Pages 已是开启状态。")
        else:
            # 回退：分支构建
            status, body = request("POST", f"/repos/{owner}/{repo}/pages", args.token,
                                   {"source": {"branch": branch, "path": "/"}})
            if status in (200, 201):
                print(f"GitHub Pages 已开启（分支构建）：{body.get('html_url')}")
            else:
                print(f"（Pages 未自动开启：{body.get('message')}；请到 Settings → Pages 手动开启）")

        # 轮询部署状态（最多约 3 分钟）
        if args.wait_pages:
            print("等待 Pages 构建 …")
            for _ in range(36):
                time.sleep(5)
                st, info = request("GET", f"/repos/{owner}/{repo}/pages", args.token)
                if st == 200 and info.get("status") in ("built", "building"):
                    print(f"  Pages 状态：{info.get('status')} → {info.get('html_url')}")
                    if info.get("status") == "built":
                        break
                st2, runs = request("GET", f"/repos/{owner}/{repo}/actions/runs?per_page=1", args.token)
                if st2 == 200 and runs.get("workflow_runs"):
                    r = runs["workflow_runs"][0]
                    print(f"  最新 Action：{r.get('name')} / {r.get('status')} / {r.get('conclusion')}")
                    if r.get("status") == "completed":
                        break

    print(f"\n仓库地址：https://github.com/{owner}/{repo}")
    print(f"站点地址（首次部署约需 1 分钟）：https://{owner}.github.io/{repo}/")


if __name__ == "__main__":
    main()
