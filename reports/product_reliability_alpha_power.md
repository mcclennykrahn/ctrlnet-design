# 实测可靠性 α0 / 功效可配置

## 依据（公式与来源，未编造系数）

- 内部可靠性与外部可靠性的公式与上一阶段相同：`r_i = (Qv P)_ii`，`MDB = δ0 / √(P Qv P)_ii`（不相关时即 σ·δ0/√r_i），外部影响 `dx = Qx Aᵀ P e_i · MDB`。`δ0 = z_{1−α/2} + z_{power}`，`λ0 = δ0²`。
- **实测路径默认不变**：Baarda 1968 的 α0 = 0.001（双侧）、功效 0.80。精确值 δ0≈4.13215、λ0≈17.07465，圆整表值 δ0=4.13、λ0=17.075。
- **设计阶段默认不变**：α=0.05、功效 0.80、λ0=7.849。新选项只作用于 `--measured` / 实测面板 / 报告的实测节，设计计算不会读这些选项。
- 输入范围：`0 < α0 < 0.5`，`0.5 ≤ 功效 < 1`。该范围内 δ0 恒为正。超出范围时命令行、API（422）和库函数都会报错，不 silently 回退。
- 若把实测 α0 / 功效设成 0.05 / 0.80，λ0 仍用设计阶段那个锁定的 7.849（与已有设计数字一致），报告会注明「与设计阶段默认相同」。其他组合按精确公式计算，报告注明「用户设定」。
- 缓存键只在非默认时写入 `reliability_alpha` / `reliability_power`，默认结果的历史缓存仍然有效，演示工程不必刷新。

## 入口

- `ctrlnet adjust --measured --reliability-alpha … --reliability-power …`（没有 `--measured` 时使用这两项会报错）。
- `ctrlnet network --reliability-alpha … --reliability-power …`
- `ctrlnet report --measured-reliability-alpha … --measured-reliability-power …`
- API：`/api/adjust/measured` 与 `/api/report` 的 `reliability_alpha`、`reliability_power`。
- 网页实测面板：「可靠性 α0」「功效」。报告下载链接跟面板取值走。

## 验证

- 默认路径：convention 仍是 baarda-1968，MDB、最小二乘和粗差探测数字与改前一致。
- Ghilani 例 16.2：α0=0.05、功效 0.80 时，r_i 不变，MDB 按 √(7.849 / λ0_Baarda) 缩放；σ̂0 与剔除集不变。α0=0.01、功效 0.90 时 convention 为 custom，报告出现「用户设定」。
- 非法值（α0=0.5、功效 0.49 等）返回错误。API 422。
- 工程缓存：默认与自定义结果并存，再次默认读取仍是 Baarda。
- 联合设计 API 仍是 λ0=7.849。

## 测试

- 全量 pytest：1843 passed, 3 skipped, 2 xfailed，282 s（随后补了报告第 13 节复现命令在非默认 α0 / 功效时带上对应选项，并重跑报告相关 24 项通过）。
- 浏览器端到端 `scripts/test_network_projects_e2e.py`：network projects e2e OK（默认摘要仍为 Baarda 1968，面板有可靠性 α0 / 功效输入）。

## 还缺的

- 三维基线对外仍用最弱 r_i / 最强 MDB 概括，还不是整条基线的联合（多维）统计量。多维 w 检验和向量 MDB 需要按文献（如 Baarda 1968、Teunissen 检验理论里对 q 维观测的 T = vᵀ Qv⁻¹ v ~ χ²(q)，以及非中心 χ² 的 λ0(q,α,β)）单独实现并验证，本步没有做。
- CI 仍需用户打开。
