# ZYERP 0.1.0 验收执行报告

- 执行日期：2026-12-27
- 验收对象：`D:\ALL_project\ZYERP`（志盈米业 ZYERP 0.1.0）及 `dist\ZYERP绿色便携版`
- 验收依据：《ZYERP 0.1.0 验收标准》第 3 版
- 应用技能：`python-testing-patterns`（含 references/advanced-patterns.md、references/details.md）、`reconciliation`、`thermo-nuclear-code-quality-review`
- 执行方式：4 个 Claude CLI 会话并行做测试补全、独立验收、账实对账审计、极端严格代码质量评审；主会话汇总问题、修复、回归，并做最终复核。

> 说明：本机 Claude CLI 的 Bash 工具因 Windows Git Bash `couldn't create signal pipe, Win32 error 5` 无法执行命令，4 个并行会话主要完成了源码级审计、风险清单与测试脚本编写；所有运行期测试由主会话使用 ZYERP 自带 `.venv38` 实际执行并留存日志。修复后另做两轮只读复核：thermo 复核 **Approve**，reconciliation 复核 **B-1 已关闭、建议通过验收**。

## 一、最终测试结果（修复后）

| 测试 | 命令/方式 | 结果 |
| --- | --- | --- |
| 检斤拆车基础测试 | `tests\test_split_calculator.py` | **141 checks 全部通过** |
| 桌面冒烟 | `tests\test_desktop_smoke.py`（离屏、临时副本） | **338 checks 全部通过** |
| 接口端到端 | `tests\test_e2e.py`（隔离副本 + 独立端口） | **ALL TESTS PASSED** |
| 拆车/计算器验收补充 | `tests\test_split_acceptance.py`（临时副本、临时库） | **140 passed，0 failed** |
| 备份保留/恢复边界 | `tests\test_backup_retention.py`（临时数据库） | **13 passed，0 failed** |
| 独立验收脚本 | `verify_acceptance.py`（隔离副本、临时服务、临时库） | **279 / 279 PASS** |

> PowerShell 因 PyQt5 字体目录缺失把 stderr 警告当作错误时，某些测试进程显示 exit code 1；日志末尾均为上述全量通过结论，属于 stderr 警告而非断言失败。

### 独立验收脚本覆盖

- B：登录、三角色、服务端权限矩阵、用户停启用/会话失效、 工作台 `/api/dashboard` 仅管理员（本轮修复）。
- C：计算器手填数量锁定/清空恢复；拆车 150000/53.19 不变量；总价款/数量固定、末车补差；负金额/零金额/字段缺项/前车金额/重复车号拒绝；皮重 409、40 吨 409、14 列导出（含农户筛选，本轮修复）。
- D：生产扣减、批次递增、原粮不足事务回滚、零扣减/零成品拒绝（本轮修复）。
- E/F：检验 12 项、草稿/签发/作废/锁定/复检、结论与判定矛盾拒绝（本轮修复）；出库待检/不合格拒绝、库存不足拒绝、销售与检验快照、重复提交防重（本轮修复）、零重量拒绝（本轮修复）。
- G：库存/流水勾稽、生产领用流水批次号（本轮修复）、8 类追溯关键词、四表导出 xlsm（内容类型本轮修复）、监管台账六表、追溯明细最新报告（本轮修复）、看板口径。
- J：手动备份、完整性校验、备份列表、损坏备份拒绝（本轮修复）、恢复回滚数据、旧会话立即 401（本轮修复）、恢复后自动迁移旧备份、安全备份列表、安全/手动备份不占 30 份名额（本轮修复）。
- K：手机 UA 三角色页面重定向、API 白名单（`/api/health` 已移除，本轮修复）、手机端入库/生产/出库、手机端计算器手填数量同步（本轮修复）。
- L：5 秒内相同出库重复提交返回原单、只扣一次库存、零重量出库拒绝、流水批次号、检验结论矛盾拒绝、入库导出农户筛选。

