// Use the same size budget as the recipe PDF library. Report an error before
// starting the download if any selected document cannot be included.
const maxBytes = 200 * 1024 * 1024;

function archiveName(filename, used) {
    // Keep the original name when possible, including non-English characters.
    // A ZIP entry must be a single portable filename, never a relative path.
    let stem = filename.normalize().replace(/\.pdf$/i, "").replace(/[\\/:*?"<>|\x00-\x1f]/g, "_")
        .replace(/^[.\s]+|[.\s]+$/g, "") || "Menu";
    if (/^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\.|$)/i.test(stem)) stem = "_" + stem;
    let name = stem + ".pdf";
    for (let n = 2; used.has(name.toLowerCase()); n++) name = stem + " (" + n + ").pdf";
    used.add(name.toLowerCase());
    return name;
}

function downloadError(userMessage) {
    return Object.assign(new Error(userMessage), {userMessage});
}

function checkSize(bytes) {
    if (bytes > maxBytes) throw downloadError("Select up to 200 MB of PDFs per download. Try a smaller selection.");
}

async function mergePdfs(files, workerUrl, signal, report) {
    // Keep parsing and copying PDF pages off the UI thread. Closing the
    // dialog can then stop a large merge, including during serialization.
    const worker = new Worker(workerUrl, {type:"module"});
    try {
        return await new Promise((resolve, reject) => {
            signal.addEventListener("abort", () => reject(signal.reason), {once:true});
            worker.onerror = () => reject(downloadError("Couldn’t start the PDF merger. Refresh the library and try again."));
            worker.onmessage = ({data}) => {
                if (data.error) reject(downloadError(data.error));
                else if (data.blob) resolve(data);
                else report(data.progress);
            };
            worker.postMessage(files);
        });
    } finally {
        worker.terminate();
    }
}

export async function downloadExports(rows, report, signal, mergeWorker) {
    checkSize(rows.reduce((sum, row) => sum + (Number(row.size) || 0), 0));
    const names = new Set(), files = [];
    let total = 0;
    for (const row of rows) {
        report("Loading PDF " + (files.length + 1) + " of " + rows.length + "…");
        const response = await fetch(row.download, {cache:"no-store", mode:"same-origin", redirect:"error", signal});
        const invalid = "Couldn’t download “" + row.filename + "”. Refresh the library and try again.";
        if (response.status !== 200 || response.headers.get("Content-Type")?.split(";")[0] !== "application/pdf") {
            throw downloadError(invalid);
        }
        checkSize(total + Number(response.headers.get("Content-Length")));
        const input = await response.blob();
        if (await input.slice(0, 5).text() !== "%PDF-") throw downloadError(invalid);
        total += input.size;
        checkSize(total);
        if (mergeWorker) files.push({input, name:row.filename});
        else files.push({input, name:archiveName(row.filename, names), lastModified:row.created || Date.now()});
    }

    signal.throwIfAborted();
    let blob, pages;
    if (mergeWorker) {
        report("Combining pages…");
        ({blob, pages} = await mergePdfs(files, mergeWorker, signal, report));
    } else {
        const {downloadZip} = await import("../vendor/client-zip-2.5.0/index.js");
        blob = await downloadZip(files).blob();
    }
    signal.throwIfAborted();
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = mergeWorker ? "AI-Pantry-Merged.pdf" : "AI-Pantry-Exported-PDFs.zip";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
    return pages;
}
