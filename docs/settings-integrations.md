# 设置中的账户与连接 / Accounts and connections in Settings

“账户与连接”显示当前 Canvas 实例，并提供采集运行预算与本机凭据入口。“GPT 与学习”保存官方 OpenAI API 的接口、模型、发送同意和实际 Worker 预算。配置保存、Keychain 凭据保存、连接验证分别完成；保存成功不表示 API 已连接。本轮源码验收只使用合成配置、拦截浏览器请求与模拟 Keychain，未部署到已安装 App。

Accounts and connections shows the current Canvas origin and exposes its run budget and local credential controls. GPT and study saves the official OpenAI API adapter, model, consent and actual Worker budgets. Configuration saving, Keychain saving and connection acceptance are separate. Offline source acceptance does not establish API connectivity or installed-app acceptance.

## 固定配置与来源边界 / Fixed configuration and source boundaries

服务器继续使用启动时选择的 `config.json` 与同目录 `translation_config.json`；浏览器不能选择文件路径、数据根或 Canvas 地址。已有 Canvas origin 只读，更换实例需要单独的数据与凭据迁移。主配置缺失时界面不创建新的权威数据根。文件或父目录别名、不安全权限、额外硬链接、旧明文凭据字段会停用写入并保留原文件。配置文件需属于当前用户、仅一个硬链接且权限为 `0600`，末级父目录不能由其他用户写入。非秘密未知字段与其他 Provider 定义保留；另一个写入者会导致 revision 冲突或有界 busy 响应。

The server retains its selected config and sibling translation file. The browser cannot select paths, data roots or a new Canvas origin. A missing main configuration never creates another authority. Aliases, unsafe permissions, additional hardlinks and legacy secret fields disable writes while preserving existing files. Files require current ownership, one hardlink and mode `0600`; the final parent must not be writable by other users. Unknown nonsecret fields and other Provider records are preserved. Competing changes yield revision conflicts or bounded busy responses. Configuration and credential operations share the same lease for cooperating GUI writers; unrelated external CLI writers are not proven to participate. Canvas instance migration remains separate.

## 凭据与发送同意 / Credentials and sending consent

只有点击“检查本机凭据是否存在”才请求 metadata。更新凭据使用密码输入，提交后立即清空，专用同源接口只写入固定 Keychain service，不回读旧密钥、不回传密钥，不写入配置或 localStorage。nonce、Origin、Host、JSON 类型、请求大小与页面 revision 共同约束更新。操作失败不会输出原始异常或秘密；凭据与配置没有跨文件原子事务，分别报告各自结果。

Credential metadata is requested only by an explicit button. The password input clears on submission. A dedicated same-origin endpoint writes only a fixed Keychain service, without reading or returning old secrets or storing them in files or localStorage. Host, Origin, nonce, JSON type, size and revision protect requests. Credential and configuration saves have separate outcomes and are not presented as one transaction.

明确启用并同意发送后，已有后台 Worker 可发送学习事项的标题、正文、操作说明及相关来源文本用于中文解读，内容可能包含个人信息。保存本身不调用 API；`--no-background` 模式不自动运行 Worker。其他活跃且同意发送的 Provider 会触发人工审阅门，不能通过本页隐式启动历史服务或关闭其他已运行服务。既有历史 adapter 不由本轮执行。ChatGPT 订阅不能证明 API 额度；模型支持与费用需要另行实际验收。

Once enabled and explicitly consented, the existing Worker may send academic item titles, bodies, action instructions and related source text to OpenAI for Chinese enrichment. This can include personal information. Saving itself makes no API call, and no-background mode does not automatically run the Worker. Other active consented Providers require manual review before changes can activate historical routes or stop another running Provider. No historical adapter is executed in this acceptance. ChatGPT subscriptions do not establish API credit, model support or billing acceptance.

## 现有能力 / Existing capabilities

Canvas 卡片直接链接“最后同步、失败原因与恢复”。提醒策略与只读计划复用现有界面，实际 EventKit 应用仍需单独授权。课堂入口提供已有日期、笔记、转写与导出操作；目录与模型按指南管理。同步计划在 CLI status / doctor 核对，GUI 不注册后台任务。备份使用既有 `backup.py`；没有一键恢复或数据迁移开关。离开设置会提示未保存草稿，刷新与请求失败保留编辑。

The Canvas card links directly to sync outcomes and recovery. Reminder policy and read-only plans reuse existing controls; real EventKit writes remain separately authorized. Classroom links expose existing date, note, transcription and export actions. Schedules remain verified through CLI status / doctor. Backup uses the existing backup CLI, with no claimed one-click restore or migration. Unsaved settings receive a departure prompt and survive refresh or request failures.
