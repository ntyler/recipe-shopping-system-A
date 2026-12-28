// Immutable section snapshots. Keep only changed sections in each transaction.
// Upload objects are retained by reference, outside the serialized form payload.
function createEditHistory(initial, limit = 50) {
    const undo = [], redo = [];
    let current = initial;
    const stack = direction => direction === 'undo' ? undo : redo;
    const next = direction => stack(direction).at(-1);

    function record(state, label, group) {
        const keys = Object.keys(state).filter(key => current[key] !== state[key]);
        if (!keys.length) return;
        const previous = next('undo');
        const merge = group && previous?.group === group;
        const entry = merge ? previous : {label,group,before:{},after:{},time:Date.now()};
        for (const key of keys) {
            if (!(key in entry.before)) entry.before[key] = current[key];
            entry.after[key] = state[key];
            if (entry.before[key] === entry.after[key]) {
                delete entry.before[key];
                delete entry.after[key];
            }
        }
        current = state;
        redo.length = 0;
        if (!merge) undo.push(entry);
        if (!Object.keys(entry.before).length) undo.pop();
        if (undo.length > limit) undo.shift();
        return next('undo') === entry ? entry : null;
    }
    function move(direction) {
        const entry = stack(direction).pop();
        if (!entry) return;
        const patch = direction === 'undo' ? entry.before : entry.after;
        current = {...current,...patch};
        stack(direction === 'undo' ? 'redo' : 'undo').push(entry);
        return patch;
    }
    // Preview interactions can have their own storage. Only move these entries
    // between stacks after the corresponding operation has succeeded.
    function recordAction(action) {
        const entry = {label:action.label,action,time:action.time || Date.now()};
        undo.push(entry);
        if (undo.length > limit) undo.shift();
        redo.length = 0;
        return entry;
    }
    function transferActions(target, include = () => true) {
        const keep = entry => entry.action && include(entry.action);
        for (const entry of undo.filter(keep)) target.recordAction(entry.action);
        const pending = redo.filter(keep);
        if (pending.length) target.replaceRedo(pending);
    }
    function discardActions() {
        for (const entries of [undo,redo]) {
            for (let i = entries.length - 1; i >= 0; i--) if (entries[i].action) entries.splice(i,1);
        }
    }
    // Apply an external update to every snapshot so Undo cannot revert a
    // change saved in another tab. Validate all patches before committing.
    function remap(transform) {
        const edits = [...undo,...redo].filter(entry=>!entry.action);
        const patches = edits.map(({before,after})=>({before:transform(before),after:transform(after)}));
        current = transform(current);
        edits.forEach((entry,i)=>Object.assign(entry,patches[i]));
    }
    return {next,record,move,recordAction,transferActions,discardActions,remap,
        entries(direction) { return stack(direction).slice().reverse(); },
        replaceRedo(entries) { redo.splice(0,redo.length,...entries); },
        rebase(fields) { current = {...current,...fields}; },
        get current() {return current;}};
}
