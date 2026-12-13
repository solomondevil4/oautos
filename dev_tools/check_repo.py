#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""OAS 仓库级离线自检工具（在仓库根目录执行）。"""
from __future__ import annotations

import argparse
import ast
import importlib
import json
import sys
import types
from pathlib import Path

RULE_PREFIX = ("I_", "C_", "L_", "S_", "O_", "F_")


def stub_logger() -> None:
    """在导入 module.* 前注入空 logger，避免写 ./log/ 与 chdir 副作用。"""
    pkg = types.ModuleType("module")
    pkg.__path__ = ["module"]
    sys.modules.setdefault("module", pkg)
    lg = types.ModuleType("module.logger")

    class _Logger:
        def __getattr__(self, name):
            def _noop(*args, **kwargs):
                return None

            return _noop

    lg.logger = _Logger()
    sys.modules.setdefault("module.logger", lg)


def is_rule_const(name: str) -> bool:
    """判断是否为规则常量命名。"""
    return name.startswith(RULE_PREFIX) and len(name) > 2 and (name[2].isupper() or name[2].isdigit())


def collect_ast_refs(src_file: Path, task_assets_name: str) -> tuple[list[str], list[str], set[str]]:
    """从源码 AST 提取 self.<常量>、<Task>Assets.<常量> 及 self.<常量> 赋值集合。"""
    tree = ast.parse(src_file.read_text(encoding="utf-8", errors="replace"))
    self_refs: set[str] = set()
    explicit_refs: set[str] = set()
    assigned_self: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if (
                    isinstance(target, ast.Attribute)
                    and isinstance(target.value, ast.Name)
                    and target.value.id == "self"
                    and is_rule_const(target.attr)
                ):
                    assigned_self.add(target.attr)
        elif isinstance(node, ast.AnnAssign):
            target = node.target
            if (
                isinstance(target, ast.Attribute)
                and isinstance(target.value, ast.Name)
                and target.value.id == "self"
                and is_rule_const(target.attr)
            ):
                assigned_self.add(target.attr)
        if not isinstance(node, ast.Attribute) or not is_rule_const(node.attr):
            continue
        if isinstance(node.value, ast.Name):
            if node.value.id == "self":
                self_refs.add(node.attr)
            elif node.value.id == task_assets_name:
                explicit_refs.add(node.attr)
    return sorted(self_refs), sorted(explicit_refs), assigned_self


def check_pages(fails: list[str]) -> int:
    """调用 PageRegistry.load_all_pages() 验证全仓页面注册。"""
    try:
        from tasks.GameUi.registry import PageRegistry

        PageRegistry.load_all_pages()
        pages = PageRegistry.all()
        print(f"[PAGE] Loaded {len(pages)} pages via PageRegistry.load_all_pages()")
        return len(pages)
    except Exception as exc:
        fails.append(f"PageRegistry.load_all_pages() failed: {type(exc).__name__}: {exc}")
        return 0


def check_config_model(root: Path, fails: list[str], warns: list[str], target_task: str | None) -> None:
    """校验 ConfigModel 实例化及与 template.json 的字段对齐情况。"""
    try:
        from module.config.config_model import ConfigModel

        cfg = ConfigModel()
        print(f"[CONF] ConfigModel() instantiated OK ({len(type(cfg).model_fields)} fields)")
    except Exception as exc:
        fails.append(f"ConfigModel() failed: {type(exc).__name__}: {exc}")
        return

    tpl_path = root / "config" / "template.json"
    if not tpl_path.exists():
        warns.append("config/template.json not found")
        return

    try:
        tpl = json.loads(tpl_path.read_text(encoding="utf-8"))
        dumped = cfg.model_dump()
        if target_task:
            key = next((k for k in dumped if k.replace("_", "").lower() == target_task.lower()), None)
            if key and key not in tpl:
                warns.append(f"template.json missing task key '{key}'")
            elif key and dumped[key] != tpl[key]:
                warns.append(f"template.json differs from ConfigModel for '{key}'")
        else:
            missing = [k for k in dumped if k not in tpl]
            if missing:
                warns.append(f"template.json missing {len(missing)} ConfigModel keys: {', '.join(missing[:8])}{'...' if len(missing) > 8 else ''}")
    except Exception as exc:
        warns.append(f"template.json check error: {type(exc).__name__}: {exc}")


