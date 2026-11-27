# Assignment Intelligence / 作业要求整理

Beta 5.9 reads the complete text of an exactly associated, verified cached PDF without a model or network request. The task view puts submission instructions and general requirements before expandable question parts. Each row retains exact page spans, including disjunctions, exceptions and conditions. This is a layout-based reading aid, not a claim of general semantic understanding. / 本地完整读取已验证缓存，按原文章节与指令整理；每项可回溯页码与原文，不宣称通用语义理解。

- Supported layout: Instructions bullets, numbered Question/Task headings, lettered subparts, explicit Submission sections. Unrecognized prose remains context or complete per-page source. / 支持指令列表、题号与子题、明确提交段；无法归类的文字保留待人工核对。
- Submission alternatives remain one source instruction. Conditional code does not become an extra unconditional output. File names only come from explicit submission spans. / 保留二选一与条件，不编造文件名或交付物。
- All extractable pages are read, with a bounded 25 MiB / 60 pages / 60,000 characters limit. Any empty page is explicit PARTIAL_TEXT; unsupported/encrypted/over-budget/corrupt PDFs retain their original-file entry. Text does not reproduce diagrams, equations or page layout. / 超限或缺字不宣称完整；图形与公式需看原始 PDF。
- A process-local bounded cache reuses extraction and grouping only after verifying current file bytes, course ID, file ID, version and parser version. Cold starts re-read the original PDF; this avoids trusting unauthenticated derived text. Persistent head fingerprints detect version changes across restarts. / 同进程复用结果，重启重新核对原文件；跨启动保留版本指纹。
- Changed file versions hide the old checklist until an explicit recheck. Acknowledgments are bound to the content hash and row/page ID, saved independently of task progress and Canvas submission. Acknowledgment means the requirement was reviewed, not that the work was completed. / 换版需重新检查；核对记录不代表作业完成或 Canvas 提交。
- Only explicit `Due:` expressions in the supported full-date syntax are compared at minute precision to the saved Canvas time in the configured local zone. PDF timezone remains unconfirmed; no PDF date writes to official or personal dates. Other dates remain in complete source text for manual review. / 仅核对支持的明确日期格式，PDF 时区保持待核实，其他日期人工查看；不覆盖官方与个人日期。
- Reading position and open requirement disclosures survive returning from course files within the running App. / 运行期间往返资料与任务保留阅读位置和展开状态。
- AI remains disabled by default. The existing optional per-call preview/consent, selected pages, source quotes, uncertain parts and dedicated provider configuration remain in place. Teacher instructions to use an LLM do not authorize a provider call. / AI 默认关闭、逐次确认，不读取其他应用密钥。

## Verification / 验证

`tests/test_assignment_intelligence.py` covers page completeness, exact source spans, submission alternatives, conditional artifacts, unknown prose, date authority, changed versions, cache invalidation and independent review state. Focused real-source and current-build native evidence is recorded separately in the Beta 5.9 release receipt. / 合成边界测试与真实缓存、最终构建原生验收分别记录。