## 二、本轮主要修复

### 1. 检斤计算器与拆车（thermo 上轮 6 个 blocking 全部解决）

- `desktop/split_calc.py`：总价款 ≤0、标准吨价 ≤0、总价款不足以覆盖前车金额（末车金额 ≤0）返回 `error`，不再静默回退为“数量×吨价”或展示非法清单。
- `desktop/pages/inbound_page.py`：
  - 手填数量后改总价款/斤价不覆盖；手动清空数量框回到自动计算；自动设置数量时阻塞信号避免一次输入生成两次随机清单。
  - 部分车辆保存后锁定总价款/斤价/数量/皮重范围/入库日期/品种，全部保存后解锁；清空按钮重置拆车状态。
  - 拆车清单末车单价显示 4 位；同一时刻只保留一个未保存活动车辆，已填可重新填入；填入后手改皮重/净重/单价，提交前拒绝并提示重新填入。
  - 非法清单不展示、不可填入、不可保存。
- `main.py`：
  - 毛重/皮重先按 3 位小数舍入再算净重，校验净重 >0。
  - 拆车字段全有或全无；总车数≥2；车号范围；金额>0；标准单价>0。
  - 前 n-1 车金额必须等于净重×标准吨价；末车金额为补差金额。
  - 同一 `split_group` 校验总车数一致、品种/日期一致、车号不重复。
  - 拆车单价 4 位落库（前车标准吨价，末车金额÷净重）；正常单同样保留 4 位。
- `tests/test_split_acceptance.py`：新增 140 项断言覆盖上述规则与失败路径。

### 2. 权限、恢复与账实对账

- `/api/dashboard` 增加管理员校验：生产员/出库员 403。
- 恢复备份：
  - 校验 SQLite `integrity_check` 与关键表，损坏/非 SQLite 文件返回 400；
  - 恢复前安全备份，覆盖失败用安全备份回滚；
  - 恢复成功后清空 `sessions`（旧会话立即 401）、执行 `init_db()` 迁移旧备份；
  - 迁移回填旧库 `finished_lots.latest_report_id`/检验状态、销售记录报告关联、历史生产领用流水真实批次号。
- 备份保留：定时/手动/安全备份使用不同前缀；只有定时备份参与 30 份保留清理，手动/安全备份不占名额、不被清理；修复了恢复最旧备份时安全备份把源文件删掉的 B-1 阻断问题。
- 生产领用流水 `batch_no` 由批次日期改为真实原粮批次号。
- 入库明细导出增加 `farmer` 筛选并与列表一致；桌面端同步传参。
- 手机端 API 白名单移除 `/api/health`，与 README 一致。

### 3. 检验、出库与导出

- 签发时人工结论必须与 12 项判定一致，矛盾拒绝；为空自动生成规范结论；草稿改签空结论按本次判定生成，不沿用旧草稿矛盾结论。
- 出库：重量舍入后 ≤0 拒绝；同一用户 5 秒内完全相同的重复提交返回已创建单据，不重复扣库存。
- 追溯明细“最新报告”优先取 `finished_lots.latest_report_id`，兜底最新“已签发”报告，不再取到草稿/作废报告。
- 出厂检验报告、批次追溯四表导出统一经 `to_xlsm` 转为无宏 xlsm 内容类型。
- 手机端 `static/inbound.html` 计算器与桌面一致支持手填数量/自动计算/清空恢复；手机端仍无拆车界面。

## 三、Skill 复核结论

### thermo-nuclear-code-quality-review

- 首轮 6 个 blocking findings（拆车会话复用/重复车号、总价款 0 与末车 ≤0、手填状态机、单价精度契约、测试覆盖、后端校验边界）均已在 diff 中解决。
- 文件规模：`main.py`、`inbound_page.py`、`inspection_api.py` 在本轮 diff 前已超过 1000 行，本次未发生“从 1k 以下跨到 1k 以上”，新增代码落在既有模块/页面，属于既有单体债务延续；整体拆分列为后续重构项。
- 修复后复核：备份命名/保留边界、恢复完整性/回滚/会话清理/迁移、草稿改签结论等新增改动未引入结构性回归，**结论：Approve**。

