import {PDFDocument} from "../vendor/pdf-lib-1.17.1/pdf-lib.esm.min.js";

async function merge(files) {
    const merged = await PDFDocument.create();
    merged.setTitle("AI Pantry – Merged PDFs");
    for (const [index, file] of files.entries()) {
        self.postMessage({progress:"Merging PDF " + (index + 1) + " of " + files.length + "…"});
        try {
            const source = await PDFDocument.load(await file.input.arrayBuffer(), {
                updateMetadata:false, throwOnInvalidObject:true
            });
            const pages = await merged.copyPages(source, source.getPageIndices());
            if (!pages.length) throw new Error("No pages");
            for (const page of pages) merged.addPage(page);
        } catch {
            self.postMessage({error:"Couldn’t merge “" + file.name +
                "”. It may be damaged or password-protected. Try another export."});
            return;
        }
    }
    self.postMessage({progress:"Preparing your download…"});
    const bytes = await merged.save();
    self.postMessage({blob:new Blob([bytes], {type:"application/pdf"}), pages:merged.getPageCount()});
}

self.onmessage = ({data}) => {
    merge(data).catch(() => {
        self.postMessage({error:"Couldn’t save the merged PDF. Try a smaller selection."});
    });
};
