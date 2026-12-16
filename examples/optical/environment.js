let task, views, position;

function provision(image) {
    task = image;
    return true;
}

function healthcheck() {
    return task.input.length === 64 && Number.isInteger(task.reference) &&
        task.input.every(n => Number.isInteger(n) && n >= 0 && n <= 16);
}

function reset({seed}) {
    position = 0;
    // Vary which half is occluded and shown last, identically across arms.
    const part = (i) => [i % 8 < 4, i < 32, (i % 8 + Math.floor(i / 8)) % 2 === 0][seed % 3];
    views = task.single ? [task.input] : [true, false].map(flag =>
        task.input.map((v, i) => part(i) === flag ? v : 0));
    return {pixels: views[0], more: views.length > 1};
}

function advance(action) {
    if (action.type === "next" && position + 1 < views.length) {
        return {done: false, observation: {pixels: views[++position], more: false}};
    }
    const valid = action.type === "submit" && Number.isInteger(action.digit)
        && action.digit >= 0 && action.digit < 10;
    return {done: true, artifacts: {
        reached: valid && action.digit === task.reference,
        submitted: valid, views: position + 1, total: views.length,
        gaps: action.retained < views.length ? ["forgot_view"] : []
    }};
}

function teardown() {
    task = views = position = undefined;
    return true;
}
