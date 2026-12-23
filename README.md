# 抖藏 DouCang（个人维护版，无 AI）

原版界面（better-douyin 公开壳，见 LICENSE，非商用、个人使用）+ 自写真后端，
照 v1.1.4 逆向还原的逻辑重写、接近原版（不是原版源码）。
AI 评论/私信、自动化监控、MCP 已禁用。

## 已接通功能
- 链接解析下载（无水印，选流按原版 quality 逻辑：多集合过滤+偏好策略，
  设置里 download_quality 九档 auto/最高/H.264/4K/2K/1080P/720P/480P/最小体积）
- 推荐流、我的点赞、我的收藏
- 用户搜索、用户主页、作者作品列表、按作者批量下载
- 评论列表与回复（只读）
- 收藏合集、合集内视频
- 下载任务：暂停/恢复（断点续传 .part）、取消、失败下载列表/重试/移除
  （失败记录存 failed_downloads.json，重试前刷新详情重解析）
- 多账号：添加（粘贴 Cookie 校验）/切换/删除/刷新资料，每账号独立 Cookie，
  点赞/收藏/推荐/搜索等都用当前账号
- 扫码登录：设置页登录改为页面内二维码（抖音 passport 二维码接口 +
  1 秒轮询 + 登录后自动校验保存为账号）。
  注意：云端实测 passport 接口超时（IP 风控），流程代码完整、错误透传，
  必须在本机实测；扫码不行就用粘贴 Cookie，功能等价。
- 本地下载管理、媒体代理、设置（Cookie/下载目录/画质/并发）

## 结构
- `frontend/` React 界面源码，桥接层 `frontend/src/lib/tauri.ts` 调本地后端
- `dist/` 前端构建产物（已构建好，开箱可运行；改界面后重新构建覆盖）
- `server.py` Python 标准库后端：抖音签名接口、下载、配置、媒体代理、托管 dist
- `signing/` a_bogus / x_bogus / websign 签名（来自 jiji262/douyin-downloader，MIT，见目录内 LICENSE）
- `desktop.py` + `build.bat` 桌面 exe 打包（pywebview）
- `config.json` / `library.json` / `failed_downloads.json` / `downloads/`
  运行时生成（Cookie 只存本机，别外发；多账号 Cookie 都在 config.json 里）

## 运行（Windows）
1. 装 Python 3.10+（勾选 Add python.exe to PATH），双击 `启动.bat`（或 `start.bat`），服务起来后浏览器自动打开 http://127.0.0.1:8788；启动窗口不要关
2. 设置里扫码登录，或粘贴抖音网页版登录后的完整 Cookie（必须含 sessionid 和 UIFID）
3. 桌面版：双击 `build.bat` 生成 `dist-exe\DouCang.exe`。界面已构建好在 `dist/` 里，正常不需要 Node.js；只有删了 `dist/` 才需要 Node.js 18+ 重建。打包失败时窗口会停住显示报错，不会假报完成。

## 改界面后重新构建
```
cd frontend
npm ci --ignore-scripts
npm run build
```
产物输出到工程根目录 `dist/`，重启 server.py 生效。

## 实测情况（2026-12-23，云端）
- 前端 `npm run build` 成功（tsc+vite，7.3s）
- 后端冒烟：首页 200、health/账号/失败列表接口形状正确；
  无 Cookie/假参数下搜索、主页、评论、合集、扫码状态均返回明确错误不崩
- 评论接口云端匿名签名请求返回正常形状（假作品 ID 返回空列表）
- 本地慢速文件下载全流程：暂停（状态 paused）→恢复→完成 100%→历史记录生成；
  失败下载入列→重试→移除三件套状态流转正确
- 搜索接口云端返回空响应（风控）、扫码 passport 云端超时，均已透传错误

## 待本机验证
- 填真实 Cookie 后：用户搜索、用户主页/作品、按作者批量下载
- 评论列表/回复翻页、收藏合集/合集视频翻页
- 多账号添加第二个账号并切换后点赞/收藏是否对应
- 扫码登录全流程（出码、扫码、确认、自动保存）
- 真实视频暂停/恢复与失败重试

## 已知限制 / 还没接（P1/P2）
- P1：通知、点赞/收藏/关注/评论等写操作（需 ticket-guard）、创作者监控、
  MCP、点赞作者列表
- P2：好友私信全套、自动化、AI（明确不做）
- 画质上限由抖音转码决定；作者烧进画面的水印去不掉
- 仅保存自己有权保存的内容，遵守平台规则与版权要求；批量抓取有账号风控风险
