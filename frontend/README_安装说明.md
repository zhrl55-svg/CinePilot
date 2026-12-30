# CinePilot v0.2 风格 React 迁移包

这是前端覆盖补丁，不包含后端，也不包含原始概念图里的摄影素材。视觉采用深蓝紫三栏工作台、镜头胶片条、角色场景卡片、模型选择器。

## Windows PowerShell

1. 备份 `D:\CinePilot\frontend\src` 和 `vite.config.ts`。
2. 将本压缩包内 `src` 文件夹、`index.html`、`vite.config.ts` 复制到 `D:\CinePilot\frontend`，允许覆盖同名文件。请不要删除已有 `package.json`、`package-lock.json` 和 `node_modules`。
3. 检查 `package.json` 是否包含 `react`、`react-dom`、`vite`、`@vitejs/plugin-react`、`typescript` 以及 `@types/react` 和 `@types/react-dom`。若缺少插件：`npm install -D @vitejs/plugin-react`。
4. 运行 `npm run dev`，打开 http://localhost:5173。

## API 注意

本补丁按 `/api/v1/projects` 等约定请求，后端具体字段可能与现有工程不同。若收到 404/422，请对照 http://localhost:8000/openapi.json 调整 `src/main.tsx` 中的请求路径和 payload。该包不是在你的实际仓库中运行验证过的集成版本。

- 已实现：项目创建/打开、剧本输入、镜头列表与属性编辑、角色场景本地卡片、多模型草稿、JSON/CSV/MD本地导出。
- 后端依赖：项目、剧本、镜头API。角色场景暂用 localStorage。
- 尚未实现：真正 AI 分镜、图片/视频生成、镜头排序后端、模型真实能力校验、上传素材。

不应将原型输出误认为已完成真实多模型适配。
