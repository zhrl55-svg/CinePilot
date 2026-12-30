# AI Director Studio 数据库设计

- 版本：v0.1；初期 SQLite，兼容迁移到 PostgreSQL。
- 约定：主键 UUID 字符串；时间统一 UTC ISO-8601；镜头时间使用整数毫秒；外键开启；软删除仅在有明确恢复需求时使用。

## 1. 实体关系
- Project 1:N ScriptRevision、Scene、Character、Shot、Asset、GenerationJob。
- Scene 1:N Shot；Shot N:M Character（通过 ShotCharacter）。
- Shot 1:N ShotRevision、CompiledPrompt；ModelVersion 1:N CompiledPrompt。
- Provider 1:N ModelVersion；ModelVersion 1:N ModelCapabilityEvidence。
- Project 1:N ExportRecord；Asset 可关联角色、场景或镜头（关联类型与ID需校验）。

## 2. 核心表

### projects
`id PK, name NOT NULL, project_type, aspect_ratio, target_duration_ms, language, status, created_at, updated_at`

### script_revisions
`id PK, project_id FK, revision_no, content, input_type, created_at`；唯一 `(project_id,revision_no)`。

### characters
`id PK, project_id FK, name, description, appearance_json, wardrobe_json, locked_fields_json, created_at, updated_at`。

### scenes
`id PK, project_id FK, name, location, environment_json, lighting_json, locked_fields_json, created_at, updated_at`。

### shots
`id PK, project_id FK, scene_id FK NULL, order_index, start_ms, duration_ms, shot_size, camera_angle, camera_motion, action, narrative_purpose, director_notes, version, created_at, updated_at`。
约束：`start_ms >= 0`, `duration_ms > 0`, `version >= 1`；索引 `(project_id,order_index)`。排序应通过事务整体更新，避免中间状态冲突。

### shot_characters
`shot_id FK, character_id FK, role_note`；联合主键 `(shot_id,character_id)`；服务层确保二者属于同一项目。

### shot_revisions
`id PK, shot_id FK, revision_no, snapshot_json, change_reason, created_at`；唯一 `(shot_id,revision_no)`。

### model_providers
`id PK, name UNIQUE, website_url`。

### model_versions
`id PK, provider_id FK, model_key, version_label, support_level, capability_json, constraints_json, verification_status, verified_at NULL, documentation_url, updated_at`；唯一 `(provider_id,model_key,version_label)`。
`verification_status` 允许 `verified/partial/unverified/deprecated`；未知能力值使用 `null`，不要使用 `false` 代替未知。

### model_capability_evidence
`id PK, model_version_id FK, capability_key, source_url, source_type, checked_at, notes`；记录能力声明依据。

### prompt_templates
`id PK, model_version_id FK, template_version, template_text, status, created_at`；唯一 `(model_version_id,template_version)`。

### compiled_prompts
`id PK, shot_id FK, model_version_id FK, template_version, shot_snapshot_json, positive_prompt, negative_prompt NULL, required_assets_json, suggested_parameters_json, warnings_json, created_at`。
编译记录为不可变快照；修改镜头后重新编译，不覆盖历史记录。

### assets
`id PK, project_id FK, owner_type, owner_id, asset_type, storage_path, mime_type, checksum, created_at`。`owner_type` 取 `project/character/scene/shot`；路径仅允许受控存储根目录。

### ai_jobs
`id PK, project_id FK, job_type, status, input_hash, error_code NULL, error_message NULL, created_at, started_at NULL, finished_at NULL`。

### export_records
`id PK, project_id FK, export_format, file_path, project_snapshot_hash, created_at`。

## 3. 数据一致性规则
1. 所有引用的角色、场景、镜头必须属于同一个项目。
2. 镜头时间线由服务层检查重叠/空隙，允许用户显式保留空隙但必须提示。
3. 删除已被引用角色/场景时，要求先解除引用或确认处理策略。
4. 对 Shot 使用乐观锁：更新时校验 `version`，避免覆盖并发编辑。
5. 生成失败不得删除原有分镜；保存 AI 原始响应时需考虑隐私与保留期限。
6. 模型能力来源和版本可追溯，未验证值不进入自动兼容性结论。

## 4. JSON 字段示例
```json
{
  "appearance_json": {"hair": "black short hair", "signature_features": ["round glasses"]},
  "locked_fields_json": ["hair", "signature_features"]
}
```
JSON 适用于可演进属性；高频筛选字段应逐步规范化为独立列。

## 5. 索引与迁移
建议索引：`shots(project_id,order_index)`、`compiled_prompts(shot_id,created_at)`、`ai_jobs(project_id,status)`、`assets(project_id,asset_type)`。
使用 Alembic 管理版本迁移；每次变更包含升级、必要时回滚方案、旧数据兼容检查和测试数据验证。

## 6. 最小种子数据
一个 MV 项目、两个角色、两个场景、三个镜头；两个**虚构测试模型**，能力分别标记为已知/未知，用于验证兼容性逻辑。测试模型不得展示为真实平台能力。
