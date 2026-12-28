"""Print and PDF viewer contracts, exercised without launching a browser."""

from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js is required")
def test_preview_print_options_and_pdf_viewer_stay_in_sync():
    script = r"""
const assert = require('node:assert/strict'), fs = require('node:fs'), vm = require('node:vm');
const elements = new Map(), listeners = {}, storage = new Map();
function element(selector) {
    if (!elements.has(selector)) elements.set(selector, {
        dataset:{}, hidden:false, classes:new Set(), setAttribute(){}, removeAttribute(){}, click(){},
        toggleAttribute(name, enabled) { this[name] = Boolean(enabled); },
        classList:{toggle(){}}
    });
    return elements.get(selector);
}
const choices = [false,true].map(open => ({open, querySelector:()=>null, hasAttribute:()=>true}));
const page = {querySelector:element, querySelectorAll:selector => selector === 'details[data-preview-choice]' ? choices : []};
let printCalls = 0, openCalls = 0, request, revoked, checkClosed, tab;
const ctx = {
    AbortController, Blob, navigator:{pdfViewerEnabled:true},
    URL:class extends URL {
        static createObjectURL(){return 'blob:recipe';}
        static revokeObjectURL(url){revoked = url;}
    },
    document:{body:{dataset:{viewerUserId:'person-a'}}, getElementById:element},
    window:{addEventListener:(name, callback)=>listeners[name]=callback,
        removeEventListener:name=>delete listeners[name],
        open(url,target) {
            assert.equal(url,'about:blank');
            assert.equal(target,'_blank');
            openCalls++;
            tab = {opener:this, document:{body:{style:{}}},
                location:{href:url,replace(value){this.href=value;}}};
            return tab;
        },
        print(){printCalls++;listeners.beforeprint();listeners.afterprint();}},
    localStorage:{getItem:key=>storage.get(key),setItem:(key,value)=>storage.set(key,value)},
    setTimeout:()=>1, clearTimeout(){}, setInterval:fn=>{checkClosed=fn;}, clearInterval(){},
    fetch:async(url, init)=>{
        assert.equal(tab.opener,null);
        request={url,...init};
        return {ok:true,blob:async()=>new Blob(['%PDF-test'],{type:'application/pdf'})};
    },
};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), ctx);
vm.runInContext(fs.readFileSync(process.argv[2], 'utf8'), ctx);
ctx.state = {page, url:'https://example.com/bread', draft:{display_name:'Corn Spoon Bread'},
    model:{title:'Corn Spoon Bread',saved_recipe_notes:[{heading:'Tip',items:['Saved note']}]},
    selections:{butter:'selected-bundle'}, projectionReady:true};
vm.runInContext('integratedRecipePreview=state', ctx);
const pdfButton = element('[data-preview-action="pdf"]');
pdfButton.dataset.previewAction='pdf';
(async()=>{
    assert.equal(ctx.loadRecipePreviewPreferences().print_notes,false);
    for (const size of ['smaller','normal','larger']) {
        for (let mask=0;mask<128;mask++) {
            const options={scale:2.5,text_size:size,nutrition_mode:'whole_recipe',
                show_image:Boolean(mask&1),show_nutrition:Boolean(mask&2),
                print_bundle_info:Boolean(mask&4),print_notes:Boolean(mask&8),show_favorites_rating:Boolean(mask&16),
                print_substitutes:Boolean(mask&32),combine_ingredients:Boolean(mask&64)};
            ctx.state.options=options;
            ctx.syncRecipePreviewOptions();
            assert.equal(element('[data-preview-image]').hidden,!options.show_image);
            assert.equal(element('[data-preview-nutrition]').hidden,!options.show_nutrition);
            assert.equal(element('[data-preview-print-notes]').hidden,!options.print_notes);
            assert.equal(element('.recipe-preview-card').dataset.textSize,size);
            assert.equal(element('.recipe-preview-card').dataset.printBundleInfo,
                options.print_bundle_info && !options.combine_ingredients);
            assert.equal(element('.recipe-preview-card').dataset.printSubstitutes,options.print_substitutes);
            assert.equal(element('.recipe-preview-card').dataset.printFavoritesRating,options.show_favorites_rating);
            ctx.saveRecipePreviewPreferences(options);
            assert.equal(ctx.loadRecipePreviewPreferences().print_notes,options.print_notes);
            assert.equal(ctx.loadRecipePreviewPreferences().show_favorites_rating,options.show_favorites_rating);
            revoked = null;
            await ctx.openRecipePreviewPdf(ctx.state);
            assert.equal(request.url,'/api/recipe_preview/pdf');
            assert.equal(request.cache,'no-store');
            const payload=JSON.parse(request.body);
            assert.deepEqual(payload.options,options);
            assert.deepEqual(payload.ingredient_option_selections,{butter:'selected-bundle'});
            assert.deepEqual(Object.keys(payload).sort(),['ingredient_option_selections','options','recipe','url']);
            assert.equal(request.headers['X-Recipe-PDF-Disposition'], 'inline');
            assert.equal(tab.document.title,'Corn Spoon Bread - AI Pantry.pdf');
            assert.equal(tab.location.href,'blob:recipe');
            checkClosed();
            assert.equal(revoked, null);
            tab.closed = true;
            checkClosed();
            assert.equal(revoked,'blob:recipe');
            assert.equal(ctx.state.pdfBusy,false);
        }
    }
    assert.equal(openCalls,384);
    assert.equal(printCalls,0,'Opening a PDF must not invoke Print');
    ctx.document.body.dataset.isGuestDemo='true';
    assert.equal(ctx.bindRecipePdfPreferences(ctx.state),null);
    pdfButton.hasAttribute = () => false;
    await ctx.handleRecipePreviewClick({target:{closest:()=>pdfButton}});
    assert.equal(openCalls,385,'Guest Open PDF still opens a temporary preview');
    assert.equal(request.url,'/api/recipe_preview/pdf');
    tab.closed = true;
    checkClosed();
    assert.equal(ctx.loadRecipePreviewPreferences().print_notes,false);
    ctx.saveRecipePreviewPreferences({...ctx.state.options,print_notes:false,show_favorites_rating:false});
    assert.equal(ctx.loadRecipePreviewPreferences().show_favorites_rating,false);
    ctx.document.body.dataset.isGuestDemo='false';
    assert.equal(ctx.loadRecipePreviewPreferences().show_favorites_rating,true);
    assert.equal(ctx.loadRecipePreviewPreferences().print_notes,true,'Guest settings stay separate');
    ctx.document.body.dataset.viewerUserId='person-b';
    assert.equal(ctx.loadRecipePreviewPreferences().print_notes,false,'Print preferences remain per-user');
    ctx.state.model.saved_recipe_notes=[];
    ctx.syncRecipePreviewOptions();
    assert.equal(element('[data-preview-print-notes]').hidden,true,'Do not print an empty notes section');
    listeners.beforeprint();
    assert(choices.every(choice=>choice.open));
    listeners.afterprint();
    assert.deepEqual(choices.map(choice=>choice.open),[false,true]);
    const printButton={dataset:{previewAction:'print'},hasAttribute:()=>false};
    await ctx.handleRecipePreviewClick({target:{closest:()=>printButton}});
    assert.equal(printCalls,1,'Print still uses the native print dialog');
    assert.equal(ctx.state.pdfBusy,false);
})().catch(error=>{console.error(error);process.exitCode=1;});
"""
    result = subprocess.run(
        [shutil.which("node"), "-e", script,
         str(ROOT / "PushShoppingList/static/js/recipe-preview-renderer.js"),
         str(ROOT / "PushShoppingList/static/js/recipe-preview.js")],
        capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stdout + result.stderr
