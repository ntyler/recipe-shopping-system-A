// Standalone Node invocations use the same Python queue as pytest.
// Admission is inherited only from the immediate parent. An unrelated child
// cannot reuse a marker left in the environment by a previous invocation.
const {spawnSync} = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');

module.exports = function queuedPlaywright(moduleName) {
    if (Number(process.env.AI_PANTRY_BROWSER_QUEUE_PARENT) !== process.ppid) {
        const windows = process.platform === 'win32';
        const venv = path.resolve(__dirname, '../../.venv', windows ? 'Scripts/python.exe' : 'bin/python');
        const python = fs.existsSync(venv) ? venv : (windows ? 'python' : 'python3');
        const queue = path.resolve(__dirname, '../browser_queue.py');
        const result = spawnSync(python, [
            queue, '--', process.execPath, ...process.execArgv, ...process.argv.slice(1),
        ], {stdio: 'inherit', windowsHide: true});
        if (result.error) throw result.error;
        process.exit(result.status ?? 1);
    }
    // Most scenarios are normally loaded by node -e, which has no script
    // argument. Normalize their argv when run directly as node scenario.cjs.
    if (require.main && moduleName === require.main.filename && moduleName === process.argv[1]) {
        process.argv.splice(1, 1);
        moduleName = process.argv[1];
    }
    return require(moduleName);
};