### reconciliation

- 上一轮 A1–A13 中可落地项已修复并运行验证；库存（入库含拆车、生产领用、成品入库、销售出库）、销售/检验快照、追溯、看板、导出主链路勾稽通过。
- 唯一 blocking B-1（安全备份清理待恢复源文件）已关闭，有 `tests/test_backup_retention.py` 13 项和独立验收 J 组证据。
- 最终复核结论：**B-1 已关闭，建议通过验收**（保留非阻塞遗留项）。

### python-testing-patterns

- 新增测试使用临时副本/临时数据库/固定种子，测试独立、可重复、覆盖失败路径（非法总价款、负金额、字段缺项、重复车号、损坏备份、零重量、结论矛盾、重复提交）；运行命令与日志已留档。

## 四、非阻塞遗留项

1. 恢复/覆盖中途失败的故障注入回归用例未单独补齐（回滚代码已实现，成功恢复与损坏备份已验证）。
2. `DELETE FROM sessions` 捕获所有 `OperationalError`，理论上锁冲突会被忽略；建议后续只忽略 `no such table`。
3. 手动/安全备份无各自数量上限，长期使用会增长；旧版本遗留的手动备份命名可能仍被定时清理计数。
4. 出库 5 秒完全相同内容按重复提交处理，可能误伤真实连续相同订单；后续建议改幂等键。
5. 拆车服务端未保存/校验收货组总价款与总数量基准（由前端保证清单不变量），API 直接构造特殊末车组仍无法完全验证总额。
6. 单号/报告号超过 999/99 后按字典序取最大；看板 API 默认 today 与桌面默认 2025-01-01 口径不一；入库列表默认 limit 300 与导出全量口径不一。
7. 拆车皮重范围留空时皮重为 0，同批后续车辆会触发同日同皮重 409 确认（原有行为/测试断言）。
8. 手机端无拆车界面；普通单张检斤单无随机皮重按钮；备份仍明文、不跨盘；真实 Windows 7/Office 2016 未实测；便携 zip 仍是旧快照，正式分发前需重打并复验。
9. `main.py`、`inbound_page.py`、`inspection_api.py` 仍超过 1000 行的历史单体债务，建议后续重构拆分。

## 五、交付与运行提示

- 源码目录与 `dist\ZYERP绿色便携版` 已同步本轮修复文件；`dist\ZYERP绿色便携版_0.1.0.zip` 仍是旧快照，需重新打包。
- 若 8000 端口仍运行旧后端，请先关闭旧桌面窗口/停止旧服务，再双击 `启动ERP.bat` 或 `ZYERP.exe` 启动最新代码。
- 验收证据：`acceptance_evidence.json` 与 `acceptance_evidence/`（`verify_acceptance.py` 运行产物）；测试日志：`out_split_final.log`、`out_desktop_final.log`、`out_e2e_final.log`、`out_split_acceptance_after.log`、`out_backup_retention.log`、`out_verify_final.log`。

## 六、验收后缺陷修复（2026-12-27 10:36 用户反馈）

- **现象**：生产管理页“产品”无法选择；双击右侧“可用原粮批次”弹“操作未完成”，日志 `right_panel.py:79 _double(index): index.row()` 报 `AttributeError: 'int' object has no attribute 'row'`。
- **原因与修复**：
  1. `desktop\widgets\right_panel.py`：`cellDoubleClicked` 信号为 `(row, column)`，原槽函数误把 int 当 QModelIndex 调 `.row()`；改为 `(row, column)` 直接按行号取 `rows[row]`，同时用默认参数捕获 rows/回调，越界不触发。
  2. `desktop\widgets\product_combo.py`：可编辑产品下拉过滤后 `current_product()` 用过滤列表索引去访问完整产品列表，且把不匹配的旧当前产品插到过滤结果首位，导致输入关键字后选错/选不到产品；改为 itemData 存产品 dict、`currentData()` 取当前产品；输入关键字时只保留匹配项并置 `currentIndex=-1`，用户确认选择时再发 `product_changed`（防重复发出）；清空文本恢复全部；`set_product_id()` 先恢复完整列表再选中。
