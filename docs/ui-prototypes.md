# 三个交互样板 / Three interaction samples

样板需要显式 URL `?ux=preview`，只影响 Tasks、Settings、课程资料。其他页面和普通 URL 保留现有视图。本轮未经用户认可，不推广页面。 / Opt-in URL affects only Tasks, Settings and Files; no broader rollout or user design approval.

使用源码中的真实前端及现有设置/任务/可信文件接口，未复制第三方品牌素材。参考成熟侧栏、Reminders 的任务列表、Finder 文件夹树/面包屑/紧凑列表、System Settings 配置层级，以及 Apple HIG 的 sidebars/keyboards。ChatGPT/微信桌面的稳定导航和逐步展开习惯仅作为交互参考，不声称做了完整竞品审计。

References: [Apple HIG Sidebars](https://developer.apple.com/design/human-interface-guidelines/sidebars) and [Keyboards](https://developer.apple.com/design/human-interface-guidelines/keyboards). No third-party branding/assets included.

Tasks 提供今天、近期、个人规划、需要确认、已完成视图与列表/详情结构。近期包括明确标注“参考·待确认”的来源日期；个人目标不会成为官方 DDL，Effective DDL 仍 DEFERRED。详情中的个人备注/日期与原始来源分开，列表/详情切换保留草稿；实际保存仍通过既有后端。

Settings 复用本轮 P1 真配置，增加本地查找、紧凑分组与按需展开预算/显示偏好。保存配置不是账户连接成功；凭据只提交到固定 Keychain 接口，不回读。 / Uses real P1 configuration, with local search and progressive budget/display options.

课程资料复用既有安全映射和文件夹 key，展示课程/目录树、面包屑、搜索排序与分页。主操作是打开，Finder 定位和复制路径在“更多”菜单中；未知或不安全关联不会获得操作。 / Uses existing exact-key verified mapping, not filename guesses.

浏览器样板快捷键：⌘F 查找、⌘R 读取本机资料、⌘, 设置、Tasks 中 ⌘N 新待办、Escape 从详情返回；列表上下键移动焦点。输入框不被列表方向键截获。原生菜单增加同类实际命令、窗口和已有使用指南；构建不证明真实 GUI 验收。

隔离演示请运行 `python3 -B tools/run_ui_preview.py --port 18584`，使用终端输出的 URL。它仅创建 /private/tmp 合成配置与数据，禁用外部功能，凭据/原生打开仅模拟，不运行 Canvas 或 AI。不要在演示中输入真实凭据。Ctrl+C 停止并清理，不注册后台服务；拒绝使用18473/18474。 / Foreground synthetic preview only; Ctrl-C cleans temporary data, no daemon or installation changes.

工程验收后状态仅 READY_FOR_USER_UX_REVIEW。实际外部集成、安装版和用户审美认可仍需分别验收。 / Engineering pass is not user UX approval or real integration acceptance.

## 第二轮审核修订 / Revision 2

用户第一轮信息架构有条件认可，但最终产品UX未认可。本轮保留样板范围、导航、设计系统与安全边界，修订个人日期/备注首屏位置、Canvas三步说明、GPT能力范围和课程文件紧凑操作。760px设置保留六分类，课程目录默认折叠。状态仅READY_FOR_USER_UX_REVIEW_REV2，用户第二轮审核PENDING；未部署、未推广、未执行真实外部服务。

前后24张截图与独立报告见 `docs/migration/p2-ux-rev2-20261010/`。原验收记录为历史保留。 / Offline engineering passed; final user UX approval is pending.
