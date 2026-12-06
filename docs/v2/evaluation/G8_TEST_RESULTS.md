# G8 Final Test Results

- 日期：2026-12-06
- Python：3.11.17
- 依赖：`uv.lock` 锁定；`uv lock --check` 通过；`uv pip check` 157 packages compatible。
- 范围：V2 + P0，最终发布候选回归。

## 1. 收集范围

```text
V2 collected:            331
P0 collected:             47
Full V2 + P0 collected:  378
```

历史 G7 验收摘要记录 377 项；本轮为 378 项。差异来自 G7 收尾新增的
“合法零值回填”回归测试（V2 330 → 331），P0 未变。

## 2. 完整回归

命令：

```bash
PYTHONPATH=backend python -m pytest -q
```

结果：

```text
376 passed, 2 skipped, 3 warnings in 698.25s (0:11:38)
exit=0
```

说明：

- 2 个 skipped 为需要真实模型/在线条件的测试。
- 3 个 warnings 为 Docling/PyMuPDF 上游弃用提示，不是失败。
- 完整日志保存在执行环境：`/tmp/opencode/g8_full_tests.log`。

## 3. 无私有 fixture 回归

命令：

```bash
PYTHONPATH=backend python -m pytest -q -m "not requires_data"
```

结果：

```text
262 passed, 116 deselected, 1 warning in 31.28s
exit=0
```

## 4. 依赖与仓库检查

```text
uv lock --check   -> Resolved 164 packages in 3ms
uv pip check      -> Checked 157 packages; all installed packages compatible
git fsck          -> only historical dangling blob; current tree readable
tracked secrets   -> none found (`.env.example` contains empty placeholders only)
```

## 5. 结论

发布候选测试通过。`329 passed / 2 skipped` 是 V2 子集结果；V2 + P0 的发布口径是
`376 passed / 2 skipped (378 collected)`。
