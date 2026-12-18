"""Exercise the draft history model separately from rendering and network calls."""

from pathlib import Path
import shutil
import subprocess

import pytest


def test_history_groups_typing_bounds_snapshots_and_preserves_file_references():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required for the recipe history model")
    script = Path(__file__).resolve().parents[1] / "PushShoppingList/static/js/recipe-edit-history.js"
    model = script.read_text(encoding="utf-8").split("const recipeHistoryDraft", 1)[0]
    subprocess.run([node, "-e", model + r"""
        const assert = require('node:assert/strict');
        const file = new Blob(['test']);
        const initial = {title:'Bread',file};
        const history = createRecipeHistory(initial);
        const group = {};
        for (const title of ['B','Bu','Bun']) history.record({title,file},'Edit title',group);
        assert.deepEqual(history.move('undo'),{title:'Bread'});
        assert.equal(history.next('undo'),undefined);
        history.record(initial,'No change');
        assert.equal(history.next('redo').label,'Edit title');
        history.move('redo');
        assert.equal(history.current.title,'Bun');
        history.record({title:'Bun',file:null},'Delete image');
        history.move('undo');
        assert.equal(history.current.file,file);
        history.record({title:'Roll',file},'Branch');
        assert.equal(history.next('redo'),undefined);
        for (let i = 1; i <= 55; ++i) history.record({title:String(i),file},'Edit');
        for (let i = 0; i < 50; ++i) history.move('undo');
        assert.equal(history.current.title,'5');
        assert.equal(history.move('undo'),undefined);
        assert.equal(history.current.file,file);
        for (let i = 0; i < 50; ++i) history.move('redo');
        assert.equal(history.current.title,'55');
        assert.equal(history.move('redo'),undefined);
    """], check=True)
