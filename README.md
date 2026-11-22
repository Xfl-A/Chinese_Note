# 高中语文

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