- **回归测试**：新增 `tests\test_ui_product_and_right_panel.py`（21 项通过）与 `tests\test_ui_production_product_select.py`（10 项通过，离屏启动真实 ProductionPage + 临时后端，验证关键字过滤、鼠标点击选择产品后标准/等级/鹰标联动、右侧原粮批次双击填入）；修复后桌面冒烟 338 项通过、独立验收脚本 279/279 通过。
- **同步与提示**：`product_combo.py`、`right_panel.py` 与测试已同步到 `D:\ALL_project\ZYERP` 及 `dist\ZYERP绿色便携版`；需关闭旧窗口/旧后端后重新启动生效。
- **追加修复（产品资料联动）**：
  - 产品框看不到下拉箭头：`theme.py` 增加 `chevron_down.png` 及 `QComboBox::down-arrow` / `QDateEdit::down-arrow` 样式；`ProductCombo` 支持回车选第一个匹配、↓ 打开下拉。
  - 产品资料更新不同步：`PUT /api/products/{id}` 事务内同步 `finished_lots` 与 `production_records` 的产品名称/规格/标准/鹰标/等级（历史 `order_items`/`sales_records`/`inspection_reports` 快照不改）；页面 `data_changed` 信号标记依赖页面为 dirty，切回缓存页面时才 `refresh()`（不再每次切页都刷新）；生产页/入库页刷新时保留当前选择；出库页刷新后重算已选批次的显示字段；`ProductCombo.set_products` 保留当前产品 id。
  - 回归验证：`tests\test_ui_production_product_select.py` 15 项通过（含修改产品资料后切回生产/出库页联动）、`test_ui_product_and_right_panel.py` 21 项通过、桌面冒烟 338 项通过、`verify_acceptance.py` 279/279 通过（F-21 已更新为“历史出库/销售快照不变、当前成品批次同步新名称”）。
- **追加修复（出库销售两级选择，方案 A）**：出库明细第 0 列为可搜索产品下拉（只列有合格可出库库存的产品），第 1 列为按产品过滤的合格成品批次下拉（含批次号/余量/报告号，单一批次自动带出），切换产品清空批次并联动规格/标准/鹰标/报告号；右侧“成品可用批次”只列合格可出库批次并支持双击同时填入产品+批次；`fill_order` 按批次反查产品回填。新增 `tests\test_ui_outbound_product_select.py` 13 项通过；桌面冒烟 338 项通过（待检批次不再进入出库候选，服务端仍 400 拦截）；`verify_acceptance.py` 279/279 通过。
- **追加修复（出库列宽/滚动与全量数据导出）**：
  - 出库明细“产品名称”列加宽至 220、“成品批次”列加宽至 360，表头支持拖动调列宽；产品/批次下拉弹出列表按最长文字自动加宽；表格启用逐像素横向滚动，窗口化时横向滚动条可拖动查看全部列；该集成测试 17 项通过。
  - 新增报表导出“全量数据完整导出 .xlsm”（`GET /api/export/full-data`，仅管理员），生成 14 个工作表：数据汇总、入库明细、原粮收购记录、进货查验记录、生产明细、出厂检验报告、销售记录、出库单明细、原粮批次库存、成品批次库存、库存流水、批次追溯明细、产品资料、原粮品种；已通过 `verify_acceptance.py` 新增 G-EXP-02～06 验证，总计 **284/284 通过**。
