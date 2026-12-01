# 媒介场 · MEDIA FIELD

> 数字媒体艺术专业 · 2026 课程作品展 —— 一个用于展示数媒学生课程作品的静态网站。

**在线地址**：<https://fourthchen.github.io/QZY-MEDIA-FIELD/> ｜ **仓库**：<https://github.com/FourthChen/QZY-MEDIA-FIELD>

暗色展厅式的视觉语言：超大中文标题、实时 Canvas 粒子流场、编辑式非对称画廊、可分享的作品详情浮层。
**纯静态、零构建、零外部依赖**（字体本地子集化、图片本地存放），可直接部署到 GitHub Pages。

![首页预览](assets/img/og.jpg)

---

## 一、本地预览

```bash
# 任选一种，在仓库根目录执行
python -m http.server 8080          # Python 3
# 或
npx serve .                          # Node
```

浏览器打开 <http://localhost:8080>。
> 直接双击 `index.html` 也能看到页面与交互，但 `file://` 协议下浏览器会拒绝加载本地字体（自动回退系统宋体/黑体，排版会略变），要看到完整效果请用本地服务器。

## 二、目录结构

```
media-field/
├── index.html                  # 单页站点（结构 + 语义化骨架）
├── content/content.json        # ★ 唯一内容源：展览信息 + 12 件作品文案
├── assets/
│   ├── css/main.css            # 设计系统与全部样式
│   ├── js/
│   │   ├── data.js             # 由 scripts/build_data.py 从 content.json 生成
│   │   ├── app.js              # 渲染、筛选、作品浮层、光标与滚动交互
│   │   └── flowfield.js        # HERO 实时粒子流场
│   ├── fonts/                  # 本地子集化 woff2（Noto Serif SC / Instrument Serif / Space Grotesk）
│   └── img/
│       ├── works/<slug>.webp           # 作品封面 1500×1875
│       ├── works/thumbs/<slug>.webp    # 缩略图 600×750
│       ├── og.jpg                      # 社交分享图 1200×630
│       ├── hero-poster.jpg             # HERO 静态回退图
│       └── grain.png                   # 可平铺颗粒纹理
├── scripts/
│   ├── build_data.py           # content.json + 图片 → assets/js/data.js
│   ├── build_fonts.py          # 下载源字体并按站点用字子集化
│   ├── optimize_media.py       # 把真实作品图片批量裁切/压缩成站点规格
│   ├── generate_art.py         # 程序化生成示例作品的 12 张主视觉与全站图像
│   ├── make_og.py              # 用站点字体合成社交分享图 og.jpg
│   └── github_deploy.py        # 通过 GitHub API 建仓并推送（网络受限时使用）
├── .github/workflows/pages.yml # GitHub Pages 自动部署
└── SPEC.md                     # 设计与内容规范（改动前先读）
```

## 三、替换成真实课程作品（4 步）

1. **放素材**：把你的作品图片按 `slug` 命名放进 `assets/img/works/`，例如 `wuxiang.jpg`、`yeye.png`（也可以是 `wuxiang.mp4`，站点会自动用 `<video>` 播放）。
   支持的 slug 与作品名对应关系见 `SPEC.md` 第 3 节；如果你要增删作品，直接改 `content/content.json` 的 `works` 数组即可。
2. **压缩成站点规格**（推荐）：
   ```bash
   python scripts/optimize_media.py --input ./原始作品 --fit cover
   ```
   会生成 1500×1875 封面 + 600×750 缩略图（WebP），并打印缺失项。
3. **改文案**：编辑 `content/content.json` 里的 `title / author / statement / medium` 等字段（中文全角标点），保存为 UTF-8。
4. **重新生成数据**：
   ```bash
   python scripts/build_data.py     # 合并图片路径 → data.js
   python scripts/build_fonts.py    # 若改动了大量新汉字，重跑子集化字体
   ```
   刷新页面即可。字体脚本只在你新增了「当前页面没出现过的汉字」时才需要重跑。

> 想换成真实的展览名/学校/时间？改 `content/content.json` 的 `site`、`visit`、`credits` 三个对象即可，全套页面文案都来自这里。

## 四、部署到 GitHub Pages

仓库已内置 `.github/workflows/pages.yml`：

1. 推送到 `main` 分支；
2. 仓库 **Settings → Pages → Build and deployment → Source** 选择 **GitHub Actions**；
3. 首次 Action 跑完，站点地址为 `https://<用户名>.github.io/<仓库名>/`。

也可以不用 Actions：Settings → Pages → Source 选 **Deploy from a branch** → `main` / `/ (root)`。
（`.nojekyll` 已就位，避免 Jekyll 处理静态资源出错。）

### 推送命令

若你的网络可直接访问 GitHub：

```bash
git remote add origin https://github.com/<用户名>/<仓库名>.git
git push -u origin main
```

当前工作区已附带 MinGit 与打包好的仓库，在**能访问 github.com** 的环境里也可以：

```powershell
# 方式 A：用附带的 push 脚本（自动寻找 MinGit）
powershell -ExecutionPolicy Bypass -File scripts/push_to_github.ps1 -RepoUrl https://github.com/<用户名>/<仓库名>.git

# 方式 B：从 bundle 克隆后推送
git clone media-field.bundle media-field-push
cd media-field-push && git remote set-url origin https://github.com/<用户名>/<仓库名>.git && git push -u origin main
```

> 如果所在网络访问 `github.com:443` 超时（仅 `api.github.com` 可用），可以用
> `python scripts/github_deploy.py --token <PAT> --repo <仓库名> --wait-pages`
> 走 REST API 建仓/提交并开启 Pages，脚本会自动上传全部文件。
> 若目标仓库已存在，脚本会在此基础上追加一个 commit。

## 五、设计与技术说明

- **视觉**：近黑底色 + 骨白衬线 + 荧光黄绿强调；12 栏编辑网格；作品图 4:5 统一比例；颗粒噪点叠层制造胶片感。
- **动效**：入场遮罩、逐字标题、滚动渐显、非对称画廊缩放、自定义光标（触屏自动隐藏）、平滑 hash 路由。
- **无障碍**：语义化标签、`alt` 完整、键盘可达（Esc 关闭 / ← → 切换作品 / Tab 焦点锁定）、`prefers-reduced-motion` 降级。
- **性能**：无框架、无 CDN、无网络字体请求；缩略图与封面分离、原生懒加载；Canvas 按设备像素比限幅 2，不可见时暂停。
- **浏览器**：Chrome / Edge / Safari / Firefox 近两年版本。

## 六、素材与版权

- 站内 12 件作品、作者姓名、班级、指导教师、展览信息均为**示例内容**，用于演示版式与交互，请替换为真实资料。
- 作品主视觉由脚本程序化生成（`scripts/generate_art.py`，输出到 `assets/img/works/`），可自由替换或删除。
- 字体：Noto Serif SC、Instrument Serif、Space Grotesk，均为 SIL Open Font License 1.1，可免费商用与自托管。

---

**许可**：页面代码可自由使用与修改；示例文案与生成图像仅作演示。
