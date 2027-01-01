"""Run a frozen selection of offline regression tests in a disposable checkout."""
import argparse
import ast
import multiprocessing
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[3]
SUITE = """food_readiness food_validation food_accuracy food_rule_consistency food_evidence_integrity
food_assessment_efficiency rule_analysis ingredient_assessments personal_profiles
food_profiles food_questions recipe_food_review ingredient_restrictions
food_rules_service dietary_preferences food_label_scanner food_rule_reapply
recipe_discovery meal_plan_shopping recipe_preview_shopping ingredient_choice_shopping_scaling
pantry_service pantry_cleanup pantry_workspace pantry_receipts
meal_planner health_conditions condition_auto_links dietary_assignment
condition_restrictions food_verification allergen_mapping recipe_preview_pdf_preferences""".split()


def copy_sources(base):
    tracked = subprocess.check_output(
        ["git","ls-files","-z","app.py","PushShoppingList","tests"], cwd=ROOT).decode().split("\0")
    files = {ROOT / name for name in tracked if name and (
        name.endswith((".py",".js",".cjs",".css",".html",".svg")) or
        name.startswith(("tests/food_accuracy/", "tests/fixtures/")) or
        name in ("PushShoppingList/data/health_conditions.json",
                 "PushShoppingList/data/iso_4217_currency_symbols_2026-01-01.csv"))}
    files.update(Path(__file__).resolve().parent.glob("*.py"))
    files.update(ROOT / "tests" / name for name in ("run_queue.py", "pytest_queue.py"))
    files.add(Path(__file__).resolve().with_name("editorial.sha256"))
    files.add(ROOT / "tests/test_food_validation.py")
    files.add(ROOT / "tests/test_food_readiness.py")
    files.add(ROOT / "docs/desktop-redesign-action-inventory.md")
    for path in files:
        target = base / path.relative_to(ROOT)
        target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(path,target)


def isolated(base):
    os.chdir(base)
    sys.path[:0] = [str(base),str(base/"tests")]
    if os.name == "nt":
        sys.path.append(str(Path(sys.base_prefix)/"Lib"/"site-packages"))
    for key in list(os.environ):
        if key.upper() not in ("SYSTEMROOT","WINDIR","PATH","PATHEXT","SYSTEMDRIVE","COMSPEC",
                                "NUMBER_OF_PROCESSORS","PROCESSOR_ARCHITECTURE"):
            del os.environ[key]
    home = str(base)
    os.environ.update(USERPROFILE=home,APPDATA=home,LOCALAPPDATA=home,HOME=home,TEMP=home,TMP=home,
                      SHOPPING_APP_ENV="testing",PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
    tempfile.tempdir = home
    node = shutil.which("node")

    def guard(event,args):
        if event == "subprocess.Popen" and node and args[0] is None and isinstance(args[1],str):
            if args[1] == subprocess.list2cmdline([node]) or args[1].startswith(subprocess.list2cmdline([node,"-e"])+" "):
                return
        if event in ("socket.connect","socket.sendto","socket.getaddrinfo","subprocess.Popen","os.system","socket.bind"):
            raise RuntimeError("Offline test guard blocked " + event)
        if event == "open" and isinstance(args[0],(str,bytes)) and args[2] & (
                os.O_CREAT|os.O_TRUNC|os.O_WRONLY|os.O_RDWR|os.O_APPEND):
            path = Path(os.fsdecode(args[0]))
            if not path.resolve().is_relative_to(base) and str(path).lower() not in ("nul","nul:",os.devnull):
                raise RuntimeError("Test write outside temporary directory")
    sys.addaudithook(guard)


def run(base, mode):
    import pytest
    options = ["-p","no:cacheprovider","-q","--tb=short","--show-capture=no",
               "--basetemp="+str(base/"run"),"--log-file="+str(base/"testing.log")]
    if mode == "scale":
        return pytest.main(options+["-s","tests/benchmark_food_assessment.py"])
    from PushShoppingList.services import user_account_service as accounts
    from test_store_permissions import create_user
    accounts.save_users({"users":[create_user("user-a","user-a@example.com")]})
    files = ["tests/test_"+s+".py" for s in (SUITE if mode=="broad" else ["food_validation","food_readiness"])]
    for file in files:
        for fn in ast.parse(Path(file).read_text(encoding="utf-8-sig")).body:
            if isinstance(fn, ast.FunctionDef) and fn.name.startswith("test_") and (
                    "browser" in fn.name or "run_browser(" in ast.unparse(fn) or "run_pantry_browser(" in ast.unparse(fn)):
                options.append("--deselect="+file+"::"+fn.name)
    if mode == "broad":
        files.extend("tests/test_product_selection_service.py::ProductSelectionServiceTest::"+name for name in (
            "test_required_food_rule_is_not_selectable_when_missing",
            "test_chatgpt_store_ranking_does_not_override_strict_food_rules"))
    return pytest.main(options+files)


def run_worker(base, mode):
    # Only the parent touches the host queue. Keep all worker writes inside
    # the disposable checkout, including pytest configuration and teardown.
    isolated(base)
    import pytest_queue
    pytest_queue.use_controller_slot()
    raise SystemExit(run(base, mode))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["focused","broad","scale"])
    mode = parser.parse_args().mode
    if not sys.flags.isolated or not sys.dont_write_bytecode:
        parser.error("Run with python -IB")
    sys.path.insert(0, str(ROOT / "tests"))
    from pytest_queue import pytest_slot

    with pytest_slot(f"offline.py ({mode})"), tempfile.TemporaryDirectory(prefix="pantry_v2_") as temp:
        base = Path(temp).resolve()
        if ROOT in base.parents:
            raise RuntimeError("Select a system temp directory outside the app")
        copy_sources(base)
        worker = multiprocessing.get_context("spawn").Process(target=run_worker, args=(base, mode))
        worker.start()
        worker.join()
        raise SystemExit(worker.exitcode)