def check_single_task(root: Path, task_dir: Path, fails: list[str], warns: list[str]) -> None:
    """对单个任务目录执行 assets、png、script_task 与 MRO 遮蔽检查。"""
    task_name = task_dir.name
    assets_cls_name = f"{task_name}Assets"
    assets_cls = None

    assets_file = task_dir / "assets.py"
    if assets_file.exists():
        try:
            assets_mod = importlib.import_module(f"tasks.{task_name}.assets")
            assets_cls = getattr(assets_mod, assets_cls_name, None)
            if assets_cls is None:
                warns.append(f"{task_name}: {assets_cls_name} class not found in assets.py")
            else:
                for attr in dir(assets_cls):
                    if not is_rule_const(attr):
                        continue
                    val = getattr(assets_cls, attr)
                    file_path = getattr(val, "file", None)
                    if isinstance(file_path, str) and file_path:
                        resolved = (root / file_path).resolve()
                        if not resolved.exists():
                            warns.append(f"{task_name}: missing PNG {file_path} ({assets_cls_name}.{attr})")
                    folder_path = getattr(val, "folder", None)
                    if isinstance(folder_path, str) and folder_path:
                        resolved = (root / folder_path).resolve()
                        if not resolved.is_dir():
                            warns.append(f"{task_name}: missing folder {folder_path} ({assets_cls_name}.{attr})")
        except Exception as exc:
            fails.append(f"{task_name}: import assets.py failed: {type(exc).__name__}: {exc}")

    script_file = task_dir / "script_task.py"
    if not script_file.exists():
        return

    try:
        script_mod = importlib.import_module(f"tasks.{task_name}.script_task")
    except Exception as exc:
        fails.append(f"{task_name}: import script_task.py failed: {type(exc).__name__}: {exc}")
        return

    script_cls = getattr(script_mod, "ScriptTask", None)
    if script_cls is None:
        return

    try:
        self_refs, explicit_refs, assigned_self = collect_ast_refs(script_file, assets_cls_name)
    except SyntaxError as exc:
        fails.append(f"{task_name}: SyntaxError in script_task.py: {exc}")
        return

    for ref in self_refs:
        if ref in assigned_self:
            continue
        if not hasattr(script_cls, ref):
            fails.append(f"{task_name}: unresolved self.{ref} in script_task.py")
        elif assets_cls is not None and hasattr(assets_cls, ref):
            if getattr(script_cls, ref) is not getattr(assets_cls, ref):
                owner = next((c.__name__ for c in script_cls.__mro__ if ref in vars(c)), "?")
                warns.append(f"{task_name}: MRO shadow on self.{ref} (resolved from {owner}, not {assets_cls_name})")

    if assets_cls is not None:
        for ref in explicit_refs:
            if not hasattr(assets_cls, ref):
                fails.append(f"{task_name}: unresolved {assets_cls_name}.{ref} in script_task.py")


def main() -> int:
    parser = argparse.ArgumentParser(description="OAS offline repository health check")
    parser.add_argument("--task", help="Check a single task directory under tasks/")
    parser.add_argument("--strict", action="store_true", help="Exit 1 when warnings exist")
    args = parser.parse_args()

    root = Path.cwd()
    if not (root / "tasks").is_dir() or not (root / "module").is_dir():
        print("[ERROR] Run this script from the OAS repository root.")
        return 2

    sys.dont_write_bytecode = True
    sys.path.insert(0, str(root))
    stub_logger()

    fails: list[str] = []
    warns: list[str] = []

    check_pages(fails)
    check_config_model(root, fails, warns, args.task)

    tasks_root = root / "tasks"
    if args.task:
        target_dir = tasks_root / args.task
        if not target_dir.is_dir():
            print(f"[ERROR] Task directory not found: {target_dir}")
            return 2
        task_dirs = [target_dir]
    else:
        task_dirs = sorted(p for p in tasks_root.iterdir() if p.is_dir() and p.name != "__pycache__")

    for task_dir in task_dirs:
        check_single_task(root, task_dir, fails, warns)

    print(f"[SCAN] Checked {len(task_dirs)} task(s): {len(fails)} fail(s), {len(warns)} warning(s)")
    for w in warns:
        print(f"  [WARN] {w}")
    for f in fails:
        print(f"  [FAIL] {f}")

    if fails or (args.strict and warns):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
