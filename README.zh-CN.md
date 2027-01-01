# Bundle Scope Audit | Git 仓库范围核验

项目发起人：**gagezhang**。

一个健康、可解包且通过 Git 完整性检查的 bundle，仍可能缺少采购约定的分支或标签。这款离线工具分开核验**约定范围**与**收到对象的完整性**。

真实的本地 Git 测试：一份包含全部分支和标签的 bundle 有 3 个 ref、3 个可达提交；另一份仅包含 main 有 1 个 ref、2 个可达提交，两份都通过严格 Git 检查，但后者缺少 legacy 分支及 release 标签。另在公开 Scoregap 仓库实际复核：完整包 410,394 字节，main-only 409,093 字节，后者体积仍有 99.68%，却缺少约定的 18 个 ref。两个包均通过严格 fsck；缺失 ref 并不等于 18 段独立历史。

使用方式：
1. 在可信的原始仓库根目录采集 refs 清单：`python -m bundle_scope capture /path/to/source > source.json`。
2. 在收到交付物前，从独立可信渠道固定该清单 SHA-256；保持源 refs 不变，使用 `git bundle create export.bundle --branches --tags` 导出。
3. 接收端执行 `python -m bundle_scope verify source.json export.bundle --manifest-sha256 <可信摘要>`。替换占位符为真实 64 位十六进制摘要。

退出码 0 为范围匹配且完整性通过，1 为完整性通过但范围不匹配，2 为未核实、无效或不支持。不执行源码，不检出工作树；仅支持 branch/tag 直接 ref（不接受 HEAD 或其他命名空间），不接受增量或过滤 bundle。

注意：不能用供应商同一压缩包里的自报摘要证明原始范围。此工具不证明数据授权、真实来源、导出时间、LFS/子模块载荷、PR/Issue 历史、运行依赖或实际任务质量，也不是恶意文件沙箱。使用带资源限制、禁止网络的隔离环境和已更新的 Git。详细限制及复现见 [README.md](README.md)。

MIT 开源，16 项测试和独立 Git mirror 导入复核。
