# 537Lab CampusKeep 极简官网（`site/`）

零构建、零外部 CDN、零外链字体、零遥测的静态单页官网，可直接托管于 GitHub Pages（已包含 `.nojekyll`）。

## 目录结构

- `index.html`：单页主体，严格执行零内联脚本 CSP（`default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'none'; object-src 'none'; base-uri 'self'; form-action 'none'`）。
- `assets/site.css`：温暖纸感编辑部样式表，全部采用系统字体栈，无远程资源引用。
- `assets/site.js`：极简渐进增强脚本（移动端导航菜单与 4 场景选项卡键盘切换）；关闭 JavaScript 仍可完整阅读全部内容与下载链接。
- `assets/ck-*.png`：5 张 2x 实机运行截图（2560×1720），全部取自合成演示学期真实运行界面，非真实学生账号数据。
- `assets/brand/app.svg`：项目开源 SVG 图标。
- `asset-provenance.json`：所有图片与图标的精确 SHA-256 校验值、尺寸与合成演示来源声明。
- `.nojekyll`：避免 GitHub Pages 运行 Jekyll 处理。

## 本地预览

```sh
python3 -m http.server 8000 --directory site
```

打开 `http://127.0.0.1:8000/` 即可预览。

## 诚实边界说明

- 页面截图均为合成演示学期运行界面，不包含真实学生账号或私人数据。
- 软件内置 36 所高校官方 Canvas 域名预设（含 35 个独立域名）并支持粘贴任意院校链接自动识别；并未逐一进行 36 所高校实机验证。
