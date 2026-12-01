# Roleplay Frontend V2

沉浸式聊天前端，与现有 `frontend/` 和 `pet.html` 并存。技术栈为 Vite、React、TypeScript、Zustand 和 GSAP；Live2D 复用现有 `frontend/assets/` 运行时与模型。

## 启动

```bash
cd frontend-v2
npm install
npm run dev
```

开发服务器默认运行在 `http://127.0.0.1:5173/v2/`，将 `/chat`、`/api`、`/voice`、`/assets`、`/js` 代理到 `127.0.0.1:8000`。首次使用需先启动后端。

生产构建：

```bash
npm run typecheck
npm run lint
npm run test:run
npm run build
```

构建产物位于 `frontend-v2/dist/`，由 FastAPI 挂载到 `/v2/`。旧首页 `/` 与桌宠 `/pet.html` 保持不变。

## 场景素材

当前使用圣洛夫基金会大厅背景，源文件为 2592×1080。项目内提供：

- `public/scenes/foundation-hall.avif`
- `public/scenes/foundation-hall.webp`
- `public/scenes/foundation-hall-1920.webp`：1920px 回退版本

场景路径与尺寸在 `src/domain/scene-manifest.ts` 中统一管理；资源加载失败会自动回退到 CSS 场景，文字聊天不受影响。

字体当前使用系统本地字体，不依赖 Google Fonts。环境音尚未接入，等待用户提供自有或明确许可的素材。

## 资产来源

- 基金会大厅：[myssal/Reverse-1999-CN-Asset · jijinhuidatang.png](https://github.com/myssal/Reverse-1999-CN-Asset/blob/master/singlebg/storybg/bg/jijinhuidatang.png)，Git blob SHA `bbb77b60eccd878d9e58289529a1cbd0712a6c12`。
- Live2D 模型、纹理、映射与 Cubism/Pixi 运行时：复用本仓库现有 `frontend/assets/`。
- 图标与装饰：V2 的 CSS/SVG 实现。
- 1999 素材权利归原权利人所有；源仓库未提供明确开源许可证，仅用于个人非商业项目，不要公开打包分发。

## 验证截图

验收截图保存在仓库根目录 `deliverables/`：

- `frontend-v2-desktop.png`：1440×900
- `frontend-v2-1280.png`：1280×720
- `frontend-v2-1920.png`：1920×1080
- `frontend-v2-mobile.png`：390×844
