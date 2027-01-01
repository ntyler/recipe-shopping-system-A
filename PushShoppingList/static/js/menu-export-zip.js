import {downloadZip} from "../vendor/client-zip-2.5.0/index.js";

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
    if (bytes > maxBytes) throw downloadError("Select up to 200 MB of PDFs per ZIP. Try a smaller selection.");
}

export async function downloadExports(rows, report) {
    checkSize(rows.reduce((sum, row) => sum + (Number(row.size) || 0), 0));
    const names = new Set(), files = [];
    let total = 0;
    for (const row of rows) {
        report(files.length + 1);
        const response = await fetch(row.download, {cache:"no-store", mode:"same-origin", redirect:"error"});
        const invalid = "Couldn’t download “" + row.filename + "”. Refresh the library and try again.";
        if (response.status !== 200 || response.headers.get("Content-Type")?.split(";")[0] !== "application/pdf") {
            throw downloadError(invalid);
        }
        checkSize(total + Number(response.headers.get("Content-Length")));
        const input = await response.blob();
        if (await input.slice(0, 5).text() !== "%PDF-") throw downloadError(invalid);
        total += input.size;
        checkSize(total);
        files.push({input, name:archiveName(row.filename, names), lastModified:row.created || Date.now()});
    }

    const url = URL.createObjectURL(await downloadZip(files).blob());
    const link = document.createElement("a");
    link.href = url;
    link.download = "AI-Pantry-Exported-PDFs.zip";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
}
