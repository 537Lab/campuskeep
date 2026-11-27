# Security / 安全问题

CampusKeep 0.1.x is a macOS source preview. Security fixes target the current source revision; optional integrations remain experimental. Before sharing a report, remove tokens, signed URLs, account identifiers, course content, mail, screenshots of private material, databases and logs. Use synthetic reproduction data and describe the affected version, component and behavior.

CampusKeep 0.1.x 为 macOS 源码预览版，安全修复针对当前源码，可选集成仍属实验功能。报告问题时请用合成数据复现，说明版本、组件和行为；不得附带 token、签名 URL、账户标识、课程内容、邮件、私人截图、数据库或未脱敏日志。

Do not post credential values in public issues. If a credential has already been exposed publicly, revoke it through its issuer and preserve a sanitized account of where/when it was exposed. Removing a file does not remove its Git history. Until a public repository and a private reporting channel exist, keep vulnerability details local; a security contact/response SLA is not currently advertised. Before publication, configure GitHub private vulnerability reporting and verify the reporting link without putting a real secret in a test report.

不要把凭证值发到公开 issue。若已公开泄露，应在发行方撤销，并保留脱敏的泄露位置与时间记录。删除当前文件不会删除 Git 历史。公开仓库与私人报告渠道尚未建立时，漏洞细节保留本地；目前未承诺安全响应 SLA。发布时应启用 GitHub 私人漏洞报告并核对入口，测试报告不使用真实 secret。
