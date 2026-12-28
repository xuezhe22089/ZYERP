# -*- coding: utf-8 -*-
"""波次 0 基线测试 A：便携/复制清单一致性。

用 AST 解析 tools/sync_portable.py、5 个既有 tests 与 verify_acceptance.py 的复制清单；
api/、services/ 目录存在时，所有清单必须包含它们。
运行：
    .\.venv38\Scripts\python.exe tests\audit\test_portable_manifest.py
"""
import ast
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))

import harness  # noqa: E402

REQUIRED_FILES = [
    "version.py",
    "main.py",
    "common.py",
    "auth.py",
    "schemas.py",
    "database.py",
    "inspection_api.py",
    "excel_export.py",
    "security.py",
    "run_server.py",
    "print_screenshot.py",
]
REQUIRED_DIRS = ["static", "desktop", "templates"]
SYNC_REQUIRED_DIRS = ["static", "desktop", "templates", "docs"]
EXISTING_TEST_FILES = [
    "test_desktop_smoke.py",
    "test_split_acceptance.py",
    "test_split_calculator.py",
    "test_ui_outbound_product_select.py",
    "test_ui_production_product_select.py",
]


def _parse_tree(path):
    return ast.parse(Path(path).read_text(encoding="utf-8"))


def _module_list_constants(path, name):
    """解析模块顶层 `NAME = [ "a", ... ]`，返回字符串列表；找不到返回 None。"""
    tree = _parse_tree(path)
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == name:
                    if isinstance(node.value, ast.List):
                        values = []
                        for elt in node.value.elts:
                            if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                                values.append(elt.value)
                            elif isinstance(elt, ast.Str):
                                values.append(elt.s)
                        return values
    return None


def _function_list_constants(path, func_name):
    """收集函数体内所有 list 字面量中的字符串常量（用于 copy_project 目录清单）。"""
    tree = _parse_tree(path)
    found = None
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == func_name:
            found = []
            for sub in ast.walk(node):
                if isinstance(sub, ast.List):
                    for elt in sub.elts:
                        if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                            found.append(elt.value)
                        elif isinstance(elt, ast.Str):
                            found.append(elt.s)
            break
    return found


def _optional_package_dirs():
    return [name for name in ("api", "services") if (ROOT / name).is_dir()]


def _assert_dirs_cover_optional(dirs, label):
    dirs = list(dirs or [])
    for name in _optional_package_dirs():
        assert name in dirs, "%s 缺少可选包目录 %s（现有: %r）" % (label, name, dirs)


def test_sync_portable_manifest():
    sync_path = ROOT / "tools" / "sync_portable.py"
    files = _module_list_constants(sync_path, "FILES")
    dirs = _module_list_constants(sync_path, "DIRS")
    assert files is not None, "sync_portable.py 未找到 FILES 列表"
    assert dirs is not None, "sync_portable.py 未找到 DIRS 列表"

    for name in REQUIRED_FILES:
        assert name in files, "sync_portable.FILES 缺少 %s" % name
    for name in SYNC_REQUIRED_DIRS:
        assert name in dirs, "sync_portable.DIRS 缺少 %s" % name
    _assert_dirs_cover_optional(dirs, "sync_portable.DIRS")

    # main.py 必须保留版本号文本（基线特征）
    main_text = (ROOT / "main.py").read_text(encoding="utf-8")
    assert "version=APP_VERSION" in main_text and "from version import APP_VERSION" in main_text, (
        "main.py 缺少统一版本常量 version=APP_VERSION"
    )


def test_existing_tests_dirs():
    for filename in EXISTING_TEST_FILES:
        path = ROOT / "tests" / filename
        assert path.is_file(), "既有测试文件不存在: %s" % filename
        dirs = _module_list_constants(path, "DIRS")
        assert dirs is not None, "%s 未找到顶层 DIRS 列表" % filename
        for name in REQUIRED_DIRS:
            assert name in dirs, "%s 的 DIRS 缺少 %s（现有: %r）" % (filename, name, dirs)
        _assert_dirs_cover_optional(dirs, "%s 的 DIRS" % filename)
        tree = _parse_tree(path)
        func_names = {
            node.name for node in tree.body if isinstance(node, ast.FunctionDef)
        }
        assert "copy_project" in func_names, "%s 缺少 copy_project()" % filename


def test_verify_acceptance_copy_project_dirs():
    path = ROOT / "verify_acceptance.py"
    assert path.is_file(), "verify_acceptance.py 不存在"
    constants = _function_list_constants(path, "copy_project")
    assert constants is not None, "verify_acceptance.py 未找到 copy_project()"
    const_set = set(constants)
    # 基线 copy_project 复制 static 与 desktop（templates 未复制，仅记录于笔记）
    for name in ("static", "desktop"):
        assert name in const_set, "verify_acceptance.copy_project 缺少目录 %s" % name
    for name in _optional_package_dirs():
        assert name in const_set, (
            "verify_acceptance.copy_project 缺少可选包目录 %s" % name
        )


def test_temp_copy_imports_main_without_missing_modules():
    tmp = Path(tempfile.mkdtemp(prefix="zyerp_agentA_manifest_"))
    try:
        work = tmp / "work"
        work.mkdir()
        harness.copy_project(work)

        for name in REQUIRED_FILES:
            assert (work / name).is_file(), "临时副本缺少源文件 %s" % name
        for name in REQUIRED_DIRS:
            assert (work / name).is_dir(), "临时副本缺少目录 %s" % name
        for name in _optional_package_dirs():
            assert (work / name).is_dir(), "临时副本缺少可选包目录 %s" % name

        script = (
            "import sys; sys.path.insert(0, sys.argv[1]); import main; "
            "print('AGENT_A_IMPORT_OK:' + main.app.version)"
        )
        proc = subprocess.run(
            [sys.executable, "-c", script, str(work)],
            cwd=str(work),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        stdout = proc.stdout.decode("utf-8", "replace")
        stderr = proc.stderr.decode("utf-8", "replace")
        assert proc.returncode == 0, "临时副本 import main 失败 rc=%s\nstdout:\n%s\nstderr:\n%s" % (
            proc.returncode, stdout, stderr
        )
        assert "AGENT_A_IMPORT_OK:1.3.1" in stdout, (
            "临时副本 import main 输出异常:\n%s\n%s" % (stdout, stderr)
        )
    finally:
        shutil.rmtree(str(tmp), ignore_errors=True)


def main():
    tests = [
        ("sync_portable_manifest", test_sync_portable_manifest),
        ("existing_tests_dirs", test_existing_tests_dirs),
        ("verify_acceptance_copy_project_dirs", test_verify_acceptance_copy_project_dirs),
        (
            "temp_copy_imports_main_without_missing_modules",
            test_temp_copy_imports_main_without_missing_modules,
        ),
    ]
    failed = 0
    started = time.time()
    for name, fn in tests:
        t0 = time.time()
        try:
            fn()
            print("PASS %s (%.2fs)" % (name, time.time() - t0))
        except Exception as exc:
            failed += 1
            print("FAIL %s (%.2fs): %s: %s" % (
                name, time.time() - t0, type(exc).__name__, exc
            ))
    total = len(tests)
    print("SUMMARY test_portable_manifest: %d/%d passed, %d failed, %.2fs" % (
        total - failed, total, failed, time.time() - started
    ))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
