# ZYERP 项目协作约定
## 修改前先输出三行
1. 改哪里：要改的文件与函数或页面。
2. 影响哪些文件：可能连带修改的接口、页面、测试、文档。
3. 跑什么测试：计划执行的测试命令。
先看本文件和文档目录，再按章节读取；不要每次全量读取 `README.md` 与 `docs\开发契约.md`。改代码优先用 SpannerCG 索引查调用关系，改完执行 `spannercg sync`。
## 目录职责
- 源码目录：`D:\ALL_project\ZYERP`，所有源码、网页、桌面端、测试、模板和文档都在这里修改并提交 Git。
- 便携版已停用：`dist\ZYERP绿色便携版` 不再维护，不要再用 `tools\sync_portable.py` 同步源码或作为安装包来源。
- Git 只管理源码目录，`dist` 不进入源码版本管理。
- 正式版安装包：运行 `.\.venv38\Scripts\python.exe tools\build_installer.py --publish`，脚本按白名单从源码目录复制应用文件，取 `.python38` 运行时、`.venv38\Lib\site-packages` 依赖和 `dist\_exe\ZYERP.exe` 启动器暂存到 `dist\installer_build\app`，先做打包运行时导入与源码语法自检，再调用 Inno Setup 编译；产物在 `dist\installer\ZYERP_Setup_<版本>.exe`，`--publish` 复制到 `static\downloads\`，脚本与 Inno 配置在 `tools\installer\`；默认使用 `.signing\ZYERP-CodeSign.pfx` 自签名（证书名称“光辉龙鑫电脑”）并校验公钥证书 SHA-1 指纹与 `security.py` 的 `CERT_THUMBPRINT` 一致，`--unsigned` 可跳过签名；安装包不包含 `data`、`backups`，覆盖安装和卸载默认保留用户数据；安装程序和软件每次启动都真实读取 `security.py` 的 `CERT_THUMBPRINT` 对应公钥证书并校验 SHA-1 指纹和当前有效期，未导入、指纹不一致或过期提示“没有安装证书”；私钥、PFX 和 `.signing\` 不提交 Git。
## 常见改动位置
- 应用入口、路由注册、静态挂载与备份线程：`main.py`
- 后端接口路由：`api\auth_routes.py`（登录/账号/日志）、`api\masterdata_routes.py`（品种/产品/标准）、`api\raw_routes.py`（原料入库/报废）、`api\production_routes.py`（生产）、`api\order_routes.py`（出库销售）、`api\scrap_request_routes.py`（报废申请审批）、`api\report_routes.py`（报表/导出/打印）、`api\pages_routes.py`（网页）
- 登录鉴权、角色权限、手机端中间件：`auth.py`
- 通用常量与工具函数：`common.py`
- Pydantic 请求模型：`schemas.py`
- 查询与出入库事务：`services\queries.py`、`services\stock_tx.py`
- 数据库表结构、迁移、备份、清空：`database.py`
- 出厂检验报告、报告作废、批次校验：`inspection_api.py`
- Excel 导出与打印 HTML：`excel_export.py`
- 桌面端导航与角色权限：`desktop\main_window.py`
- 桌面端业务页面：`desktop\pages\*.py`；通用弹窗表格：`desktop\widgets\`
- 网页端：`static\*.html`、`static\js\common.js`
- 测试：`tests\test_*.py`；导出模板：`templates\`
- 文档：`README.md`、`docs\开发契约.md`、`ZYERP功能缺口清单.md`、`tools\installer\使用说明_正式版.txt`
## 兼容性要求
- 必须兼容 Python 3.8，不使用 3.9 及以上语法或标准库特性。
- 必须兼容 Windows 7、Office 2016；导出使用无宏 xlsm 或模板指定格式。
- 桌面端保持 PyQt5 原生界面，不擅自引入重型新依赖。
## 文档按章节读
- 功能、启动、角色、打印导出、测试：先看 `README.md` 的二级目录，只读对应章节。
- 接口字段、权限、事务约定、桌面端约定：按章读 `docs\开发契约.md`，重点看 3.1、3.2、3.3、4、5。
- 变更范围和待办：看 `ZYERP功能缺口清单.md` 对应条目。
## 常用测试命令
```powershell
cd D:\ALL_project\ZYERP
.\.venv38\Scripts\python.exe tests\test_certificate_check.py
.\.venv38\Scripts\python.exe tests\test_split_calculator.py
.\.venv38\Scripts\python.exe tests\test_split_acceptance.py
$env:QT_QPA_PLATFORM='offscreen'; .\.venv38\Scripts\python.exe tests\test_desktop_smoke.py
```
`tests\test_e2e.py` 会清空业务数据，只能在隔离临时副本服务上运行，禁止直接指向正式库。